"""The client's permissions checklist, and "Create client".

After a contract is signed (or when the agency starts it by hand) the client gets one link to a page with every access
to give: Meta, store orders, product costs, then Google Ads, GA4, Klaviyo and the courier. Each item has steps, a status
(not started, sent, received, verified) and the ways to give it.

Keys the client pastes (a read-only token, an API key) are written to clients/<brand>/.env on this computer and
nowhere else: not in the CRM database, not in any log, and never shown back. The CRM keeps only which key names arrived.

When Meta, orders and costs are in, "Create client" makes the brand the same way setup does (core.pack.setup.make_brand),
adds it to agency/brands.yaml, writes its connections.yaml, and the brand's own checklist carries on in the console.
"""

from __future__ import annotations

import json
import re
from argparse import Namespace
from datetime import datetime, timedelta
from pathlib import Path

from core.crm import envfile
from core.crm.store import CRM, new_id, new_token, now

STATUSES = ("not_started", "sent", "received", "verified", "not_needed")
STATUS_LABEL = {"not_started": "Not started", "sent": "Requested", "received": "Received", "verified": "Verified",
                "not_needed": "Not needed"}
MINIMUM = ("meta", "orders", "costs")
ACCOUNT = re.compile(r"^(act_)?\d{5,20}$")
DOMAIN = re.compile(r"^(?=.{4,253}$)[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?(?:\.[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?)+$")
UPLOAD_EXT = (".csv", ".xlsx", ".xls", ".tsv")
MAX_UPLOAD = 10_000_000


def F(name, label, secret=False, required=True, placeholder="", kind="text"):
    return {"name": name, "label": label, "secret": secret, "required": required, "placeholder": placeholder, "kind": kind}


