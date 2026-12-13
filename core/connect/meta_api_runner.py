"""Meta reads through the Graph API with the owner's read-only token: no AI model, no tokens, no cost.

The Meta connector route asks a headless Claude to make the plan's read-only calls (core/act/mcp_runner.run_pull). This
module answers the SAME plan items itself, straight from graph.facebook.com, and hands each answer back in the
connector's own format ({"ad_entities": [...]}, {"result": "[...]"}, {"ad_creatives": [...]}, ...). So everything
after the fetch (meta_mcp.ingest, the today split, live status, structure, creatives, media, catalogue, breakdowns)
is one code path for both routes, and both keep the warehouse identical.

    runner = meta_api_runner.for_brand(root)      # None when the brand has no META_ACCESS_TOKEN
    r = runner.run_pull(items, cwd=root)          # same shape as mcp_runner.run_pull: {"ok", "results", "error", ...}

Safety: every request goes through meta_pull.GraphClient, which allows GET to graph.facebook.com only, and the token's
scopes are checked once per runner (meta_pull.check_token): a token that can change the account is refused.
"""

from __future__ import annotations

import json
import re
import time
from datetime import date, datetime, timedelta, timezone
from pathlib import Path

from core.connect import meta_pull as mp

ROUTE_LABEL = "Meta API, read-only token"
LEVEL = {"ad_account": "account", "account": "account", "campaign": "campaign", "adset": "adset", "ad": "ad"}
EDGE = {"campaign": "campaigns", "adset": "adsets", "ad": "ads"}
# Connector field -> (Graph field to ask for, how to read it back)
ACTION_TYPES = {
    "link_click": ["link_click"],
    "omni_landing_page_view": ["omni_landing_page_view", "landing_page_view"],
    "omni_add_to_cart": ["omni_add_to_cart", "add_to_cart", "offsite_conversion.fb_pixel_add_to_cart"],
    "omni_initiated_checkout": ["omni_initiated_checkout", "initiate_checkout", "offsite_conversion.fb_pixel_initiate_checkout"],
    "omni_purchase": ["omni_purchase", "purchase", "offsite_conversion.fb_pixel_purchase"],
    "3_second_video_plays": ["video_view"],
}
VALUE_TYPES = {"omni_purchase_values": ["omni_purchase", "purchase", "offsite_conversion.fb_pixel_purchase"]}
# Graph sends these as action lists ([{"action_type": "video_view", "value": ...}]); the connector sends the number.
# The 25/50/75/100% counts come back blank (None) for an ad Meta sent none for, never 0.
VIDEO_LISTS = {"video_thruplay_watched_actions", "video_play_actions", "video_avg_time_watched_actions",
               "video_continuous_2_sec_watched_actions", "video_p25_watched_actions", "video_p50_watched_actions",
               "video_p75_watched_actions", "video_p100_watched_actions"}
OPTIONAL = {"video_avg_time_watched_actions", "video_continuous_2_sec_watched_actions", "cost_per_video_view",
            "quality_ranking", "engagement_rate_ranking", "conversion_rate_ranking"}
# Entity fields the connector names flat that Graph only serves through the parent object.
NESTED = {"campaign_name": ("campaign", "name"), "adset_name": ("adset", "name"), "creative_id": ("creative", "id"),
          "product_group_id": ("product_group", "retailer_id")}
MAX_DROPS = 8          # unknown fields dropped and asked again, at most this many per call


class Refused(RuntimeError):
    pass


def _ids(level: str) -> list[str]:
    lv = LEVEL[level]
    return [f"{lv}_id", f"{lv}_name"]


def insight_fields(level: str, fields: list[str]) -> list[str]:
    """The Graph insights fields that answer the connector's field list at this level."""
    out: list[str] = []

    def add(*xs):
        for x in xs:
            if x not in out:
                out.append(x)
    for f in fields:
        if f == "amount_spent":
            add("spend")
        elif f in ACTION_TYPES:
            add("actions")
            if f == "link_click":
                add("inline_link_clicks")
        elif f in VALUE_TYPES:
            add("action_values")
        elif f == "cost_per_video_view":
            add("cost_per_action_type")
        elif f == "id" or f == "name":
            add(*_ids(level))
        elif f == "objective" and LEVEL[level] == "account":
            continue
        else:
            add(f)
    return out


def _action(row: dict, key: str, types: list[str]):
    """The raw value of the first action type found, None when Meta sent none (the connector answers null)."""
    items = {a.get("action_type"): a.get("value") for a in mp.lst(row.get(key)) if isinstance(a, dict)}
    for t in types:
        if t in items:
            return items[t]
    return None


