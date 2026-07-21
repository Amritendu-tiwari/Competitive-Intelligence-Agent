"""Supplementary source: public search-engine results.

Spec requirement: "supplementary signal from at least one other public
source (review sites, company pages, product listings, news, or
search-engine results surfacing LinkedIn pages)".

We use DuckDuckGo's HTML endpoint (html.duckduckgo.com/html/) because it
requires no API key/auth and returns plain HTML we can parse with
BeautifulSoup. This one query surfaces whatever is publicly indexed --
news articles, G2/Capterra review pages, and yes, LinkedIn company pages
(we can't scrape LinkedIn itself; it aggressively blocks non-logged-in
scraping and doing so directly would violate its terms -- see README
"LinkedIn" section). Instead we treat LinkedIn URLs surfaced in results as
identity/positioning evidence using just the search snippet, and we
attempt full-page fetch+extract for everything else (news, review sites).

Handles:
  - LinkedIn/any URL that 403s or times out on fetch -> falls back to the
    search snippet text instead of failing the whole source
  - empty search results -> skip, not a crash
"""
from __future__ import annotations

from typing import List, Tuple
from urllib.parse import urlparse

import requests
from bs4 import BeautifulSoup

from ..cache import Cache
from ..dedup import stable_id
from ..models import SourceDocument, SkippedSource
from ..proxy_config import get_proxies
from .base import Source
from .duckduckgo import ddg_search, fetch_page_text

_HEADERS = {"User-Agent": "Mozilla/5.0 (compatible; competitive-intel-agent/0.1)"}


class WebSearchSource(Source):
    name = "web_search"

    def __init__(self, cache: Cache = None, max_results: int = 2, timeout: int = 12,
                 fetch_full_pages: bool = True):
        self.cache = cache
        self.max_results = max_results
        self.timeout = timeout
        self.fetch_full_pages = fetch_full_pages
        self.session = requests.Session()
        proxies = get_proxies()
        if proxies:
            self.session.proxies.update(proxies)
        self.session.headers.update(_HEADERS)

    def _search(self, query: str):
        return ddg_search(query, max_results=self.max_results, timeout=self.timeout, session=self.session)

    def _fetch_page_text(self, url: str, max_chars: int = 3000) -> str:
        return fetch_page_text(url, max_chars=max_chars, timeout=self.timeout, session=self.session)

    def fetch(self, company: str, context_terms: List[str]) -> Tuple[List[SourceDocument], List[SkippedSource]]:
        query = f"{company} review pricing features"
        cache_key = f"web_search::{query}"
        if self.cache:
            cached = self.cache.get("web_search", cache_key)
            if cached is not None:
                return [SourceDocument(**d) for d in cached], []

        skips: List[SkippedSource] = []
        try:
            results = self._search(query)
        except requests.exceptions.RequestException as e:
            skips.append(SkippedSource(company=company, platform=self.name,
                                        reason="unreachable", detail=str(e)))
            return [], skips

        if not results:
            skips.append(SkippedSource(company=company, platform=self.name,
                                        reason="empty", detail="no search results"))
            return [], skips

        docs: List[SourceDocument] = []
        for r in results:
            host = urlparse(r["url"]).netloc.lower()
            text = r["snippet"]
            if self.fetch_full_pages and "linkedin.com" not in host:
                try:
                    full_text = self._fetch_page_text(r["url"])
                    if full_text:
                        text = full_text
                except (requests.exceptions.RequestException, ValueError):
                    # blocked/unreachable page -- fall back to the snippet we
                    # already have rather than dropping this result entirely
                    skips.append(SkippedSource(
                        company=company, platform=f"{self.name}:{host}",
                        reason="blocked", detail=f"could not fetch full page, used snippet: {r['url']}"
                    ))
            if "linkedin.com" in host:
                # Never attempt to scrape LinkedIn directly (auth-walled, ToS-restricted).
                # We only use what the search engine already surfaced publicly.
                text = r["snippet"]

            if not text:
                continue

            docs.append(SourceDocument(
                company=company,
                platform=self.name if "linkedin.com" not in host else "linkedin_via_search",
                url=r["url"],
                title=r["title"],
                text=text,
                date=None,
                doc_id=stable_id(self.name, r["url"]),
            ))

        if self.cache and docs:
            self.cache.set("web_search", cache_key, [d.to_dict() for d in docs])

        return docs, skips
