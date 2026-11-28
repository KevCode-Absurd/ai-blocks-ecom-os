"""Traces: one record per agent run (daily run, always-on tick, console button, Claude call), to open and step through.

    from core import trace
    with trace.run(root, "daily_run", {"day": "2026-11-28"}) as t:
        t.step("sync", {"loaded": 120})
        t.tool("build_tickets.py", {"brand": "brand-01"}, "12 tickets", ok=True)
        t.rule("R4 max scale step", False, "+28% exceeds 20%", ticket="T-1")
        t.proposal(ticket_id="T-1", action="scale", entity="Prospecting", route="ask_owner", why="...")
        t.cost(0.04)
        t.outcome("done", "3 changes wait for your yes")

One meter (class meter) records every model, tool and memory call: start, end, duration_ms, model, tokens, usd (only
Claude's own total_cost_usd, else null), ok and the error. budget_gate() stops a Claude run at act.budget_usd_day or
act.budget_usd_run. Read-outs are in core/observe.py; `python -m core.trace query <brand>` answers in text.

Stored as <brand>/outputs/traces/YYYY-MM-DD/<id>.json, plus one summary line per run in outputs/traces/index.jsonl.
A run started inside another run names it as its parent, and the parent gets a step pointing at the child.

Safe by construction:
  - Tracing never breaks the run it watches: every write and every method swallows its own errors.
  - Nothing secret is stored: keys, tokens, passwords, bearer headers, URL credentials and long key-like strings are
    replaced by [redacted]; an email keeps its first letter and its domain only (k***@example.com). Long text is cut.
  - Nothing is made up: a trace records what the code did, when it did it. There is no backfill.
"""

from __future__ import annotations

import contextlib
import contextvars
import functools
import json
import os
import re
import secrets
import threading
import time
from datetime import datetime
from pathlib import Path

DIR = Path("outputs") / "traces"
INDEX = "index.jsonl"
MAX_STEPS = 800
MAX_TEXT = 600
ID_RE = re.compile(r"^[A-Za-z0-9_.:-]{1,120}$")

_current: contextvars.ContextVar = contextvars.ContextVar("aib_trace", default=None)

# ------------------------------------------------------------------ redaction
SECRET_KEY = re.compile(r"(token|secret|password|passwd|api[_-]?key|apikey|authorization|cookie|private[_-]?key|"
                        r"client[_-]?secret|app[_-]?password|signing|credential|session[_-]?id|bearer)", re.I)
_PATTERNS = [
    (re.compile(r"(?i)\bbearer\s+[A-Za-z0-9._~+/=-]{8,}"), "Bearer [redacted]"),
    (re.compile(r"(?i)([?&](?:access_token|token|key|api_key|sig|signature|secret|password)=)[^&\s\"']+"), r"\1[redacted]"),
    (re.compile(r"(?i)\b([a-z][a-z0-9+.-]*://)[^/\s:@\"']+:[^/\s@\"']+@"), r"\1[redacted]@"),   # user:pass@ in a URL
    (re.compile(r"\bEAA[A-Za-z0-9]{20,}"), "[redacted]"),                                          # Meta access tokens
    (re.compile(r"\b(?:sk|pk|rk)-[A-Za-z0-9_-]{16,}"), "[redacted]"),                              # API keys
    (re.compile(r"\bxox[abprs]-[A-Za-z0-9-]{10,}"), "[redacted]"),                                 # Slack tokens
    (re.compile(r"\bgh[pousr]_[A-Za-z0-9]{20,}"), "[redacted]"),                                   # GitHub tokens
    (re.compile(r"\bAKIA[0-9A-Z]{16}\b"), "[redacted]"),                                           # AWS keys
    (re.compile(r"(?i)\b(?:[A-Z0-9_]*(?:TOKEN|SECRET|PASSWORD|API_KEY|APP_PASSWORD))\s*[=:]\s*\S+"), "[redacted]"),
]
COUNT_KEYS = {"tokens_in", "tokens_out"}     # the meter's token counts: numbers, not secrets
# a long unbroken string with upper case, lower case and digits looks like a key (names and paths have separators)
_LONG = re.compile(r"\b(?=[A-Za-z0-9]*[a-z])(?=[A-Za-z0-9]*[A-Z])(?=[A-Za-z0-9]*\d)[A-Za-z0-9]{32,}\b")
_EMAIL = re.compile(r"\b([A-Za-z0-9])[A-Za-z0-9._%+-]*@([A-Za-z0-9.-]+\.[A-Za-z]{2,})\b")


def redact_text(s: str, limit: int = MAX_TEXT) -> str:
    t = str(s)
    for rx, rep in _PATTERNS:
        t = rx.sub(rep, t)
    t = _LONG.sub("[redacted]", t)
    t = _EMAIL.sub(lambda m: f"{m.group(1)}***@{m.group(2)}", t)
    if limit and len(t) > limit:
        t = t[: limit - 1].rstrip() + "…"
    return t


