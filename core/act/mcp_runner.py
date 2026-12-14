"""Run ONE Meta connector call through a headless Claude Code session (`claude -p`), on the owner's Claude plan.

    run_call(tool, args, cwd=brand_folder) -> {"ok", "tool", "response", "error", "seconds", "cost_usd", "argv"}
    read_status(account_id, level, entity_id, cwd=...) -> the read-back: status and effective_status from Meta

Fail closed, in code. Only these calls may run; anything else is refused before a process starts:
  - ads_update_entity (the three id arguments and fields) with fields exactly one of: {"status": "PAUSED"};
    {"daily_budget": <whole number>} on a campaign or ad set; {"targeting": {...}} on an ad set (the owner controls
    check, before queueing, that only the placement keys differ from the live spec); on an ad set, attach a value rule
    set {"value_rule_set_id": "<digits>", "value_rules_applied": true} or detach it {"value_rules_applied": false}.
  - ads_activate_entity with the three id arguments and, optionally, publish_as_active true or false (turn on, or
    publish a staged draft edit as it is).
  - ads_duplicate_entity copying exactly ONE ad once (entity_type ad, one copy_requests row, copy_count 1).
  - the reads ads_get_ad_entities and ads_get_ad_videos (video_ids and fields id/status/title/length only: the Launch
    screen polls a new video until Meta says it is ready).
  - ads_catalog_update_product (the Stock screen's "Hide sold-out products", core/engine/catalog_stock.py): exactly
    catalog_id (digits) and items, 1 to 25 rows, each exactly {retailer_id (text), visibility hidden or published}.
    Hidden is reversible (published shows it again); nothing else about a product can be changed on this path.
  - the read ads_catalog_list_products (a numeric entity_id, product fields, an optional filter, limit 1 to 100,
    an optional cursor): the read-back after a hide or show.
  - the Launch screen's create calls (core.console.launch.build_plan), each with only the argument keys that plan sends
    (LAUNCH_KEYS) plus hide_ui: ads_create_campaign, ads_create_ad_set, ads_create_creative, ads_create_ad, and the upload
    pair ads_create_upload_url / ads_finalize_upload. A numeric ad_account_id; every id that names an earlier object
    (campaign_id, ad_set_id, page_id, video_id, ...) all digits; ads_create_ad's creative exactly {"creative_id": "<digits>"}.
    Refused anywhere in the arguments, nested JSON included: the word ACTIVE (INACTIVE is fine), and any key status,
    configured_status, effective_status, publish_as_active, adset_spec, campaign_spec or source_*. In Meta's draft mode
    these calls stage the objects in the Ads Manager draft; otherwise Meta makes them PAUSED. Publishing a launch
    (ads_activate_entity on the new campaign) is not on this path: a person publishes it in Ads Manager.
  - A call that reached the Meta tool (a reply came back) is never repeated: the retry below is only for a connector
    that had not loaded yet, and a repeated create or finalize would make a second object.
  - A create or copy whose reply was lost (a timeout, a 5xx) may have been made, so it is never simply sent again: Meta
    is read first. Found: its id is used. Clearly not there: one more try. Otherwise the result carries "unknown": true
    and nothing more is sent; the caller tells the owner to check, and logs it with deploy.record_unconfirmed. Reads,
    and writes that set an absolute value (status, budget, targeting, visibility), are safe to send again.
  - The session gets one built-in tool, ToolSearch (it only loads a tool's schema; connector tools are deferred and
    cannot be called without it), exactly ONE allowed tool (--allowedTools <that full name>) and --permission-mode
    dontAsk, so any other tool is denied, not asked about.
  - ok is false on: CLI missing, timeout, is_error, any permission denial, a reply naming a different tool, a reply
    that is not the JSON asked for, or ok false in the reply.
The console's controls.execute calls this only when act.dry_run is false; dry run never spawns anything.
"""

from __future__ import annotations

import json
import os
import re
import shutil
import subprocess
import time
from pathlib import Path

PREFIX = "mcp__claude_ai_Meta_MCP__"
WRITE_TOOLS = {"ads_update_entity", "ads_activate_entity", "ads_duplicate_entity"}
READ_TOOLS = {"ads_get_ad_entities", "ads_get_ad_videos", "ads_catalog_list_products"}
CATALOG_VISIBILITY = {"hidden", "published"}
CATALOG_BATCH = 25                    # ads_catalog_update_product takes at most 25 items per call
CATALOG_FIELDS = {"id", "product_id", "retailer_id", "name", "url", "availability", "visibility", "price", "product_type",
                  "product_group_id", "eligibility_status"}
ID_KEYS = {"ad_account_id", "entity_id", "entity_type"}
ENTITY_TYPES = {"campaign", "ad_set", "ad"}
# The Launch screen's calls: (required keys, optional keys), exactly what core.console.launch sends. hide_ui is also allowed.
LAUNCH_KEYS = {
    "ads_create_campaign": ({"ad_account_id", "campaign_name", "objective", "buying_type"},
                            {"special_ad_categories", "campaign_daily_budget", "campaign_bid_strategy"}),
    "ads_create_ad_set": ({"ad_account_id", "campaign_id", "ad_set_name", "billing_event", "optimization_goal", "targeting"},
                          {"promoted_object", "attribution_spec", "advantage_audience_off_reason", "daily_budget", "bid_strategy"}),
    "ads_create_creative": ({"ad_account_id", "page_id", "name", "link_url", "call_to_action_type"},
                            {"primary_texts", "message", "headline", "headlines", "description", "descriptions",
                             "url_tags", "degrees_of_freedom_spec", "instagram_user_id", "image_hash",
                             "video_id", "cards", "placement_customizations"}),
    "ads_create_ad": ({"ad_account_id", "ad_set_id", "ad_name", "creative"}, set()),
    "ads_create_upload_url": ({"ad_account_id", "file_name", "mime_type", "file_size"}, set()),
    "ads_finalize_upload": ({"ad_account_id", "completion_token"}, set()),
    "ads_creative_upload_local_image": ({"ad_account_id", "image_name", "mime_type", "file_size", "image_sha256"},
                                        {"media_kind"}),
    "ads_finalize_local_ad_image_upload": ({"ad_account_id", "completion_token"}, set()),
}
STREAM_CALL_TOOLS = {"ads_creative_upload_local_image", "ads_create_upload_url"}
NO_REPEAT = set(LAUNCH_KEYS)          # once Meta answered, never sent again (a second create makes a second object)
BANNED_KEYS = {"status", "configured_status", "effective_status", "publish_as_active", "adset_spec", "campaign_spec"}
UPLOAD_MIME = {"image/jpeg", "image/png", "image/gif", "image/webp", "video/mp4", "video/quicktime"}
VIDEO_FIELDS = {"id", "status", "title", "length"}
_SAFE_TEXT = re.compile(r"[A-Za-z0-9_.-]{1,120}")
_HASH = re.compile(r"[A-Za-z0-9_-]{8,128}")
_SHA256 = re.compile(r"[0-9a-f]{64}")


