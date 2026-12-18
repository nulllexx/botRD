"""A loopback Discord server exercising the compiled Codon bot."""
import asyncio
import base64
import json
import tempfile
import unittest
from pathlib import Path
from urllib.parse import unquote

from aiohttp import web
from aiohttp.test_utils import TestServer

CONFIG = dict(GUILD_ID="1", STAFF_TEAM_ROLE_ID="2", MOD_ROLE_ID="3",
              APPLICATION_REVIEWER_ROLE_ID="4", MOD_LOG_CHANNEL_ID="5",
              APPLICATION_PANEL_CHANNEL_ID="6", APPLICATION_REVIEW_CHANNEL_ID="7",
              APPLICATION_ACCEPTED_CHANNEL_ID="8", APPLICATION_REJECTED_CHANNEL_ID="9",
              FORUM_CHANNEL_ID="10", ACCEPTED_TAG_NAME="yes", DENIED_TAG_NAME="no",
              STAR_EMOJI="⭐", REQUIRED_STARS=3)


class Server(unittest.IsolatedAsyncioTestCase):
    community = False

    async def asyncSetUp(self):
        self.calls = asyncio.Queue()
        self.packets = asyncio.Queue()
        self.responses = {}
        self.sequence = 0
        app = web.Application()
        app.router.add_get("/", self.gateway)
        app.router.add_route("*", "/{path:.*}", self.rest)
        self.server = TestServer(app)
        await self.server.start_server()
        self.addAsyncCleanup(self.server.close)
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.path = Path(tmp.name) / "data.json"
        self.path.write_text(json.dumps({"1": dict(forumId="10", roleId="2", phase=1,
                                                  lists={"1": dict(words=["bad"])})}))
        self.process = await asyncio.create_subprocess_exec(
            "target/driver", str(self.server.port), str(self.path),
            base64.b64encode(json.dumps(CONFIG).encode()).decode() if self.community else "")
        self.addAsyncCleanup(self.stop)
        packet = await self.packet()
        self.assertEqual(packet["op"], 2)
        self.assertEqual(packet["d"]["token"], "dummy")
        await self.ready()
        self.commands = (await self.call("PUT", "/applications/17/commands"))[0]
        if self.community:
            for _ in range(4):
                await self.call("POST", "/applications/17/guilds/1/commands")
        channel = dict(id="10", type=15, available_tags=[dict(id="21", name="yes"), dict(id="22", name="no")],
                       permission_overwrites=[dict(id="2", allow="1", deny="2")])
        await self.send("GUILD_CREATE", id="1", owner_id="400", roles=[dict(id="55", permissions="8")],
                        channels=[channel])

    async def stop(self):
        if self.process.returncode is None:
            self.process.terminate()
        await self.process.wait()

    async def ready(self):
        await self.send("READY", session_id="session", resume_gateway_url=f"ws://127.0.0.1:{self.server.port}",
                        user=dict(id="100", username="test"), application=dict(id="17"))

    async def gateway(self, request):
        self.ws = web.WebSocketResponse()
        await self.ws.prepare(request)
        await self.ws.send_json(dict(op=10, d=dict(heartbeat_interval=40000)))
        async for message in self.ws:
            packet = message.json()
            if packet["op"] == 1:
                await self.ws.send_json(dict(op=11))
            self.packets.put_nowait(packet)
        return self.ws

    async def rest(self, request):
        raw = await request.read()
        body = json.loads(raw) if raw else None
        reason = request.headers.get("X-Audit-Log-Reason", "")
        self.calls.put_nowait((request.method, request.path, body, reason, request.transport))
        if request.headers.get("Authorization") != "Bot dummy":
            return web.Response(status=401)
        status, response = self.responses.get((request.method, request.path), (200, {"id": "77"}))
        if status == 204:
            return web.Response(status=204)
        return web.json_response(response, status=status)

    async def packet(self):
        return await asyncio.wait_for(self.packets.get(), 7)

    async def send(self, event, **data):
        self.sequence += 1
        await self.ws.send_json(dict(op=0, t=event, d=data, s=self.sequence))

    async def call(self, method, path):
        verb, actual, body, reason, transport = await asyncio.wait_for(self.calls.get(), 3)
        self.assertEqual((verb, actual), (method, path))
        return body, unquote(reason), transport

    async def command(self, name, sub="", kind=2, gid="1", **opts):
        options = [dict(type=3, name=k, value=v) for k,v in opts.items()]
        if sub:
            options = [dict(name=sub, type=1, options=options)]
        await self.send("INTERACTION_CREATE", type=kind, guild_id=gid, id="12", token="dummy",
                        data=dict(name=name, options=options))
        return (await self.call("POST", "/interactions/12/dummy/callback"))[0]["data"]

    async def thread(self, key="12", **opts):
        data = dict(id=key, guild_id="1", parent_id="10", owner_id="200", newly_created=True, name="ok")
        await self.send("THREAD_CREATE", **(data | opts))

    async def message(self, content="bad", key="12"):
        await self.send("MESSAGE_CREATE", id=key, channel_id=key, guild_id="1", content=content)
