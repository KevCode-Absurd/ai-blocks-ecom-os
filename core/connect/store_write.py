"""Unpublished drafts in a Shopify store: the one place the SEO hub writes to a store (store_api stays read only).

create_draft makes a page (pageCreate) or a blog post (articleCreate) with isPublished false. It never publishes:
the owner reads the draft in Shopify admin and publishes it there. The blog list is read first (read only) so a post
lands in the chosen blog, or the store's first blog.

The token is SHOPIFY_ACCESS_TOKEN in the brand's .env and the shop is store.domain in connections.yaml (the same
slots store_api reads). Writing needs the Admin API scope write_content on the store's app. When Shopify refuses for
lack of it, the answer says which scope to add, in plain words.

The HTTP layer is injectable (transport=, same shape as store_api: (method, url, headers, json_body) -> parsed JSON),
so tests never touch a real store. The token is never returned, logged or stored.
"""

from __future__ import annotations

import json
import re
from pathlib import Path

from core.connect import connections
from core.connect.store_api import SHOPIFY_API_VERSION, Transport
from core.connect.store_api import _http as _store_http

KINDS = ("page", "article")
SCOPE_MESSAGE = ("Your Shopify app can read the store but cannot make drafts. In Shopify admin open Settings > Apps "
                 "and sales channels > Develop apps > your app > Configuration, add the Admin API scope write_content "
                 "(it lets the app make pages and blog posts), save, install the update, and put the new Admin API "
                 "access token in the brand's .env as SHOPIFY_ACCESS_TOKEN. Nothing was sent to your store.")

BLOGS_QUERY = "query Blogs { blogs(first: 20) { nodes { id handle title } } }"
PAGE_CREATE = """
mutation PageCreate($page: PageCreateInput!) {
  pageCreate(page: $page) {
    page { id title handle isPublished }
    userErrors { code field message }
  }
}"""
ARTICLE_CREATE = """
mutation ArticleCreate($article: ArticleCreateInput!) {
  articleCreate(article: $article) {
    article { id title handle isPublished blog { id handle title } }
    userErrors { code field message }
  }
}"""


class AccessDenied(PermissionError):
    """Shopify refused for lack of a scope. str() is the plain message for the owner."""


# ------------------------------------------------------------------ where the store is

