"""The AEO fix list (action cards) and the rerun log.

Method adapted from openaeo's "Deciding what to fix" and "Tracking over time" (knowledge/method/, https://github.com/wespreadjam/openaeo).
MIT License. Copyright (c) 2026 openaeo contributors. Full notice: knowledge/playbooks/seo_aeo/OPENAEO_LICENSE.

Rules kept from that method:
  - no evidence, no action: every card points at questions, answers, URLs or a check; a card with none is dropped
  - one deliverable per card, and each card says who wins now and why, with a number
  - outreach goes to independent sites, never to a rival's own pages
  - before a "new page", look for a page the store already has and make it a page edit instead
  - rank by how many answers a card could move, with questions close to buying (alternatives, vs, price) weighted up
  - if the brand already wins, the right fix list is empty

Pure functions. No network, no files.
"""

from __future__ import annotations

import hashlib
import re
from collections import Counter, defaultdict

from core.engine import aeo_score

_TECH_CATEGORIES = {"ai_crawlers", "cdn", "raw_html", "price_text", "noindex", "blocked_fetch"}
_STOP = {"the", "a", "an", "for", "to", "of", "and", "or", "in", "on", "is", "are", "my", "i", "what", "how", "best",
         "that", "with", "do", "does", "should", "get", "which", "it", "this", "be", "can", "under", "vs"}


def _cid(*parts: str) -> str:
    return "act_" + hashlib.sha1("|".join(parts).encode("utf-8")).hexdigest()[:10]


def _host(url: str) -> str:
    return aeo_score.host_of(url)


def _words(text: str) -> set[str]:
    return {w for w in re.findall(r"[a-z0-9]+", str(text or "").lower()) if len(w) >= 3 and w not in _STOP}


def _existing_page(query: str, pages: list[dict]) -> dict | None:
    """A crawled page that already covers this question (most of its words in the page title or URL)."""
    want = _words(query)
    if not want:
        return None
    best, best_hit = None, 0.0
    for p in pages or []:
        if int(p.get("status_code") or 0) != 200:
            continue
        have = _words(str(p.get("title") or "") + " " + str(p.get("url") or "").replace("-", " ").replace("/", " "))
        hit = len(want & have) / len(want)
        if hit > best_hit:
            best, best_hit = p, hit
    return best if best_hit >= 0.6 else None


def _weight(rows: list[dict], type_weights: dict[str, int]) -> float:
    return sum(type_weights.get(str(r.get("type") or "best"), 10) for r in rows) / 10.0


def _prompts(rows: list[dict]) -> list[dict]:
    seen: dict[str, dict] = {}
    for r in rows:
        seen.setdefault(str(r.get("query_id")), {"id": r.get("query_id"), "query": r.get("query"), "type": r.get("type")})
    return list(seen.values())


