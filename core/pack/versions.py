"""Versioned agent packs for a brand: stage a new version, replay it on the brand's last tasks, promote or roll back.

    python -m core.pack versions  <brand>                                   what is installed, active, staged, and the history
    python -m core.pack upgrade   <agent> --stage --version 1.0.1 [--from DIR] [--note "..."]
                                                                            copy a pack into pack_versions/<agent>/1.0.1/
    python -m core.pack stage     <brand> 1.0.1                             mark it staged for this brand (nothing changes yet)
    python -m core.pack replay-eval <brand> [--version 1.0.1] [--last-n 10] shadow-replay the staged version and the active
                                                                            one on the same tasks; write a diff scorecard
    python -m core.pack promote   <brand> 1.0.1 --why "..." [--force]      make it active (needs a passing scorecard)
    python -m core.pack rollback  <brand> --why "..."                       back to the version before, in well under a second

What a version is: a full copy of the agent pack folder (rules, tuning, sim_rules, skills and their scripts, cards,
templates) with a manifest of SHA-256 hashes. The engine (core/) is shared. A brand runs one version, named in its
workspace.yaml as `pack_version`; no pin means the working copy in agents/<agent>/. Promote and roll back only rewrite
that pointer, so the brand's warehouse, memory, ledger, keys and outputs are never touched.

How a run picks its version: `core/__init__.py` calls `pick_from_argv()` before anything else is imported. When a
command names a brand (clients/<brand> or a bare brand id) whose workspace pins a version that is installed, it sets
AIB_AGENT_DIR, so every module reads that version's files. Replays run each version in its own process the same way.

The replay ("the brand's last N tasks"): each task is a decision day. Real ones come from the decision ledger (days the
agent proposed tickets); older replayed days fill up to N, one a week, ending one horizon before the data so their
outcomes are known. On each day both versions decide with their own sim_rules and tuning (plus the brand's own
overrides) which campaigns to pause; each call is then scored on what really happened over the next `horizon` days,
counted the way the brand's goal counts freed money, and in the goal's own points. The scorecard also runs the pack
contracts, the brand-settings compatibility check and the golden suite on each version.
"""

from __future__ import annotations

import json
import os
import shutil
import subprocess
import sys
import time
from datetime import date, datetime, timedelta
from pathlib import Path

import yaml

REPO = Path(__file__).resolve().parents[2]
PV = REPO / "pack_versions"
CLIENTS = REPO / "clients"
SKIP = {"__pycache__", ".pytest_cache"}
DEFAULT_AGENT = "d2c-meta-media-buyer"
HORIZON = 14
GATE_POINTS = 0.5          # the staged version may not lose more goal points than this on the replayed tasks


# ------------------------------------------------------------------ where things are

def agent_of(brand_root: Path) -> str:
    p = Path(brand_root) / "workspace.yaml"
    return ((yaml.safe_load(p.read_text(encoding="utf-8")) or {}).get("agent") if p.exists() else None) or DEFAULT_AGENT


def vdir(agent: str, version: str) -> Path:
    return PV / agent / version


def dev_dir(agent: str) -> Path:
    return REPO / "agents" / agent


def _ws(brand_root: Path) -> dict:
    p = Path(brand_root) / "workspace.yaml"
    return (yaml.safe_load(p.read_text(encoding="utf-8")) or {}) if p.exists() else {}


def _ws_write(brand_root: Path, doc: dict) -> None:
    """Atomic: written beside, then swapped in, so a crash never leaves a half-written pointer."""
    p = Path(brand_root) / "workspace.yaml"
    tmp = p.with_suffix(".yaml.tmp")
    tmp.write_text(yaml.safe_dump(doc, sort_keys=False, allow_unicode=True), encoding="utf-8")
    os.replace(tmp, p)


def _rel(p: Path) -> str:
    try:
        return str(Path(p).relative_to(REPO))
    except ValueError:
        return str(p)


def active(brand_root: Path) -> str | None:
    return _ws(brand_root).get("pack_version")


def resolve(brand_root: Path) -> Path:
    """The agent folder this brand runs: its pinned version if installed, else the working copy."""
    agent = agent_of(brand_root)
    v = active(brand_root)
    if v and (vdir(agent, v) / "agent.yaml").exists():
        return vdir(agent, v)
    if v:
        print(f"[pack] {Path(brand_root).name} pins version {v}, which is not installed; using agents/{agent}",
              file=sys.stderr)
    return dev_dir(agent)


