"""Full-Stack Claude Copilot Brain, Multi-Thread Conversation Store & Action Execution API.

Provides a ChatGPT-style conversational media-buyer copilot backed by the owner's configured
model (`core.models` task `"copilot"`, defaulting to Claude on the owner's plan) with live
full-stack brand context (local time anchor, live Today snapshot, 30d/7d performance, active &
paused Meta campaigns/ad sets with exact Meta IDs, pending recommendations, 13 Living Brand
Playbooks + Playbook #13 Landing Pages, Creative Studio ideas, scheduled jobs, and dynamic
on-demand DuckDB slices).

Routes (registered via core.console.desk_routes):
  GET  /api/desk/copilot/state            threads, active thread, schedules, daemon, mode, model & starter prompts
  POST /api/desk/copilot/send             send a message -> full-stack context -> Claude -> validated Action Cards
  POST /api/desk/copilot/thread           create / select / delete / rename conversation threads
  POST /api/desk/copilot/execute          execute immediately (controls.create) or schedule (scheduler.add_job)
  GET  /api/desk/copilot/schedules        list scheduled actions & background daemon status
  POST /api/desk/copilot/schedule/action  cancel / run_now / delete / reschedule an existing scheduled job
"""

from __future__ import annotations

import json
import os
import re
import secrets
import threading
import time
from datetime import date, datetime, timedelta
from pathlib import Path
from typing import Any

from core import models
from core.console import api, controls, live_today, playbooks
from core.console.desk_routes import get as route_get
from core.console.desk_routes import post as route_post

# ------------------------------------------------------------------ Constants & Locks

MAX_THREADS = 30
MAX_MESSAGES = 80
MAX_TITLE_LEN = 54
HISTORY_TURNS_FOR_PROMPT = 12

_STORE_LOCK = threading.RLock()
_DIGEST_CACHE_LOCK = threading.Lock()
_DIGEST_CACHE: dict[tuple[str, float], tuple[float, dict]] = {}
_DIGEST_CACHE_TTL_S = 60.0
_CACHE_MAX = 16   # brands kept in each of the small caches here

_ACTIONS_FENCE_RE = re.compile(r"```actions\s*\n(.*?)\n```", re.IGNORECASE | re.DOTALL)

_ACTION_TYPE_ALIASES: dict[str, str] = {
    "pause": "pause",
    "turn_off": "pause",
    "turnoff": "pause",
    "stop": "pause",
    "disable": "pause",
    "kill": "pause",
    "restart": "restart",
    "enable": "restart",
    "turn_on": "restart",
    "turnon": "restart",
    "unpause": "restart",
    "resume": "restart",
    "activate": "restart",
    "start": "restart",
    "budget": "budget",
    "change_budget": "budget",
    "set_budget": "budget",
    "scale": "budget",
    "cut_budget": "budget",
    "launch_draft": "launch_draft",
    "launch": "launch_draft",
    "new_campaign": "launch_draft",
    "create_campaign": "launch_draft",
    "reminder": "reminder",
    "remind": "reminder",
    "alert": "reminder",
    "cancel_schedule": "cancel_schedule",
    "cancel_job": "cancel_schedule",
    "unschedule": "cancel_schedule",
    "navigate": "navigate",
    "open": "navigate",
    "goto": "navigate",
}

_VALID_ACTION_TYPES = frozenset({
    "pause",
    "restart",
    "budget",
    "launch_draft",
    "reminder",
    "cancel_schedule",
    "navigate",
})

_LEVEL_ALIASES: dict[str, str] = {
    "campaign": "campaign",
    "campaigns": "campaign",
    "adset": "adset",
    "ad_set": "adset",
    "adsets": "adset",
    "ad": "ad",
    "ads": "ad",
}

_STOPWORDS = frozenset({
    "the", "and", "for", "with", "that", "this", "from", "your", "you", "our", "are", "was",
    "were", "have", "has", "not", "but", "all", "can", "will", "just", "more", "out", "about",
    "into", "turn", "off", "pause", "start", "campaign", "campaigns", "adset", "adsets",
    "midnight", "tonight", "tomorrow", "today", "schedule", "please", "now", "budget",
})

_NAVIGATE_SCREEN_LABELS: dict[str, str] = {
    "brand-overview": "Overall Brand",
    "brandbrain": "Brand Brain",
    "coherence": "Coherence",
    "experiment-log": "Experiment Log",
    "founder": "Founder",
    "mix": "Channels mix",
    "chat": "Atlas AI",
    "today": "Meta Overview",
    "manager": "Ads Manager",
    "actions": "Actions",
    "analysis": "Analysis",
    "plan": "Plan next",
    "launch": "Launch",
    "playbooks": "Playbooks",
    "google-overview": "Google Overview",
    "google-keywords": "Keywords & Negatives",
    "google-audit": "Feed & Bidding",
    "creative-static": "Static Studio",
    "creative-video": "Video Studio",
    "creative-influencers": "Influencers",
    "creative-google": "Google Ad Copy",
    "seo-aeo-board": "AEO Query Board",
    "weekly-moves": "This week's moves",
    "seo-geo": "AEO / GEO",
    "seo-launch": "SEO Launch & Watch",
    "seo-audit": "SEO Audit",
    "seo-content": "SEO Content",
    "lp-builder": "LP Builder",
    "lp-cro": "CRO Studio",
    "lp-speed": "Speed Lab",
    "library": "Skills library",
    "bottleneck": "Bottleneck analysis",
    "profit": "Profit",
    "budget": "Budget",
    "pacing": "Pacing",
    "stock": "Stock",
    "experiments": "Experiments",
    "signals": "Signals",
    "lift": "Lift",
    "simulator": "Simulator",
    "lessons": "Lessons",
    "valuerules": "Value Rules",
    "ads": "Ads",
    "agent": "Agent",
    "approvals": "Approvals",
    "goals": "Goals",
    "data": "Data",
    "sources": "Sources",
    "inputs": "Input costs",
    "shipping": "Shipping",
    "costs": "Costs",
    "capi": "Profit to Meta",
    "memory": "Memory",
    "learn": "Learning",
    "rules": "Rules",
    "log": "Log",
    "traces": "Traces",
    "people": "People",
    "setup": "Setup",
    "settings": "Settings",
    "insights": "Insights",
}
_NAVIGATE_ALLOWLIST = frozenset(_NAVIGATE_SCREEN_LABELS.keys())


def _strip_em_dashes_obj(obj: Any) -> Any:
    if isinstance(obj, str):
        return obj.replace("\u2014", " - ")
    if isinstance(obj, list):
        return [_strip_em_dashes_obj(x) for x in obj]
    if isinstance(obj, dict):
        return {k: _strip_em_dashes_obj(v) for k, v in obj.items()}
    return obj


# ------------------------------------------------------------------ Phase 8: Playbook cards & Experiment Log context
#
# Read-only. Nothing here writes: card retrieval reads knowledge/playbooks/*, and the Experiment
# Log context reads outputs/desk/recursive_experiments.json through experiment_log's hub.

PLAYBOOK_CARD_ID_RE = re.compile(r"\b(?:MB|CR|LP|GA|SA|OS|EM)-[A-Z]{2,4}-\d{4}\b")
_RAG_MAX_DESKS = 2
_RAG_CARDS_PER_DESK = 4
_RAG_BODY_CHARS = 360

_RAG_DESK_LABELS: dict[str, str] = {
    "creative": "Creative & Copy",
    "landing_cro": "Landing Pages & CRO",
    "google_ads": "Google Ads",
    "seo_aeo": "SEO & AI Answers",
    "retention": "Email, SMS & WhatsApp",
}

# Order matters: the first match wins when more than 2 desks match.
_RAG_DESK_PATTERNS: tuple[tuple[str, re.Pattern[str]], ...] = (
    ("google_ads", re.compile(
        r"\b(?:google|search ads?|pmax|performance max|shopping ads?|keywords?|negative keywords?|negatives|"
        r"rsas?|responsive search|search terms?|quality score|merchant (?:center|centre|feed)|product feed|shopping feed)\b",
        re.I,
    )),
    ("seo_aeo", re.compile(
        r"\b(?:seo|aeo|geo|organic|rankings?|ranking|schema|chatgpt|perplexity|answer engines?|ai answers?|"
        r"ai overviews?|blog posts?|blogs?|serps?|backlinks?|search console)\b",
        re.I,
    )),
    ("retention", re.compile(
        r"\b(?:e-?mails?|klaviyo|sms|text messages?|whats ?app|push notifications?|flows?|newsletters?|"
        r"welcome series|abandoned (?:cart|checkout) (?:e-?mails?|flows?)|browse abandon\w*|win-?backs?|sunset|"
        r"replenish\w*|repeat (?:purchases?|buyers?|customers?|orders?|rate)|retention|loyalty|vip|subscribers?|"
        r"list (?:health|growth)|deliverability|open rates?|click rates?|unsubscribes?|post-?purchase|"
        r"review requests?|subject lines?|preview text)\b",
        re.I,
    )),
    ("landing_cro", re.compile(
        r"\b(?:landing pages?|landing|lps?|pdps?|cro|conversion rates?|checkout|add to cart|cart|home ?page|"
        r"product pages?|collection pages?|above the fold|bounce|page speed|site speed|store pages?|"
        r"site snapshots?|snapshots?|ladder|quick wins?)\b",
        re.I,
    )),
    ("creative", re.compile(
        r"\b(?:creatives?|ad copy|hooks?|headlines?|statics?|static ads?|videos?|scripts?|ugc|influencers?|"
        r"creators?|angles?|carousels?|reels?|thumbnails?|visuals?|storyboards?|briefs?|voiceovers?|captions?)\b",
        re.I,
    )),
)

_EXPERIMENT_HUB_CACHE_LOCK = threading.Lock()
_EXPERIMENT_HUB_CACHE: dict[tuple[str, float], tuple[float, dict]] = {}
_EXPERIMENT_HUB_TTL_S = 60.0


def _screen_rag_desk(screen: str) -> str | None:
    s = str(screen or "").strip().lstrip("#").split("/")[0].lower()
    if not s:
        return None
    if s == "creative-google" or s.startswith("google-"):
        return "google_ads"
    if s.startswith("creative-"):
        return "creative"
    if s.startswith("lp-"):
        return "landing_cro"
    if s.startswith("seo-"):
        return "seo_aeo"
    if s.startswith("ret-"):
        return "retention"
    return None


def _detect_rag_desks(user_msg: str, screen: str | None = None) -> list[str]:
    """Which card desks a question is about: creative, landing pages, Google, SEO. Empty for Meta-only questions."""
    text = str(user_msg or "")
    desks: list[str] = []
    for desk, rx in _RAG_DESK_PATTERNS:
        if rx.search(text):
            desks.append(desk)
    scr = _screen_rag_desk(screen or "")
    if desks and scr and scr not in desks:
        desks.insert(0, scr)
    elif not desks and scr and re.search(r"\b(?:this|here|screen|page|improve|fix|better|next|why|how|what)\b", text, re.I):
        desks.append(scr)
    return desks[:_RAG_MAX_DESKS]


def _playbook_cards_context(root: Path, user_msg: str, screen: str | None = None) -> dict:
    """Brand-fit Playbook Cards for a creative, landing page, Google or SEO question (read-only)."""
    desks = _detect_rag_desks(user_msg, screen)
    if not desks:
        return {}
    try:
        from core.knowledge import desk_rag
    except Exception:
        return {}
    cards: list[dict] = []
    seen: set[str] = set()
    used_desks: list[str] = []
    for desk in desks:
        try:
            res = desk_rag.retrieve_for_desk(root, desk, user_msg, limit=_RAG_CARDS_PER_DESK)
        except Exception:
            continue
        if not isinstance(res, dict):
            continue
        used_desks.append(desk)
        for c in res.get("cards") or []:
            if not isinstance(c, dict) or not c.get("id") or c["id"] in seen:
                continue
            seen.add(c["id"])
            body = str(c.get("body") or "").strip()
            if len(body) > _RAG_BODY_CHARS:
                body = body[:_RAG_BODY_CHARS].rsplit(" ", 1)[0] + "..."
            card = {
                "id": c["id"],
                "desk": desk,
                "title": c.get("title") or c["id"],
                "claim": c.get("claim") or "",
                "guidance": body,
                "topic": c.get("topic") or "",
                "tier": c.get("authority_tier"),
            }
            steps = [str(s) for s in (c.get("steps") or []) if str(s).strip()][:3]
            if steps:
                card["steps"] = steps
            tr = c.get("track_record") or {}
            if isinstance(tr, dict) and (tr.get("right") or tr.get("wrong")):
                card["brand_track_record"] = {"right": tr.get("right", 0), "wrong": tr.get("wrong", 0)}
            cards.append(card)
    if not used_desks:
        return {}
    return _strip_em_dashes_obj({
        "desks": [{"id": d, "label": _RAG_DESK_LABELS.get(d, d)} for d in used_desks],
        "cards": cards,
    })


