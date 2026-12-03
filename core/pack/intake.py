"""The setup interview: every question a brand needs, asked once and up front, then turned into the brand's files.

The questions, the country presets and the connection steps are pack data (agents/<agent>/setup/questions.yaml,
markets.yaml, connect.yaml), so a new lesson from a real setup is a YAML edit, not a code change. Which questions apply
depends on the earlier answers: a US store is never asked about cash on delivery, a store that ships itself is never
asked about courier panels, and the whole-business (founder mode) questions only come when the owner wants that view.

    python -m core.pack intake <brand> next [--json] [--section S] [--limit N]   the next questions still open
    python -m core.pack intake <brand> answer id=value [id=value ...]            record answers (lists: a;b;c)
    python -m core.pack intake <brand> answer --file answers.yaml                record many at once
    python -m core.pack intake <brand> infer                                     prefill from files the brand already has
    python -m core.pack intake <brand> apply                                     write the brand's files and setup/plan.md
    python -m core.pack intake <brand> status [--json]                           answered, open, not applicable
    python -m core.pack setup-skill [--out dist] [--kind both|pack|all|<skill name>]
                                                                                 zip the setup skills to ship with the app
                                                                                 (both: the two setup skills; pack: the
                                                                                 agency and founder pack skills; all: four)

Answers live in clients/<brand>/setup/answers.yaml with who gave them and when. apply never overwrites a value the
owner set by hand in founder.yaml or connections.yaml: it only fills what is missing, and lists anything it kept.
Nothing here talks to Meta, the store or any courier, and no question ever asks for a key or password.
"""

from __future__ import annotations

import json
import re
from datetime import date
from pathlib import Path

import yaml

REPO = Path(__file__).resolve().parents[2]
SETUP_DIR = REPO / "agents" / "d2c-meta-media-buyer" / "setup"
TYPES = ("choice", "multi", "yes_no", "text", "number", "percent", "money", "date", "list")
STORE_MAP = {"other": "unknown"}
AGGREGATOR_BROWSER_JS = {"shiprocket"}


# ------------------------------------------------------------------ pack data

def _load(name: str, setup_dir: Path | None = None) -> dict:
    p = Path(setup_dir or SETUP_DIR) / name
    return yaml.safe_load(p.read_text(encoding="utf-8")) or {}


def bank(setup_dir: Path | None = None) -> dict:
    b = _load("questions.yaml", setup_dir)
    seen = set()
    for q in b.get("questions") or []:
        if q["id"] in seen:
            raise ValueError(f"question id {q['id']!r} is used twice")
        if q.get("type") not in TYPES:
            raise ValueError(f"question {q['id']!r}: type must be one of {TYPES}")
        if q.get("secret"):
            raise ValueError(f"question {q['id']!r}: secrets are never asked; the owner types them into .env")
        seen.add(q["id"])
    return b


def markets(setup_dir: Path | None = None) -> dict:
    return _load("markets.yaml", setup_dir)


def recipes(setup_dir: Path | None = None) -> dict:
    return _load("connect.yaml", setup_dir)


# ------------------------------------------------------------------ answers

def answers_path(ws: Path) -> Path:
    return Path(ws) / "setup" / "answers.yaml"


def load_answers(ws: Path) -> dict:
    p = answers_path(ws)
    raw = (yaml.safe_load(p.read_text(encoding="utf-8")) or {}) if p.exists() else {}
    return raw.get("answers") or {}


def values(ws_or_answers) -> dict:
    a = ws_or_answers if isinstance(ws_or_answers, dict) else load_answers(ws_or_answers)
    return {k: (v.get("value") if isinstance(v, dict) and "value" in v else v) for k, v in a.items()}


def _save_answers(ws: Path, answers: dict) -> None:
    p = answers_path(ws)
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text("# Setup interview answers (core/pack/intake.py). Edit freely; run intake apply after.\n"
                 + yaml.safe_dump({"answers": answers}, sort_keys=False, allow_unicode=True), encoding="utf-8")


# ------------------------------------------------------------------ context and conditions

def _dig(d, dotted: str):
    cur = d
    for part in dotted.split("."):
        if not isinstance(cur, dict) or part not in cur:
            return None
        cur = cur[part]
    return cur


def context(vals: dict, setup_dir: Path | None = None) -> dict:
    m = markets(setup_dir)
    return {"answers": vals, "market": m.get(vals.get("country") or "", {}) if vals.get("country") else {}}


def _lookup(key: str, ctx: dict):
    if key.startswith("market."):
        return _dig(ctx["market"], key[len("market."):])
    if key.startswith("answers."):
        key = key[len("answers."):]
    return ctx["answers"].get(key)


def _norm(v):
    if isinstance(v, bool):
        return "yes" if v else "no"
    if isinstance(v, (int, float)) and not isinstance(v, bool):
        return float(v)
    return v


def _match(actual, want) -> bool:
    if isinstance(want, dict):
        if "not" in want:
            return not _match(actual, want["not"])
        if "in" in want:
            return _match(actual, list(want["in"]))
        if "has" in want:
            return isinstance(actual, list) and want["has"] in actual
        if "beyond" in want:
            return isinstance(actual, list) and any(x not in want["beyond"] for x in actual)
        if "answered" in want:
            return (actual not in (None, "", [])) == bool(want["answered"])
        raise ValueError(f"unknown condition {want}")
    if isinstance(want, list):
        return any(_match(actual, w) for w in want)
    if actual is None:
        return False
    if isinstance(actual, list):
        return want in actual
    return _norm(actual) == _norm(want)


