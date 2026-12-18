import asyncio
import os
from pathlib import Path

import aiohttp

from .bot import Bot
from .config import Config
from .discord import Discord


async def main():
    env = Path(".env")
    if env.is_file():
        for line in env.read_text().splitlines():
            key, sep, value = line.strip().removeprefix("export ").partition("=")
            if sep and key.strip() in ("DISCORD_TOKEN", "DATA_FILE", "BSMP_CONFIG_B64"):
                os.environ.setdefault(key.strip(), value.strip().strip("'\""))
    token = os.getenv("DISCORD_TOKEN")
    if not token:
        raise SystemExit("DISCORD_TOKEN is not set (put it in .env)")
    pool = aiohttp.TCPConnector(limit=5, keepalive_timeout=60)
    async with aiohttp.ClientSession(connector=pool, timeout=aiohttp.ClientTimeout(total=20),
                                     headers={"User-Agent": "DiscordBot (https://github.com, 3.0)"}) as session:
        config = Config.load(os.getenv("BSMP_CONFIG_B64"))
        discord = Discord(session, token, community=bool(config))
        bot = Bot(discord.api, Path(os.getenv("DATA_FILE", "data.json")), config)
        await discord.run(bot.dispatch)


if __name__ == "__main__":
    asyncio.run(main())
