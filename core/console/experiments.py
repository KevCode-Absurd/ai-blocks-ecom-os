"""Experiments (PRD-buyer-desk.md 5.5): suggested tests from the gaps in the account's history, drafts and their
readouts, and the ledger of every applied change with its result 7 days later, written to the agent's memory so the
next analysis and the levers can say "we tried this before".

    overview(root, money)                  {"as_of", "metric", "metric_label", "account", "power", "suggested", "drafts",
                                            "running", "finished", "ledger", "ledger_summary", "history", "store"}
    suggest(root, money)                   the suggested tests (also used by the client brief, plan_next.py)
    create_draft(root, body, by)           a draft from a suggestion id, or from {title, hypothesis, ...}
    create_from_lever(root, lever, by)     a draft from a `kind: test` lever (core/console/levers.py calls this)
    set_status(root, id, status, by)       running (pre-registers it in main.experiments) | finished | dropped
    ledger(root, money)                    applied levers and owner controls, each with its 7-day before/after read
    tried_before(root, kind, entity_id, name)   past ledger rows that match: for analysis and levers

    GET  /api/desk/experiments
    POST /api/desk/experiments/draft  {suggestion_id} | {title, hypothesis, ...}    (editor)
    POST /api/desk/experiments/status {id, status, start_date?, verdict?, note?}    (editor)

Nothing here sends anything to Meta. A draft is a plan the buyer sets up by hand (or with the Launch screen); the
store is <root>/outputs/desk/experiments.json. When a test is marked running it is also appended to the warehouse's
main.experiments (the pre-registration table: hypothesis, metric and readout date fixed at launch) when the warehouse
takes a write; the desk keeps the status in its own file, as main.experiments is append-only.

Size of a test (a rough guide, stated on the screen): purchases needed in each arm to see a 20% lift in purchases per
rupee at 80% power and 5% two-sided significance, comparing two Poisson counts on the log scale:
    n = (z_0.975 + z_0.8)^2 x (1 + 1 / 1.2) / ln(1.2)^2  =  433 purchases an arm
at the account's cost per purchase over the last 90 days, with the test taking 20% of the account's spend a day split
over its arms. When that takes more than 8 weeks, the same sum on adds to cart gives the early read.

The ledger's read: the goal metric for the change's target in the 7 days before the change against the 7 days after
it (the change day left out), from meta_daily_insights. A pause or restart is read on the parent campaign (a paused
ad set has no "after"); every other change on its own target. Verdicts: worked (better by 5% or more; for a budget
raise, efficiency held within 10% while spend rose), didn't, too early (under 7 days of data after it, or under 3
purchases on either side), not applied (dry run, failed or not sent). A worked or didn't verdict is written once to
the agent's memory (core/memory/agent_memory.py): a dated episode with its 7-day outcome (source: who made the change,
as the manager's rejects do) and a pattern fact (source: data, subject: the target's id).
"""

from __future__ import annotations

import hashlib
import json
import math
import re
import threading
from datetime import date, datetime
from pathlib import Path

from core.console import api, goal_prefs, insights
from core.console.desk_routes import get as route_get
from core.console.desk_routes import post as route_post
from core.engine import currency as _cur

LIFT = 0.20
Z_A = 1.959964      # 5% two-sided
Z_B = 0.841621      # 80% power
TEST_SHARE = 0.20   # a test takes up to 20% of the account's spend a day
MAX_DAYS = 56       # past 8 weeks a purchase read is too slow: read adds to cart first
ACCOUNT_DAYS = 90
MEASURE_DAYS = 7
WORKED = 0.05
HELD = 0.10
MIN_PURCHASES = 3
MAX_SUGGESTED = 6
STATUSES = ("draft", "running", "finished", "dropped")
METRIC_LABEL = {"roas": "ROAS", "poas": "POAS (gross profit per rupee of ads)", "cpa": "cost per purchase"}


def _ml(m: str) -> str:
    """The metric's label in the brand's money words ("per dollar of ads" for a USD brand)."""
    return _cur.words(METRIC_LABEL.get(m, m))
_lock = threading.Lock()


def _f(v) -> float:
    return insights._f(v)


def _r(v, nd=2):
    return insights._r(v, nd)


def _inr(v) -> str:
    return insights._inr(v)


def _day(d, n=0) -> str:
    return insights._day(d, n)


def _store(root: Path) -> Path:
    return Path(root) / "outputs" / "desk" / "experiments.json"


def _now() -> str:
    return datetime.now().isoformat(timespec="seconds")


# ------------------------------------------------------------------ test size

def purchases_needed(lift: float = LIFT) -> int:
    """Purchases in each arm to see `lift` at 80% power, 5% two-sided (two Poisson counts, log scale)."""
    return int(math.ceil((Z_A + Z_B) ** 2 * (1 + 1 / (1 + lift)) / math.log(1 + lift) ** 2))


def detectable_lift(n: float) -> float | None:
    """The smallest lift a test with n purchases in each arm can see (the inverse of purchases_needed)."""
    if not n or n <= 0:
        return None
    lo, hi = 1e-4, 20.0
    for _ in range(60):
        mid = (lo + hi) / 2
        if (Z_A + Z_B) ** 2 * (1 + 1 / (1 + mid)) / math.log(1 + mid) ** 2 > n:
            lo = mid
        else:
            hi = mid
    return hi