def redact(x, limit: int = MAX_TEXT, depth: int = 0):
    """A copy of x that is safe to store: secret-named fields dropped to [redacted], strings cleaned and cut."""
    if depth > 6:
        return "…"
    if x is None or isinstance(x, (bool, int, float)):
        return x
    if isinstance(x, str):
        return redact_text(x, limit)
    if isinstance(x, dict):
        out = {}
        for i, (k, v) in enumerate(x.items()):
            if i >= 60:
                out["…"] = f"{len(x) - 60} more"
                break
            ks = str(k)
            secret = SECRET_KEY.search(ks) and ks not in COUNT_KEYS
            out[redact_text(ks, 80)] = "[redacted]" if secret and v not in (None, "", False) else redact(v, limit, depth + 1)
        return out
    if isinstance(x, (list, tuple, set)):
        xs = list(x)
        out = [redact(v, limit, depth + 1) for v in xs[:60]]
        if len(xs) > 60:
            out.append(f"… {len(xs) - 60} more")
        return out
    return redact_text(str(x), limit)


# ------------------------------------------------------------------ the record
def _now() -> str:
    return datetime.now().isoformat(timespec="seconds")


def _slug(kind: str) -> str:
    return re.sub(r"[^A-Za-z0-9_-]+", "_", str(kind or "run")).strip("_")[:40] or "run"


class Trace:
    """One run. Methods return self, never raise."""

    active = True
    discard = False      # set True to keep nothing (a watch that found nothing to do)

    def __init__(self, root: Path, kind: str, inputs: dict | None = None, parent: "Trace | None" = None):
        self.root = Path(root)
        now = datetime.now()
        self.id = f"{now:%Y%m%d-%H%M%S}-{_slug(kind)}-{secrets.token_hex(2)}"
        self._t0 = time.monotonic()
        self.rec = {"id": self.id, "kind": str(kind), "brand": self.root.name, "started": now.isoformat(timespec="seconds"),
                    "ended": None, "seconds": None, "status": "running", "inputs": redact(inputs or {}),
                    "parent": parent.id if isinstance(parent, Trace) else None, "steps": [], "cost_usd": 0.0,
                    "outcome": None, "dry_run": None}
        self._dropped = 0
        self._parent = parent if isinstance(parent, Trace) else None

    # each kind of step
    def _add(self, d: dict) -> "Trace":
        try:
            if len(self.rec["steps"]) >= MAX_STEPS:
                self._dropped += 1
                return self
            d = {"at": _now(), "t": round(time.monotonic() - self._t0, 2), **d}
            self.rec["steps"].append(redact(d))
        except Exception:  # noqa: BLE001
            pass
        return self

    def step(self, name: str, detail=None, ok: bool | None = None, **extra) -> "Trace":
        return self._add({"type": "step", "name": str(name), "detail": detail, "ok": ok, **extra})

    def tool(self, name: str, args_summary=None, result_summary=None, ok: bool | None = None, seconds=None,
             cost_usd=None, **extra) -> "Trace":
        self._add({"type": "tool", "name": str(name), "args": args_summary, "result": result_summary, "ok": ok,
                   "seconds": seconds, "cost_usd": cost_usd, **extra})
        if cost_usd:
            self.cost(cost_usd)
        return self

    def rule(self, rule_id: str, passed, why: str = "", status: str | None = None, **extra) -> "Trace":
        """passed True/False, or None for a rule that did not apply (status SKIP)."""
        st = status or ("SKIP" if passed is None else "PASS" if passed else "BLOCK")
        return self._add({"type": "rule", "rule": str(rule_id), "status": st, "passed": passed, "why": why, **extra})

    def proposal(self, ticket_id=None, action=None, entity=None, route=None, why=None, **extra) -> "Trace":
        return self._add({"type": "proposal", "ticket_id": ticket_id, "action": action, "entity": entity, "route": route,
                          "why": why, **extra})

    def cost(self, usd) -> "Trace":
        try:
            self.rec["cost_usd"] = round(float(self.rec["cost_usd"] or 0) + float(usd or 0), 6)
        except (TypeError, ValueError):
            pass
        return self

    def outcome(self, status: str | None = None, summary=None, **extra) -> "Trace":
        try:
            o = dict(self.rec.get("outcome") or {})
            o.update(redact({"summary": summary, **extra}) if summary is not None or extra else {})
            self.rec["outcome"] = o
            if status:
                self.rec["status"] = str(status)
        except Exception:  # noqa: BLE001
            pass
        return self

    def set(self, **kw) -> "Trace":
        """Top-level fields such as dry_run."""
        try:
            for k, v in kw.items():
                if k not in ("id", "steps", "parent", "brand", "started"):
                    self.rec[k] = redact(v)
        except Exception:  # noqa: BLE001
            pass
        return self

    # storage
    def summary(self) -> dict:
        s = self.rec["steps"]
        rules = [x for x in s if x.get("type") == "rule"]
        o = self.rec.get("outcome") or {}
        return {"id": self.id, "kind": self.rec["kind"], "brand": self.rec["brand"], "started": self.rec["started"],
                "ended": self.rec["ended"], "seconds": self.rec["seconds"], "status": self.rec["status"],
                "cost_usd": self.rec["cost_usd"], "dry_run": self.rec.get("dry_run"), "parent": self.rec["parent"],
                "steps": len(s), "tools": sum(1 for x in s if x.get("type") == "tool"),
                "proposals": sum(1 for x in s if x.get("type") == "proposal"),
                "rules_pass": sum(1 for x in rules if x.get("status") == "PASS"),
                "rules_block": sum(1 for x in rules if x.get("status") == "BLOCK"),
                "summary": redact_text(o.get("summary") or "", 200) if not isinstance(o.get("summary"), (dict, list)) else "",
                "day": self.rec["started"][:10]}

    def save(self) -> Path | None:
        if self.discard:
            return None
        try:
            if self.rec["ended"] is None:
                self.rec["ended"] = _now()
                self.rec["seconds"] = round(time.monotonic() - self._t0, 2)
            if self.rec["status"] == "running":
                self.rec["status"] = "done"
            if self._dropped:
                self.rec["steps_dropped"] = self._dropped
            d = self.root / DIR / self.rec["started"][:10]
            d.mkdir(parents=True, exist_ok=True)
            p = d / f"{self.id}.json"
            tmp = p.with_suffix(".tmp")
            tmp.write_text(json.dumps(self.rec, indent=1, ensure_ascii=False, default=str), encoding="utf-8")
            os.replace(tmp, p)
            with (self.root / DIR / INDEX).open("a", encoding="utf-8") as f:
                f.write(json.dumps(self.summary(), ensure_ascii=False, default=str) + "\n")
            return p
        except Exception:  # noqa: BLE001  (a trace that cannot be written is lost, the run is not)
            return None


