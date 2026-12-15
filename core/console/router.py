"""Declarative HTTP route registry for core console GET and POST endpoints (ADR-001).

Replaces ~90 inline `if p == ...` branches in `core/console/serve.py:make_server`,
cutting its cyclomatic complexity from 325 branches down to table lookup.
"""

from __future__ import annotations

import threading
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path

from core.console import access, api, desk_routes
from core.pack import setup


@dataclass(frozen=True)
class DownloadReply:
    body: bytes
    ctype: str
    filename: str


@dataclass(frozen=True)
class RawReply:
    status: int
    body: object
    ctype: str = "application/json"


RouteResult = object | DownloadReply | RawReply


@dataclass
class RouteContext:
    root_fn: Callable[[], Path]
    sim_fn: Callable[[], object]
    switch_fn: Callable[[str], dict[str, object]]
    lock: threading.Lock
    by: str
    role: str | None
    nomoney: bool

    @property
    def root(self) -> Path:
        return self.root_fn()


GetHandler = Callable[[RouteContext, dict[str, str]], RouteResult]
PostHandler = Callable[[RouteContext, dict[str, object]], RouteResult]


# ---------------------------------------------------------------------------
# GET handlers
# ---------------------------------------------------------------------------


def _get_prefs(ctx: RouteContext, q: dict[str, str]) -> RouteResult:
    from core.console import prefs

    return prefs.get(ctx.root, ctx.by)


def _get_brand_logo(ctx: RouteContext, q: dict[str, str]) -> RouteResult:
    loc = api.local_brand_logo(ctx.root)
    if loc is None:
        return RawReply(404, {"error": "no local brand logo"})
    return RawReply(200, loc[0], loc[1])


def _get_setup_intake(ctx: RouteContext, q: dict[str, str]) -> RouteResult:
    from core.pack import intake

    sec = (q.get("section") or "").strip() or None
    return {
        "status": intake.status(ctx.root),
        "next": intake.next_questions(ctx.root, section=sec),
        "answers": intake.values(ctx.root),
    }


def _get_capi(path: str) -> GetHandler:
    def _h(ctx: RouteContext, q: dict[str, str]) -> RouteResult:
        from core.console import capi_screen

        return capi_screen.get(ctx.root, path, q)

    return _h


def _get_manager(ctx: RouteContext, q: dict[str, str]) -> RouteResult:
    from core.console import manager

    frm, to = q.get("from") or "", q.get("to") or ""
    if not (len(frm) == 10 and len(to) == 10):
        raise ValueError("give from and to as yyyy-mm-dd")
    return manager.rows(
        ctx.root,
        frm,
        to,
        q.get("level") or "campaign",
        q.get("parent") or None,
        show=q.get("show") or "delivery",
        include_profit=not ctx.nomoney,
    )


def _get_manager_breakdown(ctx: RouteContext, q: dict[str, str]) -> RouteResult:
    from core.console import manager

    frm, to = q.get("from") or "", q.get("to") or ""
    if not (len(frm) == 10 and len(to) == 10):
        raise ValueError("give from and to as yyyy-mm-dd")
    ids = [x for x in (q.get("ids") or "").split(",") if x]
    return manager.breakdown(ctx.root, frm, to, q.get("level") or "account", q.get("by") or "", ids)


def _get_manager_workbench(ctx: RouteContext, q: dict[str, str]) -> RouteResult:
    from core.console import buyer

    return buyer.report(
        ctx.root,
        q.get("from"),
        q.get("to"),
        q.get("view", "review"),
        q.get("level", "account"),
        q.get("id"),
        not ctx.nomoney,
        q.get("vs") or "previous",
        q.get("cmp_from"),
        q.get("cmp_to"),
    )


def _get_controls(name: str) -> GetHandler:
    def _h(ctx: RouteContext, q: dict[str, str]) -> RouteResult:
        from core.console import controls

        fn = {
            "ads": controls.ads,
            "controls": controls.controls,
            "ads/refresh": controls.refresh_status,
            "agent/state": controls.agent_state,
        }[name]
        return fn(ctx.root)

    return _h


