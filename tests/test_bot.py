import asyncio
import json
from server import Server


class Forum(Server):
    async def test_registration_and_help(self):
        self.assertEqual(len(self.commands), 6)
        self.assertTrue(self.commands[4]["options"][0]["options"][2]["autocomplete"])
        await self.ready()
        reply = await self.command("help", gid="new")
        self.assertEqual(reply["flags"], 64)
        self.assertIn("/setup", reply["content"])
        self.assertNotIn("/ban", reply["content"])
        settings = json.loads(self.path.read_text())
        self.assertNotIn("new", settings["guilds"])
        self.assertEqual(settings["guilds"]["1"]["lists"]["1"]["words"], ["bad"])
        self.assertEqual(settings["commandsHash"], "17:5487ccd7cb6b670b")

    async def test_both_orders_and_filters(self):
        await self.thread(newly_created=False)
        await self.thread(parent_id="other")
        await self.thread(owner_id="100")
        await self.send("MESSAGE_CREATE", id="reply", channel_id="12", guild_id="1", content="bad")
        for key in ["12", "13"]:
            if key == "12":
                await self.message(key=key)
            await self.thread(key)
            if key == "13":
                await asyncio.sleep(.1)
                await self.message(key=key)
            self.assertIn("blocklist", (await self.call("DELETE", "/channels/" + key))[1])
            if key == "12":
                await self.call("POST", "/users/@me/channels")
            self.assertIn(">>> bad", (await self.call("POST", "/channels/77/messages"))[0]["content"])

    async def test_fallback_and_title(self):
        await self.thread()
        await self.call("GET", "/channels/12/messages/12")
        self.responses["DELETE", "/channels/13"] = 404, {}
        await self.thread("13", name="Bad!")
        self.assertEqual((await self.call("DELETE", "/channels/13"))[1], 'Phase 1 blocklist: word "bad"')
        await self.command("status")

    async def test_admin(self):
        read = 1 << 10 | 1 << 16
        write = 1 << 11 | 1 << 38 | 1 << 6
        for command, allow, deny in [("close", read, write), ("open", read | write, 0)]:
            task = asyncio.create_task(self.command(command, phase=1))
            self.assertEqual((await self.call("PUT", "/channels/10/permissions/2"))[0],
                             dict(type=0, allow=str(allow|1), deny=str(deny|2)))
            await task
        opts = dict(phase=1, type="tag", value="ye")
        choices = await self.command("blocklist", "add", kind=4, **opts)
        self.assertEqual(choices["choices"], [dict(name="yes", value="21")])
        await self.command("blocklist", "add", phase=1, type="tag", value="21")
        self.assertFalse((await self.command("blocklist", "add", kind=4, **opts))["choices"])
        await self.message("ok")
        await self.thread(applied_tags=["21"])
        self.assertEqual((await self.call("DELETE", "/channels/12"))[1], "Phase 1 blocklist: tag yes")
        await self.call("POST", "/users/@me/channels")
        await self.call("POST", "/channels/77/messages")
        await self.command("blocklist", "add", phase=1, type="word", value="foo,Foo,bar")
        await self.command("blocklist", "remove", phase=1, type="word", value="bad,bar")
        await self.command("setup", forum="new", role="2")
        self.assertIn("closed", (await self.command("status"))["content"])
        self.assertEqual(json.loads(self.path.read_text())["guilds"]["1"]["lists"]["1"],
                         dict(words=["foo"], tags=[]))
