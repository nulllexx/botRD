import asyncio
import logging
from datetime import datetime, timedelta, timezone

from .applications import Applications, authorized, field
from .commands import NO_MENTIONS, command_hash


def definitions():
    commands = []
    for name in ("mute", "kick", "ban"):
        options = [dict(type=6, name="member", description="Member to moderate", required=True)]
        if name == "mute":
            options.append(dict(type=4, name="duration", description="Timeout in minutes",
                                required=True, min_value=1, max_value=40320))
        options.append(dict(type=3, name="reason", description="Reason for moderation",
                            required=True, max_length=512))
        commands.append(dict(name=name, description=f"{name.title()} a member", options=options))
    commands.append(dict(name="setupapplications", default_member_permissions="8",
                         description="Post the Staff and Developer application panel"))
    return commands


COMMANDS = definitions()
NAMES = {c["name"] for c in COMMANDS}
KEYWORDS = tuple(phrase for subject in ("season", "theme") for phrase in (
    f"{subject} suggestion", f"suggestion for a {subject}", f"suggest a {subject}",
    f"new {subject}", f"{subject} idea"))


def wrong_channel(title, body):
    text = f"{title} {body}".lower()
    return any(keyword in text for keyword in KEYWORDS)


def rank(roles, member, guild_id):
    # Lower snowflake wins a tie. The everyone role always ranks last.
    return max(((roles[key]["position"], -int(key)) for key in member["roles"]
                if key != guild_id), default=(-1, 0))


class Community:
    def __init__(self, bot, config):
        self.bot = bot
        self.api = bot.api
        self.config = config
        self.apps = Applications(bot, config)
        self.owner = None
        self.admin_roles = set()
        self.tag_lock = asyncio.Lock()

    async def register(self, app_id):
        guild = self.config.guild_id
        fingerprint = command_hash(app_id, [guild, COMMANDS])
        if self.bot.settings.community_hash == fingerprint:
            return
        for command in COMMANDS:
            await self.api("POST", f"/applications/{app_id}/guilds/{guild}/commands", command)
        self.bot.settings.community_hash = fingerprint
        self.bot.settings.save(self.bot.path)

    def update_role(self, role):
        self.admin_roles.discard(role["id"])
        if int(role["permissions"]) & 8:
            self.admin_roles.add(role["id"])

    def staff(self, msg):
        roles = msg.get("member", {}).get("roles", ())
        return (not msg["author"].get("bot") and
                (msg["author"]["id"] == self.owner or self.config.staff_team_role_id in roles
                 or self.config.guild_id in self.admin_roles or not self.admin_roles.isdisjoint(roles)))

    async def interact(self, event):
        cfg = self.config
        if event.get("guild_id") != cfg.guild_id:
            return
        data = event["data"]
        name = data.get("name")
        custom = data.get("custom_id")
        if not ((event["type"] == 2 and name in NAMES) or
                (event["type"] == 3 and custom in self.apps.controls)):
            return
        token = event["token"]
        await self.api("POST", f"/interactions/{event['id']}/{token}/callback",
                       {"type": 5, "data": {"flags": 64}})
        try:
            if custom:
                result = await self.apps.handle(event)
            elif name == "setupapplications":
                if authorized(event["member"]):
                    result = await self.apps.panel()
                else:
                    result = "Only administrators can post the application panel."
            else:
                result = await self.moderate(event, name)
        except Exception as exc:
            logging.warning("Community interaction failed (%s)", type(exc).__name__)
            result = "The request failed. Check bot permissions and server configuration."
        await self.api("PATCH", f"/webhooks/{event['application_id']}/{token}/messages/@original",
                       {"content": result, "allowed_mentions": NO_MENTIONS})

    async def moderate(self, event, name):
        cfg = self.config
        role = cfg.mod_role_id if name == "ban" else cfg.staff_team_role_id
        actor = event["member"]
        if not authorized(actor, role):
            return "You do not have permission to use this command."
        opts = {item["name"]: item["value"] for item in event["data"]["options"]}
        target = opts["member"]
        user = actor["user"]["id"]
        guild = f"/guilds/{cfg.guild_id}"
        if target in (user, self.bot.me):
            return "You cannot moderate yourself or this bot."
        info, member, me = await asyncio.gather(
            self.api("GET", guild), self.api("GET", f"{guild}/members/{target}"),
            self.api("GET", f"{guild}/members/{self.bot.me}"))
        roles = {r["id"]: r for r in info["roles"]}
        level = rank(roles, member, cfg.guild_id)
        if target == info["owner_id"] or any(
                level >= rank(roles, m, cfg.guild_id) for m in (actor, me)):
            return "You cannot moderate this member due to role hierarchy."
        reason = opts["reason"]
        path = f"{guild}/members/{target}"
        fields = [field("Member", f"<@{target}> ({target})"),
                  field("Moderator", f"<@{user}> ({user})"), field("Reason", reason)]
        now = datetime.now(timezone.utc)
        if name == "mute":
            minutes = opts["duration"]
            if not 1 <= minutes <= 40320:
                return "Duration must be between 1 and 40320 minutes."
            until = now + timedelta(minutes=minutes)
            await self.api("PATCH", path, {"communication_disabled_until": until.isoformat()}, reason)
            fields.append(field("Duration", f"{minutes} minutes"))
        elif name == "kick":
            await self.api("DELETE", path, reason=reason)
        elif name == "ban":
            await self.api("PUT", f"{guild}/bans/{target}", {"delete_message_seconds": 0}, reason)
        embed = dict(title=f"Moderation | {name.upper()}", color=0xE74C3C,
                     timestamp=now.isoformat(), fields=fields)
        result = f"Completed {name} for <@{target}>."
        try:
            await self.api("POST", f"/channels/{cfg.mod_log_channel_id}/messages",
                           {"embeds": [embed], "allowed_mentions": NO_MENTIONS})
        except Exception:
            logging.warning("Moderation log delivery failed")
            result += " Could not send the moderation log."
        return result

    async def tag(self, key, label, check_stars=False):
        cfg = self.config
        async with self.tag_lock:
            path = f"/channels/{key}"
            thread = await self.api("GET", path)
            if thread.get("parent_id") != cfg.forum_channel_id:
                return
            forum = self.bot.forums.get(cfg.forum_channel_id)
            if not forum:
                return
            tag = next((k for k, v in forum.tags.items() if v == label), None)
            current = thread.get("applied_tags") or []
            if not tag or tag in current:
                return
            if check_stars:
                msg = await self.api("GET", f"{path}/messages/{key}")
                if not any(r["emoji"]["name"] == cfg.star_emoji and r["count"] >= cfg.required_stars
                           for r in msg.get("reactions", ())):
                    return
            await self.api("PATCH", path, {"applied_tags": [*current, tag]},
                           f"Automatic forum review: {label}")