def _get_explore(name: str) -> GetHandler:
    def _h(ctx: RouteContext, q: dict[str, str]) -> RouteResult:
        from core.console import explore

        if name == "data":
            return explore.catalog(ctx.root)
        if name == "data/table":
            return explore.table(
                ctx.root,
                q.get("name", ""),
                q.get("col"),
                q.get("q"),
                q.get("sort"),
                q.get("desc", ""),
                q.get("limit", "200"),
            )
        if name == "data/csv":
            return DownloadReply(
                *explore.table_csv(
                    ctx.root,
                    q.get("name", ""),
                    q.get("col"),
                    q.get("q"),
                    q.get("sort"),
                    q.get("desc", ""),
                )
            )
        return explore.rules(ctx.root) if name == "rules" else explore.channels(ctx.root)

    return _h


def _get_sources(full: bool) -> GetHandler:
    def _h(ctx: RouteContext, q: dict[str, str]) -> RouteResult:
        from core.console import sources

        if full:
            return sources.sources(ctx.root, conns=sources.connectors(ctx.root, auto=True))
        return sources.connectors(ctx.root)

    return _h


def _get_approvals(path: str) -> GetHandler:
    def _h(ctx: RouteContext, q: dict[str, str]) -> RouteResult:
        from core.console import approvals_screen

        res = approvals_screen.get(ctx.root, path, q)
        return res if res is not None else RawReply(404, {"error": "not found"})

    return _h


def _get_excel(ctx: RouteContext, q: dict[str, str]) -> RouteResult:
    from core.console import excel_export

    return DownloadReply(
        *excel_export.build_workbook(
            ctx.root,
            from_day=q.get("from") or None,
            to_day=q.get("to") or None,
            scope=q.get("scope") or "all",
            nomoney=ctx.nomoney,
            founder_period=q.get("founder_period") or "auto",
        )
    )


def _get_signal(name: str) -> GetHandler:
    def _h(ctx: RouteContext, q: dict[str, str]) -> RouteResult:
        from core.console import signals

        return getattr(signals, name)(ctx.root, **q)

    return _h


def _get_locked(fn: Callable[[RouteContext, dict[str, str]], RouteResult]) -> GetHandler:
    def _h(ctx: RouteContext, q: dict[str, str]) -> RouteResult:
        with ctx.lock:
            return fn(ctx, q)

    return _h


def _get_models(ctx: RouteContext, q: dict[str, str]) -> RouteResult:
    from core import models

    return models.info(ctx.root)


def _get_today_live(ctx: RouteContext, q: dict[str, str]) -> RouteResult:
    from core.console import live_today

    return live_today.snapshot(ctx.root)


def _get_agent(ctx: RouteContext, q: dict[str, str]) -> RouteResult:
    from core.console import agent

    return agent.info(ctx.root)


def _get_lessons(ctx: RouteContext, q: dict[str, str]) -> RouteResult:
    from core.console import lessons

    return lessons.lessons(ctx.root)


def _get_lift(ctx: RouteContext, q: dict[str, str]) -> RouteResult:
    from core.engine import incrementality

    return incrementality.lift(ctx.root, **q)


def _get_mix(ctx: RouteContext, q: dict[str, str]) -> RouteResult:
    from core.console import mix_screen

    return mix_screen.mix(ctx.root)


def _get_stock(ctx: RouteContext, q: dict[str, str]) -> RouteResult:
    from core.engine import stock

    return stock.stock(ctx.root)


def _get_stock_csv(ctx: RouteContext, q: dict[str, str]) -> RouteResult:
    from core.engine import stock

    return DownloadReply(*stock.sets_csv(ctx.root))


def _get_pacing(ctx: RouteContext, q: dict[str, str]) -> RouteResult:
    from core.engine import pacing

    return pacing.pacing(ctx.root)