def build_action_cards(
    *,
    run: dict | None,
    brand_name: str,
    competitor_domains: list[str],
    audit: dict | None,
    wrong_facts: list[dict],
    existing: list[dict],
    type_weights: dict[str, int],
) -> list[dict]:
    cards: list[dict] = []
    rows = aeo_score.scored_rows((run or {}).get("results") or [])
    n_rows = len(rows)
    rival_hosts = {_host(d) for d in competitor_domains or [] if d}
    pages = (audit or {}).get("pages") or []

    # 1. Technical defects that stop engines reading the store at all.
    for iss in (audit or {}).get("issues") or []:
        if iss.get("category") not in _TECH_CATEGORIES or iss.get("severity") not in ("critical", "high"):
            continue
        ev = [e for e in [iss.get("captured_excerpt"), *(iss.get("affected_urls") or [])[:3]] if e]
        cards.append({
            "id": _cid("technical", str(iss.get("id"))),
            "title": iss.get("title"),
            "type": "technical",
            "gap": "technical defect",
            "score": 6.0 + (4.0 if iss.get("severity") == "critical" else 0.0) + n_rows * 0.1,
            "why": f"The site check found this on {len(iss.get('affected_urls') or [])} URL(s). It can stop engines reading those pages for every question.",
            "who_wins": "",
            "evidence": ev,
            "target_prompts": [],
            "sources": (iss.get("affected_urls") or [])[:5],
            "deliverable": iss.get("acceptance_criteria") or iss.get("remediation_after") or "",
            "draft": None,
        })

    # 2. Wrong facts, fixed at the page the answer took them from.
    groups: dict[str, list[dict]] = defaultdict(list)
    for w in wrong_facts or []:
        if w.get("status", "open") == "open":
            groups[f"{w.get('mismatch_type')}|{w.get('brand_brain_truth')}"].append(w)
    for key, ws in groups.items():
        third = sorted({u for w in ws for u in (w.get("source_urls") or [])})
        mt = str(ws[0].get("mismatch_type") or "")
        label = {"price_mismatch": "price", "wrong_policy": "policy", "outdated_offer": "offer",
                 "missing_sku": "product listing"}.get(mt, mt.replace("_", " ") or "fact")
        cards.append({
            "id": _cid("wrong_fact", key),
            "title": f"Fix the wrong {label} where AI reads it" + (f" ({_host(third[0])})" if third else ""),
            "type": "outreach" if third else "page edit",
            "gap": "wrong claim",
            "score": 5.0 + 2.0 * len(ws),
            "why": f"{len(ws)} answer(s) state this wrong: {ws[0].get('ai_claim')}",
            "who_wins": "",
            "evidence": [f"{w.get('engine')}: {w.get('ai_claim')}" for w in ws[:5]] + [f"Truth: {ws[0].get('brand_brain_truth')}"],
            "target_prompts": [{"id": w.get("query_id"), "query": w.get("query"), "type": ""} for w in ws[:6]],
            "sources": third[:5],
            # Own pages first: most wrong claims trace back to the brand's own stale pages.
            "deliverable": (f"Check your own pages state the right figure, then send one correction request to {_host(third[0])} "
                            "with a link to the page that shows it."
                            if third else f"Update {ws[0].get('source_fix_action') or 'the product page'} so the right figure is in plain text."),
            "draft": None,
        })

    by_reason: dict[str, list[dict]] = defaultdict(list)
    for r in rows:
        if r.get("lost_reason"):
            by_reason[r["lost_reason"]].append(r)

    # 3. Cited, not picked: the answer reads the brand's own page and still picks someone else.
    owned_hits: dict[str, list[dict]] = defaultdict(list)
    for r in by_reason.get("cited_not_picked", []):
        for c in r.get("citations") or []:
            if c.get("is_owned"):
                owned_hits[c.get("canonical_url")].append(r)
    for url, rs in owned_hits.items():
        rivals = Counter(b for x in rs for b in aeo_score.effective_recommended(x)[:1])
        top = rivals.most_common(1)[0][0] if rivals else "others"
        cards.append({
            "id": _cid("cited_not_picked", url),
            "title": f"Open {url} with who it is for, the price and how it compares",
            "type": "page edit",
            "gap": "own page read, rival won",
            "score": 3.0 + _weight(rs, type_weights),
            "why": f"{len(rs)} answer(s) read this page and still recommended {top} first.",
            "who_wins": f"{top} is picked first in {rivals.get(top, 0)} of them.",
            "evidence": [f"{x.get('engine')}: {x.get('query')}" for x in rs[:5]],
            "target_prompts": _prompts(rs),
            "sources": [url],
            "deliverable": f"Edit {url}: a two-line opener that says what it is, who it is for, the price and how it compares.",
            "draft": {"content_type": "page_refresh", "target_url": url},
        })

    # 4. Named, not picked: build the honest comparison with the rival that wins.
    rival_rows: dict[str, list[dict]] = defaultdict(list)
    for r in by_reason.get("named_not_picked", []):
        recs = [b for b in aeo_score.effective_recommended(r) if b != brand_name]
        if recs:
            rival_rows[recs[0]].append(r)
    for rival, rs in rival_rows.items():
        page = _existing_page(f"{brand_name} vs {rival}", pages)
        cards.append({
            "id": _cid("named_not_picked", rival),
            "title": (f"Add a fair {brand_name} vs {rival} section to {page['url']}" if page
                      else f"Publish an honest {brand_name} vs {rival} page"),
            "type": "page edit" if page else "new page",
            "gap": "unclear positioning",
            "score": 2.0 + _weight(rs, type_weights),
            "why": f"{len(rs)} answer(s) name {brand_name} but recommend {rival} first.",
            "who_wins": f"{rival}, picked first in {len(rs)} answer(s).",
            "evidence": [f"{x.get('engine')}: {x.get('query')}" for x in rs[:5]],
            "target_prompts": _prompts(rs),
            "sources": sorted({c.get("canonical_url") for x in rs for c in (x.get("citations") or []) if not c.get("is_owned")})[:5],
            "deliverable": "One comparison with prices and facts for both brands, and who each one suits.",
            "draft": {"content_type": "comparison", "competitor": rival, "target_url": page["url"] if page else ""},
        })

    # 5. Not in the running: get onto the independent pages the answers cite.
    url_rows: dict[str, list[dict]] = defaultdict(list)
    for r in by_reason.get("not_in_running", []):
        for c in r.get("citations") or []:
            cu = c.get("canonical_url")
            h = _host(cu or "")
            if not cu or c.get("is_owned") or any(h == rh or h.endswith("." + rh) for rh in rival_hosts):
                continue
            url_rows[cu].append(r)
    for url, rs in sorted(url_rows.items(), key=lambda kv: -len(kv[1]))[:5]:
        names = Counter(b for x in rs for b in aeo_score.effective_recommended(x))
        named = ", ".join(n for n, _ in names.most_common(3)) or "other brands"
        cards.append({
            "id": _cid("outreach", url),
            "title": f"Get onto {_host(url)}",
            "type": "outreach",
            "gap": "left off a cited list",
            "score": 1.5 + _weight(rs, type_weights),
            "why": f"Cited in {len(rs)} answer(s) that recommend {named} and do not name {brand_name}.",
            "who_wins": named,
            "evidence": [f"{x.get('engine')}: {x.get('query')}" for x in rs[:5]],
            "target_prompts": _prompts(rs),
            "sources": [url],
            "deliverable": f"One pitch to the editor of {url} with your product facts. Never sent without your yes.",
            "draft": {"outreach_url": url},
        })

    # 6. Up for grabs: nobody is recommended yet. Answer the exact question.
    open_rows = by_reason.get("open_ground", [])
    by_q: dict[str, list[dict]] = defaultdict(list)
    for r in open_rows:
        by_q[str(r.get("query_id"))].append(r)
    ranked_q = sorted(by_q.values(), key=lambda rs: -_weight(rs, type_weights))[:5]
    for rs in ranked_q:
        q = rs[0].get("query") or ""
        page = _existing_page(q, pages)
        cards.append({
            "id": _cid("open_ground", str(rs[0].get("query_id"))),
            "title": (f"Answer \"{q}\" at the top of {page['url']}" if page else f"Publish a clear answer to \"{q}\""),
            "type": "page edit" if page else "new page",
            "gap": "no page for the intent",
            "score": 1.0 + _weight(rs, type_weights),
            "why": f"{len(rs)} answer(s) to this question recommend no brand at all. Nobody owns it yet.",
            "who_wins": "Nobody yet.",
            "evidence": [f"{x.get('engine')}: no brand recommended" for x in rs[:5]],
            "target_prompts": _prompts(rs),
            "sources": sorted({c.get("canonical_url") for x in rs for c in (x.get("citations") or [])})[:5],
            "deliverable": "One page that answers the question in its first two sentences, with your facts.",
            "draft": {"content_type": "page_refresh" if page else "buying_guide", "topic": q,
                      "target_url": page["url"] if page else ""},
        })

    # Evidence gate, one card per id, rank and grade.
    seen: set[str] = set()
    kept: list[dict] = []
    for c in cards:
        if not c.get("evidence") or c["id"] in seen:
            continue
        seen.add(c["id"])
        kept.append(c)
    kept.sort(key=lambda c: -float(c.get("score") or 0))
    n = len(kept)
    prev = {c.get("id"): c for c in existing or []}
    for i, c in enumerate(kept):
        c["score"] = round(float(c["score"]), 1)
        c["impact"] = "high" if i < max(1, round(n * 0.4)) else ("medium" if i < round(n * 0.85) else "low")
        old = prev.get(c["id"]) or {}
        c["status"] = old.get("status", "open")
        for k in ("shipped_url", "shipped_at", "notes"):
            if old.get(k):
                c[k] = old[k]
    # Shipped or dismissed cards stay listed even when the evidence moved on.
    for cid, old in prev.items():
        if cid not in seen and old.get("status") in ("shipped", "dismissed"):
            kept.append(old)
    return kept


