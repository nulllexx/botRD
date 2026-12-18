import asyncio
import json
import logging
from pathlib import Path

from .settings import Guild, Matcher, Tag, clip

READ = (1 << 10) | (1 << 16)
WRITE = (1 << 11) | (1 << 38) | (1 << 6)
NO_MENTIONS = {"parse": []}


def command_hash(app_id, commands):
    # Keep the existing registration fingerprint across upgrades.
    data = json.dumps(commands, sort_keys=True, separators=(",", ":"), ensure_ascii=False)
    value = 0xcbf29ce484222325
    for byte in data.encode():
        value = ((value ^ byte) * 0x100000001b3) & 0xffffffffffffffff
    return f"{app_id}:{value:016x}"


def display(values):
    return ", ".join(f"`{v}`" for v in values) or "_none_"


class Commands:
    def __init__(self, api, settings, path, config=None):
        self.config = config
        self.api = api
        self.settings = settings
        self.path = path
        self.forums = {}
        self.matchers = {}
        self.locks = {}

    async def register(self, app_id):
        commands = json.loads(Path(__file__).with_name("commands.json").read_bytes())
        fingerprint = command_hash(app_id, commands)
        if self.settings.commands_hash != fingerprint:
            await self.api("PUT", f"/applications/{app_id}/commands", commands)
            self.settings.commands_hash = fingerprint
            self.settings.save(self.path)
            print("Slash commands registered")

    def matcher(self, gid, guild):
        key = gid, str(guild.phase)
        if key not in self.matchers:
            self.matchers[key] = Matcher(guild.lists[key[1]])
        return self.matchers[key]

    def tags(self, guild):
        forum = self.forums.get(guild.forum_id)
        return forum.tags if forum else {}

    def describe(self, guild, phase):
        rules = guild.lists[phase]
        live = self.tags(guild)
        tags = display(live.get(t.id, t.name) for t in rules.tags)
        return f"**Phase {phase}** — words: {display(rules.words)} · tags: {tags}"

    async def access(self, guild, phase, who):
        path = f"/channels/{guild.forum_id}"
        forum = self.forums.get(guild.forum_id)
        if forum is None or forum.overwrites is None:
            channel = await self.api("GET", path)
            overwrites = channel["permission_overwrites"]
        else:
            overwrites = forum.overwrites
        role = guild.role_id
        current = next((o for o in overwrites if o["id"] == role), {})
        allow = int(current.get("allow", 0)) | READ
        deny = int(current.get("deny", 0)) & ~READ
        if phase:
            allow |= WRITE
            deny &= ~WRITE
            reason = f"Opened (phase {phase}) by {who}"
        else:
            allow &= ~WRITE
            deny |= WRITE
            reason = f"Closed by {who}"
        body = {"type": 0, "allow": str(allow), "deny": str(deny)}
        await self.api("PUT", f"{path}/permissions/{role}", body, reason)

    def choices(self, guild, sub, opts):
        if not guild or opts.get("phase") not in (1, 2):
            return []
        rules = guild.lists[str(opts["phase"])]
        query = opts.get("value", "").lower()
        if opts.get("type") == "tag":
            live = self.tags(guild)
            if sub == "add":
                blocked = {t.id for t in rules.tags}
                items = ((name, key) for key, name in live.items() if key not in blocked)
            else:
                items = ((live.get(t.id, t.name), t.id) for t in rules.tags)
        elif sub == "remove" and opts.get("type") == "word":
            items = ((w, w) for w in rules.words if len(w) <= 100)
        else:
            return []
        result = []
        for name, value in items:
            if query in name.lower():
                result.append({"name": name, "value": value})
                if len(result) == 25:
                    break
        return result

    def edit(self, guild, phase, sub, opts):
        rules = guild.lists[phase]
        value = opts["value"].strip().lower()
        if opts["type"] == "word":
            words = [w.strip() for w in value.split(",") if w.strip()]
            if sub == "add":
                rules.words = list(dict.fromkeys(rules.words + words))
            else:
                removed = set(words)
                rules.words = [w for w in rules.words if w.lower() not in removed]
        else:
            live = self.tags(guild)
            if sub == "add":
                for key, name in live.items():
                    if key == value or name.lower() == value:
                        if all(t.id != key for t in rules.tags):
                            rules.tags.append(Tag(key, name))
                        break
                else:
                    return f"No tag `{value}` in <#{guild.forum_id}>. Available: {display(live.values())}"
            else:
                rules.tags = [t for t in rules.tags if t.id != value
                              and live.get(t.id, t.name).lower() != value]
        return None

    def help_text(self, gid):
        sections = [
            "**botRD commands**",
            "`/help` — Show this private guide.",
            "",
            "**Forum management · Manage Server**",
            "`/setup forum role` — Choose the forum and members role.",
            "`/open phase` — Open the forum using phase 1 or 2.",
            "`/close` — Make the forum read-only.",
            "`/status` — Show the forum settings and both blocklists.",
            "`/blocklist add` or `/blocklist remove` — Edit words or tags for a phase.",
        ]
        if self.config and gid == self.config.guild_id:
            sections.extend([
                "",
                "**Applications**",
                f"Choose Staff or Developer in <#{self.config.application_panel_channel_id}> "
                "and answer by DM. Type `cancel` to stop.",
                "`/setupapplications` — Post the application panel (administrators).",
                "",
                "**Moderation · Staff or administrators**",
                "`/mute member duration reason` — Time out a member for a number of minutes.",
                "`/kick member reason` — Remove a member.",
                "`/ban member reason` — Ban a member (moderators or administrators).",
            ])
        return "\n".join(sections)

    async def command(self, gid, who, name, sub, opts):
        if name == "help":
            return self.help_text(gid)
        guild = self.settings.guilds.setdefault(gid, Guild())
        forum, role = guild.forum_id, guild.role_id
        phase = str(opts.get("phase"))
        if name == "setup":
            changed = forum and forum != opts["forum"]
            if changed:
                for key, rules in guild.lists.items():
                    rules.tags.clear()
                    self.matchers.pop((gid, key), None)
            guild.forum_id = opts["forum"]
            guild.role_id = opts["role"]
            guild.phase = 0
            result = f"Managing <#{guild.forum_id}> with members role <@&{guild.role_id}>. Use `/open` when ready."
            if changed:
                result += "\nBlocked tags were cleared since they belonged to the previous forum."
        elif not forum:
            return "Run `/setup` first."
        elif name == "status":
            state = f"open (phase {guild.phase})" if guild.phase else "closed"
            return (f"Forum: <#{forum}> · Role: <@&{role}> · State: **{state}**\n"
                    f"{self.describe(guild, '1')}\n{self.describe(guild, '2')}")
        elif name == "close":
            await self.access(guild, 0, who)
            guild.phase = 0
            result = f"<#{forum}> is now **read-only** for <@&{role}>."
        elif phase not in ("1", "2"):
            return "Unknown phase."
        elif name == "open":
            await self.access(guild, int(phase), who)
            guild.phase = int(phase)
            result = f"<#{forum}> is **open — phase {phase}**. New posts are checked against:\n{self.describe(guild, phase)}"
        elif name == "blocklist":
            error = self.edit(guild, phase, sub, opts)
            if error:
                return error
            self.matchers.pop((gid, phase), None)
            result = "Updated.\n" + self.describe(guild, phase)
        else:
            return "Unknown command."
        self.settings.save(self.path)
        return result

    async def interaction(self, event):
        gid = event.get("guild_id")
        if not gid or event["type"] not in (2, 4):
            return
        data = event["data"]
        options = data.get("options", [])
        sub = None
        if options and options[0]["type"] == 1:
            sub = options[0]["name"]
            options = options[0].get("options", [])
        opts = {item["name"]: item.get("value") for item in options}
        path = f"/interactions/{event['id']}/{event['token']}/callback"
        if event["type"] == 4:
            choices = self.choices(self.settings.guilds.get(gid), sub, opts)
            await self.api("POST", path, {"type": 8, "data": {"choices": choices}})
            return
        who = event.get("member", {}).get("user", {}).get("username", "unknown")
        try:
            async with self.locks.setdefault(gid, asyncio.Lock()):
                result = await self.command(gid, who, data["name"], sub, opts)
        except Exception as exc:
            logging.exception("Command failed")
            result = f"Failed: {exc}"
        reply = {"content": clip(result, 2000), "flags": 64, "allowed_mentions": NO_MENTIONS}
        await self.api("POST", path, {"type": 4, "data": reply})
