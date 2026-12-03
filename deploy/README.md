# Ways to run AI Blocks D2C OS

| Folder | Way | For |
|---|---|---|
| `tunnel/` | A web app on your own computer, opened through a Cloudflare Tunnel | An owner or agency who wants it on a phone or shared with a team, but kept on their own computer |
| `server/` | Your own server: Docker, or a plain Linux box with systemd, with Caddy for https | An agency that wants it always on |
| (no folder) | The Windows desktop app | A founder on one laptop. See `INSTRUCTIONS.md`, part C |

Step by step for each: `INSTRUCTIONS.md` in the pack's top folder. In every way, the console can be reached only
from `127.0.0.1` on the machine it runs on, every visitor from outside signs in with the brand's console password or a personal link, and the AI
runs on the owner's Claude plan, never on an API key.
