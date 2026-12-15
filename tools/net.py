#!/usr/bin/env python3
"""Minimal HTTPS client for jobflow's API tools (Gmail, Telegram).

Every call names the hosts it may reach; anything else, plain http, or a redirect to
another host is refused. Tools take a `http` callable with this module's `request`
signature, so tests pass a fake and never touch the network.
"""
from __future__ import annotations

import json
import urllib.error
import urllib.request
from urllib.parse import urlsplit

TIMEOUT = 30
MAX_BYTES = 10 * 1024 * 1024
USER_AGENT = "claude-job-hunter/0.1"


class NetError(Exception):
    def __init__(self, message: str, status: int | None = None):
        super().__init__(message)
        self.status = status


def _check(url: str, allowed_hosts: set[str]) -> None:
    parts = urlsplit(url)
    if parts.scheme != "https" or (parts.hostname or "").lower() not in allowed_hosts:
        raise NetError(f"refusing to contact {parts.scheme}://{parts.hostname}: not an allowed host")


class _PinnedRedirects(urllib.request.HTTPRedirectHandler):
    def __init__(self, allowed_hosts: set[str]):
        self.allowed_hosts = allowed_hosts

    def redirect_request(self, req, fp, code, msg, headers, newurl):
        _check(newurl, self.allowed_hosts)
        return super().redirect_request(req, fp, code, msg, headers, newurl)


def request(method: str, url: str, *, allowed_hosts: set[str], headers: dict | None = None,
            data: bytes | None = None, timeout: int = TIMEOUT) -> tuple[int, bytes]:
    """Return (status, body). HTTP error statuses are returned, not raised; network
    failures and refused hosts raise NetError."""
    _check(url, allowed_hosts)
    req = urllib.request.Request(url, data=data, method=method,
                                 headers={"User-Agent": USER_AGENT, **(headers or {})})
    opener = urllib.request.build_opener(_PinnedRedirects(allowed_hosts))
    try:
        with opener.open(req, timeout=timeout) as resp:
            return resp.status, resp.read(MAX_BYTES + 1)[:MAX_BYTES]
    except urllib.error.HTTPError as exc:
        return exc.code, exc.read(MAX_BYTES)
    except (urllib.error.URLError, TimeoutError, OSError) as exc:
        raise NetError(f"{method} {urlsplit(url).hostname}: {exc}") from None


def json_body(status: int, body: bytes, what: str) -> dict:
    """Parse a JSON response, raising NetError on a non-2xx status or bad JSON."""
    try:
        data = json.loads(body.decode("utf-8") or "{}")
    except (UnicodeDecodeError, json.JSONDecodeError):
        data = None
    if not 200 <= status < 300:
        detail = ""
        if isinstance(data, dict):
            err = data.get("error")
            detail = err.get("message", "") if isinstance(err, dict) else str(err or data.get("description") or "")
        raise NetError(f"{what}: HTTP {status} {detail}".strip(), status)
    if not isinstance(data, dict):
        raise NetError(f"{what}: response is not a JSON object", status)
    return data
