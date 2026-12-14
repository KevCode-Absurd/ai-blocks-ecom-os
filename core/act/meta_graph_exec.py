"""Zero-LLM Meta Graph API fallback executor for whitelisted owner-control and launch calls.

Called ONLY from `core.act.mcp_runner.run_call` after `check_allowed(tool, args)` passes, when the
remote Meta Ads MCP server (`https://mcp.facebook.com/ads`) returns a transient server/transport error
(HTTP 500/502/503/504, timeout, or JSON-RPC -32603) before executing the tool.

A lost reply does not prove the tool did not run. Reads, and writes that set an absolute value (status, budget), are
safe to send again. A create or a copy is not: `find_created` first looks for the object in the account.

Uses the brand/agency Meta OAuth access token already stored in `.mcp_oauth/meta.json` (which holds
the exact scopes granted during Facebook Business sign-in) and hits `https://graph.facebook.com/v22.0`
directly in Python with $0 LLM cost. Tokens are never logged, printed, or returned.
"""

from __future__ import annotations

import json
import re
import time
from datetime import datetime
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
# A create whose reply was lost: these also leave open whether Meta made the object (wider than the pattern above,
# which only decides whether the proxy looks down).
_LOST_REPLY = re.compile(r"timeout|timed out|ReadError|WriteError|ClosedResource|BrokenResource|EndOfStream"
                         r"|connection (?:was )?(?:closed|reset)", re.I)
# The Graph API's own lost replies: the network died after the request left, HTTP 5xx, or Meta's "unknown error" and
# "try again" codes 1 and 2.
_GRAPH_LOST = re.compile(r"^Meta Graph API network error: (?!Connect|PoolTimeout)|^Meta Graph API HTTP 5\d\d|\(code [12](?:/\d+)?\)$")
CREATE_TOOLS = {"ads_create_campaign", "ads_create_ad_set", "ads_create_creative", "ads_create_ad", "ads_duplicate_entity"}
# tool: (its name argument, its parent argument or None for the ad account, the edge to list, the id keys of its reply)
_CREATED = {
    "ads_create_campaign": ("campaign_name", None, "campaigns", ("campaign_id",)),
    "ads_create_ad_set": ("ad_set_name", "campaign_id", "adsets", ("ad_set_id", "adset_id")),
    "ads_create_ad": ("ad_name", "ad_set_id", "ads", ("ad_id",)),
    "ads_create_creative": ("name", None, "adcreatives", ("creative_id",)),
}
CHECK_WAITS = (3.0, 12.0)   # seconds before each look for a create whose reply was lost: Meta may still be finishing it
CLOCK_SLACK_S = 10.0        # how far this computer's clock may run ahead of Meta's when a match is called "new"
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


def create_may_exist(result: dict[str, Any]) -> bool:
    """True when a failed create or copy may still have been made: no answer came back, so nobody knows."""
    err = str(result.get("error") or "")
    if result.get("ok") or result.get("response") is not None or not err:
        return False
    if result.get("via") == "graph_api":
        return bool(_GRAPH_LOST.search(err))
    return is_transient_mcp_error(err) or bool(_LOST_REPLY.search(err))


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


def _created_at(row: dict[str, Any]) -> float | None:
    """Meta's created_time (2026-12-14T11:53:00+0530) as epoch seconds, or None."""
    try:
        return datetime.strptime(str(row.get("created_time") or ""), "%Y-%m-%dT%H:%M:%S%z").timestamp()
    except ValueError:
        return None


def _parent_of(client: httpx.Client, token: str, tool: str, args: dict[str, Any]) -> tuple[str | None, str | None]:
    """(the id the new object sits under, or None for the ad account; why it could not be read)."""
    if tool != "ads_duplicate_entity":
        key = _CREATED[tool][1]
        return (str(args[key]) if key else None), None
    row = args["copy_requests"][0]
    if row.get("destination_parent_id"):
        return str(row["destination_parent_id"]), None
    ok, data, err = _req(client, "GET", str(row["entity_id"]), token, params={"fields": "adset_id"})
    parent = str(data.get("adset_id") or "") if ok and isinstance(data, dict) else ""
    return (parent, None) if parent else (None, err or "the source ad's ad set could not be read")


def _live_rows(client: httpx.Client, token: str, tool: str, args: dict[str, Any],
               parent: str | None) -> tuple[list[dict[str, Any]], str | None]:
    """Every published object that could be this create, read from Meta; (rows, why not) when the list is not complete."""
    if tool == "ads_duplicate_entity":
        path, params = f"{parent}/ads", {"fields": "id,created_time,source_ad_id", "limit": "200"}
    else:
        name_key, _, edge, _ = _CREATED[tool]
        acct = str(args.get("ad_account_id") or "").removeprefix("act_")
        path = f"{parent}/{edge}" if parent else f"act_{acct}/{edge}"
        fields = "id,name" if tool == "ads_create_creative" else "id,name,status,created_time"
        name_filter = json.dumps([{"field": "name", "operator": "CONTAIN", "value": str(args[name_key])}])
        params = {"fields": fields, "limit": "200", **({} if parent else {"filtering": name_filter})}
    ok, data, err = _req(client, "GET", path, token, params=params)
    if not ok:
        return [], err
    rows = data.get("data") if isinstance(data, dict) else None
    if not isinstance(rows, list):
        return [], "Meta's list was not readable"
    if isinstance(data.get("paging"), dict) and data["paging"].get("next"):
        return [], "Meta's list was too long to read in full"
    return [r for r in rows if isinstance(r, dict)], None


