"""One scraper layer, three providers (PRD 21, T7).

    from core.connect import scrapers
    sc = scrapers.get(root)                      # the brand's chosen provider (Firecrawl by default)
    run = scrapers.Run(root, sc, purpose="influencer discovery")   # caps pages per run, counts credits
    res = run.search("site:instagram.com fine jewellery creator", limit=5)
    page = run.scrape("https://www.instagram.com/somebody/")
    summary = run.finish()                       # {pages, credits_used, credits_left, ...}, logged to runs.jsonl

Providers:
    firecrawl  default. FIRECRAWL_API_KEY from the brand .env, or the workspace .env for brands under clients/
               (core/env_util.get_key). v2 API: /search, /scrape, /team/credit-usage. Free tier: 1,000 credits a month.
    apify      APIFY_API_KEY. Instagram search and profile actors; any other page through the website content crawler.
    mcp        a Firecrawl or Apify MCP server used through `claude -p` on the owner's Claude plan (the CLI is found
               the way core/act/mcp_runner.py finds it; API keys are removed from the child's environment, so it never
               runs on a Claude API key). The owner names the server's tool prefix (default mcp__firecrawl).

The choice is kept per brand in outputs/scrapers/settings.json and edited on the Influencers screen ("Connect a
scraper"). Every run is capped (default 20 pages) and logged with its credits in outputs/scrapers/runs.jsonl.

Hard rules:
    - Keys travel in headers (Authorization: Bearer ...), never in a URL query string. _guard_url refuses a request
      whose URL holds a key or a token/key query parameter.
    - Nothing is made up: a page that could not be read returns ok False with the reason. Parsers only return the
      fields they actually found on the page.
    - Tests inject http= (method, url, headers, body, timeout) -> (status, body) and runner= for the MCP route.
"""

from __future__ import annotations

import json
import os
import re
import subprocess
import sys
import threading
import urllib.parse
from datetime import datetime
from pathlib import Path
from typing import Any, Callable

from core import env_util

PROVIDERS: dict[str, dict[str, Any]] = {
    "firecrawl": {"label": "Firecrawl", "key": "FIRECRAWL_API_KEY",
                  "note": "Default. Free tier is 1,000 credits a month; a search costs about 2 credits per 10 results "
                          "and each page read costs 1."},
    "apify": {"label": "Apify", "key": "APIFY_API_KEY",
              "note": "Instagram search and profile actors (billed by Apify in dollars, not credits)."},
    "mcp": {"label": "A scraper MCP through Claude", "key": None,
            "note": "Uses a Firecrawl or Apify MCP server you added to Claude Code, run on your Claude plan."},
}
DEFAULT_PROVIDER = "firecrawl"
DEFAULT_MAX_PAGES = 20
HARD_MAX_PAGES = 100
DEFAULT_MCP_PREFIX = "mcp__firecrawl"
MCP_MODEL = "claude-haiku-5-5"

FIRECRAWL_BASE = "https://api.firecrawl.dev/v2"
APIFY_BASE = "https://api.apify.com/v2"
APIFY_IG_SEARCH = "apify~instagram-search-scraper"
APIFY_IG_PROFILE = "apify~instagram-profile-scraper"
APIFY_WEB = "apify~website-content-crawler"

_SECRET_PARAMS = {"key", "api_key", "apikey", "token", "access_token", "auth", "secret"}
_LOCK = threading.Lock()

Http = Callable[[str, str, dict, Any, int], tuple]


class KeyInUrlError(ValueError):
    """A request tried to put a key in its URL; nothing was sent."""


class BudgetExceeded(RuntimeError):
    """The run already used its page cap."""


# ------------------------------------------------------------------ files

def _dir(root: Path) -> Path:
    return Path(root) / "outputs" / "scrapers"


def _now() -> str:
    return datetime.now().isoformat(timespec="seconds")


def _read(path: Path, default):
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return default