def _get_inputs(ctx: RouteContext, q: dict[str, str]) -> RouteResult:
    from core.engine import input_costs

    return input_costs.inputs(ctx.root)


def _get_sim_now(ctx: RouteContext, q: dict[str, str]) -> RouteResult:
    from core.sim import agent

    return agent.now(ctx.sim_fn(), cache=q.get("fresh") != "1")


def _get_curves(ctx: RouteContext, q: dict[str, str]) -> RouteResult:
    from core.sim import curves

    return curves.curves(ctx.sim_fn(), q.get("from"), q.get("to"))


GET_ROUTES: dict[str, GetHandler] = {
    "prefs": _get_prefs,
    "brand": lambda c, _q: api.brand(c.root),
    "brand/logo": _get_brand_logo,
    "brands": lambda c, _q: setup.brands(c.root),
    "setup": lambda c, _q: setup.checklist(c.root),
    "setup/intake": _get_setup_intake,
    "today": lambda c, q: api.today(c.root, q.get("from"), q.get("to")),
    "profit": lambda c, q: api.profit(c.root, q.get("from"), q.get("to"), q.get("days", "all")),
    "costs": lambda c, q: api.costs(c.root, q.get("q", "")),
    "shipping": lambda c, _q: api.shipping(c.root),
    "shipping/cod_off.csv": lambda c, _q: DownloadReply(*api.shipping_cod_csv(c.root)),
    "capi": _get_capi("capi"),
    "capi/guide": _get_capi("capi/guide"),
    "actions": lambda c, _q: api.actions(c.root),
    "manager": _get_manager,
    "manager/breakdown": _get_manager_breakdown,
    "manager/workbench": _get_manager_workbench,
    "settings": lambda c, _q: api.settings(c.root),
    "models": _get_models,
    "impact": _get_locked(lambda c, _q: api.impact(c.root, c.sim_fn())),
    "goals": _get_locked(lambda c, _q: api.goals_info(c.root, c.sim_fn())),
    "bench": lambda c, _q: api.bench_info(c.root),
    "learn": lambda c, _q: api.learn_info(c.root),
    "today/live": _get_today_live,
    "ads": _get_controls("ads"),
    "controls": _get_controls("controls"),
    "ads/refresh": _get_controls("ads/refresh"),
    "agent/state": _get_controls("agent/state"),
    "agent": _get_agent,
    "lessons": _get_locked(_get_lessons),
    "data": _get_explore("data"),
    "data/table": _get_explore("data/table"),
    "data/csv": _get_explore("data/csv"),
    "rules": _get_explore("rules"),
    "channels": _get_explore("channels"),
    "sources": _get_sources(True),
    "sources/connectors": _get_sources(False),
    "approvals": _get_approvals("approvals"),
    "approvals/outbox": _get_approvals("approvals/outbox"),
    "lift": _get_lift,
    "mix": _get_mix,
    "stock": _get_stock,
    "stock/sets.csv": _get_stock_csv,
    "pacing": _get_pacing,
    "inputs": _get_inputs,
    "versions/scorecard": lambda c, q: DownloadReply(*api.versions_scorecard(c.root, q.get("version", ""))),
    "goals/report": lambda c, q: DownloadReply(*api.goals_report(c.root, q.get("format", "html"))),
    "export/excel": _get_excel,
    "sim/info": lambda c, _q: c.sim_fn().info(),
    "sim/now": _get_locked(_get_sim_now),
    "curves": _get_locked(_get_curves),
    "signals": _get_signal("signals"),
    "knowledge": _get_signal("knowledge"),
    "compliance": _get_signal("compliance"),
    "log": _get_signal("log"),
    "cloud/status": lambda c, _q: __import__("core.cloud.runtime", fromlist=["status_snapshot"]).status_snapshot(c.root.parent),
}