def applies(cond, ctx: dict) -> bool:
    """Is a question's `when` true for these answers? Unanswered earlier questions make it not (yet) apply."""
    if not cond:
        return True
    if "all" in cond:
        return all(applies(c, ctx) for c in cond["all"])
    if "any" in cond:
        return any(applies(c, ctx) for c in cond["any"])
    return all(_match(_lookup(k, ctx), w) for k, w in cond.items())


def _fill(text: str, ctx: dict) -> str:
    return re.sub(r"\{(market\.[a-z_.]+)\}", lambda m: str(_lookup(m.group(1), ctx) or ""), text or "")


def default_for(q: dict, ctx: dict):
    if "default_from" in q:
        v = _lookup(q["default_from"], ctx)
        return _norm(v) if isinstance(v, bool) else v
    if "default_by" in q:
        for key, table in q["default_by"].items():
            v = _lookup(key, ctx)
            if v in table:
                return table[v]
        return None
    return q.get("default")


def choices_for(q: dict, ctx: dict) -> list | None:
    if "choices_from" in q:
        c = _lookup(q["choices_from"], ctx)
        return list(c or []) or None
    return q.get("choices")


def view(q: dict, ctx: dict) -> dict:
    """A question as the AI (or the console) shows it: words filled in for the brand's country, default and choices."""
    out = {"id": q["id"], "section": q["section"], "ask": _fill(q["ask"], ctx), "type": q["type"],
           "default": default_for(q, ctx), "optional": bool(q.get("optional"))}
    if q.get("why"):
        out["why"] = _fill(q["why"], ctx)
    c = choices_for(q, ctx)
    if c:
        out["choices"] = c
    if q.get("fields"):
        out["fields"] = q["fields"]
    return out


# ------------------------------------------------------------------ status

def status(ws: Path, setup_dir: Path | None = None) -> dict:
    """Every question: answered, open (applies, no answer yet) or not applicable. Order follows the bank."""
    b = bank(setup_dir)
    vals = values(ws)
    ctx = context(vals, setup_dir)
    answered, open_, skipped = [], [], []
    for q in b["questions"]:
        if q["id"] in vals:
            answered.append(q["id"])
        elif applies(q.get("when"), ctx):
            open_.append(view(q, ctx))
        else:
            skipped.append(q["id"])
    order = [s["id"] for s in b.get("sections") or []]
    titles = {s["id"]: s["title"] for s in b.get("sections") or []}
    nxt_section = next((s for s in order if any(o["section"] == s for o in open_)), None)
    return {"brand": Path(ws).name, "answered": answered, "open": open_, "not_applicable": skipped,
            "sections": [{"id": s, "title": titles[s], "open": sum(o["section"] == s for o in open_)} for s in order],
            "next_section": nxt_section, "next_section_title": titles.get(nxt_section),
            "done": not [o for o in open_ if not o["optional"]]}


def next_questions(ws: Path, section: str | None = None, limit: int | None = None, setup_dir: Path | None = None) -> dict:
    """The open questions of one section (the first with any open, unless one is named). Questions whose condition
    depends on an answer given in this same batch appear in the next call, so ask a section, record, then ask again."""
    st = status(ws, setup_dir)
    sec = section or st["next_section"]
    qs = [o for o in st["open"] if o["section"] == sec]
    if limit:
        qs = qs[:limit]
    return {"brand": st["brand"], "section": sec,
            "section_title": next((s["title"] for s in st["sections"] if s["id"] == sec), None),
            "questions": qs, "left_after": len(st["open"]) - len(qs), "done": st["done"]}


# ------------------------------------------------------------------ recording

def _coerce(q: dict, raw, ctx: dict):
    t = q["type"]
    if raw is None or raw == "":
        if q.get("optional"):
            return None
        raise ValueError(f"{q['id']}: an answer is needed (or say it is not known: this question is not optional)")
    if t == "yes_no":
        s = str(raw).strip().lower()
        if s in ("yes", "y", "true", "1"):
            return "yes"
        if s in ("no", "n", "false", "0"):
            return "no"
        raise ValueError(f"{q['id']}: answer yes or no")
    if t in ("number", "percent", "money"):
        try:
            v = float(str(raw).replace(",", "").replace("%", "").strip().lstrip("₹$£€"))
        except ValueError as e:
            raise ValueError(f"{q['id']}: give a number") from e
        if t == "percent" and not 0 <= v <= 100:
            raise ValueError(f"{q['id']}: a percent between 0 and 100")
        if v < 0:
            raise ValueError(f"{q['id']}: cannot be negative")
        return int(v) if v.is_integer() else v
    if t == "date":
        s = str(raw).strip()
        try:
            return date.fromisoformat(s).isoformat()
        except ValueError as e:
            raise ValueError(f"{q['id']}: a date like 2026-08-24") from e
    if t == "choice":
        s = str(raw).strip()
        c = choices_for(q, ctx) or []
        if q.get("choices_from"):      # a country's list is a starting point: the owner can name another
            return re.sub(r"[^a-z0-9_]+", "_", s.lower()).strip("_") or s
        if s not in [str(x) for x in c]:
            raise ValueError(f"{q['id']}: pick one of {', '.join(map(str, c))}")
        return s
    if t == "multi":
        items = raw if isinstance(raw, list) else [x for x in re.split(r"[;,]", str(raw)) if x.strip()]
        items = [str(x).strip() for x in items]
        c = choices_for(q, ctx) or []
        if not q.get("choices_from"):
            bad = [x for x in items if x not in c]
            if bad:
                raise ValueError(f"{q['id']}: {', '.join(bad)} not in {', '.join(c)}")
        else:
            items = [re.sub(r"[^a-z0-9_]+", "_", x.lower()).strip("_") for x in items]
        return items
    if t == "list":
        fields = q.get("fields") or ["value"]
        rows = raw if isinstance(raw, list) else [x for x in str(raw).split(";") if x.strip()]
        out = []
        for r in rows:
            if isinstance(r, dict):
                out.append({f: r.get(f) for f in fields})
            else:
                parts = [p.strip() for p in str(r).split("|")]
                out.append({f: (parts[i] if i < len(parts) else None) for i, f in enumerate(fields)})
        return out
    return str(raw).strip()


