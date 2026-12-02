"""Source library -> Playbook Cards, under the source-library contract. No model is called here: the model
writes cards (agents/d2c-meta-media-buyer/runtime/card_writer.md), this file decides which sources may be carded and
refuses any card that breaks the contract.

    python -m core.knowledge.card_compiler register <sources_dir> [--out knowledge/register]
    python -m core.knowledge.card_compiler check <cards.jsonl> [--sources <sources_dir>] [--today YYYY-MM-DD]

register   reads the header of every source (.md / .txt YAML front matter, or the "Header." block at the top of a
           .docx) and checks it against the contract: url (or the literal offline with title, author, date), rights
           (owned | public_reference | licensed | study_only, no default), why line, tier rules (a practitioner is
           never tier 1; no resolvable date -> tier 4), module codes (retired codes MKT, CAT, EXP refused), required
           extras (FIN jurisdiction, AMZ marketplace, PRD/AMZ mode, WLD cost_ceiling), never-produce subjects and the
           discard patterns. Writes register.csv (one row per source: status ready | fix_header | skip, and why) and
           headers_to_fix.md.
check      validates cards: JSON schema, 60-400 words, license-clean (no 12-word run copied from the source and under
           5% shared 8-word phrases, for every source; licensed and study_only sources can never ship raw text), the
           tier cap from the source header, freshness (Meta-mechanics cards older than 18 months are retirement
           candidates and lose weight), and FIN / OPS preconditions on cards that spend money or need people. Writes
           <cards>.check.json; exit 1 if any card is refused.
"""

from __future__ import annotations

import argparse
import csv
import json
import re
import sys
import zipfile
from dataclasses import dataclass, field
from datetime import date
from pathlib import Path

REPO = Path(__file__).resolve().parents[2]
SCHEMA = Path(__file__).with_name("playbook_card.schema.json")

MODULES = {"PRD", "AVT", "OFF", "BRD", "SET", "MEA", "LPG", "SPD", "CRO", "MCR", "ADC", "GAD", "ORG", "EML", "SEO", "AEO",
           "CXP", "COG", "WLD", "FIN", "OPS", "AMZ", "SEC", "DEP", "MULTI"}
RETIRED = {"MKT", "CAT", "EXP", "FPM", "CRE", "MED", "WEB", "CUST"}
RIGHTS = {"owned", "public_reference", "licensed", "study_only"}
NEVER_FIELDS = {"id", "source_date", "verified_at", "date_of_upload", "decay_risk", "check"}
KEYS = {"url", "rights", "why", "date", "title", "author", "org", "platform", "platforms", "mode", "jurisdiction",
        "marketplace", "cost_ceiling", "modules", "topics", "tier", "scope_hint", "watch", "covers", "assets", "timestamps",
        *NEVER_FIELDS}
NEVER_PRODUCE = [(r"dropship", "PRD", "dropshipping: different economics"),
                 (r"online arbitrage|retail arbitrage", "AMZ", "amazon arbitrage"),
                 (r"review (manipulation|swap)|rank (gaming|manipulation)", "AMZ", "review or rank manipulation"),
                 (r"tax (avoidance|loophole|haven)", "FIN", "aggressive tax structuring")]
DISCARD = [(r"\bwhat is (geo|aeo|seo)\b|for beginners\b", "what-is explainer: a model already knows this"),
           (r"\b\d+ (powerful |must-know )?statistics\b", "statistics listicle: keep only with sample and source per number"),
           (r"\bmade me \$|overnight\b|\$\d+(\.\d+)?[mk]/m(onth)?\b", "revenue-claim title: check for thresholds first"),
           (r"\b(multipliers|five dysfunctions)\b", "general management book: no ecommerce capacity numbers")]
PRACTITIONER_HINTS = r"youtube\.com|youtu\.be|podcast|spotify|interview|twitter\.com|x\.com|linkedin\.com"
TIER1_HOSTS = r"developers\.facebook\.com|facebook\.com/business/help|transparency\.meta\.com|developers\.google\.com|" \
              r"support\.google\.com|shopify\.dev|help\.shopify\.com|sellercentral|klaviyo\.com/docs|help\.klaviyo"
META_ERAS = {"meta_pre_2024", "meta_2024", "meta_2025_andromeda", "meta_2026"}
CARD_ID_RE = re.compile(r"^(?:MB|CR|LP|GA|SA|OS|EM)-[A-Z]{2,4}-[0-9]{4}$")
MONEY_TOPICS = {"budget_and_scaling", "creative_testing", "bidding", "offers_and_promos"}


