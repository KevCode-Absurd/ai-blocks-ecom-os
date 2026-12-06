"""Multi-Agent OS API routes (PRD 17, Stage 6).

Endpoints (all under /api/desk/agents/*):
  GET  desk/agents/overview    Full agent roster (Specialists + Orchestrator + Comms), recipients, and daily loop
  POST desk/agents/save        Edit or create a specialist/orchestrator/comms agent (prompt, autonomy, schedule, model)
  POST desk/agents/recipient   Add or edit a Comms Agent recipient/channel routing rule
  POST desk/agents/run-cycle   Run Specialists -> Simulator -> Orchestrator -> Comms briefing cycle now
  POST desk/agents/feedback    Approve/reject a prioritized action or log EOD recap feedback
"""

from __future__ import annotations

from pathlib import Path

from core.console.desk_routes import get as route_get
from core.console.desk_routes import post as route_post
from core.orchestrator import agent_os


@route_get("desk/agents/overview")
def agents_overview(root: Path, q: dict, ctx: dict) -> dict:
    return agent_os.get_overview(root)


@route_post("desk/agents/save", role="owner", write=True)
def agents_save(root: Path, body: dict, ctx: dict) -> dict:
    return agent_os.save_agent(root, body)


@route_post("desk/agents/recipient", role="owner", write=True)
def agents_recipient(root: Path, body: dict, ctx: dict) -> dict:
    return agent_os.save_recipient(root, body)


@route_post("desk/agents/run-cycle", role="owner", write=True)
def agents_run_cycle(root: Path, body: dict, ctx: dict) -> dict:
    loop = agent_os.run_orchestrator_cycle(root)
    return {"ok": True, "loop": loop}


@route_post("desk/agents/feedback", role="owner", write=True)
def agents_feedback(root: Path, body: dict, ctx: dict) -> dict:
    return agent_os.record_feedback(root, body)


@route_post("desk/agents/comms/deliver", role="owner", write=True)
def agents_comms_deliver(root: Path, body: dict, ctx: dict) -> dict:
    role = str(body.get("role") or "founder").strip()
    channel = body.get("channel")
    dry_run = bool(body.get("dry_run", False))
    return agent_os.deliver_comms(root, role=role, channel=channel, dry_run=dry_run)


@route_post("desk/agents/comms/reply", role="owner", write=True)
def agents_comms_reply(root: Path, body: dict, ctx: dict) -> dict:
    text = str(body.get("text") or "").strip()
    role = str(body.get("role") or "founder").strip()
    return agent_os.parse_comms_reply(root, text=text, role=role)


@route_post("desk/agents/calibrate", role="owner", write=True)
def agents_calibrate(root: Path, body: dict, ctx: dict) -> dict:
    return agent_os.calibrate_eod(root)
