"""Pre-flight check for every proposed ad: Meta policy, the brand's own claim rules, the landing page and the API
payload. PASS | WARN | BLOCK, with the reason and a compliant rewrite. Pure Python: same ad, same answer.

    python -m core.governance.compliance_check ad.json --brand clients/<brand> [--mode drafts|approve|bounded] [--today YYYY-MM-DD]

ad.json: {"primary_text", "headline", "description", "image_text", "landing_url", "landing_text" (optional page text),
          "run_start", "run_end" (YYYY-MM-DD, optional), "payload" (optional Meta write, the ticket's shape)}

Checks, in order
    policy     core/governance/meta_policy_rules.yaml (Meta Advertising Standards in our own words, each tied to its
               Help Center article; a rule whose article changed since it was written is reported as needs_review)
    brand      the Brand Brain's banned_claims (BLOCK) and must_use promises; discount claims against the confirmed
               sales calendar for the run dates (a bigger % than the live event, or an offer with no live event, is a
               BLOCK: it would be a false offer); free-gift claims need their condition; certification, guarantee,
               superlative and urgency words need a fact behind them (WARN)
    landing    https, the brand's own domain, and the ad's offer present on the page when the page text is given
    payload    the hard API rules from validators.py, the pinned Marketing API version (BLOCK on writes when expired,
               from meta_docs_sync), deprecated names Meta announced (WARN), and status PAUSED unless the control mode
               allows publishing
"""

from __future__ import annotations

import argparse
import json
import re
import sys
from dataclasses import asdict, dataclass
from datetime import date
from pathlib import Path

import pandas as pd
from core.engine.paths import AGENT_DIR  # the brand's pack version (core/pack/versions.py)
from core.engine.tuning import parse as _parse_yaml
from core.engine import currency as _cur

REPO = Path(__file__).resolve().parents[2]
RULES = Path(__file__).with_name("meta_policy_rules.yaml")
META_DOCS = REPO / "knowledge" / "platform" / "meta"
TEXT_FIELDS = ("primary_text", "headline", "description", "image_text")

CERT = r"\b(certified|certificate|hallmark(ed)?|bis|igi|gia|sgl|iso[- ]?\d*|lab[- ]tested|authenti(c|city) card)\b"
GUARANTEE = r"\b(guarantee[d]?|warranty|money[- ]back|lifetime (exchange|buyback|warranty)|buy ?back|risk[- ]free)\b"
SUPERLATIVE = r"\b(#1|no\.? ?1|number one|best(-selling)? in (india|the world|town)|largest|biggest|lowest price|cheapest|never before)\b"
URGENCY = r"\b(ends? (tonight|today|soon)|last (day|chance)|only \d+ (left|pieces)|hurry|selling fast|few hours left)\b"
DISCOUNT = r"(?:(up ?to|upto|flat|extra|get)\s+)?(\d{1,2})\s?%\s?(off|discount)?"
GIFT = r"\bfree\b[^.!?]{0,30}\b(gift|coin|pendant|earrings?|silver|gold)\b"
CONDITION = r"\b(above|over|on orders|with (every )?(order|purchase)|min(imum)?|worth|t&c|terms)\b"


@dataclass
class Finding:
    check: str
    status: str        # PASS | WARN | BLOCK
    field: str
    reason: str
    rewrite: str = ""
    source: str = ""
    match: str = ""


# The rules file and the docs sync report, parsed once while both texts are unchanged (policy() runs once per ad).
_RULES_CACHE: dict = {}


def _load_rules() -> tuple[list[dict], set[str]]:
    """The policy rules and the ids whose Meta article changed. Read only: callers must not change what they get."""
    text = RULES.read_text(encoding="utf-8")
    rep = META_DOCS / "sync_report.json"
    rep_text = rep.read_text(encoding="utf-8") if rep.exists() else None
    hit = _RULES_CACHE.get("rules")
    if hit is not None and hit[0] == (text, rep_text):
        return hit[1]
    rules = _parse_yaml(text)["rules"]
    needs = set()
    if rep_text is not None:
        needs = set(json.loads(rep_text).get("rules_needing_review", []))
    _RULES_CACHE["rules"] = ((text, rep_text), (rules, needs))
    return rules, needs