# ---- reading sources -------------------------------------------------------------------------------------------
def docx_lines(path: Path) -> list[str]:
    x = zipfile.ZipFile(path).read("word/document.xml").decode("utf-8", "ignore")
    out = []
    for p in re.findall(r"<w:p[ >].*?</w:p>", x, flags=re.S):
        t = re.sub(r"<[^>]+>", "", p)
        out.append(t.replace("&amp;", "&").replace("&quot;", '"').replace("&lt;", "<").replace("&gt;", ">").replace("&#39;", "'"))
    return out


def source_text(path: Path) -> str:
    if path.suffix.lower() == ".docx":
        return "\n".join(docx_lines(path))
    return path.read_text(encoding="utf-8", errors="ignore")


def parse_header(lines: list[str]) -> tuple[dict, list[str]]:
    """key: value lines inside --- fences or after a 'Header.' line, at the top of the document. Returns (fields,
    problems). Lists like [MCR, MEA] become lists; a value continued on the next line is joined."""
    problems, h, start = [], {}, None
    for i, ln in enumerate(lines[:80]):
        s = ln.strip()
        if s == "---" or s.lower().rstrip(".") == "header":
            start = i + 1
            break
        m = re.match(r"^header\.?\s+(\w+:.*)$", s, flags=re.I)
        if m:                                   # the whole header on one line: "Header. url: ... rights: ... why: ..."
            keys = "|".join(sorted(KEYS, key=len, reverse=True))
            parts = re.split(rf"(?:^|\s)({keys}):", m.group(1))
            lines = [f"{k}: {v.strip()}" for k, v in zip(parts[1::2], parts[2::2])]
            start = 0
            break
    if start is None:
        return {}, ["no header block at the top"]
    last = None
    for ln in lines[start:start + 40]:
        s = ln.strip()
        if s == "---" or (not s and h):
            break
        m = re.match(r"^([a-z_]+):\s*(.*)$", s)
        if m and m.group(1) in KEYS:
            last = m.group(1)
            if last in h:
                problems.append(f"field {last} appears twice")
            h[last] = m.group(2).strip()
        elif m and m.group(1) not in KEYS:
            problems.append(f"invented field {m.group(1)}")
            last = None
        elif last and s:
            h[last] += " " + s
        elif h:
            break
    for k, v in list(h.items()):
        if v.startswith("[") and v.endswith("]"):
            h[k] = [x.strip().strip("'\"") for x in v[1:-1].split(",") if x.strip()]
    return h, problems


@dataclass
class Source:
    path: str
    folder_module: str
    header: dict
    status: str = "ready"
    reasons: list[str] = field(default_factory=list)
    tier_cap: int = 4


def check_header(path: Path, h: dict, problems: list[str]) -> Source:
    folder = re.sub(r"^\d+-([A-Z]{3}).*", r"\1", path.parent.name) if re.match(r"^\d+-[A-Z]{3}", path.parent.name) else "MULTI"
    s = Source(str(path), folder, h)
    r = s.reasons
    r += problems
    url = str(h.get("url", "")).strip()
    if not url:
        r.append("url empty: write the source url, or offline with title, author and date")
    elif url == "offline" and not all(h.get(k) for k in ("title", "author", "date")):
        r.append("url offline but title, author or date missing")
    rights = str(h.get("rights", "")).strip()
    if rights not in RIGHTS:
        r.append(f"rights must be one of {sorted(RIGHTS)} (no default)")
    if not str(h.get("why", "")).strip():
        r.append("no why line: if you cannot write one, do not capture the source")
    for k in NEVER_FIELDS & set(h):
        r.append(f"field {k} is never written (the pipeline owns it)")
    mods = h.get("modules") or [folder]
    mods = mods if isinstance(mods, list) else [mods]
    bad = [m for m in mods if m.upper() not in MODULES]
    if bad:
        r.append(("retired module code " if set(m.upper() for m in bad) & RETIRED else "unknown module code ") + ", ".join(bad))
    primary = str(mods[0]).upper() if mods else folder
    if len(mods) >= 5 and folder != "MULTI":
        r.append("5 or more modules: file it in 99-multi")
    need = {"FIN": "jurisdiction", "AMZ": "marketplace", "WLD": "cost_ceiling"}
    if primary in need and not h.get(need[primary]):
        r.append(f"{primary} needs {need[primary]}")
    if primary in ("PRD", "AMZ") and not h.get("mode"):
        r.append(f"{primary} needs mode")
    # tier
    try:
        tier = int(str(h.get("tier", "4")).strip()[:1])
    except ValueError:
        tier = 4
    d = str(h.get("date", "")).strip()
    undated = (d in ("", "unknown", "nodate") and not re.search(r"\d{4}-\d{2}", path.name))
    if tier == 1 and not re.search(TIER1_HOSTS, url):
        r.append("tier 1 is platform primary source only: this is tier 3 at most")
        tier = 3
    if re.search(PRACTITIONER_HINTS, url) and tier < 3:
        r.append(f"a practitioner source is tier 3, not tier {tier}")
        tier = 3
    if undated and url != "offline":
        tier = 4
    s.tier_cap = tier
    title = f"{path.stem} {h.get('title', '')} {h.get('why', '')}".lower()
    for pat, mod, why in NEVER_PRODUCE:
        if re.search(pat, title) and (mod == primary or mod in [str(m).upper() for m in mods]):
            s.status, s.reasons = "skip", [f"never produce: {why}"]
            return s
    for pat, why in DISCARD:
        if re.search(pat, title):
            r.append(f"discard test: {why}")
    s.status = "fix_header" if any(not x.startswith("discard test") for x in r) else ("ready" if not r else "review")
    return s