def record(ws: Path, given: dict, by: str = "owner", setup_dir: Path | None = None) -> dict:
    """Validate and save answers. Returns what was saved and any that were refused (with why)."""
    b = bank(setup_dir)
    byid = {q["id"]: q for q in b["questions"]}
    stored = load_answers(ws)
    saved, refused = [], {}
    for k, raw in given.items():
        q = byid.get(k)
        if not q:
            refused[k] = "no such question"
            continue
        ctx = context({**values(stored), **({"country": raw} if k == "country" else {})}, setup_dir)
        try:
            v = _coerce(q, raw, ctx)
        except ValueError as e:
            refused[k] = str(e)
            continue
        stored[k] = {"value": v, "by": by, "on": str(date.today())}
        saved.append(k)
    if saved:
        _save_answers(ws, stored)
    return {"saved": saved, "refused": refused}


def infer(ws: Path, setup_dir: Path | None = None) -> dict:
    """Prefill answers from the files a brand already has (workspace, connections, founder.yaml), marked inferred.
    Never replaces an answer already given."""
    ws = Path(ws)
    y = lambda n: (yaml.safe_load((ws / n).read_text(encoding="utf-8")) or {}) if (ws / n).exists() else {}  # noqa: E731
    w, c, f = y("workspace.yaml"), y("connections.yaml"), y("founder.yaml")
    have = values(ws)
    guess: dict = {}
    if w.get("name"):
        guess["brand_name"] = w["name"]
    if w.get("website"):
        guess["website"] = w["website"]
    if w.get("currency"):
        guess["currency"] = w["currency"]
    mk = w.get("market") or ""
    if w.get("country"):
        guess["country"] = w["country"]
    elif mk.startswith("india"):
        guess["country"] = "IN"
    if w.get("store_platform"):
        guess["store_platform"] = {"unknown": "other", "custom_rails": "custom"}.get(w["store_platform"], w["store_platform"])
    if mk == "india_cod_heavy":
        guess["cod_offered"] = "yes"
    meta = c.get("meta") or {}
    if meta.get("account_id"):
        guess["meta_account"] = meta["account_id"]
    if meta.get("route"):
        guess["meta_access"] = "connector" if meta["route"] == "mcp" else "token"
    ship = c.get("shipping") or {}
    if ship.get("provider"):
        guess["ships_with"] = ship["provider"]
        guess["shipping_access"] = {"browser": "signed_in_browser", "api_key": "api_user"}.get(ship.get("via"), "export")
    costs = c.get("costs") or {}
    if costs.get("google_sheet_id"):
        guess["cogs_source"] = "google_sheet"
        guess["cogs_sheet"] = f"https://docs.google.com/spreadsheets/d/{costs['google_sheet_id']}" + (
            f" (tab {costs['tab']})" if costs.get("tab") else "")
    if f.get("founder_mode") is not None:
        guess["founder_mode"] = "yes" if f.get("founder_mode") else "no"
    if f.get("start_date"):
        guess["start_date"] = str(f["start_date"])
    g = f.get("gst") or {}
    if g:
        if g.get("rate") is not None:
            guess["tax_rate_pct"] = round(float(g["rate"]) * 100, 2)
        if g.get("prices_include_gst") is not None:
            guess["prices_include_tax"] = "yes" if g["prices_include_gst"] else "no"
        if g.get("registered") is not None:
            guess["tax_registered"] = "yes" if g["registered"] else "no"
        if g.get("shipping_rates_include_gst") is not None:
            guess["shipping_bills_include_tax"] = "yes" if g["shipping_rates_include_gst"] else "no"
        if g.get("ads_gst_billed_on_top") is not None:
            guess["ads_tax_on_top"] = "yes" if g["ads_gst_billed_on_top"] else "no"
    pr = f.get("pricing") or {}
    if pr.get("prepaid_discount_per_order") is not None:
        guess["prepaid_discount"] = pr["prepaid_discount_per_order"]
        guess["prepaid_discount_scope"] = pr.get("prepaid_discount_applies_to") or "all_prepaid_orders"
    pg = f.get("payment_gateway") or {}
    if pg.get("name"):
        guess["gateways"] = [pg["name"]]
    if pg.get("fee_pct") is not None:
        guess["gateway_fee_pct"] = round(float(pg["fee_pct"]) * 100, 3)
    ex = f.get("exclude") or {}
    if ex.get("order_names"):
        guess["test_orders"] = "yes"
        guess["test_order_numbers"] = [{"order": o} for o in ex["order_names"]]
    if ex.get("owner_name_patterns"):
        guess["test_order_name_patterns"] = [{"pattern": p} for p in ex["owner_name_patterns"]]
    todo = {k: v for k, v in guess.items() if k not in have}
    r = record(ws, todo, by="inferred", setup_dir=setup_dir) if todo else {"saved": [], "refused": {}}
    return {"inferred": r["saved"], "refused": r["refused"], "kept": sorted(set(guess) & set(have))}