def _matches(tool: str, args: dict[str, Any], rows: list[dict[str, Any]], since: float) -> tuple[list[dict[str, Any]], bool]:
    """(the rows that could be this create, whether exactly one of them surely is)."""
    def new(r: dict[str, Any]) -> bool:
        at = _created_at(r)
        return at is not None and at >= since - CLOCK_SLACK_S

    if tool == "ads_duplicate_entity":
        src = str(args["copy_requests"][0]["entity_id"])
        ours = [r for r in rows if str(r.get("source_ad_id") or "") == src]
        # a new ad that does not name its source could be the copy too, so it counts as "cannot tell", never as absent
        maybe = ours + [r for r in rows if not r.get("source_ad_id") and str(r.get("id")) != src and new(r)]
    else:
        name = str(args[_CREATED[tool][0]]).strip()
        ours = maybe = [r for r in rows if str(r.get("name") or "").strip() == name]
    fresh = [r for r in maybe if new(r)]
    return (fresh, True) if len(fresh) == 1 and fresh[0] in ours and str(fresh[0].get("id") or "").isdigit() else (maybe, False)


def _drafts_hold(root: Path | str, tool: str, args: dict[str, Any], parent: str | None) -> bool | None:
    """Whether Ads Manager's draft may hold this create (an ad account in draft mode stages it there, where the live
    lists above do not show it). None when the draft could not be read in full."""
    from core.connect import mcp_client

    q: dict[str, Any] = {"ad_account_id": str(args["ad_account_id"]), "object_state": "draft", "limit": 25}
    if parent:
        q["object_ids"] = [parent]
    r = mcp_client.call_tool(root, "meta", "ads_get_ad_entities", q, timeout=12.0, max_retries=0)
    resp = r.get("response")
    if not r.get("ok") or not isinstance(resp, dict) or not isinstance(resp.get("ad_drafts"), list) or resp.get("next_cursor"):
        return None
    if tool == "ads_duplicate_entity":   # Meta names the copy itself, so anything staged in its ad set may be it
        return bool(resp["ad_drafts"])
    return json.dumps(str(args[_CREATED[tool][0]]).strip())[1:-1] in json.dumps(resp["ad_drafts"])


def find_created(root: Path | str, tool: str, args: dict[str, Any], *, since: float, client: httpx.Client | None = None,
                 token: str | None = None) -> dict[str, Any]:
    """After a create or copy whose reply was lost: is the object in the ad account? Reads only, never raises.

    {"state": "found", "response"}  exactly one match, made since `since` (epoch seconds): use its id, do not send again
    {"state": "absent"}             not in two live reads some seconds apart, nor in the draft: one more try is safe
    {"state": "unknown", "why"}     anything else: several matches, an old one with this name, or a list not readable
    """
    tok = token or get_oauth_token(root)
    if not tok:
        return {"state": "unknown", "why": "there is no Meta sign-in to check with"}
    own_client = client is None
    hc = client or httpx.Client(timeout=20.0)
    try:
        parent, why = _parent_of(hc, tok, tool, args)
        if why:
            return {"state": "unknown", "why": why}
        for wait in CHECK_WAITS:
            time.sleep(wait)
            rows, why = _live_rows(hc, tok, tool, args, parent)
            if why:
                return {"state": "unknown", "why": why}
            hits, sure = _matches(tool, args, rows, since)
            if sure:
                oid, status = str(hits[0]["id"]), str(hits[0].get("status") or "PAUSED")
                if tool == "ads_duplicate_entity":
                    src = str(args["copy_requests"][0]["entity_id"])
                    return {"state": "found", "response": {"source_entity_id": src, "copied_entity_id": oid}}
                keys = (*_CREATED[tool][3], "id")
                return {"state": "found", "response": {**dict.fromkeys(keys, oid), "status": status, "is_draft": False}}
            if hits:
                return {"state": "unknown", "why": "Meta shows something like it, but not clearly this one"}
        # Meta's draft list covers campaigns, ad sets and ads. A creative is a library item that cannot spend by itself.
        held = False if tool == "ads_create_creative" else _drafts_hold(root, tool, args, parent)
        if held is None:
            return {"state": "unknown", "why": "it is not live, and Ads Manager's drafts could not be checked"}
        return {"state": "unknown", "why": "a draft like it is in Ads Manager"} if held else {"state": "absent"}
    except Exception as exc:
        return {"state": "unknown", "why": f"the check failed ({type(exc).__name__})"}
    finally:
        if own_client:
            hc.close()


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