def _brand_in(argv: list[str]) -> Path | None:
    for a in argv[1:]:
        if not a or a.startswith("-"):
            continue
        p = Path(a)
        for cand in (p, REPO / p, CLIENTS / a):
            try:
                if (cand / "workspace.yaml").is_file():
                    return cand.resolve()
            except OSError:
                continue
    return None


def pick_from_argv(argv: list[str] | None = None) -> None:
    """Called first thing by core/__init__.py: a command that names a pinned brand runs that brand's version."""
    if os.environ.get("AIB_AGENT_DIR"):
        return
    b = _brand_in(sys.argv if argv is None else argv)
    if b is not None and active(b):
        os.environ["AIB_AGENT_DIR"] = str(resolve(b))


# ------------------------------------------------------------------ install and stage

def _manifest(d: Path) -> dict:
    from core.pack.manifest import file_hash  # noqa: PLC0415
    import hashlib  # noqa: PLC0415
    files = {p.relative_to(d).as_posix(): file_hash(p) for p in sorted(d.rglob("*"))
             if p.is_file() and not (set(p.relative_to(d).parts) & SKIP) and p.name not in ("manifest.json", "stage.json")}
    sha = hashlib.sha256("".join(f"{k}\t{v}\n" for k, v in files.items()).encode()).hexdigest()
    return {"files": files, "file_count": len(files), "pack_sha256": sha}


def install(agent: str, version: str, src: Path | None = None, by: str = "owner", note: str = "") -> dict:
    """Copy a pack folder into pack_versions/<agent>/<version>/ with its manifest. Refuses to overwrite a version."""
    from core.pack.manifest import SEMVER  # noqa: PLC0415
    if not SEMVER.match(version):
        raise ValueError(f"{version!r} is not a version like 1.0.1")
    src = Path(src) if src else dev_dir(agent)
    if not (src / "agent.yaml").exists():
        raise ValueError(f"{src} has no agent.yaml")
    dst = vdir(agent, version)
    if dst.exists():
        raise ValueError(f"{agent} {version} is already installed; versions are never overwritten")
    dst.parent.mkdir(parents=True, exist_ok=True)
    tmp = dst.with_name(f".{version}.tmp")
    if tmp.exists():
        shutil.rmtree(tmp)
    shutil.copytree(src, tmp, ignore=shutil.ignore_patterns(*SKIP, "manifest.json"))
    ay = tmp / "agent.yaml"
    doc = yaml.safe_load(ay.read_text(encoding="utf-8"))
    doc["version"] = version
    ay.write_text(yaml.safe_dump(doc, sort_keys=False, allow_unicode=True), encoding="utf-8")
    m = _manifest(tmp)
    (tmp / "manifest.json").write_text(json.dumps({"schema": "aib.pack.version/1", "agent": agent, "version": version,
                                                   **m}, indent=1) + "\n", encoding="utf-8")
    info = {"agent": agent, "version": version, "from": str(src), "by": by, "note": note,
            "at": datetime.now().isoformat(timespec="seconds"), "pack_sha256": m["pack_sha256"], "files": m["file_count"]}
    (tmp / "stage.json").write_text(json.dumps(info, indent=1) + "\n", encoding="utf-8")
    os.replace(tmp, dst)
    return info


def installed(agent: str) -> list[dict]:
    d = PV / agent
    out = []
    for v in sorted((x for x in d.iterdir() if x.is_dir() and not x.name.startswith(".")), key=_vkey) if d.exists() else []:
        s = v / "stage.json"
        out.append(json.loads(s.read_text(encoding="utf-8")) if s.exists() else {"version": v.name})
    return out


def _vkey(p) -> tuple:
    name = p.name if isinstance(p, Path) else str(p)
    try:
        return tuple(int(x) for x in name.split("-")[0].split("."))
    except ValueError:
        return (0,)


def verify(agent: str, version: str) -> list[str]:
    """Files changed since the version was installed (a version is read-only once installed)."""
    d = vdir(agent, version)
    m = json.loads((d / "manifest.json").read_text(encoding="utf-8"))
    now = _manifest(d)["files"]
    return sorted(k for k in set(m["files"]) | set(now) if m["files"].get(k) != now.get(k))


