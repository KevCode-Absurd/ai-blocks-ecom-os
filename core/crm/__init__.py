"""The agency CRM: from a new lead to a new client, in the same app that then runs the client's ads (PRD-11).

    lead -> call -> proposal -> contract -> permissions -> new client

Everything lives in agency/crm/ (a SQLite file plus attachments). Git ignores it and no pack ever carries it
(core/pack/bundle.py GENERIC_NEVER). The CRM holds business contact details of prospects, never a client's keys:
keys a client pastes on the onboarding page go straight into clients/<brand>/.env and nowhere else.

Modules:
    store       the database: leads, contacts, activities, calls, transcripts, tags, documents, onboarding, the log
    intake      Calendly (webhook and CSV), Google Calendar (ICS file or feed), Meta lead forms (CSV and webhook),
                CSV import; every lead is matched by email, then by website domain
    calls       transcripts (Fireflies JSON or API, VTT, plain text) and the call analysis (Claude on the plan, with a
                rule-based fallback)
    docs        proposal and contract templates, signing links, the simple e-signature and the signed record
    onboard     the permissions checklist the client fills in, the .env writer, and "Create client"
    checklist   what the app can reach for one brand (both modes)
    public      the pages a prospect opens without the console password (one document, one checklist) and webhooks

The CRM is for agency installs. A founder install sees only the access checklist (install_mode below).
"""

from __future__ import annotations

from pathlib import Path

import yaml

REPO = Path(__file__).resolve().parents[2]


def crm_dir(repo: Path | None = None) -> Path:
    return Path(repo or REPO) / "agency" / "crm"


def install_mode(repo: Path | None = None) -> str:
    """'agency' when this install runs ads for several brands (setup said so, or brands.yaml says mode: agency);
    otherwise 'founder' (one person running their own brand)."""
    repo = Path(repo or REPO)
    prof = repo / "agency" / "profile.yaml"
    try:
        who = (yaml.safe_load(prof.read_text(encoding="utf-8")) or {}).get("who") if prof.exists() else None
    except (OSError, yaml.YAMLError):
        who = None
    if who == "agency":
        return "agency"
    if who == "owner":
        return "founder"
    brands = repo / "agency" / "brands.yaml"
    try:
        mode = (yaml.safe_load(brands.read_text(encoding="utf-8")) or {}).get("mode") if brands.exists() else None
    except (OSError, yaml.YAMLError):
        mode = None
    return "agency" if mode == "agency" else "founder"
