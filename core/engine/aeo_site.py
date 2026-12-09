"""Site-readiness checks for AI answer engines, used by the SEO desk's technical audit.

Adapted from the openaeo site checker (skills/openaeo/scripts/site_check.py, https://github.com/wespreadjam/openaeo).
MIT License. Copyright (c) 2026 openaeo contributors. Full notice: knowledge/playbooks/seo_aeo/OPENAEO_LICENSE.

Pure helpers (no network): robots.txt rules per bot and per store path (longest match wins, Allow wins ties), the
bots that matter and what each one does, crawler user agents for the CDN test, bot-challenge detection, prices in raw
HTML, and sitemap last-modified dates.
"""

from __future__ import annotations

import re
import xml.etree.ElementTree as ET

# What each robots.txt token does. "search" bots fetch pages when an engine answers (or build the index it answers
# from), so blocking them hides the store from that engine. "training" bots collect data to train models; blocking
# them is the owner's choice and costs nothing in answers. "grounding" is Google-Extended: not a crawler of its own,
# but it decides whether Gemini apps and Vertex AI grounding may use the site, so blocking it can drop the store from
# Gemini's citations.
ROBOTS_TOKENS: dict[str, str] = {
    "OAI-SearchBot": "search", "ChatGPT-User": "search", "GPTBot": "training",
    "PerplexityBot": "search", "Perplexity-User": "search",
    "Claude-SearchBot": "search", "Claude-User": "search", "ClaudeBot": "training",
    "Googlebot": "search", "Google-Extended": "grounding", "Bingbot": "search",
    "DuckAssistBot": "search", "MistralAI-User": "search",
    "Meta-ExternalAgent": "training", "Amazonbot": "training", "Applebot-Extended": "training",
}
BOT_PURPOSE: dict[str, str] = {
    "search": "Fetches pages when an AI answers, or builds the index it answers from.",
    "training": "Collects pages to train models. Blocking it is your choice and does not hide you from answers.",
    "grounding": "Lets Gemini apps and Google's grounding use your pages. Blocking it can drop you from Gemini answers.",
}

# Shopify store paths that matter for answers.
STORE_PATHS: tuple[str, ...] = ("/", "/collections/", "/products/", "/blogs/", "/pages/")

BROWSER_UA = ("Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) "
              "Chrome/131.0 Safari/537.36")
# User agents for the CDN / firewall test: does the store answer an AI crawler the way it answers a browser?
CRAWLER_UAS: dict[str, str] = {
    "OAI-SearchBot": "Mozilla/5.0 AppleWebKit/537.36 (KHTML, like Gecko); compatible; OAI-SearchBot/1.0; +https://openai.com/searchbot",
    "ChatGPT-User": "Mozilla/5.0 AppleWebKit/537.36 (KHTML, like Gecko); compatible; ChatGPT-User/1.0; +https://openai.com/bot",
    "PerplexityBot": "Mozilla/5.0 AppleWebKit/537.36 (KHTML, like Gecko; compatible; PerplexityBot/1.0; +https://perplexity.ai/perplexitybot)",
    "Claude-User": "Mozilla/5.0 AppleWebKit/537.36 (KHTML, like Gecko; compatible; Claude-User/1.0; +Claude-User@anthropic.com)",
    "Googlebot": "Mozilla/5.0 (compatible; Googlebot/2.1; +http://www.google.com/bot.html)",
    "Bingbot": "Mozilla/5.0 AppleWebKit/537.36 (KHTML, like Gecko; compatible; bingbot/2.0; +http://www.bing.com/bingbot.htm) Chrome/116.0.1938.76 Safari/537.36",
}
CDN_CAVEAT = (
    "This test sends each crawler's name from your own computer. Cloudflare and other CDNs check real bots by their "
    "IP address, so the result can be wrong both ways. Check the CDN's bot settings or logs before you change anything."
)

PRICE_RE = re.compile(r"(?:₹|rs\.?|inr|\$|usd|€|eur|£|gbp|aed)\s*\d[\d,]*(?:\.\d{1,2})?|\d[\d,]*(?:\.\d{1,2})?\s*(?:inr|usd|eur|gbp|aed)\b", re.I)


def robots_groups(robots_txt: str) -> dict[str, list[tuple[bool, str]]]:
    """{lowercased agent: [(is_allow, path), ...]}. Agents listed together share the rules that follow them."""
    groups: dict[str, list[tuple[bool, str]]] = {}
    current: list[str] = []
    last_was_agent = False
    for raw in str(robots_txt or "").splitlines():
        line = raw.split("#", 1)[0].strip()
        if ":" not in line:
            continue
        key, val = [s.strip() for s in line.split(":", 1)]
        key = key.lower()
        if key == "user-agent":
            if not last_was_agent:
                current = []
            current.append(val.lower())
            groups.setdefault(val.lower(), [])
            last_was_agent = True
        elif key in ("allow", "disallow"):
            last_was_agent = False
            for agent in current:
                groups.setdefault(agent, []).append((key == "allow", val))
        else:
            last_was_agent = False
    return groups