class _Null:
    """What current() returns outside a run: every call is a no-op."""

    active = False
    id = None

    def __getattr__(self, name):
        return lambda *a, **k: self


NULL = _Null()


def current():
    t = _current.get()
    return t if t is not None else NULL


def _brand_root(root) -> Path | None:
    try:
        p = Path(root)
        return p if p.is_dir() else None
    except (TypeError, ValueError):
        return None


@contextlib.contextmanager
def run(root, kind: str, inputs: dict | None = None):
    """Trace the block. An exception is recorded (status failed) and raised again."""
    parent = _current.get()
    rp = _brand_root(root)
    try:
        t = Trace(rp, kind, inputs, parent) if rp is not None else None
    except Exception:  # noqa: BLE001
        t = None
    if t is None:
        yield NULL
        return
    token = _current.set(t)
    if parent is not None:
        parent.step("child run", {"trace": t.id, "kind": str(kind)})
    try:
        yield t
    except BaseException as e:
        name = type(e).__name__
        t.outcome("deferred" if name == "Deferred" else "failed", f"{name}: {e}")
        raise
    finally:
        _current.reset(token)
        t.save()


def _summarise(r):
    if isinstance(r, dict):
        keep = {k: r.get(k) for k in ("status", "ok", "result", "error", "connected", "state", "message", "why", "dry_run")
                if k in r}
        return keep or {"keys": sorted(map(str, r))[:20]}
    if isinstance(r, str):
        return r
    return None if r is None else str(r)


def traced(kind: str, root=None, inputs=None):
    """Decorator: trace each call. The brand folder is `root`, else the call's first argument (or root=...).
    `inputs(*args, **kw)` picks what to record about the call."""
    def deco(fn):
        @functools.wraps(fn)
        def wrapper(*a, **k):
            r0 = root if root is not None else (k.get("root") if "root" in k else (a[0] if a else None))
            try:
                ins = inputs(*a, **k) if callable(inputs) else (inputs or {})
            except Exception:  # noqa: BLE001
                ins = {}
            with run(r0, kind, ins) as t:
                r = fn(*a, **k)
                s = _summarise(r)
                st = None
                if isinstance(r, dict):
                    st = "failed" if (r.get("status") == "failed" or r.get("ok") is False or r.get("connected") is False) else None
                    if r.get("dry_run") is not None:
                        t.set(dry_run=bool(r.get("dry_run")))
                if not (r is None and isinstance(t, Trace) and t.rec["status"] != "running"):   # the body set it already
                    t.outcome(st or "done", s)
                return r
        return wrapper
    return deco


