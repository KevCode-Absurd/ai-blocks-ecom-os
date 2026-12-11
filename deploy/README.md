# Ways to run AI Blocks D2C OS

| Folder | Way | For |
|---|---|---|
| `cloudflare/` | Cloudflare Containers + R2 (scale-to-zero HTTPS Web App + 3h/nightly crons) | Agencies & founders wanting a managed 24/7 Web App (~$5–$7/mo) |
| `vps/` | Portable 24/7 Docker Compose (Hetzner / Oracle Free + Cloudflare Tunnel) | Always-on self-hosting with zero cold starts |
| `server/` | Your own Linux server: Docker or systemd with Caddy auto-HTTPS | Teams managing their own bare-metal or VM infrastructure |
| `tunnel/` | Local console on your computer exposed through a Cloudflare Tunnel | Sharing your local console securely on phone or with a team |
| (no folder) | Windows Desktop App (`dist/AIBlocks-D2C-Town/AI Blocks D2C Town.exe`) | Solo founder or media buyer running locally ($0/mo hosting) |

All MCP syncs and ad actions run through **Direct Python MCP** by default (zero AI token cost). AI jobs (Comms Agent, Creative analysis, Brand Brain, Atlas AI) can use OpenAI, Google Gemini, DeepSeek, any OpenAI-compatible API, or Claude (plan or API) via **Settings > Workspace > Notifications, approval channels & AI models**.