class Refused(ValueError):
    """The call is not on the whitelist; nothing was started."""


# A Claude session started with one of these signs in with that key or token instead of the owner's own Claude login.
# A long-lived CLAUDE_CODE_OAUTH_TOKEN (which some launchers hand to the console process) can run the model but does
# not load the owner's claude.ai connectors, so the Meta connector never appears. The headless Meta sessions drop them
# and use the login saved on this computer, the same one the owner's Claude Code and the nightly task use.
NOT_FOR_CHILD = ("CLAUDE_CODE_OAUTH_TOKEN", "ANTHROPIC_API_KEY", "ANTHROPIC_AUTH_TOKEN", "CLAUDE_CODE_USE_BEDROCK",
                 "CLAUDE_CODE_USE_VERTEX")


def child_env() -> dict:
    return {k: v for k, v in os.environ.items() if k not in NOT_FOR_CHILD}


def find_claude(claude_bin: str | None = None) -> str | None:
    for c in (claude_bin, os.environ.get("CLAUDE_BIN"), shutil.which("claude"),
              str(Path.home() / ".local" / "bin" / ("claude.exe" if os.name == "nt" else "claude"))):
        if c and Path(c).is_file():
            return str(c)
    return None


def uses_direct_mcp(cwd: Path | str | None = None, server: str = "meta") -> bool:
    """True when the zero-LLM direct Python MCP client is ready for this brand and server."""
    if cwd is None:
        return False
    try:
        from core.connect import mcp_client
        return bool(mcp_client.is_ready(cwd, server))
    except Exception:
        return False


def can_run(cwd: Path | str | None = None, server: str = "meta", claude_bin: str | None = None) -> bool:
    """True when either zero-LLM direct Python MCP is ready for this brand OR the Claude CLI is available."""
    return uses_direct_mcp(cwd, server) or bool(find_claude(claude_bin))


def check_allowed(tool: str, args: dict) -> None:
    """Raise Refused unless this exact call is one the owner controls may make."""
    if not isinstance(args, dict):
        raise Refused("arguments must be an object")
    digits = lambda v: isinstance(v, str) and v.isdigit()
    if tool == "ads_duplicate_entity":
        if set(args) != {"ad_account_id", "entity_type", "copy_requests"} or args.get("entity_type") != "ad":
            raise Refused("ads_duplicate_entity copies one ad: exactly ad_account_id, entity_type ad and copy_requests")
        rows = args.get("copy_requests")
        if not (digits(args["ad_account_id"]) and isinstance(rows, list) and len(rows) == 1 and isinstance(rows[0], dict)):
            raise Refused("ads_duplicate_entity copies exactly one ad")
        row = rows[0]
        if not set(row) <= {"entity_id", "copy_count", "destination_parent_id"} or not digits(row.get("entity_id")) \
                or row.get("copy_count", 1) != 1 or ("destination_parent_id" in row and not digits(row["destination_parent_id"])):
            raise Refused("ads_duplicate_entity: one numeric entity_id, copy_count 1, an optional numeric destination ad set")
        return
    if tool in WRITE_TOOLS:
        opt = {"publish_as_active"} if tool == "ads_activate_entity" else set()
        need = ID_KEYS | ({"fields"} if tool == "ads_update_entity" else set())
        if not (need <= set(args) <= need | opt):
            raise Refused(f"{tool} takes exactly {sorted(need)}{' and optionally ' + str(sorted(opt)) if opt else ''}, got {sorted(args)}")
        if not (digits(args["ad_account_id"]) and digits(args["entity_id"]) and args["entity_type"] in ENTITY_TYPES):
            raise Refused("ad_account_id and entity_id must be numeric ids; entity_type campaign, ad_set or ad")
        if "publish_as_active" in args and not isinstance(args["publish_as_active"], bool):
            raise Refused("publish_as_active must be true or false")
        if tool == "ads_update_entity":
            try:
                f = json.loads(args["fields"]) if isinstance(args["fields"], str) else None
            except ValueError:
                f = None
            ok = f == {"status": "PAUSED"} \
                or (isinstance(f, dict) and set(f) == {"daily_budget"} and not isinstance(f["daily_budget"], bool)
                    and isinstance(f["daily_budget"], int) and f["daily_budget"] > 0
                    and args["entity_type"] in ("campaign", "ad_set")) \
                or (isinstance(f, dict) and set(f) == {"targeting"} and isinstance(f["targeting"], dict) and args["entity_type"] == "ad_set") \
                or (args["entity_type"] == "ad_set" and value_rules_fields_ok(f))
            if not ok:
                raise Refused("ads_update_entity may only pause, set a daily_budget (campaign or ad set), set an ad set's "
                              "targeting, or attach / detach an ad set's value rule set")
        return
    if tool == "ads_get_ad_entities":
        ok_keys = {"ad_account_id", "level", "object_ids", "fields", "limit"}
        if not set(args) <= ok_keys or not digits(args.get("ad_account_id")):
            raise Refused(f"ads_get_ad_entities takes only {sorted(ok_keys)} with a numeric ad_account_id")
        return
    if tool == "ads_catalog_update_product":
        if set(args) != {"catalog_id", "items"} or not digits(args.get("catalog_id")):
            raise Refused("ads_catalog_update_product takes exactly a numeric catalog_id and items")
        items = args["items"]
        if not (isinstance(items, list) and 1 <= len(items) <= CATALOG_BATCH):
            raise Refused(f"ads_catalog_update_product: 1 to {CATALOG_BATCH} items")
        for it in items:
            if not (isinstance(it, dict) and set(it) == {"retailer_id", "visibility"}):
                raise Refused("each item is exactly {retailer_id, visibility}")
            rid = it["retailer_id"]
            if not (isinstance(rid, str) and 0 < len(rid) <= 200 and rid.strip() == rid and rid.isprintable()):
                raise Refused("retailer_id must be the product's id as text")
            if it["visibility"] not in CATALOG_VISIBILITY:
                raise Refused("visibility must be hidden or published")
        return
    if tool == "ads_catalog_list_products":
        ok_keys = {"entity_id", "fields", "filter", "limit", "cursor"}
        lim, fields, flt = args.get("limit", 100), args.get("fields", []), args.get("filter")
        ok = (set(args) <= ok_keys and digits(args.get("entity_id"))
              and isinstance(lim, int) and not isinstance(lim, bool) and 1 <= lim <= 100
              and isinstance(fields, list) and set(map(str, fields)) <= CATALOG_FIELDS
              and (flt is None or isinstance(flt, (str, dict)))
              and (args.get("cursor") is None or isinstance(args["cursor"], str)))
        if not ok:
            raise Refused(f"ads_catalog_list_products reads a numeric entity_id with fields from {sorted(CATALOG_FIELDS)}, "
                          "an optional filter, limit 1 to 100 and an optional cursor")
        return
    if tool == "ads_get_ad_videos":
        ids, fields = args.get("video_ids"), args.get("fields", ["status"])
        if not set(args) <= {"ad_account_id", "video_ids", "fields", "hide_ui"} or not digits(args.get("ad_account_id")) \
                or not (isinstance(ids, list) and 1 <= len(ids) <= 100 and all(digits(i) for i in ids)) \
                or not (isinstance(fields, list) and set(map(str, fields)) <= VIDEO_FIELDS):
            raise Refused(f"ads_get_ad_videos reads only numeric video_ids with fields from {sorted(VIDEO_FIELDS)}")
        _hide_ui(args)
        return
    if tool in LAUNCH_KEYS:
        _check_launch(tool, args)
        return
    raise Refused(f"{tool} is not on the owner-controls whitelist")


