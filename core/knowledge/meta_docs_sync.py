"""Keep the agent's Meta knowledge current: API versions and deprecations from Meta's developer docs, ad policy from
Meta's Business Help Center, all as Authority Tier 1 Playbook Cards. Deterministic: parses, hashes and diffs; never
asks a model to restate a policy.

    python -m core.knowledge.meta_docs_sync                    fetch pages, fold saved help answers, write cards
    python -m core.knowledge.meta_docs_sync --offline <dir>    read pages from <dir>/<id>.html instead of the web
    python -m core.knowledge.meta_docs_sync --mark-reviewed <rule_id>   after re-reading a changed article
    python -m core.knowledge.meta_docs_sync --capture <help_id> --from-transcript <session.jsonl> --match <article id>

What it writes (knowledge/platform/meta/, on this computer):
    pages/<id>.txt         text of each developer page, as fetched
    help/<id>.json         policy articles from the saved connector answers (title, url, text, hash)
    help_plan.json         the connector calls to run (Meta Ads connector, ads_get_help_article), one per policy area
    api_versions.json      Graph API and Marketing API versions with release and expiry dates
    deprecations.json      sentences that announce a deprecation or removal, with the field names they mention
    state.json             hashes, first-seen and changed dates, the article hash each rule was last reviewed against
    sync_report.json/.md   what changed, the pinned API version's status, rules needing review
and knowledge/playbooks/meta/meta_docs.jsonl: Tier 1 cards (the version window, one card per policy rule).

Pinned version check: core/connect/meta_pull.API_VERSION against the Marketing API table. BLOCK when it has
expired, WARN inside 90 days of expiry, OK otherwise. A newer version is reported, never applied: bumping the pin is a
deliberate change with tests.
"""

from __future__ import annotations

import argparse
import hashlib
import html
from html.parser import HTMLParser
import json
import re
import sys
import urllib.request
from datetime import date, datetime
from pathlib import Path

import yaml

REPO = Path(__file__).resolve().parents[2]
SOURCES = Path(__file__).with_name("meta_sources.yaml")
RULES = REPO / "core" / "governance" / "meta_policy_rules.yaml"
OUT = REPO / "knowledge" / "platform" / "meta"
CARDS = REPO / "knowledge" / "playbooks" / "meta" / "meta_docs.jsonl"
UA = {"User-Agent": "Mozilla/5.0 (compatible; meta-docs-sync/1.0)"}
DATE = r"[A-Z][a-z]+ \d{1,2},\s?\d{4}"


def sha(t: str) -> str:
    return hashlib.sha256(t.encode("utf-8")).hexdigest()[:16]


class _Text(HTMLParser):
    """Visible text, one | between elements; script, style, noscript, iframe and svg skipped. (A regex over the
    whole page swallowed the docs body on Meta's pages.)"""

    SKIP = {"script", "style", "noscript", "iframe", "svg"}

    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.parts, self.depth = [], 0

    def handle_starttag(self, tag, attrs):
        if tag in self.SKIP:
            self.depth += 1
        self.parts.append("|")

    def handle_endtag(self, tag):
        if tag in self.SKIP and self.depth:
            self.depth -= 1
        self.parts.append("|")

    def handle_data(self, data):
        if not self.depth:
            self.parts.append(data)


def to_text(raw: str) -> str:
    p = _Text()
    p.feed(raw)
    return re.sub(r"\s*\|[\s|]*", "|", "".join(p.parts)).strip("|")


def parse_versions(raw: str) -> dict:
    """Two tables on the versions page: Graph API, then Marketing API, each newest first. Rows: version | release |
    expiry (date or TBD). A version higher than the row before it starts the next table."""
    rows = re.findall(rf"\|(v\d+\.\d+)\|({DATE})\|({DATE}|TBD)", "|" + to_text(raw))
    tables: list[list[dict]] = []
    prev = None
    for v, rel, exp in rows:
        num = tuple(int(x) for x in v[1:].split("."))
        if prev is None or num > prev:
            tables.append([])
        tables[-1].append({"version": v, "released": _d(rel), "expires": None if exp == "TBD" else _d(exp)})
        prev = num
    return {"graph": tables[0] if tables else [], "marketing": tables[1] if len(tables) > 1 else []}