# ------------------------------------------------------------------ apply

def _yaml_read(p: Path) -> dict:
    return (yaml.safe_load(p.read_text(encoding="utf-8")) or {}) if p.exists() else {}


def _fill_missing(target: dict, path: str, value, kept: list, label: str, added: list | None = None) -> bool:
    """Set target[path] only when it is not set yet; otherwise record that the owner's value was kept."""
    if value is None:
        return False
    parts = path.split(".")
    cur = target
    for p in parts[:-1]:
        if cur.get(p) is None:
            cur[p] = {}
        if not isinstance(cur[p], dict):
            kept.append(f"{label}:{path} kept {cur[p]!r} (setup answer {value!r})")
            return False
        cur = cur[p]
    last = parts[-1]
    if last in cur and cur[last] not in (None, "", [], {}):
        same = str(cur[last]).strip().lower() == str(value).strip().lower()
        if not same:
            kept.append(f"{label}:{path} kept {cur[last]!r} (setup answer {value!r})")
        return False
    cur[last] = value
    if added is not None:
        added.append(f"{label}:{path}")
    return True


MARK = "# written by the setup interview"


def _write_yaml(ws: Path, name: str, data: dict, head: str, added: list, wrote: list, review: list) -> None:
    """Write a brand file the interview filled. A hand-edited file with comments is never rewritten (its comments are
    the owner's notes): the merged result goes to setup/<name>.proposed.yaml for a person or the AI to merge by hand."""
    mine = [a for a in added if a.startswith(name.split(".")[0] + ":")]
    p = ws / name
    hand = p.exists() and not p.read_text(encoding="utf-8").startswith(MARK) and re.search(
        r"(?m)^\s*#|\s#\s", p.read_text(encoding="utf-8"))
    text = f"{MARK}; {head}\n" + yaml.safe_dump(data, sort_keys=False, allow_unicode=True)
    if not mine and p.exists():
        return
    if hand:
        q = ws / "setup" / (Path(name).stem + ".proposed.yaml")
        q.parent.mkdir(parents=True, exist_ok=True)
        q.write_text(f"# Merge these into {name} by hand (it has the owner's comments): " + ", ".join(mine) + "\n" + text,
                     encoding="utf-8")
        review.append({"file": name, "proposed": f"setup/{q.name}", "fill": mine})
        return
    p.write_text(text, encoding="utf-8")
    wrote.append(name)


def losses_market(vals: dict, setup_dir: Path | None = None) -> str:
    m = markets(setup_dir).get(vals.get("country") or "OTHER") or {}
    lm = m.get("losses") or {}
    cod = vals.get("cod_offered") == "yes"
    share = vals.get("cod_share_pct")
    heavy = cod and (share is None or float(share) >= 40)
    return lm.get("cod" if heavy else "prepaid") or ("india_prepaid" if vals.get("country") == "IN" else "global_prepaid")


def _pct(v):
    return None if v in (None, "") else round(float(v) / 100.0, 6)