ITEMS = [
    {"id": "meta", "title": "Meta ads", "required": True, "why": "So we can read your ads and results. Nothing changes without your yes.",
     "ways": [
         {"id": "partner", "label": "Add us as a partner (best)",
          "steps": ["Open business.facebook.com > Settings > Partners.", "Choose Add, then 'Give a partner access to your assets'.",
                    "Paste our Business ID: {meta_business_id}.", "Pick your ad account and your Facebook Page. Choose 'View performance' (or Analyst) only.",
                    "Type your ad account id below. It starts with act_ and is in Ads Manager's web address."],
          "fields": [F("ad_account_id", "Ad account id", placeholder="act_1234567890"), F("page_name", "Facebook Page name", required=False)],
          "confirm": "I have added you as a partner with view-only access"},
         {"id": "token", "label": "Paste a read-only token",
          "steps": ["Open business.facebook.com > Settings > System users. Add a system user with the Employee role.",
                    "Give it your ad account with 'View performance' only.", "Choose Generate token. Tick ads_read and read_insights only.",
                    "Paste the token below. It is saved on our computer only and never shown again."],
          "fields": [F("ad_account_id", "Ad account id", placeholder="act_1234567890"), F("META_ACCESS_TOKEN", "Read-only token", secret=True)]},
     ]},
    {"id": "orders", "title": "Store orders", "required": True, "why": "So we see real sales, not only what Meta claims.",
     "ways": [
         {"id": "shopify_collab", "label": "Shopify: accept our collaborator request",
          "steps": ["Type your store's myshopify address below. We will send a collaborator request.",
                    "In Shopify admin, open Settings > Users and permissions and accept it. We ask for Orders, Products and Analytics, view only."],
          "fields": [F("shop_domain", "Store address", placeholder="yourstore.myshopify.com")],
          "confirm": "I will accept the collaborator request when it arrives"},
         {"id": "shopify_token", "label": "Shopify: paste a read-only app token",
          "steps": ["Shopify admin > Settings > Apps and sales channels > Develop apps > Create an app.",
                    "Under Admin API scopes tick read_orders, read_products and read_inventory only. Install the app.",
                    "Copy the Admin API access token (it starts with shpat_) and paste it below."],
          "fields": [F("shop_domain", "Store address", placeholder="yourstore.myshopify.com"), F("SHOPIFY_ACCESS_TOKEN", "Admin API token", secret=True)]},
         {"id": "woocommerce", "label": "WooCommerce: paste a read-only key",
          "steps": ["WordPress admin > WooCommerce > Settings > Advanced > REST API > Add key.", "Set Permissions to Read. Generate the key.",
                    "Paste the consumer key and secret below."],
          "fields": [F("shop_domain", "Store web address", placeholder="yourstore.com"), F("WOO_CONSUMER_KEY", "Consumer key", secret=True),
                     F("WOO_CONSUMER_SECRET", "Consumer secret", secret=True)]},
         {"id": "export", "label": "Upload an orders export",
          "steps": ["Export the last 12 months of orders from your store as CSV.", "Upload it below. You can send a new one each week."],
          "fields": [F("file", "Orders file (CSV or Excel)", kind="file")]},
     ]},
    {"id": "costs", "title": "Product costs", "required": True, "why": "So we can count profit after ads, not just sales.",
     "ways": [
         {"id": "sheet", "label": "Share a Google Sheet",
          "steps": ["One row per product: SKU, product name, cost to make or buy, and the date it applies from.",
                    "Share it as Viewer with {agency_email}, then paste the link below."],
          "fields": [F("sheet_url", "Sheet link", placeholder="https://docs.google.com/spreadsheets/d/...")]},
         {"id": "upload", "label": "Upload a cost sheet",
          "steps": ["One row per product: SKU, product name, cost to make or buy.", "Upload it as CSV or Excel."],
          "fields": [F("file", "Cost sheet (CSV or Excel)", kind="file")]},
     ]},
    {"id": "google_ads", "title": "Google Ads", "required": False, "why": "Only if you run Google Ads.",
     "ways": [{"id": "manager", "label": "Accept our manager account request",
               "steps": ["Type your Google Ads customer id below (10 digits, top right in Google Ads).",
                         "We send a link request. Accept it in Google Ads > Admin > Access and security > Managers."],
               "fields": [F("customer_id", "Customer id", placeholder="123-456-7890")], "confirm": "I will accept the request"}]},
    {"id": "ga4", "title": "Google Analytics 4", "required": False, "why": "To see what people do on your site after the click.",
     "ways": [{"id": "viewer", "label": "Add us as a Viewer",
               "steps": ["GA4 > Admin > Property access management > Add users.", "Add {agency_email} with the Viewer role.",
                         "Type your property id below (Admin > Property details)."],
               "fields": [F("property_id", "Property id", placeholder="123456789")], "confirm": "I have added you as a Viewer"}]},
    {"id": "klaviyo", "title": "Klaviyo", "required": False, "why": "To read your email and SMS results. We never send from it.",
     "ways": [{"id": "key", "label": "Paste a read-only private key",
               "steps": ["Klaviyo > Settings > API keys > Create private API key.", "Choose Read-only access. Copy the key (it starts with pk_)."],
               "fields": [F("KLAVIYO_PRIVATE_API_KEY", "Read-only private key", secret=True)]}]},
    {"id": "courier", "title": "Courier", "required": False, "why": "To see where orders fail after the sale (returns, cash on delivery).",
     "ways": [
         {"id": "shiprocket", "label": "Shiprocket: an API user",
          "steps": ["Shiprocket > Settings > API > Configure. Make an API user (not your main login).", "Paste its email and password below."],
          "fields": [F("SHIPROCKET_EMAIL", "API user email", secret=True), F("SHIPROCKET_PASSWORD", "API user password", secret=True)]},
         {"id": "delhivery", "label": "Delhivery: an API token",
          "steps": ["Ask your Delhivery manager for a tracking API token.", "Paste it below."],
          "fields": [F("DELHIVERY_API_TOKEN", "API token", secret=True)]},
         {"id": "export", "label": "Upload a shipments export",
          "steps": ["Export the last 3 months of shipments with order id and status.", "Upload it below."],
          "fields": [F("file", "Shipments file (CSV or Excel)", kind="file")]},
     ]},
]
ITEM = {i["id"]: i for i in ITEMS}
SECRET_NAMES = {f["name"] for i in ITEMS for w in i["ways"] for f in w["fields"] if f["secret"]}


def spec(settings: dict | None = None) -> list[dict]:
    """The items with the agency's details filled into the steps (for the page and the console)."""
    st = settings or {}
    biz = st.get("meta_business_id") or "(we will send it to you)"
    mail = st.get("agency_email") or "the email we gave you"
    out = []
    for it in ITEMS:
        ways = [{**w, "steps": [s.replace("{meta_business_id}", biz).replace("{agency_email}", mail) for s in w["steps"]]}
                for w in it["ways"]]
        out.append({**it, "ways": ways})
    return out


def _row(r) -> dict:
    d = dict(r)
    d["items"] = json.loads(d.get("items") or "{}")
    return d