def _d(s: str) -> str:
    return datetime.strptime(re.sub(r",\s?", ", ", s), "%B %d, %Y").date().isoformat()


def pinned_version() -> str | None:
    m = re.search(r'^API_VERSION\s*=\s*"(v[\d.]+)"', (REPO / "core" / "connect" / "meta_pull.py").read_text(encoding="utf-8"), re.M)
    return m.group(1) if m else None


def pin_status(pin: str | None, table: list[dict], today: date) -> dict:
    if not pin or not table:
        return {"status": "UNKNOWN", "pinned": pin, "reason": "no pin or no Marketing API table"}
    newest = max(table, key=lambda r: tuple(int(x) for x in r["version"][1:].split(".")))["version"]
    row = next((r for r in table if r["version"] == pin), None)
    if row is None:
        return {"status": "BLOCK", "pinned": pin, "newest": newest, "reason": f"{pin} is not in Meta's Marketing API table"}
    if row["expires"] is None:
        return {"status": "OK", "pinned": pin, "newest": newest, "expires": None, "reason": f"{pin} has no expiry date yet"}
    days = (date.fromisoformat(row["expires"]) - today).days
    st = "BLOCK" if days < 0 else "WARN" if days <= 90 else "OK"
    why = (f"{pin} expired on {row['expires']} ({-days} days ago): calls may fail or be auto-upgraded. Move to {newest}." if days < 0
           else f"{pin} expires on {row['expires']} ({days} days). Plan the move to {newest}." if st == "WARN"
           else f"{pin} supported until {row['expires']}.")
    return {"status": st, "pinned": pin, "newest": newest, "expires": row["expires"], "days_left": days, "reason": why}


CHANGE = r"deprecat|no longer (be )?(supported|available|returned|appears)|removed|sunset|blocked beginning|return(s)? an error"
IDENT = r"[a-z][a-z0-9]*(?:[_.][a-z0-9]+)+(?:=[a-z0-9_]+)?|[a-z]+_[a-z0-9_]+"


def deprecations(raw: str, page: str) -> list[dict]:
    """Changelog sections that deprecate, remove or block something. A section starts at the title just before an
    "Applies to ..." line and runs to the next one. Returns the title, when it applies, the field or parameter names
    it mentions (snake_case or dotted, as Meta prints them) and the endpoints it lists. Candidates for the compliance
    checker's WARN list, never a hard block on their own."""
    segs = [s.strip() for s in to_text(raw).split("|") if s.strip()]
    starts = [i - 1 for i, s in enumerate(segs) if i and re.match(r"applies to\b", s, re.I)]
    out = []
    for k, st in enumerate(starts):
        end = starts[k + 1] if k + 1 < len(starts) else min(len(segs), st + 40)
        title, applies, body = segs[st], segs[st + 1], segs[st + 2:end]
        text = " ".join(body)
        if not re.search(CHANGE, f"{title} {text}", re.I):
            continue
        names = sorted({s for s in body if re.fullmatch(IDENT, s)} | set(re.findall(r"\b(" + IDENT + r")\b", title)))
        endpoints = [s for s in body if re.match(r"(GET|POST|DELETE)\s+/", s)]
        out.append({"page": page, "title": title, "applies": applies, "names": names, "endpoints": endpoints,
                    "text": re.sub(r"\s+", " ", text)[:400]})
    return out


def fetch(url: str) -> str:
    return urllib.request.urlopen(urllib.request.Request(url, headers=UA), timeout=40).read().decode("utf-8", "ignore")


def help_articles(answer: dict) -> list[dict]:
    """Articles inside one saved ads_get_help_article answer: [{title, url, text}]."""
    inner = answer.get("help_articles", answer)
    if isinstance(inner, str):
        inner = json.loads(inner)
    blob = (inner.get("metadata") or {}).get("hc_articles", "")
    arts = []
    for chunk in re.split(r"\n\nTitle: |^Title: ", blob):
        m = re.match(r"(.*?)\s*<sep>\s*(.*), URL: (\S+)\s*$", chunk.strip(), flags=re.S)
        if m:
            text = re.sub(r"\s+", " ", re.sub(r"</?li>", " ", m.group(2))).strip()
            arts.append({"title": m.group(1).strip(), "url": m.group(3).replace("\\/", "/"), "text": text, "hash": sha(text)})
    return arts


