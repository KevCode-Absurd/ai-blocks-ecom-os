"""Zero-LLM Meta Graph API fallback executor for whitelisted owner-control and launch calls.

Called ONLY from `core.act.mcp_runner.run_call` after `check_allowed(tool, args)` passes, when the
remote Meta Ads MCP server (`https://mcp.facebook.com/ads`) returns a transient server/transport error
(HTTP 500/502/503/504, timeout, or JSON-RPC -32603) before executing the tool.

Uses the brand/agency Meta OAuth access token already stored in `.mcp_oauth/meta.json` (which holds
the exact scopes granted during Facebook Business sign-in) and hits `https://graph.facebook.com/v22.0`
directly in Python with $0 LLM cost. Tokens are never logged, printed, or returned.
"""

from __future__ import annotations

import json
import re
import time
from pathlib import Path
from typing import Any

import httpx

GRAPH_BASE = "https://graph.facebook.com/v22.0"
EDGE_FOR_LEVEL = {"campaign": "campaigns", "adset": "adsets", "ad_set": "adsets", "ad": "ads"}
_TRANSIENT_MCP_ERR = re.compile(
    r"MCPError|Server returned an error response|Service Unavailable|\b50[0234]\b"
    r"|ReadTimeout|ConnectTimeout|ConnectError|timed out|RemoteProtocolError",
    re.I,
)
_MCP_COOLDOWN_S = 120.0
_MCP_UNHEALTHY_UNTIL = 0.0


def mcp_circuit_open() -> bool:
    """True while the Meta remote MCP proxy is in cooldown after a recent 5xx/timeout outage."""
    return time.monotonic() < _MCP_UNHEALTHY_UNTIL


def mark_mcp_unhealthy(cooldown_s: float = _MCP_COOLDOWN_S) -> None:
    global _MCP_UNHEALTHY_UNTIL
    _MCP_UNHEALTHY_UNTIL = time.monotonic() + max(0.0, float(cooldown_s))


def reset_mcp_circuit() -> None:
    global _MCP_UNHEALTHY_UNTIL
    _MCP_UNHEALTHY_UNTIL = 0.0


def is_transient_mcp_error(error: Any) -> bool:
    """True when an MCP failure looks like a Meta MCP proxy/transport outage rather than a business error."""
    return bool(error and _TRANSIENT_MCP_ERR.search(str(error)))


def get_oauth_token(root: Path | str) -> str | None:
    """Return the active Meta OAuth access token for this brand or shared agency vault, or None."""
    from core.connect import mcp_client

    root_p = Path(root)
    spec = mcp_client.server_spec(root_p, "meta")
    eff_root, src = mcp_client._resolve_oauth_root(root_p, "meta", spec)
    if src == "none":
        return None
    store = mcp_client._read_store(mcp_client.token_path(eff_root, "meta"))
    tokens = store.get("tokens") if isinstance(store.get("tokens"), dict) else {}
    tok = str(tokens.get("access_token") or "").strip()
    return tok or None


def _graph_error(resp: httpx.Response) -> str:
    try:
        body = resp.json()
        err = body.get("error") if isinstance(body, dict) else None
        if isinstance(err, dict):
            msg = err.get("error_user_msg") or err.get("message") or str(err)
            code = err.get("code")
            sub = err.get("error_subcode")
            suffix = f" (code {code}" + (f"/{sub}" if sub else "") + ")" if code is not None else ""
            return f"Meta Graph API error: {msg}{suffix}"
    except Exception:
        pass
    return f"Meta Graph API HTTP {resp.status_code}: {(resp.text or '')[:240]}"