def stage(brand_root: Path, version: str, by: str = "owner") -> dict:
    agent = agent_of(brand_root)
    if not (vdir(agent, version) / "agent.yaml").exists():
        raise ValueError(f"{agent} {version} is not installed (python -m core.pack upgrade {agent} --stage --version {version})")
    doc = _ws(brand_root)
    doc["pack_staged"] = version
    _ws_write(brand_root, doc)
    _ledger(brand_root, by, {"kind": "version_staged", "version": version, "active": doc.get("pack_version")})
    return status(brand_root)


def status(brand_root: Path) -> dict:
    agent = agent_of(brand_root)
    doc = _ws(brand_root)
    vs = installed(agent)
    last = Path(brand_root) / "outputs" / "versions"
    cards = {p.stem.removeprefix("replay_"): json.loads(p.read_text(encoding="utf-8"))
             for p in sorted(last.glob("replay_*.json"))} if last.exists() else {}
    dev = yaml.safe_load((dev_dir(agent) / "agent.yaml").read_text(encoding="utf-8")).get("version")
    return {"agent": agent, "active": doc.get("pack_version"), "staged": doc.get("pack_staged"),
            "working_copy_version": dev, "runs_from": _rel(resolve(brand_root)),
            "installed": vs, "history": doc.get("pack_history", []),
            "scorecards": {k: {"verdict": v.get("verdict"), "ran_at": v.get("ran_at"), "summary": v.get("summary")}
                           for k, v in cards.items()}}


# ------------------------------------------------------------------ the replay

def tasks(sim, last_n: int, horizon: int, ledger_days: list[str]) -> list[dict]:
    """Decision days: the agent's own (from the ledger) first, then one a week back from a horizon before the end."""
    p = sim.panel
    end = len(p.dates) - 1
    out, seen = [], set()
    for d in sorted(set(ledger_days), reverse=True):
        t = p.idx(d)
        if str(p.dates[t].date()) == d and t not in seen:
            out.append({"day": d, "t": t, "kind": "real task"})
            seen.add(t)
        if len(out) >= last_n:
            break
    t = end - horizon
    while len(out) < last_n and t > 120:
        if t not in seen:
            out.append({"day": str(p.dates[t].date()), "t": t, "kind": "replayed day"})
            seen.add(t)
        t -= 7
    return sorted(out, key=lambda x: x["t"], reverse=True)


def worker(brand_root: Path, last_n: int = 10, horizon: int = HORIZON) -> dict:
    """Runs inside the version's own process (AIB_AGENT_DIR set): what this version decides on each task day."""
    import numpy as np  # noqa: PLC0415

    from core.engine.workspace import AGENT_DIR  # noqa: PLC0415
    from core.pack.contracts import check_agent, check_tuning  # noqa: PLC0415
    from core.sim import goals  # noqa: PLC0415
    from core.sim.engine import first_fire  # noqa: PLC0415
    from core.sim.run import Sim  # noqa: PLC0415
    root = Path(brand_root).resolve()
    out = {"agent_dir": str(AGENT_DIR), "version": yaml.safe_load((AGENT_DIR / "agent.yaml").read_text(encoding="utf-8")).get("version"),
           "contracts": check_agent(AGENT_DIR) + check_tuning(AGENT_DIR)}
    try:
        from core.engine.tuning import Tuning  # noqa: PLC0415
        out["brand_settings"] = Tuning(root, AGENT_DIR).problems()
    except Exception as e:  # noqa: BLE001
        out["brand_settings"] = [f"the brand's tuning.yaml does not load on this version: {e}"]
    sim = Sim(root)
    goal = goals.load(root)
    sp = goals.Space(sim)
    kn = goals._current(sim)          # this version's knobs plus the brand's own
    out["knobs"] = kn
    ctx, p = sp.ctx, sim.panel
    end = len(p.dates) - 1
    cond_bb = ctx.below_bar(**kn["below_bar"])
    cond_np = ctx.no_purchase(**kn["no_purchase"])
    days = _ledger_days(root)
    res = []
    for tk in tasks(sim, last_n, horizon, days):
        t = tk["t"]
        b = min(t + horizon, end)
        fire = np.where(first_fire(cond_bb | cond_np, t, t) >= 0, t, -1)
        e = sp.effects(fire, b)
        scored = t + horizon <= end
        o = goals.outcome(sp.base(t + 1, b), *sp.total(e, kn["freed_budget"]), sp.be) if b > t else None
        calls = []
        for c in np.where(fire >= 0)[0]:
            gp_after = float(e["V"][c]) / sp.be - float(e["S"][c])
            rule = "no_purchase" if cond_np[c, t] else "below_bar"
            calls.append({"campaign": p.names[c], "id": str(p.ids[c]), "rule": rule,
                          "why": ctx.why(rule, kn[rule], c, t),
                          "spend_after": round(float(e["S"][c])), "revenue_after": round(float(e["V"][c])),
                          "gp_after": round(gp_after),
                          "call": None if not scored else ("right" if gp_after < 0 else "wrong")})
        res.append({**tk, "scored": scored, "pauses": calls,
                    "goal_points": None if o is None else round(goals.score(goal, o, sp.be), 2),
                    "revenue_change": None if o is None else round(o["change"]["revenue"]),
                    "gp_change": None if o is None else round(o["change"]["gross_profit"])})
    out["tasks"] = res
    out["goal"] = {"label": goal["label"], "weights": goal["weights"], "freed_budget": kn["freed_budget"]}
    try:
        from core.eval import golden  # noqa: PLC0415
        out["golden"] = golden.run(root)
    except Exception as e:  # noqa: BLE001
        out["golden"] = {"error": str(e)[:300]}
    return out