def load_state() -> dict:
    p = OUT / "state.json"
    return json.loads(p.read_text(encoding="utf-8")) if p.exists() else {"pages": {}, "articles": {}, "reviewed": {}}


def version_card(v: dict, pin: dict, today: date) -> dict:
    mk = v["marketing"]
    live = [r for r in mk if not r["expires"] or r["expires"] >= today.isoformat()]
    lines = "; ".join(f"{r['version']} until {r['expires'] or 'not yet set'}" for r in live) or "none listed"
    body = (f"Meta supports each Marketing API version for a fixed window and lists the dates on its versions page. "
            f"Versions live on {today.isoformat()}: {lines}. Expired versions can fail or be moved up automatically, which "
            f"changes field names and defaults without warning. This pack pins {pin.get('pinned')} "
            f"({pin.get('status')}: {pin.get('reason')}). Before any write, the deployer checks the pin is live; a read that "
            f"returns renamed or missing fields after an expiry date is a version problem, not a data problem. Move the pin "
            f"deliberately: bump core/connect/meta_pull.API_VERSION, rerun the tests and one read-only sync, then compare "
            f"totals against the previous sync before trusting new numbers.")
    return {"id": "MB-MD-0001", "title": "Marketing API version window and this pack's pinned version",
            "claim": f"Pinned {pin.get('pinned')} is {pin.get('status')}: {pin.get('reason')}"[:300], "body": body,
            "skill": "deployer", "also_skills": ["signal-qa", "account-auditor"], "topic": "tracking", "card_type": "rule",
            "numbers": [{"metric": f"{r['version']} expiry", "value": r["expires"] or "TBD"} for r in live][:6],
            "applies_when": {"spend_tier": ["any"], "conversion_volume": ["any"], "aov_tier": ["any"], "market": ["any"]},
            "platform_era": "meta_2026", "published": today.isoformat(), "checked": today.isoformat(), "authority_tier": 1,
            "rights": "public_reference",
            "source": {"kind": "platform_doc", "title": "Meta for Developers: Graph API and Marketing API versions",
                       "url": "https://developers.facebook.com/docs/graph-api/changelog/versions/", "tier": 1}}


def rule_card(n: int, r: dict, needs: bool, today: date) -> dict:
    body = f"{r['explain']} What to do instead: {r['rewrite']}"
    if len(body.split()) < 60:
        body += (" The compliance checker runs this rule on every proposed ad before it can become a ticket: primary text, "
                 "headline, description and on-image text. A BLOCK stops the ticket; a WARN goes to the owner with the reason.")
    return {"id": f"MB-MD-{n:04d}", "title": r["title"][:90], "claim": f"{r['severity']}: {r['title']}"[:300], "body": body,
            "skill": "deployer", "also_skills": ["creative-intel"], "topic": "copy", "card_type": "rule",
            "applies_when": {"spend_tier": ["any"], "conversion_volume": ["any"], "aov_tier": ["any"], "market": ["any"]},
            "platform_era": "meta_2026", "checked": today.isoformat(), "authority_tier": 1, "rights": "public_reference",
            "needs_review": needs,
            "source": {"kind": "platform_doc", "title": r["source"]["title"], "url": r["source"]["url"], "tier": 1}}


def deprecation_card(n: int, d: dict, today: date) -> dict:
    """A changelog section as a Tier 1 card, in a fixed template (facts only: title, when, names, endpoints)."""
    v = d["page"].replace("changelog_", "")
    names = ", ".join(d["names"][:8]) or "see the changelog section"
    eps = "; ".join(d["endpoints"][:4]) or "not listed"
    body = (f"Meta's Graph API {v} changelog announces: {d['title']}. When: {d['applies']} Names it mentions: {names}. "
            f"Endpoints it lists: {eps}. Before any write that touches these, the compliance checker warns, and the deployer "
            f"reads the changelog section in full (knowledge/platform/meta/deprecations.json keeps the wording). A field "
            f"that stops returning after a version change is a platform change, not a data problem: compare totals with the "
            f"previous sync before trusting new numbers.")
    return {"id": f"MB-MD-{n:04d}", "title": f"{v}: {d['title']}"[:90], "claim": f"{d['title']} ({d['applies']})"[:300],
            "body": body, "skill": "deployer", "also_skills": ["account-auditor"], "topic": "account_structure",
            "card_type": "rule", "applies_when": {"spend_tier": ["any"], "conversion_volume": ["any"], "aov_tier": ["any"], "market": ["any"]},
            "platform_era": "meta_2026", "checked": today.isoformat(), "authority_tier": 1, "rights": "public_reference",
            "source": {"kind": "platform_doc", "title": f"Meta for Developers: Graph API changelog {v}",
                       "url": f"https://developers.facebook.com/docs/graph-api/changelog/version{v[1:]}/", "tier": 1}}


