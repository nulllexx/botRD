import os
import subprocess
import tempfile
import unittest
from pathlib import Path

from server import Server


class Transport(Server):
    async def test_large_gateway_message(self):
        await self.message("a" * 100000 + " bad")
        await self.thread()
        await self.call("DELETE", "/channels/12")
        await self.call("POST", "/users/@me/channels")
        dm = (await self.call("POST", "/channels/77/messages"))[0]
        self.assertTrue(dm["content"].endswith("…"))
        self.assertLessEqual(len(dm["content"]), 2000)

    async def test_pool_and_rate_limit(self):
        path = "/channels/10/permissions/2"
        self.responses["PUT", path] = 429, {"retry_after": .25}
        await self.send("INTERACTION_CREATE", type=2, guild_id="1", id="12", token="dummy",
                        member=dict(user=dict(username="é")), data=dict(name="close"))
        body, reason, first = await self.call("PUT", path)
        self.assertEqual(reason, "Closed by é")
        await self.ws.send_json(dict(op=1))
        self.assertEqual((await self.packet())["d"], self.sequence)
        self.responses["PUT", path] = 204, None
        self.assertIs((await self.call("PUT", path))[2], first)
        await self.call("POST", "/interactions/12/dummy/callback")

    async def test_resume_and_invalid_session(self):
        await self.ws.send_json(dict(op=1))
        self.assertEqual((await self.packet())["d"], self.sequence)
        await self.ws.send_json(dict(op=7))
        packet = await self.packet()
        self.assertEqual(packet["op"], 6)
        self.assertEqual(packet["d"]["seq"], self.sequence)
        await self.ws.send_json(dict(op=9, d=False))
        self.assertEqual((await self.packet())["op"], 2)


class Startup(unittest.TestCase):
    def test_invalid_inputs(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "data.json"
            path.write_text("{bad")
            for token, config, expected in [("", "", "DISCORD_TOKEN"), ("fake", "invalid", "BSMP_CONFIG_B64"),
                                            ("fake", "", "settings")]:
                result = subprocess.run([Path("target/botrd").resolve()], cwd=tmp, timeout=5,
                                        env=dict(os.environ, DATA_FILE=str(path), DISCORD_TOKEN=token, BSMP_CONFIG_B64=config),
                                        capture_output=True, text=True)
                self.assertNotEqual(result.returncode, 0)
                self.assertIn(expected, result.stdout + result.stderr)
                self.assertEqual(path.read_text(), "{bad")
