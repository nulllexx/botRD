import asyncio
import logging
import random
import sys
from urllib.parse import quote

import aiohttp
import msgspec

API = "https://discord.com/api/v10"
GATEWAY = "wss://gateway.discord.gg"
INTENTS = 1 | (1 << 9) | (1 << 15)


class Envelope(msgspec.Struct):
    op: int
    s: int | None = None
    t: str | None = None
    d: msgspec.Raw = msgspec.Raw(b"null")


decode = msgspec.json.Decoder(Envelope).decode


class DiscordError(Exception):
    def __init__(self, status, message):
        self.status = status
        super().__init__(f"Discord HTTP {status} — {message}")


class Discord:
    def __init__(self, session, token, community=False):
        # Guild reactions and direct messages
        self.intents = INTENTS | ((1 << 10) | (1 << 12) if community else 0)
        self.session = session
        self.token = token
        self.resume = None
        self.seq = None

    async def api(self, method, path, body=None, reason=None):
        headers = {"Authorization": f"Bot {self.token}"}
        if reason:
            headers["X-Audit-Log-Reason"] = quote(reason, safe="")
        for attempt in range(4):
            async with self.session.request(method, API + path, headers=headers,
                                            json=body, allow_redirects=False) as response:
                raw = await response.read()
                status = response.status
            if 200 <= status < 300:
                return msgspec.json.decode(raw) if raw else None
            try:
                error = msgspec.json.decode(raw)
            except msgspec.DecodeError:
                error = {}
            if status != 429 or attempt == 3:
                raise DiscordError(status, error.get("message", "Request failed"))
            await asyncio.sleep(min(600, error.get("retry_after", 1)) + 0.05)

    async def connection(self, dispatch):
        base = self.resume[1] if self.resume else GATEWAY
        async with self.session.ws_connect(base.rstrip("/") + "/?v=10&encoding=json",
                                           max_msg_size=16 << 20) as ws:
            loop = asyncio.get_running_loop()
            deadline = loop.time() + 20
            interval = None
            acked = True
            while True:
                if loop.time() >= deadline:
                    if not interval or not acked:
                        await ws.close(code=4000)
                        return 4000
                    await ws.send_json({"op": 1, "d": self.seq})
                    acked = False
                    deadline = loop.time() + interval
                try:
                    frame = await ws.receive(timeout=max(0.001, deadline - loop.time()))
                except TimeoutError:
                    continue
                if frame.type != aiohttp.WSMsgType.TEXT:
                    return ws.close_code or 1006
                event = decode(frame.data)
                if event.s is not None:
                    self.seq = event.s
                if event.op == 0:
                    try:
                        if event.t == "READY":
                            ready = msgspec.json.decode(event.d)
                            self.resume = ready["session_id"], ready["resume_gateway_url"]
                        dispatch(event.t, event.d)
                    except Exception:
                        logging.exception("Failed to process %s", event.t)
                elif event.op == 1:
                    await ws.send_json({"op": 1, "d": self.seq})
                elif event.op in (7, 9):
                    if event.op == 9 and not msgspec.json.decode(event.d):
                        self.resume = None
                    await ws.close(code=4000)
                    return 4000
                elif event.op == 10:
                    interval = msgspec.json.decode(event.d)["heartbeat_interval"] / 1000
                    deadline = loop.time() + random.random() * interval
                    if self.resume:
                        await ws.send_json({"op": 6, "d": {
                            "token": self.token, "session_id": self.resume[0], "seq": self.seq}})
                    else:
                        self.seq = None
                        await ws.send_json({"op": 2, "d": {
                            "token": self.token, "intents": self.intents,
                            "properties": {"os": sys.platform, "browser": "botrd", "device": "botrd"}}})
                elif event.op == 11:
                    acked = True

    async def run(self, dispatch):
        while True:
            try:
                code = await self.connection(dispatch)
            except (aiohttp.ClientError, OSError, msgspec.DecodeError) as exc:
                logging.warning("Gateway connection failed (%s)", exc)
                code = 1006
            if code in (4004, 4010, 4011, 4012, 4013, 4014):
                hint = {
                    4004: " Discord rejected DISCORD_TOKEN. Check the current bot token in Actions secrets.",
                    4014: " Enable Message Content Intent.",
                }.get(code, "")
                raise SystemExit(f"Fatal gateway close {code}.{hint}")
            if code in (4007, 4009):
                self.resume = None
            logging.warning("Gateway closed (%s), reconnecting", code)
            await asyncio.sleep(random.uniform(1, 5))