def settings(root: Path) -> dict:
    """The brand's scraper choice; always a usable answer."""
    raw = _read(_dir(root) / "settings.json", {})
    raw = raw if isinstance(raw, dict) else {}
    prov = str(raw.get("provider") or DEFAULT_PROVIDER)
    if prov not in PROVIDERS:
        prov = DEFAULT_PROVIDER
    try:
        cap = int(raw.get("max_pages_per_run") or DEFAULT_MAX_PAGES)
    except (TypeError, ValueError):
        cap = DEFAULT_MAX_PAGES
    prefix = str(raw.get("mcp_tool_prefix") or DEFAULT_MCP_PREFIX)
    if not re.fullmatch(r"mcp__[A-Za-z0-9_-]{1,80}", prefix):
        prefix = DEFAULT_MCP_PREFIX
    return {"provider": prov, "max_pages_per_run": max(1, min(HARD_MAX_PAGES, cap)), "mcp_tool_prefix": prefix,
            "updated_at": raw.get("updated_at"), "updated_by": raw.get("updated_by")}


def save_settings(root: Path, *, provider: str | None = None, max_pages_per_run: int | None = None,
                  mcp_tool_prefix: str | None = None, by: str = "owner") -> dict:
    cur = settings(root)
    if provider is not None:
        p = str(provider).strip().lower()
        if p not in PROVIDERS:
            raise ValueError(f"Unknown scraper {provider!r}: pick one of {', '.join(PROVIDERS)}")
        cur["provider"] = p
    if max_pages_per_run is not None:
        try:
            n = int(max_pages_per_run)
        except (TypeError, ValueError):
            raise ValueError("Pages per run must be a whole number") from None
        if not 1 <= n <= HARD_MAX_PAGES:
            raise ValueError(f"Pages per run must be between 1 and {HARD_MAX_PAGES}")
        cur["max_pages_per_run"] = n
    if mcp_tool_prefix is not None:
        pre = str(mcp_tool_prefix).strip()
        if not re.fullmatch(r"mcp__[A-Za-z0-9_-]{1,80}", pre):
            raise ValueError("The MCP tool prefix looks like mcp__firecrawl or mcp__apify")
        cur["mcp_tool_prefix"] = pre
    cur["updated_at"], cur["updated_by"] = _now(), str(by or "owner")[:80]
    d = _dir(root)
    d.mkdir(parents=True, exist_ok=True)
    tmp = d / "settings.json.tmp"
    tmp.write_text(json.dumps(cur, indent=2), encoding="utf-8")
    os.replace(tmp, d / "settings.json")
    return status(root)


def _find_claude() -> str | None:
    try:
        from core.act import mcp_runner
        return mcp_runner.find_claude()
    except Exception:
        return None


def _direct_mcp_server_id(prefix: str) -> str:
    """Map an MCP tool prefix like 'mcp__firecrawl' or 'mcp__apify' to a server_id in core.connect.mcp_client."""
    low = str(prefix or "").strip().lower()
    if "firecrawl" in low:
        return "firecrawl"
    if "apify" in low:
        return "apify"
    return low.removeprefix("mcp__").split("__", 1)[0].strip() or "firecrawl"


def status(root: Path) -> dict:
    """What the Connect a scraper panel shows. Never returns a key value."""
    from core.connect import mcp_client

    st = settings(root)
    keys = {p: bool(env_util.get_key(root, meta["key"])) for p, meta in PROVIDERS.items() if meta["key"]}
    claude = bool(_find_claude())
    prov = st["provider"]
    if prov == "mcp":
        direct_ready = mcp_client.is_ready(root, _direct_mcp_server_id(st["mcp_tool_prefix"]))
        ready = direct_ready or claude
        why = "" if ready else "Connect the remote MCP server in Settings > Connections (or install Claude CLI)."
    else:
        ready = keys.get(prov, False)
        why = "" if ready else f"{PROVIDERS[prov]['key']} is not in the brand .env or the workspace .env."
    runs = list_runs(root, limit=5)
    return {
        "provider": prov, "label": PROVIDERS[prov]["label"], "ready": ready, "why_not_ready": why,
        "settings": st, "keys": keys, "claude_cli": claude,
        "providers": [{"id": p, "label": m["label"], "note": m["note"], "key_name": m["key"],
                       "available": (claude if p == "mcp" else keys.get(p, False))} for p, m in PROVIDERS.items()],
        "last_runs": runs,
    }


def list_runs(root: Path, limit: int = 20) -> list[dict]:
    p = _dir(root) / "runs.jsonl"
    if not p.is_file():
        return []
    out = []
    for line in p.read_text(encoding="utf-8", errors="replace").splitlines()[-max(1, limit):]:
        try:
            out.append(json.loads(line))
        except ValueError:
            continue
    return list(reversed(out))