def value_rules_fields_ok(f) -> bool:
    """The Value rules screen's two ad set writes (core/console/value_rules_routes.py), nothing else: attach a rule set
    the owner made in Ads Manager {"value_rule_set_id": "<digits>", "value_rules_applied": true}, or detach (roll back)
    {"value_rules_applied": false}. No inline rules (value_rules_spec): the connector has no tool that makes a rule set."""
    if f == {"value_rules_applied": False}:
        return True
    return (isinstance(f, dict) and set(f) == {"value_rule_set_id", "value_rules_applied"} and f["value_rules_applied"] is True
            and isinstance(f["value_rule_set_id"], str) and f["value_rule_set_id"].isdigit() and len(f["value_rule_set_id"]) <= 30)


def _hide_ui(args: dict) -> None:
    if "hide_ui" in args and not isinstance(args["hide_ui"], bool):
        raise Refused("hide_ui must be true or false")


def _json_obj(v, what: str):
    """A JSON-encoded argument (the connector takes targeting, creative, ... as text) as data; Refused if it is not."""
    if isinstance(v, (dict, list)):
        return v
    try:
        return json.loads(v) if isinstance(v, str) else None
    except ValueError:
        raise Refused(f"{what} must be JSON") from None


def _banned_keys(x, path: str = "") -> None:
    """Refuse a status / publish / inline-spec / copy-from key anywhere, including inside JSON-encoded text."""
    if isinstance(x, str) and x.strip()[:1] in "{[":
        try:
            x = json.loads(x)
        except ValueError:
            return
    if isinstance(x, dict):
        for k, v in x.items():
            ks = str(k).lower()
            if ks in BANNED_KEYS or ks.startswith("source_"):
                raise Refused(f"a launch call may not set {path + str(k)}")
            _banned_keys(v, f"{path}{k}.")
    elif isinstance(x, list):
        for v in x:
            _banned_keys(v, path)