def wrap_handler(fn, root, kind: str, inputs: dict | None = None):
    """An always-on handler, traced: the reply it gives the owner is the outcome. A watch (watch:approvals every 5
    minutes, watch:email) that found nothing and said nothing keeps no trace, so the list stays readable."""
    def h(*a, **k):
        with run(root, "tick:" + str(kind), inputs) as t:
            msg = fn(*a, **k)
            text = msg if isinstance(msg, str) else ("" if msg is None else str(msg))
            quiet = text.strip() in ("", "SILENT")
            t.outcome("done", "silent (nothing for the owner)" if quiet else text)
            if quiet and str(kind).startswith("watch:") and isinstance(t, Trace) and not t.rec["steps"]:
                t.discard = True
            return msg
    return h


def note_call(cwd, fn: str, tool: str, args, r: dict) -> None:
    """A headless Claude call (core/act/mcp_runner.py): a tool step on the running trace, or its own trace."""
    try:
        r = r if isinstance(r, dict) else {}
        res = {k: r.get(k) for k in ("ok", "error", "seconds", "tries", "refused_tools") if r.get(k) is not None}
        if "results" in r:
            res["results"] = len(r.get("results") or [])
        cost = r.get("cost_usd")
        t = _current.get()
        if t is not None:
            t.tool(f"claude -p: {tool}", args, res, ok=bool(r.get("ok")), seconds=r.get("seconds"), cost_usd=cost)
            return
        rp = _brand_root(cwd) if cwd else None
        if rp is None or not ((rp / "warehouse.duckdb").exists() or (rp / "brand_brain.json").exists()):
            return
        with run(rp, "claude_call", {"via": fn, "tool": tool}) as t2:
            t2.tool(f"claude -p: {tool}", args, res, ok=bool(r.get("ok")), seconds=r.get("seconds"), cost_usd=cost)
            t2.outcome("done" if r.get("ok") else "failed", r.get("error") or "ok")
    except Exception:  # noqa: BLE001
        pass


# ------------------------------------------------------------------ one meter
METER_KINDS = ("model", "tool", "memory")
METER_LOG = "meter.jsonl"      # memory calls made outside any run (one line each; a trace per call would bury the list)
_meter_stack: contextvars.ContextVar = contextvars.ContextVar("aib_meter", default=())


def _iso_ms() -> str:
    return datetime.now().isoformat(timespec="milliseconds")


def _num(v):
    try:
        return None if v is None or isinstance(v, bool) else float(v)
    except (TypeError, ValueError):
        return None


def _metered_root(root) -> Path | None:
    """A brand folder (it has a warehouse or a brand brain); anything else keeps no record."""
    rp = _brand_root(root) if root is not None else None
    if rp is None or not ((rp / "warehouse.duckdb").exists() or (rp / "brand_brain.json").exists()):
        return None
    return rp


def _result_summary(r):
    if isinstance(r, str):
        return {"chars": len(r)}
    if isinstance(r, dict):
        return _summarise(r)
    if isinstance(r, (list, tuple)):
        return {"items": len(r)}
    return None if r is None else str(r)[:120]