def policy(ad: dict, vertical: str | None = None) -> list[Finding]:
    rules, needs = _load_rules()
    out = []
    for r in rules:
        if r.get("verticals") and vertical not in r["verticals"]:
            continue
        for f in r.get("fields", TEXT_FIELDS):
            t = str(ad.get(f) or "")
            if not t:
                continue
            for pat in r["patterns"]:
                m = re.search(pat, t, flags=re.I)
                if m and not (r.get("unless") and re.search(r["unless"], t, flags=re.I)):
                    note = " (Meta's article changed since this rule was written: re-read before relying on it)" if r["id"] in needs else ""
                    out.append(Finding(f"policy {r['id']}", r["severity"], f, r["explain"].strip() + note, r["rewrite"].strip(),
                                       r["source"]["url"], m.group(0)))
                    break
    return out


def banned_phrases(brain: dict) -> list[tuple[str, str]]:
    """Brand Brain creative.banned_claims -> (phrase, the full rule). The part before any '(' note, split on '/' and
    ','; phrases of one short common word are dropped so 'cheap' does not fire on 'cheaper shipping'."""
    out = []
    for item in (brain.get("creative") or {}).get("banned_claims", []):
        head = item.split("(")[0]
        if re.match(r"^(customer counts|years) other than", head, re.I):
            continue
        for ph in re.split(r"\s*/\s*|,\s*|\s+or\s+", head):
            ph = ph.strip(" '\".;").lower()
            if len(ph) >= 5 and not re.fullmatch(r"(any|never|the|benefits|health|gold|jewellery)", ph):
                out.append((ph, item))
    return out


def live_events(calendar: pd.DataFrame | None, start: date, end: date) -> pd.DataFrame:
    if calendar is None or calendar.empty:
        return pd.DataFrame()
    c = calendar.copy()
    c = c[c.get("status", "confirmed").astype(str).str.lower().eq("confirmed")]
    s, e = pd.to_datetime(c.start_date).dt.date, pd.to_datetime(c.end_date).dt.date
    return c[(s <= end) & (e >= start)]


