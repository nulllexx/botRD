"""Validate the Actions secret before replacing the running Discord bot."""

import http.client
import json
import os
import re


def normalize(value):
    token = value.strip().strip("'\"").strip()
    if token.lower().startswith("bot "):
        token = token[4:].strip()
    if not re.fullmatch(r"[A-Za-z0-9._-]+", token):
        raise SystemExit("::error::Set DISCORD_TOKEN to the bot token alone in Actions secrets.")
    return token


def validate(token):
    conn = http.client.HTTPSConnection("discord.com", timeout=15)
    try:
        conn.request("GET", "/api/v10/users/@me", headers={
            "Authorization": f"Bot {token}",
            "User-Agent": "DiscordBot (https://github.com, 3.0)",
        })
        response = conn.getresponse()
        if response.status == 401:
            raise SystemExit("::error::Discord rejected DISCORD_TOKEN. Update the Actions secret "
                             "using the current token from the Discord Developer Portal Bot page.")
        if response.status != 200:
            raise SystemExit(f"::error::Discord token check returned HTTP {response.status}. Deployment stopped.")
        if json.load(response).get("bot") is not True:
            raise SystemExit("::error::DISCORD_TOKEN must belong to a Discord bot.")
    except (OSError, http.client.HTTPException, ValueError):
        raise SystemExit("::error::Could not verify the token with Discord. Deployment stopped.") from None
    finally:
        conn.close()


if __name__ == "__main__":
    token = normalize(os.environ.get("DISCORD_TOKEN", ""))
    print(f"::add-mask::{token}", flush=True)
    validate(token)
    with open(os.environ["GITHUB_ENV"], "a", encoding="utf-8") as env:
        env.write(f"DISCORD_TOKEN={token}\n")
