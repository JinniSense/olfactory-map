"""Minimal HTTP helper for the ingest fetchers (stdlib only)."""

from __future__ import annotations

import urllib.request

USER_AGENT = "olfactory-map/0.1 (+https://github.com/JinniSense/olfactory-map)"


def fetch_text(url: str, *, timeout: float = 30.0) -> str:
    """GET ``url`` and decode it. Raises ``urllib.error.HTTPError`` on 4xx/5xx."""
    request = urllib.request.Request(
        url,
        headers={"User-Agent": USER_AGENT, "Accept": "text/html,application/json,*/*"},
    )
    with urllib.request.urlopen(request, timeout=timeout) as response:
        charset = response.headers.get_content_charset() or "utf-8"
        return response.read().decode(charset, errors="replace")