def _log_run(root: Path, rec: dict) -> None:
    d = _dir(root)
    d.mkdir(parents=True, exist_ok=True)
    with _LOCK, (d / "runs.jsonl").open("a", encoding="utf-8") as f:
        f.write(json.dumps(rec, ensure_ascii=False) + "\n")


# ------------------------------------------------------------------ HTTP (keys in headers only)

def _guard_url(url: str, secrets: tuple[str, ...]) -> None:
    for s in secrets:
        if s and len(s) >= 6 and (s in url or urllib.parse.quote(s, safe="") in url):
            raise KeyInUrlError("refused: a key was about to be sent in a URL")
    q = urllib.parse.parse_qs(urllib.parse.urlsplit(url).query)
    if any(k.lower() in _SECRET_PARAMS for k in q):
        raise KeyInUrlError("refused: a URL query carried a key or token parameter")


def _default_http(method: str, url: str, headers: dict, body: Any, timeout: int) -> tuple[int, bytes]:
    from core.engine import desk_common
    st, raw, _ct, _h = desk_common.call_fetcher(None, url, payload=body, headers=headers, method=method,
                                                 timeout=timeout, max_bytes=8_000_000)
    return st, raw


def _json_of(raw) -> Any:
    if isinstance(raw, (dict, list)):
        return raw
    if isinstance(raw, bytes):
        raw = raw.decode("utf-8", errors="replace")
    try:
        return json.loads(raw or "null")
    except ValueError:
        return None


def _err_text(st: int, data: Any, raw: Any) -> str:
    if isinstance(data, dict):
        msg = data.get("error") or data.get("message")
        if isinstance(msg, dict):
            msg = msg.get("message") or msg.get("type")
        if msg:
            return f"HTTP {st}: {str(msg)[:200]}"
    txt = raw.decode("utf-8", "replace") if isinstance(raw, bytes) else str(raw or "")
    return f"HTTP {st}: {txt[:200]}" if st else f"no answer: {txt[:200]}"


# ------------------------------------------------------------------ providers

class Provider:
    name = "base"

    def ready(self) -> tuple[bool, str]:
        return False, "not set up"

    def search(self, query: str, limit: int = 10, platform: str = "") -> dict:
        raise NotImplementedError

    def scrape(self, url: str) -> dict:
        raise NotImplementedError

    def credits_left(self) -> int | None:
        return None


class FirecrawlProvider(Provider):
    name = "firecrawl"

    def __init__(self, key: str, http: Http | None = None):
        self.key = (key or "").strip()
        self.http = http or _default_http

    def ready(self):
        return (True, "") if self.key else (False, "FIRECRAWL_API_KEY is not set")

    def _call(self, method: str, path: str, body: Any = None, timeout: int = 60) -> tuple[int, Any, Any]:
        url = FIRECRAWL_BASE + path
        _guard_url(url, (self.key,))
        headers = {"Authorization": f"Bearer {self.key}", "Content-Type": "application/json"}
        st, raw = self.http(method, url, headers, body, timeout)[:2]
        return int(st or 0), _json_of(raw), raw

    def search(self, query, limit=10, platform=""):
        n = max(1, min(50, int(limit or 10)))
        st, data, raw = self._call("POST", "/search", {"query": str(query)[:480], "limit": n,
                                                        "sources": [{"type": "web"}]})
        if not (200 <= st < 300) or not isinstance(data, dict) or data.get("success") is False:
            return {"ok": False, "results": [], "credits": None, "error": _err_text(st, data, raw)}
        blk = data.get("data")
        items = blk.get("web") if isinstance(blk, dict) else blk
        results = [{"url": str(it.get("url") or ""), "title": str(it.get("title") or ""),
                    "description": str(it.get("description") or "")}
                   for it in (items or []) if isinstance(it, dict) and it.get("url")]
        cr = data.get("creditsUsed")
        return {"ok": True, "results": results[:n], "credits": cr if isinstance(cr, (int, float)) else None,
                "error": None}

    def scrape(self, url):
        st, data, raw = self._call("POST", "/scrape", {"url": url, "formats": ["markdown"], "onlyMainContent": False,
                                                       "timeout": 45000}, timeout=70)
        if not (200 <= st < 300) or not isinstance(data, dict) or data.get("success") is False:
            return {"ok": False, "url": url, "credits": None, "error": _err_text(st, data, raw)}
        d = data.get("data") if isinstance(data.get("data"), dict) else {}
        md = d.get("metadata") if isinstance(d.get("metadata"), dict) else {}
        page_status = md.get("statusCode")
        cr = md.get("creditsUsed")
        out = {"ok": True, "url": url, "final_url": str(md.get("url") or md.get("sourceURL") or url),
               "status": page_status, "title": str(md.get("title") or md.get("ogTitle") or ""),
               "description": str(md.get("description") or md.get("ogDescription") or ""),
               "markdown": str(d.get("markdown") or "")[:20000],
               "credits": cr if isinstance(cr, (int, float)) else 1, "error": None}
        if isinstance(page_status, int) and page_status >= 400:
            out.update(ok=False, error=f"the page answered {page_status}")
        return out

    def credits_left(self):
        try:
            st, data, _ = self._call("GET", "/team/credit-usage", None, timeout=20)
        except KeyInUrlError:
            raise
        except Exception:
            return None
        if 200 <= st < 300 and isinstance(data, dict):
            v = (data.get("data") or {}).get("remainingCredits") if isinstance(data.get("data"), dict) else None
            if v is None and isinstance(data.get("data"), dict):
                v = data["data"].get("remaining_credits")
            return int(v) if isinstance(v, (int, float)) else None
        return None