def account(root: Path) -> dict:
    """The last 90 data days: spend, purchases and adds to cart a day, cost per purchase and per add to cart."""
    con = api._ro(root)
    try:
        last = insights._last_date(con)
        if last is None:
            return {"as_of": None}
        frm = _day(last, -(ACCOUNT_DAYS - 1))
        cols = insights._cols(con, "main", "meta_daily_insights")
        atc = "CAST(sum(add_to_cart) AS DOUBLE)" if "add_to_cart" in cols else "NULL"
        r = con.execute(f"SELECT CAST(sum(spend) AS DOUBLE), CAST(sum(purchases) AS DOUBLE), {atc}, count(DISTINCT date) "
                        "FROM main.meta_daily_insights WHERE level='account' AND date BETWEEN ? AND ?", [frm, last]).fetchone()
    finally:
        con.close()
    days = max(int(r[3] or 0), 1)
    sp, pu, ac = _f(r[0]), _f(r[1]), _f(r[2])
    return {"as_of": last, "from": frm, "days": days, "spend_per_day": _r(sp / days, 0), "purchases_per_day": _r(pu / days, 2),
            "cpa": _r(sp / pu, 0) if pu else None, "atc_per_day": _r(ac / days, 1) if ac else None,
            "cost_per_atc": _r(sp / ac, 0) if ac else None}


def size(acct: dict, arms: int = 2, share: float = TEST_SHARE) -> dict:
    """Budget and days to read a test at this account's cost per purchase."""
    n = purchases_needed()
    daily_total = _f(acct.get("spend_per_day")) * share
    per_arm = daily_total / max(arms, 1)
    cpa = _f(acct.get("cpa"))
    out = {"arms": arms, "lift": LIFT, "purchases_per_arm": n, "daily_total_inr": _r(daily_total, 0),
           "daily_per_arm_inr": _r(per_arm, 0), "budget_per_arm_inr": _r(n * cpa, 0) if cpa else None,
           "days": None, "read_on": "purchases", "read_days": None, "mde_28d": None, "atc": None}
    if not cpa or per_arm <= 0:
        return out
    out["days"] = int(math.ceil(n * cpa / per_arm))
    out["mde_28d"] = _r(detectable_lift(per_arm * 28 / cpa), 2)
    cpatc = _f(acct.get("cost_per_atc"))
    if cpatc:
        out["atc"] = {"per_arm": n, "days": int(math.ceil(n * cpatc / per_arm)), "budget_per_arm_inr": _r(n * cpatc, 0)}
        if out["days"] > MAX_DAYS:
            out["read_on"] = "adds_to_cart"
    out["read_days"] = out["atc"]["days"] if out["read_on"] == "adds_to_cart" else out["days"]
    return out


def _size_line(sz: dict) -> str:
    if not sz.get("days"):
        return "Size: not enough purchases yet to size it."
    s = (f"{_inr(sz['daily_per_arm_inr'])} a day an arm for {sz['days']} days to see a 20% lift on purchases "
         f"({sz['purchases_per_arm']} an arm)")
    if sz["read_on"] == "adds_to_cart" and sz.get("atc"):
        s += f"; read adds to cart first, in {sz['atc']['days']} days"
    return s + "."


# ------------------------------------------------------------------ suggestions

def _sid(*parts) -> str:
    return "t-" + hashlib.sha1("|".join(map(str, parts)).encode()).hexdigest()[:10]


def _clean(v) -> str:
    return str(v).replace("_", " ").strip()


def _items(b: dict, cid: str) -> list[dict]:
    for ch in b.get("charts") or []:
        if ch["id"] == cid:
            return (ch["periods"].get("all") or {}).get("items") or []
    return []


def _goal(bd: dict) -> tuple[str, str]:
    m = bd["metric"]
    return m, _ml(m)


CREATIVE_DESIGN = {"type": "creative_split", "label": "Creative split",
                   "how": "Copy the best live ad set. In the copy, put 3 new ads that use the idea; keep the best current "
                          "ads in the original. Same audience, same budget, run them side by side.",
                   "meta": "Or use an A/B test in Meta Experiments on the two ad sets."}


def _ab(how: str) -> dict:
    return {"type": "ab_test", "label": "A/B test in Meta Experiments", "how": how,
            "meta": "Meta splits the audience so no one sees both arms."}