def rerun_log(runs: list[dict], shipped: list[dict]) -> list[dict]:
    """One row per run, newest first: the numbers, whether it compares with an earlier run, and what shipped."""
    rows: list[dict] = []
    for run in runs or []:
        sc = run.get("score") or {}
        delta = run.get("run_delta") or {}
        comp = (run.get("competitor_map") or [{}])[0] if run.get("competitor_map") else {}
        rows.append({
            "run_id": run.get("id"),
            "date": str(run.get("created_at") or "")[:10],
            "source": run.get("source", "auto"),
            "engines": run.get("engines") or [],
            "answers": sc.get("answers", 0),
            "named": sc.get("named", 0),
            "recommended": sc.get("recommended", 0),
            "cited": sc.get("cited", 0),
            "first_place": sc.get("first_place", 0),
            "up_for_grabs": len(sc.get("up_for_grabs") or []),
            "top_rival": comp.get("name") or "",
            "top_rival_recommended": comp.get("recommended_count", 0),
            "compared_with": delta.get("prev_run_id"),
            "named_delta_pts": delta.get("mention_rate_delta_pts"),
            "p_named": delta.get("p_named"),
            "within_noise": delta.get("within_noise"),
            "shipped_since": len(delta.get("shipped_since") or []),
            "changed": len(delta.get("changed") or []),
            "changed_citing_shipped": len(delta.get("changed_citing_shipped") or []),
        })
    return rows