def instagram_handle(url: str) -> str:
    """The profile handle in an Instagram profile URL, else ''."""
    p = urllib.parse.urlsplit(url or "")
    if "instagram.com" not in (p.hostname or ""):
        return ""
    segs = [s for s in p.path.split("/") if s]
    if len(segs) == 1 and segs[0].lower() not in _IG_RESERVED and re.fullmatch(r"[A-Za-z0-9._]{1,30}", segs[0]):
        return segs[0]
    return ""


class ApifyProvider(Provider):
    name = "apify"

    def __init__(self, key: str, http: Http | None = None):
        self.key = (key or "").strip()
        self.http = http or _default_http

    def ready(self):
        return (True, "") if self.key else (False, "APIFY_API_KEY is not set")

    def _run(self, actor: str, body: dict, timeout: int = 180) -> tuple[int, Any, Any]:
        url = f"{APIFY_BASE}/acts/{actor}/run-sync-get-dataset-items"
        _guard_url(url, (self.key,))
        headers = {"Authorization": f"Bearer {self.key}", "Content-Type": "application/json"}
        st, raw = self.http("POST", url, headers, body, timeout)[:2]
        return int(st or 0), _json_of(raw), raw

    def search(self, query, limit=10, platform=""):
        if platform and platform != "instagram":
            return {"ok": False, "results": [], "credits": None,
                    "error": "Apify search here covers Instagram only; use Analyse one link for other platforms."}
        q = re.sub(r"\bsite:\S+", " ", str(query)).strip()
        n = max(1, min(50, int(limit or 10)))
        st, data, raw = self._run(APIFY_IG_SEARCH, {"search": q, "searchType": "user", "searchLimit": n})
        if not (200 <= st < 300) or not isinstance(data, list):
            return {"ok": False, "results": [], "credits": None, "error": _err_text(st, data, raw)}
        results = []
        for it in data:
            if not isinstance(it, dict):
                continue
            user = str(it.get("username") or "")
            url = str(it.get("url") or (f"https://www.instagram.com/{user}/" if user else ""))
            if not url:
                continue
            results.append({"url": url, "title": str(it.get("fullName") or user), "description": str(it.get("biography") or ""),
                            "profile": _apify_profile(it)})
        return {"ok": True, "results": results[:n], "credits": None, "error": None}

    def scrape(self, url):
        handle = instagram_handle(url)
        if handle:
            st, data, raw = self._run(APIFY_IG_PROFILE, {"usernames": [handle]})
            if not (200 <= st < 300) or not isinstance(data, list) or not data or not isinstance(data[0], dict):
                return {"ok": False, "url": url, "credits": None, "error": _err_text(st, data, raw) if st else "no answer"}
            it = data[0]
            if it.get("error"):
                return {"ok": False, "url": url, "credits": None, "error": str(it.get("errorDescription") or it["error"])[:200]}
            return {"ok": True, "url": url, "final_url": str(it.get("url") or url), "status": 200,
                    "title": str(it.get("fullName") or handle), "description": str(it.get("biography") or ""),
                    "markdown": "", "profile": _apify_profile(it), "credits": None, "error": None}
        st, data, raw = self._run(APIFY_WEB, {"startUrls": [{"url": url}], "maxCrawlPages": 1, "maxCrawlDepth": 0,
                                              "crawlerType": "cheerio"})
        if not (200 <= st < 300) or not isinstance(data, list) or not data or not isinstance(data[0], dict):
            return {"ok": False, "url": url, "credits": None, "error": _err_text(st, data, raw) if st else "no answer"}
        it = data[0]
        md = it.get("metadata") if isinstance(it.get("metadata"), dict) else {}
        return {"ok": True, "url": url, "final_url": str(it.get("url") or url), "status": 200,
                "title": str(md.get("title") or ""), "description": str(md.get("description") or ""),
                "markdown": str(it.get("markdown") or it.get("text") or "")[:20000], "credits": None, "error": None}