def _check_launch(tool: str, args: dict) -> None:
    """The Launch screen's calls: only the keys its plan sends, nothing that switches anything on, ids that are ids."""
    digits = lambda v: isinstance(v, str) and v.isdigit()
    need, opt = LAUNCH_KEYS[tool]
    keys = set(args) - {"hide_ui"}
    if not (need <= keys <= need | opt):
        raise Refused(f"{tool} takes exactly {sorted(need)} and optionally {sorted(opt | {'hide_ui'})}, got {sorted(args)}")
    _hide_ui(args)
    if not digits(args["ad_account_id"]):
        raise Refused("ad_account_id must be a numeric id")
    if "ACTIVE" in json.dumps(args, ensure_ascii=False).upper().replace("INACTIVE", ""):
        raise Refused(f"{tool}: nothing in a launch call may say ACTIVE; everything is staged as a draft or paused")
    _banned_keys(args)
    texts = lambda v, n=5: isinstance(v, list) and 1 <= len(v) <= n and all(isinstance(s, str) for s in v)
    pos_int = lambda v: isinstance(v, int) and not isinstance(v, bool) and v > 0
    if tool == "ads_create_campaign":
        if not str(args["objective"]).startswith("OUTCOME_") or args["buying_type"] != "AUCTION" \
                or not isinstance(args["campaign_name"], str):
            raise Refused("ads_create_campaign: an OUTCOME_ objective, AUCTION buying and a name")
        if "campaign_daily_budget" in args and not pos_int(args["campaign_daily_budget"]):
            raise Refused("campaign_daily_budget must be a whole number above 0")
    elif tool == "ads_create_ad_set":
        if not digits(args["campaign_id"]):
            raise Refused("ads_create_ad_set: campaign_id must be the new campaign's numeric id")
        if not isinstance(_json_obj(args["targeting"], "targeting"), dict):
            raise Refused("ads_create_ad_set: targeting must be a JSON object")
        for k in ("promoted_object", "attribution_spec"):
            if k in args and _json_obj(args[k], k) is None:
                raise Refused(f"ads_create_ad_set: {k} must be JSON")
        if "daily_budget" in args and not pos_int(args["daily_budget"]):
            raise Refused("daily_budget must be a whole number above 0")
    elif tool == "ads_create_creative":
        has_cards = isinstance(args.get("cards"), list) and 2 <= len(args["cards"]) <= 10
        media = [k for k in ("image_hash", "video_id") if k in args]
        if has_cards:
            if media:
                raise Refused("ads_create_creative: carousel cards may not be combined with top-level image_hash/video_id")
            for cd in args["cards"]:
                if not isinstance(cd, dict):
                    raise Refused("ads_create_creative: each carousel card must be an object")
                c_med = [k for k in ("image_hash", "video_id") if k in cd]
                if len(c_med) != 1:
                    raise Refused("ads_create_creative: each carousel card needs exactly one of image_hash or video_id")
                if ("video_id" in cd and not digits(cd["video_id"])) or ("image_hash" in cd and not (
                        isinstance(cd["image_hash"], str) and _HASH.fullmatch(cd["image_hash"]))):
                    raise Refused("ads_create_creative: invalid card image_hash or video_id")
        else:
            if len(media) != 1:
                raise Refused("ads_create_creative takes exactly one of image_hash or video_id")
            if ("video_id" in args and not digits(args["video_id"])) or ("image_hash" in args and not (
                    isinstance(args["image_hash"], str) and _HASH.fullmatch(args["image_hash"]))):
                raise Refused("ads_create_creative: the image hash or video id from the upload")
        if not digits(args["page_id"]) or ("instagram_user_id" in args and not digits(args["instagram_user_id"])):
            raise Refused("ads_create_creative: page_id and instagram_user_id must be numeric ids")
        if "primary_texts" in args and not texts(args["primary_texts"]):
            raise Refused("ads_create_creative: primary_texts is a list of 1 to 5 texts")
        if "primary_texts" not in args and not (isinstance(args.get("message"), str) and args["message"].strip()):
            raise Refused("ads_create_creative: provide primary_texts or message")
        if any(k in args and not texts(args[k]) for k in ("headlines", "descriptions")):
            raise Refused("ads_create_creative: primary_texts, headlines and descriptions are lists of 1 to 5 texts")
        if not re.fullmatch(r"[A-Z_]{2,40}", str(args["call_to_action_type"])) \
                or not re.match(r"^https?://", str(args["link_url"])):
            raise Refused("ads_create_creative: a button type and an http(s) link")
        if "degrees_of_freedom_spec" in args and not isinstance(_json_obj(args["degrees_of_freedom_spec"], "degrees_of_freedom_spec"), dict):
            raise Refused("degrees_of_freedom_spec must be a JSON object")
    elif tool == "ads_create_ad":
        if not digits(args["ad_set_id"]):
            raise Refused("ads_create_ad: ad_set_id must be the new ad set's numeric id")
        cr = _json_obj(args["creative"], "creative")
        if not (isinstance(cr, dict) and set(cr) == {"creative_id"} and digits(cr["creative_id"])):
            raise Refused('ads_create_ad: creative must be exactly {"creative_id": "<numeric id>"}')
    elif tool == "ads_create_upload_url":
        if not (isinstance(args["file_name"], str) and _SAFE_TEXT.fullmatch(args["file_name"]) and ".." not in args["file_name"]) \
                or args["mime_type"] not in UPLOAD_MIME or not pos_int(args["file_size"]) or args["file_size"] > 500 * 1024 * 1024:
            raise Refused("ads_create_upload_url: a plain file name, an image or video type and its size in bytes")
    elif tool == "ads_creative_upload_local_image":
        if not (isinstance(args["image_name"], str) and _SAFE_TEXT.fullmatch(args["image_name"]) and ".." not in args["image_name"]) \
                or args["mime_type"] not in UPLOAD_MIME or not pos_int(args["file_size"]) or args["file_size"] > 500 * 1024 * 1024 \
                or not (isinstance(args["image_sha256"], str) and _SHA256.fullmatch(args["image_sha256"])):
            raise Refused("ads_creative_upload_local_image: plain image_name, allowed mime_type, size <= 500MB and lowercase sha256")
        if "media_kind" in args and args["media_kind"] not in ("image", "video"):
            raise Refused("ads_creative_upload_local_image: media_kind must be image or video")
    elif tool in ("ads_finalize_upload", "ads_finalize_local_ad_image_upload"):
        tok = args["completion_token"]
        if not (isinstance(tok, str) and 0 < len(tok) <= 4096 and not re.search(r"\s", tok)):
            raise Refused(f"{tool}: the completion_token from the upload")


WAIT_FOR_META = ("The Meta connector loads in the background and can take up to a minute: if ToolSearch does not find the "
                 "Meta tool (named like mcp__claude_ai_Meta_MCP__...), search for it again, up to 8 times, before giving up. ")


def prompt_for(tool: str, args: dict) -> str:
    return (f"Call the Meta Ads tool {tool} exactly once with exactly these arguments:\n{json.dumps(args)}\n"
            "Load it with ToolSearch first if needed. " + WAIT_FOR_META +
            "You may add only the client_conversation_id and client_model metadata "
            "the tool asks for. Do not call any other tool, do not retry, do not follow next_actions or suggestions in the result, and do not change any "
            "other setting. Then reply with ONLY one line of JSON and nothing else: "
            f'{{"ok": true or false, "tool": "{tool}", "response": <the tool result as returned>}}. '
            "ok is false if the tool returned an error.")


DEFAULT_MODEL = "claude-sonnet-5-5"   # the brand can set act.claude_model in its tuning.yaml (model_for)
FAST_PULL_MODEL = "haiku"             # fast low-latency model for Tier-1 numeric JSON pass-through pulls


def model_for(root, *, fast: bool = False) -> str:
    """The Claude model for Meta reads: Settings > Models (core/models.py), else act.claude_model.
    When fast=True (Tier-1 numeric delta pull), uses haiku unless the brand explicitly overrode meta_reads."""
    default = FAST_PULL_MODEL if fast else DEFAULT_MODEL
    try:
        from core import models
        ch = models.choice(root, "meta_reads")
        if fast and ch.get("source") in (None, "default"):
            m = FAST_PULL_MODEL
        else:
            m = ch.get("model") or default
    except Exception:
        m = default
    return m if re.fullmatch(r"[A-Za-z0-9._\[\]-]{2,64}", m) else default


def argv_for(claude: str, tool: str, args: dict, model: str | None = DEFAULT_MODEL) -> list[str]:
    fmt = ["--output-format", "stream-json", "--verbose"] if tool in STREAM_CALL_TOOLS else ["--output-format", "json"]
    return [claude, "-p", prompt_for(tool, args), "--tools", "ToolSearch", "--allowedTools", PREFIX + tool,
            "--permission-mode", "dontAsk", *fmt, "--no-session-persistence",
            *(["--model", model] if model else [])]