def apply(ws: Path, setup_dir: Path | None = None) -> dict:
    """Turn the answers into the brand's files. Fills only what is missing; reports what it kept."""
    from core.pack import setup as S  # noqa: PLC0415
    ws = Path(ws)
    vals = values(ws)
    ctx = context(vals, setup_dir)
    mk = ctx["market"]
    kept: list[str] = []
    wrote: list[str] = []
    added: list[str] = []
    review: list[dict] = []

    # workspace.yaml
    wp = ws / "workspace.yaml"
    w = _yaml_read(wp)
    for k, v in (("name", vals.get("brand_name")), ("website", vals.get("website")), ("country", vals.get("country")),
                 ("currency", vals.get("currency")), ("goal", vals.get("goal")), ("sells", vals.get("what_you_sell")),
                 ("store_platform", STORE_MAP.get(vals.get("store_platform"), vals.get("store_platform")))):
        _fill_missing(w, k, v, kept, "workspace", added)
    _write_yaml(ws, "workspace.yaml", w, "the brand's basics", added, wrote, review)

    # losses after the sale (keeps switches the owner already set)
    lm = losses_market(vals, setup_dir)
    try:
        S.set_losses(ws, lm, None if vals.get("cod_offered") != "no" else "no", vals.get("currency") or w.get("currency") or "INR")
        wrote.append(f"inputs/cost_assumptions.csv (losses for {lm})")
    except ValueError as e:
        kept.append(f"losses: {e}")

    # connections.yaml
    cp = ws / "connections.yaml"
    c = _yaml_read(cp)
    acct = (vals.get("meta_account") or "").strip()
    if acct and not acct.startswith("act_"):
        acct = "act_" + acct
    if vals.get("meta_access"):
        _fill_missing(c, "meta.route", "mcp" if vals["meta_access"] == "connector" else "api", kept, "connections", added)
    _fill_missing(c, "meta.account_id", acct or None, kept, "connections", added)
    if vals.get("store_platform"):
        _fill_missing(c, "store.platform", STORE_MAP.get(vals["store_platform"], vals["store_platform"]), kept, "connections", added)
    if vals.get("orders_access"):
        _fill_missing(c, "store.access", vals["orders_access"], kept, "connections", added)
    if vals.get("ships_with") and vals["ships_with"] != "self_ship":
        _fill_missing(c, "shipping.route", "aggregator", kept, "connections", added)
        _fill_missing(c, "shipping.provider", vals["ships_with"], kept, "connections", added)
        via = {"signed_in_browser": "browser", "api_user": "api_key"}.get(vals.get("shipping_access"), vals.get("shipping_access"))
        _fill_missing(c, "shipping.via", via, kept, "connections", added)
    if vals.get("ga4") == "yes":
        _fill_missing(c, "ga4.via", vals.get("ga4_access") or "signed_in_browser", kept, "connections", added)
    if vals.get("cogs_source") == "google_sheet" and vals.get("cogs_sheet"):
        m = re.search(r"/d/([A-Za-z0-9_-]{20,})", str(vals["cogs_sheet"]))
        _fill_missing(c, "costs.route", "csv", kept, "connections", added)
        if m:
            _fill_missing(c, "costs.google_sheet_id", m.group(1), kept, "connections", added)
    docs = [r.get("link") for r in vals.get("brand_doc_links") or [] if r.get("link")]
    if docs:
        _fill_missing(c, "knowledge.docs", docs, kept, "connections", added)
    if c:
        _write_yaml(ws, "connections.yaml", c, "how this brand's data gets in. Keys go in .env, never here.", added, wrote, review)

    # founder.yaml
    if vals.get("founder_mode") == "yes":
        fp = ws / "founder.yaml"
        f = _yaml_read(fp)
        tag = f"setup interview, {date.today()}"
        _fill_missing(f, "founder_mode", True, kept, "founder", added)
        _fill_missing(f, "currency", vals.get("currency"), kept, "founder", added)
        _fill_missing(f, "start_date", vals.get("start_date"), kept, "founder", added)
        reg = vals.get("tax_registered") == "yes"
        _fill_missing(f, "gst.rate", _pct(vals.get("tax_rate_pct")), kept, "founder", added)
        if vals.get("prices_include_tax"):
            _fill_missing(f, "gst.prices_include_gst", vals["prices_include_tax"] == "yes", kept, "founder", added)
        if "tax_registered" in vals or mk.get("tax", {}).get("input_credit") is False:
            _fill_missing(f, "gst.registered", reg, kept, "founder", added)
        if "claims_input_credit" in vals or not reg:
            credit = reg and vals.get("claims_input_credit") == "yes"
            _fill_missing(f, "gst.input_credit_on", ["ads", "cogs", "shipping", "gateway", "opex"] if credit else [], kept, "founder", added)
        if vals.get("shipping_bills_include_tax"):
            _fill_missing(f, "gst.shipping_rates_include_gst", vals["shipping_bills_include_tax"] == "yes", kept, "founder", added)
        if vals.get("ads_tax_on_top"):
            _fill_missing(f, "gst.ads_gst_billed_on_top", vals["ads_tax_on_top"] == "yes", kept, "founder", added)
        if vals.get("cod_offered") == "yes":
            _fill_missing(f, "pricing.prepaid_discount_per_order", vals.get("prepaid_discount"), kept, "founder", added)
            _fill_missing(f, "pricing.prepaid_discount_applies_to", vals.get("prepaid_discount_scope"), kept, "founder", added)
            _fill_missing(f, "pricing.cod_extra_fee", vals.get("cod_extra_fee"), kept, "founder", added)
            if vals.get("rto_rate_guess_pct") is not None:
                _fill_missing(f, "returns.fallback_rto_rate.cod", _pct(vals["rto_rate_guess_pct"]), kept, "founder", added)
        gws = vals.get("gateways") or []
        if gws:
            _fill_missing(f, "payment_gateway.name", gws[0], kept, "founder", added)
        _fill_missing(f, "payment_gateway.fee_pct", _pct(vals.get("gateway_fee_pct")), kept, "founder", added)
        if vals.get("platform_billing") == "i_will_type_them":
            _fill_missing(f, "platform_fee.name", vals.get("store_platform"), kept, "founder", added)
            _fill_missing(f, "platform_fee.fee_pct", _pct(vals.get("platform_txn_fee_pct")), kept, "founder", added)
            _fill_missing(f, "platform_fee.plan_monthly", vals.get("platform_plan_monthly"), kept, "founder", added)
        tests = [r.get("order") for r in vals.get("test_order_numbers") or [] if r.get("order") and "tag" not in str(r.get("order")).lower()]
        _fill_missing(f, "exclude.order_names", tests or None, kept, "founder", added)
        pats = [str(r.get("pattern")).lower() for r in vals.get("test_order_name_patterns") or [] if r.get("pattern")]
        _fill_missing(f, "exclude.owner_name_patterns", pats or None, kept, "founder", added)
        if vals.get("weight_disputes") == "yes_expect_refund":
            _fill_missing(f, "weight_disputes.owner_expects_back", "most", kept, "founder", added)
        if vals.get("packaging_per_order"):
            _fill_missing(f, "cogs.part_order_packaging", vals["packaging_per_order"], kept, "founder", added)
        if vals.get("stock_batches"):
            rows = [{"date": r.get("date"), "item": f"Stock ({tag})", "amount": _num(r.get("amount")),
                     "units_kits": _num(r.get("units"))} for r in vals["stock_batches"] if r.get("amount")]
            _fill_missing(f, "inventory.purchases", rows or None, kept, "founder", added)
            inc = {str(r.get("includes_tax") or "").lower() for r in vals["stock_batches"]}
            if inc == {"no"}:
                _fill_missing(f, "inventory.amounts_include_gst", False, kept, "founder", added)
        if vals.get("monthly_costs"):
            rows = [{"name": r.get("name"), "amount": _num(r.get("amount")), "category": r.get("category") or "software",
                     "gst_included": str(r.get("includes_tax") or "yes").lower() != "no"}
                    for r in vals["monthly_costs"] if r.get("name") and r.get("amount")]
            _fill_missing(f, "opex_items", rows or None, kept, "founder", added)
        if vals.get("other_marketing"):
            rows = [{"date": r.get("date"), "channel": r.get("channel"), "item": f"{r.get('channel')} ({tag})",
                     "amount": _num(r.get("amount"))} for r in vals["other_marketing"] if r.get("amount")]
            _fill_missing(f, "marketing_other", rows or None, kept, "founder", added)
        if vals.get("one_off_costs"):
            rows = [{"date": r.get("date"), "item": r.get("item"), "amount": _num(r.get("amount"))}
                    for r in vals["one_off_costs"] if r.get("amount")]
            _fill_missing(f, "one_off_costs", rows or None, kept, "founder", added)
        if vals.get("loans"):
            rows = [{"name": r.get("name"), "amount": _num(r.get("amount")), "date": r.get("date")}
                    for r in vals["loans"] if r.get("amount")]
            _fill_missing(f, "capital.loans", rows or None, kept, "founder", added)
        _write_yaml(ws, "founder.yaml", f, "founder mode settings; edit here or in the console's Founder > Settings.",
                    added, wrote, review)

    # a margin estimate gives a starting break-even until real costs arrive
    if vals.get("cogs_source") == "margin_estimate" and vals.get("avg_margin_pct"):
        cm = ws / "inputs" / "category_margins.csv"
        if not cm.exists():
            cm.parent.mkdir(parents=True, exist_ok=True)
            cm.write_text(f"product_group,gross_margin_pct,basis\nAll Products,{vals['avg_margin_pct']},owner estimate in the setup interview\n",
                          encoding="utf-8")
            wrote.append("inputs/category_margins.csv")

    p = plan(ws, setup_dir)
    if review:
        with open(ws / "setup" / "plan.md", "a", encoding="utf-8") as fh:
            fh.write("## Merge by hand\n\nThese files have the owner's own notes, so setup did not rewrite them:\n\n" +
                     "".join(f"- {r['file']}: add {', '.join(r['fill'])} (see {r['proposed']})\n" for r in review))
    return {"brand": ws.name, "wrote": wrote + ["setup/plan.md", "setup/plan.json"], "filled": added, "kept": kept,
            "merge_by_hand": review,
            "losses_market": lm, "sources": [s["key"] for s in p["sources"]], "open": p["open"]}


