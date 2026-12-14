"""python -m core.act <command> <brand> ...

    daily       <brand> [--no-sync] [--send]           the daily run (sync, rules, checks, route every ticket)
    autonomy    <brand>                                 show the control mode and the dial per action
    autonomy    <brand> --control-mode approve --by owner --why "..."
    autonomy    <brand> --set pause auto --by owner --why "..."     (ask | auto | never)
    card        <brand> <ticket>                        preview the approval card for every channel
    deploy      <brand> <ticket> [--by owner]           run the gates and make (or dry-run, or queue) the change
    receipt     <brand> <ticket> receipt.json live_after.json      after the AI ran a queued connector write
    undo        <brand> <ticket> --by owner             put the before-state back (its own approved write)
    reconcile   <brand>                                 compare saved Meta totals (meta/incoming/reconcile_*.json)
    placements  <brand>                                 the brand's placement review against break-even
    structure   <brand>                                 consolidation and creative-diversity checks
    early-read  <brand>                                 train and score the early-read model
    serve       <brand> [--port 8787]                   approval endpoint for Slack, WhatsApp, Teams and email links
    mail-check  <brand>                                 log in to the agent mailbox (send + read), send nothing
    send-batch  <brand> [--send]                        the owner's approval email (outbox only unless --send)
    inbox       <brand> [--eml reply.eml]               read replies to approval emails
"""

from __future__ import annotations

import argparse
import json
import sys
from datetime import date
from pathlib import Path

from core.act import approvals, autonomy, deploy, early_read, launch_defaults, notify, reconcile, refresh, structure
from core.engine.currency import brand_currency

REPO = Path(__file__).resolve().parents[2]


def _root(b: str) -> Path:
    p = Path(b)
    return p if p.exists() else REPO / "clients" / b


def _con(root: Path):
    from core.memory.warehouse import connect, init_schema
    con = connect(root / "warehouse.duckdb")
    init_schema(con)
    return con


def _tickets(root: Path) -> dict:
    p = root / "outputs" / "act" / "tickets.json"
    if not p.exists():
        p = root / "outputs" / "decision-planner" / "tickets.json"
    tk = json.loads(p.read_text(encoding="utf-8")) if p.exists() else []
    tk = tk.get("tickets", tk) if isinstance(tk, dict) else tk
    return {t["ticket_id"]: t for t in tk}