class meter:
    """One meter for every model call (Claude), tool call (Meta MCP, Sheets, Metabase, scripts) and memory call.

        with trace.meter("model", "claude -p: ads_get_ad_entities", root=brand, model="claude-sonnet-5-5") as m:
            r = call()
            m.set(usd=r["cost_usd"], ok=r["ok"], error=r["error"], tokens_in=..., tokens_out=...)
            m.sub_call("ads_get_ad_entities", ok=True)        # a tool the session ran, when its stream shows it

        @trace.meter("memory", "working_memory")             # the brand folder is the call's first argument (or root=)
        def working_memory(root, ...): ...

    Each call records start, end, duration_ms, model, tokens_in and tokens_out where known, usd (only a real figure,
    such as Claude's own total_cost_usd; else null, never an estimate), ok and the error text. It goes onto the running
    trace; with none running, a model or tool call gets its own trace (`standalone_kind`, default "<kind>_call") and a
    memory call one line in outputs/traces/meter.jsonl. A memory call inside another memory call is counted once (the
    outer one). The meter never raises and never swallows the block's own exception."""

    def __init__(self, kind: str, name: str, root=None, standalone_kind: str | None = None, **meta):
        self.kind = kind if kind in METER_KINDS else "tool"
        self.name = str(name)
        self.root = root
        self.standalone_kind = standalone_kind
        self.meta = meta
        self.fields: dict = {}
        self.sub: list = []
        self._es = None
        self._tok = None
        self._nested = False
        self._t0 = time.monotonic()
        self._start = _iso_ms()

    # what the block learned
    def set(self, **kw) -> "meter":
        try:
            self.fields.update(kw)
        except Exception:  # noqa: BLE001
            pass
        return self

    def sub_call(self, name: str, ok=None, **kw) -> "meter":
        try:
            if len(self.sub) < 60:
                self.sub.append({"name": str(name), "ok": ok, **kw})
        except Exception:  # noqa: BLE001
            pass
        return self

    # the decorator form
    def __call__(self, fn):
        kind, name, root, sk, meta = self.kind, self.name, self.root, self.standalone_kind, dict(self.meta)

        @functools.wraps(fn)
        def wrapper(*a, **k):
            r0 = root if root is not None else (k.get("root") if "root" in k else (a[0] if a else None))
            with meter(kind, name, root=r0, standalone_kind=sk, **meta) as m:
                r = fn(*a, **k)
                m.set(result=_result_summary(r))
                return r
        return wrapper

    def __enter__(self) -> "meter":
        try:
            self._t0, self._start = time.monotonic(), _iso_ms()
            stack = _meter_stack.get()
            self._nested = self.kind == "memory" and "memory" in stack
            self._tok = _meter_stack.set(stack + (self.kind,))
            if _current.get() is None and self.kind in ("model", "tool"):
                rp = _metered_root(self.root)
                if rp is not None:
                    es = contextlib.ExitStack()
                    es.enter_context(run(rp, self.standalone_kind or f"{self.kind}_call",
                                         {"via": "meter", "kind": self.kind, "name": self.name,
                                          **{k: v for k, v in self.meta.items() if k in ("tool", "via", "model")}}))
                    self._es = es
        except Exception:  # noqa: BLE001
            pass
        return self

    def entry(self, exc=None) -> dict:
        f, m = self.fields, self.meta
        ms = round((time.monotonic() - self._t0) * 1000, 1)
        ok = f.get("ok")
        ok = False if exc is not None else (True if ok is None else bool(ok))
        err = f.get("error") or (f"{type(exc).__name__}: {exc}" if exc is not None else None)
        usd = _num(f.get("usd"))
        e = {"type": "memory" if self.kind == "memory" else "tool", "meter": self.kind, "name": self.name,
             "start": self._start, "end": _iso_ms(), "duration_ms": ms, "seconds": round(ms / 1000, 2),
             "model": f.get("model", m.get("model")), "tokens_in": _num(f.get("tokens_in")),
             "tokens_out": _num(f.get("tokens_out")), "usd": usd, "cost_usd": usd, "ok": ok, "error": err,
             "timing": "measured"}
        for k, v in {**m, **f}.items():
            if k not in e and k not in ("ok", "error", "usd", "model", "tokens_in", "tokens_out") and v is not None:
                e[k] = v
        if self.sub:
            e["sub"] = self.sub
        return e

    def __exit__(self, et, ev, tb):
        try:
            if not self._nested:
                e = self.entry(ev if et is not None else None)
                t = _current.get()
                if t is not None:
                    e["at"] = self._start[:19]
                    e["t"] = round(self._t0 - t._t0, 2)  # noqa: SLF001
                    t._add(e)  # noqa: SLF001
                    if e["usd"]:
                        t.cost(e["usd"])
                    if self._es is not None:
                        t.outcome("done" if e["ok"] else "failed", e["error"] or "ok")
                elif self.kind == "memory":
                    rp = _metered_root(self.root)
                    if rp is not None and (rp / "outputs").is_dir():
                        d = rp / DIR
                        d.mkdir(parents=True, exist_ok=True)
                        with (d / METER_LOG).open("a", encoding="utf-8") as fh:
                            fh.write(json.dumps(redact({**e, "brand": rp.name}), ensure_ascii=False, default=str) + "\n")
        except Exception:  # noqa: BLE001
            pass
        finally:
            try:
                if self._tok is not None:
                    _meter_stack.reset(self._tok)
            except Exception:  # noqa: BLE001
                pass
            try:
                if self._es is not None:
                    self._es.__exit__(None, None, None)   # the failure is already recorded; the exception goes on as is
            except Exception:  # noqa: BLE001
                pass
        return False


def usage_tokens(usage) -> tuple:
    """(tokens_in, tokens_out) from Claude's usage block; cache reads and writes count as input. None when not shown."""
    if not isinstance(usage, dict):
        return None, None
    ins = [usage.get(k) for k in ("input_tokens", "cache_creation_input_tokens", "cache_read_input_tokens")]
    tin = sum(float(x) for x in ins if isinstance(x, (int, float))) if any(isinstance(x, (int, float)) for x in ins) else None
    out = usage.get("output_tokens")
    return tin, (float(out) if isinstance(out, (int, float)) else None)


# ------------------------------------------------------------------ the budget gate
def _knob(root, key: str, default):
    try:
        from core.engine.tuning import Tuning  # noqa: PLC0415
        v = Tuning(root).get(key, default)
        return default if v is None else v
    except Exception:  # noqa: BLE001
        return default


def spend_on(root, day: str | None = None) -> float:
    """Metered dollars on that day (default today): every saved run's cost, plus the runs still open in this one."""
    day = day or datetime.now().strftime("%Y-%m-%d")
    tot = 0.0
    try:
        for r in _index(Path(root)):
            if str(r.get("started", "")).startswith(day):
                tot += float(r.get("cost_usd") or 0)
        t = _current.get()
        while t is not None:
            if t.rec["started"].startswith(day) and Path(t.root).resolve() == Path(root).resolve():
                tot += float(t.rec.get("cost_usd") or 0)
            t = t._parent  # noqa: SLF001
    except Exception:  # noqa: BLE001
        pass
    return round(tot, 6)