def _ledger_days(root: Path) -> list[str]:
    from core.memory.warehouse import connect  # noqa: PLC0415
    try:
        con = connect(Path(root) / "warehouse.duckdb", read_only=True)
    except Exception:  # noqa: BLE001
        return []
    try:
        rows = con.execute("SELECT DISTINCT CAST(CAST(created_at AS TIMESTAMP) AS DATE) FROM decision_ledger "
                           "WHERE event_type = 'proposed'").fetchall()
        return [str(r[0]) for r in rows]
    except Exception:  # noqa: BLE001
        return []
    finally:
        con.close()


def _run_worker(brand_root: Path, agent_dir: Path, last_n: int, horizon: int) -> dict:
    env = {**os.environ, "AIB_AGENT_DIR": str(agent_dir), "PYTHONIOENCODING": "utf-8"}
    code = ("import json,sys; from core.pack.versions import worker; "
            f"print('@@'+json.dumps(worker(sys.argv[1], {int(last_n)}, {int(horizon)}), default=str))")
    r = subprocess.run([sys.executable, "-c", code, str(brand_root)], cwd=REPO, env=env, capture_output=True,
                       text=True, encoding="utf-8", timeout=1800)
    line = next((x for x in r.stdout.splitlines() if x.startswith("@@")), None)
    if r.returncode or line is None:
        raise RuntimeError(f"replay of {agent_dir.name} failed: {(r.stderr or r.stdout)[-800:]}")
    return json.loads(line[2:])


def _sum(w: dict) -> dict:
    sc = [t for t in w["tasks"] if t["scored"]]
    calls = [c for t in sc for c in t["pauses"]]
    g = w.get("golden") or {}
    return {"tasks": len(w["tasks"]), "scored": len(sc), "pauses": sum(len(t["pauses"]) for t in w["tasks"]),
            "right": sum(c["call"] == "right" for c in calls), "wrong": sum(c["call"] == "wrong" for c in calls),
            "goal_points": round(sum(t["goal_points"] or 0 for t in sc), 2),
            "revenue_change": round(sum(t["revenue_change"] or 0 for t in sc)),
            "gp_change": round(sum(t["gp_change"] or 0 for t in sc)),
            "golden_passed": g.get("passed"), "golden_total": g.get("total"),
            "golden_must_fail": g.get("must_pass_failed", []),
            "contract_errors": len(w["contracts"]), "brand_setting_errors": len(w["brand_settings"])}