def dispatch_get(ctx: RouteContext, p: str, q: dict[str, str]) -> RouteResult:
    if p.startswith("desk/"):
        r = desk_routes.handle_get(ctx.root, p, q, {"by": ctx.by, "nomoney": ctx.nomoney, "role": ctx.role})
        if isinstance(r, tuple):
            return RawReply(200, r[0], r[1]) if len(r) == 2 else DownloadReply(*r)
        return r
    if p in ("traces", "history", "evals", "traces/overview", "evals/gate") or p.startswith("trace/"):
        from core.console import traces_screen

        res = traces_screen.get(ctx.root, p, q)
        return res if res is not None else RawReply(404, {"error": "not found"})
    if p == "memory" or p.startswith("memory/"):
        from core.console import memory_screen

        res = memory_screen.get(ctx.root, p, q)
        return res if res is not None else RawReply(404, {"error": "not found"})
    handler = GET_ROUTES.get(p)
    if handler is None:
        return RawReply(404, {"error": "not found"})
    return handler(ctx, q)


# ---------------------------------------------------------------------------
# POST handlers
# ---------------------------------------------------------------------------


def _post_controls(action: str) -> PostHandler:
    def _h(ctx: RouteContext, b: dict[str, object]) -> RouteResult:
        from core.console import controls

        if action == "controls/check":
            return controls.check(ctx.root)
        if action == "controls":
            with ctx.lock:
                return controls.create(ctx.root, b, ctx.by)
        if action in ("ads/refresh", "refresh/meta"):
            return controls.refresh(ctx.root)
        if action == "ads/rebuild":
            return controls.refresh(ctx.root, local=True)
        if action == "ads/resync":
            return controls.resync(ctx.root)
        return controls.set_agent_state(ctx.root, bool(b.get("on")), ctx.by)

    return _h


def _post_today_live(ctx: RouteContext, _b: dict[str, object]) -> RouteResult:
    from core.console import live_today

    return live_today.refresh(ctx.root)


def _post_prefs(ctx: RouteContext, b: dict[str, object]) -> RouteResult:
    from core.console import prefs

    return prefs.save(ctx.root, ctx.by, b)


def _post_brands_create(ctx: RouteContext, b: dict[str, object]) -> RouteResult:
    with ctx.lock:
        created = setup.create_brand_from_ui(ctx.root.parents[1], b)
    switched = ctx.switch_fn(str(created["brand"]))
    return {**created, "brands": switched}


def _post_setup_intake(ctx: RouteContext, b: dict[str, object]) -> RouteResult:
    from core.pack import intake

    out: dict[str, object] = {}
    if b.get("infer"):
        out["inferred"] = intake.infer(ctx.root)
    answers = b.get("answers")
    if isinstance(answers, dict) and answers:
        out["recorded"] = intake.record(ctx.root, answers, by=ctx.by)
    if b.get("apply"):
        out["applied"] = intake.apply(ctx.root)
    sec = str(b.get("section") or "").strip() or None
    out["status"] = intake.status(ctx.root)
    out["next"] = intake.next_questions(ctx.root, section=sec)
    out["answers"] = intake.values(ctx.root)
    return out


def _post_manager(action: str) -> PostHandler:
    def _h(ctx: RouteContext, b: dict[str, object]) -> RouteResult:
        from core.console import manager

        if action == "manager/reject":
            return manager.reject(ctx.root, b, ctx.by)
        return manager.set_mode(ctx.root, str(b.get("mode") or ""), ctx.by)

    return _h


def _post_actions_decide(ctx: RouteContext, b: dict[str, object]) -> RouteResult:
    edit = b.get("edit")
    res = api.decide(
        ctx.root,
        str(b["ticket_id"]),
        str(b["decision"]),
        ctx.by,
        str(b.get("why", "")),
        edit if isinstance(edit, dict) else None,
    )
    return RawReply(int(res.get("status", 200)), res)