def brand(ad: dict, brain: dict, calendar: pd.DataFrame | None, start: date, end: date) -> list[Finding]:
    out: list[Finding] = []
    must = " ".join((brain.get("creative") or {}).get("must_use", [])).lower()
    texts = {f: str(ad.get(f) or "") for f in TEXT_FIELDS}
    allt = " ".join(texts.values())
    for ph, item in banned_phrases(brain):
        for f, t in texts.items():
            if re.search(rf"(?<![a-z]){re.escape(ph)}(?![a-z])", t.lower()):
                out.append(Finding("brand banned claim", "BLOCK", f, f"The brand has banned this claim: {item}",
                                   "Drop it, or ask the owner to confirm it and move it out of banned_claims.", "brand_brain.creative.banned_claims", ph))
                break
    ev = live_events(calendar, start, end)
    for f, t in texts.items():
        for m in re.finditer(DISCOUNT, t, flags=re.I):
            if not (m.group(3) or m.group(1)):
                continue                      # a bare number with % (e.g. "100% natural") is not an offer
            pct = int(m.group(2))
            if ev.empty:
                out.append(Finding("brand offer is live", "BLOCK", f, f"Claims {pct}% off but no confirmed sale covers {start} to {end}.",
                                   "Run the offer only inside a confirmed sales-calendar event, with its dates.", "inputs/sales_calendar.csv", m.group(0)))
            else:
                top = pd.to_numeric(ev.discount_pct, errors="coerce").max()
                if pd.notna(top) and pct > top + 1e-9:
                    out.append(Finding("brand offer depth", "BLOCK", f, f"Claims {pct}% off; the live event ({ev.event_name.iloc[0]}) is {top:g}%.",
                                       f"Say 'up to {top:g}% off' with the event dates.", "inputs/sales_calendar.csv", m.group(0)))
                elif pd.notna(top) and not re.match(r"up ?to|upto", m.group(1) or "", re.I) and pct >= top and "up to" in must:
                    out.append(Finding("brand offer wording", "WARN", f, f"{pct}% is the event's top depth; most items get less.",
                                       f"Say 'up to {pct}% off'.", "brand_brain.creative.must_use", m.group(0)))
        m = re.search(GIFT, t, flags=re.I)
        if m and ev.empty:
            out.append(Finding("brand free-gift is live", "BLOCK", f, f"Offers a free gift but no confirmed event covers {start} to {end}.",
                               "Run gift offers only inside a confirmed sales-calendar event that carries the gift.",
                               "inputs/sales_calendar.csv", m.group(0)))
        elif m and not re.search(CONDITION, t, flags=re.I):
            gifts = ev[pd.to_numeric(ev.get("gift_min_order"), errors="coerce").notna()] if not ev.empty and "gift_min_order" in ev else pd.DataFrame()
            cond = f" on orders above {_cur.sym()}{float(gifts.gift_min_order.iloc[0]):,.0f}" if len(gifts) else ""
            out.append(Finding("brand free-gift condition", "WARN", f, "A free gift with no condition reads as unconditional.",
                               f"State the condition: free gift{cond or ' above <minimum order>'}, while stocks last, with the dates.",
                               "inputs/sales_calendar.csv", m.group(0)))
    for name, pat, why, fix in (("certification", CERT, "A certification or hallmark claim needs proof on the product page.", "Name only certifications the brand lists in must_use."),
                                ("guarantee", GUARANTEE, "A guarantee or warranty must match the written policy, with its limits.", "Use the policy's own words and link the terms."),
                                ("superlative", SUPERLATIVE, "Comparative and superlative claims need evidence Meta or a buyer can check.", "Replace with a fact: a rating, a count, a material."),
                                ("urgency", URGENCY, "Urgency must be true: a real end date or real stock.", "Use the event's real end date.")):
        m = re.search(pat, allt, flags=re.I)
        if not m:
            continue
        word = m.group(0).lower()
        if name in ("certification", "guarantee") and word.split()[0] in must:
            continue
        if name == "urgency" and not ev.empty and (pd.to_datetime(ev.end_date).dt.date.min() - end).days <= 1:
            continue
        out.append(Finding(f"brand {name}", "WARN", "text", why, fix, "brand_brain.creative.must_use", m.group(0)))
    return out


def landing(ad: dict, brain: dict) -> list[Finding]:
    url = str(ad.get("landing_url") or "")
    if not url:
        return [Finding("landing url", "BLOCK", "landing_url", "No landing page.", "Add the product or collection URL.")]
    out = []
    dom = ((brain.get("identity") or {}).get("store_domain") or "").lower().removeprefix("www.")
    host = re.sub(r"^https?://", "", url).split("/")[0].lower().removeprefix("www.")
    if not url.startswith("https://"):
        out.append(Finding("landing https", "BLOCK", "landing_url", "Landing page is not https.", "Use the https address."))
    if dom and host != dom and not host.endswith("." + dom):
        out.append(Finding("landing domain", "WARN", "landing_url", f"Landing page is on {host}, not the brand's {dom}.",
                           "Send traffic to the brand's own store so the pixel and offer match."))
    page = str(ad.get("landing_text") or "")
    if page:
        for m in re.finditer(r"(\d{1,2})\s?%\s?off", " ".join(str(ad.get(f) or "") for f in TEXT_FIELDS), flags=re.I):
            if not re.search(rf"\b{m.group(1)}\s?%", page):
                out.append(Finding("landing offer match", "WARN", "landing_text", f"The ad says {m.group(0)}; the page does not show it.",
                                   "Show the same offer on the page, or drop it from the ad.", "", m.group(0)))
    return out