def _apify_profile(it: dict) -> dict:
    """Only the fields the actor returned."""
    out: dict[str, Any] = {}
    for src, dst in (("username", "handle"), ("fullName", "name"), ("biography", "bio"),
                     ("followersCount", "followers"), ("followsCount", "following"), ("postsCount", "posts"),
                     ("verified", "verified"), ("externalUrl", "external_url")):
        v = it.get(src)
        if v not in (None, ""):
            out[dst] = v
    posts = []
    for p in (it.get("latestPosts") or [])[:12]:
        if not isinstance(p, dict):
            continue
        row = {k: p.get(k) for k in ("url", "timestamp") if p.get(k)}
        for src, dst in (("likesCount", "likes"), ("commentsCount", "comments"), ("videoViewCount", "views")):
            if isinstance(p.get(src), (int, float)) and p.get(src) >= 0:
                row[dst] = p[src]
        if row:
            posts.append(row)
    if posts:
        out["recent_posts"] = posts
    return out


class McpProvider(Provider):
    """A Firecrawl or Apify MCP server. Defaults to zero-LLM direct Python MCP (`core.connect.mcp_client`);
    falls back to `claude -p` when direct MCP credentials are not configured (or when `runner` is injected)."""
    name = "mcp"

    def __init__(self, root: Path, prefix: str = DEFAULT_MCP_PREFIX, runner=None, claude_bin: str | None = None):
        self.root = Path(root)
        self.prefix = prefix
        self.server_id = _direct_mcp_server_id(prefix)
        self.runner = runner
        self.claude = claude_bin or _find_claude()

    def _use_direct(self) -> bool:
        if self.runner is not None:
            return False
        from core.connect import mcp_client

        return mcp_client.is_ready(self.root, self.server_id)

    def ready(self):
        if self._use_direct() or self.runner or self.claude:
            return True, ""
        return False, "Connect the remote MCP server in Settings > Connections (or install Claude CLI)."

    def _ask(self, task: str, timeout: int = 240) -> tuple[Any, str | None]:
        if not (self.runner or self.claude):
            return None, "claude_not_found"
        prompt = (
            f"{task}\nUse only the tools whose names start with {self.prefix}. Copy what the tool returned; never add, "
            "guess or complete anything the tool did not return. Reply with one JSON object and nothing else.")
        argv = [self.claude or "claude", "-p", prompt, "--tools", "ToolSearch", "--allowedTools", self.prefix,
                "--permission-mode", "dontAsk", "--output-format", "json", "--no-session-persistence",
                "--model", MCP_MODEL]
        try:
            from core.act import mcp_runner
            env = mcp_runner.child_env()
        except Exception:
            env = {k: v for k, v in os.environ.items() if k not in ("ANTHROPIC_API_KEY", "ANTHROPIC_AUTH_TOKEN")}
        kw: dict[str, Any] = {"capture_output": True, "text": True, "timeout": timeout, "encoding": "utf-8",
                              "errors": "replace", "stdin": subprocess.DEVNULL, "env": env}
        if self.runner is None and sys.platform == "win32":
            kw["creationflags"] = getattr(subprocess, "CREATE_NO_WINDOW", 0)
        try:
            p = (self.runner or subprocess.run)(argv, **kw)
        except subprocess.TimeoutExpired:
            return None, f"timeout after {timeout}s"
        except OSError as e:
            return None, f"could not start claude: {e}"
        env_out = _json_of(getattr(p, "stdout", "") or "")
        text = str(env_out.get("result") or "") if isinstance(env_out, dict) else str(getattr(p, "stdout", "") or "")
        if isinstance(env_out, dict) and env_out.get("is_error"):
            return None, text[:200] or "claude returned an error"
        t = re.sub(r"^```(?:json)?\s*|\s*```$", "", text.strip())
        data = _json_of(t)
        if data is None:
            m = re.search(r"\{.*\}", t, re.S)
            data = _json_of(m.group(0)) if m else None
        if not isinstance(data, dict):
            return None, "the MCP answer was not JSON"
        if data.get("error"):
            return None, str(data["error"])[:200]
        return data, None

    def search(self, query, limit=10, platform=""):
        n = max(1, min(20, int(limit or 10)))
        if self._use_direct():
            from core.connect import mcp_client

            tool = "firecrawl_search" if self.server_id == "firecrawl" else "search"
            res = mcp_client.call_tool(self.root, self.server_id, tool, {"query": query, "limit": n})
            if not res.get("ok"):
                return {"ok": False, "results": [], "credits": None, "error": res.get("error"), "via": "direct_mcp"}
            resp = res.get("response")
            items = resp.get("data") if isinstance(resp, dict) else (resp if isinstance(resp, list) else [])
            if isinstance(items, dict):
                items = items.get("web") or items.get("results") or []
            rows = [
                {"url": str(r.get("url") or ""), "title": str(r.get("title") or ""), "description": str(r.get("description") or "")}
                for r in (items or []) if isinstance(r, dict) and r.get("url")
            ]
            return {"ok": True, "results": rows[:n], "credits": None, "error": None, "via": "direct_mcp"}
        data, err = self._ask(f"Search the web with the scraper tool for: {query}\nReturn at most {n} results as "
                              '{"results": [{"url": "...", "title": "...", "description": "..."}]}. '
                              'If the tool fails, return {"error": "<what it said>"}.')
        if err:
            return {"ok": False, "results": [], "credits": None, "error": err}
        res = [{"url": str(r.get("url") or ""), "title": str(r.get("title") or ""), "description": str(r.get("description") or "")}
               for r in (data.get("results") or []) if isinstance(r, dict) and r.get("url")]
        return {"ok": True, "results": res[:n], "credits": None, "error": None}

    def scrape(self, url):
        if self._use_direct():
            from core.connect import mcp_client

            tool = "firecrawl_scrape" if self.server_id == "firecrawl" else "scrape"
            res = mcp_client.call_tool(self.root, self.server_id, tool, {"url": url, "formats": ["markdown"]})
            if not res.get("ok"):
                return {"ok": False, "url": url, "credits": None, "error": res.get("error"), "via": "direct_mcp"}
            resp = res.get("response")
            d = resp.get("data") if isinstance(resp, dict) and isinstance(resp.get("data"), dict) else (resp if isinstance(resp, dict) else {})
            md = str(d.get("markdown") or res.get("raw_text") or "")[:20000]
            meta = d.get("metadata") if isinstance(d.get("metadata"), dict) else {}
            return {"ok": True, "url": url, "final_url": str(meta.get("sourceURL") or d.get("final_url") or url),
                    "status": meta.get("statusCode"), "title": str(meta.get("title") or d.get("title") or ""),
                    "description": str(meta.get("description") or d.get("description") or ""),
                    "markdown": md, "credits": None, "error": None, "via": "direct_mcp"}
        data, err = self._ask(f"Fetch this page with the scraper tool: {url}\nReturn "
                              '{"final_url": "...", "title": "...", "description": "...", "markdown": "<the first 6000 '
                              'characters of the page text>"}. If the tool fails, return {"error": "<what it said>"}.')
        if err:
            return {"ok": False, "url": url, "credits": None, "error": err}
        return {"ok": True, "url": url, "final_url": str(data.get("final_url") or url), "status": None,
                "title": str(data.get("title") or ""), "description": str(data.get("description") or ""),
                "markdown": str(data.get("markdown") or "")[:20000], "credits": None, "error": None}