def _flat(v):
    """A breakdown value the connector answers flat: an asset object becomes its id (an image its hash)."""
    if isinstance(v, dict):
        return v.get("id") or v.get("hash") or v.get("text") or json.dumps(v, ensure_ascii=False)
    return v


def insight_entity(level: str, fields: list[str], breakdowns: list[str], row: dict, currency: str) -> dict:
    """One Graph insights row -> the connector's entity, field for field."""
    lv = LEVEL[level]
    e: dict = {}
    for k in ("date_start", "date_stop"):
        if k in row:
            e[k] = row[k]
    for b in breakdowns:
        e[b] = _flat(row.get(b))
    for f in fields:
        if f == "amount_spent":
            e[f] = None if row.get("spend") is None else {"value": str(row["spend"]), "unit": currency}
        elif f == "link_click":
            e[f] = _action(row, "actions", ACTION_TYPES[f]) or row.get("inline_link_clicks")
        elif f in ACTION_TYPES:
            e[f] = _action(row, "actions", ACTION_TYPES[f])
        elif f in VALUE_TYPES:
            e[f] = _action(row, "action_values", VALUE_TYPES[f])
        elif f in VIDEO_LISTS:
            e[f] = _action(row, f, ["video_view"])
        elif f == "cost_per_video_view":
            e[f] = _action(row, "cost_per_action_type", ["video_view"])
        elif f == "id":
            e[f] = row.get(f"{lv}_id")
        elif f == "name":
            e[f] = row.get(f"{lv}_name")
        else:
            e[f] = row.get(f)
    # Ad days: the connector has no ad-level 3-second plays, so its plan asks for the cost per 3-second play and
    # meta_mcp derives them. Graph has the exact count in `actions` (video_view): send it too, and it wins.
    if lv == "ad" and "cost_per_video_view" in fields and "3_second_video_plays" not in fields:
        e["3_second_video_plays"] = _action(row, "actions", ACTION_TYPES["3_second_video_plays"])
    return e


def _graph_filter(flt: list[dict], level: str) -> list[dict]:
    out = []
    for f in flt or []:
        if not isinstance(f, dict):
            continue
        field = str(f.get("field") or "")
        if field == "amount_spent":
            field = "spend"
        out.append({**f, "field": field})
    return out


def _range(args: dict) -> tuple[date, date] | None:
    tr = args.get("time_range")
    if not tr:
        return None
    tr = json.loads(tr) if isinstance(tr, str) else tr
    return date.fromisoformat(tr["since"]), date.fromisoformat(tr["until"])


def _entity_fields(level: str, fields: list[str]) -> tuple[list[str], dict[str, tuple[str, str]]]:
    """Graph fields for an object lookup, with the flat names Graph serves through a parent (campaign{name})."""
    out, nested = [], {}
    for f in fields:
        if f in NESTED and not (level == "campaign" and f == "campaign_name"):
            parent, sub = NESTED[f]
            nested[f] = (parent, sub)
            spec = f"{parent}{{{sub}}}"
            if spec not in out:
                out.append(spec)
        elif f == "objective" and level == "ad":
            nested[f] = ("campaign", "objective")
            out.append("campaign{objective}")
        elif f != "amount_spent":
            out.append(f)
    return out, nested


def _unnest(x: dict, nested: dict[str, tuple[str, str]]) -> dict:
    for f, (parent, sub) in nested.items():
        p = x.get(parent)
        if isinstance(p, dict):
            x[f] = p.get(sub)
    for parent in {p for p, _ in nested.values()}:
        if parent in x and isinstance(x[parent], dict) and parent not in nested:
            x.pop(parent)
    return x


