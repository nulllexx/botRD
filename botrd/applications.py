import asyncio
import logging
from datetime import datetime, timezone

from .commands import NO_MENTIONS
from .questions import QUESTIONS
from .settings import clip


def field(name, value):
    return {"name": name, "value": value, "inline": False}


def row(*components):
    return [{"type": 1, "components": list(components)}]


BUTTONS = row(dict(type=2, style=3, label="Accept", custom_id="application_accept"),
              dict(type=2, style=4, label="Reject", custom_id="application_reject"))


def timestamp():
    return datetime.now(timezone.utc).isoformat()


def authorized(member, role=None):
    return bool(int(member.get("permissions", 0)) & 8 or
                (role and role in member.get("roles", ())))


class Applications:
    controls = {"application_select", "application_accept", "application_reject"}

    def __init__(self, bot, config):
        self.bot = bot
        self.api = bot.api
        self.cfg = config
        self.active = set()
        self.pending = {}
        self.reviewing = set()
        self.guild_name = "the server"

    async def panel(self):
        options = [dict(label=f"{kind.title()} Application", value=kind, emoji={"name": emoji})
                   for kind, emoji in (("staff", "👥"), ("developer", "💻"))]
        menu = dict(type=3, custom_id="application_select", options=options,
                    placeholder="Choose an application...")
        embed = dict(title="Staff & Developer Applications", color=0x3498DB,
                     description="Choose a team below and complete your application by DM.")
        await self.api("POST", f"/channels/{self.cfg.application_panel_channel_id}/messages",
                       {"embeds": [embed], "components": row(menu)})
        return "Application panel posted."

    async def handle(self, event):
        custom = event["data"]["custom_id"]
        member = event["member"]
        user = member["user"]["id"]
        if custom == "application_select":
            if event["channel_id"] != self.cfg.application_panel_channel_id:
                return "Please use the current application panel."
            kind = event["data"]["values"][0]
            if kind not in QUESTIONS:
                return "Unknown application type."
            if user in self.active:
                return "Finish or cancel your current application first."
            self.active.add(user)
            try:
                await self.bot.dm(user, f"Welcome to the **{kind.title()} Application**! "
                                  "Answer each question within 10 minutes. Type `cancel` to stop.")
            except Exception:
                self.active.discard(user)
                return "Please enable DMs and try again."
            self.bot.spawn(self.ask(user, kind))
            return "Check your DMs to begin."
        if (event["channel_id"] != self.cfg.application_review_channel_id
                or not authorized(member, self.cfg.application_reviewer_role_id)):
            return "You are not authorized to review applications here."
        key = event["message"]["id"]
        if key in self.reviewing:
            return "Another reviewer is processing this application."
        self.reviewing.add(key)
        try:
            return await self.review(key, user, custom == "application_accept")
        finally:
            self.reviewing.discard(key)

    def answer(self, message):
        user = message["author"]["id"]
        future = self.pending.get(user)
        if future and not future.done() and message["channel_id"] == self.bot.dms.get(user):
            future.set_result(message.get("content", "").strip())

    async def ask(self, user, kind):
        questions = QUESTIONS[kind]
        answers = []
        previous = None
        try:
            for index, (section, question) in enumerate(questions, 1):
                prefix = f"**{section}**\n" if section != previous else ""
                previous = section
                prompt = f"{prefix}**Question {index}/{len(questions)}**\n{question}"
                while True:
                    future = asyncio.get_running_loop().create_future()
                    self.pending[user] = future
                    await self.bot.dm(user, prompt)
                    try:
                        answer = await asyncio.wait_for(future, 600)
                    except TimeoutError:
                        await self.bot.dm(user, "Application timed out. Start again from the panel.")
                        return
                    if answer.lower() == "cancel":
                        await self.bot.dm(user, "Your application has been cancelled.")
                        return
                    if answer:
                        answers.append(field(f"Q{index}. {question}", clip(answer, 1000)))
                        break
                    prompt = "Please provide a text answer."
            try:
                await self.submit(user, kind, answers)
            except Exception:
                await self.bot.dm(user, "Submission failed. Please contact staff.")
                raise
            await self.bot.dm(user, "Application submitted! You will receive a DM after review.")
        finally:
            self.pending.pop(user, None)
            self.active.discard(user)

    async def submit(self, user, kind, answers):
        # Keep each embed below Discord's limit, reserving room for the review fields.
        fields = [field("Applicant", f"<@{user}>"), field("Applicant ID", user),
                  field("Application Type", kind.title())]
        pages = [[]]
        size = 0
        for item in answers:
            units = len((item["name"] + item["value"]).encode("utf-16-le")) // 2
            if size + units > 5000:
                pages.append([])
                size = 0
            pages[-1].append(item)
            size += units
        title = f"{kind.title()} Application"
        path = f"/channels/{self.cfg.application_review_channel_id}/messages"
        for index, page in enumerate(pages[:-1], 1):
            embed = dict(title=f"{title} | Part {index}", fields=fields[:3] + page)
            sent = await self.api("POST", path, {"embeds": [embed], "allowed_mentions": NO_MENTIONS})
            link = f"https://discord.com/channels/{self.cfg.guild_id}/{self.cfg.application_review_channel_id}/{sent['id']}"
            fields.append(field(f"Part {index}", link))
        embed = dict(title=f"{title} | New Submission", color=0x3498DB, timestamp=timestamp(),
                     fields=fields + pages[-1])
        await self.api("POST", path, {"embeds": [embed], "components": BUTTONS,
                                      "allowed_mentions": NO_MENTIONS})

    async def review(self, key, reviewer, accepted):
        cfg = self.cfg
        path = f"/channels/{cfg.application_review_channel_id}/messages"
        # Re-read the current message to reject stale clicks even after a restart.
        message = await self.api("GET", f"{path}/{key}")
        original = (message.get("embeds") or [{}])[0]
        if (message["author"]["id"] != self.bot.me or
                original.get("title") not in {f"{k.title()} Application | New Submission" for k in QUESTIONS}):
            return "Application already processed or invalid."
        fields = original["fields"]
        user = next((f["value"] for f in fields if f["name"] == "Applicant ID"), "")
        if not user.isdecimal():
            return "Invalid applicant ID."
        decision = "Accepted" if accepted else "Rejected"
        destination = cfg.application_accepted_channel_id if accepted else cfg.application_rejected_channel_id
        archive = f"/channels/{destination}/messages"
        updated = []
        for item in fields:
            if item["name"].startswith("Part "):
                part_id = item["value"].rsplit("/", 1)[-1]
                if not part_id.isdecimal():
                    return "Invalid application section."
                part = await self.api("GET", f"{path}/{part_id}")
                if part["author"]["id"] != self.bot.me:
                    return "Invalid application section."
                copied = await self.api("POST", archive, {"embeds": part["embeds"]})
                item = field(item["name"], f"https://discord.com/channels/{cfg.guild_id}/{destination}/{copied['id']}")
            updated.append(item)
        updated.extend([field("Reviewed By", f"<@{reviewer}>"), field("Decision", decision)])
        embed = dict(title=f"Application | {decision}", color=0x2ECC71 if accepted else 0xE74C3C,
                     fields=updated, timestamp=timestamp())
        await self.api("POST", archive, {"embeds": [embed], "allowed_mentions": NO_MENTIONS})
        await self.api("PATCH", f"{path}/{key}", {"embeds": [embed], "components": []})
        result = f"Application marked as {decision.lower()}."
        try:
            await self.bot.dm(user, f"Your **{original['title'].split(' | ')[0]}** has been "
                                    f"**{decision.lower()}** in {self.guild_name}.")
        except Exception:
            logging.warning("Could not notify applicant")
            result += " Could not DM the applicant."
        return result