def _num(v):
    try:
        f = float(str(v).replace(",", "").lstrip("₹$£€"))
        return int(f) if f.is_integer() else f
    except (TypeError, ValueError):
        return None


# ------------------------------------------------------------------ plan

def sources_for(vals: dict) -> list[str]:
    """The connection recipes this brand's answers call for, in the order they should be done."""
    out = ["meta." + ("token" if vals.get("meta_access") == "token" else "connector")]
    oa = vals.get("orders_access") or "export"
    out.append("store." + {"api_key": "api_key", "connector": "connector", "metabase": "metabase",
                           "signed_in_browser": "signed_in_browser"}.get(oa, "export"))
    if vals.get("cogs_source"):
        out.append("costs." + vals["cogs_source"])
    if vals.get("ships_with") and vals["ships_with"] != "self_ship" and vals.get("shipping_access"):
        out.append("shipping." + vals["shipping_access"])
    if vals.get("platform_billing") in ("read_billing_page", "i_will_type_them"):
        out.append("platform." + vals["platform_billing"])
    if vals.get("gateway_report") == "yes" and vals.get("founder_mode") == "yes":
        out.append("gateway.report")
    if vals.get("ga4") in ("yes", "not_sure"):
        out.append("ga4." + (vals.get("ga4_access") or "signed_in_browser"))
    if vals.get("website"):
        out.append("knowledge.website")
    if [d for d in vals.get("brand_docs") or [] if d not in ("website_only", "none_yet")] or vals.get("copy_bank") == "yes":
        out.append("knowledge.docs")
    if vals.get("creative_ai") == "i_will_add_key":
        out.append("creative.gemini")
    return out