def _req(
    client: httpx.Client,
    method: str,
    path: str,
    token: str,
    *,
    params: dict[str, Any] | None = None,
    data: dict[str, Any] | None = None,
) -> tuple[bool, Any, str | None]:
    url = f"{GRAPH_BASE}/{path.lstrip('/')}"
    headers = {"Authorization": f"Bearer {token}"}
    try:
        resp = client.request(method, url, params=params, data=data, headers=headers)
    except httpx.HTTPError as exc:
        return False, None, f"Meta Graph API network error: {type(exc).__name__}: {exc}"
    if resp.status_code >= 400:
        return False, None, _graph_error(resp)
    try:
        return True, resp.json(), None
    except ValueError:
        return True, resp.text, None


def _build_creative_payload(args: dict[str, Any]) -> dict[str, Any]:
    page_id = str(args.get("page_id") or "")
    link_url = str(args.get("link_url") or "")
    cta = str(args.get("call_to_action_type") or "SHOP_NOW")
    primary_texts = args.get("primary_texts")
    msg = str(args.get("message") or (primary_texts[0] if isinstance(primary_texts, list) and primary_texts else "") or "")
    headline = str(args.get("headline") or "")
    description = str(args.get("description") or "")

    story: dict[str, Any] = {"page_id": page_id}
    if args.get("instagram_user_id"):
        story["instagram_user_id"] = str(args["instagram_user_id"])

    if args.get("video_id"):
        vd: dict[str, Any] = {
            "video_id": str(args["video_id"]),
            "message": msg,
            "call_to_action": {"type": cta, "value": {"link": link_url}},
        }
        if headline:
            vd["title"] = headline
        if description:
            vd["link_description"] = description
        story["video_data"] = vd
    else:
        ld: dict[str, Any] = {
            "link": link_url,
            "message": msg,
            "call_to_action": {"type": cta, "value": {"link": link_url}},
        }
        if headline:
            ld["name"] = headline
        if description:
            ld["description"] = description
        if args.get("image_hash"):
            ld["image_hash"] = str(args["image_hash"])
        if isinstance(args.get("cards"), list) and args["cards"]:
            ld["child_attachments"] = args["cards"]
        story["link_data"] = ld

    form: dict[str, Any] = {
        "name": str(args.get("name") or "Ad Creative")[:120],
        "object_story_spec": json.dumps(story),
    }
    if args.get("url_tags"):
        form["url_tags"] = str(args["url_tags"])
    if args.get("degrees_of_freedom_spec"):
        dof = args["degrees_of_freedom_spec"]
        form["degrees_of_freedom_spec"] = dof if isinstance(dof, str) else json.dumps(dof)
    return form


def call_tool(
    root: Path | str,
    tool: str,
    args: dict[str, Any],
    *,
    timeout: float = 45.0,
    client: httpx.Client | None = None,
    token: str | None = None,
) -> dict[str, Any]:
    """Execute one whitelisted Meta tool directly via Graph API v22.0. Never raises."""
    t0 = time.monotonic()
    tok = token or get_oauth_token(root)
    if not tok:
        return {
            "ok": False,
            "tool": tool,
            "args": args,
            "response": None,
            "error": "No Meta OAuth token found for Graph API fallback.",
            "seconds": round(time.monotonic() - t0, 2),
            "cost_usd": 0.0,
            "via": "graph_api",
        }

    own_client = client is None
    hc = client or httpx.Client(timeout=timeout)
    try:
        ok, resp, err = _dispatch(hc, tok, tool, args)
    finally:
        if own_client:
            hc.close()

    return {
        "ok": ok,
        "tool": tool,
        "args": args,
        "response": resp,
        "error": err,
        "seconds": round(time.monotonic() - t0, 2),
        "cost_usd": 0.0,
        "via": "graph_api",
    }