def _run_spend() -> tuple[float, str | None]:
    """This run's dollars so far: the open runs in this chain, plus children of theirs already saved."""
    t = _current.get()
    if t is None:
        return 0.0, None
    chain, x = [], t
    while x is not None:
        chain.append(x)
        x = x._parent  # noqa: SLF001
    ids = {c.id for c in chain}
    tot = sum(float(c.rec.get("cost_usd") or 0) for c in chain)
    try:
        tot += sum(float(r.get("cost_usd") or 0) for r in _index(chain[-1].root) if r.get("parent") in ids)
    except Exception:  # noqa: BLE001
        pass
    return round(tot, 6), chain[-1].id


def budget(root) -> dict:
    """The brand's Claude spend caps (act.budget_usd_day, act.budget_usd_run) against what the meter recorded."""
    day_cap = _num(_knob(root, "act.budget_usd_day", 5.0))
    run_cap = _num(_knob(root, "act.budget_usd_run", 1.0))
    spent = spend_on(root)
    run_spent, run_id = _run_spend()
    out = {"day": datetime.now().strftime("%Y-%m-%d"), "day_cap_usd": day_cap, "run_cap_usd": run_cap,
           "spent_today_usd": round(spent, 4), "spent_this_run_usd": round(run_spent, 4), "run": run_id,
           "basis": "Claude's own total_cost_usd per call, summed from the traces (on a subscription it is the notional price)"}
    why = None
    if day_cap is not None and spent >= day_cap:
        why = (f"today's metered Claude spend is ${spent:.2f}, at or over the daily cap of ${day_cap:.2f} "
               "(act.budget_usd_day)")
    elif run_cap is not None and run_id and run_spent >= run_cap:
        why = f"this run's metered Claude spend is ${run_spent:.2f}, at or over the per-run cap of ${run_cap:.2f} (act.budget_usd_run)"
    out["over"] = bool(why)
    out["why"] = why
    return out


def budget_gate(root, what: str) -> dict | None:
    """Call before any Claude run. Under the caps: None. Over: nothing is called, a "waiting: budget" step goes on the
    running trace (or its own trace), and the caller gets {"error", "budget"} to show the owner."""
    try:
        b = budget(root)
    except Exception:  # noqa: BLE001  (a gate that cannot read the caps lets the call go: metering never stops a run)
        return None
    if not b["over"]:
        return None
    msg = (f"waiting: budget. {b['why'][0].upper()}{b['why'][1:]}, so {what} was not started. Raise the cap in the "
           "brand's tuning.yaml (act section) or wait for tomorrow.")
    try:
        detail = {k: b[k] for k in ("day_cap_usd", "run_cap_usd", "spent_today_usd", "spent_this_run_usd")} | {"what": what}
        t = _current.get()
        if t is not None:
            t.step("waiting: budget", detail, ok=False, waiting="budget")
        else:
            rp = _metered_root(root)
            if rp is not None:
                with run(rp, "budget_wait", {"what": what}) as t2:
                    t2.step("waiting: budget", detail, ok=False, waiting="budget")
                    t2.outcome("waiting", msg)
    except Exception:  # noqa: BLE001
        pass
    return {"error": msg, "budget": b, "waiting": "budget"}


# ------------------------------------------------------------------ one saved run, changed in place
def run_path(root, trace_id: str) -> Path | None:
    if not ID_RE.match(str(trace_id or "")):
        return None
    base = Path(root) / DIR
    m = re.match(r"^(\d{4})(\d{2})(\d{2})-", trace_id)
    cands = [base / f"{m.group(1)}-{m.group(2)}-{m.group(3)}" / f"{trace_id}.json"] if m else []
    cands += list(base.glob(f"*/{trace_id}.json"))
    for p in cands:
        try:
            if p.is_file() and base.resolve() in p.resolve().parents:
                return p
        except OSError:
            continue
    return None


def update_run(root, trace_id: str, fn) -> dict | None:
    """Load a saved run, let fn(rec) change it (checks, a review), write it back atomically. The steps never change."""
    p = run_path(root, trace_id)
    if p is None:
        return None
    try:
        with _update_lock:
            rec = json.loads(p.read_text(encoding="utf-8"))
            steps = rec.get("steps")
            fn(rec)
            rec["steps"] = steps
            tmp = p.with_suffix(f".{secrets.token_hex(3)}.tmp")
            tmp.write_text(json.dumps(rec, indent=1, ensure_ascii=False, default=str), encoding="utf-8")
            os.replace(tmp, p)
            return rec
    except (OSError, ValueError):
        return None