def items_state(o: dict) -> list[dict]:
    st = o.get("items") or {}
    return [{"id": i["id"], "title": i["title"], "required": i["required"], "status": (st.get(i["id"]) or {}).get("status", "not_started"),
             "way": (st.get(i["id"]) or {}).get("way"), "details": (st.get(i["id"]) or {}).get("details") or {},
             "keys": (st.get(i["id"]) or {}).get("keys") or [], "files": (st.get(i["id"]) or {}).get("files") or [],
             "at": (st.get(i["id"]) or {}).get("at")} for i in ITEMS]


def ready(o: dict) -> bool:
    st = o.get("items") or {}
    return all((st.get(k) or {}).get("status") in ("received", "verified") for k in MINIMUM)


def summary(o: dict) -> dict:
    s = items_state(o)
    return {**{k: v for k, v in o.items() if k != "token"}, "has_link": bool(o.get("token")), "list": s, "ready": ready(o),
            "done": sum(x["status"] in ("received", "verified", "not_needed") for x in s), "total": len(s),
            "minimum_missing": [x["title"] for x in s if x["id"] in MINIMUM and x["status"] not in ("received", "verified")]}


# ------------------------------------------------------------------ making one
def _brand_id(crm: CRM, name: str) -> str:
    from core.pack.agency import Agency  # noqa: PLC0415
    from core.pack.setup import slug  # noqa: PLC0415
    base = slug(name) or "client"
    taken = set(Agency(crm.repo).ids())
    with crm.db() as con:
        taken |= {r["brand_id"] for r in con.execute("SELECT brand_id FROM onboarding")}
    cand, n = base, 2
    while cand in taken or (crm.repo / "clients" / cand / "workspace.yaml").exists():
        cand = f"{base[:36]}-{n}"
        n += 1
    return cand


def ensure(crm: CRM, lead_id: str, by: str = "owner") -> dict:
    """The lead's open onboarding request, or a new one (with its link token)."""
    with crm.db() as con:
        r = con.execute("SELECT * FROM onboarding WHERE lead_id=? AND status IN ('open','ready') ORDER BY created_at DESC LIMIT 1",
                        (lead_id,)).fetchone()
    if r:
        return _row(r)
    lead = crm.get(lead_id)
    days = int(crm.settings().get("onboard_days") or 30)
    oid, token = new_id("O"), new_token()
    exp = (datetime.now() + timedelta(days=days)).isoformat(timespec="seconds")
    bid = _brand_id(crm, lead["brand_name"])
    items = {i["id"]: {"status": "not_started"} for i in ITEMS}
    with crm.db() as con:
        con.execute("INSERT INTO onboarding (id, lead_id, brand_id, brand_name, token, expires_at, items, status, created_at, updated_at) "
                    "VALUES (?,?,?,?,?,?,?,?,?,?)", (oid, lead_id, bid, lead["brand_name"], token, exp, json.dumps(items), "open", now(), now()))
        crm._activity(con, lead_id, "onboarding", f"Access checklist started for {lead['brand_name']} (brand id {bid})", by=by)
        crm.log(con, by, "onboarding", oid, "create", {"lead": lead_id, "brand_id": bid, "expires": exp})
    return get(crm, oid, raw=True)


def get(crm: CRM, oid: str, raw: bool = False) -> dict:
    with crm.db() as con:
        r = con.execute("SELECT * FROM onboarding WHERE id=?", (oid,)).fetchone()
    if not r:
        raise KeyError(f"no onboarding {oid}")
    return _row(r) if raw else summary(_row(r))


def all_(crm: CRM) -> list[dict]:
    with crm.db() as con:
        rows = con.execute("SELECT o.*, l.contact_name FROM onboarding o JOIN leads l ON l.id=o.lead_id ORDER BY o.updated_at DESC").fetchall()
    return [summary(_row(r)) for r in rows]


