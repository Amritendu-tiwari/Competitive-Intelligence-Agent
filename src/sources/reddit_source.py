"""Reddit ingestion via Reddit's public search JSON endpoint.

No auth / API key required -- this hits the same endpoint your browser
does when you search reddit.com, just asking for the .json representation.
Example: https://www.reddit.com/search.json?q=Notion+pricing&limit=25

Reddit increasingly rate-limits or blocks requests from non-browser user
agents / datacenter IPs. That is exactly the "platform blocks or
rate-limits us" case the spec calls out, so this source is written to:
  - use a descriptive but plain User-Agent (Reddit asks for one)
  - back off once on a 429 and retry a single time
  - treat 403/429/5xx/empty results as a *skip*, not a crash
  - never fabricate a substitute post
"""
from __future__ import annotations

import time
from typing import List, Tuple

import requests

from ..cache import Cache
from ..dedup import stable_id
from ..models import SourceDocument, SkippedSource
from ..proxy_config import get_proxies
from .base import Source


class RedditSource(Source):
    name = "reddit"

    def __init__(self, cache: Cache = None, max_posts: int = 5, timeout: int = 12):
        self.cache = cache
        self.max_posts = max_posts
        self.timeout = timeout
        self.session = requests.Session()
        proxies = get_proxies()
        if proxies:
            self.session.proxies.update(proxies)
        self.session.headers.update({
            "User-Agent": "competitive-intel-agent/0.1 (research tool; contact: local-run)"
        })

    def _get(self, url: str, params: dict):
        return self.session.get(url, params=params, timeout=self.timeout)

    def fetch(self, company: str, context_terms: List[str]) -> Tuple[List[SourceDocument], List[SkippedSource]]:
        query = company
        cache_key = f"reddit::{query}"
        if self.cache:
            cached = self.cache.get("reddit", cache_key)
            if cached is not None:
                docs = [SourceDocument(**d) for d in cached]
                return docs, []

        url = "https://www.reddit.com/search.json"
        params = {"q": query, "limit": self.max_posts, "sort": "relevance", "t": "year"}

        resp = None
        skips: List[SkippedSource] = []
        for attempt in range(2):
            try:
                resp = self._get(url, params)
            except (requests.exceptions.Timeout, requests.exceptions.ConnectionError) as e:
                if attempt == 0:
                    time.sleep(3)
                    continue
                skips.append(SkippedSource(company=company, platform=self.name,
                                            reason="unreachable", detail=str(e)))
                return [], skips
            except requests.exceptions.RequestException as e:
                skips.append(SkippedSource(company=company, platform=self.name,
                                            reason="unreachable", detail=str(e)))
                return [], skips

            if resp.status_code == 429:
                if attempt == 0:
                    time.sleep(2)
                    continue
                skips.append(SkippedSource(company=company, platform=self.name,
                                            reason="rate_limited", detail="HTTP 429 after retry"))
                return [], skips
            break

        if resp is None:
            skips.append(SkippedSource(company=company, platform=self.name,
                                        reason="unreachable", detail="no response"))
            return [], skips

        if resp.status_code == 403:
            skips.append(SkippedSource(company=company, platform=self.name,
                                        reason="blocked", detail="HTTP 403 (Reddit blocked this request)"))
            return [], skips

        if resp.status_code != 200:
            skips.append(SkippedSource(company=company, platform=self.name,
                                        reason="unreachable", detail=f"HTTP {resp.status_code}"))
            return [], skips

        try:
            payload = resp.json()
        except ValueError:
            skips.append(SkippedSource(company=company, platform=self.name,
                                        reason="blocked", detail="non-JSON response (likely an interstitial/block page)"))
            return [], skips

        children = payload.get("data", {}).get("children", [])
        if not children:
            skips.append(SkippedSource(company=company, platform=self.name,
                                        reason="empty", detail="no matching posts"))
            return [], skips

        docs: List[SourceDocument] = []
        for child in children:
            post = child.get("data", {})
            title = post.get("title", "") or ""
            body = post.get("selftext", "") or ""
            text = (title + "\n" + body).strip()
            if not text:
                continue
            permalink = post.get("permalink", "")
            docs.append(SourceDocument(
                company=company,
                platform=self.name,
                url=f"https://www.reddit.com{permalink}" if permalink else post.get("url", ""),
                title=title,
                text=text,
                date=(time.strftime("%Y-%m-%d", time.gmtime(post["created_utc"]))
                      if post.get("created_utc") else None),
                doc_id=stable_id(self.name, post.get("id", "") or title),
            ))
            # Pull top-level comments too if present via the post's own comment listing
            # (search.json doesn't include comments, so we only get post text here --
            # documented as a known limitation in the README).

        if self.cache and docs:
            self.cache.set("reddit", cache_key, [d.to_dict() for d in docs])

        return docs, skips