_update_lock = threading.Lock()


# ------------------------------------------------------------------ the daily run, step by step
class Laps:
    """A stopwatch for a run that writes its trace afterwards (the daily run): lap(name) keeps the phase's real start
    (wall clock, and offset on the running trace) and its duration in report["timing"][name]. Never raises."""

    def __init__(self, report: dict):
        self.report = report
        self._reset()

    def _reset(self):
        self._m, self._at, self._t = time.monotonic(), _now(), clock()

    def lap(self, name: str) -> None:
        try:
            now = time.monotonic()
            self.report.setdefault("timing", {})[str(name)] = {"at": self._at, "t": self._t,
                                                               "ms": round((now - self._m) * 1000, 1)}
            self._reset()
        except Exception:  # noqa: BLE001
            pass


def clock() -> float | None:
    """Seconds since the running trace started (its steps' `t`), or None outside a run."""
    t = _current.get()
    try:
        return round(time.monotonic() - t._t0, 2) if t is not None else None  # noqa: SLF001
    except Exception:  # noqa: BLE001
        return None


def _timed(report: dict, key: str) -> dict:
    """The phase's real time when the daily run measured it (report["timing"], core/act/refresh.py); otherwise the
    honest flag timing: "after the run" (the step was written when the run ended, so its time is not its own)."""
    tm = report.get("timing") if isinstance(report.get("timing"), dict) else {}
    x = tm.get(key)
    if isinstance(x, dict) and x.get("ms") is not None:
        out = {"timing": "measured", "duration_ms": x["ms"]}
        if x.get("at"):
            out["at"] = x["at"]
        if x.get("t") is not None:
            out["t"] = x["t"]
        return out
    return {"timing": "after the run"}


def _sec(x: dict):
    try:
        return round(float(x["duration_ms"]) / 1000, 2) if x.get("duration_ms") is not None else None
    except (TypeError, ValueError):
        return None


def _numbers(ev) -> dict:
    """The spend, ROAS and CPA numbers a ticket's evidence states (for the grounded-numbers run check)."""
    out = {}
    if isinstance(ev, dict):
        for k, v in ev.items():
            kl = str(k).lower()
            if isinstance(v, (int, float)) and not isinstance(v, bool) and (
                    kl in ("spend", "purchases", "window_days") or kl.startswith(("roas", "cpa"))):
                out[str(k)] = v
    return out


def from_daily(t, report: dict, tickets: list | None) -> None:
    """Fill a daily-run trace from what core.act.refresh.run reported and the tickets it checked. Phases the run timed
    (report["timing"], a Laps stopwatch) keep their real start and duration; the rest say timing: "after the run"."""
    try:
        s = report.get("steps") or {}
        t.set(dry_run=bool(report.get("dry_run")))
        if "sync" in s:
            x = _timed(report, "sync")
            t.tool("sync (core/connect/sync.py)", {"day": report.get("day")},
                   {"rows_loaded": s["sync"].get("loaded"), "error": s["sync"].get("error")}, ok=s["sync"].get("ok"),
                   seconds=_sec(x), **x)
        else:
            t.step("sync skipped", "this run used the data already here", timing="after the run")
        if "rules" in s:
            x = _timed(report, "rules")
            t.tool("decision-planner build_tickets.py", {"brand": report.get("brand")}, s["rules"].get("tail"),
                   ok=s["rules"].get("ok"), seconds=_sec(x), **x)
        for key, label in (("ladder", "setup and bid ladder"), ("route", "route each ticket"), ("write", "write the report")):
            x = _timed(report, key)
            if x["timing"] == "measured":
                t.step(label, None, **x)
        routed = {x.get("ticket_id"): x for x in report.get("tickets") or []}
        for tk in tickets or []:
            tid = tk.get("ticket_id")
            r = routed.get(tid) or {}
            t.proposal(ticket_id=tid, action=tk.get("action"), entity=tk.get("entity_name"), route=r.get("route") or r.get("status"),
                       why=tk.get("why"), rule_source=tk.get("rule") or tk.get("decision_rule"),
                       card=(r.get("card") or {}).get("channel"), card_sent=(r.get("card") or {}).get("sent"),
                       deploy=(r.get("deploy") or {}).get("why"), level=tk.get("level"), entity_id=tk.get("entity_id"),
                       numbers=_numbers(tk.get("evidence")) or None, timing="after the run", phase="route")
            for c in (tk.get("validator") or {}).get("checks") or []:
                t.rule(c.get("rule"), None if c.get("status") == "SKIP" else c.get("status") == "PASS", c.get("reason") or "",
                       status=c.get("status"), ticket=tid, timing="after the run", phase="route")
        for key, label in (("placements", "placement review"), ("structure", "structure and creative diversity"),
                           ("early_read", "early read on launches"), ("reconcile_due", "reconcile due")):
            if key in s:
                v = s[key]
                t.step(label, {"items": len(v)} if isinstance(v, list) else {k: v[k] for k in list(v)[:8]} if isinstance(v, dict) else v,
                       **_timed(report, key))
        for key in ("goal", "learning", "blindspots", "rankings"):
            if report.get(key):
                t.step(key, report[key], **_timed(report, key))
        for key, lap in (("tracked_drivers_error", "goal"), ("learning_error", "learning"), ("blindspots_error", "blindspots"),
                         ("rankings_error", "rankings")):
            if report.get(key):
                t.step(key.replace("_", " "), report[key], ok=False, **_timed(report, lap))
        ask = [x for x in routed.values() if x.get("route") in ("ask_owner", "view_only")]
        blocked = [x for x in routed.values() if x.get("status") == "blocked"]
        mail = report.get("approval_email") or {}
        broken = [k for k, v in s.items() if isinstance(v, dict) and v.get("ok") is False]
        t.outcome("failed" if broken else "done",
                  f"{len(routed)} tickets: {len(ask)} wait for the owner, {len(blocked)} blocked by a rule"
                  + (" (dry run: nothing sent to Meta)" if report.get("dry_run") else ""),
                  broken=broken, control_mode=(report.get("autonomy") or {}).get("control_mode"),
                  approval_email_sent=mail.get("sent") if mail else None)
    except Exception as e:  # noqa: BLE001
        t.step("trace could not read the report", str(e), ok=False)


