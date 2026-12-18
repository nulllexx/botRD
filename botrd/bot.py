import asyncio
import logging
import re
from collections import OrderedDict
from time import monotonic

import msgspec

from .commands import Commands, NO_MENTIONS
from .discord import DiscordError
from .community import Community, NAMES, wrong_channel
from .settings import Blocklist, Matcher, Settings, Tag, clip


class Message(msgspec.Struct):
    id: str
    channel_id: str
    guild_id: str | None = None
    content: msgspec.Raw = msgspec.Raw(b"null")


class Channel(msgspec.Struct):
    id: str
    type: int
    available_tags: list[Tag] | None = None
    permission_overwrites: msgspec.Raw = msgspec.Raw(b"null")


class GuildEvent(msgspec.Struct):
    id: str = ""
    owner_id: str = ""
    name: str = ""
    roles: msgspec.Raw = msgspec.Raw(b"[]")
    channels: list[Channel] = []


class Forum(msgspec.Struct):
    tags: dict[str, str]
    overwrites: list[dict] | None


message = msgspec.json.Decoder(Message).decode
guild_event = msgspec.json.Decoder(GuildEvent).decode
decode = msgspec.json.decode
EMPTY_RULES = Matcher(Blocklist())
DENIAL = re.compile(b"[dD][eE][nN][iI][eE][dD] [tT]1")