def _p(x) -> None:
    sys.stdout.reconfigure(encoding="utf-8")
    print(json.dumps(x, indent=2, ensure_ascii=False, default=str))


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(prog="python -m core.act")
    ap.add_argument("cmd")
    ap.add_argument("brand")
    ap.add_argument("rest", nargs="*")
    ap.add_argument("--no-sync", action="store_true")
    ap.add_argument("--send", action="store_true")
    ap.add_argument("--set", nargs=2, metavar=("ACTION", "MODE"))
    ap.add_argument("--control-mode")
    ap.add_argument("--by", default="owner")
    ap.add_argument("--why", default="")
    ap.add_argument("--port", type=int, default=8787)
    ap.add_argument("--today")
    ap.add_argument("--eml", help="inbox: read one saved reply (.eml) instead of the mailbox")
    a = ap.parse_args(argv)
    root = _root(a.brand)
    today = date.fromisoformat(a.today) if a.today else date.today()

    if a.cmd == "daily":
        r = refresh.run(root, today=today, do_sync=not a.no_sync, send=a.send)
        sys.stdout.reconfigure(encoding="utf-8")
        print((root / "outputs" / "act" / "daily_run.md").read_text(encoding="utf-8"))
        return 0 if r["steps"]["rules"]["ok"] else 1
    con = _con(root)
    try:
        if a.cmd == "autonomy":
            if a.control_mode:
                _p(autonomy.set_control_mode(con, a.control_mode, by=a.by, why=a.why))
            if a.set:
                _p(autonomy.set_mode(con, a.set[0], a.set[1], by=a.by, why=a.why))
            _p(autonomy.current(con))
        elif a.cmd == "card":
            t = _tickets(root)[a.rest[0]]
            c = notify.card(t, "preview", brand_currency(root))
            cfg = {"link_base_url": "https://approvals.example", "slack_channel_id": "C0PREVIEW"}
            e = {"APPROVAL_LINK_SECRET": "preview"}
            _p({"card": c, "slack": notify.slack(c, cfg["slack_channel_id"]),
                "teams": notify.teams(c, cfg["link_base_url"], "preview"), "whatsapp": notify.whatsapp(c, "<owner number>"),
                "email": notify.email(c, cfg["link_base_url"], e["APPROVAL_LINK_SECRET"])})
        elif a.cmd == "deploy":
            t = _tickets(root)[a.rest[0]]
            from core.engine.workspace import Workspace
            from core.connect import connections
            ws = Workspace(root)
            acct = connections.load(root)["meta"].get("account_id", "")
            cfg = refresh.settings(root)
            prep = deploy.prepare(con, root, t, refresh.live_entity(con, t.get("level", "campaign"), t["entity_id"]), acct,
                                  brain=ws.brain(), today=str(today), preset=launch_defaults.load(root),
                                  dry_run=bool(cfg["dry_run"]))
            ex = None
            if cfg["route"] == "token" and not cfg["dry_run"]:
                ex = deploy.ApiExecutor(refresh.env(root)["META_WRITE_TOKEN"])
            _p({"prepared": {k: v for k, v in prep.items() if k != "validator"},
                "result": deploy.execute(con, root, prep, dry_run=cfg["dry_run"], executor=ex, actor=a.by,
                                         entity_name=t.get("entity_name"))})
        elif a.cmd == "receipt":
            rc = json.loads(Path(a.rest[1]).read_text(encoding="utf-8"))
            live = json.loads(Path(a.rest[2]).read_text(encoding="utf-8"))
            _p(deploy.record_receipt(con, root, a.rest[0], rc, live))
        elif a.cmd == "undo":
            rec = deploy.executed_record(con, a.rest[0])
            if not rec:
                print(f"{a.rest[0]} was never executed")
                return 1
            ut = deploy.undo_ticket(rec)
            if ut["action"] == "noop":
                _p({"undo": "nothing to put back", **ut})
                return 0
            approvals.record(con, ut["ticket_id"], "approved", a.by, "undo", why=f"undo of {a.rest[0]}")
            _p({"undo_ticket": ut, "next": f"python -m core.act deploy {a.brand} {ut['ticket_id']} (after saving it)"})
            p = root / "outputs" / "act" / "tickets.json"
            tk = json.loads(p.read_text(encoding="utf-8")) if p.exists() else []
            p.write_text(json.dumps(tk + [ut], indent=2, ensure_ascii=False), encoding="utf-8")
        elif a.cmd == "reconcile":
            inc = root / "meta" / "incoming"
            got = {}
            for f in sorted(inc.glob("reconcile_*.json")):
                key = f.stem.removeprefix("reconcile_").split("_p")[0]
                got[key] = reconcile.meta_totals_from_incoming(json.loads(f.read_text(encoding="utf-8")))
            _p(reconcile.run(root, con, got, today))
        elif a.cmd == "placements":
            from core.engine.workspace import Workspace
            be = refresh._breakeven(root, Workspace(root).brain())
            _p(launch_defaults.placement_review(con, launch_defaults.load(root), be))
        elif a.cmd == "structure":
            _p({"consolidation": structure.consolidation(con, today), "diversity": structure.diversity(con, root)})
        elif a.cmd == "early-read":
            from core.engine.workspace import Workspace
            be = refresh._breakeven(root, Workspace(root).brain())
            df = early_read.launches(con, be)
            info = early_read.train(df)
            _p({**{k: v for k, v in info.items() if not k.startswith("_")}, "live": early_read.score_live(con, df, info, today)})
        elif a.cmd == "send-batch":
            # every ticket from the last daily run that waits on the owner, in one email (outbox only unless --send)
            st = json.loads((root / "outputs" / "act" / "daily_run.json").read_text(encoding="utf-8"))
            tk = _tickets(root)
            items = [(tk[r["ticket_id"]], r["why"]) for r in st.get("tickets", [])
                     if r.get("route") == "ask_owner" and r["ticket_id"] in tk and not approvals.decided(con, r["ticket_id"])]
            _p(notify.send_batch(root, items, refresh.env(root), dry_run=not a.send))
        elif a.cmd == "inbox":
            e, cfg = refresh.env(root), notify.load_config(root)
            if a.eml:
                _p(approvals.handle_email_reply(con, root, Path(a.eml).read_bytes(), cfg, e.get("APPROVAL_LINK_SECRET", "")))
            else:
                _p(approvals.poll_imap(con, root, e, cfg))
        elif a.cmd == "mail-check":
            _p(notify.mail_check(refresh.env(root)))
        elif a.cmd == "serve":
            con.close()
            con = None
            serve(root, a.port)
        else:
            ap.error(f"unknown command {a.cmd}")
    finally:
        if con is not None:
            con.close()
    return 0