def replay(brand_root: Path, version: str | None = None, last_n: int = 10, horizon: int = HORIZON) -> dict:
    """Shadow-replay the staged version and the active one on the same tasks; write the diff scorecard."""
    brand_root = Path(brand_root).resolve()
    agent = agent_of(brand_root)
    doc = _ws(brand_root)
    version = version or doc.get("pack_staged")
    if not version:
        raise ValueError("no version given and none staged for this brand")
    cand_dir = vdir(agent, version)
    if not (cand_dir / "agent.yaml").exists():
        raise ValueError(f"{agent} {version} is not installed")
    base_dir = resolve(brand_root)
    base_name = doc.get("pack_version") or f"working copy ({yaml.safe_load((base_dir / 'agent.yaml').read_text(encoding='utf-8')).get('version')})"
    t0 = time.perf_counter()
    A = _run_worker(brand_root, base_dir, last_n, horizon)
    B = _run_worker(brand_root, cand_dir, last_n, horizon)
    sa, sb = _sum(A), _sum(B)
    diff = []
    for ta, tb in zip(A["tasks"], B["tasks"]):
        pa, pb = {c["campaign"] for c in ta["pauses"]}, {c["campaign"] for c in tb["pauses"]}
        diff.append({"day": ta["day"], "kind": ta["kind"], "scored": ta["scored"],
                     "only_active": sorted(pa - pb), "only_staged": sorted(pb - pa), "both": sorted(pa & pb),
                     "points_active": ta["goal_points"], "points_staged": tb["goal_points"]})
    knob_diff = {k: {"active": A["knobs"][k], "staged": B["knobs"][k]} for k in A["knobs"] if A["knobs"][k] != B["knobs"][k]}
    blocks = []
    if sb["contract_errors"]:
        blocks.append(f"{sb['contract_errors']} pack contract error(s): " + "; ".join(B["contracts"][:3]))
    if sb["brand_setting_errors"]:
        blocks.append("the brand's own settings do not fit this version: " + "; ".join(B["brand_settings"][:3]))
    if sb["golden_must_fail"]:
        blocks.append(f"must-pass golden cases failed: {', '.join(sb['golden_must_fail'][:5])}")
    if sb["goal_points"] < sa["goal_points"] - GATE_POINTS:
        blocks.append(f"loses {sa['goal_points'] - sb['goal_points']:.2f} goal points on the replayed tasks")
    if (sb["golden_passed"] or 0) < (sa["golden_passed"] or 0):
        blocks.append(f"passes fewer golden cases ({sb['golden_passed']} vs {sa['golden_passed']})")
    better = sb["goal_points"] > sa["goal_points"] + 1e-9 or (sb["golden_passed"] or 0) > (sa["golden_passed"] or 0)
    verdict = "hold" if blocks else ("promote" if better else "same")
    card = {"brand": brand_root.name, "agent": agent, "active": base_name, "staged": version, "last_n": last_n,
            "horizon_days": horizon, "goal": B["goal"], "active_summary": sa, "staged_summary": sb, "tasks": diff,
            "knob_changes": knob_diff, "blocks": blocks, "verdict": verdict,
            "summary": _say(verdict, sa, sb, version, base_name, blocks),
            "seconds": round(time.perf_counter() - t0, 1), "ran_at": datetime.now().isoformat(timespec="seconds"),
            "detail": {"active": A, "staged": B}}
    d = brand_root / "outputs" / "versions"
    d.mkdir(parents=True, exist_ok=True)
    (d / f"replay_{version}.json").write_text(json.dumps(card, indent=1, default=str, ensure_ascii=False), encoding="utf-8")
    (d / f"replay_{version}.md").write_text(scorecard_md(card), encoding="utf-8")
    _ledger(brand_root, "agent", {"kind": "version_replayed", "version": version, "verdict": verdict,
                                  "goal_points": [sa["goal_points"], sb["goal_points"]]})
    return card


def _say(verdict, sa, sb, v, base, blocks) -> str:
    dp = sb["goal_points"] - sa["goal_points"]
    head = {"promote": f"{v} does better than {base}", "same": f"{v} decides the same as {base}",
            "hold": f"Hold {v}"}[verdict]
    tail = (f": {dp:+.2f} goal points, ₹{sb['gp_change'] - sa['gp_change']:+,.0f} gross profit and "
            f"₹{sb['revenue_change'] - sa['revenue_change']:+,.0f} revenue over {sb['scored']} scored tasks; "
            f"golden {sb['golden_passed']}/{sb['golden_total']} vs {sa['golden_passed']}/{sa['golden_total']}.")
    return head + tail + (" " + " ".join(blocks) if blocks else "")