class GraphRunner:
    """Answers plan items from the Graph API. Same interface as core.act.mcp_runner for the calls a pull makes."""

    route = "api"

    def __init__(self, token: str, account_id: str = "", *, transport=None, sleep=time.sleep, check: bool = True):
        self.client = mp.GraphClient(token, transport=transport, sleep=sleep, log=lambda *_: None, max_retries=4)
        self._token = token
        self.account_id = str(account_id or "").removeprefix("act_")
        self._checked = not check
        self._acct: dict | None = None

    # -- the interface the sync uses
    def find_claude(self, *_a, **_k) -> str:
        return "graph-api"        # truthy: callers that ask "can a pull run here?" get yes, no Claude needed

    def model_for(self, *_a, **_k) -> str | None:
        return None

    def run_pull(self, items: list[dict], *, cwd=None, timeout: int = 600, model=None, **_kw) -> dict:
        from core import trace
        tools = ",".join(sorted({str(i.get("tool")) for i in items}))
        with trace.meter("tool", f"graph api: {tools}", root=cwd, standalone_kind="api_call", via="run_pull_api",
                         tool=tools, args={"calls": len(items)}) as m:
            r = self._run(items, timeout)
            m.set(usd=0.0, ok=bool(r.get("ok")), error=r.get("error"),
                  result={"results": len(r["results"]), "seconds": r.get("seconds"), "graph_calls": r.get("graph_calls")})
            for c in r.get("tool_calls") or []:
                m.sub_call(f"graph: {c['tool']}", ok=c["ok"])
        return r

    # -- the work
    def _run(self, items: list[dict], timeout: int) -> dict:
        t0 = time.monotonic()
        out = {"ok": False, "results": [], "unmatched": [], "error": None, "seconds": None, "cost_usd": 0.0,
               "refused_tools": [], "tool_calls": [], "route": "api"}
        try:
            self._check_token()
        except mp.ReadOnlyRefusal as e:
            return {**out, "error": f"token refused: {str(e).splitlines()[0]}", "seconds": round(time.monotonic() - t0, 1)}
        except mp.GraphError as e:
            return {**out, "error": f"token check failed: {e}", "seconds": round(time.monotonic() - t0, 1)}
        errors = []
        for idx, it in enumerate(items):
            if time.monotonic() - t0 > timeout:
                out["unmatched"].append({"tool": it.get("tool"), "why": "timeout"})
                continue
            tool = str(it.get("tool") or "")
            try:
                body = self.answer(tool, it.get("args") or {})
            except (mp.GraphError, Refused, ValueError, KeyError) as e:
                errors.append(f"{it.get('item')}: {str(e)[:160]}")
                out["unmatched"].append({"tool": tool, "why": str(e)[:200]})
                out["tool_calls"].append({"tool": tool, "ok": False})
                continue
            out["tool_calls"].append({"tool": tool, "ok": True})
            out["results"].append({"index": idx, "item": it["item"], "part": it.get("part") or 1, "page": 1, "cursor": False,
                                   "text": json.dumps(body, ensure_ascii=False)})
        out["seconds"] = round(time.monotonic() - t0, 1)
        out["graph_calls"] = self.client.calls
        out["ok"] = bool(out["results"]) or not items
        if errors:
            out["error"] = "; ".join(errors[:3]) + (f" (+{len(errors) - 3} more)" if len(errors) > 3 else "")
        return out

    def _check_token(self) -> None:
        if not self._checked:
            mp.check_token(self.client, self._token)
            self._checked = True

    def account(self, acct: str) -> dict:
        if self._acct is None:
            self.client.step = "account"
            self._acct = self.client.get(f"act_{acct}", {"fields": "currency,timezone_name,timezone_offset_hours_utc"})
        return self._acct

    def answer(self, tool: str, args: dict) -> dict:
        if tool == "ads_get_ad_entities":
            if args.get("object_ids") and not (args.get("time_range") or args.get("date_preset")):
                return self.entities(args)
            if args.get("date_preset") and "entity_lookup" in (args.get("reporting_purpose") or []):
                return self.live(args)
            return self.insights(args)
        if tool == "ads_account_get_activity_logs":
            return self.activity(args)
        if tool == "ads_get_creatives":
            return {"ad_creatives": self._by_ids(args.get("creative_ids") or [], args.get("fields") or [], "creatives")}
        if tool == "ads_get_ad_images":
            return self.images(args)
        if tool == "ads_get_ad_videos":
            return self.videos(args)
        if tool == "ads_catalog_list_products":
            return self.products(args)
        raise Refused(f"{tool} is not a read this route answers")

    # -- a GET that drops a field Graph does not know and asks again (the connector does the same quietly)
    def _get(self, kind: str, path: str, params: dict, fields: list[str], paged: bool) -> tuple[list | dict, list[str]]:
        fields = list(fields)
        for _ in range(MAX_DROPS + 1):
            p = {**params, "fields": ",".join(fields)}
            try:
                if paged:
                    return list(self.client.paged(path, p)), fields
                return self.client.get(path, p), fields
            except mp.FieldError as e:
                msg = str(e)
                bad = [b for b in {x.split("{")[0].split(".")[0] for x in fields}
                       if re.search(rf"(?<![A-Za-z0-9_]){re.escape(b)}(?![A-Za-z0-9_])", msg)]
                if not bad:
                    raise
                fields = [x for x in fields if x.split("{")[0].split(".")[0] not in bad]
        raise mp.GraphError({"message": f"{kind}: too many unknown fields", "code": 100}, 400)

    # -- insights
    def insights(self, args: dict, rng: tuple[date, date] | None = None) -> dict:
        acct = str(args.get("ad_account_id") or self.account_id).removeprefix("act_")
        level = str(args.get("level") or "ad_account")
        fields = list(args.get("fields") or [])
        bds = list(args.get("breakdowns") or [])
        currency = self.account(acct).get("currency") or ""
        p = {"level": LEVEL[level], "use_unified_attribution_setting": "true", "limit": mp.PAGE_LIMIT}
        rng = rng or _range(args)
        if rng:
            p["time_range"] = json.dumps({"since": str(rng[0]), "until": str(rng[1])})
        elif args.get("date_preset"):
            p["date_preset"] = args["date_preset"]
        if args.get("time_increment"):
            p["time_increment"] = str(args["time_increment"])
        if bds:
            p["breakdowns"] = ",".join(bds)
        flt = _graph_filter(args.get("filtering"), level)
        if args.get("object_ids"):
            flt.append({"field": f"{LEVEL[level]}.id", "operator": "IN", "value": [str(i) for i in args["object_ids"]]})
        if flt:
            p["filtering"] = json.dumps(flt)
        if str(args.get("sort") or "").startswith("amount_spent"):
            p["sort"] = str(args["sort"]).replace("amount_spent", "spend")
        self.client.step = f"insights_{LEVEL[level]}"
        want = insight_fields(level, fields)
        try:
            rows, _ = self._get("insights", f"act_{acct}/insights", p, want, paged=True)
        except mp.DataTooLarge:
            if not rng or rng[0] >= rng[1]:
                raise
            mid = rng[0] + timedelta(days=(rng[1] - rng[0]).days // 2)
            a = self.insights(args, (rng[0], mid))["ad_entities"]
            b = self.insights(args, (mid + timedelta(days=1), rng[1]))["ad_entities"]
            return {"ad_entities": a + b}
        return {"ad_entities": [insight_entity(level, fields, bds, r, currency) for r in rows]}

    # -- which campaigns, ad sets and ads are on now, with their spend over the preset
    def live(self, args: dict) -> dict:
        acct = str(args.get("ad_account_id") or self.account_id).removeprefix("act_")
        level = str(args.get("level"))
        if level not in EDGE:
            raise ValueError(f"live status at level {level!r}")
        currency = self.account(acct).get("currency") or ""
        fields = list(args.get("fields") or [])
        want, nested = _entity_fields(level, fields)
        if "amount_spent" in fields:
            want.append(f"insights.date_preset({args.get('date_preset') or 'last_7d'}){{spend}}")
        p = {"limit": mp.PAGE_LIMIT}
        for f in args.get("filtering") or []:
            if isinstance(f, dict) and f.get("field") == "effective_status":
                p["effective_status"] = json.dumps(list(f.get("value") or []))
        self.client.step = f"live_{level}"
        rows, _ = self._get("live", f"act_{acct}/{EDGE[level]}", p, want, paged=True)
        out = []
        for x in rows:
            x = _unnest(dict(x), nested)
            ins = mp.lst((x.pop("insights", None) or {}).get("data"))
            if "amount_spent" in fields:
                sp = ins[0].get("spend") if ins and isinstance(ins[0], dict) else None
                x["amount_spent"] = None if sp is None else {"value": str(sp), "unit": currency}
            out.append(x)
        return {"ad_entities": out}

    # -- settings of campaigns, ad sets or ads by id
    def entities(self, args: dict) -> dict:
        level = str(args.get("level"))
        want, nested = _entity_fields(level, list(args.get("fields") or []))
        got = self._by_ids(args.get("object_ids") or [], want, f"structure_{level}", nested=nested)
        return {"ad_entities": got}

    def _by_ids(self, ids: list, fields: list[str], step: str, nested: dict | None = None) -> list[dict]:
        out = []
        self.client.step = step
        for i in range(0, len(ids), 50):
            chunk = [str(x) for x in ids[i:i + 50]]
            body, _ = self._get(step, "", {"ids": ",".join(chunk)}, fields, paged=False)
            for k in chunk:
                x = (body or {}).get(k)
                if isinstance(x, dict):
                    out.append(_unnest(dict(x), nested or {}))
        return out

    # -- media
    def images(self, args: dict) -> dict:
        acct = str(args.get("ad_account_id") or self.account_id).removeprefix("act_")
        self.client.step = "media_images"
        rows, _ = self._get("images", f"act_{acct}/adimages", {"hashes": json.dumps([str(h) for h in args.get("hashes") or []])},
                            list(args.get("fields") or []), paged=True)
        return {"ad_images": rows}

    def videos(self, args: dict) -> dict:
        ids = [str(v) for v in args.get("video_ids") or []]
        fields = [f for f in (args.get("fields") or []) if f != "download_hd_url"] + ["source"]
        got = self._by_ids(ids, fields, "media_videos")
        for v in got:
            if v.get("source") and not v.get("download_hd_url"):
                v["download_hd_url"] = v["source"]
        found = {str(v.get("id")) for v in got}
        return {"ad_videos": got, "unresolved_video_ids": [v for v in ids if v not in found]}

    # -- catalogue products
    def products(self, args: dict) -> dict:
        cat = str(args.get("entity_id") or "")
        if not cat.isdigit():
            raise ValueError("catalogue id missing")
        want = ["id" if f == "product_id" else f for f in (args.get("fields") or ["id", "retailer_id", "name"])]
        want, nested = _entity_fields("product", want)
        if "id" not in want:
            want.insert(0, "id")
        p = {"limit": min(int(args.get("limit") or 100), mp.PAGE_LIMIT)}
        if args.get("filter"):
            p["filter"] = args["filter"] if isinstance(args["filter"], str) else json.dumps(args["filter"])
        self.client.step = "catalog_products"
        rows, _ = self._get("products", f"{cat}/products", p, want, paged=True)
        data = []
        for x in rows:
            x = _unnest(dict(x), nested)
            x["product_id"] = x.get("id")
            data.append(x)
        return {"data": data, "page_info": {"has_next_page": False}}

    # -- the activity log
    def activity(self, args: dict) -> dict:
        acct = str(args.get("ad_account_id") or self.account_id).removeprefix("act_")
        info = self.account(acct)
        try:
            off = float(info.get("timezone_offset_hours_utc") or 0)
        except (TypeError, ValueError):
            off = 0.0
        tz = timezone(timedelta(hours=off))
        st = args.get("start_time")
        since = int(datetime.fromisoformat(st).timestamp()) if st else int(time.time()) - 86400
        self.client.step = "activity_log"
        rows, _ = self._get("activity", f"act_{acct}/activities", {"since": since, "until": int(time.time()) + 60},
                            list(mp.ACTIVITY_FIELDS), paged=True)
        out = []
        for x in rows:
            try:
                when = datetime.strptime(str(x.get("event_time")), "%Y-%m-%dT%H:%M:%S%z").astimezone(tz)
            except ValueError:
                continue
            extra = x.get("extra_data")
            out.append({"event_type": x.get("translated_event_type") or x.get("event_type"), "actor_id": str(x.get("actor_id") or ""),
                        "actor_name": x.get("actor_name") or "", "object_id": str(x.get("object_id") or ""),
                        "object_name": x.get("object_name") or "", "application_name": x.get("application_name") or "",
                        "datetime": when.strftime("%m/%d/%Y at %I:%M %p"),
                        "extra_data": extra if isinstance(extra, str) else json.dumps(extra or {}, ensure_ascii=False)})
        return {"result": json.dumps(out, ensure_ascii=False)}


def token(root: Path) -> str | None:
    from core.connect import connections
    import os
    return (os.environ.get("META_ACCESS_TOKEN") or connections.env(Path(root)).get("META_ACCESS_TOKEN") or "").strip() or None


def route(root: Path) -> str:
    """The brand's Meta route from connections.yaml: "api" (read-only token, no AI) or "mcp" (connector in Claude)."""
    from core.connect import connections
    r = str(((connections.load(Path(root)).get("meta") or {}).get("route")) or "mcp").lower()
    return "api" if r in ("api", "token") else "mcp"


def for_brand(root: Path, *, transport=None) -> GraphRunner | None:
    """A runner for this brand when it reads Meta by token, else None (the connector route)."""
    from core.connect import connections
    if route(root) != "api":
        return None
    tok = token(root)
    if not tok:
        return None
    acct = str(((connections.load(Path(root)).get("meta") or {}).get("account_id")) or "")
    return GraphRunner(tok, acct, transport=transport)


def fallback_for_brand(root: Path, *, transport=None) -> GraphRunner | None:
    """Zero-LLM read-only Graph API fallback whenever a read-only META_ACCESS_TOKEN exists for this brand
    (even if connections.yaml uses `route: mcp`), so reads cost $0 when Direct Meta MCP is not signed in."""
    from core.connect import connections
    tok = token(root)
    if not tok:
        return None
    acct = str(((connections.load(Path(root)).get("meta") or {}).get("account_id")) or "")
    if not acct:
        return None
    return GraphRunner(tok, acct, transport=transport)
