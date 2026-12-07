"""Canonical SSRF-safe HTTP client (ADR-001, ADR-004).

All outbound HTTP fetches of user- or brand-supplied URLs must validate scheme,
host, resolved IPs (blocking loopback, private, link-local, metadata, multicast),
and every redirect hop before sending bytes.
"""

from __future__ import annotations

import ipaddress
import socket
from collections.abc import Mapping
from dataclasses import dataclass
from urllib.parse import urljoin, urlparse

import httpx

_BLOCKED_HOST_SUFFIXES = (".local", ".localdomain", ".internal", ".localhost", ".lan", ".home.arpa")
_BLOCKED_HOSTS = frozenset({"localhost", "localhost.localdomain", "metadata.google.internal", "169.254.169.254"})


class SsrfBlockedError(ValueError):
    """Raised when an outbound URL resolves to a blocked or non-public destination."""


@dataclass(frozen=True)
class HttpResponse:
    url: str
    status_code: int
    headers: Mapping[str, str]
    body: bytes

    @property
    def text(self) -> str:
        return self.body.decode("utf-8", errors="replace")


def _ip_is_public(raw_ip: str) -> bool:
    try:
        addr = ipaddress.ip_address(raw_ip.split("%", 1)[0])
    except ValueError:
        return False
    if addr.is_private or addr.is_loopback or addr.is_link_local:
        return False
    if addr.is_multicast or addr.is_reserved or addr.is_unspecified:
        return False
    return bool(addr.is_global)


def validate_public_url(
    url: str,
    *,
    allow_http: bool = False,
    resolve_dns: bool = True,
) -> str:
    """Validate URL scheme, credentials, hostname, and resolved IPs against SSRF."""
    cleaned = (url or "").strip()
    if not cleaned:
        raise SsrfBlockedError("URL is empty")
    parsed = urlparse(cleaned)
    allowed_schemes = ("https", "http") if allow_http else ("https",)
    if parsed.scheme.lower() not in allowed_schemes:
        raise SsrfBlockedError(f"Disallowed URL scheme: {parsed.scheme!r}")
    if parsed.username or parsed.password:
        raise SsrfBlockedError("URL credentials are forbidden")
    host = (parsed.hostname or "").strip().lower().rstrip(".")
    if not host:
        raise SsrfBlockedError("URL missing hostname")
    if host in _BLOCKED_HOSTS or any(host.endswith(suf) for suf in _BLOCKED_HOST_SUFFIXES):
        raise SsrfBlockedError(f"Blocked internal host: {host}")

    # Direct IP literal check (catches IPv4, IPv6, decimal/hex obfuscation where parsed)
    is_ip_literal = False
    try:
        ipaddress.ip_address(host.split("%", 1)[0])
        is_ip_literal = True
    except ValueError:
        is_ip_literal = False
    if is_ip_literal and not _ip_is_public(host):
        raise SsrfBlockedError(f"Blocked non-public IP literal: {host}")

    # Numeric/octal/hex IPv4 obfuscations like 0x7f000001 or 2130706433
    if host.isdigit() or host.startswith("0x"):
        raise SsrfBlockedError(f"Blocked numeric host literal: {host}")

    if resolve_dns:
        try:
            infos = socket.getaddrinfo(host, parsed.port or (443 if parsed.scheme == "https" else 80))
        except OSError as exc:
            raise SsrfBlockedError(f"Could not resolve host {host}: {exc}") from exc
        resolved_ips = {str(info[4][0]) for info in infos if info[4]}
        if not resolved_ips:
            raise SsrfBlockedError(f"Host resolved to no IP addresses: {host}")
        for ip_str in resolved_ips:
            if not _ip_is_public(ip_str):
                raise SsrfBlockedError(f"Host {host} resolved to non-public IP {ip_str}")

    return cleaned


def validate_href_scheme(url: str) -> str:
    """Validate a link href for HTML rendering (allows https, http, mailto, relative / or #)."""
    cleaned = (url or "").strip()
    if not cleaned:
        return "#"
    if cleaned.startswith(("/", "#")):
        return cleaned
    scheme = urlparse(cleaned).scheme.lower()
    if scheme in ("https", "http", "mailto"):
        return cleaned
    return "#"


def fetch_public(
    url: str,
    *,
    method: str = "GET",
    headers: Mapping[str, str] | None = None,
    timeout: float = 15.0,
    max_redirects: int = 3,
    max_bytes: int = 5_000_000,
    allow_http: bool = True,
) -> HttpResponse:
    """Perform an SSRF-safe HTTP request validating every redirect hop."""
    current = validate_public_url(url, allow_http=allow_http, resolve_dns=True)
    req_headers = dict(headers or {})
    with httpx.Client(follow_redirects=False, timeout=timeout) as client:
        for _ in range(max_redirects + 1):
            resp = client.request(method.upper(), current, headers=req_headers)
            if resp.is_redirect and "location" in resp.headers:
                nxt = urljoin(current, resp.headers["location"])
                current = validate_public_url(nxt, allow_http=allow_http, resolve_dns=True)
                continue
            body = resp.content[:max_bytes]
            return HttpResponse(
                url=str(resp.url),
                status_code=resp.status_code,
                headers=dict(resp.headers),
                body=body,
            )
    raise SsrfBlockedError(f"Exceeded max redirects ({max_redirects}) for {url}")