def _post_models(action: str) -> PostHandler:
    def _h(ctx: RouteContext, b: dict[str, object]) -> RouteResult:
        from core import models

        if action == "models/set":
            return models.set_task(
                ctx.root,
                str(b.get("task", "")),
                str(b.get("provider", "")),
                str(b.get("model", "")),
                str(b.get("connection", "api")),
                ctx.by,
            )
        return models.load_models(ctx.root, str(b.get("provider", "")))

    return _h


def _post_channels_test(ctx: RouteContext, b: dict[str, object]) -> RouteResult:
    from core.console import explore

    return explore.channel_test(ctx.root, str(b.get("channel", "")))


def _post_sources(action: str) -> PostHandler:
    def _h(ctx: RouteContext, b: dict[str, object]) -> RouteResult:
        from core.console import sources

        if action == "sources/add":
            return sources.add_source(ctx.root, b)
        if action == "sources/env":
            return sources.save_env(ctx.root, b)
        if action == "sources/upload":
            return sources.upload_file(ctx.root, b)
        return sources.refresh_connectors(ctx.root)

    return _h


def _post_capi(action: str) -> PostHandler:
    def _h(ctx: RouteContext, b: dict[str, object]) -> RouteResult:
        from core.console import capi_screen

        return capi_screen.post(ctx.root, action, b, ctx.by)

    return _h


def _post_approvals_test_email(ctx: RouteContext, b: dict[str, object]) -> RouteResult:
    from core.console import approvals_screen

    return approvals_screen.post(ctx.root, "approvals/test_email", b, ctx.by)


def _post_lift(action: str) -> PostHandler:
    def _h(ctx: RouteContext, b: dict[str, object]) -> RouteResult:
        from core.engine import incrementality as inc

        if action == "lift/design":
            return inc.lift(ctx.root, b.get("share"), b.get("days"), b.get("holdout"))["design"]
        if action == "lift/test":
            return inc.record_test(ctx.root, b, ctx.by)
        return inc.set_factor(ctx.root, b, ctx.by)

    return _h


def _post_stock(action: str) -> PostHandler:
    def _h(ctx: RouteContext, _b: dict[str, object]) -> RouteResult:
        from core.engine import stock

        return stock.pull(ctx.root) if action == "stock/pull" else stock.propose(ctx.root)

    return _h


def _post_pacing(action: str) -> PostHandler:
    def _h(ctx: RouteContext, b: dict[str, object]) -> RouteResult:
        from core.engine import pacing, playbooks

        if action == "pacing/propose":
            return pacing.propose(ctx.root)
        return playbooks.pick(ctx.root, str(b.get("template", "")), bool(b.get("on", True)), ctx.by)

    return _h


def _post_inputs_hedge(ctx: RouteContext, b: dict[str, object]) -> RouteResult:
    from core.engine import input_costs

    return input_costs.record_hedge(ctx.root, b, ctx.by)


def _post_agent(action: str) -> PostHandler:
    def _h(ctx: RouteContext, b: dict[str, object]) -> RouteResult:
        from core.console import agent

        dispatch = {
            "say": lambda: agent.say(ctx.root, str(b.get("text", "")), str(b.get("kind", "question"))),
            "run": lambda: agent.run_now(ctx.root),
            "timer": lambda: agent.add_timer(ctx.root, b),
            "cancel": lambda: agent.cancel(ctx.root, str(b.get("ref", ""))),
            "memory": lambda: agent.save_instructions(ctx.root, str(b.get("instructions", "")), ctx.by),
            "send": lambda: agent.set_send(ctx.root, bool(b.get("on")), ctx.by),
            "setup": lambda: agent.setup(ctx.root),
            "feedback": lambda: agent.feedback(ctx.root, str(b.get("kind", "")), bool(b.get("useful")), ctx.by),
            "digest": lambda: agent.digest_now(ctx.root),
        }
        return dispatch[action]()

    return _h