def register(sources_dir: Path) -> list[Source]:
    out = []
    for p in sorted(sources_dir.rglob("*")):
        if p.suffix.lower() not in (".md", ".txt", ".docx") or p.name.startswith("_") or "_templates" in p.parts \
                or "_receipts" in p.parts or "00-inbox" in p.parts:
            continue
        try:
            lines = docx_lines(p) if p.suffix.lower() == ".docx" else p.read_text(encoding="utf-8", errors="ignore").splitlines()
        except (zipfile.BadZipFile, KeyError) as e:
            out.append(Source(str(p), "?", {}, "fix_header", [f"unreadable: {e}"]))
            continue
        h, problems = parse_header(lines)
        out.append(check_header(p, h, problems))
    return out


def write_register(srcs: list[Source], out: Path, base: Path) -> dict:
    out.mkdir(parents=True, exist_ok=True)
    with open(out / "register.csv", "w", newline="", encoding="utf-8") as f:
        w = csv.writer(f)
        w.writerow(["file", "module", "status", "rights", "tier_cap", "url", "reasons"])
        for s in srcs:
            w.writerow([str(Path(s.path).relative_to(base)), s.folder_module, s.status, s.header.get("rights", ""), s.tier_cap,
                        s.header.get("url", ""), "; ".join(s.reasons)])
    fix = [s for s in srcs if s.status == "fix_header"]
    md = ["# Headers to fix", "", f"{len(fix)} of {len(srcs)} sources. Fix the header at the top of each file; nothing else changes.", ""]
    for s in fix:
        md += [f"## {Path(s.path).relative_to(base)}", *[f"- {x}" for x in s.reasons], ""]
    (out / "headers_to_fix.md").write_text("\n".join(md), encoding="utf-8")
    counts: dict[str, int] = {}
    for s in srcs:
        counts[s.status] = counts.get(s.status, 0) + 1
    return {"sources": len(srcs), "by_status": counts,
            "by_rights": {k: sum(1 for s in srcs if s.header.get("rights") == k) for k in sorted(RIGHTS)}}


# ---- checking cards --------------------------------------------------------------------------------------------
def words(t: str) -> list[str]:
    return re.findall(r"[a-z0-9%₹$']+", t.lower())


def copied(card_text: str, src_text: str, run: int = 12, gram: int = 8) -> tuple[int, float]:
    """Longest word run the card shares with the source (capped at `run`), and the share of the card's 8-word
    phrases that appear in the source."""
    cw, sw = words(card_text), words(src_text)
    if len(cw) < gram or not sw:
        return 0, 0.0
    sgrams = {tuple(sw[i:i + gram]) for i in range(len(sw) - gram + 1)}
    cg = [tuple(cw[i:i + gram]) for i in range(len(cw) - gram + 1)]
    hits = [g in sgrams for g in cg]
    longest, cur = 0, 0
    for h in hits:
        cur = cur + 1 if h else 0
        longest = max(longest, cur)
    return (longest + gram - 1 if longest else 0), sum(hits) / len(hits)


