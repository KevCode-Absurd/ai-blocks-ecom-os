"""Routes for the buyer's desk (PRD-buyer-desk.md). serve.py sends every /api/desk/* request and the /guide page here,
so the desk modules add endpoints without touching serve.py.

A module registers handlers at import time:

    from core.console.desk_routes import get, post

    @get("desk/overview")
    def overview(root, q, ctx):          # q: query dict; ctx: {"by", "nomoney"}
        return {...}                     # JSON; or (bytes, content_type, filename) for a download

    @post("desk/levers/apply", role="owner", write=True)
    def apply(root, body, ctx):          # write=True runs under the server's write lock
        return {...}

Raise ValueError for a bad request (400). Add the module's name to MODULES below.
"""

from __future__ import annotations

import importlib
from collections.abc import Callable
from pathlib import Path

MODULES = ["desk", "insights", "explain", "levers", "plan_next", "experiments", "launch", "launch_studio", "playbooks", "creative_studio", "sync_desk", "numbers_engine", "guide", "goal_prefs", "catalog_screen", "copilot", "founder_routes", "value_rules_routes", "brand_brain_routes", "creative_desk_routes", "seo_desk_routes", "aeo_routes", "weekly_moves_routes", "landing_desk_routes", "coherence_routes", "brand_overview_routes", "google_ads_routes", "experiment_log_routes", "retention_desk_routes", "reorder_routes", "crm_routes", "account_history_routes", "notifications_routes", "sim_v2_routes", "control_plane_routes", "agents_os_routes", "os_hub_routes", "meta_ops_routes", "oracle_routes", "oracle_creative_routes", "board_routes", "ad_analytics_routes", "modules_routes", "setup_flows", "mcp_routes", "skills_library", "bottleneck_routes"]

GET: dict[str, Callable] = {}
POST: dict[str, dict] = {}
PAGES: dict[str, Callable] = {}   # path -> fn(root) -> html str (served as a page, e.g. /guide)
_loaded = False


def get(path: str):
    def deco(fn):
        GET[path] = fn
        return fn
    return deco


def post(path: str, role: str = "owner", write: bool = False):
    def deco(fn):
        POST[path] = {"fn": fn, "role": role, "write": write}
        return fn
    return deco


def page(path: str):
    def deco(fn):
        PAGES[path] = fn
        return fn
    return deco


def load() -> None:
    global _loaded
    if _loaded:
        return
    for m in MODULES:
        try:
            importlib.import_module(f"core.console.{m}")
        except ModuleNotFoundError as e:
            if e.name != f"core.console.{m}":
                raise
    _loaded = True


def post_role(p: str) -> str | None:
    load()
    r = POST.get(p)
    return r["role"] if r else None


def handle_get(root: Path, p: str, q: dict, ctx: dict):
    load()
    fn = GET.get(p)
    if fn is None:
        raise KeyError(f"no desk route {p}")
    return fn(Path(root), q, ctx)


def handle_post(root: Path, p: str, body: dict, ctx: dict, lock=None):
    load()
    r = POST.get(p)
    if r is None:
        raise KeyError(f"no desk route {p}")
    if r["write"] and lock is not None:
        with lock:
            return r["fn"](Path(root), body, ctx)
    return r["fn"](Path(root), body, ctx)


def handle_page(root: Path, path: str):
    load()
    fn = PAGES.get(path.rstrip("/") or "/")
    return fn(Path(root)) if fn else None