class Bot(Commands):
    def __init__(self, api, path, config=None):
        super().__init__(api, Settings.load(path), path, config)
        self.community = Community(self, config) if config else None
        self.me = ""
        self.early = OrderedDict()
        self.waiting = {}
        self.dms = OrderedDict()
        self.tasks = set()

    def spawn(self, coroutine):
        task = asyncio.create_task(coroutine)
        self.tasks.add(task)
        task.add_done_callback(self.finished)

    def finished(self, task):
        self.tasks.discard(task)
        if not task.cancelled() and (error := task.exception()):
            logging.error("Event failed", exc_info=error)

    def cache(self, channel):
        if channel.type == 15:
            tags = {t.id: t.name for t in channel.available_tags or ()}
            raw = channel.permission_overwrites
            self.forums[channel.id] = Forum(tags, decode(raw) if raw else None)

    def dispatch(self, event, raw):
        community = self.community
        cfg = community.config if community else None
        if event == "MESSAGE_CREATE":
            msg = message(raw)
            if community and not msg.guild_id:
                if community.apps.pending:
                    community.apps.answer(decode(raw))
                return
            review = cfg and cfg.guild_id == msg.guild_id
            if msg.id != msg.channel_id:
                if review and DENIAL.search(msg.content):
                    if community.staff(decode(raw)):
                        self.spawn(community.tag(msg.channel_id, cfg.denied_tag_name))
                return
            future = self.waiting.get(msg.id)
            if future and not future.done():
                future.set_result(decode(msg.content) or "")
                return
            guild = self.settings.guilds.get(msg.guild_id)
            if review or (guild and guild.phase):
                now = monotonic()
                while self.early and (len(self.early) >= 512 or
                                      next(iter(self.early.values()))[0] < now - 10):
                    self.early.popitem(last=False)
                self.early[msg.id] = now, decode(msg.content) or ""
        elif event == "THREAD_CREATE":
            thread = decode(raw)
            gid = thread.get("guild_id")
            guild = self.settings.guilds.get(gid)
            if not thread.get("newly_created") or thread.get("owner_id") == self.me:
                return
            parent = thread.get("parent_id")
            review = bool(cfg and cfg.guild_id == gid and cfg.forum_channel_id == parent)
            if guild and guild.phase and guild.forum_id and guild.forum_id == parent:
                rules = self.matcher(gid, guild)
                if rules.tags or rules.has_words:
                    self.spawn(self.moderate(thread, guild.phase, rules, self.tags(guild), review))
                    return
            if review:
                self.spawn(self.moderate(thread, 0, EMPTY_RULES, {}, True))
        elif event == "MESSAGE_REACTION_ADD" and community:
            reaction = decode(raw)
            if (reaction.get("guild_id") == cfg.guild_id and reaction["user_id"] != self.me
                    and reaction["channel_id"] == reaction["message_id"]
                    and reaction["emoji"]["name"] == cfg.star_emoji):
                self.spawn(community.tag(reaction["channel_id"], cfg.accepted_tag_name, True))
        elif event == "INTERACTION_CREATE":
            interaction = decode(raw)
            if (interaction["type"] == 3 or interaction.get("data", {}).get("name") in NAMES):
                if community:
                    self.spawn(community.interact(interaction))
            else:
                self.spawn(self.interaction(interaction))
        elif event == "GUILD_CREATE":
            guild = guild_event(raw)
            if community and guild.id == cfg.guild_id:
                community.apps.guild_name = guild.name
                community.owner = guild.owner_id
                community.admin_roles.clear()
                for role in decode(guild.roles):
                    community.update_role(role)
            for channel in guild.channels:
                self.cache(channel)
        elif community and event in ("GUILD_ROLE_CREATE", "GUILD_ROLE_UPDATE", "GUILD_ROLE_DELETE"):
            change = decode(raw)
            if change["guild_id"] == cfg.guild_id:
                if "role" in change:
                    community.update_role(change["role"])
                else:
                    community.admin_roles.discard(change["role_id"])
        elif event in ("CHANNEL_CREATE", "CHANNEL_UPDATE"):
            self.cache(decode(raw, type=Channel))
        elif event == "CHANNEL_DELETE":
            self.forums.pop(decode(raw)["id"], None)
        elif event == "READY":
            ready = decode(raw)
            self.me = ready["user"]["id"]
            self.forums.clear()
            print("Logged in as", ready["user"]["username"], flush=True)
            self.spawn(self.register(ready["application"]["id"]))
            if community:
                self.spawn(community.register(ready["application"]["id"]))

    async def starter(self, key, fetch):
        early = self.early.pop(key, None)
        if early and monotonic() - early[0] < 10:
            return early[1]
        future = asyncio.get_running_loop().create_future()
        self.waiting[key] = future
        try:
            return await asyncio.wait_for(future, 1)
        except TimeoutError:
            pass
        finally:
            self.waiting.pop(key, None)
        if fetch:
            data = await self.api("GET", f"/channels/{key}/messages/{key}")
            return data.get("content") or ""
        return ""

    async def dm(self, owner, text):
        if owner not in self.dms:
            result = await self.api("POST", "/users/@me/channels", {"recipient_id": owner})
            if len(self.dms) >= 1000:
                self.dms.popitem(last=False)
            self.dms[owner] = result["id"]
        await self.api("POST", f"/channels/{self.dms[owner]}/messages",
                       {"content": clip(text, 2000), "allowed_mentions": NO_MENTIONS})

    async def moderate(self, thread, phase, rules, live, review=False):
        key = thread["id"]
        name = thread.get("name", "")
        body = None
        tag = next((t for t in thread.get("applied_tags") or () if t in rules.tags), None)
        if tag:
            label = live.get(tag, rules.tags[tag])
            why = f"uses the tag **{label}**"
            reason = f"Phase {phase} blocklist: tag {label}"
        else:
            if not rules.has_words:
                return
            word = rules.find(name)
            if not word:
                body = await self.starter(key, True)
                word = rules.find(body)
                if not word:
                    if review and wrong_channel(name, body):
                        await self.api("DELETE", f"/channels/{key}", reason="Automatic review: Wrong channel")
                    return
            why = f"contains the blocked word **{word}**"
            reason = f'Phase {phase} blocklist: word "{word}"'
        try:
            await self.api("DELETE", f"/channels/{key}", reason=reason)
        except DiscordError as exc:
            if exc.status == 404:
                return
            raise
        if body is None:
            body = await self.starter(key, False)
        text = (f"Your post **{name}** in <#{thread['parent_id']}> was removed "
                f"because it {why}, which isn't allowed right now.")
        if body:
            text += "\nHere's a copy of what you wrote:\n>>> " + clip(body, 1500)
        print(f"[{thread['guild_id']}] deleted post {key} ({reason})")
        try:
            await self.dm(thread["owner_id"], text)
        except DiscordError as exc:
            logging.warning("DM failed for post %s (%s)", key, exc)