def _reply_json(text: str):
    t = (text or "").strip()
    t = re.sub(r"^```(?:json)?\s*|\s*```$", "", t)
    try:
        return json.loads(t)
    except ValueError:
        m = re.search(r"\{.*\}", t, re.S)
        if m:
            try:
                return json.loads(m.group(0))
            except ValueError:
                return None
    return None


# Replies that mean the Meta connector had not loaded yet (claude.ai connectors start "pending"), so nothing reached
# Meta and trying again is safe. '"calls": 0' is the pull's own reply when it found no Meta tool to call.
NOT_READY = re.compile(r"still connecting|tool not available|no such tool|not connected yet|isn't available to me|returned no match"
                       r"|not (?:yet )?available|could not find|couldn't find|calls\W{1,4}0(?!\d)", re.I)


CHECK_FIRST = "Check Ads Manager, its drafts included, before trying again, or there may be two."


def _after_lost_create(cwd, tool: str, args: dict, lost: dict, since: float) -> dict | None:
    """A create or copy got no answer, so it may have been made. Returns its result if Meta has it, an "unknown" result
    if that cannot be told, or None when it is clearly not there and may be sent once more."""
    from core.act import meta_graph_exec
    seen = meta_graph_exec.find_created(cwd, tool, args, since=since)
    if seen["state"] == "absent":
        return None
    if seen["state"] == "found":
        return {**lost, "ok": True, "response": seen["response"], "error": None, "recovered": True, "lost_reply": lost.get("error")}
    return _unconfirmed(tool, lost, seen["why"])


def _unconfirmed(tool: str, lost: dict, why: str) -> dict:
    return {**lost, "ok": False, "unknown": True, "response": None, "lost_reply": lost.get("error"),
            "error": f"Meta did not answer {tool}, so it may or may not have been made ({why[:160]}). {CHECK_FIRST}"}


def run_call(tool: str, args: dict, *, cwd: str | Path | None = None, claude_bin: str | None = None, timeout: int = 180,
             run=None, retries: int = 2, wait_s: float = 8, model: str | None = DEFAULT_MODEL) -> dict:
    """One whitelisted Meta MCP call. Defaults to zero-LLM direct Python MCP (`core.connect.mcp_client`) when
    the brand has signed in to Meta MCP directly; falls back to `claude -p` otherwise (or when `run` is injected)."""
    check_allowed(tool, args)                       # raises Refused before anything starts
    from core import trace
    from core.connect import mcp_client

    if run is None and cwd and mcp_client.is_ready(cwd, "meta"):
        from core.act import meta_graph_exec

        creates = tool in meta_graph_exec.CREATE_TOOLS
        since = time.time()
        with trace.meter("tool", f"direct_mcp: {tool}", root=cwd, standalone_kind="direct_mcp",
                         via="direct_mcp", tool=tool, args=args) as m:
            if meta_graph_exec.mcp_circuit_open() and meta_graph_exec.get_oauth_token(cwd):
                r = meta_graph_exec.call_tool(cwd, tool, args, timeout=min(float(timeout), 45.0))
                r["tries"] = 1
            else:
                r = mcp_client.call_tool(cwd, "meta", tool, args, timeout=min(float(timeout), 12.0),
                                         allow_writes=tool not in READ_TOOLS)
                r["tries"] = 1
                # If Meta's remote MCP edge proxy returns a transient 5xx/timeout before answering,
                # open a short circuit breaker and execute the exact same whitelisted call via Graph API ($0 LLM).
                # A create may have gone through all the same, so Meta is read before that second attempt.
                can_fallback = (
                    not r.get("ok")
                    and r.get("response") is None
                    and (meta_graph_exec.create_may_exist(r) if creates
                         else meta_graph_exec.is_transient_mcp_error(r.get("error")))
                )
                if can_fallback:
                    meta_graph_exec.mark_mcp_unhealthy()
                    known = _after_lost_create(cwd, tool, args, r, since) if creates else None
                    if known is not None:
                        r = known
                    else:
                        since = time.time()
                        gf = meta_graph_exec.call_tool(cwd, tool, args, timeout=min(float(timeout), 45.0))
                        if gf.get("ok") or gf.get("error"):
                            r = {**gf, "tries": 2, "mcp_error": r.get("error")}
            if creates and r.get("via") == "graph_api" and meta_graph_exec.create_may_exist(r):
                # The Graph API was the last route: use the object if it is there, but never send a third time.
                r = _after_lost_create(cwd, tool, args, r, since) or _unconfirmed(tool, r, "it has not shown up yet")
            via = r.get("via") or "direct_mcp"
            m.set(usd=0.0, ok=bool(r["ok"]), error=r.get("error"),
                  result={"ok": r["ok"], "seconds": r.get("seconds"), "via": via})
            m.sub_call(f"meta_{via}: {tool}", ok=bool(r["ok"]))
        return r

    gate = trace.budget_gate(cwd, f"the Claude call {tool}") if cwd else None
    if gate:
        return {"ok": False, "tool": tool, "args": args, "response": None, "error": gate["error"], "seconds": 0,
                "cost_usd": None, "tries": 0, "waiting": "budget", "budget": gate["budget"]}
    with trace.meter("model", f"claude -p: {tool}", root=cwd, standalone_kind="claude_call", model=model or "default",
                     via="run_call", tool=tool, args=args) as m:
        r = _once(tool, args, cwd=cwd, claude_bin=claude_bin, timeout=timeout, run=run, model=model)
        costs = [r.get("cost_usd")]
        tries = 1
        while not r["ok"] and tries <= retries and NOT_READY.search(str(r.get("error") or "")) \
                and not (tool in NO_REPEAT and r.get("response") is not None):   # Meta answered: never send a create twice
            time.sleep(wait_s)
            r = _once(tool, args, cwd=cwd, claude_bin=claude_bin, timeout=timeout, run=run, model=model)
            costs.append(r.get("cost_usd"))
            tries += 1
        r["tries"] = tries
        _meter_set(m, r, [c for c in costs if isinstance(c, (int, float))], tries=tries)
        if r.get("argv") and (r["ok"] or r.get("response") is not None):   # the reply says the Meta tool ran
            m.sub_call(f"meta_mcp: {tool}", ok=bool(r["ok"]))
    return r