def link(crm: CRM, oid: str, base: str, new: bool = False, by: str = "owner") -> dict:
    """The page link and a draft message. new=True makes a fresh link (the old one stops working)."""
    o = get(crm, oid, raw=True)
    token, exp = o.get("token"), o.get("expires_at")
    if new or not token or (exp and exp < now()):
        token = new_token()
        exp = (datetime.now() + timedelta(days=int(crm.settings().get("onboard_days") or 30))).isoformat(timespec="seconds")
        with crm.db() as con:
            con.execute("UPDATE onboarding SET token=?, expires_at=?, updated_at=? WHERE id=?", (token, exp, now(), oid))
            crm.log(con, by, "onboarding", oid, "new_link", {"expires": exp})
    lead = crm.get(o["lead_id"])
    url = f"{(base or '').rstrip('/')}/p/onboard/{token}"
    first = (lead.get("contact_name") or "").split(" ")[0] or "there"
    agency = crm.settings().get("agency_name") or ""
    msg = (f"Hi {first},\n\nThanks for signing. One last step before we start: please give us access on this page: {url}\n\n"
           "Each item has short steps. Keys you paste are saved on our system only and never shown again. "
           f"The link works until {datetime.fromisoformat(exp).strftime('%d %b').lstrip('0')}.\n\n{agency or 'Thanks'}")
    return {"link": url, "expires_at": exp, "message": msg,
            "local_only": not (crm.settings().get("public_url") or "").startswith("https://")}


def by_token(crm: CRM, token: str) -> dict | None:
    if not token or not re.fullmatch(r"[A-Za-z0-9_-]{20,100}", token):
        return None
    with crm.db() as con:
        r = con.execute("SELECT * FROM onboarding WHERE token=?", (token,)).fetchone()
    if not r or r["status"] == "canceled":
        return None
    o = _row(r)
    o["expired"] = bool(o.get("expires_at")) and o["expires_at"] < now()
    return o


def _save_items(crm: CRM, o: dict, items: dict, by: str, action: str, detail: dict) -> None:
    status = "created" if o["status"] == "created" else ("ready" if ready({"items": items}) else "open")
    with crm.db() as con:
        con.execute("UPDATE onboarding SET items=?, status=?, updated_at=? WHERE id=?", (json.dumps(items), status, now(), o["id"]))
        crm.log(con, by, "onboarding", o["id"], action, detail)


def set_status(crm: CRM, oid: str, item: str, status: str, by: str = "owner") -> dict:
    """The agency marks an item: sent (we asked for it), verified (we checked it works), not needed, or back to not started."""
    if item not in ITEM:
        raise ValueError(f"no item {item}")
    if status not in STATUSES:
        raise ValueError(f"status is one of {', '.join(STATUSES)}")
    if status == "not_needed" and item in MINIMUM:
        raise ValueError("Meta, orders and costs are always needed")
    o = get(crm, oid, raw=True)
    items = o["items"]
    items[item] = {**(items.get(item) or {}), "status": status, "at": now(), "by": by}
    _save_items(crm, o, items, by, "status", {"item": item, "status": status})
    with crm.db() as con:
        crm._activity(con, o["lead_id"], "onboarding", f"{ITEM[item]['title']}: {STATUS_LABEL[status]}", by=by)
    return get(crm, oid)


def _client_dir(crm: CRM, brand_id: str) -> Path:
    from core.pack.agency import check_brand_id  # noqa: PLC0415
    check_brand_id(brand_id)
    clients = (crm.repo / "clients").resolve()
    d = (clients / brand_id).resolve()
    if clients not in d.parents:
        raise PermissionError("outside clients/")
    return d


def submit(crm: CRM, token: str, item: str, way: str, values: dict, files: dict | None = None, by: str = "client") -> dict:
    """What the client sends from the page. Secrets go to clients/<brand>/.env only; the rest is kept as plain details.
    Returns {ok, item, keys} with key names only."""
    o = by_token(crm, token)
    if o is None:
        raise PermissionError("This link is not valid.")
    if o["expired"]:
        raise ValueError("This link has expired. Ask for a new one.")
    it = ITEM.get(item)
    w = next((x for x in (it or {}).get("ways", []) if x["id"] == way), None)
    if not it or not w:
        raise ValueError("Unknown item.")
    values = {k: str(v or "").strip() for k, v in (values or {}).items()}
    details, secrets_in, saved_files = {}, {}, []
    for f in w["fields"]:
        v = values.get(f["name"], "")
        if f["kind"] == "file":
            up = (files or {}).get(f["name"])
            if not up or not up.get("data"):
                if f["required"]:
                    raise ValueError(f"Choose a file for {f['label'].lower()}.")
                continue
            saved_files.append(_save_upload(crm, o["brand_id"], item, up))
            continue
        if f["required"] and not v:
            raise ValueError(f"Fill in {f['label'].lower()}.")
        if not v:
            continue
        if f["secret"]:
            if len(v) < 6 or len(v) > 4000 or any(c in v for c in "\r\n\x00"):
                raise ValueError(f"{f['label']} does not look right.")
            secrets_in[f["name"]] = v
            continue
        details[f["name"]] = _check_detail(f["name"], v)
    if w.get("confirm") and values.get("confirm") not in ("1", "on", "yes", "true"):
        raise ValueError("Tick the box to confirm.")
    keys = envfile.set_keys(_client_dir(crm, o["brand_id"]) / ".env", secrets_in) if secrets_in else []
    items = o["items"]
    prev = items.get(item) or {}
    items[item] = {"status": "received", "way": way, "details": {**(prev.get("details") or {}), **details},
                   "keys": sorted(set(prev.get("keys") or []) | set(keys)), "files": [*(prev.get("files") or []), *saved_files][-10:],
                   "at": now(), "by": by}
    _save_items(crm, o, items, by, "receive", {"item": item, "way": way, "key_names": keys, "files": len(saved_files)})
    with crm.db() as con:
        crm._activity(con, o["lead_id"], "onboarding", f"{it['title']}: received from the client ({w['label']})", by=by)
    return {"ok": True, "item": item, "keys": keys, "files": saved_files}