def _brand_platform(root: Path) -> str:
    try:
        bb = json.loads((Path(root) / "brand_brain.json").read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return ""
    ident = bb.get("identity") if isinstance(bb, dict) else None
    return str((ident or {}).get("store_platform") or "").strip().lower()


def _shop(root: Path) -> tuple[str, str]:
    """(shop domain, problem). The domain comes from connections.yaml store.domain (or stock.domain)."""
    try:
        conn = connections.load(Path(root))
    except ValueError as e:
        return "", f"connections.yaml has a problem: {e}"
    store = conn.get("store") or {}
    stock = conn.get("stock") or {}
    domain = str(store.get("domain") or stock.get("domain") or "").strip().lower()
    domain = re.sub(r"^https?://", "", domain).strip("/")
    shopify_route = store.get("route") == "shopify_api" or stock.get("route") == "shopify_api"
    if domain and (shopify_route or domain.endswith(".myshopify.com")):
        return domain, ""
    platform = _brand_platform(root)
    if platform and platform != "shopify":
        return "", f"Your store runs on {platform}, not Shopify. Sending drafts works only with Shopify stores for now."
    if not domain:
        return "", ("Your Shopify store is not connected. In connections.yaml set store: {route: shopify_api, "
                    "domain: yourshop.myshopify.com}.")
    return "", ("This store is not connected through Shopify's Admin API (store route shopify_api in connections.yaml). "
                "Sending drafts works only with Shopify stores for now.")


def publish_status(root: Path) -> dict:
    """Can the owner send a draft? {ready, reason, platform}. Never includes the token."""
    domain, problem = _shop(root)
    if problem:
        return {"ready": False, "reason": problem, "platform": "shopify" if domain else (_brand_platform(root) or "")}
    if not connections.env(Path(root)).get("SHOPIFY_ACCESS_TOKEN"):
        return {"ready": False, "platform": "shopify",
                "reason": "Add the Shopify Admin API access token to the brand's .env as SHOPIFY_ACCESS_TOKEN. "
                          "The app needs the scope write_content to make drafts."}
    return {"ready": True, "platform": "shopify", "reason": "", "shop": domain}


def _admin_url(domain: str, gid: str, kind: str) -> str:
    num = str(gid).rsplit("/", 1)[-1]
    section = "pages" if kind == "page" else "articles"
    if domain.endswith(".myshopify.com"):
        return f"https://admin.shopify.com/store/{domain[: -len('.myshopify.com')]}/{section}/{num}"
    return f"https://{domain}/admin/{section}/{num}"


# ------------------------------------------------------------------ calls

def _is_denied(text: str) -> bool:
    t = text.lower()
    return ("access_denied" in t or "access denied" in t or "write_content" in t or "403" in t
            or "requires merchant approval" in t or "not approved to access" in t)


def _call(transport: Transport, url: str, headers: dict, query: str, variables: dict | None = None) -> dict:
    try:
        data = transport("POST", url, headers, {"query": query, "variables": variables or {}})
    except RuntimeError as e:
        if _is_denied(str(e)):
            raise AccessDenied(SCOPE_MESSAGE) from None
        raise RuntimeError(f"Shopify did not answer: {str(e)[:200]}") from None
    if not isinstance(data, dict):
        raise RuntimeError("Shopify sent an answer that was not JSON")
    if data.get("errors"):
        text = json.dumps(data["errors"])
        if _is_denied(text):
            raise AccessDenied(SCOPE_MESSAGE)
        raise RuntimeError(f"Shopify refused the request: {text[:240]}")
    return data.get("data") or {}


def _user_errors(errs: list) -> None:
    if not errs:
        return
    text = "; ".join(str(e.get("message") or e) for e in errs)
    if _is_denied(text):
        raise AccessDenied(SCOPE_MESSAGE)
    raise ValueError(f"Shopify did not make the draft: {text[:240]}")


def list_blogs(root: Path, transport: Transport | None = None) -> list[dict]:
    """The store's blogs, read only."""
    domain, token = _creds(root)
    url, headers = _endpoint(domain, token)
    data = _call(transport or _store_http, url, headers, BLOGS_QUERY)
    return [{"id": b.get("id"), "handle": b.get("handle"), "title": b.get("title")}
            for b in ((data.get("blogs") or {}).get("nodes") or [])]


def _creds(root: Path) -> tuple[str, str]:
    st = publish_status(root)
    if not st["ready"]:
        raise ValueError(st["reason"])
    return st["shop"], connections.env(Path(root))["SHOPIFY_ACCESS_TOKEN"]


def _endpoint(domain: str, token: str) -> tuple[str, dict]:
    return (f"https://{domain}/admin/api/{SHOPIFY_API_VERSION}/graphql.json",
            {"X-Shopify-Access-Token": token, "Content-Type": "application/json"})


def _seo_metafields(seo_title: str, seo_description: str) -> list[dict]:
    out = []
    if seo_title:
        out.append({"namespace": "global", "key": "title_tag", "type": "single_line_text_field", "value": seo_title[:255]})
    if seo_description:
        out.append({"namespace": "global", "key": "description_tag", "type": "single_line_text_field",
                    "value": seo_description[:320]})
    return out


def create_draft(root: Path, kind: str, title: str, body_html: str, handle: str = "", tags=(), seo_title: str = "",
                 seo_description: str = "", blog_handle: str = "", transport: Transport | None = None,
                 author: str = "") -> dict:
    """Make an unpublished page or blog post. Returns {id, kind, handle, title, admin_url, blog}. Never publishes."""
    kind = str(kind or "").strip().lower()
    if kind not in KINDS:
        raise ValueError("Pick page or article (blog post)")
    if not str(title or "").strip():
        raise ValueError("The draft needs a title")
    transport = transport or _store_http
    domain, token = _creds(root)
    url, headers = _endpoint(domain, token)
    meta = _seo_metafields(str(seo_title or "").strip(), str(seo_description or "").strip())
    if kind == "page":
        page = {"title": title.strip(), "body": body_html or "", "isPublished": False}
        if handle:
            page["handle"] = handle
        if meta:
            page["metafields"] = meta
        data = _call(transport, url, headers, PAGE_CREATE, {"page": page})
        res = data.get("pageCreate") or {}
        _user_errors(res.get("userErrors") or [])
        node, blog = res.get("page") or {}, None
    else:
        blogs = [{"id": b.get("id"), "handle": b.get("handle"), "title": b.get("title")}
                 for b in ((_call(transport, url, headers, BLOGS_QUERY).get("blogs") or {}).get("nodes") or [])]
        if not blogs:
            raise ValueError("The store has no blog yet. In Shopify admin open Content > Blog posts > Manage blogs and "
                             "add one, or send this as a page instead.")
        blog = next((b for b in blogs if blog_handle and b["handle"] == blog_handle), None) or blogs[0]
        art = {"blogId": blog["id"], "title": title.strip(), "body": body_html or "", "isPublished": False,
               "author": {"name": (author or "Store team").strip()[:80]}}
        if handle:
            art["handle"] = handle
        tag_list = [str(t).strip() for t in (tags or ()) if str(t).strip()]
        if tag_list:
            art["tags"] = tag_list[:20]
        if meta:
            art["metafields"] = meta
        data = _call(transport, url, headers, ARTICLE_CREATE, {"article": art})
        res = data.get("articleCreate") or {}
        _user_errors(res.get("userErrors") or [])
        node = res.get("article") or {}
    if not node.get("id"):
        raise RuntimeError("Shopify did not send back the new draft's id")
    if node.get("isPublished"):  # should never happen with isPublished false; say so plainly rather than hide it
        raise RuntimeError("Shopify made the item visible. Open it in Shopify admin and set it to hidden.")
    return {"id": node["id"], "kind": kind, "handle": node.get("handle") or handle, "title": node.get("title") or title,
            "admin_url": _admin_url(domain, node["id"], kind), "blog": (blog or {}).get("title") if blog else "",
            "published": False}