def get(root: Path, provider: str | None = None, *, http: Http | None = None, runner=None) -> Provider:
    """The brand's scraper (or the named one)."""
    st = settings(root)
    prov = (provider or st["provider"]).strip().lower()
    if prov == "firecrawl":
        return FirecrawlProvider(env_util.get_key(root, "FIRECRAWL_API_KEY"), http)
    if prov == "apify":
        return ApifyProvider(env_util.get_key(root, "APIFY_API_KEY"), http)
    if prov == "mcp":
        return McpProvider(root, st["mcp_tool_prefix"], runner=runner)
    raise ValueError(f"Unknown scraper {prov!r}")


class Run:
    """One capped run: every search and every page read counts one page against the cap."""

    def __init__(self, root: Path, provider: Provider, *, purpose: str, max_pages: int | None = None,
                 measure_credits: bool = True):
        self.root = Path(root)
        self.p = provider
        self.purpose = purpose
        self.cap = max(1, min(HARD_MAX_PAGES, int(max_pages or settings(root)["max_pages_per_run"])))
        self.pages = 0
        self.reported_credits = 0.0
        self.unknown_credit_calls = 0
        self.errors: list[str] = []
        self.started = _now()
        self.measure = measure_credits and isinstance(provider, FirecrawlProvider)
        self.left_before = provider.credits_left() if self.measure else None

    @property
    def pages_left(self) -> int:
        return self.cap - self.pages

    def _take(self) -> None:
        if self.pages >= self.cap:
            raise BudgetExceeded(f"page cap of {self.cap} reached")
        self.pages += 1

    def _count(self, res: dict) -> dict:
        cr = res.get("credits")
        if isinstance(cr, (int, float)):
            self.reported_credits += float(cr)
        else:
            self.unknown_credit_calls += 1
        if not res.get("ok") and res.get("error"):
            self.errors.append(str(res["error"])[:200])
        return res

    def search(self, query: str, limit: int = 10, platform: str = "") -> dict:
        self._take()
        return self._count(self.p.search(query, limit, platform))

    def scrape(self, url: str) -> dict:
        self._take()
        return self._count(self.p.scrape(url))

    def finish(self, **extra) -> dict:
        left_after = self.p.credits_left() if self.measure else None
        reported = round(self.reported_credits, 2) if isinstance(self.p, FirecrawlProvider) else None
        used, basis = None, "the provider does not report credits"
        if self.left_before is not None and left_after is not None:
            used, basis = max(0, self.left_before - left_after), "account balance before and after"
            # The balance can lag a few seconds behind; never report fewer credits than the calls said they used.
            if reported is not None and reported > used:
                used, basis = reported, "reported per call (the account balance had not caught up yet)"
        elif reported is not None and (self.reported_credits or not self.unknown_credit_calls):
            used, basis = reported, "reported by the provider"
        rec = {"at": self.started, "finished_at": _now(), "provider": self.p.name, "purpose": self.purpose,
               "pages": self.pages, "cap": self.cap, "credits_used": used, "credits_basis": basis,
               "credits_left": left_after, "errors": self.errors[:5], **extra}
        _log_run(self.root, rec)
        return rec


