# Run it as a web app through a Cloudflare Tunnel

The app keeps running on your own computer. A Cloudflare Tunnel gives it an https link, so you can open it on your
phone or share it with your team. The console itself only listens on `127.0.0.1` (this computer). Nothing on your
network can reach it directly, and you open no ports on your router. The tunnel is the only way in, and every
visitor has to sign in.

## What you need

- The pack installed (`setup.cmd` on Windows, `bash setup.sh` on Mac or Linux) and at least one brand set up.
- `cloudflared`, Cloudflare's small tunnel program:
  - Windows: `winget install --id Cloudflare.cloudflared`
  - Mac: `brew install cloudflared`
  - Linux: the package from https://developers.cloudflare.com/cloudflare-one/connections/connect-networks/downloads/
- For a fixed address (the named tunnel below): a free Cloudflare account and a domain that uses Cloudflare.

## Try it: a quick tunnel (2 minutes)

```
powershell -ExecutionPolicy Bypass -File deploy\tunnel\start-tunnel.ps1     # Windows
bash deploy/tunnel/start-tunnel.sh                                           # Mac or Linux
```

The script:

1. Checks that the active brand has a **console password**. If not, it asks you to set one (10 or more characters,
   typed twice, never shown). It runs `python -m core.console.access password clients/<brand>` for you.
2. Starts the console on `http://127.0.0.1:8767` if it is not already running.
3. Runs `cloudflared tunnel --url http://127.0.0.1:8767` and prints a link like
   `https://some-words.trycloudflare.com`. Open it on your phone and sign in with the password.

A quick tunnel is for trying it. Its link changes every time you start it, and anyone who has the link can reach the
sign-in page. Use a named tunnel with Cloudflare Access for real use.

## For real use: a named tunnel with Cloudflare Access (20 minutes, once)

1. Sign in to Cloudflare from this computer: `cloudflared tunnel login` (a browser opens; pick your domain).
2. Make the tunnel: `cloudflared tunnel create aib-d2c`. It prints the tunnel ID and writes a credentials file in
   your `.cloudflared` folder. That file is a secret: never put it in the pack folder or send it to anyone.
3. Give it an address: `cloudflared tunnel route dns aib-d2c d2c.example.com` (use your own domain).
4. Copy `deploy/tunnel/config.yml.example` to `deploy/tunnel/config.yml` and fill in the tunnel name, the
   credentials file path and the address.
5. Put **Cloudflare Access** in front, so only people you name can even see the sign-in page. In the Cloudflare
   dashboard: Zero Trust, then Access, then Applications, then Add an application, then Self-hosted. Set the
   application domain to `d2c.example.com`. Add a policy that allows only your team's email addresses (or your
   company's email domain). Access sends each person a one-time code by email before they reach the console.
6. Start it: `start-tunnel.ps1 -Named aib-d2c` (Windows) or `bash deploy/tunnel/start-tunnel.sh --named aib-d2c`.

To keep the tunnel running after a restart, install it as a service: `cloudflared service install` (see
Cloudflare's guide for your system). Keep the console running too: on Windows, leave `open-console.cmd` open or use
the desktop app; on Mac or Linux, use `deploy/server/aib-console.service` or a login item.

## Passwords and people

- **One password per brand.** The password lives in that brand's folder (`clients/<brand>/.console_password.json`,
  stored only as a hash). In an agency install, set one for every brand. The console shows one brand at a time, and
  switching brands switches it for everyone. Whoever opens the link signs in to the brand that is active. A brand with
  no password locks everyone on the link out, which is the safe way to fail.
- **Set or change it:** `python -m core.console.access password clients/<brand>` (add `--role editor` or
  `--role viewer` to sign people in with less than owner rights). Changing it signs everyone out.
- **Turn it off:** `python -m core.console.access password clients/<brand> --off`.
- **Personal links** are better than a shared password for a team: each person gets their own link and role
  (Viewer, Editor, Agent guide, Owner), and you can remove one person without touching the others. Make them on the
  console's People screen.
- Sign-in tries are limited (8 per 10 minutes per address), sessions last 30 days, and cookies are marked secure on
  https.

## Never

- Never start the console with `--host 0.0.0.0` for a tunnel. The tunnel connects from this computer, so
  `127.0.0.1` is all it needs.
- Never share a quick-tunnel link in a public place.
- Never put a key, a token or the tunnel's credentials file in chat, email or the pack folder.

## If something goes wrong

| What you see | Fix |
|---|---|
| "cloudflared is not installed" | Install it (above), open a new terminal window, run the script again |
| The link shows "Sign in" but the password fails | The console is on another brand. Check the brand menu, or set that brand's password |
| The link says the tunnel is down | The script window was closed. Run it again (a quick tunnel gets a new link) |
| The console did not start | Run `open-console.cmd` or `bash open-console.sh` to see the error |
| Cloudflare Access keeps asking for a code | That is normal once per session. Check the person's email is in the policy |
