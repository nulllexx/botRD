import asyncio
import base64
import tempfile
import unittest
from pathlib import Path
from unittest.mock import AsyncMock

import msgspec

from botrd.bot import Bot
from botrd.config import Config
from botrd.questions import QUESTIONS
from botrd.settings import Guild


def config():
    values = {key: str(i) for i, key in enumerate(Config.__struct_encode_fields__, 1)}
    values.update(ACCEPTED_TAG_NAME="yes", DENIED_TAG_NAME="no", STAR_EMOJI="*", REQUIRED_STARS=3)
    return Config.load(base64.b64encode(msgspec.json.encode(values)))


class CommunityTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.cfg = config()
        self.api = AsyncMock(return_value={"id": "77"})
        self.bot = Bot(self.api, Path(tmp.name) / "data.json", self.cfg)
        self.bot.me = "100"
        self.community = self.bot.community
        self.apps = self.community.apps
        self.send("GUILD_CREATE", id="1", owner_id="400", roles=[dict(id="55", permissions="8")],
                  channels=[dict(id=self.cfg.forum_channel_id, type=15, available_tags=[
                      dict(id="21", name="yes"), dict(id="22", name="no")])])

    def send(self, kind, **data):
        self.bot.dispatch(kind, msgspec.json.encode(data))

    async def finish(self):
        await asyncio.gather(*self.bot.tasks)

    def test_help_scope(self):
        self.assertIn("/setupapplications", self.bot.help_text(self.cfg.guild_id))
        self.assertIn("/ban", self.bot.help_text(self.cfg.guild_id))
        self.assertNotIn("/setupapplications", self.bot.help_text("other"))

    async def test_config_registration(self):
        with self.assertRaises(SystemExit):
            Config.load("invalid")
        await self.community.register("123")
        await self.community.register("123")
        self.assertEqual(self.api.await_count, 4)
        self.assertTrue(all(c.args[1] == "/applications/123/guilds/1/commands"
                            for c in self.api.await_args_list))

    async def test_forum(self):
        self.bot.settings.guilds["1"] = guild = Guild(self.cfg.forum_channel_id, "2", 1)
        guild.lists["1"].words.append("forbidden")
        for text, reason in [("New THEME", "Wrong channel"), ("forbidden new theme", "blocklist")]:
            self.send("MESSAGE_CREATE", guild_id="1", id="12", channel_id="12", content=text)
            self.send("THREAD_CREATE", guild_id="1", id="12", parent_id=self.cfg.forum_channel_id,
                      owner_id="200", newly_created=True)
            await self.finish()
            deletes = [c for c in self.api.await_args_list if c.args[0] == "DELETE"]
            self.assertEqual(len(deletes), 1)
            self.assertIn(reason, deletes[0].kwargs["reason"])
            self.api.reset_mock()

    async def test_tags(self):
        thread = dict(parent_id=self.cfg.forum_channel_id, applied_tags=["41"])
        self.api.side_effect = [thread, dict(reactions=[dict(emoji=dict(name="*"), count=3)]), {}, thread, {}]
        reaction = dict(guild_id="1", channel_id="12", emoji=dict(name="*"), user_id="99")
        self.send("MESSAGE_REACTION_ADD", **reaction, message_id="34")
        self.send("MESSAGE_REACTION_ADD", **reaction, message_id="12")
        await self.finish()
        self.assertEqual(self.api.await_args.args[2]["applied_tags"], ["41", "21"])
        for roles in ([], ["55"]):
            self.send("MESSAGE_CREATE", guild_id="1", id="123", channel_id="12", content="Denied T1",
                      member=dict(roles=roles), author=dict(id="99"))
            await self.finish()
        self.assertEqual(self.api.await_count, 5)
        self.assertEqual(self.api.await_args.args[2]["applied_tags"], ["41", "22"])

    async def test_hierarchy_and_moderation(self):
        actor = dict(user=dict(id="200"), roles=["2"])
        event = dict(member=actor, data=dict(options=[dict(name=k, value=v) for k, v in
                          dict(member="300", duration=5, reason="test").items()]))
        info = dict(owner_id="400", roles=[dict(id=str(n), position=n) for n in range(1, 6)])
        self.assertIn("permission", await self.community.moderate(event, "ban"))
        self.api.assert_not_called()
        self.api.side_effect = [info, dict(roles=["2"]), dict(roles=["5"])]
        self.assertIn("hierarchy", await self.community.moderate(event, "kick"))
        for name, method in [("kick", "DELETE"), ("mute", "PATCH"), ("ban", "PUT")]:
            actor["roles"] = ["2", "3"]
            self.api.side_effect = [info, dict(roles=[]), dict(roles=["5"]), None, None]
            await self.community.moderate(event, name)
            self.assertEqual(self.api.await_args_list[-2].args[0], method)
            self.assertEqual(self.api.await_args.args[1], f"/channels/{self.cfg.mod_log_channel_id}/messages")

    async def test_panel_and_guild_scope(self):
        event = dict(type=2, id="12", application_id="17", token="dummy",
                     data=dict(name="setupapplications"), member=dict(permissions="8"))
        self.send("INTERACTION_CREATE", guild_id="999", **event)
        await self.finish()
        self.api.assert_not_called()
        self.send("INTERACTION_CREATE", guild_id="1", **event)
        await self.finish()
        self.assertEqual(self.api.await_args_list[1].args[2]["components"][0]["components"][0]["custom_id"],
                         "application_select")

    async def test_questionnaires(self):
        for kind in ("staff", "developer", "cancel"):
            event = dict(channel_id=self.cfg.application_panel_channel_id,
                         member=dict(user=dict(id="88")),
                         data=dict(custom_id="application_select", values=[kind if kind != "cancel" else "staff"]))
            await self.apps.handle(event)
            self.assertIn("cancel", await self.apps.handle(event))
            for _ in range(len(QUESTIONS.get(kind, [1]))):
                async with asyncio.timeout(1):
                    while not self.apps.pending or self.apps.pending["88"].done():
                        await asyncio.sleep(0)
                self.send("MESSAGE_CREATE", id="42", channel_id="77", author=dict(id="88"),
                          content="cancel" if kind == "cancel" else "a"*1000)
            await asyncio.wait_for(self.finish(), 1)
            self.assertFalse(self.apps.active or self.apps.pending)
            posts = [c.args[2] for c in self.api.await_args_list if "embeds" in c.args[2]]
            if kind == "cancel":
                self.assertFalse(posts)
            else:
                self.assertIn("components", posts[-1])
                self.assertEqual(sum(sum(f["name"].startswith("Q") for f in p["embeds"][0]["fields"])
                                     for p in posts), len(QUESTIONS[kind]))
            self.api.reset_mock()

    async def test_decisions(self):
        for decision in ("accept", "reject"):
            event = dict(channel_id=self.cfg.application_review_channel_id,
                         member=dict(user=dict(id="88"), roles=[]), message=dict(id="10"),
                         data=dict(custom_id="application_"+decision))
            self.assertIn("not authorized", await self.apps.handle(event))
            event["member"]["roles"] = [self.cfg.application_reviewer_role_id]
            original = dict(title="Staff Application | New Submission",
                            fields=[dict(name="Applicant ID", value="42")])
            self.api.side_effect = None
            self.api.return_value = dict(id="77", author=dict(id="100"), embeds=[original])
            await self.apps.handle(event)
            self.assertEqual(self.api.await_args_list[2].args[2]["components"], [])
            original["title"] = "Application | Processed"
            self.assertIn("already", await self.apps.handle(event))
            self.api.reset_mock()
