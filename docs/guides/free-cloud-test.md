# Free cloud test: run D2C OS on a server that never sleeps

Written 4 Dec 2026 for PRD 12. Goal: try the always-on runner on a free server for a week, before paying for anything. Check each provider's current free limits when you sign up, because they change.

## Which server

| Option | What you get | Cost | Catch |
|---|---|---|---|
| **Oracle Cloud Always Free** (pick this first) | Arm server (VM.Standard.A1.Flex), up to 2 cores and 12 GB memory, in Mumbai or Hyderabad | ₹0 | A card is held to check who you are. Popular regions often say "out of capacity". Free servers that sit idle can be taken back (see step 8). |
| AWS EC2 t4g.small, Mumbai | 2 cores, 2 GB | ₹0 on new-account credits, for up to 6 months | Ends when the credits end |
| Hetzner CX23 (paid fallback) | 2 cores, 4 GB, Europe | About €6 a month | Not free. Simplest sign-up. |
| Google e2-micro, Azure B1s | 1 GB memory | ₹0 | Too small for DuckDB plus Claude. Google's free one is US-only. |
| Render, Koyeb, Railway, HF Spaces free tiers | App hosting | ₹0 | They sleep when idle, so they cannot run timers 24/7 |

## Steps (Oracle)

**1. Sign up** at oracle.com/cloud/free. Pick **India South (Hyderabad)** or **India West (Mumbai)** as the home region. You cannot change it later. You sign up and enter the card yourself.

**2. Make the server.** Compute > Instances > Create.
- Image: **Ubuntu 24.04**.
- Shape: **VM.Standard.A1.Flex**, 2 OCPU, 12 GB memory. It should show the "Always Free eligible" label.
- Add your SSH public key (or let it make one and download it).
- If it says "out of capacity", try another availability domain, or try again later in the day.

**3. Log in** from your laptop:

```powershell
ssh ubuntu@<server-ip>
```

**4. Install the basics** (on the server):

```bash
sudo apt update && sudo apt install -y git python3-venv python3-pip
curl -fsSL https://claude.ai/install.sh | bash
```

**5. Sign Claude in, the normal way.** Run `claude`, then type `/login`. It prints a link. Open it on your phone or laptop, sign in, and paste the code back. Do **not** use `claude setup-token`: a sign-in made that way loads no connectors, and the Meta and Shopify pulls need them. Check that the connectors are there with `claude mcp list`.

**6. Copy the app and the brand folders.**

```bash
git clone https://github.com/KevCode-Absurd/ai-blocks-ecom-os.git
cd ai-blocks-ecom-os && python3 -m venv .venv && .venv/bin/pip install -e .
```

Then copy each brand folder from the laptop. It holds the database and the `.env`, so copy it over SSH, never through GitHub:

```powershell
scp -r clients/<brand> ubuntu@<server-ip>:~/ai-blocks-ecom-os/clients/
```

**7. Start the runner.** One line per brand, every 5 minutes (`crontab -e` on the server):

```
*/5 * * * * cd ~/ai-blocks-ecom-os && .venv/bin/python -m core.alwayson tick clients/<brand> >> clients/<brand>/outputs/alwayson/tick.log 2>&1
```

The tick fires whatever is due: the quick refresh, the nightly close and the 9:00 brief. It sends nothing until sending is switched on for that brand.

**8. Keep it from being taken back.** Oracle can reclaim an Always Free server that stays nearly idle for 7 days. This runner is light, so that can happen. Upgrading the account to **Pay As You Go** stops reclaiming, and you still pay nothing while you stay inside the free limits. Set a budget alert at ₹1 to be sure.

**9. Open the console** through an SSH tunnel. It stays private, with no open port:

```powershell
ssh -L 8841:localhost:8841 ubuntu@<server-ip>
```

Start the console on the server, then open http://localhost:8841 on the laptop.

## Before you switch off the laptop runner

- Run the laptop and the server side by side for 2 nights. Compare yesterday's numbers on both.
- Only one of them may send email. Keep sending off on the server until the numbers match.
- Back up each brand folder every night (a cron line that copies `clients/<brand>/warehouse.duckdb` to Oracle Object Storage, which is also free up to 20 GB).