def run(offline: Path | None = None, today: date | None = None, out: Path = OUT, cards: Path = CARDS) -> dict:
    global OUT
    OUT = out
    today = today or date.today()
    cfg = yaml.safe_load(SOURCES.read_text(encoding="utf-8"))
    state = load_state()
    (out / "pages").mkdir(parents=True, exist_ok=True)
    (out / "help").mkdir(parents=True, exist_ok=True)
    report = {"date": today.isoformat(), "pages": {}, "articles_changed": [], "errors": []}
    versions, deps = {"graph": [], "marketing": []}, []
    todo = list(cfg["pages"])
    while todo:
        p = todo.pop(0)
        try:
            raw = (offline / f"{p['id']}.html").read_text(encoding="utf-8") if offline else fetch(p["url"])
        except Exception as e:  # network or missing fixture: keep the last snapshot, say so
            report["errors"].append(f"{p['id']}: {e}")
            continue
        text = to_text(raw)
        (out / "pages" / f"{p['id']}.txt").write_text(text, encoding="utf-8")
        h, old = sha(text), state["pages"].get(p["id"], {})
        changed = bool(old) and old.get("hash") != h
        state["pages"][p["id"]] = {"hash": h, "checked": today.isoformat(), "url": p["url"],
                                   "changed": today.isoformat() if changed else old.get("changed")}
        report["pages"][p["id"]] = "changed" if changed else ("new" if not old else "same")
        if p["kind"] == "versions":
            versions = parse_versions(raw)
            # every version from the pinned one up to the newest has its own changelog page: read them all
            pin = pinned_version()
            pnum = tuple(int(x) for x in pin[1:].split(".")) if pin else (0,)
            for r in versions["graph"]:
                if tuple(int(x) for x in r["version"][1:].split(".")) >= pnum:
                    todo.append({"id": f"changelog_{r['version']}", "kind": "changelog",
                                 "url": f"https://developers.facebook.com/docs/graph-api/changelog/version{r['version'][1:]}/"})
        else:
            deps += deprecations(raw, p["id"])
    # help articles from saved connector answers
    plan = [{"tool": "ads_get_help_article", "args": {"search_query": h["query"]}, "save_as": f"help/incoming/{h['id']}.json",
             "expect_url_id": h.get("expect")} for h in cfg.get("help", [])]
    (out / "help_plan.json").write_text(json.dumps(plan, indent=1), encoding="utf-8")
    seen = {}
    for f in sorted((out / "help" / "incoming").glob("*.json")) if (out / "help" / "incoming").exists() else []:
        for a in help_articles(json.loads(f.read_text(encoding="utf-8"))):
            seen[a["url"]] = a
    for url, a in seen.items():
        old = state["articles"].get(url)
        if old and old["hash"] != a["hash"]:
            report["articles_changed"].append(url)
        state["articles"][url] = {"title": a["title"], "hash": a["hash"], "checked": today.isoformat(),
                                  "first_seen": (old or {}).get("first_seen", today.isoformat()),
                                  "changed": today.isoformat() if old and old["hash"] != a["hash"] else (old or {}).get("changed")}
        slug = re.sub(r"\D", "", url.rsplit("/", 1)[-1]) or sha(url)
        (out / "help" / f"{slug}.json").write_text(json.dumps(a, indent=1, ensure_ascii=False), encoding="utf-8")
    # rules -> review status
    rules = yaml.safe_load(RULES.read_text(encoding="utf-8"))["rules"] if RULES.exists() else []
    needs = []
    for r in rules:
        art = state["articles"].get(r["source"]["url"])
        if not art:
            continue
        rev = state["reviewed"].setdefault(r["id"], art["hash"])        # first sight: the rule was written from this text
        if rev != art["hash"]:
            needs.append(r["id"])
    pin = pin_status(pinned_version(), versions["marketing"], today)
    (out / "api_versions.json").write_text(json.dumps({**versions, "pin": pin}, indent=1), encoding="utf-8")
    (out / "deprecations.json").write_text(json.dumps(deps, indent=1, ensure_ascii=False), encoding="utf-8")
    (out / "state.json").write_text(json.dumps(state, indent=1), encoding="utf-8")
    out_cards = ([version_card(versions, pin, today)] if versions["marketing"] else []) + \
                [rule_card(i + 2, r, r["id"] in needs, today) for i, r in enumerate(rules)] +                 [deprecation_card(1001 + i, d, today) for i, d in enumerate(deps)]
    cards.parent.mkdir(parents=True, exist_ok=True)
    cards.write_text("".join(json.dumps(c, ensure_ascii=False) + "\n" for c in out_cards), encoding="utf-8")
    missing = [h["id"] for h in cfg.get("help", []) if h.get("expect") and not any(h["expect"] in u for u in seen)]
    report.update({"pin": pin, "graph_versions": len(versions["graph"]), "marketing_versions": len(versions["marketing"]),
                   "deprecation_sentences": len(deps), "articles": len(seen), "help_missing": missing,
                   "rules": len(rules), "rules_needing_review": needs, "cards": len(out_cards)})
    (out / "sync_report.json").write_text(json.dumps(report, indent=1), encoding="utf-8")
    md = [f"# Meta docs sync, {today.isoformat()}", "", f"**Pinned Marketing API version: {pin['status']}.** {pin.get('reason', '')}", "",
          f"Pages: " + ", ".join(f"{k} {v}" for k, v in report["pages"].items()),
          f"Policy articles on file: {len(seen)}; changed since last sync: {len(report['articles_changed'])}.",
          f"Rules needing a re-read: {', '.join(needs) or 'none'}.",
          f"Help areas with no saved answer yet: {', '.join(missing) or 'none'} (run help_plan.json through the connector).",
          f"Tier 1 cards written: {len(out_cards)}."]
    if report["errors"]:
        md += ["", "Errors (last snapshot kept): " + "; ".join(report["errors"])]
    (out / "sync_report.md").write_text("\n".join(md) + "\n", encoding="utf-8")
    return report