def _post_lessons_refresh(ctx: RouteContext, _b: dict[str, object]) -> RouteResult:
    from core.console import lessons

    with ctx.lock:
        return lessons.refresh(ctx.root)


def _post_sim_run(ctx: RouteContext, b: dict[str, object]) -> RouteResult:
    from core.sim.run import write

    with ctx.lock:
        sim_obj = ctx.sim_fn()
        res = sim_obj.run(
            b["test_from"],
            b.get("test_to") or None,
            b.get("money"),
            b.get("efficiency"),
            b.get("scenarios"),
            b.get("policy_rules"),
        )
        if b.get("write", True):
            write(ctx.root, res)
        return res


def _post_sim_whatif(ctx: RouteContext, b: dict[str, object]) -> RouteResult:
    from core.sim import agent

    with ctx.lock:
        return agent.whatif(
            ctx.sim_fn(),
            b["rule"],
            b.get("knobs") or {},
            b["test_from"],
            b.get("test_to"),
            b.get("money"),
        )


def _post_curves_plan(ctx: RouteContext, b: dict[str, object]) -> RouteResult:
    from core.sim import curves

    with ctx.lock:
        return curves.plan(
            ctx.sim_fn(),
            float(str(b.get("budget_change", 0))),
            b.get("from"),
            b.get("to"),
            keep=b.get("keep"),
            pause=b.get("pause"),
        )


def _post_locked(fn: PostHandler) -> PostHandler:
    def _h(ctx: RouteContext, b: dict[str, object]) -> RouteResult:
        with ctx.lock:
            return fn(ctx, b)

    return _h


POST_ROUTES: dict[str, PostHandler] = {
    "controls": _post_controls("controls"),
    "controls/check": _post_controls("controls/check"),
    "ads/refresh": _post_controls("ads/refresh"),
    "refresh/meta": _post_controls("refresh/meta"),
    "ads/rebuild": _post_controls("ads/rebuild"),
    "ads/resync": _post_controls("ads/resync"),
    "agent/state": _post_controls("agent/state"),
    "today/live": _post_today_live,
    "prefs": _post_prefs,
    "brands/switch": lambda c, b: c.switch_fn(str(b["brand"])),
    "brands/create": _post_brands_create,
    "setup/intake": _post_setup_intake,
    "costs/sku": lambda c, b: api.edit_sku_cost(c.root, str(b["sku"]), float(str(b["unit_cost"])), c.by, b.get("from"), str(b.get("why", ""))),
    "costs/assumption": lambda c, b: api.edit_assumption(c.root, str(b["key"]), float(str(b["value"])), c.by, b.get("from"), str(b.get("why", ""))),
    "costs/post_purchase": lambda c, b: api.edit_post_purchase(c.root, b, c.by),
    "manager/reject": _post_manager("manager/reject"),
    "manager/mode": _post_manager("manager/mode"),
    "actions/decide": _post_actions_decide,
    "settings/control_mode": lambda c, b: api.set_control_mode(c.root, str(b["mode"]), c.by, str(b.get("why", ""))),
    "settings/autonomy": lambda c, b: api.set_autonomy(c.root, str(b["action"]), str(b["mode"]), c.by, str(b.get("why", ""))),
    "settings/channel": lambda c, b: api.set_channel(c.root, str(b["channel"]), b.get("email_to"), c.by),
    "settings/enhancement": lambda c, b: api.set_enhancement(c.root, str(b["name"]), bool(b["on"]), c.by),
    "models/set": _post_models("models/set"),
    "models/load": _post_models("models/load"),
    "channels/test": _post_channels_test,
    "sources/add": _post_sources("sources/add"),
    "sources/env": _post_sources("sources/env"),
    "sources/upload": _post_sources("sources/upload"),
    "sources/connectors/refresh": _post_sources("sources/connectors/refresh"),
    "capi/dry_run": _post_capi("capi/dry_run"),
    "capi/test_send": _post_capi("capi/test_send"),
    "capi/switch": _post_capi("capi/switch"),
    "capi/route": _post_capi("capi/route"),
    "approvals/test_email": _post_approvals_test_email,
    "lift/design": _post_lift("lift/design"),
    "lift/test": _post_lift("lift/test"),
    "lift/factor": _post_lift("lift/factor"),
    "stock/pull": _post_stock("stock/pull"),
    "stock/propose": _post_stock("stock/propose"),
    "pacing/propose": _post_pacing("pacing/propose"),
    "pacing/playbook": _post_pacing("pacing/playbook"),
    "inputs/hedge": _post_inputs_hedge,
    "learn/draft": lambda c, b: api.learn_draft(c.root, b, c.by),
    "agent/say": _post_agent("say"),
    "agent/run": _post_agent("run"),
    "agent/timer": _post_agent("timer"),
    "agent/cancel": _post_agent("cancel"),
    "agent/memory": _post_agent("memory"),
    "agent/send": _post_agent("send"),
    "agent/setup": _post_agent("setup"),
    "agent/feedback": _post_agent("feedback"),
    "agent/digest": _post_agent("digest"),
    "lessons/refresh": _post_lessons_refresh,
    "golden/run": _post_locked(lambda c, _b: api.golden_run(c.root)),
    "sim/run": _post_sim_run,
    "sim/whatif": _post_sim_whatif,
    "bench/run": _post_locked(lambda c, b: api.bench_run(c.root, b)),
    "bench/track": _post_locked(lambda c, b: api.bench_track(c.root, b, c.by)),
    "bench/rule": _post_locked(lambda c, b: api.bench_rule(c.root, b, c.by)),
    "goals/test": _post_locked(lambda c, b: api.goals_test(c.root, c.sim_fn(), b)),
    "goals/set": _post_locked(lambda c, b: api.goals_set(c.root, c.sim_fn(), b, c.by)),
    "curves/plan": _post_curves_plan,
    "cloud/backup": lambda c, b: {
        "ok": True,
        "backups": __import__("core.cloud.runtime", fromlist=["backup_all_brands"]).backup_all_brands(
            c.root.parent, force=bool(b.get("force"))
        ),
    },
}