def scorecard_md(c: dict) -> str:
    a, b = c["active_summary"], c["staged_summary"]
    L = [f"# Version replay: {c['staged']} against {c['active']}", "",
         f"Brand {c['brand']}, last {c['last_n']} tasks, outcomes over {c['horizon_days']} days, goal {c['goal']['label']}.", "",
         f"**{c['summary']}**", "", "| | Active | Staged |", "|---|---:|---:|"]
    for k, lab in [("pauses", "Pauses proposed"), ("right", "Right calls"), ("wrong", "Wrong calls"),
                   ("goal_points", "Goal points"), ("gp_change", "Gross profit change (₹)"),
                   ("revenue_change", "Revenue change (₹)"), ("golden_passed", "Golden cases passed"),
                   ("contract_errors", "Contract errors"), ("brand_setting_errors", "Brand settings that do not fit")]:
        L.append(f"| {lab} | {a[k]} | {b[k]} |")
    if c["knob_changes"]:
        L += ["", "## Settings that differ", ""] + [f"- {k}: {v['active']} -> {v['staged']}" for k, v in c["knob_changes"].items()]
    L += ["", "## Task by task", "", "| Day | Kind | Only active | Only staged | Both | Points active | Points staged |",
          "|---|---|---|---|---|---:|---:|"]
    for t in c["tasks"]:
        L.append(f"| {t['day']} | {t['kind']}{'' if t['scored'] else ' (outcome pending)'} | {', '.join(t['only_active']) or '-'} | "
                 f"{', '.join(t['only_staged']) or '-'} | {len(t['both'])} | {t['points_active']} | {t['points_staged']} |")
    if c["blocks"]:
        L += ["", "## Why it is held", ""] + [f"- {x}" for x in c["blocks"]]
    return "\n".join(L) + "\n"


# ------------------------------------------------------------------ promote and roll back

def promote(brand_root: Path, version: str, by: str, why: str, force: bool = False, force_gate: bool = False,
            gate_tests="recorded") -> dict:
    """Make an installed, replayed version active. The release gate (core/eval/release_gate.py: unit tests, saved
    cases, 7 days of run checks) must pass, or force_gate is given; either way its result is kept with the version."""
    brand_root = Path(brand_root).resolve()
    if not (why or "").strip():
        raise ValueError("say why (it goes in the log)")
    agent = agent_of(brand_root)
    if not (vdir(agent, version) / "agent.yaml").exists():
        raise ValueError(f"{agent} {version} is not installed")
    changed = verify(agent, version)
    if changed:
        raise ValueError(f"{version} was edited after it was installed ({', '.join(changed[:3])}); install a new version")
    sc = brand_root / "outputs" / "versions" / f"replay_{version}.json"
    card = json.loads(sc.read_text(encoding="utf-8")) if sc.exists() else None
    if not force:
        if card is None:
            raise ValueError(f"replay {version} on this brand first (python -m core.pack replay-eval {brand_root.name})")
        if card["verdict"] == "hold":
            raise ValueError("the replay says hold: " + "; ".join(card["blocks"]) + " (use --force with a reason to override)")
    from core.eval import release_gate  # noqa: PLC0415
    gate = release_gate.check(brand_root, tests=gate_tests, by=by, for_version=version)
    if not gate["passed"] and not force_gate:
        raise ValueError(gate["say"] + " (python -m core.eval.release_gate <brand> --run-tests, or --force-gate with a reason)")
    gate_note = {"passed": gate["passed"], "at": gate["at"], "forced": bool(force_gate and not gate["passed"]),
                 "say": gate["say"], "version_hash": gate.get("version")}
    t0 = time.perf_counter()
    doc = _ws(brand_root)
    prev = doc.get("pack_version")
    doc["pack_version"] = version
    if doc.get("pack_staged") == version:
        doc.pop("pack_staged")
    doc.setdefault("pack_history", []).append({"version": version, "from": prev, "at": datetime.now().isoformat(timespec="seconds"),
                                               "by": by, "why": why, "forced": bool(force and (card is None or card["verdict"] == "hold")),
                                               "gate": gate_note})
    _ws_write(brand_root, doc)
    ms = (time.perf_counter() - t0) * 1000
    _ledger(brand_root, by, {"kind": "version_promoted", "version": version, "from": prev, "why": why, "forced": force,
                             "gate": gate_note})
    return {"active": version, "previous": prev, "ms": round(ms, 2), "runs_from": _rel(resolve(brand_root)), "gate": gate_note}