def _check_detail(name: str, v: str) -> str:
    v = v[:300]
    if name == "ad_account_id":
        v = v.replace(" ", "")
        if not ACCOUNT.match(v):
            raise ValueError("The ad account id looks like act_1234567890.")
        return v if v.startswith("act_") else "act_" + v
    if name == "shop_domain":
        d = re.sub(r"^https?://", "", v.lower()).split("/")[0]
        if not DOMAIN.match(d):
            raise ValueError("Type the store address, like yourstore.myshopify.com.")
        return d
    if name == "sheet_url":
        if not re.match(r"^https://docs\.google\.com/spreadsheets/", v):
            raise ValueError("Paste the Google Sheet link (it starts with https://docs.google.com/spreadsheets/).")
        return v
    if name == "customer_id":
        d = re.sub(r"\D", "", v)
        if len(d) != 10:
            raise ValueError("The customer id has 10 digits, like 123-456-7890.")
        return f"{d[:3]}-{d[3:6]}-{d[6:]}"
    if name == "property_id":
        if not re.fullmatch(r"\d{6,12}", v):
            raise ValueError("The property id is a number of 6 to 12 digits.")
        return v
    return re.sub(r"[\r\n\x00]", " ", v)


def _save_upload(crm: CRM, brand_id: str, item: str, up: dict) -> str:
    name = re.sub(r"[^A-Za-z0-9._-]+", "_", Path(str(up.get("filename") or "upload.csv")).name)[:80] or "upload.csv"
    if not name.lower().endswith(UPLOAD_EXT):
        raise ValueError("Upload a CSV or Excel file.")
    data = up["data"]
    if len(data) > MAX_UPLOAD:
        raise ValueError("That file is over 10 MB. Send a shorter date range.")
    # orders go where the sync looks for an export; cost and courier files wait in inputs/onboarding/ for a check
    folder = _client_dir(crm, brand_id) / "inputs" / ("drop" if item == "orders" else "onboarding")
    folder.mkdir(parents=True, exist_ok=True)
    out = folder / f"{item}_{datetime.now():%Y%m%d_%H%M%S}_{name}"
    out.write_bytes(data)
    return out.name


