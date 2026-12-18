import asyncio
import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import AsyncMock

import msgspec

from botrd.bot import Bot
from botrd.commands import READ, WRITE
from botrd.discord import DiscordError
from botrd.settings import Blocklist, Guild, Matcher, Settings, clip


class Rules(unittest.TestCase):
    def test_matching(self):
        rules = Matcher(Blocklist(["ass", "free nitro", "привет", "don't", "c++", "🍆"]))
        for text in ("a class act", "free the nitro", "приветствие", "plain c", ""):
            self.assertIsNone(rules.find(text))
        for text, expected in [("an ASS!", "ass"), ("Free-Nitro", "free nitro"),
                               ("ПРИВЕТ, мир", "привет"), ("DON'T", "don't"),
                               ("C++20", "c++"), ("look🍆here", "🍆")]:
            self.assertEqual(rules.find(text), expected)
        self.assertEqual(clip("ab😀c", 3), "ab…")

    def test_settings(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "data.json"
            guilds = {"1": {"forumId": "2", "roleId": "3", "phase": 2, "lists": {
                "1": {"words": [], "tags": []},
                "2": {"words": ["b"], "tags": [{"id": "9", "name": "t"}]}}}}
            path.write_text(json.dumps(guilds))
            settings = Settings.load(path)
            self.assertEqual(settings.guilds["1"].lists["2"].words, ["b"])
            settings.commands_hash = "x"
            settings.save(path)
            self.assertEqual(json.loads(path.read_bytes()), {"guilds": guilds, "commandsHash": "x"})
            self.assertEqual(Settings.load(path), settings)


class Events(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.api = AsyncMock(return_value={"id": "dm"})
        self.bot = Bot(self.api, Path(tmp.name) / "data.json")
        self.guild = Guild("f", "r", 1)
        self.bot.settings.guilds["g"] = self.guild
        self.guild.lists["1"].words.append("bad")

    def send(self, kind, **data):
        self.bot.dispatch(kind, msgspec.json.encode(data))

    def thread(self, **args):
        data = dict(id="p", guild_id="g", parent_id="f", owner_id="u",
                    newly_created=True, name="ok")
        self.send("THREAD_CREATE", **(data | args))

    def message(self, content="bad", key="p"):
        self.send("MESSAGE_CREATE", id=key, channel_id="p", guild_id="g", content=content)

    async def finish(self):
        await asyncio.gather(*self.bot.tasks)

    async def test_filters(self):
        self.message(key="reply")
        self.thread(newly_created=False)
        self.thread(parent_id="elsewhere")
        self.bot.me = "u"
        self.thread()
        self.guild.phase = 0
        self.thread(owner_id="v")
        self.assertFalse(self.bot.tasks or self.bot.early)
        self.api.assert_not_called()

    async def test_both_orders(self):
        for early in (True, False):
            if early:
                self.message()
            self.thread()
            if not early:
                await asyncio.sleep(0)
                self.message()
            await self.finish()
            calls = self.api.await_args_list
            self.assertEqual(calls[0].args, ("DELETE", "/channels/p"))
            self.assertIn(">>> bad", calls[-1].args[2]["content"])
            self.assertEqual(len(calls), 3 if early else 2)
            self.api.reset_mock()

    async def test_fallback(self):
        self.api.return_value = {"content": "clean"}
        self.thread()
        await self.finish()
        self.api.assert_awaited_once_with("GET", "/channels/p/messages/p")
        self.assertFalse(self.bot.waiting)

    async def test_immediate_title(self):
        self.api.side_effect = DiscordError(404, "Gone")
        self.thread(name="Bad!")
        await self.finish()
        self.api.assert_awaited_once_with("DELETE", "/channels/p", reason='Phase 1 blocklist: word "bad"')

    async def test_admin(self):
        channel = dict(id="f", type=15, available_tags=[dict(id="t", name="Tag")],
                       permission_overwrites=[dict(id="r", allow="1", deny="2")])
        self.send("GUILD_CREATE", channels=[channel])
        async def command(name, sub=None, **opts):
            return await self.bot.command("g", "admin", name, sub, opts)
        await command("close")
        self.assertEqual(self.api.await_args.args[2], dict(type=0, allow=str(READ|1), deny=str(WRITE|2)))
        await command("open", phase=1)
        self.assertEqual(self.api.await_args.args[2], dict(type=0, allow=str(READ|WRITE|1), deny="2"))
        self.bot.matcher("g", self.guild)
        opts = dict(phase=1, type="tag", value="ta")
        self.assertEqual(self.bot.choices(self.guild, "add", opts), [{"name":"Tag","value":"t"}])
        await command("blocklist", "add", phase=1, type="tag", value="t")
        self.assertFalse(self.bot.choices(self.guild, "add", opts))
        self.message("ok")
        self.thread(applied_tags=["t"])
        await self.finish()
        self.assertEqual(self.api.await_args_list[2].kwargs["reason"], "Phase 1 blocklist: tag Tag")
        await command("blocklist", "add", phase=1, type="word", value="foo, Foo,bar")
        await command("blocklist", "remove", phase=1, type="word", value="bad,bar")
        await command("setup", forum="new", role="r")
        self.assertEqual(self.guild.lists["1"], Blocklist(["foo"]))
        self.assertIn("closed", await command("status"))

    async def test_private_help(self):
        self.send("INTERACTION_CREATE", type=2, guild_id="new", id="1", token="dummy",
                  member={"permissions": "0"}, data={"name": "help"})
        await self.finish()
        self.api.assert_awaited_once()
        method, path, response = self.api.await_args.args
        self.assertEqual((method, path), ("POST", "/interactions/1/dummy/callback"))
        self.assertEqual(response["type"], 4)
        self.assertEqual(response["data"]["flags"], 64)
        self.assertIn("/setup", response["data"]["content"])
        self.assertNotIn("/ban", response["data"]["content"])
        self.assertNotIn("new", self.bot.settings.guilds)

    async def test_registration(self):
        await self.bot.register("app")
        await self.bot.register("app")
        self.api.assert_awaited_once()
        commands = self.api.await_args.args[2]
        self.assertEqual(len(commands), 6)
        help_command = next(c for c in commands if c["name"] == "help")
        self.assertNotIn("default_member_permissions", help_command)
        self.assertTrue(commands[4]["options"][0]["options"][2]["autocomplete"])