def check_card(c: dict, validator, today: date, src_text: str | None, src_header: dict | None) -> dict:
    errs, warns = [], []
    for e in validator.iter_errors(c):
        errs.append(f"schema: {e.message[:140]}")
    cid = str(c.get("id") or "")
    if cid and not CARD_ID_RE.match(cid):
        errs.append(f"invalid card id {cid}: must match (MB|CR|LP|GA|SA|OS|EM)-XX-0000")
    mods = c.get("modules")
    if mods is not None:
        mod_list = mods if isinstance(mods, list) else [mods]
        bad_mods = [str(m).upper() for m in mod_list if str(m).upper() not in MODULES]
        if bad_mods:
            prefix = "retired module code " if (set(bad_mods) & RETIRED) else "unknown module code "
            errs.append(prefix + ", ".join(bad_mods))
    body = c.get("body", "")
    n = len(words(body))
    if not 60 <= n <= 400:
        errs.append(f"body is {n} words (60-400)")
    if src_text:
        run, share = copied(f"{c.get('claim', '')} {body} {' '.join(c.get('steps', []))}", src_text)
        if run >= 12:
            errs.append(f"copies a {run}-word run from the source: rewrite in own words")
        elif share >= 0.05:
            errs.append(f"{share:.0%} of its 8-word phrases come from the source: rewrite in own words")
    rights = (src_header or {}).get("rights") or c.get("rights")
    if rights in ("licensed", "study_only") and c.get("source", {}).get("quote"):
        errs.append(f"{rights} source: cards may not carry quotes")
    if src_header:
        cap = check_header(Path(c.get("source", {}).get("file", "x/x")), src_header, []).tier_cap
        if cap >= 3 and c.get("authority_tier") == 1 and c.get("source", {}).get("kind") != "founder":
            errs.append(f"authority 1 is for founder rules and platform docs; this source caps at tier {cap}")
    if c.get("platform_era") in META_ERAS and not (c.get("source", {}).get("kind") == "platform_doc" and c.get("checked")):
        pub = c.get("published") or ""
        m = re.match(r"(\d{4})-(\d{2})", pub)
        if m:
            age = (today.year - int(m.group(1))) * 12 + today.month - int(m.group(2))
            if age > 18:
                warns.append(f"Meta mechanics card is {age} months old: retirement candidate (weight decays)")
        else:
            warns.append("Meta mechanics card with no published date: cannot age it")
    if c.get("topic") in MONEY_TOPICS and not (c.get("preconditions") or {}).get("cash"):
        warns.append("spends money but states no cash precondition (FIN)")
    if c.get("topic") in ("creative_testing", "creative_strategy") and not (c.get("preconditions") or {}).get("team"):
        warns.append("needs production capacity but states no team precondition (OPS)")
    return {"id": c.get("id"), "status": "REFUSED" if errs else ("WARN" if warns else "OK"), "errors": errs, "warnings": warns}


def check(cards_path: Path, sources_dir: Path | None, today: date) -> dict:
    import jsonschema
    validator = jsonschema.Draft202012Validator(json.loads(SCHEMA.read_text(encoding="utf-8")))
    cache: dict[str, tuple[str | None, dict | None]] = {}
    rows = []
    for ln in cards_path.read_text(encoding="utf-8").splitlines():
        if not ln.strip():
            continue
        c = json.loads(ln)
        f = c.get("source", {}).get("file")
        if f and f not in cache:
            p = Path(f)
            if not p.exists() and sources_dir:
                hits = list(sources_dir.rglob(p.name))
                p = hits[0] if hits else p
            if p.exists():
                lines = docx_lines(p) if p.suffix.lower() == ".docx" else p.read_text(encoding="utf-8", errors="ignore").splitlines()
                cache[f] = ("\n".join(lines), parse_header(lines)[0])
            else:
                cache[f] = (None, None)
        st, sh = cache.get(f, (None, None)) if f else (None, None)
        rows.append(check_card(c, validator, today, st, sh))
    res = {"cards": len(rows), "ok": sum(r["status"] == "OK" for r in rows), "warn": sum(r["status"] == "WARN" for r in rows),
           "refused": sum(r["status"] == "REFUSED" for r in rows), "rows": rows}
    cards_path.with_suffix(".check.json").write_text(json.dumps(res, indent=1, ensure_ascii=False), encoding="utf-8")
    return res


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = ap.add_subparsers(dest="cmd", required=True)
    a = sub.add_parser("register")
    a.add_argument("sources")
    a.add_argument("--out", default=str(REPO / "knowledge" / "register"))
    b = sub.add_parser("check")
    b.add_argument("cards")
    b.add_argument("--sources")
    b.add_argument("--today", default=date.today().isoformat())
    x = ap.parse_args(argv)
    if x.cmd == "register":
        base = Path(x.sources)
        print(json.dumps(write_register(register(base), Path(x.out), base), indent=1))
        return 0
    r = check(Path(x.cards), Path(x.sources) if x.sources else None, date.fromisoformat(x.today))
    print(json.dumps({k: v for k, v in r.items() if k != "rows"}, indent=1))
    return 1 if r["refused"] else 0


if __name__ == "__main__":
    sys.exit(main())