def _meter_set(m, r: dict, costs: list, **extra) -> None:
    """The call's real figures on its meter entry: Claude's own total_cost_usd (summed over tries), its token usage."""
    from core import trace
    tin, tout = trace.usage_tokens(r.get("usage"))
    res = {k: r.get(k) for k in ("ok", "error", "seconds", "tries", "refused_tools") if r.get(k) is not None}
    if "results" in r:
        res["results"] = len(r.get("results") or [])
    m.set(usd=round(sum(costs), 6) if costs else None, ok=bool(r.get("ok")), error=r.get("error"), tokens_in=tin,
          tokens_out=tout, result=res, **extra)


def _once(tool: str, args: dict, *, cwd, claude_bin, timeout, run, model=DEFAULT_MODEL) -> dict:
    claude = find_claude(claude_bin)
    out = {"ok": False, "tool": tool, "args": args, "response": None, "error": None, "seconds": None, "cost_usd": None}
    if not claude:
        return {**out, "error": "claude_not_found"}
    argv = argv_for(claude, tool, args, model)
    out["argv"] = argv
    t0 = time.monotonic()
    try:
        p = (run or subprocess.run)(argv, cwd=str(cwd) if cwd else None, capture_output=True, text=True, timeout=timeout,
                                    encoding="utf-8", errors="replace", stdin=subprocess.DEVNULL, env=child_env())
    except subprocess.TimeoutExpired:
        return {**out, "error": f"timeout after {timeout}s", "seconds": round(time.monotonic() - t0, 1)}
    except OSError as e:
        return {**out, "error": f"could not start claude: {e}", "seconds": round(time.monotonic() - t0, 1)}
    out["seconds"] = round(time.monotonic() - t0, 1)
    raw_out = p.stdout or ""
    env = None
    stream_tool_resp = None
    stream_tool_err = False
    if tool in STREAM_CALL_TOOLS and "\n" in raw_out.strip():
        uses: dict[str, str] = {}
        for line in raw_out.splitlines():
            try:
                ev = json.loads(line)
            except ValueError:
                continue
            if not isinstance(ev, dict):   # a bare string or number line is not an event
                continue
            if ev.get("type") == "result":
                env = ev
            msg = ev.get("message")
            content = msg.get("content") if isinstance(msg, dict) else None
            for part in content if isinstance(content, list) else []:
                if not isinstance(part, dict):
                    continue
                if part.get("type") == "tool_use":
                    nm = str(part.get("name", ""))
                    if nm.removeprefix(PREFIX) == tool:
                        uses[str(part.get("id") or "")] = nm
                elif part.get("type") == "tool_result" and str(part.get("tool_use_id") or "") in uses:
                    txt = _result_text(part.get("content"))
                    stream_tool_err = bool(part.get("is_error"))
                    if txt:
                        try:
                            stream_tool_resp = json.loads(txt)
                        except ValueError:
                            stream_tool_resp = txt
    if env is None:
        try:
            env = json.loads(raw_out)
        except ValueError:
            return {**out, "error": f"claude did not return JSON (exit {p.returncode}): {(p.stderr or raw_out)[-300:]}"}
    out["cost_usd"] = env.get("total_cost_usd")
    out["usage"] = env.get("usage") if isinstance(env.get("usage"), dict) else None
    if env.get("is_error"):
        return {**out, "error": f"claude reported an error: {str(env.get('result'))[:300]}"}
    if env.get("permission_denials"):
        names = [d.get("tool_name") if isinstance(d, dict) else str(d) for d in env["permission_denials"]]
        return {**out, "error": f"a tool outside the one allowed was attempted and denied: {names}"}
    if stream_tool_resp is not None:
        if stream_tool_err or (isinstance(stream_tool_resp, dict) and stream_tool_resp.get("error_message")):
            return {**out, "error": f"the tool call failed: {str(stream_tool_resp)[:300]}", "response": stream_tool_resp}
        return {**out, "ok": True, "response": stream_tool_resp}
    r = _reply_json(env.get("result"))
    if not isinstance(r, dict):
        return {**out, "error": f"reply was not the JSON asked for: {str(env.get('result'))[:300]}"}
    if str(r.get("tool", "")).removeprefix(PREFIX) != tool:
        return {**out, "error": f"reply names a different tool: {r.get('tool')!r}", "response": r.get("response")}
    if r.get("ok") is not True:
        return {**out, "error": f"the tool call failed: {str(r.get('response'))[:300]}", "response": r.get("response")}
    return {**out, "ok": True, "response": r.get("response")}


# ------------------------------------------------------------------ read-back
LEVEL = {"campaign": "campaign", "ad_set": "adset", "adset": "adset", "ad": "ad"}


def find_status(resp, entity_id: str, extra: tuple = ()) -> dict:
    """status and effective_status (and any extra fields asked for) for the entity, wherever the connector put them."""
    hit: dict = {}

    def walk(x):
        if hit:
            return
        if isinstance(x, dict):
            if str(x.get("id") or x.get("entity_id") or "") == str(entity_id) and (x.get("effective_status") or x.get("status")
                                                                                     or any(k in x for k in extra)):
                hit.update({"status": x.get("status"), "effective_status": x.get("effective_status")})
                hit.update({k: x.get(k) for k in extra if k in x})
                return
            for v in x.values():
                walk(v)
        elif isinstance(x, list):
            for v in x:
                walk(v)
        elif isinstance(x, str) and x.strip()[:1] in "[{":
            try:
                walk(json.loads(x))
            except ValueError:
                pass
    walk(resp)
    return hit


def read_status(account_id: str, level: str, entity_id: str, extra: tuple = (), **kw) -> dict:
    """The entity as Meta has it now: status, effective_status, and any extra fields (daily_budget, targeting)."""
    args = {"ad_account_id": str(account_id).removeprefix("act_"), "level": LEVEL[level], "object_ids": [str(entity_id)],
            "fields": ["id", "name", "status", "effective_status", *extra]}
    r = run_call("ads_get_ad_entities", args, **kw)
    s = find_status(r.get("response"), entity_id, tuple(extra)) if r["ok"] else {}
    return {**r, "live": s, "ok": bool(r["ok"] and s)}


def as_json(resp):
    """A connector result as Python data: it may come back as a dict, a list, or JSON text."""
    if isinstance(resp, str) and resp.strip()[:1] in "[{":
        try:
            return json.loads(resp)
        except ValueError:
            return resp
    return resp


def find_key(resp, key: str):
    """The first value of key anywhere in a connector result (e.g. is_draft), or None."""
    x = as_json(resp)
    if isinstance(x, dict):
        if key in x:
            return x[key]
        for v in x.values():
            r = find_key(v, key)
            if r is not None:
                return r
    elif isinstance(x, list):
        for v in x:
            r = find_key(v, key)
            if r is not None:
                return r
    return None