def all_post_route_names() -> set[str]:
    """Canonical set of core POST routes (single truth for RBAC verification tests)."""
    from core.console import memory_screen

    routes = set(POST_ROUTES)
    routes |= {"evals/run", "traces/dry_run", "evals/gate/run", "evals/gate/ack"}
    routes |= {f"memory/{a}" for a in memory_screen.ACTIONS}
    routes |= {f"versions/{a}" for a in ("stage", "replay", "promote", "rollback")}
    routes |= {f"people/{a}" for a in ("add", "role", "remove", "new_link", "settings", "money")}
    return routes


def dispatch_post(ctx: RouteContext, p: str, b: dict[str, object]) -> RouteResult:
    if p.startswith("desk/"):
        return desk_routes.handle_post(
            ctx.root,
            p,
            b,
            {"by": ctx.by, "nomoney": ctx.nomoney, "role": ctx.role},
            ctx.lock,
        )
    if p in ("evals/run", "traces/dry_run", "evals/gate/run", "evals/gate/ack") or (
        p.startswith("traces/") and p.endswith("/review")
    ):
        from core.console import traces_screen

        return traces_screen.post(ctx.root, p, b, ctx.by)
    if p.startswith("memory/"):
        from core.console import memory_screen

        return memory_screen.write(ctx.root, p.split("/", 1)[1], b, ctx.by)
    if p.startswith("versions/"):
        return api.versions_action(ctx.root, p.split("/", 1)[1], b, ctx.by)
    handler = POST_ROUTES.get(p)
    if handler is None:
        return RawReply(404, {"error": "not found"})
    return handler(ctx, b)


def verify_rbac_completeness() -> list[str]:
    """Return any core POST route missing from access.POST_ROLES."""
    return sorted(all_post_route_names() - set(access.POST_ROLES))
