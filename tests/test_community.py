import asyncio
import json
from server import Server


class Community(Server):
    community = True

    async def interact(self, name="", roles=(), custom="", channel="6", kind="staff", guild="1"):
        data = (dict(custom_id=custom, values=[kind]) if custom else
                dict(name=name, options=[dict(name=k, value=v) for k,v in
                     dict(member="300", duration=5, reason="test").items()]))
        await self.send("INTERACTION_CREATE", type=3 if custom else 2, guild_id=guild,
                        id="12", token="dummy", application_id="17", message=dict(id="44"),
                        member=dict(roles=roles, permissions="8" if name == "setupapplications" else "0",
                                    user=dict(id="88")), channel_id=channel, data=data)
        if guild == "1":
            reply = (await self.call("POST", "/interactions/12/dummy/callback"))[0]
            self.assertEqual(reply, dict(type=5, data=dict(flags=64)))

    async def result(self):
        return (await self.call("PATCH", "/webhooks/17/dummy/messages/@original"))[0]["content"]

    async def test_scope_and_panel(self):
        self.assertIn("/ban", (await self.command("help"))["content"])
        self.assertEqual(json.loads(self.path.read_text())["communityHash"], "17:db31d9b5cc9aa938")
        self.assertNotIn("/ban", (await self.command("help", gid="other"))["content"])
        await self.interact("setupapplications", guild="other")
        await self.interact("setupapplications")
        panel = (await self.call("POST", "/channels/6/messages"))[0]
        self.assertEqual(panel["components"][0]["components"][0]["custom_id"], "application_select")
        self.assertIn("posted", await self.result())

    async def test_forum(self):
        for text, reason in [("New THEME", "Wrong channel"), ("bad new theme", "blocklist")]:
            await self.message(text)
            await self.thread()
            self.assertIn(reason, (await self.call("DELETE", "/channels/12"))[1])
        await self.call("POST", "/users/@me/channels")
        await self.call("POST", "/channels/77/messages")
        await self.command("setup", forum="10", role="2")
        await self.message("New theme")
        await self.thread()
        self.assertIn("Wrong channel", (await self.call("DELETE", "/channels/12"))[1])

    async def test_tags(self):
        self.responses["GET", "/channels/12"] = 200, dict(parent_id="10", applied_tags=["41"])
        self.responses["GET", "/channels/12/messages/12"] = 200, dict(
            reactions=[dict(emoji=dict(name="⭐"), count=3)])
        for message in ["34", "12"]:
            await self.send("MESSAGE_REACTION_ADD", guild_id="1", channel_id="12",
                            emoji=dict(name="⭐"), user_id="99", message_id=message)
        await self.call("GET", "/channels/12")
        await self.call("GET", "/channels/12/messages/12")
        self.assertEqual((await self.call("PATCH", "/channels/12"))[0]["applied_tags"], ["41", "21"])
        for roles in [[], ["55"]]:
            await self.send("MESSAGE_CREATE", guild_id="1", id="123", channel_id="12", content="Denied T1",
                            member=dict(roles=roles), author=dict(id="99"))
        await self.call("GET", "/channels/12")
        self.assertEqual((await self.call("PATCH", "/channels/12"))[0]["applied_tags"], ["41", "22"])

    async def test_moderation(self):
        await self.interact("ban", ["2"])
        self.assertIn("permission", await self.result())
        self.responses["GET", "/guilds/1"] = 200, dict(owner_id="400",
            roles=[dict(id=str(n), position=n) for n in range(1,6)])
        self.responses["GET", "/guilds/1/members/100"] = 200, dict(roles=["5"])
        for name, method in [("kick", ""), ("kick", "DELETE"), ("mute", "PATCH"), ("ban", "PUT")]:
            self.responses["GET", "/guilds/1/members/300"] = 200, dict(roles=[] if method else ["3"])
            await self.interact(name, ["2","3"])
            paths = set()
            for _ in range(3):
                verb, path, *_ = await asyncio.wait_for(self.calls.get(), 3)
                self.assertEqual(verb, "GET")
                paths.add(path)
            self.assertEqual(paths, {"/guilds/1", "/guilds/1/members/100", "/guilds/1/members/300"})
            if not method:
                self.assertIn("hierarchy", await self.result())
                continue
            path = "/guilds/1/bans/300" if name == "ban" else "/guilds/1/members/300"
            self.assertEqual((await self.call(method, path))[1], "test")
            await self.call("POST", "/channels/5/messages")
            self.assertIn("Completed", await self.result())

    async def test_questionnaires(self):
        for kind, count in [("developer", 6), ("staff", 11), ("staff", 0)]:
            await self.interact(custom="application_select", kind=kind)
            if kind == "developer":
                await self.call("POST", "/users/@me/channels")
            await self.call("POST", "/channels/77/messages")
            # The first question and interaction confirmation can arrive in either order.
            calls = [await asyncio.wait_for(self.calls.get(), 3) for _ in range(2)]
            self.assertEqual({c[1] for c in calls}, {"/channels/77/messages", "/webhooks/17/dummy/messages/@original"})
            await self.interact(custom="application_select", kind=kind)
            self.assertIn("cancel", await self.result())
            for i in range(count or 1):
                if i:
                    await self.call("POST", "/channels/77/messages")
                await self.send("MESSAGE_CREATE", id="42", channel_id="77", author=dict(id="88"),
                                content="a"*1000 if count else "cancel")
            if count:
                questions = 0
                for _ in range(3):
                    post = (await self.call("POST", "/channels/7/messages"))[0]
                    questions += sum(f["name"].startswith("Q") for f in post["embeds"][0]["fields"])
                    if "components" in post:
                        break
                self.assertEqual(questions, count)
            dm = (await self.call("POST", "/channels/77/messages"))[0]
            self.assertIn("submitted" if count else "cancelled", dm["content"])
            await asyncio.sleep(.05)

    async def test_decisions(self):
        path = "/channels/7/messages/44"
        for decision, destination in [("accept", "8"), ("reject", "9")]:
            custom = "application_" + decision
            await self.interact(custom=custom, channel="7")
            self.assertIn("not authorized", await self.result())
            embed = dict(title="Staff Application | New Submission", fields=[dict(name="Applicant ID", value="42")])
            self.responses["GET", path] = 200, dict(author=dict(id="100"), embeds=[embed])
            await self.interact(custom=custom, channel="7", roles=["4"])
            await self.call("GET", path)
            await self.call("POST", f"/channels/{destination}/messages")
            self.assertEqual((await self.call("PATCH", path))[0]["components"], [])
            if decision == "accept":
                await self.call("POST", "/users/@me/channels")
            await self.call("POST", "/channels/77/messages")
            self.assertIn(decision, await self.result())
            embed["title"] = "Application | Processed"
            await self.interact(custom=custom, channel="7", roles=["4"])
            await self.call("GET", path)
            self.assertIn("already", await self.result())