def payload(ad: dict, brain: dict, mode: str) -> list[Finding]:
    pl = ad.get("payload")
    if not pl:
        return []
    sys.path.insert(0, str(AGENT_DIR))
    import validators
    out = [Finding(f"api {c.rule}", c.status, "payload", c.reason) for c in validators.payload_v27({"payload": pl})
           if c.status != "SKIP"]
    av = META_DOCS / "api_versions.json"
    if av.exists():
        pin = json.loads(av.read_text(encoding="utf-8")).get("pin", {})
        if pin.get("status") in ("BLOCK", "WARN"):
            out.append(Finding("api version", pin["status"], "payload", pin.get("reason", ""), f"Move to {pin.get('newest')} first.",
                               "https://developers.facebook.com/docs/graph-api/changelog/versions/"))
    dp = META_DOCS / "deprecations.json"
    if dp.exists():
        names = {n for d in json.loads(dp.read_text(encoding="utf-8")) for n in d["names"]}
        used = set(pl.get("fields", [])) | set(_keys(pl.get("body", {})))
        for n in sorted(used & names):
            out.append(Finding("api deprecated name", "WARN", "payload", f"Meta's changelog announces a deprecation or removal for {n}.",
                               "Check the changelog sentence in deprecations.json and use the replacement."))
    status = str((pl.get("body") or {}).get("status", "")).upper()
    if pl.get("op", "").startswith("create") and mode == "drafts" and status != "PAUSED":
        out.append(Finding("control mode", "BLOCK", "payload", "Drafts mode: anything created must be PAUSED.", "Set status PAUSED."))
    if pl.get("op") == "create_campaign" and "special_ad_categories" not in (pl.get("body") or {}):
        out.append(Finding("api special ad categories", "BLOCK", "payload", "Campaign create needs special_ad_categories (an empty list is fine).",
                           "Add special_ad_categories: []."))
    return out


def _keys(d, pre=""):
    if isinstance(d, dict):
        for k, v in d.items():
            yield k
            yield from _keys(v)
    elif isinstance(d, list):
        for v in d:
            yield from _keys(v)


def check(ad: dict, brain: dict, calendar: pd.DataFrame | None = None, mode: str = "drafts", today: date | None = None) -> dict:
    today = today or date.today()
    start = date.fromisoformat(ad["run_start"]) if ad.get("run_start") else today
    end = date.fromisoformat(ad["run_end"]) if ad.get("run_end") else start
    found = policy(ad, (brain.get("identity") or {}).get("vertical")) + brand(ad, brain, calendar, start, end) + landing(ad, brain) \
        + payload(ad, brain, mode)
    verdict = "BLOCK" if any(f.status == "BLOCK" for f in found) else "WARN" if any(f.status == "WARN" for f in found) else "PASS"
    return {"verdict": verdict, "findings": [asdict(f) for f in found], "checked": today.isoformat(), "mode": mode}


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("ad")
    ap.add_argument("--brand", required=True)
    ap.add_argument("--mode", default="drafts", choices=["view", "drafts", "approve", "bounded"])
    ap.add_argument("--today")
    a = ap.parse_args(argv)
    root = Path(a.brand)
    brain = json.loads((root / "brand_brain.json").read_text(encoding="utf-8"))
    cal = root / "inputs" / "sales_calendar.csv"
    r = check(json.loads(Path(a.ad).read_text(encoding="utf-8")), brain, pd.read_csv(cal) if cal.exists() else None, a.mode,
              date.fromisoformat(a.today) if a.today else None)
    print(json.dumps(r, indent=1, ensure_ascii=False))
    return {"PASS": 0, "WARN": 0, "BLOCK": 1}[r["verdict"]]


if __name__ == "__main__":
    sys.exit(main())