def sitemaps_in_robots(robots_txt: str) -> list[str]:
    return list(dict.fromkeys(re.findall(r"(?im)^\s*sitemap:\s*(\S+)", str(robots_txt or ""))))


def matching_rule(groups: dict, token: str, path: str = "/") -> tuple[bool, str] | None:
    """The rule that decides `path` for `token`: longest match wins, Allow wins a tie. None means allowed by default."""
    rules = groups.get(token.lower())
    if rules is None:
        rules = groups.get("*", [])
    best: tuple[bool, str] | None = None
    for allow, rule_path in rules:
        if rule_path == "":
            continue
        pattern = re.escape(rule_path).replace(r"\*", ".*")
        if pattern.endswith(r"\$"):
            pattern = pattern[:-2] + "$"
        if re.match(pattern, path):
            if best is None or len(rule_path) > len(best[1]) or (len(rule_path) == len(best[1]) and allow):
                best = (allow, rule_path)
    return best


def is_blocked(groups: dict, token: str, path: str = "/") -> bool:
    rule = matching_rule(groups, token, path)
    return bool(rule and not rule[0])


def robots_matrix(robots_txt: str, paths: tuple[str, ...] = STORE_PATHS) -> list[dict]:
    """One row per bot: its kind, which store paths it is blocked from, and a plain status."""
    groups = robots_groups(robots_txt)
    rows: list[dict] = []
    for token, kind in ROBOTS_TOKENS.items():
        blocked_paths = [p for p in paths if is_blocked(groups, token, p)]
        if not blocked_paths:
            status = "allowed"
        elif len(blocked_paths) == len(paths):
            status = "blocked"
        else:
            status = "partial"
        rule = matching_rule(groups, token, blocked_paths[0]) if blocked_paths else matching_rule(groups, token, "/")
        if rule:
            rule_txt = f"{'Allow' if rule[0] else 'Disallow'}: {rule[1]}"
        else:
            rule_txt = "No rule (allowed by default)"
        rows.append({
            "bot": token,
            "kind": kind,
            "status": status,
            "blocked_paths": blocked_paths,
            "rule": rule_txt,
            "owner_choice": kind == "training",
        })
    return rows


def looks_challenged(status: int, headers: dict | None, body: bytes | str) -> bool:
    """A refusal or a bot challenge page (403, 429, 503, Cloudflare's 'just a moment')."""
    h = {str(k).lower(): v for k, v in (headers or {}).items()}
    if status in (403, 429, 503):
        return True
    if "cf-mitigated" in h:
        return True
    text = body.decode("utf-8", errors="replace") if isinstance(body, bytes) else str(body or "")
    return bool(re.search(r"just a moment|attention required|verify you are human|captcha", text[:5000], re.I))


def has_price_text(visible_text: str) -> bool:
    return bool(PRICE_RE.search(str(visible_text or "")))


def sitemap_entries(xml_text: str) -> tuple[list[str], list[str], list[str]]:
    """(page urls, child sitemap urls, lastmod dates as YYYY-MM-DD) from one sitemap file."""
    urls: list[str] = []
    subs: list[str] = []
    lastmods: list[str] = []
    try:
        root_el = ET.fromstring(str(xml_text or "").strip())
    except ET.ParseError:
        return urls, subs, lastmods
    for parent in root_el.iter():
        ptag = parent.tag.split("}")[-1].lower()
        if ptag not in ("url", "sitemap"):
            continue
        loc = ""
        mod = ""
        for child in parent:
            ctag = child.tag.split("}")[-1].lower()
            if ctag == "loc" and child.text:
                loc = child.text.strip()
            elif ctag == "lastmod" and child.text:
                mod = child.text.strip()[:10]
        if not loc:
            continue
        if ptag == "sitemap":
            subs.append(loc)
        else:
            urls.append(loc)
            if mod:
                lastmods.append(mod)
    return urls, subs, lastmods


def lastmod_summary(url_count: int, lastmods: list[str]) -> dict:
    """How many sitemap pages carry a last-modified date, the newest one, and whether the dates look real."""
    distinct = len(set(lastmods))
    return {
        "urls_with_lastmod": len(lastmods),
        "lastmod_coverage_pct": round(100.0 * len(lastmods) / url_count, 1) if url_count else None,
        "newest_lastmod": max(lastmods) if lastmods else None,
        "distinct_lastmod_dates": distinct,
        "all_same_date": bool(len(lastmods) > 5 and distinct == 1),
    }