def mark_reviewed(rule_id: str) -> None:
    state = load_state()
    rules = {r["id"]: r for r in yaml.safe_load(RULES.read_text(encoding="utf-8"))["rules"]}
    art = state["articles"][rules[rule_id]["source"]["url"]]
    state["reviewed"][rule_id] = art["hash"]
    (OUT / "state.json").write_text(json.dumps(state, indent=1), encoding="utf-8")


def capture_help(item: str, transcript: Path, match: str) -> Path:
    """Copy one ads_get_help_article answer from the session transcript, exactly as returned."""
    from core.connect.mcp_capture import from_transcript
    text = from_transcript(transcript, match)
    json.loads(text)
    dest = OUT / "help" / "incoming" / f"{item}.json"
    dest.parent.mkdir(parents=True, exist_ok=True)
    dest.write_text(text, encoding="utf-8")
    return dest


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--offline")
    ap.add_argument("--today")
    ap.add_argument("--mark-reviewed")
    ap.add_argument("--capture", help="help item id from help_plan.json (with --from-transcript and --match)")
    ap.add_argument("--from-transcript")
    ap.add_argument("--match")
    a = ap.parse_args(argv)
    if a.capture:
        print(f"saved {capture_help(a.capture, Path(a.from_transcript), a.match)}")
        return 0
    if a.mark_reviewed:
        mark_reviewed(a.mark_reviewed)
        print(f"{a.mark_reviewed} marked reviewed")
        return 0
    r = run(Path(a.offline) if a.offline else None, date.fromisoformat(a.today) if a.today else None)
    print(json.dumps({k: v for k, v in r.items() if k != "pages"}, indent=1))
    return 2 if r["pin"]["status"] == "BLOCK" else 0


if __name__ == "__main__":
    sys.exit(main())