def plan(ws: Path, setup_dir: Path | None = None) -> dict:
    """setup/plan.md and plan.json: what to connect and how, what runs nightly, and what is still open."""
    ws = Path(ws)
    vals = values(ws)
    st = status(ws, setup_dir)
    rec = recipes(setup_dir)
    b = ws.name
    srcs = []
    for key in sources_for(vals):
        r = rec.get(key)
        if not r:
            continue
        steps = [s.replace("{b}", b) for s in r.get("steps") or []]
        if key.startswith("shipping.signed_in_browser") and vals.get("ships_with") not in AGGREGATOR_BROWSER_JS:
            steps = [s for s in steps if not s.startswith("Shiprocket:")]
        elif key.startswith("shipping.signed_in_browser"):
            steps = [s for s in steps if not s.startswith("other panels:")]
        srcs.append({"key": key, "title": r["title"], "gives": r.get("gives", ""), "steps": steps,
                     "lands": r.get("lands") or [], "nightly": (r.get("nightly") or "").replace("{b}", b)})
    mk = context(vals, setup_dir)["market"]
    notes = list(mk.get("notes") or [])
    open_ = [{"id": o["id"], "ask": o["ask"], "optional": o["optional"]} for o in st["open"]]
    out = {"brand": b, "made": str(date.today()), "country": vals.get("country"), "losses_market": losses_market(vals, setup_dir),
           "sources": srcs, "nightly": [s["nightly"] for s in srcs if s["nightly"]], "market_notes": notes,
           "open": open_, "answered": len(st["answered"]), "not_applicable": st["not_applicable"]}
    d = ws / "setup"
    d.mkdir(parents=True, exist_ok=True)
    (d / "plan.json").write_text(json.dumps(out, indent=2, ensure_ascii=False), encoding="utf-8")
    lines = [f"# Setup plan for {vals.get('brand_name') or b}", "",
             f"Made {out['made']} from {out['answered']} answers. Country: {mk.get('name') or 'not given'}. "
             f"Losses after the sale counted as: {out['losses_market']}.", ""]
    if notes:
        lines += ["## Worth knowing for this market", ""] + [f"- {n}" for n in notes] + [""]
    lines += ["## Connect, in this order", ""]
    for i, s in enumerate(srcs, 1):
        lines += [f"### {i}. {s['title']}", "", f"Gives: {s['gives']}.", ""]
        lines += [f"- {x}" for x in s["steps"]]
        if s["lands"]:
            lines += [f"- Lands: {', '.join(s['lands'])}"]
        lines += [""]
    lines += ["## After everything is connected", "",
              f"1. `python -m core.pack sync {b}` then `python -m core.pack doctor {b}`: Meta's days add up, no duplicate orders, store revenue matches the store's own report.",
              f"2. Founder mode: `python -m core.engine.founder clients/{b}`: check net income line by line against the bills, and the current break-even." if vals.get("founder_mode") == "yes" else
              "2. In Claude Code: `/onboard " + b + "` for margins and targets.",
              f"3. `python -m core.runtime.run clients/{b} --job history_review --engine subscription --model claude-opus-5-5` (20 to 40 minutes).",
              f"4. `python -m core.alwayson init {b}`, then `python -m core.alwayson install {b} --every {vals.get('check_every_min') or 15}` prints one command for you to run.", ""]
    if out["nightly"]:
        lines += ["## The nightly task runs", ""] + [f"- {n}" for n in out["nightly"]] + [""]
    if open_:
        lines += ["## Still open", ""] + [f"- {o['ask']}" + (" (optional)" if o["optional"] else "") for o in open_] + [""]
    (d / "plan.md").write_text("\n".join(lines), encoding="utf-8")
    return out


# ------------------------------------------------------------------ CLI

def _print_questions(n: dict) -> None:
    if not n["questions"]:
        print("No open questions." + (" Run: intake apply" if n["done"] else ""))
        return
    print(f"\n{n['section_title']} ({len(n['questions'])} open, {n['left_after']} more after this section)\n")
    for q in n["questions"]:
        d = q.get("default")
        extra = f"  choices: {', '.join(map(str, q['choices']))}" if q.get("choices") else ""
        extra += f"  fields: {' | '.join(q['fields'])}" if q.get("fields") else ""
        print(f"- [{q['id']}] {q['ask']}" + (f"  (default {d})" if d not in (None, "", []) else "") +
              (" (optional)" if q["optional"] else ""))
        if q.get("why"):
            print(f"    why: {q['why']}")
        if extra:
            print("   " + extra)


def add_parsers(sub) -> None:
    p = sub.add_parser("intake", help="the setup interview: next questions, record answers, apply them to the brand")
    p.add_argument("brand")
    p.add_argument("action", choices=["next", "answer", "infer", "apply", "status", "plan"])
    p.add_argument("pairs", nargs="*", help="answer: id=value (multi and list answers: a;b;c, list fields a|b|c)")
    p.add_argument("--file", help="answer: a YAML or JSON file of {id: value}")
    p.add_argument("--section")
    p.add_argument("--limit", type=int)
    p.add_argument("--by", default="owner")
    p.add_argument("--json", action="store_true")
    p.set_defaults(fn=cmd_intake)
    p = sub.add_parser("setup-skill", help="zip the setup skills (SKILL.md + the question bank and lessons) to send with the app")
    p.add_argument("--out", default="dist")
    p.add_argument("--kind", choices=[*KINDS, *SKILLS, *PACK_SKILLS], default="both",
                   help="media-buyer-setup (ads only), founder-brand-setup (ads + the whole business), both of them; "
                        "d2c-os-agency, d2c-os-founder (the pack skills: where it runs, then setup), pack (those two); or all")
    p.set_defaults(fn=lambda a: (print("\n".join(str(z) for z in export_skills(Path(a.out), a.kind))), 0)[1])