# ------------------------------------------------------------------ create the client
def create_client(crm: CRM, oid: str, by: str = "owner", force: bool = False) -> dict:
    """Make the brand from what the client gave: folder, brands.yaml, connections.yaml, setup answers. Keeps the
    console's active brand as it was."""
    from core.console import sources as src_mod  # noqa: PLC0415
    from core.pack.agency import Agency  # noqa: PLC0415
    from core.pack.setup import load_profile, make_brand  # noqa: PLC0415
    o = get(crm, oid, raw=True)
    if o["status"] == "created":
        raise ValueError("this client is already created")
    if not ready(o) and not force:
        missing = [ITEM[k]["title"] for k in MINIMUM if (o["items"].get(k) or {}).get("status") not in ("received", "verified")]
        raise ValueError("still needed first: " + ", ".join(missing))
    lead = crm.get(o["lead_id"])
    st = crm.settings()
    items = o["items"]
    meta = items.get("meta") or {}
    orders = items.get("orders") or {}
    costs = items.get("costs") or {}
    od = orders.get("details") or {}
    store = {"shopify_collab": "shopify", "shopify_token": "shopify", "woocommerce": "woocommerce"}.get(orders.get("way"), "custom")
    ag = Agency(crm.repo)
    before = ag.active()
    currency = (lead.get("currency") or st.get("currency") or "INR").upper()
    ns = Namespace(who="agency", agency_name=load_profile(crm.repo).get("name") or st.get("agency_name") or "My agency",
                   brand_name=o["brand_name"] or lead["brand_name"], brand_id=o["brand_id"], store=store,
                   orders="key" if orders.get("way") in ("shopify_token", "woocommerce") else "export", currency=currency,
                   account=(meta.get("details") or {}).get("ad_account_id") or "", website=lead.get("website") or "",
                   market="india_prepaid" if currency == "INR" else "global_prepaid", cod=None, agent="d2c-meta-media-buyer", yes=True)
    from core.pack.contracts import CURRENCIES  # noqa: PLC0415
    if ns.currency not in CURRENCIES:
        ns.currency, ns.market = "INR", "india_prepaid"
    res = make_brand(ns, repo=crm.repo)
    ws = Path(res["folder"])
    if before and before != o["brand_id"] and (crm.repo / "clients" / before).is_dir():
        try:
            ag.switch(before)   # creating a client never moves the console off the brand it shows
        except Exception:  # noqa: BLE001
            pass
    has_token = "META_ACCESS_TOKEN" in (meta.get("keys") or [])
    src_mod.write_section(ws / "connections.yaml", "meta", {"route": "api" if has_token else "mcp",
                                                             "account_id": (meta.get("details") or {}).get("ad_account_id") or ""})
    route = {"shopify_token": "shopify_api", "woocommerce": "woocommerce_api"}.get(orders.get("way"), "csv_drop")
    src_mod.write_section(ws / "connections.yaml", "store", {"route": route, "platform": store, "domain": od.get("shop_domain") or "",
                                                              "access": "key" if route != "csv_drop" else "export"})
    if costs.get("way") == "sheet" and (costs.get("details") or {}).get("sheet_url"):
        try:
            src_mod.add_source(ws, {"kind": "costs", "route": "google_sheet", "fields": {"sheet": costs["details"]["sheet_url"]}, "save": True})
        except Exception:  # noqa: BLE001  (the sheet can be added later on the Sources screen)
            pass
    gad = (items.get("google_ads") or {}).get("details") or {}
    if gad.get("customer_id"):
        src_mod.write_section(ws / "connections.yaml", "ad_channels", {"google_ads": {"route": "api", "customer_id": gad["customer_id"]}})
    ga4 = (items.get("ga4") or {}).get("details") or {}
    if ga4.get("property_id"):
        src_mod.write_section(ws / "connections.yaml", "web_analytics", {"provider": "ga4", "property_id": ga4["property_id"]})
    try:
        from core.pack import intake as pack_intake  # noqa: PLC0415
        given = {"who": "agency", "brand_name": ns.brand_name, "currency": ns.currency}
        if lead.get("website"):
            given["website"] = lead["website"]
        pack_intake.record(ws, given, by=by)
    except Exception:  # noqa: BLE001  (the interview asks again later)
        pass
    with crm.db() as con:
        con.execute("UPDATE onboarding SET status='created', client_created_at=?, updated_at=? WHERE id=?", (now(), now(), oid))
        con.execute("UPDATE leads SET client_brand_id=?, stage='won', updated_at=? WHERE id=?", (o["brand_id"], now(), o["lead_id"]))
        crm._activity(con, o["lead_id"], "onboarding", f"Client created: clients/{o['brand_id']}/", by=by)
        crm.log(con, by, "onboarding", oid, "create_client", {"brand_id": o["brand_id"], "store": store, "meta_route": "api" if has_token else "mcp"})
    from core.crm.checklist import access_checklist  # noqa: PLC0415
    return {"ok": True, "brand": o["brand_id"], "folder": f"clients/{o['brand_id']}", "checklist": access_checklist(ws)}


def cancel(crm: CRM, oid: str, by: str = "owner") -> dict:
    o = get(crm, oid, raw=True)
    if o["status"] == "created":
        raise ValueError("the client is created; remove the brand by hand if you must")
    with crm.db() as con:
        con.execute("UPDATE onboarding SET status='canceled', token=NULL, updated_at=? WHERE id=?", (now(), oid))
        crm.log(con, by, "onboarding", oid, "cancel", {})
    return {"ok": True, "note": f"Any keys the client already gave stay in clients/{o['brand_id']}/.env. Delete that file if you will not go ahead."}
