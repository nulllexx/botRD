import unittest
from unittest.mock import patch

import aiohttp
from aiohttp import web
from aiohttp.test_utils import TestServer
import msgspec

from botrd.discord import Discord


class Transport(unittest.IsolatedAsyncioTestCase):
    async def test_pool_and_rate_limit(self):
        connections = []

        async def handler(request):
            connections.append(request.transport)
            if len(connections) == 1:
                return web.json_response({"retry_after": 0}, status=429)
            return web.json_response({"reason": request.headers.get("X-Audit-Log-Reason")})

        app = web.Application()
        app.router.add_get("/gateway", handler)
        async with TestServer(app) as server, aiohttp.ClientSession() as session:
            client = Discord(session, "dummy")
            with patch("botrd.discord.API", str(server.make_url("/")).rstrip("/")):
                result = await client.api("GET", "/gateway", reason="a é")
                self.assertEqual(result["reason"], "a%20%C3%A9")
                await client.api("GET", "/gateway")
        self.assertEqual(len(connections), 3)
        self.assertEqual(len(set(connections)), 1)

    async def test_resume_and_invalid_session(self):
        packets = []
        events = []

        async def gateway(request):
            ws = web.WebSocketResponse()
            await ws.prepare(request)
            await ws.send_json({"op": 10, "d": {"heartbeat_interval": 40000}})
            packets.append(await ws.receive_json())
            if len(packets) == 1:
                await ws.send_json({"op": 0, "t": "READY", "s": 7, "d": {
                    "session_id": "session", "resume_gateway_url": url}})
                await ws.send_json({"op": 1, "d": None})
                packets.append(await ws.receive_json())
                await ws.send_json({"op": 7, "d": None})
            else:
                await ws.send_json({"op": 9, "d": False})
            await ws.receive()
            return ws

        def dispatch(name, raw):
            events.append((name, msgspec.json.decode(raw)["session_id"]))

        app = web.Application()
        app.router.add_get("/", gateway)
        async with TestServer(app) as server, aiohttp.ClientSession() as session:
            url = str(server.make_url("/").with_scheme("ws"))
            client = Discord(session, "dummy")
            with patch("botrd.discord.GATEWAY", url), patch("botrd.discord.random.random", return_value=0.5):
                await client.connection(dispatch)
                await client.connection(dispatch)
            self.assertIsNone(client.resume)
        self.assertEqual(events, [("READY", "session")])
        self.assertEqual([p["op"] for p in packets], [2, 1, 6])
        self.assertEqual(packets[2]["d"]["seq"], 7)