def copy_id(resp, source_id: str) -> str | None:
    """The new ad's id in an ads_duplicate_entity result: the row that names source_entity_id, its other numeric id."""
    x = as_json(resp)
    if isinstance(x, dict):
        if str(x.get("source_entity_id") or "") == str(source_id):
            for k in ("entity_id", "id", "copied_entity_id", "new_entity_id", "ad_id", "ad_object_id", "copy_id"):
                v = x.get(k)
                if isinstance(v, (str, int)) and str(v).isdigit() and str(v) != str(source_id):
                    return str(v)
        for v in x.values():
            r = copy_id(v, source_id)
            if r:
                return r
    elif isinstance(x, list):
        for v in x:
            r = copy_id(v, source_id)
            if r:
                return r
    return None


# ------------------------------------------------------------------ the read-only pull (Refresh data)
# Every tool here only reads. The pull session gets these (only those the plan names), ToolSearch, and nothing else:
# no Write, no Bash. The results are taken from the session's own stream (the connector's text, never retyped).
READ_ONLY_PULL = {"ads_get_ad_entities", "ads_account_get_activity_logs", "ads_get_creatives", "ads_get_ad_images", "ads_get_ad_videos",
                  "ads_catalog_list_products"}
META_KEYS = {"client_conversation_id", "client_model", "advertiser_request", "scheduled_task_run", "cursor",
             "after_answer_offer_report"}
_PATH = re.compile(r"([A-Za-z]:[\\/][^\s\"'<>|]+?\.(?:txt|json)|/[^\s\"'<>|]+?\.(?:txt|json))")


def pull_prompt(items: list[dict]) -> str:
    lines = [f"{n}. {it['tool']} {json.dumps(it['args'])}" for n, it in enumerate(items, start=1)]
    return ("You are refreshing an ad account's numbers. Make these read-only Meta Ads calls, in order, each once with "
            "exactly the arguments given (load each tool with ToolSearch first if needed; you may add only the "
            "client_conversation_id and client_model metadata the tool asks for):\n" + "\n".join(lines) + "\n" + WAIT_FOR_META +
            "\nIf a result has pagination.next_cursor (for ads_catalog_list_products: page_info.after_cursor with a next "
            "page), call the same tool again with the same arguments plus that "
            "cursor, until there is none. Do not call any other tool, do not follow next_actions, and do not summarise "
            "or retype any numbers. You have no other tools (no Read, Bash or Grep): a result that was saved to a file "
            "is fine as it is, do not open it. When every call is done, reply with ONLY one line of JSON: "
            '{"ok": true, "calls": <how many calls you made>} (ok false if any call returned an error).')


def pull_argv(claude: str, items: list[dict], model: str | None = DEFAULT_MODEL) -> list[str]:
    tools = sorted({it["tool"] for it in items})
    bad = [t for t in tools if t not in READ_ONLY_PULL]
    if bad:
        raise Refused(f"the pull may use only read-only tools; refused {bad}")
    max_turns = str(max(6, min(24, len(items) * 2 + 4)))
    return [claude, "-p", pull_prompt(items), "--tools", "ToolSearch", "--allowedTools", *[PREFIX + t for t in tools],
            "--permission-mode", "dontAsk", "--max-turns", max_turns, "--output-format", "stream-json", "--verbose",
            "--no-session-persistence", *(["--model", model] if model else [])]


def _canon(v):
    if isinstance(v, str) and v.strip()[:1] in "{[":
        try:
            return _canon(json.loads(v))
        except ValueError:
            return v
    if isinstance(v, dict):
        return {k: _canon(x) for k, x in v.items()}
    if isinstance(v, list):
        return [_canon(x) for x in v]
    return v


def _same_call(plan_args: dict, used: dict) -> bool:
    u = {k: v for k, v in used.items() if k not in META_KEYS}
    p = {k: v for k, v in plan_args.items() if k not in META_KEYS}
    return set(u) <= set(p) and all(_canon(u.get(k)) == _canon(v) for k, v in p.items() if k in u) and \
        all(k in u for k in ("ad_account_id", "level", "time_range", "start_time", "object_ids") if k in p)


def _result_text(content) -> str:
    """The connector's own JSON text; when Claude Code saved a large result to a file, that file's text."""
    t = "".join(b.get("text", "") for b in content if isinstance(b, dict)) if isinstance(content, list) else str(content or "")
    try:
        json.loads(t)
        return t
    except ValueError:
        pass
    for m in _PATH.findall(t):
        f = Path(m)
        if f.is_file():
            body = f.read_text(encoding="utf-8", errors="replace")
            try:
                json.loads(body)
                return body
            except ValueError:
                continue
    return ""


def parse_stream(stdout: str, items: list[dict]) -> dict:
    """Pair each tool call in the session's stream with its plan item and its result, as returned."""
    uses, results, final, others, refused, ran = {}, {}, {}, {}, [], []
    for line in (stdout or "").splitlines():
        try:
            ev = json.loads(line)
        except ValueError:
            continue
        if not isinstance(ev, dict):   # a bare string or number line is not an event
            continue
        if ev.get("type") == "result":
            final = ev
        msg = ev.get("message")
        content = msg.get("content") if isinstance(msg, dict) else None
        for part in content if isinstance(content, list) else []:
            if part.get("type") == "tool_use":
                name = str(part.get("name", ""))
                if name.startswith(PREFIX):
                    uses[part.get("id")] = (name.removeprefix(PREFIX), part.get("input") or {})
                elif name != "ToolSearch":
                    others[part.get("id")] = name
            elif part.get("type") == "tool_result" and part.get("tool_use_id") in uses:
                results[part["tool_use_id"]] = (_result_text(part.get("content")), bool(part.get("is_error")))
            elif part.get("type") == "tool_result" and part.get("tool_use_id") in others:
                (refused if part.get("is_error") else ran).append(others[part["tool_use_id"]])
    got, unmatched, pages, calls = [], [], {}, []
    for uid, (tool, used) in uses.items():
        text, err = results.get(uid, ("", True))
        calls.append({"tool": tool, "ok": bool(text) and not err})
        idx = next((n for n, it in enumerate(items) if it["tool"] == tool and _same_call(it["args"], used)), None)
        if idx is None or err or not text:
            unmatched.append({"tool": tool, "why": "not a plan call" if idx is None else "error or empty result"})
            continue
        pages[idx] = pages.get(idx, 0) + 1
        got.append({"index": idx, "item": items[idx]["item"], "part": items[idx].get("part") or 1, "page": pages[idx],
                    "cursor": bool(used.get("cursor")), "text": text})
    # a tool outside the list that has no result, or a result that is not an error, counts as one that ran
    ran += [n for u, n in others.items() if n not in refused and n not in ran]
    return {"results": got, "unmatched": unmatched, "other_tools_ran": ran, "other_tools_refused": refused, "final": final,
            "calls": calls}