# ------------------------------------------------------------------ parsing real profile pages

_IG_RESERVED = {"p", "reel", "reels", "explore", "stories", "accounts", "tv", "about", "developer", "legal",
                "direct", "web", "privacy", "terms", "challenge", "popular", "directory", "tags", "locations"}
_YT_RESERVED = {"watch", "results", "feed", "playlist", "shorts", "embed", "redirect", "about", "t"}


def parse_count(raw: str | None) -> int | None:
    """'12.5K' -> 12500, '1,234' -> 1234, '1.2M' -> 1200000, '3 lakh' -> 300000."""
    if raw is None:
        return None
    s = str(raw).strip().lower().replace(",", "")
    m = re.fullmatch(r"(\d+(?:\.\d+)?)\s*(k|m|b|lakh|lac|cr|crore)?", s)
    if not m:
        return None
    n = float(m.group(1))
    mult = {"k": 1e3, "m": 1e6, "b": 1e9, "lakh": 1e5, "lac": 1e5, "cr": 1e7, "crore": 1e7}.get(m.group(2) or "", 1)
    return int(round(n * mult))


_NUM = r"(\d[\d,]*(?:\.\d+)?\s?(?:[KkMmBb]\b|lakh\b|crore\b)?)"


def classify_url(url: str) -> dict:
    """{platform, kind: profile|post|channel|other, handle}."""
    p = urllib.parse.urlsplit(url or "")
    host = (p.hostname or "").lower()
    segs = [s for s in p.path.split("/") if s]
    if host.endswith("instagram.com"):
        h = instagram_handle(url)
        if h:
            return {"platform": "instagram", "kind": "profile", "handle": h}
        if segs and segs[0] in ("p", "reel", "reels", "tv"):
            return {"platform": "instagram", "kind": "post", "handle": ""}
        if len(segs) >= 2 and segs[1] in ("p", "reel") and re.fullmatch(r"[A-Za-z0-9._]{1,30}", segs[0]):
            return {"platform": "instagram", "kind": "post", "handle": segs[0]}
        return {"platform": "instagram", "kind": "other", "handle": ""}
    if host.endswith("youtube.com") or host == "youtu.be":
        if segs and segs[0].startswith("@"):
            return {"platform": "youtube", "kind": "profile", "handle": segs[0][1:]}
        if len(segs) >= 2 and segs[0] in ("channel", "c", "user"):
            return {"platform": "youtube", "kind": "profile", "handle": segs[1]}
        if (segs and segs[0] in ("watch", "shorts")) or host == "youtu.be":
            return {"platform": "youtube", "kind": "post", "handle": ""}
        return {"platform": "youtube", "kind": "other", "handle": ""}
    if host.endswith("tiktok.com"):
        if segs and segs[0].startswith("@"):
            return {"platform": "tiktok", "kind": "post" if "video" in segs else "profile", "handle": segs[0][1:]}
        return {"platform": "tiktok", "kind": "other", "handle": ""}
    return {"platform": "", "kind": "other", "handle": ""}