def serve(root: Path, port: int) -> None:
    """One small endpoint for all four channels. Put it behind https (a tunnel or the hosted console in Phase 10)."""
    from http.server import BaseHTTPRequestHandler, HTTPServer
    from urllib.parse import parse_qs, urlparse
    e = refresh.env(root)
    cfg = notify.load_config(root)

    class H(BaseHTTPRequestHandler):
        def _reply(self, r: dict) -> None:
            self.send_response(r.get("status", 200))
            self.send_header("Content-Type", "text/plain; charset=utf-8")
            self.end_headers()
            self.wfile.write((r.get("message") or json.dumps(r)).encode())

        def do_GET(self):
            u = urlparse(self.path)
            q = parse_qs(u.query)
            if u.path == "/whatsapp" and q.get("hub.verify_token", [""])[0] == e.get("WHATSAPP_VERIFY_TOKEN"):
                return self._reply({"status": 200, "message": q.get("hub.challenge", [""])[0]})
            if u.path == "/approve" and "t" in q:
                tok = q["t"][0]
                html = (f"<form method=post action='/approve?t={tok}'>Your work email: <input name=who required>"
                        "<button>Confirm</button></form>")
                self.send_response(200)
                self.send_header("Content-Type", "text/html; charset=utf-8")
                self.end_headers()
                return self.wfile.write(html.encode())
            self._reply({"status": 404, "message": "not found"})

        def do_POST(self):
            body = self.rfile.read(int(self.headers.get("Content-Length") or 0))
            u = urlparse(self.path)
            con = _con(root)
            try:
                if u.path == "/slack":
                    r = approvals.handle_slack(con, body, dict(self.headers), e["SLACK_SIGNING_SECRET"],
                                               cfg.get("slack_approvers", []), _tickets(root), root=root)
                    bot = {"Authorization": f"Bearer {e.get('SLACK_BOT_TOKEN', '')}"}
                    if r.get("open_modal"):   # Reject: ask why first (the trigger is valid for 3 seconds)
                        try:
                            notify._post("https://slack.com/api/views.open", r.pop("open_modal"), bot)
                        except Exception:
                            pass
                    if r.get("slack_reply") and str(r.get("response_url", "")).startswith("https://hooks.slack.com/"):
                        try:   # swap the card for the decided one (buttons gone), so nobody taps a stale card
                            notify._post(r["response_url"], r["slack_reply"], {})
                        except Exception:
                            pass
                    tr = r.pop("thread_reply", None)
                    if tr and tr.get("channel"):   # the reason was saved: say so under the card
                        try:
                            notify._post("https://slack.com/api/chat.postMessage",
                                         {k: v for k, v in tr.items() if v}, bot)
                        except Exception:
                            pass
                elif u.path == "/whatsapp":
                    r = approvals.handle_whatsapp(con, body, dict(self.headers), e["WHATSAPP_APP_SECRET"],
                                                  cfg.get("whatsapp_approver_hashes", []), _tickets(root), root)
                    if r.get("status") != 401:
                        approvals.note_whatsapp_inbound(root, body)   # opens the 24-hour window for reply buttons
                elif u.path == "/approve":
                    who = parse_qs(body.decode()).get("who", [""])[0].strip().lower()
                    allowed = [x.lower() for x in cfg.get("link_approvers", [])]
                    if who not in allowed:
                        r = {"status": 403, "message": "not on this brand's approver list"}
                    else:
                        r = approvals.handle_link(con, parse_qs(u.query)["t"][0], e["APPROVAL_LINK_SECRET"], who,
                                                  cfg.get("channel") or "email")
                else:
                    r = {"status": 404, "message": "not found"}
            finally:
                con.close()
            self._reply(r)

    print(f"approvals for {root.name} on :{port} (/slack, /whatsapp, /approve)")
    HTTPServer(("127.0.0.1", port), H).serve_forever()


if __name__ == "__main__":
    raise SystemExit(main())