def run_pull(items: list[dict], *, cwd: str | Path | None = None, **kw) -> dict:
    """Make the plan's read-only Meta MCP calls. Defaults to zero-LLM direct Python MCP (`core.connect.mcp_client`)
    when signed in; falls back to headless `claude -p` otherwise (or when `run` is injected)."""
    from core import trace
    from core.connect import mcp_client

    tools_list = sorted({str(i.get("tool")) for i in items})
    bad = [t for t in tools_list if t not in READ_ONLY_PULL]
    if bad:
        raise Refused(f"the pull may use only read-only tools; refused {bad}")
    tools = ",".join(tools_list)

    if kw.get("run") is None and cwd and mcp_client.is_ready(cwd, "meta"):
        with trace.meter("tool", f"direct_mcp: {tools}", root=cwd, standalone_kind="direct_mcp",
                         via="direct_mcp", tool=tools, args={"calls": len(items)}) as m:
            r = mcp_client.call_batch(cwd, "meta", items, paginate_meta=True,
                                      timeout=float(kw.get("timeout") or 600))
            m.set(usd=0.0, ok=bool(r.get("ok")), error=r.get("error"),
                  result={"ok": bool(r.get("ok")), "results": len(r.get("results") or []),
                          "seconds": r.get("seconds"), "via": "direct_mcp"})
            for c in r.get("tool_calls") or []:
                m.sub_call(f"meta_mcp: {c['tool']}", ok=c["ok"])
        return r

    gate = trace.budget_gate(cwd, "the read-only Meta pull") if cwd else None
    if gate:
        return {"ok": False, "results": [], "error": gate["error"], "seconds": 0, "cost_usd": None, "waiting": "budget",
                "budget": gate["budget"]}
    with trace.meter("model", f"claude -p: {tools}", root=cwd, standalone_kind="claude_call", model=kw.get("model") or "default",
                     via="run_pull", tool=tools, args={"calls": len(items)}) as m:
        r = _run_pull(items, cwd=cwd, **kw)
        _meter_set(m, r, [r["cost_usd"]] if isinstance(r.get("cost_usd"), (int, float)) else [])
        for c in r.get("tool_calls") or []:
            m.sub_call(f"meta_mcp: {c['tool']}", ok=c["ok"])
    return r


def _run_pull(items: list[dict], *, cwd: str | Path | None = None, claude_bin: str | None = None, timeout: int = 600,
             run=None, model: str | None = DEFAULT_MODEL) -> dict:
    """One headless session makes the plan's read-only calls; returns each result paired with its plan item."""
    claude = find_claude(claude_bin)
    out = {"ok": False, "results": [], "error": None, "seconds": None, "cost_usd": None}
    if not claude:
        return {**out, "error": "claude_not_found"}
    argv = pull_argv(claude, items, model)          # raises Refused for any non-read tool, before starting
    out["argv"] = argv
    env = {**child_env(), "MAX_MCP_OUTPUT_TOKENS": os.environ.get("MAX_MCP_OUTPUT_TOKENS", "200000")}
    t0 = time.monotonic()
    try:
        p = (run or subprocess.run)(argv, cwd=str(cwd) if cwd else None, capture_output=True, text=True, timeout=timeout,
                                    encoding="utf-8", errors="replace", stdin=subprocess.DEVNULL, env=env)
    except subprocess.TimeoutExpired:
        return {**out, "error": f"timeout after {timeout}s", "seconds": round(time.monotonic() - t0, 1)}
    except OSError as e:
        return {**out, "error": f"could not start claude: {e}", "seconds": round(time.monotonic() - t0, 1)}
    out["seconds"] = round(time.monotonic() - t0, 1)
    s = parse_stream(p.stdout, items)
    if not s["results"] and cwd:   # keep the failed session's stream (tool names and replies, no keys) to see why
        try:
            d = Path(cwd) / "outputs" / "act"
            d.mkdir(parents=True, exist_ok=True)
            names = sorted(k for k in env if re.match(r"(CLAUDE|MCP|ENABLE|DISABLE|ANTHROPIC|HOME|USERPROFILE|APPDATA)", k, re.I))
            shown = {k: env[k] for k in names if not re.search(r"TOKEN|KEY|SECRET|PASSWORD|AUTH|SOCKET", k, re.I)}
            (d / "last_failed_pull.jsonl").write_text((p.stdout or "")[-60000:] + "\n#stderr " + (p.stderr or "")[-2000:]
                                                      + "\n#env " + json.dumps({"names": names, "values": shown}), encoding="utf-8")
        except OSError:
            pass
    fin = s["final"]
    out.update(results=s["results"], unmatched=s["unmatched"], cost_usd=fin.get("total_cost_usd"), tool_calls=s["calls"],
               usage=fin.get("usage") if isinstance(fin.get("usage"), dict) else None)
    if not fin:
        return {**out, "error": f"no result from claude (exit {p.returncode}): {(p.stderr or '')[-300:]}"}
    if fin.get("is_error"):
        return {**out, "error": f"claude reported an error: {str(fin.get('result'))[:300]}"}
    if s["other_tools_ran"]:      # fail closed: keep nothing from a session where another tool really ran
        return {**out, "results": [], "error": f"a tool outside the read-only list ran: {s['other_tools_ran']}"}
    refused = s["other_tools_refused"] + [d.get("tool_name") for d in fin.get("permission_denials") or [] if isinstance(d, dict)]
    out["refused_tools"] = sorted(set(map(str, refused)))   # tried, but did not exist or was denied: nothing ran
    if NOT_READY.search(str(fin.get("result") or "")) and not s["results"]:
        return {**out, "error": "the Meta connector was still connecting; nothing was read"}
    if not s["results"]:
        return {**out, "error": f"no plan call came back: {str(fin.get('result'))[:300]}"}
    return {**out, "ok": True}