def _dispatch(client: httpx.Client, token: str, tool: str, args: dict[str, Any]) -> tuple[bool, Any, str | None]:
    acct = str(args.get("ad_account_id") or "").removeprefix("act_")

    if tool == "ads_get_ad_entities":
        fields = args.get("fields") or ["id", "name", "status", "effective_status"]
        field_str = ",".join(str(f) for f in fields) if isinstance(fields, list) else str(fields)
        oids = args.get("object_ids")
        if isinstance(oids, list) and oids:
            if len(oids) == 1:
                ok, data, err = _req(client, "GET", str(oids[0]), token, params={"fields": field_str})
                if not ok:
                    return False, None, err
                return True, {"ad_entities": [data]}, None
            ok, data, err = _req(
                client,
                "GET",
                "",
                token,
                params={"ids": ",".join(str(i) for i in oids), "fields": field_str},
            )
            if not ok:
                return False, None, err
            rows = list(data.values()) if isinstance(data, dict) else []
            return True, {"ad_entities": rows}, None
        level = str(args.get("level") or "campaign").lower()
        edge = EDGE_FOR_LEVEL.get(level, "campaigns")
        lim = int(args.get("limit") or 50)
        ok, data, err = _req(
            client,
            "GET",
            f"act_{acct}/{edge}",
            token,
            params={"fields": field_str, "limit": str(lim)},
        )
        if not ok:
            return False, None, err
        return True, {"ad_entities": (data or {}).get("data") or []}, None

    if tool == "ads_update_entity":
        eid = str(args["entity_id"])
        raw_fields = args.get("fields")
        fields = json.loads(raw_fields) if isinstance(raw_fields, str) else dict(raw_fields or {})
        form: dict[str, Any] = {}
        for k, v in fields.items():
            if isinstance(v, (dict, list)):
                form[k] = json.dumps(v)
            elif isinstance(v, bool):
                form[k] = "true" if v else "false"
            else:
                form[k] = str(v)
        ok, data, err = _req(client, "POST", eid, token, data=form)
        if not ok:
            return False, None, err
        return True, {"success": True, "entity_id": eid, "is_draft": False, "graph": data}, None

    if tool == "ads_activate_entity":
        eid = str(args["entity_id"])
        publish_as_active = args.get("publish_as_active", True)
        if publish_as_active is False:
            # Graph API edits apply directly (no draft staging); read back current status.
            ok, data, err = _req(client, "GET", eid, token, params={"fields": "id,status,effective_status"})
            if not ok:
                return False, None, err
            return True, {"success": True, "entity_id": eid, "is_draft": False, "graph": data}, None
        ok, data, err = _req(client, "POST", eid, token, data={"status": "ACTIVE"})
        if not ok:
            return False, None, err
        return True, {"success": True, "entity_id": eid, "status": "ACTIVE", "is_draft": False, "graph": data}, None

    if tool == "ads_duplicate_entity":
        row = (args.get("copy_requests") or [{}])[0]
        src_id = str(row["entity_id"])
        form: dict[str, Any] = {"status_option": "PAUSED"}
        if row.get("destination_parent_id"):
            form["adset_id"] = str(row["destination_parent_id"])
        ok, data, err = _req(client, "POST", f"{src_id}/copies", token, data=form)
        if not ok:
            return False, None, err
        copied_id = None
        if isinstance(data, dict):
            copied_id = data.get("copied_ad_id") or data.get("copied_adset_id") or data.get("copied_campaign_id")
            if not copied_id and isinstance(data.get("ad_object_ids"), list) and data["ad_object_ids"]:
                first = data["ad_object_ids"][0]
                if isinstance(first, dict):
                    copied_id = first.get("copied_id")
        return True, {
            "source_entity_id": src_id,
            "copied_entity_id": str(copied_id) if copied_id else None,
            "graph": data,
        }, None

    if tool == "ads_create_campaign":
        form = {
            "name": str(args["campaign_name"]),
            "objective": str(args["objective"]),
            "buying_type": str(args.get("buying_type") or "AUCTION"),
            "status": "PAUSED",
            "special_ad_categories": str(args.get("special_ad_categories") or "[]"),
        }
        if args.get("campaign_daily_budget") is not None:
            form["daily_budget"] = str(args["campaign_daily_budget"])
        if args.get("campaign_bid_strategy"):
            form["bid_strategy"] = str(args["campaign_bid_strategy"])
        ok, data, err = _req(client, "POST", f"act_{acct}/campaigns", token, data=form)
        if not ok:
            return False, None, err
        cid = str((data or {}).get("id") or "")
        return True, {"campaign_id": cid, "id": cid, "status": "PAUSED", "is_draft": False}, None

    if tool == "ads_create_ad_set":
        form = {
            "campaign_id": str(args["campaign_id"]),
            "name": str(args["ad_set_name"]),
            "billing_event": str(args["billing_event"]),
            "optimization_goal": str(args["optimization_goal"]),
            "targeting": args["targeting"] if isinstance(args["targeting"], str) else json.dumps(args["targeting"]),
            "status": "PAUSED",
        }
        for k in ("promoted_object", "attribution_spec"):
            if args.get(k) is not None:
                form[k] = args[k] if isinstance(args[k], str) else json.dumps(args[k])
        if args.get("daily_budget") is not None:
            form["daily_budget"] = str(args["daily_budget"])
        if args.get("bid_strategy"):
            form["bid_strategy"] = str(args["bid_strategy"])
        ok, data, err = _req(client, "POST", f"act_{acct}/adsets", token, data=form)
        if not ok:
            return False, None, err
        asid = str((data or {}).get("id") or "")
        return True, {"ad_set_id": asid, "adset_id": asid, "id": asid, "status": "PAUSED", "is_draft": False}, None

    if tool == "ads_create_creative":
        form = _build_creative_payload(args)
        ok, data, err = _req(client, "POST", f"act_{acct}/adcreatives", token, data=form)
        if not ok:
            return False, None, err
        crid = str((data or {}).get("id") or "")
        return True, {"creative_id": crid, "id": crid, "is_draft": False}, None

    if tool == "ads_create_ad":
        creative = args["creative"]
        form = {
            "adset_id": str(args["ad_set_id"]),
            "name": str(args["ad_name"]),
            "creative": creative if isinstance(creative, str) else json.dumps(creative),
            "status": "PAUSED",
        }
        ok, data, err = _req(client, "POST", f"act_{acct}/ads", token, data=form)
        if not ok:
            return False, None, err
        aid = str((data or {}).get("id") or "")
        return True, {"ad_id": aid, "id": aid, "status": "PAUSED", "is_draft": False}, None

    if tool == "ads_get_ad_videos":
        vids = [str(v) for v in (args.get("video_ids") or [])]
        fields = ",".join(str(f) for f in (args.get("fields") or ["status"]))
        ok, data, err = _req(client, "GET", "", token, params={"ids": ",".join(vids), "fields": fields})
        if not ok:
            return False, None, err
        rows = list(data.values()) if isinstance(data, dict) else []
        return True, {"videos": rows}, None

    if tool == "ads_catalog_list_products":
        cid = str(args["entity_id"])
        fields = ",".join(str(f) for f in (args.get("fields") or ["id", "retailer_id", "visibility"]))
        params: dict[str, Any] = {"fields": fields, "limit": str(args.get("limit") or 100)}
        if args.get("filter") is not None:
            flt = args["filter"]
            params["filter"] = flt if isinstance(flt, str) else json.dumps(flt)
        if args.get("cursor"):
            params["after"] = str(args["cursor"])
        ok, data, err = _req(client, "GET", f"{cid}/products", token, params=params)
        if not ok:
            return False, None, err
        return True, data, None

    if tool == "ads_catalog_update_product":
        cid = str(args["catalog_id"])
        reqs = [
            {
                "method": "UPDATE",
                "retailer_id": it["retailer_id"],
                "data": {"visibility": it["visibility"]},
            }
            for it in (args.get("items") or [])
        ]
        form = {"item_type": "PRODUCT_ITEM", "requests": json.dumps(reqs)}
        ok, data, err = _req(client, "POST", f"{cid}/items_batch", token, data=form)
        if not ok:
            return False, None, err
        return True, data, None

    return False, None, f"Graph API fallback does not support tool {tool!r}"