def rollback(brand_root: Path, by: str, why: str, to: str | None = None) -> dict:
    """Back to the version before (or `to`). Only the pointer moves; no brand file but workspace.yaml is written."""
    brand_root = Path(brand_root).resolve()
    if not (why or "").strip():
        raise ValueError("say why (it goes in the log)")
    t0 = time.perf_counter()
    doc = _ws(brand_root)
    cur = doc.get("pack_version")
    hist = doc.get("pack_history", [])
    target = to or next((h.get("from") for h in reversed(hist) if h.get("version") == cur), None)
    agent = agent_of(brand_root)
    if target and not (vdir(agent, target) / "agent.yaml").exists():
        raise ValueError(f"{agent} {target} is not installed")
    if target is None and not to and cur is None:
        raise ValueError("nothing to roll back: the brand runs the working copy")
    if target:
        doc["pack_version"] = target
    else:
        doc.pop("pack_version", None)                 # back to the working copy
    hist.append({"version": target, "from": cur, "at": datetime.now().isoformat(timespec="seconds"), "by": by, "why": why,
                 "rollback": True})
    doc["pack_history"] = hist
    _ws_write(brand_root, doc)
    ms = (time.perf_counter() - t0) * 1000
    _ledger(brand_root, by, {"kind": "version_rolled_back", "to": target, "from": cur, "why": why})
    return {"active": target, "previous": cur, "ms": round(ms, 2), "runs_from": _rel(resolve(brand_root))}


def _ledger(root: Path, by: str, payload: dict) -> None:
    from core.memory.episodic_ledger import append_event  # noqa: PLC0415
    from core.memory.warehouse import connect  # noqa: PLC0415
    w = Path(root) / "warehouse.duckdb"
    if not w.exists():
        return
    try:
        con = connect(w)
    except Exception:  # noqa: BLE001  (the warehouse is busy: the pointer change still stands; workspace.yaml has it)
        return
    try:
        append_event(con, ticket_id="VERSION", event_type="note", actor=by, payload=payload)
    finally:
        con.close()


# ------------------------------------------------------------------ command line (wired in core/pack/__main__.py)

def add_parser(sub) -> None:
    p = sub.add_parser("versions", help="installed, active and staged pack versions for a brand")
    p.add_argument("brand")
    p.set_defaults(fn=lambda a: _print(status(CLIENTS / a.brand)))
    p = sub.add_parser("upgrade", help="install a pack version (copy) into pack_versions/")
    p.add_argument("agent")
    p.add_argument("--stage", action="store_true", required=True)
    p.add_argument("--version", required=True)
    p.add_argument("--from", dest="src")
    p.add_argument("--note", default="")
    p.add_argument("--by", default="owner")
    p.set_defaults(fn=lambda a: _print(install(a.agent, a.version, Path(a.src) if a.src else None, a.by, a.note)))
    p = sub.add_parser("stage", help="mark an installed version as staged for a brand")
    p.add_argument("brand")
    p.add_argument("version")
    p.add_argument("--by", default="owner")
    p.set_defaults(fn=lambda a: _print(stage(CLIENTS / a.brand, a.version, a.by)))
    p = sub.add_parser("replay-eval", help="replay the staged version and the active one on the brand's last tasks")
    p.add_argument("brand")
    p.add_argument("--version")
    p.add_argument("--last-n", type=int, default=10)
    p.add_argument("--horizon", type=int, default=HORIZON)
    p.set_defaults(fn=lambda a: _print_card(replay(CLIENTS / a.brand, a.version, a.last_n, a.horizon)))
    p = sub.add_parser("promote", help="make a replayed version active for a brand")
    p.add_argument("brand")
    p.add_argument("version")
    p.add_argument("--why", required=True)
    p.add_argument("--by", default="owner")
    p.add_argument("--force", action="store_true")
    p.add_argument("--force-gate", action="store_true", help="promote although the release gate did not pass (recorded)")
    p.add_argument("--run-tests", action="store_true", help="run the unit tests for the gate now (else the recorded result)")
    p.set_defaults(fn=lambda a: _print(promote(CLIENTS / a.brand, a.version, a.by, a.why, a.force, a.force_gate,
                                               "run" if a.run_tests else "recorded")))
    p = sub.add_parser("rollback", help="go back to the version before")
    p.add_argument("brand")
    p.add_argument("--why", required=True)
    p.add_argument("--to")
    p.add_argument("--by", default="owner")
    p.set_defaults(fn=lambda a: _print(rollback(CLIENTS / a.brand, a.by, a.why, a.to)))


def _print(x) -> int:
    print(json.dumps(x, indent=1, default=str, ensure_ascii=False))
    return 0


def _print_card(c: dict) -> int:
    print(scorecard_md(c))
    return 0 if c["verdict"] != "hold" else 2