def suggest(root: Path, money: bool = True) -> list[dict]:
    from core.console import plan_next
    root = Path(root)
    bd = plan_next.board(root, money)
    acct = account(root)
    m, ml = _goal(bd)
    blocks = {b["id"]: b for b in bd["blocks"]}
    what, who, where, how = (blocks.get(k, {}) for k in ("what", "who", "where", "how"))
    sz2 = size(acct)
    out = []

    def add(kind, value, title, hyp, design, why, conf=None, priority=5, effect=None, target=None):
        out.append({"id": _sid(kind, value), "kind": kind, "value": value, "title": title, "hypothesis": hyp,
                    "metric": m, "metric_label": ml, "design": design, "size": sz2, "size_line": _size_line(sz2),
                    "why": why, "confidence": conf, "effect_week_inr": effect, "priority": priority, "target": target})
    # 1. creative elements and formats never (or barely) tried
    gaps = what.get("gaps") or []
    el = [g for g in gaps if g["field"] != "format"]
    pref = {"angle": 0, "hook_type": 1, "offer_type": 2, "shot_type": 3, "talent": 4, "production": 5}
    el.sort(key=lambda g: (not g["never"], pref.get(g["field"], 9)))
    seen = set()
    for g in el:
        if g["field"] in seen or len(seen) >= 2:
            continue
        seen.add(g["field"])
        noun = {"angle": "angle", "hook_type": "hook", "offer_type": "offer", "shot_type": "shot", "talent": "talent",
                "production": "production"}[g["field"]]
        v = _clean(g["value"])
        spent = "never tried" if g["never"] else f"only {_inr(g['spend'])} spent on it"
        add("element", f"{g['field']}={g['value']}", f"Try the {v} {noun}",
            f"Ads with the {v} {noun} earn at least 20% more {ml} than the current mix.", CREATIVE_DESIGN,
            f"{g['element']}: {spent} in {bd['window']['days']} days.", priority=1)
    for g in [g for g in gaps if g["field"] == "format"][:1]:
        v = _clean(g["value"]).replace("single image", "image")
        add("format", g["value"], f"Try {v} ads",
            f"{v.capitalize()} ads earn at least 20% more {ml} than the formats in use.", CREATIVE_DESIGN,
            f"Format: {'never tried' if g['never'] else 'only ' + _inr(g['spend']) + ' spent'} in {bd['window']['days']} days.",
            priority=2)
    # 2. slices with an early or likely read worth settling
    reads = []
    for blk, cid, kind in ((who, "audiences", "audience"), (who, "age_gender", "age_gender"), (where, "placements", "placement")):
        for it in _items(blk, cid):
            if it["conf"] in ("early", "likely") and it["dir"] and (it["share"] or 0) >= 0.05:
                reads.append((kind, it))
    reads.sort(key=lambda x: -abs(x[1]["eff"] or 0))
    base = bd.get("baseline")
    for kind, it in reads[:2]:
        val = insights._mtxt(it["value"], m)
        bs = insights._mtxt(base, m)
        why = f"{it['label']}: {val} vs {bs} for the account ({it['conf']} read). From {it['camps']} campaigns / {_inr(it['spend'])} spend."
        if kind == "placement":
            if it["dir"] == "bad":
                title, hyp = f"Exclude {it['label']}", f"Leaving out {it['label']} raises the campaign's {ml} by 20% or more."
                how_ = f"Copy one live sales campaign. In the copy, exclude {it['label']}; keep all placements in the original."
            else:
                title, hyp = f"More {it['label']}", f"{it['label']} earns at least 20% more {ml} than the rest of the placements."
                how_ = f"Copy one live ad set. Run the copy on {it['label']} only; keep Advantage+ placements in the original."
        elif kind == "age_gender":
            title = f"An ad set for {it['label'].lower()}"
            hyp = f"An ad set aimed at {it['label'].lower()} earns at least 20% more {ml} than a broad ad set."
            how_ = f"Copy one live broad ad set. Set the copy to {it['label'].lower()}; keep the original broad."
        else:
            title = f"Settle {it['label'].lower()} audiences"
            hyp = f"{it['label']} ad sets earn {'more' if it['dir'] == 'good' else 'less'} {ml} than broad, by 20% or more."
            how_ = f"In one campaign, run a {it['label'].lower()} ad set beside a broad one with the same ads and budget."
        add(kind, it["key"], title, hyp, _ab(how_), why, conf=it["conf"], priority=3, effect=it["eff"])
    # 3. CBO against ABO, when the account has only ever used one
    fact = next((f for f in how.get("facts") or [] if f["label"] == "CBO or ABO"), None)
    if fact and fact.get("sub") == "never compared":
        other = "ABO" if fact["value"] == "CBO" else "CBO"
        add("structure", "cbo_abo", f"{other} against {fact['value']}",
            f"The same ad sets earn 20% more {ml} under {other} than under {fact['value']}.",
            _ab(f"Two copies of one campaign with the same ad sets and ads: one {fact['value']}, one {other}, the same total budget."),
            f"All spend in {bd['window']['days']} days went to {fact['value']}: the two were never compared.", priority=2)
    # 4. the call-to-action button, when one button carries nearly all the spend
    ew = _json(Path(root) / "outputs" / "creative-intel" / "element_winners.json") or {}
    cta = ew.get("cta_buttons") or {}
    if _f(cta.get("top_share_of_spend")) >= 0.9 and cta.get("ads"):
        top = max(cta["ads"], key=lambda k: cta["ads"][k])
        name = _clean(top).lower()
        add("cta", "cta_button", "Test the button",
            f"Another call-to-action button than \"{name}\" raises {ml} by 20% or more on the same ad.",
            _ab(f"One strong live ad, copied: \"{name}\" in one arm, \"learn more\" or \"see more\" in the other."),
            f"\"{name.capitalize()}\" carries {round(_f(cta['top_share_of_spend']) * 100)}% of spend, so the button was never tested.",
            priority=4)
    out.sort(key=lambda t: (t["priority"], -abs(t["effect_week_inr"] or 0)))
    return out[:MAX_SUGGESTED]


# ------------------------------------------------------------------ the store

