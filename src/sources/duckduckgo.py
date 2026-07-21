"""Shared DuckDuckGo HTML-endpoint search helper.

Pulled out of web_search_source.py so the same no-auth search capability
can be reused by src/discovery.py (auto-discovering competitors) without
duplicating the request/parsing logic.

Both functions here retry once with backoff before giving up -- a slow
or flaky connection shouldn't be mistaken for a hard block after a single
quick timeout. Only after the retry also fails does the caller get to
treat this as unreachable/blocked and fall back (see llm_fallback.py).
"""
from __future__ import annotations

import time
from typing import List
from urllib.parse import urlparse, parse_qs, unquote

import requests
from bs4 import BeautifulSoup

from ..proxy_config import get_proxies

_HEADERS = {"User-Agent": "Mozilla/5.0 (compatible; competitive-intel-agent/0.1)"}
DEFAULT_TIMEOUT = 25   # generous -- slow connections get a real chance before we give up
RETRY_BACKOFF_SECONDS = 3


def resolve_ddg_redirect(href: str) -> str:
    """DuckDuckGo's HTML results wrap every link in
    //duckduckgo.com/l/?uddg=<encoded target>&rut=... -- unwrap to the real URL.
    """
    if not href:
        return href
    if href.startswith("//"):
        href = "https:" + href
    parsed = urlparse(href)
    if "duckduckgo.com" in parsed.netloc and parsed.path.startswith("/l/"):
        qs = parse_qs(parsed.query)
        target = qs.get("uddg", [None])[0]
        if target:
            return unquote(target)
    return href


def fetch_page_text(url: str, max_chars: int = 3000, timeout: int = DEFAULT_TIMEOUT,
                     session: requests.Session = None) -> str:
    sess = session or requests.Session()
    proxies = get_proxies()
    if proxies:
        sess.proxies.update(proxies)
    sess.headers.update(_HEADERS)
    last_exc = None
    for attempt in range(2):
        try:
            resp = sess.get(url, timeout=timeout)
            resp.raise_for_status()
            ctype = resp.headers.get("Content-Type", "")
            if "text/html" not in ctype and "application/xhtml" not in ctype:
                raise ValueError("non-HTML content")
            soup = BeautifulSoup(resp.text, "html.parser")
            for tag in soup(["script", "style", "nav", "footer", "header"]):
                tag.decompose()
            return soup.get_text(" ", strip=True)[:max_chars]
        except (requests.exceptions.Timeout, requests.exceptions.ConnectionError) as e:
            last_exc = e
            if attempt == 0:
                time.sleep(RETRY_BACKOFF_SECONDS)
                continue
            raise
        except Exception:
            raise
    raise last_exc


def ddg_search(query: str, max_results: int = 6, timeout: int = DEFAULT_TIMEOUT,
               session: requests.Session = None) -> List[dict]:
    """Returns [{"url", "title", "snippet"}, ...]. Raises requests exceptions
    on network failure (after one retry) -- callers decide how to turn that
    into a skip / fallback trigger.
    """
    sess = session or requests.Session()
    proxies = get_proxies()
    if proxies:
        sess.proxies.update(proxies)
    sess.headers.update(_HEADERS)

    resp = None
    last_exc = None
    for attempt in range(2):
        try:
            resp = sess.get("https://html.duckduckgo.com/html/", params={"q": query}, timeout=timeout)
            resp.raise_for_status()
            break
        except (requests.exceptions.Timeout, requests.exceptions.ConnectionError) as e:
            last_exc = e
            resp = None
            if attempt == 0:
                time.sleep(RETRY_BACKOFF_SECONDS)
                continue
            raise
    if resp is None:
        raise last_exc

    soup = BeautifulSoup(resp.text, "html.parser")
    results = []
    for result in soup.select(".result")[:max_results]:
        link_tag = result.select_one(".result__a")
        snippet_tag = result.select_one(".result__snippet")
        if not link_tag:
            continue
        url = resolve_ddg_redirect(link_tag.get("href", ""))
        title = link_tag.get_text(" ", strip=True)
        snippet = snippet_tag.get_text(" ", strip=True) if snippet_tag else ""
        if url:
            results.append({"url": url, "title": title, "snippet": snippet})
    return results
