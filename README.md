# botRD

[![Test, build and deploy botRD](https://github.com/nulllexx/botRD/actions/workflows/deploy.yml/badge.svg)](https://github.com/nulllexx/botRD/actions/workflows/deploy.yml)

A Discord forum, moderation and application bot compiled with Codon 0.20.9. The bot uses native Codon asyncio and JSON, with libcurl for REST and WebSocket traffic. The runtime image contains no Python interpreter.

## Run locally

Enable Message Content Intent in the Discord developer portal. Set `DISCORD_TOKEN` in the environment or in a local `.env` file using `.env.example` as a template.

Build from the repository root with Codon 0.20.9 on Linux, Make, a C++ linker and libcurl development files. Check that `curl --version` lists both `ws` and `wss`. The Docker build uses Ubuntu 26.04 on x86-64 and checks for WebSocket support.

```sh
make
./target/botrd
```

Run the binary from the project root so it can read `botrd/commands.json` and `botrd/community.json`. To use Docker with a local `.env` file instead, run

```sh
docker build -t botrd .
docker run --rm --env-file .env -e DATA_FILE=/data/data.json -v botrd-data:/data botrd
```

## Commands

| Command | What it does |
|---|---|
| `/help` | Shows a private command guide to the member who runs it |
| `/setup forum role` | Sets the forum channel to manage and the default members role |
| `/open phase:1\|2` | Lets the role create posts and reply, and turns on that phase's blocklist |
| `/close` | Makes the forum read-only for the role. No blocklist checks run while it's closed |
| `/status` | Shows the current state and both blocklists |
| `/blocklist add\|remove phase type value` | `type` is `word` or `tag`. You can add several words at once, separated by commas. Tags autocomplete |
| `/mute member duration reason` | Staff or administrators can time out a member for 1 to 40,320 minutes |
| `/kick member reason` | Staff or administrators can kick a member |
| `/ban member reason` | Moderators or administrators can ban a member without deleting message history |
| `/setupapplications` | Administrators can post the staff and developer application menu |

## Community features

The last four commands and automatic review run only in the guild configured by `BSMP_CONFIG_B64`. The first six commands are global. Without the configuration, local runs only start the original features.

- Member moderation checks both the acting member's and bot's role hierarchy, protects the server owner and logs successful actions to the moderation channel.
- Each applicant answers one question at a time by DM. Answers are limited to 1,000 UTF-16 units each. Type `cancel` to stop. After ten minutes without an answer or a bot restart, start again from the panel.
- Reviewers and administrators can accept or reject a submission. The bot archives the application in the corresponding channel, removes the buttons and DMs the applicant. Restrict access to all three application record channels.
- The configured suggestion forum independently removes misplaced season or theme suggestions, even when phase checks are off. Starter posts reaching the star threshold get the accepted tag. Staff and administrators can add the denied tag by replying with `denied t1`. Existing tags are preserved.
- Grant the bot access to the configured channels, message history, sending messages and embeds, thread management, channel permission management, and the moderation actions you intend to use. Put its role above members it should moderate. Post a new panel using `/setupapplications` when switching bot accounts.

## Phase blocklists

- Only **new posts** are checked. Replies never trigger the phase blocklist.
- A post is deleted right away if it has a blocked tag, or if its **title or body** contains a blocked word. Word matching ignores case and only matches whole words, so `ass` won't match `class`. Phrases match across any separator, so `free nitro` catches `free-nitro`. Entries with emoji or symbols, like `🍆` or `c++`, match anywhere in the text.
- The author gets a DM saying why, along with a copy of their text so they can repost. If their DMs are closed, the failure is only logged to the console.
- `/open` and `/close` only change View, Read History, Create Posts, Send in Posts and Reactions on the members role's permission overwrite. Everything else on it stays as it was.
  - Make sure `@everyone` (and any other role) doesn't grant Send in the forum, or members can still post through that role.

Settings are stored in `data.json` in the folder you run the bot from. Set `DATA_FILE` to keep it somewhere else. Existing Rust and Node settings carry over. The bot accepts both the original guild map and the newer `guilds` layout. It stops on malformed settings to avoid overwriting them.

## Performance notes

- **Tags and title** are checked as soon as Discord reports the new post, without contacting Discord again. Posts caught this way are deleted in a single request.
- **The post body** comes in over the bot's live connection to Discord. The bot pairs each new thread with its starter message. If the body hasn't arrived within 1 second, the bot fetches it from Discord instead.
- **Network usage** stays low with four reusable REST sessions and a separate gateway connection. The adapter in `botrd/curl.codon` uses libcurl multi so the gateway can keep sending heartbeats during REST requests. Idle HTTPS connections can expire. The next request then opens a new connection.
- **Blocklists** use cached tag lookups and a prefix tree for words and phrases. Symbol entries use substring searches, so their cost grows with the number of symbol entries.
- **Commands** are only re-registered with Discord when their definitions change.
- **Memory** is limited to 64 MiB by Compose. The bot parses gateway messages with Codon JSON and caches up to 512 early starter messages and 1,000 DM channel IDs.

## Deploy

`.github/workflows/deploy.yml` runs the tests on every push. On `main` it also builds the Docker image, pushes it to GHCR, and runs it on the server as its own compose project in `/home/useradmin/botrd/` (see `deploy/docker-compose.yml`). Settings live in `/home/useradmin/botrd/data/data.json`. The deploy fails, and prints the bot's logs, if the bot hasn't logged in to Discord within 30 seconds.

It needs these repository secrets: `REMOTE_HOST`, `REMOTE_USER`, `REMOTE_SSH_KEY` (the same ones the other RainDrippy deploys use) and `DISCORD_TOKEN` plus `BSMP_CONFIG_B64`. Use a single bot token for both systems. Keep local credentials in the ignored `.env` file.

`BSMP_CONFIG_B64` is one base64-encoded UTF-8 JSON object. The encoding keeps special characters intact through SSH and Compose. Treat the encoded value as sensitive. Include all of the following keys.

- String IDs for `GUILD_ID`, `STAFF_TEAM_ROLE_ID`, `MOD_ROLE_ID`, `APPLICATION_REVIEWER_ROLE_ID`, `MOD_LOG_CHANNEL_ID` and `FORUM_CHANNEL_ID`.
- String IDs for `APPLICATION_PANEL_CHANNEL_ID`, `APPLICATION_REVIEW_CHANNEL_ID`, `APPLICATION_ACCEPTED_CHANNEL_ID` and `APPLICATION_REJECTED_CHANNEL_ID`.
- Exact strings for `ACCEPTED_TAG_NAME`, `DENIED_TAG_NAME` and `STAR_EMOJI`, plus a positive integer for `REQUIRED_STARS`.

To update the secret, prepare the JSON outside the repository and run `base64 -w0 /path/to/config.json | gh secret set BSMP_CONFIG_B64` from the repository on Linux. Redeploy to apply changes.

## Tests

Run `docker build --target test .` to use the same toolchain as CI. To test locally with Codon installed, run

```sh
python3.14 -m venv .venv
.venv/bin/python -m pip install -r requirements.txt
make test PYTHON=.venv/bin/python
```

Python runs the loopback Discord simulator and the deployment token check. The tests compile a Codon driver that uses dummy credentials and connects only to the local simulator. They also exercise the production executable with invalid startup inputs.

## Apple silicon release

Run `bash scripts/build-macos.sh` on an ARM64 Mac with the prerequisites below to create `botrd-macos-arm64.tar.gz`. The Apple silicon build workflow also publishes this archive on main pushes and manual runs. Extract it with `tar -xzf botrd-macos-arm64.tar.gz` in a fresh directory. Linux Docker deployment remains independent.

Install Homebrew curl with WebSocket support on the build and runtime machines. Use Python 3.13 and Xcode command line tools to build. The script downloads the verified ARM64 Codon 0.20.9 compiler and bundles its runtime libraries. Run ./botrd-bin from the extracted directory with DISCORD_TOKEN and an external DATA_FILE.