def parse_profile_text(url: str, title: str = "", description: str = "", markdown: str = "",
                       structured: dict | None = None) -> dict:
    """Fields actually found on a profile or post page (search snippet, page metadata or page text). Never fills a
    gap: a field that is not on the page is left out."""
    cls = classify_url(url)
    out: dict[str, Any] = {"platform": cls["platform"], "kind": cls["kind"]}
    if cls["handle"]:
        out["handle"] = cls["handle"]
    if structured:
        for k, v in structured.items():
            if v not in (None, "", []):
                out[k] = v
    blob = " ".join(x for x in (title, description, markdown[:6000]) if x)

    def grab(label_re: str) -> int | None:
        m = re.search(_NUM + r"\s+" + label_re, blob, re.I)
        return parse_count(m.group(1)) if m else None

    if cls["platform"] in ("instagram", "tiktok"):
        for key, lab in (("followers", r"followers\b"), ("following", r"following\b"), ("posts", r"posts\b"),
                         ("likes_total", r"likes\b")):
            if key == "likes_total" and cls["platform"] != "tiktok":
                continue
            if key not in out:
                v = grab(lab)
                if v is not None:
                    out[key] = v
        m = re.search(r"from\s+(.+?)\s+\(@([A-Za-z0-9._]{1,30})\)", blob)
        if m:
            out.setdefault("name", m.group(1).strip()[:80])
            out.setdefault("handle", m.group(2))
        if cls["kind"] == "post":
            m = re.search(_NUM + r"\s+likes?,\s*" + _NUM + r"\s+comments?\s*-\s*([A-Za-z0-9._]{1,30})\s+on\b", blob, re.I)
            if m:
                out["post_likes"], out["post_comments"] = parse_count(m.group(1)), parse_count(m.group(2))
                out.setdefault("handle", m.group(3))
    if cls["platform"] == "youtube":
        for key, lab in (("subscribers", r"subscribers\b"), ("videos", r"videos\b")):
            v = grab(lab)
            if v is not None and key not in out:
                out[key] = v
        if title and "name" not in out:
            nm = re.sub(r"\s*-\s*YouTube\s*$", "", title).strip()
            if nm and nm.lower() != "youtube":
                out["name"] = nm[:80]
        if description and "bio" not in out and cls["kind"] == "profile":
            out["bio"] = description.strip()[:400]
    if cls["platform"] == "instagram" and "name" not in out and title:
        m = re.match(r"\s*(.+?)\s+\(@[A-Za-z0-9._]+\)", title)
        if m:
            out["name"] = m.group(1).strip()[:80]
    if "followers" not in out and "subscribers" in out:
        out["followers"] = out["subscribers"]
    posts = out.get("recent_posts") or []
    eng_rows = [p for p in posts if isinstance(p, dict) and isinstance(p.get("likes"), (int, float))]
    if eng_rows and isinstance(out.get("followers"), (int, float)) and out["followers"] > 0:
        avg = sum(float(p.get("likes") or 0) + float(p.get("comments") or 0) for p in eng_rows) / len(eng_rows)
        out["engagement_rate"] = round(avg / float(out["followers"]) * 100, 2)
        out["engagement_basis"] = f"average likes and comments on {len(eng_rows)} recent posts"
    return out