# ------------------------------------------------------------------ reading
def _index(root: Path) -> list[dict]:
    p = Path(root) / DIR / INDEX
    out = []
    if p.exists():
        for line in p.read_text(encoding="utf-8", errors="replace").splitlines():
            try:
                out.append(json.loads(line))
            except ValueError:
                continue
    return out


def list_runs(root, kind=None, status=None, day=None, q=None, offset=0, limit=50) -> dict:
    rows = _index(Path(root))
    rows.sort(key=lambda r: (str(r.get("started")), str(r.get("id"))), reverse=True)
    kinds: dict = {}
    for r in rows:
        kinds[r.get("kind")] = kinds.get(r.get("kind"), 0) + 1
    if kind:
        ks = set(str(kind).split(","))
        rows = [r for r in rows if r.get("kind") in ks or str(r.get("kind", "")).split(":")[0] in ks]
    if status:
        rows = [r for r in rows if r.get("status") == status]
    if day:
        rows = [r for r in rows if str(r.get("started", "")).startswith(str(day))]
    if q:
        ql = str(q).lower()
        rows = [r for r in rows if ql in json.dumps(r, ensure_ascii=False).lower()]
    try:
        off, n = max(0, int(offset or 0)), max(1, min(500, int(limit or 50)))
    except (TypeError, ValueError):
        off, n = 0, 50
    cost = round(sum(float(r.get("cost_usd") or 0) for r in rows), 4)
    return {"brand": Path(root).name, "total": len(rows), "offset": off, "limit": n, "items": rows[off:off + n],
            "kinds": kinds, "cost_usd": cost}


def get_run(root, trace_id: str) -> dict | None:
    p = run_path(root, trace_id)
    if p is None:
        return None
    try:
        rec = json.loads(p.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None
    rec["children"] = [r["id"] for r in _index(Path(root)) if r.get("parent") == trace_id]
    return rec


# ------------------------------------------------------------------ the agent reads its own traces
def main(argv=None) -> int:
    """python -m core.trace query <brand> [--failed] [--slow] [--since D] [--cost]: a short text answer from the traces.
    <brand> is a folder under clients/ or a path; --since is a number of days (default 2) or a date (YYYY-MM-DD)."""
    import argparse  # noqa: PLC0415
    import sys  # noqa: PLC0415
    ap = argparse.ArgumentParser(prog="python -m core.trace", description="Read the agent's own traces.")
    sub = ap.add_subparsers(dest="cmd", required=True)
    q = sub.add_parser("query", help="what failed, what was slow, what it cost")
    q.add_argument("brand")
    q.add_argument("--failed", action="store_true", help="runs and steps that failed, and failed run checks")
    q.add_argument("--slow", action="store_true", help="the slowest steps")
    q.add_argument("--cost", action="store_true", help="spend by day, model and tool, against the caps")
    q.add_argument("--since", default="2", help="days back (a number) or a date YYYY-MM-DD")
    a = ap.parse_args(argv)
    from core import observe  # noqa: PLC0415
    root = Path(a.brand)
    if not root.is_dir():
        root = Path(__file__).resolve().parents[1] / "clients" / a.brand
    if not root.is_dir():
        print(f"no brand folder {a.brand}", file=sys.stderr)
        return 2
    try:
        sys.stdout.reconfigure(encoding="utf-8")
    except Exception:  # noqa: BLE001
        pass
    print(observe.query_text(root, failed=a.failed, slow=a.slow, cost=a.cost, since=a.since))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