def _json(p: Path):
    try:
        return json.loads(p.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None


def _load(root: Path) -> list[dict]:
    d = _json(_store(root)) or {}
    return [x for x in d.get("experiments") or [] if isinstance(x, dict) and x.get("id")]


def _save(root: Path, items: list[dict]) -> None:
    p = _store(root)
    p.parent.mkdir(parents=True, exist_ok=True)
    tmp = p.with_suffix(".tmp")
    tmp.write_text(json.dumps({"experiments": items}, ensure_ascii=False, indent=1), encoding="utf-8")
    tmp.replace(p)


def _draft(root: Path, t: dict, by: str, source: str) -> dict:
    with _lock:
        items = _load(root)
        sid = t.get("suggestion_id") or t.get("id")
        hit = next((x for x in items if sid and x.get("suggestion_id") == sid and x["status"] in ("draft", "running")), None)
        if hit:
            return {**hit, "existing": True}
        e = {"id": "EX-" + datetime.now().strftime("%Y%m%d-%H%M%S") + "-" + hashlib.sha1(f"{sid}{_now()}".encode()).hexdigest()[:4],
             "suggestion_id": sid, "status": "draft", "created_at": _now(), "created_by": by, "source": source,
             **{k: t.get(k) for k in ("kind", "value", "title", "hypothesis", "metric", "metric_label", "design", "size",
                                      "size_line", "why", "target", "lever")},
             "start_date": None, "readout_date": None, "result": None, "sent_to_meta": False}
        if not e["title"] or not e["hypothesis"]:
            raise ValueError("a test needs a title and a hypothesis")
        items.append(e)
        _save(root, items)
        return e


def create_draft(root: Path, body: dict, by: str = "owner", money: bool = True) -> dict:
    """A draft from a suggestion (by its id) or from the fields given. Never sent to Meta."""
    root = Path(root)
    body = body or {}
    sid = str(body.get("suggestion_id") or "").strip()
    if sid:
        t = next((x for x in suggest(root, money) if x["id"] == sid), None)
        if t is None:
            raise ValueError("that suggestion is no longer on the list; reload the screen")
        return _draft(root, {**t, "suggestion_id": sid}, by, "suggested")
    fields = {k: body.get(k) for k in ("title", "hypothesis", "kind", "value", "design", "why", "target")}
    fields["title"] = str(fields["title"] or "").strip()[:160]
    fields["hypothesis"] = str(fields["hypothesis"] or "").strip()[:500]
    bd_metric = _metric(root, money)
    fields |= {"metric": bd_metric, "metric_label": _ml(bd_metric), "size": size(account(root))}
    fields["size_line"] = _size_line(fields["size"])
    fields["design"] = fields["design"] if isinstance(fields["design"], dict) else CREATIVE_DESIGN
    return _draft(root, fields, by, "owner")


def _metric(root: Path, money: bool = True) -> str:
    g = goal_prefs.get(root)
    if g["first"] == "new_customers":
        return "cpa"
    if g["first"] == "gp_after_ads" and money:
        con = api._ro(root)
        try:
            last = insights._last_date(con)
            ok = last is not None and api._gp_ratio(con, _day(last, -89), last)[1] is not None
        finally:
            con.close()
        return "poas" if ok else "roas"
    return "roas"


def create_from_lever(root: Path, lever: dict, by: str = "owner", money: bool = True) -> dict:
    """A draft from a `kind: test` lever ({kind, level, id, name, value, why}, insights' lever shape)."""
    root = Path(root)
    if not isinstance(lever, dict) or lever.get("kind") != "test":
        raise ValueError("only a test lever becomes an experiment draft")
    name = str(lever.get("name") or lever.get("target_name") or "the idea")[:120]
    m = _metric(root, money)
    ml = _ml(m)
    v = lever.get("value", lever.get("proposed"))
    # levers.py's shape: id is the lever's own id (lv_...), the entity is target_id (or campaign_id); insights' shape: id
    eid = lever.get("target_id") or (lever.get("id") if str(lever.get("id") or "").isdigit() else None) or lever.get("campaign_id")
    level = lever.get("level") if lever.get("target_id") or str(lever.get("id") or "").isdigit() else ("campaign" if eid else None)
    sid = _sid("lever", level, eid, json.dumps(v, sort_keys=True, default=str), name)
    target = {"level": level, "id": str(eid)} if eid and level in ("campaign", "adset", "ad") else None
    sz = size(account(root))
    t = {"suggestion_id": sid, "kind": "lever", "value": v, "title": f"Test: {name}",
         "hypothesis": f"{name} earns at least 20% more {ml} than what runs now.", "metric": m, "metric_label": ml,
         "design": CREATIVE_DESIGN if level in (None, "account", "campaign") else _ab(f"Copy the ad set and change only: {name}."),
         "size": sz, "size_line": _size_line(sz), "why": str(lever.get("why") or "")[:300], "target": target, "lever": lever}
    return _draft(root, t, by, "lever")


def _register(root: Path, e: dict) -> bool:
    """Append the running test to main.experiments (pre-registration). False when the warehouse takes no write now."""
    try:
        con = api._rw(root)
    except Exception:
        return False
    try:
        if con.execute("SELECT 1 FROM main.experiments WHERE experiment_id = ?", [e["id"]]).fetchone():
            return True
        con.execute("INSERT INTO main.experiments (experiment_id, name, hypothesis, primary_metric, design, status, start_date, "
                    "readout_date) VALUES (?, ?, ?, ?, ?, 'running', ?, ?)",
                    [e["id"], e["title"], e["hypothesis"], e["metric"], json.dumps({"design": e.get("design"), "size": e.get("size"),
                                                                                       "target": e.get("target")}, default=str),
                     e["start_date"], e["readout_date"]])
        return True
    except Exception:
        return False
    finally:
        con.close()


def set_status(root: Path, exp_id: str, status: str, by: str = "owner", start_date: str | None = None,
               verdict: str | None = None, note: str = "") -> dict:
    root = Path(root)
    if status not in STATUSES[1:]:
        raise ValueError("status must be running, finished or dropped")
    with _lock:
        items = _load(root)
        e = next((x for x in items if x["id"] == exp_id), None)
        if e is None:
            raise ValueError(f"no experiment {exp_id}")
        if status == "running":
            if e["status"] != "draft":
                raise ValueError("only a draft can start")
            sd = str(start_date or date.today().isoformat())[:10]
            date.fromisoformat(sd)
            days = (e.get("size") or {}).get("read_days") or (e.get("size") or {}).get("days") or 28
            e.update(status="running", start_date=sd, readout_date=_day(sd, min(int(days), 90)), started_by=by)
        elif status == "finished":
            if e["status"] != "running":
                raise ValueError("only a running test can finish")
            if verdict not in (None, "", "worked", "didnt", "unclear"):
                raise ValueError("verdict: worked, didnt or unclear")
            e.update(status="finished", finished_at=_now(), finished_by=by,
                     result={"verdict": verdict or "unclear", "note": str(note or "")[:500]})
        else:
            e.update(status="dropped", dropped_at=_now(), dropped_by=by)
        _save(root, items)
    if status == "running":
        e["registered"] = _register(root, e)
        with _lock:
            items = _load(root)
            for x in items:
                if x["id"] == e["id"]:
                    x["registered"] = e["registered"]
            _save(root, items)
    if status == "finished" and e["result"]["verdict"] in ("worked", "didnt"):
        _remember_test(root, e, by)
    return e


def _remember_test(root: Path, e: dict, by: str) -> None:
    try:
        from core.memory import agent_memory as mem
        word = "worked" if e["result"]["verdict"] == "worked" else "did not work"
        mem.remember_fact(root, f"We tested \"{e['title']}\" ({e.get('start_date')} to {str(e.get('finished_at'))[:10]}): it {word}."
                          + (f" {e['result']['note']}" if e["result"].get("note") else ""),
                          source="owner", kind="pattern", subject=str((e.get("target") or {}).get("id") or "account"),
                          key=f"desk-test:{e['id']}", evidence=[e["id"]], by=by)
    except Exception:
        pass


# ------------------------------------------------------------------ running and finished: the readout

def _warehouse_tests(root: Path, known: set) -> list[dict]:
    con = api._ro(root)
    try:
        if not insights._cols(con, "main", "experiments"):
            return []
        df = insights._q(con, "SELECT experiment_id, name, hypothesis, primary_metric, status, CAST(start_date AS VARCHAR) s, "
                              "CAST(readout_date AS VARCHAR) r, CAST(result AS VARCHAR) result FROM main.experiments")
    finally:
        con.close()
    out = []
    for r in df.to_dict("records"):
        if r["experiment_id"] in known:
            continue
        st = {"planned": "draft", "running": "running", "stopped": "finished", "read_out": "finished"}.get(r["status"], "draft")
        out.append({"id": r["experiment_id"], "status": st, "title": r["name"], "hypothesis": r["hypothesis"],
                    "metric": r["primary_metric"], "start_date": r["s"], "readout_date": r["r"], "source": "warehouse",
                    "result": _loads(r["result"])})
    return out


def _loads(s):
    try:
        return json.loads(s) if s else None
    except (TypeError, ValueError):
        return None


def _readout(con, e: dict, last: str | None) -> dict | None:
    sd = e.get("start_date")
    if not sd or not last:
        return None
    end = min(last, e.get("readout_date") or last) if e["status"] == "running" else (e.get("readout_date") or last)
    days_in = max(0, (date.fromisoformat(min(last, end)) - date.fromisoformat(sd)).days + 1)
    plan = (e.get("size") or {}).get("read_days") or (e.get("size") or {}).get("days")
    out = {"days_in": days_in, "days_planned": plan, "progress": _r(min(days_in / plan, 1), 2) if plan else None}
    t = e.get("target") or {}
    if t.get("id") and t.get("level") in ("campaign", "adset", "ad"):
        s = _sums(con, t["level"], str(t["id"]), sd, min(last, end))
        if s:
            out |= {"spend": _r(s["spend"], 0), "purchases": _r(s["purchases"], 0),
                    "roas": _r(s["purchase_value"] / s["spend"], 2) if s["spend"] else None,
                    "need": (e.get("size") or {}).get("purchases_per_arm")}
    return out


# ------------------------------------------------------------------ the ledger

def _jsonl(p: Path) -> list[dict]:
    out = []
    if not p.exists():
        return out
    for line in p.read_text(encoding="utf-8", errors="ignore").splitlines():
        try:
            x = json.loads(line)
        except ValueError:
            continue
        if isinstance(x, dict):
            out.append(x)
    return out


def _entries(root: Path) -> list[dict]:
    """Applied levers (outputs/desk/lever_log.jsonl) and owner controls (outputs/act/controls.jsonl), one row per
    ticket (the newest control line per ticket wins; a lever's own fields win over its control's)."""
    ctl = {}
    for x in _jsonl(Path(root) / "outputs" / "act" / "controls.jsonl"):
        if x.get("ticket_id"):
            ctl[x["ticket_id"]] = {**ctl.get(x["ticket_id"], {}), **x}
    rows = {}
    for x in _jsonl(Path(root) / "outputs" / "desk" / "lever_log.jsonl"):
        # the levers screen's line: flat {kind, level, target_id, target_name, current, proposed, ticket_id(s), status, ...};
        # an older shape nests the lever as {lever: {kind, level, id, name}}
        lv = x.get("lever") if isinstance(x.get("lever"), dict) else {"kind": x.get("kind") or x.get("lever")}
        kind = lv.get("kind") or x.get("kind")
        if kind == "test" or str(x.get("status") or "").startswith("test_") or x.get("decision") not in (None, "apply"):
            continue                    # a test lever is an experiment draft, not a change
        tids = [t for t in [x.get("ticket_id"), *(x.get("ticket_ids") or [])] if t]
        tid = tids[0] if tids else _sid("lever", x.get("at"), json.dumps(x, sort_keys=True, default=str)[:400])
        c = {}
        for t in dict.fromkeys(tids):
            c = {**ctl.pop(t, {}), **c}
        eid = lv.get("target_id") or x.get("target_id") or (lv.get("id") if str(lv.get("id") or "").isdigit() else None) or c.get("entity_id")
        rows[tid] = {"ticket_id": tid, "at": x.get("at") or c.get("at"), "source": "lever", "by": x.get("by") or c.get("by"),
                     "kind": kind or c.get("action"), "level": lv.get("level") or x.get("level") or c.get("level"),
                     "id": str(eid or "") or None, "name": lv.get("name") or x.get("target_name") or c.get("entity_name"),
                     "current": x.get("current", c.get("budget_before")), "proposed": x.get("proposed", c.get("value")),
                     "effect_week_inr": x.get("effect_week_inr"), "check_after": x.get("check_after"),
                     "status": c.get("status") or x.get("status") or "applied",
                     "dry_run": bool(c.get("dry_run") or x.get("dry_run") or x.get("status") == "dry_run" or x.get("mode") == "read")}
    for tid, c in ctl.items():
        rows[tid] = {"ticket_id": tid, "at": c.get("at"), "source": c.get("source") or "owner_control", "by": c.get("by"),
                     "kind": c.get("action"), "level": c.get("level"), "id": str(c.get("entity_id") or "") or None,
                     "name": c.get("entity_name"), "current": c.get("budget_before"), "proposed": c.get("value"),
                     "effect_week_inr": None, "check_after": None, "status": c.get("status"), "dry_run": bool(c.get("dry_run"))}
    return sorted(rows.values(), key=lambda r: str(r.get("at") or ""), reverse=True)


def _sums(con, level: str, eid: str | None, frm: str, to: str) -> dict | None:
    if frm > to:
        return None
    sql = ("SELECT CAST(date AS VARCHAR) date, CAST(entity_id AS VARCHAR) eid, attribution_setting, "
           + ", ".join(f"CAST({k} AS DOUBLE) {k}" for k in insights.SUMS)
           + " FROM main.meta_daily_insights WHERE level = ? AND date BETWEEN ? AND ?")
    args = [level, frm, to]
    if eid:
        sql += " AND CAST(entity_id AS VARCHAR) = ?"
        args.append(eid)
    df = insights._q(con, insights._one_sql(sql, "eid", ["eid", "date"]), args)
    if df.empty:
        return None
    return {k: float(df[k].fillna(0).sum()) for k in insights.SUMS} | {"days": int(df["date"].nunique())}


def _parent(con, level: str, eid: str) -> str | None:
    r = con.execute("SELECT any_value(CAST(campaign_id AS VARCHAR)) FROM main.meta_daily_insights WHERE level = ? AND "
                    "CAST(entity_id AS VARCHAR) = ?", [level, eid]).fetchone()
    return r[0] if r and r[0] else None


def _mval(s: dict | None, metric: str, ratio: float | None):
    if not s or not s["spend"]:
        return None
    if metric == "cpa":
        return s["spend"] / s["purchases"] if s["purchases"] else None
    roas = s["purchase_value"] / s["spend"]
    return roas * ratio if metric == "poas" and ratio is not None else roas


def _measure(con, r: dict, metric: str, last: str | None) -> dict:
    out = {"verdict": "too_early", "why": None, "before": None, "after": None, "change": None, "read_on": None}
    if r.get("dry_run") or str(r.get("status") or "") in ("dry_run", "failed", "not_sent"):
        return {**out, "verdict": "not_applied", "why": "dry run: nothing changed in Meta" if r.get("dry_run") or r.get("status") == "dry_run"
                else f"not made ({r.get('status')})"}
    at = str(r.get("at") or "")[:10]
    if not at or not last:
        return {**out, "why": "no date"}
    level, eid = (r.get("level") or "account"), r.get("id")
    kind = r.get("kind") or ""
    if level in ("adset", "ad") and kind in ("pause", "restart") and eid:
        pid = _parent(con, level, eid)
        level, eid = ("campaign", pid) if pid else (level, eid)
    if level not in ("campaign", "adset", "ad"):
        level, eid = "account", None
    out["read_on"] = {"level": level, "id": eid}
    end = _day(at, MEASURE_DAYS)
    b = _sums(con, level, eid, _day(at, -MEASURE_DAYS), _day(at, -1))
    a = _sums(con, level, eid, _day(at, 1), min(end, last))
    ratio = api._gp_ratio(con, _day(at, -MEASURE_DAYS), min(end, last))[1] if metric == "poas" else None
    vb, va = _mval(b, metric, ratio), _mval(a, metric, ratio)
    out |= {"before": _r(vb, 0 if metric == "cpa" else 2), "after": _r(va, 0 if metric == "cpa" else 2),
            "spend_before": _r(b["spend"] / max(b["days"], 1), 0) if b else None,
            "spend_after": _r(a["spend"] / max(a["days"], 1), 0) if a else None,
            "purchases_before": _r(b["purchases"], 0) if b else None, "purchases_after": _r(a["purchases"], 0) if a else None,
            "check_on": end}
    if last < end:
        return {**out, "why": f"7 days after it end on {end}"}
    if not b or not a or b["purchases"] < MIN_PURCHASES or a["purchases"] < MIN_PURCHASES or vb is None or va is None:
        return {**out, "why": "under 3 purchases on one side"}
    chg = (vb - va) / vb if metric == "cpa" else (va - vb) / vb
    out["change"] = _r(chg, 3)
    raise_ = kind == "budget" and _f(r.get("proposed")) > _f(r.get("current")) > 0
    if raise_:
        spent_more = (out["spend_after"] or 0) > (out["spend_before"] or 0)
        ok = chg >= -HELD and spent_more
        return {**out, "verdict": "worked" if ok else "didnt",
                "why": ("efficiency held while spend rose" if ok else "spend did not rise" if not spent_more else "efficiency fell more than 10%")}
    return {**out, "verdict": "worked" if chg >= WORKED else "didnt",
            "why": "better by 5% or more" if chg >= WORKED else "not better by 5%"}


VERB = {"pause": "Paused", "restart": "Turned on", "budget": "Changed the budget of", "exclude_placement": "Excluded",
        "placements": "Changed placements of", "shift_budget": "Moved budget to", "launch": "Launched a copy of", "test": "Tested"}


def _what(r: dict) -> str:
    verb = VERB.get(r.get("kind") or "", "Changed")
    tail = ""
    if r.get("kind") == "budget" and r.get("proposed") is not None:
        tail = f" to {_inr(r['proposed'])} a day" + (f" (from {_inr(r['current'])})" if r.get("current") else "")
    return f"{verb} {r.get('name') or r.get('id') or 'the account'}{tail}"


def ledger(root: Path, money: bool = True, remember: bool = True) -> list[dict]:
    root = Path(root)
    rows = _entries(root)
    if not rows:
        return []
    metric = _metric(root, money)
    con = api._ro(root)
    try:
        last = insights._last_date(con)
        out = []
        for r in rows[:200]:
            m = _measure(con, r, metric, last)
            out.append({**r, "what": _what(r), "metric": metric, **m})
    finally:
        con.close()
    if remember:
        _remember_ledger(root, [x for x in out if x["verdict"] in ("worked", "didnt")])
    return out


def _remember_ledger(root: Path, rows: list[dict]) -> None:
    """Each measured change once into the agent's memory: an episode with its 7-day outcome and a pattern fact."""
    if not rows:
        return
    done_p = Path(root) / "outputs" / "desk" / "ledger_memory.json"
    done = set((_json(done_p) or {}).get("written") or [])
    todo = [r for r in rows if r["ticket_id"] not in done]
    if not todo:
        return
    try:
        from core.memory import agent_memory as mem
    except Exception:
        return
    for r in todo:
        try:
            ml = _ml(r["metric"])
            word = "worked" if r["verdict"] == "worked" else "did not work"
            chg = f"{r['change'] * 100:+.0f}%" if r.get("change") is not None else ""
            stmt = (f"We tried: {_what(r)} on {str(r['at'])[:10]}. In the 7 days after, {ml} went from {r['before']} to "
                    f"{r['after']} ({chg}): it {word}.")
            subject = str(r.get("id") or "account")
            who = r.get("by") or "owner"
            outcome = {"7": {"status": "done", "spend_before": r.get("spend_before") or 0, "spend_after": r.get("spend_after") or 0,
                             "purchases_before": r.get("purchases_before") or 0, "purchases_after": r.get("purchases_after") or 0,
                             "roas_before": r["before"] if r["metric"] == "roas" else None,
                             "roas_after": r["after"] if r["metric"] == "roas" else None,
                             "roas_change_pct": (r["change"] * 100) if r["metric"] == "roas" and r.get("change") is not None else None}}
            mem.record_episode(root, key=f"desk-ledger:{r['ticket_id']}", date=str(r["at"])[:10], kind="change", what=_what(r),
                               why=f"7-day read: it {word} ({r.get('why')})", source="owner",
                               who=who, actor_type="owner", action=r.get("kind"), level=r.get("level"),
                               entities=[x for x in (r.get("id"),) if x], outcome=outcome)
            mem.remember_fact(root, stmt, source="data", kind="pattern", subject=subject, key=f"desk-outcome:{r['ticket_id']}",
                              evidence=[r["ticket_id"]], by="desk")
            done.add(r["ticket_id"])
        except Exception:
            continue
    done_p.parent.mkdir(parents=True, exist_ok=True)
    done_p.write_text(json.dumps({"written": sorted(done)}), encoding="utf-8")


def tried_before(root: Path, kind: str | None = None, entity_id: str | None = None, name: str | None = None,
                 money: bool = True) -> list[dict]:
    """Past changes that match (kind, and the same target id or name), with their 7-day verdicts and finished tests.
    For analysis and levers: "we tried this before"."""
    out = []
    for r in ledger(root, money, remember=False):
        if kind and r.get("kind") != kind:
            continue
        if entity_id and str(r.get("id")) != str(entity_id):
            continue
        if name and (r.get("name") or "").lower() != name.lower():
            continue
        if r["verdict"] in ("worked", "didnt"):
            out.append({k: r.get(k) for k in ("ticket_id", "at", "what", "kind", "id", "name", "verdict", "before", "after",
                                              "change", "metric", "why")})
    for e in _load(Path(root)):
        if e["status"] == "finished" and (not kind or kind in ("test", e.get("kind"))):
            if entity_id and str((e.get("target") or {}).get("id")) != str(entity_id):
                continue
            out.append({"ticket_id": e["id"], "at": e.get("finished_at"), "what": e["title"], "kind": "test",
                        "verdict": (e.get("result") or {}).get("verdict"), "why": (e.get("result") or {}).get("note")})
    return out


# ------------------------------------------------------------------ what history taught us

LESSON_RE = re.compile(r"^\[(?P<view>[^\]]+)\]\s*(?P<el>[^,]+),\s*(?P<val>[^,]+),\s*(?P<seg>[^:]+):\s*index\s*(?P<idx>[\d.]+)"
                       r".*?(?P<spend>(?:₹|[A-Z]{0,2}\$|€|£|¥|[A-Z]{3} )−?[\d.,]+[kKLMBCr]*) spend, ROAS (?P<roas>[\d.]+)")


def _lesson_line(s: str) -> str | None:
    m = LESSON_RE.match(str(s or ""))
    if not m:
        return None
    seg = m["seg"].replace("_", " ").strip()
    return (f"{m['el'].strip().capitalize()} {_clean(m['val'])} on {seg}: {float(m['idx']):.2f} times the usual ROAS "
            f"({m['roas']}×, {m['spend']} spend)")


def history(root: Path, rows: list[dict] | None = None) -> list[dict]:
    """A compact list: what the account's own history says (the pack's lessons files), plus the ledger's score."""
    root = Path(root)
    out = []
    dp = root / "outputs" / "decision-planner"
    L = (_json(dp / "lessons.json") or {}).get("lessons") or []
    for x in L:
        if x.get("lesson") == "scaling" and x.get("events"):
            out.append({"text": f"Budget raises held ROAS {round(_f(x.get('held_roas_share')) * 100)}% of the time "
                                f"({x['events']} raises); the typical raise cost {abs(round(_f(x.get('median_roas_change_after_scale')) * 100))}% ROAS.",
                        "kind": "budget", "source": "lessons"})
        elif x.get("lesson") == "slow kills" and x.get("campaigns"):
            out.append({"text": f"Cutting losers after 2 losing months would have saved {_inr(x.get('gp_saved_if_cut_after_2_losing_months'))} "
                                f"gross profit ({x['campaigns']} campaigns).", "kind": "kill", "source": "lessons"})
        elif x.get("lesson") == "sale windows" and x.get("events"):
            ev = [e for e in x["events"] if isinstance(e, dict)]
            up = sum(1 for e in ev if _f(e.get("roas_lift")) > 0)
            after = sum(1 for e in ev if _f(e.get("post_sale_roas_vs_before")) < 0)
            out.append({"text": f"ROAS rose during {up} of {len(ev)} sales; it was lower after the sale than before in {after}.",
                        "kind": "sale", "source": "lessons"})
    bs = _json(dp / "budget_summary.json") or {}
    lr = bs.get("learned") or {}
    if lr.get("step_pct"):
        out.append({"text": f"Safe budget step: {lr['step_pct']:g}%" + (" (learned from this account)." if lr.get("firm") else
                                                                         " (the default: no bigger step has proved safe here)."),
                    "kind": "budget", "source": "budget_summary"})
    ks = _json(dp / "kill_scale.json") or {}
    z = (ks.get("zones") or {}).get("kill") or {}
    if z.get("share_of_spend") is not None and ks.get("days"):
        out.append({"text": f"{round(_f(z['share_of_spend']) * 100)}% of the last {ks['days']} days' prospecting spend went to "
                            f"{z.get('ads')} ads past the cut line.", "kind": "kill", "source": "kill_scale"})
    ew = _json(root / "outputs" / "creative-intel" / "element_winners.json") or {}
    for key, kind in (("better", "good"), ("worse", "bad")):
        for s in (ew.get(key) or [])[:1]:
            line = _lesson_line(s)
            if line:
                out.append({"text": line + ".", "kind": kind, "source": "element_winners"})
    rows = rows if rows is not None else []
    rd = [r for r in rows if r["verdict"] in ("worked", "didnt")]
    if rd:
        w = sum(1 for r in rd if r["verdict"] == "worked")
        out.append({"text": f"Of {len(rd)} changes read 7 days later, {w} worked.", "kind": "ledger", "source": "ledger"})
    return out[:8]


# ------------------------------------------------------------------ the screen's payload

def overview(root: Path, money: bool = True) -> dict:
    root = Path(root)
    acct = account(root)
    m = _metric(root, money)
    sugg = suggest(root, money)
    items = _load(root)
    items += _warehouse_tests(root, {x["id"] for x in items})
    drafted = {x.get("suggestion_id"): x["id"] for x in items if x["status"] in ("draft", "running")}
    done = {x.get("suggestion_id"): (x.get("result") or {}).get("verdict") or "unclear" for x in items if x["status"] == "finished"}
    for t in sugg:
        t["draft_id"] = drafted.get(t["id"])
        t["tested"] = done.get(t["id"])
    led = ledger(root, money)
    con = api._ro(root)
    try:
        last = insights._last_date(con)
        for e in items:
            e["readout"] = _readout(con, e, last) if e["status"] in ("running", "finished") else None
    finally:
        con.close()
    slim = lambda e: {k: e.get(k) for k in ("id", "status", "title", "hypothesis", "metric", "metric_label", "design", "size",
                                           "size_line", "why", "target", "source", "start_date", "readout_date", "result",
                                           "readout", "created_at", "created_by", "kind", "suggestion_id", "registered")}
    by = lambda s: [slim(e) for e in sorted(items, key=lambda x: str(x.get("created_at") or x.get("start_date") or ""), reverse=True)
                    if e["status"] == s]
    n = {v: sum(1 for r in led if r["verdict"] == v) for v in ("worked", "didnt", "too_early", "not_applied")}
    return {"as_of": acct.get("as_of"), "metric": m, "metric_label": _ml(m), "account": acct,
            "power": {"lift": LIFT, "power": 0.8, "alpha": 0.05, "purchases_per_arm": purchases_needed(), "test_share": TEST_SHARE,
                      "max_days": MAX_DAYS},
            "suggested": sugg, "drafts": by("draft"), "running": by("running"), "finished": by("finished"),
            "ledger": [{k: r.get(k) for k in ("ticket_id", "at", "what", "kind", "level", "id", "name", "source", "by", "status",
                                              "before", "after", "change", "metric", "verdict", "why", "check_on",
                                              "effect_week_inr", "read_on")} for r in led[:60]],
            "ledger_summary": n, "history": history(root, led), "store": "outputs/desk/experiments.json"}


# ------------------------------------------------------------------ routes

def _money(ctx) -> bool:
    return not (ctx or {}).get("nomoney")


@route_get("desk/experiments")
def _route_overview(root, q, ctx):
    return overview(root, money=_money(ctx))


@route_post("desk/experiments/draft", role="editor", write=True)
def _route_draft(root, body, ctx):
    return create_draft(root, body or {}, by=(ctx or {}).get("by") or "owner", money=_money(ctx))


@route_post("desk/experiments/status", role="editor", write=True)
def _route_status(root, body, ctx):
    b = body or {}
    return set_status(root, str(b.get("id") or ""), str(b.get("status") or ""), by=(ctx or {}).get("by") or "owner",
                      start_date=b.get("start_date"), verdict=b.get("verdict"), note=str(b.get("note") or ""))