def _retention_context(root: Path) -> dict:
    """What the Retention desk has saved: platform pull, audit, flows, emails and messages (read-only, files only)."""
    base = Path(root) / "outputs" / "retention_desk"
    if not base.is_dir():
        return {}

    def _rj(p: Path):
        try:
            return json.loads(p.read_text(encoding="utf-8"))
        except Exception:
            return None

    out: dict = {"screens": {"overview": "#ret-overview", "email": "#ret-email", "flows": "#ret-flows",
                             "messages": "#ret-messages"}}
    snap = _rj(base / "platform" / "klaviyo_snapshot.json")
    if isinstance(snap, dict):
        flows = [f for f in (snap.get("flows") or []) if isinstance(f, dict)]
        out["klaviyo"] = {
            "pulled_at": snap.get("pulled_at") or snap.get("fetched_at"),
            "flows": [{"name": f.get("name"), "status": f.get("status")} for f in flows[:20]],
            "live_flows": sum(1 for f in flows if str(f.get("status") or "").lower() == "live"),
            "summary": snap.get("summary") if isinstance(snap.get("summary"), dict) else None,
        }
    audit = _rj(base / "audit.json")
    if isinstance(audit, dict):
        fixes = [x for x in (audit.get("fixes") or audit.get("ranked_fixes") or []) if isinstance(x, dict)]
        out["audit"] = {
            "score": audit.get("score"),
            "ran_at": audit.get("ran_at") or audit.get("created_at"),
            "top_fixes": [{"label": x.get("label") or x.get("title"), "fix": x.get("fix"), "cards": x.get("cards")}
                          for x in fixes[:5]],
        }
    for kind in ("flows", "emails", "messages"):
        d = base / kind
        rows = []
        if d.is_dir():
            for p in sorted(d.glob("*.json"), key=lambda q: q.stat().st_mtime, reverse=True)[:8]:
                o = _rj(p)
                if not isinstance(o, dict):
                    continue
                row = {"id": o.get("id"), "name": o.get("name") or o.get("subject") or o.get("flow_key"),
                       "kind": o.get("kind"), "flow_key": o.get("flow_key")}
                lint = o.get("lint") if isinstance(o.get("lint"), dict) else {}
                if lint:
                    row["checks_ok"] = bool(lint.get("ok"))
                rows.append(row)
        if rows:
            out[kind] = rows
    pushes = base / "push_log.jsonl"
    if pushes.is_file():
        try:
            lines = [ln for ln in pushes.read_text(encoding="utf-8").splitlines() if ln.strip()][-5:]
            recs = [json.loads(ln) for ln in lines]
            out["recent_pushes"] = [{"platform": r.get("platform"), "object_type": r.get("object_type"),
                                     "object_id": r.get("object_id"), "at": r.get("at") or r.get("ts"),
                                     "ok": r.get("ok")} for r in recs if isinstance(r, dict)]
        except Exception:
            pass
    return _strip_em_dashes_obj(out) if len(out) > 1 else {}


def _experiment_hub_cached(root: Path) -> dict:
    """The Experiment Log hub, cached for a minute per brand and per change to the log file."""
    from core.engine import experiment_log

    store = Path(root) / "outputs" / "desk" / "recursive_experiments.json"
    try:
        mt = store.stat().st_mtime if store.is_file() else 0.0
    except OSError:
        mt = 0.0
    key = (str(Path(root).resolve()), mt)
    now_t = time.monotonic()
    with _EXPERIMENT_HUB_CACHE_LOCK:
        hit = _EXPERIMENT_HUB_CACHE.get(key)
        if hit and (now_t - hit[0]) <= _EXPERIMENT_HUB_TTL_S:
            return hit[1]
    hub = experiment_log.get_experiment_hub(root)
    with _EXPERIMENT_HUB_CACHE_LOCK:
        for k in [k for k in _EXPERIMENT_HUB_CACHE if k[0] == key[0]]:
            _EXPERIMENT_HUB_CACHE.pop(k, None)
        _EXPERIMENT_HUB_CACHE[key] = (now_t, hub)
        while len(_EXPERIMENT_HUB_CACHE) > _CACHE_MAX:
            _EXPERIMENT_HUB_CACHE.pop(next(iter(_EXPERIMENT_HUB_CACHE)))
    return hub


def _experiment_log_context(root: Path) -> dict:
    """Open tests, latest results and the top next test from the Experiment Log (read-only)."""
    try:
        hub = _experiment_hub_cached(root)
    except Exception:
        return {}
    if not isinstance(hub, dict):
        return {}
    exps = [e for e in (hub.get("experiments") or []) if isinstance(e, dict)]
    sm = hub.get("summary") or {}

    def _cards(e: dict) -> list[str]:
        return [str(c) for c in (e.get("grounded_cards") or [])][:4]

    status_rank = {"running": 0, "draft": 1, "paused": 2}
    open_rows = sorted(
        (e for e in exps if e.get("status") in status_rank),
        key=lambda e: str(e.get("updated_at") or ""),
        reverse=True,
    )
    open_rows.sort(key=lambda e: status_rank[e["status"]])   # running first, newest first within each status
    open_tests = [
        {
            "id": e.get("id"),
            "title": e.get("title"),
            "desk": e.get("desk_label") or e.get("desk"),
            "change": e.get("mutation_axis_label") or e.get("mutation_axis"),
            "status": e.get("status"),
            "version": e.get("version"),
            "metric": e.get("metric_name"),
            "chance_of_win_pct": e.get("probability_score"),
            "cards": _cards(e),
            "started": e.get("created_at"),
        }
        for e in open_rows[:6]
    ]
    decided = sorted(
        (e for e in exps if e.get("status") in ("won", "lost", "inconclusive")),
        key=lambda e: str(e.get("decided_at") or e.get("updated_at") or ""),
        reverse=True,
    )
    recent_verdicts = []
    for e in decided[:5]:
        learn = str(e.get("learnings") or "")
        recent_verdicts.append({
            "id": e.get("id"),
            "title": e.get("title"),
            "desk": e.get("desk_label") or e.get("desk"),
            "change": e.get("mutation_axis_label") or e.get("mutation_axis"),
            "result": e.get("status"),
            "lift_pct": e.get("lift_pct"),
            "learnings": learn[:240] + ("..." if len(learn) > 240 else ""),
            "decided_at": e.get("decided_at") or e.get("updated_at"),
            "cards": _cards(e),
        })
    nxt = next((m for m in (hub.get("ranked_next_mutations") or []) if isinstance(m, dict)), None)
    top_next = None
    if nxt:
        top_next = {
            "title": nxt.get("title"),
            "desk": nxt.get("desk_label") or nxt.get("desk"),
            "change": nxt.get("mutation_axis_label") or nxt.get("mutation_axis"),
            "hypothesis": nxt.get("hypothesis"),
            "baseline": nxt.get("baseline_ref"),
            "chance_of_win_pct": nxt.get("probability_score"),
            "cards": [str(c) for c in (nxt.get("grounded_cards") or [])][:4],
            "screen": str(nxt.get("navigate_hash") or "").lstrip("#") or None,
        }
    return _strip_em_dashes_obj({
        "summary": {
            "total": sm.get("total", 0),
            "running": sm.get("running", 0),
            "draft": sm.get("draft", 0),
            "won": sm.get("won", 0),
            "lost": sm.get("lost", 0),
            "inconclusive": sm.get("inconclusive", 0),
            "win_rate_pct": sm.get("win_rate_pct") if sm.get("decided_count") else None,
            "longest_chain": sm.get("max_lineage_depth", 0),
        },
        "open_tests": open_tests,
        "recent_verdicts": recent_verdicts,
        "top_next_test": top_next,
    })


def _cited_cards(text: str, offered: list[dict]) -> list[dict]:
    """Card ids the reply actually cites, kept only when they were in the context we gave the model."""
    by_id = {str(c.get("id")): c for c in offered if isinstance(c, dict) and c.get("id")}
    cited = [cid for cid in dict.fromkeys(PLAYBOOK_CARD_ID_RE.findall(str(text or ""))) if cid in by_id]
    bare = [cid for cid in cited if by_id[cid].get("title") in (None, "", cid)]
    if bare:   # card ids that came from a test row: look up their title and main point in the card files
        try:
            from core.knowledge import card_retriever
            lib = {c.get("id"): c for c in card_retriever.load_cards(domains="all") if isinstance(c, dict)}
            folder_desk = {"CR": "creative", "LP": "landing_cro", "GA": "google_ads", "SA": "seo_aeo"}
            for cid in bare:
                hit = lib.get(cid)
                if hit:
                    by_id[cid] = {"id": cid, "title": hit.get("title") or cid, "claim": hit.get("claim") or "",
                                  "desk": folder_desk.get(cid.split("-", 1)[0], "")}
        except Exception:
            pass
    out: list[dict] = []
    for cid in cited:
        c = by_id[cid]
        out.append({
            "id": cid,
            "title": c.get("title") or cid,
            "claim": c.get("claim") or "",
            "desk": _RAG_DESK_LABELS.get(str(c.get("desk") or ""), c.get("desk") or ""),
        })
    return _strip_em_dashes_obj(out)


def _offered_cards(ctx: dict) -> list[dict]:
    """Every card id the context showed the model: retrieved cards plus card ids on tests."""
    pc = ctx.get("playbook_cards") or {}
    offered = [c for c in (pc.get("cards") or []) if isinstance(c, dict)]
    known = {c.get("id") for c in offered}
    xl = ctx.get("experiment_log") or {}
    rows = [*(xl.get("open_tests") or []), *(xl.get("recent_verdicts") or [])]
    if isinstance(xl.get("top_next_test"), dict):
        rows.append(xl["top_next_test"])
    for r in rows:
        for cid in (r.get("cards") or []) if isinstance(r, dict) else []:
            if cid not in known:
                known.add(cid)
                offered.append({"id": cid, "title": cid, "claim": "", "desk": ""})
    return offered

# ------------------------------------------------------------------ Lazy Scheduler Access


def _get_scheduler():
    """Import core.console.scheduler lazily so parallel builds and isolated tests import cleanly."""
    try:
        from core.console import scheduler
        return scheduler
    except ImportError:
        return None


def _safe_list_jobs(root: Path, limit: int | None = None) -> list[dict]:
    sch = _get_scheduler()
    if sch is None:
        return []
    try:
        jobs = list(sch.list_jobs(Path(root)) or [])
    except Exception:
        return []
    return jobs[:limit] if limit is not None else jobs


def _safe_daemon_status() -> dict:
    sch = _get_scheduler()
    if sch is None:
        return {"running": False, "available": False}
    try:
        st = sch.daemon_status()
        return st if isinstance(st, dict) else {"running": bool(st)}
    except Exception:
        return {"running": False}


# ------------------------------------------------------------------ Helpers (Time, Numbers, JSON)


def _now_iso() -> str:
    return datetime.now().isoformat(timespec="seconds")


def _num(v: Any, nd: int = 2) -> float | None:
    if v is None:
        return None
    try:
        f = float(v)
    except (TypeError, ValueError):
        return None
    if f != f:  # NaN
        return None
    return round(f, nd)


def _parse_run_at(raw: Any) -> datetime | None:
    """Parse an ISO-like timestamp into a local naive datetime, or return None."""
    if raw is None:
        return None
    s = str(raw).strip()
    if not s or s.lower() in ("null", "none", "now", "immediately", "asap"):
        return None
    s = s.replace(" ", "T")
    if s.endswith("Z") or s.endswith("z"):
        s = s[:-1] + "+00:00"
    try:
        dt = datetime.fromisoformat(s)
    except ValueError:
        # Handle YYYY-MM-DDTHH:MM without seconds or date-only
        for fmt in ("%Y-%m-%dT%H:%M", "%Y-%m-%d"):
            try:
                dt = datetime.strptime(s, fmt)
                break
            except ValueError:
                dt = None
        if dt is None:
            return None
    if dt.tzinfo is not None:
        dt = dt.astimezone().replace(tzinfo=None)
    return dt


def _is_future_run_at(raw: Any, min_lead_seconds: int = 30) -> bool:
    dt = _parse_run_at(raw)
    if dt is None:
        return False
    return dt > datetime.now() + timedelta(seconds=min_lead_seconds)


def _normalize_action_type(raw: Any) -> str | None:
    key = re.sub(r"[^a-z0-9_]+", "_", str(raw or "").strip().lower()).strip("_")
    mapped = _ACTION_TYPE_ALIASES.get(key)
    return mapped if mapped in _VALID_ACTION_TYPES else None


def _normalize_level(raw: Any, default: str = "campaign") -> str:
    key = re.sub(r"[^a-z0-9_]+", "_", str(raw or "").strip().lower()).strip("_")
    return _LEVEL_ALIASES.get(key, default)


def _auto_title(text: str) -> str:
    cleaned = re.sub(r"\s+", " ", str(text or "")).strip()
    if not cleaned:
        return "New chat"
    if len(cleaned) <= MAX_TITLE_LEN:
        return cleaned
    cut = cleaned[: MAX_TITLE_LEN - 1].rsplit(" ", 1)[0]
    if len(cut) < 20:
        cut = cleaned[: MAX_TITLE_LEN - 1]
    return cut.rstrip(" ,;:-") + "…"


def _time_anchor() -> dict:
    now = datetime.now()
    tomorrow = now.date() + timedelta(days=1)
    tz_name = "local"
    try:
        is_dst = time.localtime().tm_isdst > 0
        if time.tzname:
            tz_name = (time.tzname[1] if (is_dst and len(time.tzname) > 1 and time.tzname[1]) else time.tzname[0]) or "local"
    except Exception:
        tz_name = "local"
    return {
        "now_iso": now.isoformat(timespec="seconds"),
        "today_date": now.date().isoformat(),
        "day_of_week": now.strftime("%A"),
        "tomorrow_date": tomorrow.isoformat(),
        "tomorrow_day_of_week": tomorrow.strftime("%A"),
        "midnight_tonight_iso": f"{tomorrow.isoformat()}T00:00:00",
        "tomorrow_6am_iso": f"{tomorrow.isoformat()}T06:00:00",
        "tomorrow_9am_iso": f"{tomorrow.isoformat()}T09:00:00",
        "in_1h_iso": (now + timedelta(hours=1)).isoformat(timespec="seconds"),
        "in_2h_iso": (now + timedelta(hours=2)).isoformat(timespec="seconds"),
        "tz_name": tz_name,
    }