# The two setup skills: ads only (an agency, or an owner who wants only the ads managed), and a founder's own brand
# (the media buyer plus founder mode). Both share the question bank, presets, connection steps and lessons.
SKILLS = {"media-buyer-setup": "founder_mode=no", "founder-brand-setup": "founder_mode=yes"}
SKILL_DIR = REPO / ".claude" / "skills"
SKILL = SKILL_DIR / "media-buyer-setup" / "SKILL.md"
REFERENCES = ("questions.yaml", "markets.yaml", "connect.yaml", "lessons.md")
# The two pack skills (core.pack.bundle zips them into the pack's skills/): an agency running many brands, and one
# founder. Each first asks where the app will run and does that install, then follows the setup skill named here,
# which ships inside its zip as references/<name>.md, with the pack's INSTRUCTIONS.md.
PACK_SKILLS = {"d2c-os-agency": "media-buyer-setup", "d2c-os-founder": "founder-brand-setup"}
KINDS = {"both": list(SKILLS), "pack": list(PACK_SKILLS), "all": [*SKILLS, *PACK_SKILLS]}
PACK_INSTRUCTIONS = REPO / "docs" / "pack" / "INSTRUCTIONS.md"


def export_skill(out: Path, name: str = "media-buyer-setup") -> Path:
    """<name>.zip: the skill folder (SKILL.md, with the question bank, presets, connection steps and lessons as
    references), ready to add to Claude (Settings > Capabilities > Skills) or drop into .claude/skills/. A pack skill
    also carries the setup skill it builds on, the pack's INSTRUCTIONS.md and anything in its own references/."""
    import zipfile  # noqa: PLC0415
    if name not in SKILLS and name not in PACK_SKILLS:
        raise ValueError(f"unknown setup skill {name!r}; one of {', '.join([*SKILLS, *PACK_SKILLS])}")
    out = Path(out)
    out.mkdir(parents=True, exist_ok=True)
    z = out / f"{name}.zip"
    with zipfile.ZipFile(z, "w", zipfile.ZIP_DEFLATED) as zf:
        zf.write(SKILL_DIR / name / "SKILL.md", f"{name}/SKILL.md")
        for n in REFERENCES:
            zf.write(SETUP_DIR / n, f"{name}/references/{n}")
        if name in PACK_SKILLS:
            base = PACK_SKILLS[name]
            zf.write(SKILL_DIR / base / "SKILL.md", f"{name}/references/{base}.md")
            if PACK_INSTRUCTIONS.is_file():
                zf.write(PACK_INSTRUCTIONS, f"{name}/references/INSTRUCTIONS.md")
        own = SKILL_DIR / name / "references"
        for f in sorted(own.rglob("*")) if own.is_dir() else []:
            if f.is_file():
                zf.write(f, f"{name}/references/{f.relative_to(own).as_posix()}")
    return z


def export_skills(out: Path, kind: str = "both") -> list[Path]:
    return [export_skill(out, n) for n in KINDS.get(kind, [kind])]


def cmd_intake(a) -> int:
    from core.pack.agency import Agency  # noqa: PLC0415
    ws = Agency().clients / a.brand
    if not ws.is_dir():
        print(f"no folder clients/{a.brand}/: run  python -m core.pack setup")
        return 1
    if a.action == "next":
        n = next_questions(ws, a.section, a.limit)
        print(json.dumps(n, indent=2, ensure_ascii=False)) if a.json else _print_questions(n)
        return 0
    if a.action == "status":
        s = status(ws)
        if a.json:
            print(json.dumps(s, indent=2, ensure_ascii=False))
        else:
            print(f"{s['brand']}: {len(s['answered'])} answered, {len(s['open'])} open, {len(s['not_applicable'])} not applicable")
            for sec in s["sections"]:
                print(f"  {sec['title']:<44} {sec['open']} open")
        return 0
    if a.action == "answer":
        given: dict = {}
        if a.file:
            t = Path(a.file).read_text(encoding="utf-8")
            given.update((json.loads(t) if a.file.endswith(".json") else yaml.safe_load(t)) or {})
        for pair in a.pairs:
            if "=" not in pair:
                print(f"refused: {pair!r} is not id=value")
                return 1
            k, v = pair.split("=", 1)
            given[k.strip()] = v
        r = record(ws, given, by=a.by)
        print(json.dumps(r, indent=2, ensure_ascii=False))
        return 1 if r["refused"] else 0
    if a.action == "infer":
        print(json.dumps(infer(ws), indent=2, ensure_ascii=False))
        return 0
    if a.action == "plan":
        p = plan(ws)
        print(json.dumps(p, indent=2, ensure_ascii=False) if a.json else (ws / "setup" / "plan.md").read_text(encoding="utf-8"))
        return 0
    r = apply(ws)
    print(json.dumps(r, indent=2, ensure_ascii=False))
    return 0