def _model_info(root: Path) -> dict:
    try:
        return models.choice(root, "copilot")
    except ValueError:
        try:
            return models.choice(root, "questions")
        except Exception:
            return {"provider": "anthropic", "connection": "plan", "model": "claude-opus-5-5"}


# ------------------------------------------------------------------ 1. Multi-Thread Conversation Store


def _threads_path(root: Path) -> Path:
    return Path(root) / "outputs" / "console" / "copilot_threads.json"


def _load_store(root: Path) -> dict:
    p = _threads_path(root)
    with _STORE_LOCK:
        if p.exists():
            try:
                data = json.loads(p.read_text(encoding="utf-8"))
                if isinstance(data, dict) and isinstance(data.get("threads"), list):
                    threads = [t for t in data["threads"] if isinstance(t, dict) and t.get("id")]
                    active_id = data.get("active_thread_id")
                    if active_id and not any(t.get("id") == active_id for t in threads):
                        active_id = threads[0]["id"] if threads else None
                    return {"threads": threads[:MAX_THREADS], "active_thread_id": active_id}
            except (OSError, ValueError):
                pass
        return {"threads": [], "active_thread_id": None}


def _save_store(root: Path, store: dict) -> None:
    p = _threads_path(root)
    p.parent.mkdir(parents=True, exist_ok=True)
    threads = list(store.get("threads") or [])
    for th in threads:
        msgs = th.get("messages")
        if isinstance(msgs, list) and len(msgs) > MAX_MESSAGES:
            th["messages"] = msgs[-MAX_MESSAGES:]
    threads = threads[:MAX_THREADS]
    active_id = store.get("active_thread_id")
    if active_id and not any(t.get("id") == active_id for t in threads):
        active_id = threads[0]["id"] if threads else None
    payload = {"threads": threads, "active_thread_id": active_id}
    raw = json.dumps(payload, ensure_ascii=False, indent=2, default=str)
    tmp = p.with_name(f"{p.name}.{os.getpid()}.{threading.get_ident()}.{secrets.token_hex(3)}.tmp")
    with _STORE_LOCK:
        tmp.write_text(raw, encoding="utf-8")
        os.replace(tmp, p)


def _new_thread_obj(title: str = "New chat") -> dict:
    now = _now_iso()
    return {
        "id": f"TH-{datetime.now().strftime('%Y%m%d-%H%M%S')}-{secrets.token_hex(3)}",
        "title": str(title or "New chat").strip()[:80] or "New chat",
        "created_at": now,
        "updated_at": now,
        "messages": [],
    }


def _thread_summary(th: dict) -> dict:
    msgs = th.get("messages") or []
    last_text = ""
    if msgs:
        last_text = re.sub(r"\s+", " ", str(msgs[-1].get("text") or "")).strip()[:100]
    return {
        "id": th["id"],
        "title": th.get("title") or "New chat",
        "created_at": th.get("created_at"),
        "updated_at": th.get("updated_at"),
        "message_count": len(msgs),
        "preview": last_text,
    }


def _find_thread(store: dict, thread_id: str | None) -> dict | None:
    if not thread_id:
        return None
    return next((t for t in store.get("threads") or [] if t.get("id") == thread_id), None)


def _promote_thread(store: dict, thread: dict) -> None:
    threads = [t for t in store.get("threads") or [] if t.get("id") != thread.get("id")]
    threads.insert(0, thread)
    store["threads"] = threads[:MAX_THREADS]
    store["active_thread_id"] = thread["id"]


def manage_thread(root: Path, body: dict) -> dict:
    """Create, select, delete, or rename a Copilot conversation thread."""
    root = Path(root)
    body = body or {}
    action = str(body.get("action") or "").strip().lower()
    tid = str(body.get("thread_id") or body.get("id") or "").strip() or None

    with _STORE_LOCK:
        store = _load_store(root)
        if action == "new":
            title = str(body.get("title") or "New chat").strip()[:80] or "New chat"
            th = _new_thread_obj(title=title)
            _promote_thread(store, th)
            _save_store(root, store)
            return {
                "ok": True,
                "action": "new",
                "thread": th,
                "active_thread": th,
                "active_thread_id": th["id"],
                "threads": [_thread_summary(t) for t in store["threads"]],
            }

        if action == "select":
            th = _find_thread(store, tid)
            if th is None:
                raise ValueError(f"Unknown thread {tid!r}")
            store["active_thread_id"] = th["id"]
            _save_store(root, store)
            return {
                "ok": True,
                "action": "select",
                "thread": th,
                "active_thread": th,
                "active_thread_id": th["id"],
                "threads": [_thread_summary(t) for t in store["threads"]],
            }

        if action == "delete":
            if not tid:
                raise ValueError("thread_id is required to delete a thread")
            before = len(store["threads"])
            store["threads"] = [t for t in store["threads"] if t.get("id") != tid]
            if len(store["threads"]) == before:
                raise ValueError(f"Unknown thread {tid!r}")
            if store.get("active_thread_id") == tid:
                store["active_thread_id"] = store["threads"][0]["id"] if store["threads"] else None
            _save_store(root, store)
            active = _find_thread(store, store.get("active_thread_id"))
            return {
                "ok": True,
                "action": "delete",
                "deleted_id": tid,
                "active_thread": active,
                "active_thread_id": store.get("active_thread_id"),
                "threads": [_thread_summary(t) for t in store["threads"]],
            }

        if action == "rename":
            th = _find_thread(store, tid)
            if th is None:
                raise ValueError(f"Unknown thread {tid!r}")
            new_title = re.sub(r"\s+", " ", str(body.get("title") or "")).strip()[:80]
            if not new_title:
                raise ValueError("title cannot be empty")
            th["title"] = new_title
            th["updated_at"] = _now_iso()
            _save_store(root, store)
            return {
                "ok": True,
                "action": "rename",
                "thread": th,
                "active_thread": th,
                "active_thread_id": store.get("active_thread_id"),
                "threads": [_thread_summary(t) for t in store["threads"]],
            }

        raise ValueError("action must be one of: new, select, delete, rename")


def _update_card_state(
    root: Path,
    *,
    thread_id: str | None = None,
    action_id: str | None = None,
    job_id: str | None = None,
    patch: dict,
) -> bool:
    """Persist action card execution/schedule state back into copilot_threads.json."""
    if not action_id and not job_id:
        return False
    updated = False
    with _STORE_LOCK:
        store = _load_store(root)
        candidates = (
            [_find_thread(store, thread_id)] if thread_id else list(store.get("threads") or [])
        )
        for th in candidates:
            if not th:
                continue
            for msg in reversed(th.get("messages") or []):
                for act in msg.get("actions") or []:
                    if not isinstance(act, dict):
                        continue
                    match_act = bool(action_id and act.get("action_id") == action_id)
                    match_job = bool(job_id and act.get("job_id") == job_id)
                    if match_act or match_job:
                        act.update(patch)
                        th["updated_at"] = _now_iso()
                        updated = True
                        if match_act:
                            break
                if updated and action_id:
                    break
            if updated and action_id:
                break
        if updated:
            _save_store(root, store)
    return updated


# ------------------------------------------------------------------ 2. Full-Stack Context Assembler


def _read_json_safe(p: Path, default: Any = None) -> Any:
    if p.exists():
        try:
            return json.loads(p.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            pass
    return default


def _playbooks_digest(root: Path) -> dict:
    """Compact digest of Playbook #13 LP, Playbook #11 Existing-vs-New, Website Offers, and top Creative Studio ideas."""
    root = Path(root)
    db_p = root / "warehouse.duckdb"
    mtime = db_p.stat().st_mtime if db_p.exists() else 0.0
    ckey = (str(root.resolve()), mtime)
    now_t = time.monotonic()
    with _DIGEST_CACHE_LOCK:
        hit = _DIGEST_CACHE.get(ckey)
        if hit and (now_t - hit[0]) <= _DIGEST_CACHE_TTL_S:
            base = dict(hit[1])
        else:
            base = None

    if base is None:
        base = {}
        try:
            lp = playbooks.landing_page_summary(root) or {}
            base["landing_pages_pb13"] = {
                "summary_line": lp.get("summary_line"),
                "by_type": [
                    {
                        "type": r.get("lp_type"),
                        "label": r.get("label"),
                        "spend": _num(r.get("spend"), 0),
                        "roas": _num(r.get("roas"), 2),
                        "aov": _num(r.get("aov"), 0),
                        "cvr": _num(r.get("cvr"), 2),
                        "purchases": _num(r.get("purchases"), 0),
                    }
                    for r in (lp.get("by_type") or [])[:6]
                ],
                "top_urls": [
                    {
                        "url": r.get("url"),
                        "label": r.get("label") or r.get("lp_type"),
                        "spend": _num(r.get("spend"), 0),
                        "roas": _num(r.get("roas"), 2),
                        "aov": _num(r.get("aov"), 0),
                    }
                    for r in (lp.get("top_urls") or [])[:4]
                ],
                "untested_gaps": [
                    {
                        "type": u.get("lp_type"),
                        "label": u.get("label"),
                        "status": u.get("status"),
                        "catalog_urls": u.get("catalog_urls"),
                        "tested_urls": u.get("tested_urls"),
                    }
                    for u in (lp.get("untested_types") or [])[:4]
                ],
            }
        except Exception:
            base["landing_pages_pb13"] = None

        try:
            evn = playbooks.existing_vs_new_summary(root) or {}
            base["existing_vs_new_pb11"] = {
                "existing_starvation_pct": evn.get("existing_starvation_pct"),
                "existing_median_spend": evn.get("existing_median_spend"),
                "new_median_spend": evn.get("new_median_spend"),
                "existing_sustained_scale_pct": evn.get("existing_sustained_scale_pct"),
                "default_mode": evn.get("default_mode"),
            }
        except Exception:
            base["existing_vs_new_pb11"] = None

        with _DIGEST_CACHE_LOCK:
            for k in [k for k in _DIGEST_CACHE if k[0] == ckey[0]]:   # older warehouse versions of this brand
                _DIGEST_CACHE.pop(k, None)
            _DIGEST_CACHE[ckey] = (now_t, dict(base))
            while len(_DIGEST_CACHE) > _CACHE_MAX:
                _DIGEST_CACHE.pop(next(iter(_DIGEST_CACHE)))

    # Fast file reads (always fresh, <2ms)
    site = _read_json_safe(root / "playbooks" / "website_context.json", {}) or {}
    if isinstance(site, dict) and site:
        offers = site.get("offers") or site.get("promos") or site.get("live_offers") or []
        trust = site.get("trust_signals") or []
        cats = site.get("categories") or []
        base["website_live_offers"] = {
            "url": site.get("url") or site.get("site_url"),
            "offers": offers[:6] if isinstance(offers, list) else offers,
            "trust_signals": trust[:6] if isinstance(trust, list) else trust,
            "categories": [
                (c.get("name") or c.get("title") or c.get("url")) if isinstance(c, dict) else str(c)
                for c in (cats[:8] if isinstance(cats, list) else [])
            ],
        }
    else:
        base["website_live_offers"] = None

    cs_store = _read_json_safe(root / "outputs" / "creative_studio" / "campaigns.json", {}) or {}
    cs_camps = cs_store.get("campaigns") if isinstance(cs_store, dict) else []
    if isinstance(cs_camps, list) and cs_camps:
        ideas = []
        for c in cs_camps[:5]:
            if not isinstance(c, dict):
                continue
            lp_obj = c.get("suggested_landing_page") if isinstance(c.get("suggested_landing_page"), dict) else {}
            ideas.append({
                "id": c.get("id"),
                "title": c.get("title") or c.get("name"),
                "format": c.get("format") or c.get("creative_format"),
                "angle": c.get("angle") or c.get("hook") or c.get("concept"),
                "launch_mode": c.get("launch_mode"),
                "target_campaign": c.get("target_campaign_name"),
                "destination_url": lp_obj.get("url") or c.get("destination_url"),
                "daily_budget": c.get("daily_budget"),
            })
        base["creative_studio_top_ideas"] = ideas
    else:
        base["creative_studio_top_ideas"] = []

    # Compact index of available playbook markdown files
    pb_dir = root / "playbooks"
    avail_pbs = []
    for pb_id, label, desc in getattr(playbooks, "PLAYBOOK_META", []):
        if (pb_dir / f"{pb_id}.md").exists():
            avail_pbs.append(f"{pb_id}: {label}")
    base["available_playbooks"] = avail_pbs
    return base


def _dynamic_deep_slice(root: Path, user_msg: str) -> dict:
    """Fast (<80ms) on-demand read-only DuckDB & Playbook slices triggered by keywords in user_msg."""
    q = str(user_msg or "").lower()
    if not q.strip():
        return {}
    out: dict[str, Any] = {}

    want_sku = bool(re.search(r"\b(sku|skus|product|products|category|categories|margin|margins|best\s*seller|bestseller|catalog|collection)\b", q))
    want_creative_aud = bool(re.search(
        r"\b(age|gender|demographic|demographics|audience|audiences|retargeting|lookalike|broad|placement|placements|creative|creatives|hook|hooks|format|formats|video|static|reel|carousel|copy|headline|landing\s*page|pdp)\b",
        q,
    ))
    want_shipping = bool(re.search(r"\b(shipping|rto|cod|pincode|pincodes|courier|delivery|prepaid|chargeback|return\s*rate)\b", q))

    if not (want_sku or want_creative_aud or want_shipping):
        return out

    # 1. Matching Playbook markdown excerpts (up to 2 playbooks, <= 1400 chars each)
    if want_creative_aud:
        pb_matches: list[str] = []
        rules = [
            (r"\b(age|gender|demographic|demographics)\b", "demographics"),
            (r"\b(audience|audiences|retargeting|lookalike|broad|interest)\b", "audiences"),
            (r"\b(placement|placements|feed|reel|reels|story|stories|audience\s*network)\b", "placements"),
            (r"\b(creative|creatives|hook|hooks|visual|model|ugc|archetype)\b", "creative_archetypes"),
            (r"\b(format|formats|video|static|carousel|ratio)\b", "creative_formats"),
            (r"\b(copy|headline|primary\s*text)\b", "ad_copy"),
            (r"\b(landing\s*page|pdp|homepage|collection\s*page)\b", "landing_pages"),
        ]
        for pat, pb_id in rules:
            if re.search(pat, q) and pb_id not in pb_matches:
                pb_matches.append(pb_id)
        excerpts = {}
        pb_dir = Path(root) / "playbooks"
        for pb_id in pb_matches[:2]:
            p = pb_dir / f"{pb_id}.md"
            if p.exists():
                try:
                    txt = p.read_text(encoding="utf-8").strip()
                    if txt:
                        excerpts[pb_id] = txt[:1400]
                except OSError:
                    pass
        if excerpts:
            out["playbook_excerpts"] = excerpts

    # 2. Fast read-only DuckDB slices
    db_p = Path(root) / "warehouse.duckdb"
    if not db_p.exists():
        return out

    try:
        con = api._ro(Path(root))
    except Exception:
        return out

    try:
        tbls = {
            r[0]
            for r in con.execute(
                "SELECT table_name FROM information_schema.tables WHERE table_schema = 'main'"
            ).fetchall()
        }

        if want_sku and "orders_enriched" in tbls:
            try:
                o_cols = {r[0].lower() for r in con.execute("DESCRIBE main.orders_enriched").fetchall()}
                has_cm = "category_margins" in tbls
                if "product_group" in o_cols and "net_revenue" in o_cols:
                    cm_join = (
                        "LEFT JOIN main.category_margins cm ON lower(cm.product_group) = lower(o.product_group)"
                        if has_cm else ""
                    )
                    margin_sel = (
                        "COALESCE(ANY_VALUE(TRY_CAST(cm.gross_margin_pct AS DOUBLE)), 0) AS margin_pct"
                        if has_cm else "NULL AS margin_pct"
                    )
                    ret_w = "AND COALESCE(o.returned, FALSE) = FALSE" if "returned" in o_cols else ""
                    rows = con.execute(f"""
                        SELECT o.product_group AS category,
                               COUNT(DISTINCT o.order_id) AS orders,
                               ROUND(SUM(TRY_CAST(o.net_revenue AS DOUBLE)), 0) AS revenue,
                               ROUND(AVG(TRY_CAST(o.net_revenue AS DOUBLE)), 0) AS aov,
                               {margin_sel}
                        FROM main.orders_enriched o
                        {cm_join}
                        WHERE TRY_CAST(o.order_date AS DATE) >= (
                            SELECT max(TRY_CAST(order_date AS DATE)) - INTERVAL 90 DAY FROM main.orders_enriched
                        )
                          AND o.product_group IS NOT NULL {ret_w}
                        GROUP BY 1
                        ORDER BY revenue DESC NULLS LAST
                        LIMIT 10
                    """).fetchall()
                    if rows:
                        out["top_categories_90d"] = [
                            {
                                "category": r[0],
                                "orders": int(r[1] or 0),
                                "revenue": _num(r[2], 0),
                                "aov": _num(r[3], 0),
                                "margin_pct": _num(r[4], 1),
                            }
                            for r in rows
                        ]

                sku_col = next((c for c in ("sku", "product_name", "item_name") if c in o_cols), None)
                if sku_col and "net_revenue" in o_cols:
                    ret_w = "AND COALESCE(returned, FALSE) = FALSE" if "returned" in o_cols else ""
                    srows = con.execute(f"""
                        SELECT CAST({sku_col} AS VARCHAR) AS sku,
                               COUNT(DISTINCT order_id) AS orders,
                               ROUND(SUM(TRY_CAST(net_revenue AS DOUBLE)), 0) AS revenue,
                               ROUND(AVG(TRY_CAST(net_revenue AS DOUBLE)), 0) AS aov
                        FROM main.orders_enriched
                        WHERE TRY_CAST(order_date AS DATE) >= (
                            SELECT max(TRY_CAST(order_date AS DATE)) - INTERVAL 90 DAY FROM main.orders_enriched
                        )
                          AND {sku_col} IS NOT NULL AND TRIM(CAST({sku_col} AS VARCHAR)) <> '' {ret_w}
                        GROUP BY 1
                        ORDER BY revenue DESC NULLS LAST
                        LIMIT 10
                    """).fetchall()
                    if srows:
                        out["top_skus_90d"] = [
                            {"sku": r[0], "orders": int(r[1] or 0), "revenue": _num(r[2], 0), "aov": _num(r[3], 0)}
                            for r in srows
                        ]
            except Exception:
                pass

        if want_creative_aud and "meta_creatives" in tbls and "meta_daily_insights" in tbls:
            try:
                c_cols = {r[0].lower() for r in con.execute("DESCRIBE main.meta_creatives").fetchall()}
                if "ad_id" in c_cols:
                    def _cs(col: str) -> str:
                        return f"ANY_VALUE(CAST(c.{col} AS VARCHAR)) AS {col}" if col in c_cols else f"'' AS {col}"

                    crows = con.execute(f"""
                        SELECT CAST(c.ad_id AS VARCHAR) AS ad_id,
                               {_cs('ad_name')},
                               {_cs('format')},
                               {_cs('headline')},
                               {_cs('primary_text')},
                               {_cs('destination_url')},
                               ROUND(SUM(TRY_CAST(m.spend AS DOUBLE)), 0) AS spend,
                               ROUND(SUM(TRY_CAST(m.purchase_value AS DOUBLE)), 0) AS rev,
                               ROUND(SUM(TRY_CAST(m.purchases AS DOUBLE)), 1) AS purchases
                        FROM main.meta_creatives c
                        JOIN main.meta_daily_insights m
                          ON CAST(m.entity_id AS VARCHAR) = CAST(c.ad_id AS VARCHAR) AND m.level = 'ad'
                        WHERE TRY_CAST(m.date AS DATE) >= (
                            SELECT max(TRY_CAST(date AS DATE)) - INTERVAL 30 DAY
                            FROM main.meta_daily_insights WHERE level = 'account'
                        )
                        GROUP BY 1
                        HAVING SUM(TRY_CAST(m.spend AS DOUBLE)) > 0
                        ORDER BY spend DESC
                        LIMIT 8
                    """).fetchall()
                    if crows:
                        out["top_creatives_30d"] = [
                            {
                                "ad_id": r[0],
                                "ad_name": (r[1] or "")[:80],
                                "format": r[2] or None,
                                "headline": (r[3] or "")[:80] or None,
                                "copy_snippet": re.sub(r"\s+", " ", str(r[4] or "")).strip()[:120] or None,
                                "destination_url": r[5] or None,
                                "spend_30d": _num(r[6], 0),
                                "revenue_30d": _num(r[7], 0),
                                "purchases_30d": _num(r[8], 1),
                                "roas_30d": _num((r[7] or 0) / r[6], 2) if r[6] else None,
                            }
                            for r in crows
                        ]
            except Exception:
                pass

        if want_shipping and "shipments" in tbls:
            try:
                s_cols = {r[0].lower() for r in con.execute("DESCRIBE main.shipments").fetchall()}
                if "status" in s_cols:
                    tot = con.execute("""
                        SELECT LOWER(CAST(status AS VARCHAR)) AS st, COUNT(*) AS n
                        FROM main.shipments
                        GROUP BY 1
                    """).fetchall()
                    by_st = {str(r[0] or "unknown"): int(r[1] or 0) for r in tot}
                    finished = sum(v for k, v in by_st.items() if k != "in_transit")
                    rto_n = by_st.get("rto", 0)
                    ship_sum: dict[str, Any] = {
                        "total_shipments": sum(by_st.values()),
                        "finished": finished,
                        "by_status": by_st,
                        "rto_rate_pct": _num(rto_n * 100.0 / finished, 2) if finished else None,
                    }
                    if "payment_mode" in s_cols:
                        pm = con.execute("""
                            SELECT LOWER(COALESCE(CAST(payment_mode AS VARCHAR), 'unknown')) AS pm,
                                   COUNT(*) FILTER (WHERE LOWER(status) <> 'in_transit') AS fin,
                                   COUNT(*) FILTER (WHERE LOWER(status) = 'rto') AS rto
                            FROM main.shipments
                            GROUP BY 1
                            HAVING COUNT(*) >= 5
                            ORDER BY fin DESC
                            LIMIT 5
                        """).fetchall()
                        ship_sum["by_payment_mode"] = [
                            {
                                "mode": r[0],
                                "finished": int(r[1] or 0),
                                "rto": int(r[2] or 0),
                                "rto_rate_pct": _num((r[2] or 0) * 100.0 / r[1], 2) if r[1] else None,
                            }
                            for r in pm
                        ]
                    if "state" in s_cols:
                        st_rows = con.execute("""
                            SELECT CAST(state AS VARCHAR) AS st,
                                   COUNT(*) FILTER (WHERE LOWER(status) <> 'in_transit') AS fin,
                                   COUNT(*) FILTER (WHERE LOWER(status) = 'rto') AS rto
                            FROM main.shipments
                            WHERE state IS NOT NULL AND TRIM(CAST(state AS VARCHAR)) <> ''
                            GROUP BY 1
                            HAVING COUNT(*) FILTER (WHERE LOWER(status) <> 'in_transit') >= 10
                            ORDER BY (CAST(COUNT(*) FILTER (WHERE LOWER(status) = 'rto') AS DOUBLE) /
                                      NULLIF(COUNT(*) FILTER (WHERE LOWER(status) <> 'in_transit'), 0)) DESC
                            LIMIT 6
                        """).fetchall()
                        ship_sum["highest_rto_states"] = [
                            {
                                "state": r[0],
                                "finished": int(r[1] or 0),
                                "rto": int(r[2] or 0),
                                "rto_rate_pct": _num((r[2] or 0) * 100.0 / r[1], 2) if r[1] else None,
                            }
                            for r in st_rows
                        ]
                    out["shipping_summary"] = ship_sum
            except Exception:
                pass
    finally:
        con.close()

    return out


def _compact_perf(raw_today: dict | None) -> dict | None:
    if not isinstance(raw_today, dict):
        return None
    k = raw_today.get("kpis") or {}
    st = raw_today.get("store") or {}
    chg = raw_today.get("change") or {}
    keep_k = (
        "spend", "revenue", "gross_profit", "profit_after_ads", "roas", "profit_roas",
        "purchases", "cpa", "cpm", "cpc", "ctr", "cvr", "ad_aov", "frequency",
    )
    return {
        "from": raw_today.get("from"),
        "to": raw_today.get("to"),
        "kpis": {key: k.get(key) for key in keep_k if k.get(key) is not None},
        "store": {
            "revenue": st.get("revenue"),
            "gross_profit": st.get("gross_profit"),
            "orders": st.get("orders"),
            "mer": st.get("mer"),
            "aov": st.get("aov"),
        },
        "change": {
            key: chg.get(key)
            for key in ("spend", "revenue", "roas", "profit_roas", "cpa", "cpm", "ctr", "cvr")
            if chg.get(key) is not None
        },
        "alerts": [a.get("text") for a in (raw_today.get("alerts") or []) if isinstance(a, dict) and a.get("text")],
    }


def _extract_ads_context(root: Path, user_msg: str) -> tuple[list[dict], list[dict], dict[tuple[str, str], dict]]:
    """Return (campaigns_for_prompt, adsets_for_prompt, entity_index) from controls.ads(root)."""
    entity_index: dict[tuple[str, str], dict] = {}
    try:
        ads_data = controls.ads(root) or {}
    except Exception:
        return [], [], [], entity_index

    rows = ads_data.get("rows") or []
    camps_all: list[dict] = []
    adsets_all: list[dict] = []
    ads_all: list[dict] = []

    for r in rows:
        if not isinstance(r, dict):
            continue
        lv = str(r.get("level") or "").lower()
        eid = str(r.get("id") or "").strip()
        if not lv or not eid:
            continue
        rec = {
            "id": eid,
            "level": lv,
            "name": str(r.get("name") or eid),
            "campaign_id": str(r.get("campaign_id") or (eid if lv == "campaign" else "")),
            "adset_id": str(r.get("parent") or "") if lv == "ad" else "",
            "status": r.get("status") or r.get("effective") or "UNKNOWN",
            "effective": r.get("effective") or r.get("status") or "UNKNOWN",
            "budget": _num(r.get("budget"), 0),
            "y_spend": _num(r.get("y_spend"), 0) or 0,
            "spend": _num(r.get("spend"), 0) or 0,
            "revenue": _num(r.get("revenue"), 0) or 0,
            "purchases": _num(r.get("purchases"), 1) or 0,
            "roas": _num(r.get("roas"), 2),
            "poas": _num(r.get("poas"), 2),
            "launched_today": bool(r.get("launched_today")),
            "today_spend": _num(r.get("today_spend"), 0),
            "today_revenue": _num(r.get("today_revenue"), 0),
            "today_purchases": _num(r.get("today_purchases"), 1),
            "today_roas": _num(r.get("today_roas"), 2),
        }
        entity_index[(lv, eid)] = rec
        if lv == "campaign":
            camps_all.append(rec)
        elif lv == "adset":
            adsets_all.append(rec)
        elif lv == "ad":
            ads_all.append(rec)

    def _is_active(item: dict) -> bool:
        return str(item.get("status") or "").upper() == "ACTIVE" or str(item.get("effective") or "").upper() == "ACTIVE"

    active_camps = sorted(
        [c for c in camps_all if _is_active(c)],
        key=lambda x: (-(x.get("spend") or 0), -(x.get("y_spend") or 0), x["name"]),
    )
    inactive_camps = sorted(
        [c for c in camps_all if not _is_active(c)],
        key=lambda x: (-(x.get("spend") or 0), -(x.get("y_spend") or 0), x["name"]),
    )
    selected_camps: list[dict] = list(active_camps) + inactive_camps[:20]
    seen_ids = {c["id"] for c in selected_camps}

    # Also pull in any older/paused campaign whose name matches keywords in user_msg
    msg_tokens = [
        tok for tok in re.findall(r"[a-z0-9]{3,}", str(user_msg or "").lower())
        if tok not in _STOPWORDS
    ]
    if msg_tokens:
        extra_matches = []
        for c in inactive_camps[20:]:
            nm = c["name"].lower()
            score = sum(1 for tok in msg_tokens if tok in nm)
            if score > 0 and c["id"] not in seen_ids:
                extra_matches.append((score, c))
        extra_matches.sort(key=lambda pair: (-pair[0], -(pair[1].get("spend") or 0)))
        for _, c in extra_matches[:10]:
            selected_camps.append(c)
            seen_ids.add(c["id"])

    camp_out = [
        {
            "id": c["id"],
            "name": c["name"],
            "status": c["status"],
            "effective": c["effective"],
            "budget": c["budget"],
            "y_spend": c["y_spend"],
            "spend": c["spend"],
            "revenue": c["revenue"],
            "purchases": c["purchases"],
            "roas": c["roas"],
            "poas": c["poas"],
            **({"launched_today": True} if c.get("launched_today") else {}),
            **({"today_spend": c["today_spend"]} if c.get("today_spend") is not None else {}),
            **({"today_revenue": c["today_revenue"]} if c.get("today_revenue") is not None else {}),
            **({"today_purchases": c["today_purchases"]} if c.get("today_purchases") is not None else {}),
            **({"today_roas": c["today_roas"]} if c.get("today_roas") is not None else {}),
        }
        for c in selected_camps
    ]

    adsets_sorted = sorted(
        adsets_all,
        key=lambda x: (-(x.get("spend") or 0), 0 if _is_active(x) else 1, x["name"]),
    )[:15]
    adset_out = [
        {
            "id": a["id"],
            "name": a["name"],
            "campaign_id": a["campaign_id"],
            "status": a["status"],
            "budget": a["budget"],
            "spend": a["spend"],
            "roas": a["roas"],
        }
        for a in adsets_sorted
    ]
    ads_sorted = sorted(
        [a for a in ads_all if _is_active(a) or (a.get("spend") or 0) > 0],
        key=lambda x: (0 if _is_active(x) else 1, -(x.get("spend") or 0), x["name"]),
    )[:15]
    ads_out = [
        {
            "id": a["id"],
            "name": a["name"],
            "adset_id": a.get("adset_id") or "",
            "campaign_id": a["campaign_id"],
            "status": a["status"],
            "spend": a["spend"],
            "roas": a["roas"],
        }
        for a in ads_sorted
    ]
    return camp_out, adset_out, ads_out, entity_index


def _build_stack_context(
    root: Path,
    user_msg: str,
    screen_ctx: dict | None = None,
    *,
    return_index: bool = False,
    nomoney: bool = False,
) -> dict | tuple[dict, dict[tuple[str, str], dict]]:
    """Assemble fast, live, compact JSON context across the entire brand stack.

    Gracefully guards every subsystem so empty/minimal brands never raise.
    """
    root = Path(root)
    ctx: dict[str, Any] = {}

    # 1. Exact Local Time Anchor
    ctx["time"] = _time_anchor()

    # 2. Brand Identity & Safety Mode
    from core.engine.currency import brand_currency
    cur = brand_currency(root)
    brand_info: dict[str, Any] = {"name": root.name, "currency": cur, "breakeven_roas": None}
    try:
        b = api.brand(root) or {}
        brand_info = {
            "name": b.get("name") or root.name,
            "currency": b.get("currency") or cur,
            "breakeven_roas": b.get("breakeven_roas"),
            "data_from": b.get("data_from"),
            "data_to": b.get("data_to"),
            "orders_to": b.get("orders_to"),
            "margin_tier": b.get("margin_tier"),
        }
    except Exception:
        pass

    ctrl_cfg: dict[str, Any] = {"mode": "read", "dry_run": True, "route": "mcp", "account_id": ""}
    try:
        ctrl_cfg = controls.config(root) or ctrl_cfg
    except Exception:
        pass

    ctx["brand"] = brand_info
    ctx["safety_mode"] = {
        "mode": ctrl_cfg.get("mode", "read"),
        "dry_run": bool(ctrl_cfg.get("dry_run", True)),
        "route": ctrl_cfg.get("route", "mcp"),
        "account_id": ctrl_cfg.get("account_id") or "",
    }
    if isinstance(screen_ctx, dict) and screen_ctx:
        ctx["ui_context"] = {
            k: v for k, v in screen_ctx.items()
            if k in ("screen", "range", "from", "to", "entity_id", "campaign_id") and v is not None
        }
    else:
        ctx["ui_context"] = {"screen": "chat"}

    # 3. Today So Far Live Snapshot
    try:
        lt = live_today.snapshot(root) or {}
        snap = lt.get("snapshot") if isinstance(lt.get("snapshot"), dict) else None
        if snap:
            m = snap.get("meta") if isinstance(snap.get("meta"), dict) else {}
            st = snap.get("store") if isinstance(snap.get("store"), dict) else {}
            ctx["today_live"] = {
                "date": snap.get("date") or lt.get("date"),
                "fresh": bool(lt.get("fresh")),
                "as_of": snap.get("as_of"),
                "meta": {
                    k: m.get(k)
                    for k in ("spend", "revenue", "roas", "purchases", "cpa", "cpm", "ctr", "aov")
                    if m.get(k) is not None
                },
                "store": {
                    k: st.get(k)
                    for k in ("revenue", "orders", "gross_profit", "aov")
                    if st.get(k) is not None
                } if st else None,
                "campaigns": [
                    {
                        "id": c.get("id"),
                        "name": c.get("name"),
                        "spend": c.get("spend"),
                        "revenue": c.get("revenue"),
                        "purchases": c.get("purchases"),
                        "roas": c.get("roas"),
                    }
                    for c in (snap.get("campaigns") or [])[:15]
                    if isinstance(c, dict)
                ],
                "store_note": snap.get("store_note"),
            }
        else:
            ctx["today_live"] = {"date": lt.get("date"), "fresh": False, "snapshot": None}
    except Exception:
        ctx["today_live"] = None

    # 4. Account Performance (30d & 7d)
    perf_30d = None
    perf_7d = None
    try:
        t30 = api.today(root)
        perf_30d = _compact_perf(t30)
        to_str = (t30 or {}).get("to")
        if to_str:
            try:
                frm7 = (date.fromisoformat(str(to_str)[:10]) - timedelta(days=6)).isoformat()
                t7 = api.today(root, frm=frm7, to=str(to_str)[:10])
                perf_7d = _compact_perf(t7)
            except Exception:
                perf_7d = None
    except Exception:
        pass
    ctx["performance_30d"] = perf_30d
    ctx["performance_7d"] = perf_7d

    # 5. Live & Paused Campaigns (+ Top Ad Sets & Top Ads)
    camps, adsets, top_ads, entity_index = _extract_ads_context(root, user_msg)
    ls_meta = controls.live_status_data(root) or {}
    ctx["live_status_as_of"] = ls_meta.get("as_of")
    ctx["campaigns"] = camps
    ctx["top_adsets"] = adsets
    ctx["top_ads"] = top_ads

    # 6. Pending Actions / Recommendations & Recent Controls
    try:
        act_res = api.actions(root) or {}
        waiting = [a for a in (act_res.get("items") or []) if a.get("status") == "waiting"][:10]
        ctx["pending_recommendations"] = [
            {
                "ticket_id": a.get("ticket_id"),
                "action": a.get("action"),
                "level": a.get("level"),
                "entity": a.get("entity"),
                "title": a.get("title"),
                "why": str(a.get("why") or "")[:160],
                "spend": a.get("spend"),
                "roas_window": a.get("roas_window"),
                "budget_now": a.get("budget_now"),
                "budget_after": a.get("budget_after"),
                "gp_at_stake": a.get("gp_at_stake"),
            }
            for a in waiting
        ]
    except Exception:
        ctx["pending_recommendations"] = []

    try:
        rec_ctrls = controls.controls(root, limit=8) or []
        ctx["recent_controls"] = [
            {
                "ticket_id": c.get("ticket_id"),
                "at": c.get("at"),
                "action": c.get("action"),
                "level": c.get("level"),
                "entity_id": c.get("entity_id"),
                "entity_name": c.get("entity_name"),
                "status": c.get("status"),
                "result": str(c.get("result") or "")[:140],
            }
            for c in rec_ctrls
        ]
    except Exception:
        ctx["recent_controls"] = []

    # 7. Playbooks Digest (13 Playbooks + PB #13 LP + PB #11 + Website Offers + Creative Studio v6)
    try:
        ctx["playbooks_digest"] = _playbooks_digest(root)
    except Exception:
        ctx["playbooks_digest"] = {}

    # 8. Currently Scheduled Actions & Reminders
    jobs = _safe_list_jobs(root)
    pending_first = sorted(
        jobs,
        key=lambda j: (0 if str(j.get("status") or "").lower() in ("pending", "scheduled", "running") else 1, str(j.get("run_at") or "")),
    )[:15]
    ctx["scheduled_actions"] = [
        {
            "id": j.get("id"),
            "action": j.get("action"),
            "level": j.get("level"),
            "entity_id": j.get("entity_id"),
            "entity_name": j.get("entity_name"),
            "value": j.get("value"),
            "run_at": j.get("run_at"),
            "status": j.get("status"),
            "title": j.get("title"),
            "why": j.get("why") or j.get("note"),
        }
        for j in pending_first
    ]

    # 9. Dynamic On-Demand DuckDB Deep Slice
    try:
        deep = _dynamic_deep_slice(root, user_msg)
        if deep:
            ctx["deep_slice"] = deep
    except Exception:
        pass

    # 10. Cross-Domain E-Commerce OS, Overall Brand Hub, Google Ads & Coherence Summary
    os_summary: dict[str, Any] = {}
    try:
        from core.engine import coherence as _coherence
        raw_sum = _coherence.cross_desk_summary(root)
        if isinstance(raw_sum, dict):
            os_summary = dict(raw_sum)
    except Exception:
        os_summary = {}

    overall_brand: dict[str, Any] = {}
    ga4_search_sessions: int | None = None
    try:
        from core.engine import brand_overview as _brand_overview
        bov = _brand_overview.get_brand_overview(root) or {}
        ov = bov.get("overall") or {}
        ga4_blk = bov.get("ga4") or {}
        sb = ga4_blk.get("search_bridge") or {}
        if sb.get("sessions") is not None:
            ga4_search_sessions = int(sb["sessions"])
        overall_brand = {
            "from": bov.get("from"),
            "to": bov.get("to"),
            "store_revenue": ov.get("store_revenue"),
            "total_ad_spend": ov.get("total_ad_spend"),
            "blended_mer": ov.get("blended_mer"),
            "google_state": bov.get("google_state") or "not_connected",
            "google_connected": bool(bov.get("google_connected")),
            "ga4_connected": bool(ga4_blk.get("connected")),
            "ga4_search_sessions": ga4_search_sessions if ga4_blk.get("connected") else None,
        }
        if not nomoney:
            overall_brand["blended_poas"] = ov.get("blended_poas")
    except Exception:
        overall_brand = {}

    gads_blk = dict(os_summary.get("google_ads") or {}) if isinstance(os_summary.get("google_ads"), dict) else {}
    if not gads_blk:
        gads_blk = {
            "status": overall_brand.get("google_state") or "not_connected",
            "has_google_ads": bool(overall_brand.get("google_connected")),
            "has_ga4": bool(overall_brand.get("ga4_connected")),
            "keywords_count": 0,
            "negatives_count": 0,
            "gates_passed": 0,
            "gates_total": 5,
        }
    g_status = str(gads_blk.get("status") or overall_brand.get("google_state") or "not_connected")
    if g_status in ("ga4_only", "connected") and gads_blk.get("ga4_search_sessions") is None and ga4_search_sessions is not None:
        gads_blk["ga4_search_sessions"] = ga4_search_sessions
    elif g_status == "not_connected":
        gads_blk["ga4_search_sessions"] = None

    if overall_brand and overall_brand.get("google_state") == "not_connected" and g_status == "ga4_only":
        overall_brand["google_state"] = "ga4_only"
        overall_brand["ga4_connected"] = True
        if overall_brand.get("ga4_search_sessions") is None:
            overall_brand["ga4_search_sessions"] = gads_blk.get("ga4_search_sessions")

    packs_cnt = int(
        os_summary.get("creative_google_packs")
        if os_summary.get("creative_google_packs") is not None
        else ((os_summary.get("creative_desk") or {}).get("creative_google_packs") or 0)
    )
    gads_blk["creative_google_packs"] = packs_cnt
    os_summary["google_ads"] = gads_blk
    os_summary["creative_google_packs"] = packs_cnt
    if overall_brand:
        os_summary["overall_brand"] = overall_brand

    ctx["ecom_os_summary"] = _strip_em_dashes_obj(os_summary)

    # 11. Experiment Log (open tests, latest results, top next test) and Playbook Cards (read-only)
    xl_ctx = _experiment_log_context(root)
    if xl_ctx:
        ctx["experiment_log"] = xl_ctx
    active_screen = str((screen_ctx or {}).get("screen") or "") if isinstance(screen_ctx, dict) else ""
    try:
        pc_ctx = _playbook_cards_context(root, user_msg, active_screen)
    except Exception:
        pc_ctx = {}
    if pc_ctx:
        ctx["playbook_cards"] = pc_ctx

    # 12. Retention desk (email, SMS, WhatsApp, push): saved files only, read-only
    try:
        ret_ctx = _retention_context(root)
    except Exception:
        ret_ctx = {}
    if ret_ctx:
        ctx["retention"] = ret_ctx

    if return_index:
        return ctx, entity_index
    return ctx


# ------------------------------------------------------------------ 3. Claude Prompt & Action Card Parser


def _build_system_prompt(ctx: dict) -> str:
    safety = ctx.get("safety_mode") or {}
    mode = str(safety.get("mode") or "read")
    dry_run = bool(safety.get("dry_run", True))
    currency = (ctx.get("brand") or {}).get("currency") or "INR"
    tz = (ctx.get("time") or {}).get("tz_name") or "local"

    mode_note = (
        "The account is currently in READ (dry-run) mode: confirming an action will record a safe dry-run plan and NOT touch Meta live until the owner switches Ads Manager mode to Publish."
        if dry_run else
        f"The account is currently in {mode.upper()} live mode: confirming an immediate action executes directly in Meta via Direct Meta MCP (zero LLM cost)."
    )

    return f"""You are Atlas AI, a sharp, calm, senior D2C Meta media buyer embedded inside the brand's live Ads & Analytics console.

STYLE & PRECISION RULES:
- Reply in crisp, plain Markdown: concise bullet points, short markdown tables when comparing campaigns/metrics, and exact figures from the live JSON context ({currency}). Zero generic fluff or filler.
- NEVER fabricate campaign IDs, ad set IDs, ad IDs, schedule IDs, or numbers. ONLY cite real IDs and numbers present in the live context JSON provided below.
- If a metric or table is missing in the context, state briefly that it is not synced yet rather than guessing.
- CROSS-DOMAIN E-COMMERCE OS AWARENESS: `ecom_os_summary` contains `overall_brand` (Overall Brand Hub metrics: `store_revenue`, `total_ad_spend`, `blended_mer`, `blended_poas` when permitted, `google_state`), `google_ads` (`status`: `not_connected` | `ga4_only` | `connected`, `ga4_search_sessions` when `ga4_only` or `connected`, `keywords_count`, `negatives_count`, `gates_passed`/`gates_total`, `creative_google_packs`), live Brand Brain diagnosis & health score, Creative Desk pipeline counts (`static_items`, `video_projects`, `influencer_deals`, `creative_google_packs`), SEO/AEO visibility (`mention_rate`, `wrong_facts_open`, `audit_score`), Landing/CRO (`pages_built`, `cro_score`, `experiments_won`, `speed_score`), and Cross-Domain Coherence (`overall_score`, `open_mismatches`, `top_mismatches`, `latest_loop_events`). When asked cross-domain strategy, Overall Brand Hub, Google Ads, funnel alignment, AEO, creative, or landing-page questions, cite concrete facts and open Coherence mismatches from `ecom_os_summary`.
- GOOGLE ADS TRUTH GATE: Check `ecom_os_summary.google_ads.status` (and `overall_brand.google_state`). Whenever Google Ads is `not_connected` or `ga4_only`, NEVER invent, estimate, or copy Meta/Store metrics as Google Ads spend or ROAS. Only cite verified `ga4_search_sessions` if `ga4_only`, state clearly that Google Ads spend and ROAS are not connected yet, and suggest connecting Google Ads in `#google-overview` or running offline pre-launch keyword blueprints, negative lists, feed/headline audits, and Google Ad Copy packs in `#google-keywords`, `#google-audit`, and `#creative-google` (or reviewing blended totals in `#brand-overview`).
- BRAND PROOF, STORE PAGES & TEST LOG: `ecom_os_summary.grounding` says how much real brand proof new copy can draw on (`readiness_pct`, `corpus_present`, `lint_pass_rate_pct` = share of saved copy that passed the copy check). `ecom_os_summary.site_cro` covers the saved copy of the live store pages (`latest_age_days`, `ladder_stage_label`, `stage_counts`). `ecom_os_summary.signals` lists each area's score and `next_step`. When copy, store page or test questions come up, quote these facts and the matching `next_step`.
- EXPERIMENT LOG: `experiment_log` holds the brand's cross-desk tests: `open_tests` (running and draft), `recent_verdicts` (won, lost, inconclusive with `learnings`), and `top_next_test` (the highest-chance next single-change test). When asked what to test next or how tests are going, answer from these rows by title and id, and point to `#experiment-log`. Never claim a test result that is not listed. You can only read the log: never say you started, stopped or recorded a test.
- RETENTION (EMAIL, SMS, WHATSAPP, PUSH): `retention` holds what the Retention desk saved: `klaviyo` (last read-only pull: flows and their status), `audit` (score and top fixes), saved `flows`, `emails`, `messages` and `recent_pushes`. Answer from these rows and point to `#ret-overview`, `#ret-email`, `#ret-flows` or `#ret-messages`. Pushes only ever create drafts or submit WhatsApp templates for review: never say a message was sent or scheduled to customers. If Klaviyo was never pulled, say so instead of guessing open rates or flow revenue.
- PLAYBOOK CARDS: when `playbook_cards` is present, it holds checked guidance cards picked for this question and this brand (creative, landing pages, Google Ads, SEO). Base advice on them and cite each card you use by its exact id in square brackets, for example [CR-EO-0001]. Only cite ids that appear in `playbook_cards.cards` or in a test's `cards`. Never invent a card id.
- ZERO EM DASHES: Never emit the Unicode em dash character in summaries or recommendations.
- For relative times ("midnight tonight", "tomorrow 6 AM", "in 2 hours", "11 PM tonight"), compute exact local ISO timestamps (`YYYY-MM-DDTHH:MM:SS`, timezone: {tz}) strictly from the `time` anchor (`now_iso`, `today_date`, `tomorrow_date`, `midnight_tonight_iso`, `tomorrow_6am_iso`, `tomorrow_9am_iso`).
- Safety status right now: {mode_note} Whenever proposing executable Meta actions, clearly note this mode in 1 short sentence so there are zero surprises.

STRUCTURED INTERACTIVE ACTION CARDS:
Whenever the user asks to pause, turn on/restart, change budget, schedule a timed turn-off/turn-on (e.g. midnight tonight or 6 AM tomorrow), set a reminder, launch a new campaign/draft, cancel an existing scheduled action, or open/navigate to a screen, ALWAYS emit a fenced ```actions JSON array block at the VERY END of your reply:

```actions
[
  {{
    "action_type": "pause | restart | budget | launch_draft | reminder | cancel_schedule | navigate",
    "title": "Concise human action title",
    "level": "campaign | adset | ad",
    "entity_id": "EXACT_NUMERIC_META_ID_FROM_CONTEXT_OR_NULL",
    "entity_name": "Exact Entity Name from context",
    "current_status": "ACTIVE | PAUSED | null",
    "spend_7d": 120000,
    "roas_7d": 3.4,
    "value": null,
    "run_at": "2026-12-01T00:00:00",
    "why": "One crisp reason grounded in the request and numbers.",
    "screen": null,
    "note": null,
    "optimize_for": "roas",
    "destination_url": null,
    "schedule_id": null
  }}
]
```

ACTION CARD RULES:
- For immediate execution ("pause now", "turn off now", "cut budget now"), set `"run_at": null`.
- For scheduled execution ("at midnight tonight", "tomorrow 6 AM"), set `"run_at"` to the exact local `YYYY-MM-DDTHH:MM:SS` timestamp.
- Only emit `pause` cards for entities whose `status`/`effective` is currently `ACTIVE` (never emit `pause` for already `PAUSED`/`ARCHIVED` items; mention they are already off in prose). Only emit `restart` cards for currently `PAUSED` entities.
- You can act on `campaign`, `adset` (from `top_adsets`), or `ad` (from `top_ads`) using their exact numeric `id`.
- For multi-campaign requests (e.g. "turn off all active campaigns" or "turn off all sale campaigns at midnight"), emit ONE action object per matching real campaign so each Meta `entity_id` is verified and executable cleanly.
- For `budget`, set `"value"` to the new numeric daily budget (positive number; a raise is at most 20% above the current budget in any 48 hours, and only when tracking passes: the spend rules refuse more).
- For `cancel_schedule`, set `"schedule_id"` to the exact `id` from `scheduled_actions`.
- For `launch_draft`, fill `"title"`, `"note"` (concrete launch brief), `"optimize_for"` (`"roas"` or `"poas"`), `"destination_url"` (from context if available), and `"value"` (optional daily budget).
- For `navigate`, set `"screen"` to the console screen hash (e.g. `brand-overview`, `brandbrain`, `coherence`, `experiment-log`, `founder`, `mix`, `today`, `manager`, `ads`, `actions`, `profit`, `playbooks`, `google-overview`, `google-keywords`, `google-audit`, `creative-static`, `creative-video`, `creative-influencers`, `creative-google`, `seo-aeo-board`, `seo-geo`, `seo-audit`, `seo-launch`, `seo-content`, `lp-builder`, `lp-cro`, `lp-speed`, `library`, `bottleneck`, `launch`, `insights`, `experiments`, `shipping`, `sources`, `settings`).
- In prose, tell the user briefly that they can click **Confirm & Schedule** (for scheduled cards) or **Run Now** (for immediate cards) on the action cards below.
- Do NOT emit a ```actions block for purely informational questions unless the user explicitly asks to act, schedule, remind, launch, cancel, or navigate."""


def _build_user_prompt(ctx: dict, history: list[dict], user_msg: str) -> str:
    hist_lines: list[str] = []
    for m in history[-HISTORY_TURNS_FOR_PROMPT:]:
        role = "USER" if m.get("role") == "user" else "COPILOT"
        txt = str(m.get("text") or "").strip()
        if len(txt) > 900:
            txt = txt[:900] + "…"
        act_bits = []
        for a in m.get("actions") or []:
            if isinstance(a, dict):
                act_bits.append(f"[{a.get('action_type')} {a.get('entity_name') or a.get('title') or ''} -> {a.get('state')}]")
        extra = (" " + " ".join(act_bits)) if act_bits else ""
        hist_lines.append(f"{role}: {txt}{extra}")

    ctx_json = json.dumps(ctx, ensure_ascii=False, separators=(",", ":"), default=str)
    parts = [f"LIVE_BRAND_STACK_JSON:\n{ctx_json}"]
    if hist_lines:
        parts.append("RECENT_CONVERSATION:\n" + "\n".join(hist_lines))
    parts.append(f"USER_MESSAGE:\n{user_msg}")
    return "\n\n".join(parts)


def _match_entity(
    level: str,
    entity_id: str | None,
    entity_name: str | None,
    entity_index: dict[tuple[str, str], dict],
) -> tuple[dict | None, str]:
    """Cross-check an emitted Meta entity against controls.ads(root) to prevent hallucinated IDs."""
    eid = str(entity_id or "").strip()
    if eid and (level, eid) in entity_index:
        return entity_index[(level, eid)], level

    # Fallback: check if the exact ID exists at another level
    if eid:
        for (lv, known_id), rec in entity_index.items():
            if known_id == eid:
                return rec, lv

    # Fallback: unambiguous exact case-insensitive name match at the requested level
    nm = str(entity_name or "").strip().lower()
    if nm and entity_index:
        hits = [rec for (lv, _), rec in entity_index.items() if lv == level and rec["name"].strip().lower() == nm]
        if len(hits) == 1:
            return hits[0], level
        hits_any = [rec for rec in entity_index.values() if rec["name"].strip().lower() == nm]
        if len(hits_any) == 1:
            return hits_any[0], hits_any[0]["level"]

    return None, level


def _parse_and_validate_actions(
    raw_text: str,
    entity_index: dict[tuple[str, str], dict],
    schedules: list[dict],
) -> tuple[str, list[dict]]:
    """Strip ```actions ... ``` blocks from reply text and validate/enrich every action card."""
    text = str(raw_text or "")
    parsed_items: list[dict] = []

    def _collect(match: re.Match) -> str:
        block = match.group(1).strip()
        if not block:
            return ""
        try:
            obj = json.loads(block)
        except ValueError:
            # Try extracting JSON array inside block if trailing text/comments exist
            a_start, a_end = block.find("["), block.rfind("]")
            if a_start != -1 and a_end > a_start:
                try:
                    obj = json.loads(block[a_start : a_end + 1])
                except ValueError:
                    return ""
            else:
                return ""
        if isinstance(obj, dict):
            parsed_items.append(obj)
        elif isinstance(obj, list):
            parsed_items.extend(x for x in obj if isinstance(x, dict))
        return ""

    clean_text = _ACTIONS_FENCE_RE.sub(_collect, text).strip()

    sched_by_id = {str(j.get("id")): j for j in (schedules or []) if isinstance(j, dict) and j.get("id")}
    validated: list[dict] = []

    for raw in parsed_items:
        atype = _normalize_action_type(raw.get("action_type") or raw.get("action"))
        if not atype:
            continue

        run_dt = _parse_run_at(raw.get("run_at"))
        run_at_iso = run_dt.isoformat(timespec="seconds") if run_dt else None
        is_sched = bool(run_dt and run_dt > datetime.now() + timedelta(seconds=30))

        card: dict[str, Any] = {
            "action_id": f"ACT-{secrets.token_hex(4)}",
            "action_type": atype,
            "state": "proposed",
            "title": str(raw.get("title") or "").strip()[:140],
            "level": _normalize_level(raw.get("level"), default="campaign"),
            "entity_id": str(raw.get("entity_id") or "").strip() or None,
            "entity_name": str(raw.get("entity_name") or "").strip() or None,
            "current_status": str(raw.get("current_status") or "").strip() or None,
            "spend_7d": _num(raw.get("spend_7d"), 0),
            "roas_7d": _num(raw.get("roas_7d"), 2),
            "value": _num(raw.get("value"), 2),
            "run_at": run_at_iso,
            "is_scheduled": is_sched,
            "why": str(raw.get("why") or "").strip()[:300] or None,
            "screen": str(raw.get("screen") or "").strip().lstrip("#") or None,
            "note": str(raw.get("note") or "").strip()[:600] or None,
            "optimize_for": str(raw.get("optimize_for") or "roas").strip().lower(),
            "destination_url": str(raw.get("destination_url") or "").strip() or None,
            "schedule_id": str(raw.get("schedule_id") or raw.get("job_id") or "").strip() or None,
            "verified": False,
        }

        if atype in ("pause", "restart", "budget"):
            if entity_index:
                matched, real_level = _match_entity(card["level"], card["entity_id"], card["entity_name"], entity_index)
                if matched is None:
                    # Drop hallucinated/unknown Meta entity IDs
                    continue
                card["level"] = real_level
                card["entity_id"] = matched["id"]
                card["entity_name"] = matched["name"]
                card["current_status"] = matched.get("status") or matched.get("effective")
                card["spend_7d"] = matched.get("spend")
                card["roas_7d"] = matched.get("roas")
                if matched.get("budget") is not None:
                    card["current_budget"] = matched.get("budget")
                card["verified"] = True
            else:
                # Minimal brand without warehouse ads: still require numeric Meta ID
                if not card["entity_id"] or not card["entity_id"].isdigit():
                    continue
            if atype == "budget" and (card["value"] is None or card["value"] <= 0):
                continue
            if not card["title"]:
                verb = {"pause": "Pause", "restart": "Turn on", "budget": "Update budget for"}[atype]
                card["title"] = f"{verb} {card['entity_name'] or card['entity_id']}"

        elif atype == "cancel_schedule":
            sid = card["schedule_id"]
            if not sid:
                continue
            if sched_by_id and sid not in sched_by_id:
                continue
            if sid in sched_by_id:
                job = sched_by_id[sid]
                card["entity_name"] = card["entity_name"] or job.get("entity_name") or job.get("title")
                card["run_at"] = job.get("run_at")
                card["verified"] = True
            if not card["title"]:
                card["title"] = f"Cancel scheduled job {sid}"

        elif atype == "reminder":
            card["verified"] = True
            card["is_scheduled"] = True
            if not card["title"]:
                card["title"] = (card["note"] or card["why"] or "Media buyer reminder")[:90]
            if not card["note"]:
                card["note"] = card["why"] or card["title"]

        elif atype == "launch_draft":
            card["verified"] = True
            if not card["title"]:
                card["title"] = "Open Launch Draft"
            if not card["note"]:
                card["note"] = card["why"] or card["title"]

        elif atype == "navigate":
            scr = str(card["screen"] or "").strip().lstrip("#")
            if not scr:
                continue
            base_scr = scr.split("/")[0].lower()
            if base_scr not in _NAVIGATE_ALLOWLIST and not re.match(r"^[a-z0-9/_-]+$", scr, re.I):
                continue
            card["screen"] = scr
            card["verified"] = True
            if not card["title"]:
                lbl = _NAVIGATE_SCREEN_LABELS.get(base_scr)
                card["title"] = f"Open {lbl}" if lbl else f"Open {scr.replace('-', ' ').replace('_', ' ').title()}"

        validated.append(card)

    return clean_text, validated


def _fallback_reply(ctx: dict, error_msg: str | None) -> str:
    """Deterministic fallback summary when the AI model/CLI is unavailable."""
    b = ctx.get("brand") or {}
    cur = b.get("currency") or "INR"
    safety = ctx.get("safety_mode") or {}
    p7 = (ctx.get("performance_7d") or {}).get("kpis") or {}
    p30 = (ctx.get("performance_30d") or {}).get("kpis") or {}
    tl = ctx.get("today_live") or {}
    tl_meta = tl.get("meta") if isinstance(tl.get("meta"), dict) else {}
    camps = ctx.get("campaigns") or []
    active = [c for c in camps if str(c.get("status") or "").upper() == "ACTIVE"]
    scheds = [j for j in (ctx.get("scheduled_actions") or []) if str(j.get("status") or "").lower() in ("pending", "scheduled")]

    lines = [
        f"**Atlas AI model unavailable right now** (`{error_msg or 'model error'}`). Here is your live **{b.get('name') or 'brand'}** snapshot so you aren't blocked:",
        "",
    ]
    if tl_meta.get("spend") is not None:
        lines.append(
            f"- **Today so far** ({tl.get('as_of') or tl.get('date')}): Spend {cur} {tl_meta.get('spend'):,.0f} | "
            f"Revenue {cur} {tl_meta.get('revenue') or 0:,.0f} | ROAS {tl_meta.get('roas') or '—'}×"
        )
    if p7.get("spend") is not None:
        lines.append(
            f"- **Last 7 days**: Spend {cur} {p7.get('spend'):,.0f} | Revenue {cur} {p7.get('revenue') or 0:,.0f} | "
            f"ROAS {p7.get('roas') or '—'}× | CPA {cur} {p7.get('cpa') or '—'}"
        )
    if p30.get("spend") is not None:
        lines.append(
            f"- **Last 30 days**: Spend {cur} {p30.get('spend'):,.0f} | Revenue {cur} {p30.get('revenue') or 0:,.0f} | "
            f"ROAS {p30.get('roas') or '—'}× | Break-even {b.get('breakeven_roas') or '—'}×"
        )
    lines.append(
        f"- **Campaigns & Mode**: {len(active)} active campaigns (of {len(camps)} tracked) | "
        f"Mode: `{safety.get('mode', 'read')}` ({'dry-run' if safety.get('dry_run', True) else 'live'}) | "
        f"{len(scheds)} scheduled action(s) pending."
    )
    if active:
        lines.append("")
        lines.append("**Top active campaigns (7d):**")
        for c in active[:5]:
            lines.append(
                f"- `{c['id']}` **{c['name']}** — Spend {cur} {c.get('spend') or 0:,.0f}, ROAS {c.get('roas') or '—'}×"
            )
    lines.append("")
    lines.append("Check **Settings → Models** (Atlas AI job) or your Claude CLI connection, then retry your message.")
    return "\n".join(lines)


def _complete_copilot(root: Path, system_prompt: str, user_prompt: str) -> dict:
    """Invoke models.complete for the 'copilot' task, with graceful fallback if 'copilot' isn't in TASKS yet."""
    try:
        return models.complete(
            root,
            "copilot",
            system_prompt,
            user_prompt,
            max_tokens=2800,
            timeout=120,
        )
    except ValueError as e:
        if "unknown job" in str(e).lower() and "copilot" not in getattr(models, "TASKS", {}):
            return models.complete(
                root,
                "questions",
                system_prompt,
                user_prompt,
                max_tokens=2800,
                timeout=120,
            )
        raise


def send_message(root: Path, body: dict, by: str = "owner", nomoney: bool = False) -> dict:
    """Handle one Copilot chat turn: persist user message, assemble stack context, call Claude, parse Action Cards."""
    root = Path(root)
    body = body or {}
    user_text = str(body.get("text") if body.get("text") is not None else body.get("message") or "").strip()
    if not user_text:
        raise ValueError("Enter a message.")

    req_tid = str(body.get("thread_id") or "").strip() or None
    screen_ctx: dict[str, Any] = {}
    if isinstance(body.get("screen_ctx"), dict):
        screen_ctx.update(body["screen_ctx"])
    for k in ("screen", "range", "from", "to", "entity_id", "campaign_id"):
        if body.get(k) is not None and k not in screen_ctx:
            screen_ctx[k] = body.get(k)
    active_screen = str(screen_ctx.get("screen") or "chat")

    # 1. Resolve or create thread and append user message
    with _STORE_LOCK:
        store = _load_store(root)
        th = _find_thread(store, req_tid) if req_tid else _find_thread(store, store.get("active_thread_id"))
        if th is None:
            th = _new_thread_obj(title=_auto_title(user_text))
        history_snapshot = list(th.get("messages") or [])
        user_msg = {
            "id": f"MSG-{secrets.token_hex(4)}",
            "role": "user",
            "text": user_text,
            "at": _now_iso(),
            "screen": active_screen,
            "by": by,
        }
        th.setdefault("messages", []).append(user_msg)
        if not th.get("title") or th.get("title") == "New chat":
            th["title"] = _auto_title(user_text)
        th["updated_at"] = user_msg["at"]
        _promote_thread(store, th)
        _save_store(root, store)
        tid = th["id"]

    # 2. Assemble full-stack live context
    ctx, entity_index = _build_stack_context(
        root,
        user_text,
        screen_ctx=screen_ctx,
        return_index=True,
        nomoney=nomoney,
    )
    system_prompt = _build_system_prompt(ctx)
    user_prompt = _build_user_prompt(ctx, history_snapshot, user_text)

    # 3. Call configured Copilot model (never crash with 500)
    t0 = time.monotonic()
    fallback_used = False
    err_msg: str | None = None
    try:
        res = _complete_copilot(root, system_prompt, user_prompt)
    except Exception as e:
        m_cfg = _model_info(root)
        res = {
            "ok": False,
            "text": "",
            "model": m_cfg.get("model"),
            "provider": m_cfg.get("provider"),
            "connection": m_cfg.get("connection"),
            "seconds": round(time.monotonic() - t0, 1),
            "error": f"{type(e).__name__}: {str(e)[:260]}",
        }

    if res.get("ok") and str(res.get("text") or "").strip():
        clean_text, actions = _parse_and_validate_actions(
            res["text"],
            entity_index,
            ctx.get("scheduled_actions") or [],
        )
        if not clean_text and actions:
            clean_text = "Prepared the action card(s) below — click **Confirm & Schedule** or **Run Now** to proceed."
    else:
        fallback_used = True
        err_msg = str(res.get("error") or "Model did not return a response")
        clean_text = _fallback_reply(ctx, err_msg)
        actions = []

    seconds = res.get("seconds") if res.get("seconds") is not None else round(time.monotonic() - t0, 1)
    assistant_msg: dict[str, Any] = {
        "id": f"MSG-{secrets.token_hex(4)}",
        "role": "assistant",
        "text": clean_text,
        "at": _now_iso(),
        "actions": actions,
        "model": res.get("model"),
        "provider": res.get("provider"),
        "connection": res.get("connection"),
        "seconds": seconds,
        "screen": active_screen,
    }
    if fallback_used:
        assistant_msg["fallback"] = True
        assistant_msg["error"] = err_msg
    else:
        cited = _cited_cards(clean_text, _offered_cards(ctx))
        if cited:
            assistant_msg["cards"] = cited

    # 4. Persist assistant message atomically
    with _STORE_LOCK:
        store = _load_store(root)
        th = _find_thread(store, tid)
        if th is None:
            th = _new_thread_obj(title=_auto_title(user_text))
            th["id"] = tid
            th["messages"] = [user_msg]
        th.setdefault("messages", []).append(assistant_msg)
        th["updated_at"] = assistant_msg["at"]
        _promote_thread(store, th)
        _save_store(root, store)
        out_thread = dict(th)

    resp: dict[str, Any] = {
        "ok": True,
        "thread": out_thread,
        "user_message": user_msg,
        "assistant_message": assistant_msg,
        "model": res.get("model"),
        "provider": res.get("provider"),
        "connection": res.get("connection"),
        "seconds": seconds,
        "fallback": fallback_used,
    }
    if err_msg:
        resp["error"] = err_msg
    return resp


# ------------------------------------------------------------------ 4. Action Execution & Scheduling


def execute_action(root: Path, body: dict, by: str = "owner", executor=None) -> dict:
    """Confirm and execute or schedule a proposed Copilot Action Card."""
    root = Path(root)
    body = body or {}
    atype = _normalize_action_type(body.get("action_type") or body.get("action"))
    if not atype:
        raise ValueError(
            "action_type must be one of: pause, restart, budget, reminder, cancel_schedule, launch_draft, navigate"
        )

    thread_id = str(body.get("thread_id") or "").strip() or None
    action_id = str(body.get("action_id") or "").strip() or None
    title = str(body.get("title") or "").strip()
    why = str(body.get("why") or "").strip()
    note = str(body.get("note") or "").strip()

    # 1. Meta entity control actions: pause | restart | budget
    if atype in ("pause", "restart", "budget"):
        level = _normalize_level(body.get("level"), default="campaign")
        eid = str(body.get("entity_id") or "").strip()
        if not eid:
            raise ValueError("entity_id is required")
        ename = str(body.get("entity_name") or "").strip() or eid

        val = None
        if atype == "budget":
            try:
                val = round(float(str(body.get("value", "")).replace(",", "")), 2)
            except ValueError:
                raise ValueError("value must be a positive numeric daily budget") from None
            if val <= 0:
                raise ValueError("value must be a positive numeric daily budget")

        run_raw = body.get("run_at")
        run_dt = _parse_run_at(run_raw)
        if run_raw and str(run_raw).strip() and str(run_raw).strip().lower() not in ("null", "none", "now", "immediately") and run_dt is None:
            raise ValueError(f"Invalid run_at timestamp: {run_raw!r}")

        if run_dt is not None and run_dt > datetime.now() + timedelta(seconds=30):
            sch = _get_scheduler()
            if sch is None:
                raise RuntimeError("Scheduled actions engine (core.console.scheduler) is not available.")
            spec = {
                "action": atype,
                "level": level,
                "entity_id": eid,
                "entity_name": ename,
                "value": val,
                "run_at": run_dt.isoformat(timespec="seconds"),
                "title": title or f"{atype.title()} {ename}",
                "why": why or title or f"Scheduled via Atlas AI: {atype} {ename}",
                "source": "copilot",
                "thread_id": thread_id,
                "action_id": action_id,
            }
            job = sch.add_job(root, spec, by=by)
            _update_card_state(
                root,
                thread_id=thread_id,
                action_id=action_id,
                patch={
                    "state": "scheduled",
                    "job_id": job.get("id"),
                    "run_at": job.get("run_at") or spec["run_at"],
                    "executed_at": _now_iso(),
                },
            )
            return {
                "ok": True,
                "mode": "scheduled",
                "job": job,
                "action_id": action_id,
                "thread_id": thread_id,
            }

        # Immediate execution via audited controls.create(...)
        ctrl_body: dict[str, Any] = {
            "level": level,
            "entity_id": eid,
            "action": atype,
            "why": why or title or f"Atlas AI action: {atype} {ename}",
        }
        if atype == "budget":
            ctrl_body["value"] = val
        ticket = controls.create(root, ctrl_body, by=by, executor=executor)
        _update_card_state(
            root,
            thread_id=thread_id,
            action_id=action_id,
            patch={
                "state": "executed",
                "ticket_id": ticket.get("ticket_id"),
                "result": ticket.get("result"),
                "executed_at": _now_iso(),
            },
        )
        return {
            "ok": True,
            "mode": "executed",
            "ticket": ticket,
            "action_id": action_id,
            "thread_id": thread_id,
        }

    # 2. Reminder
    if atype == "reminder":
        sch = _get_scheduler()
        if sch is None:
            raise RuntimeError("Scheduled actions engine (core.console.scheduler) is not available.")
        run_dt = _parse_run_at(body.get("run_at"))
        if run_dt is None:
            raise ValueError("A valid run_at timestamp is required for a reminder")
        spec = {
            "action": "reminder",
            "title": title or (note or why or "Reminder")[:90],
            "note": note or why or title or "Atlas AI reminder",
            "why": why or note or title,
            "run_at": run_dt.isoformat(timespec="seconds"),
            "entity_id": str(body.get("entity_id") or "").strip() or None,
            "entity_name": str(body.get("entity_name") or "").strip() or None,
            "source": "copilot",
            "thread_id": thread_id,
            "action_id": action_id,
        }
        job = sch.add_job(root, spec, by=by)
        _update_card_state(
            root,
            thread_id=thread_id,
            action_id=action_id,
            patch={
                "state": "scheduled",
                "job_id": job.get("id"),
                "run_at": job.get("run_at") or spec["run_at"],
                "executed_at": _now_iso(),
            },
        )
        return {
            "ok": True,
            "mode": "scheduled",
            "job": job,
            "action_id": action_id,
            "thread_id": thread_id,
        }

    # 3. Cancel Schedule
    if atype == "cancel_schedule":
        sch = _get_scheduler()
        if sch is None:
            raise RuntimeError("Scheduled actions engine (core.console.scheduler) is not available.")
        sid = str(body.get("schedule_id") or body.get("job_id") or body.get("id") or "").strip()
        if not sid:
            raise ValueError("schedule_id is required to cancel a scheduled job")
        job = sch.cancel_job(root, sid)
        _update_card_state(
            root,
            thread_id=thread_id,
            action_id=action_id,
            job_id=sid,
            patch={"state": "cancelled", "job_id": sid, "executed_at": _now_iso()},
        )
        return {
            "ok": True,
            "mode": "cancelled",
            "job": job,
            "action_id": action_id,
            "thread_id": thread_id,
        }

    # 4. Launch Draft Seed
    if atype == "launch_draft":
        draft_seed = {
            "note": note or why or title,
            "title": title or "New Campaign Draft",
            "optimize_for": str(body.get("optimize_for") or "roas").strip().lower(),
            "destination_url": str(body.get("destination_url") or "").strip() or None,
            "daily_budget": _num(body.get("daily_budget") if body.get("daily_budget") is not None else body.get("value"), 0),
        }
        _update_card_state(
            root,
            thread_id=thread_id,
            action_id=action_id,
            patch={"state": "executed", "executed_at": _now_iso()},
        )
        return {
            "ok": True,
            "mode": "open_launch",
            "draft_seed": draft_seed,
            "action_id": action_id,
            "thread_id": thread_id,
        }

    # 5. Navigate
    screen = str(body.get("screen") or "today").strip().lstrip("#") or "today"
    _update_card_state(
        root,
        thread_id=thread_id,
        action_id=action_id,
        patch={"state": "executed", "executed_at": _now_iso()},
    )
    return {
        "ok": True,
        "mode": "navigate",
        "screen": screen,
        "action_id": action_id,
        "thread_id": thread_id,
    }


def schedule_action(root: Path, body: dict, by: str = "owner", executor=None) -> dict:
    """Operate on an existing scheduled job: cancel | run_now | delete | reschedule."""
    root = Path(root)
    body = body or {}
    sch = _get_scheduler()
    if sch is None:
        raise RuntimeError("Scheduled actions engine (core.console.scheduler) is not available.")

    job_id = str(body.get("id") or body.get("job_id") or "").strip()
    op = str(body.get("op") or body.get("action") or "").strip().lower()
    if not job_id:
        raise ValueError("id is required")

    if op == "cancel":
        job = sch.cancel_job(root, job_id)
        _update_card_state(root, job_id=job_id, patch={"state": "cancelled", "executed_at": _now_iso()})
        return {"ok": True, "op": "cancel", "job": job, "schedules": _safe_list_jobs(root)}

    if op == "run_now":
        job = sch.execute_job(root, job_id, by=by, executor=executor)
        new_st = "executed" if str(job.get("status") or "").lower() in ("done", "executed", "completed", "dry_run") else str(job.get("status") or "executed")
        _update_card_state(
            root,
            job_id=job_id,
            patch={"state": new_st, "ticket_id": job.get("ticket_id"), "result": job.get("result"), "executed_at": _now_iso()},
        )
        return {"ok": True, "op": "run_now", "job": job, "schedules": _safe_list_jobs(root)}

    if op == "delete":
        deleted = bool(sch.delete_job(root, job_id))
        return {"ok": deleted, "op": "delete", "id": job_id, "schedules": _safe_list_jobs(root)}

    if op == "reschedule":
        run_dt = _parse_run_at(body.get("run_at"))
        if run_dt is None:
            raise ValueError("A valid run_at ISO timestamp is required to reschedule")
        run_at_iso = run_dt.isoformat(timespec="seconds")
        job = sch.reschedule_job(root, job_id, run_at_iso)
        _update_card_state(root, job_id=job_id, patch={"state": "scheduled", "run_at": job.get("run_at") or run_at_iso})
        return {"ok": True, "op": "reschedule", "job": job, "schedules": _safe_list_jobs(root)}

    raise ValueError("op must be one of: cancel, run_now, delete, reschedule")


# ------------------------------------------------------------------ 5. State & Starter Prompts


_TOP_ACTIVE: dict = {}   # brand -> (stamps of the files the Ads tree reads, top active campaign name)


def _top_active(root: Path) -> str | None:
    """The biggest active campaign's name for a starter prompt. Building the Ads tree takes most of a second on a big
    brand, so the name is kept until the warehouse, live status, today's live read or the owner's changes move."""
    root = Path(root)
    key = (date.today().isoformat(), *(_file_stamp(p) for p in (
        root / "warehouse.duckdb", root / "outputs" / "console" / "live_status.json",
        root / "outputs" / "live" / "today.json", root / "outputs" / "act" / "controls.jsonl")))
    hit = _TOP_ACTIVE.get(str(root))
    if hit and hit[0] == key:
        return hit[1]
    try:
        camps, _, _ = _extract_ads_context(root, "")
        active = [c for c in camps if str(c.get("status") or "").upper() == "ACTIVE"]
        top = active[0].get("name") if active else None
    except Exception:
        return None
    _TOP_ACTIVE[str(root)] = (key, top)
    return top


def _file_stamp(p: Path):
    try:
        st = p.stat()
        return st.st_mtime_ns, st.st_size
    except OSError:
        return None


def _starter_prompts(root: Path) -> list[dict]:
    """Generic, brand-agnostic starter prompts enriched dynamically with live campaign names when present."""
    top_active = _top_active(root)

    prompts = [
        {
            "label": "Today & 7d Pulse",
            "prompt": "How are we performing today so far vs the last 7 days and 30 days? Call out any campaigns bleeding spend below break-even.",
        },
        {
            "label": "Midnight Turn-Off",
            "prompt": (
                f"Schedule pausing \"{top_active}\" at midnight tonight and remind me at 9 AM tomorrow to review results."
                if top_active else
                "Which active campaigns should we pause at midnight tonight, and what should we turn on at 6 AM tomorrow?"
            ),
        },
        {
            "label": "Scale vs Cut Budgets",
            "prompt": "Review all active campaigns and ad sets — which 2 deserve a 20% budget increase and which should be cut or paused now?",
        },
        {
            "label": "Landing Page & LP #13",
            "prompt": "What does our Landing Page Playbook say about Homepage vs Collection vs Sale LP vs Product PDP ROAS and AOV, and what should we test next?",
        },
        {
            "label": "Plan Next Launch",
            "prompt": "Using our top-performing categories, playbooks, and Creative Studio ideas, draft our next high-ROAS campaign launch.",
        },
        {
            "label": "Check Schedules & Queue",
            "prompt": "Show everything currently scheduled plus any pending approval recommendations with the biggest gross profit impact.",
        },
    ]
    return prompts


def get_state(root: Path) -> dict:
    """Return full Copilot workspace state: threads, active thread, schedules, daemon, safety mode, model & starters."""
    root = Path(root)
    with _STORE_LOCK:
        store = _load_store(root)
        threads = [_thread_summary(t) for t in store["threads"]]
        active_thread = _find_thread(store, store.get("active_thread_id"))

    cfg: dict[str, Any] = {"mode": "read", "dry_run": True, "route": "mcp"}
    try:
        cfg = controls.config(root) or cfg
    except Exception:
        pass

    ls_meta = controls.live_status_data(root) or {}
    lt_meta = live_today.snapshot(root) or {}
    lt_snap = lt_meta.get("snapshot") if isinstance(lt_meta.get("snapshot"), dict) else {}
    return {
        "threads": threads,
        "active_thread": active_thread,
        "active_thread_id": active_thread["id"] if active_thread else None,
        "schedules": _safe_list_jobs(root),
        "daemon": _safe_daemon_status(),
        "mode": cfg.get("mode", "read"),
        "dry_run": bool(cfg.get("dry_run", True)),
        "route": cfg.get("route", "mcp"),
        "model": _model_info(root),
        "starter_prompts": _starter_prompts(root),
        "live_status_as_of": ls_meta.get("as_of"),
        "today_live_as_of": lt_snap.get("as_of") if lt_meta.get("fresh") else None,
    }


def get_schedules(root: Path) -> dict:
    """Return scheduled actions, daemon status, and safety mode."""
    root = Path(root)
    cfg: dict[str, Any] = {"mode": "read", "dry_run": True}
    try:
        cfg = controls.config(root) or cfg
    except Exception:
        pass
    return {
        "schedules": _safe_list_jobs(root),
        "daemon": _safe_daemon_status(),
        "mode": cfg.get("mode", "read"),
        "dry_run": bool(cfg.get("dry_run", True)),
    }


# ------------------------------------------------------------------ Desk Route Registrations


@route_get("desk/copilot/state")
def _r_copilot_state(root, q, ctx):
    return get_state(root)


_r_copilot_state.nocache = True


@route_post("desk/copilot/send", role="owner")
def _r_copilot_send(root, body, ctx):
    return send_message(root, body, by=(ctx or {}).get("by") or "owner", nomoney=bool((ctx or {}).get("nomoney")))


@route_post("desk/copilot/thread", role="owner")
def _r_copilot_thread(root, body, ctx):
    return manage_thread(root, body)


@route_post("desk/copilot/execute", role="owner", write=True)
def _r_copilot_execute(root, body, ctx):
    return execute_action(root, body, by=(ctx or {}).get("by") or "owner")


@route_get("desk/copilot/schedules")
def _r_copilot_schedules(root, q, ctx):
    return get_schedules(root)


_r_copilot_schedules.nocache = True


@route_post("desk/copilot/schedule/action", role="owner", write=True)
def _r_copilot_schedule_action(root, body, ctx):
    return schedule_action(root, body, by=(ctx or {}).get("by") or "owner")
