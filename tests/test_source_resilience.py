"""Required test 1: unreachable, blocked, or empty source handling.

We monkeypatch the network-facing methods so these tests run offline and
deterministically -- no real HTTP calls, no flakiness.
"""
import requests

from src.sources.reddit_source import RedditSource
from src.sources.web_search_source import WebSearchSource


class _FakeResponse:
    def __init__(self, status_code=200, json_data=None, raise_json_error=False):
        self.status_code = status_code
        self._json_data = json_data
        self._raise_json_error = raise_json_error

    def json(self):
        if self._raise_json_error:
            raise ValueError("not json")
        return self._json_data


def test_reddit_blocked_403_is_skipped_not_raised(monkeypatch):
    source = RedditSource(cache=None)
    monkeypatch.setattr(source, "_get", lambda url, params: _FakeResponse(status_code=403))

    docs, skips = source.fetch("Notion", context_terms=[])

    assert docs == []
    assert len(skips) == 1
    assert skips[0].reason == "blocked"
    assert skips[0].company == "Notion"


def test_reddit_empty_results_is_skipped_not_raised(monkeypatch):
    source = RedditSource(cache=None)
    monkeypatch.setattr(source, "_get", lambda url, params: _FakeResponse(
        status_code=200, json_data={"data": {"children": []}}))

    docs, skips = source.fetch("Notion", context_terms=[])

    assert docs == []
    assert len(skips) == 1
    assert skips[0].reason == "empty"


def test_reddit_unreachable_network_error_is_skipped_not_raised(monkeypatch):
    source = RedditSource(cache=None)

    def raise_connection_error(url, params):
        raise requests.exceptions.ConnectionError("simulated network failure")

    monkeypatch.setattr(source, "_get", raise_connection_error)
    monkeypatch.setattr("time.sleep", lambda s: None)  # skip real backoff delay in tests

    docs, skips = source.fetch("Notion", context_terms=[])

    assert docs == []
    assert len(skips) == 1
    assert skips[0].reason == "unreachable"


def test_reddit_rate_limited_retries_then_skips(monkeypatch):
    source = RedditSource(cache=None)
    calls = {"n": 0}

    def flaky_get(url, params):
        calls["n"] += 1
        return _FakeResponse(status_code=429)

    monkeypatch.setattr(source, "_get", flaky_get)
    monkeypatch.setattr("time.sleep", lambda s: None)  # don't actually sleep in tests

    docs, skips = source.fetch("Notion", context_terms=[])

    assert calls["n"] == 2  # one retry
    assert docs == []
    assert skips[0].reason == "rate_limited"


def test_web_search_empty_results_is_skipped_not_raised(monkeypatch):
    source = WebSearchSource(cache=None)
    monkeypatch.setattr(source, "_search", lambda query: [])

    docs, skips = source.fetch("Notion", context_terms=[])

    assert docs == []
    assert len(skips) == 1
    assert skips[0].reason == "empty"


def test_web_search_falls_back_to_snippet_when_page_fetch_blocked(monkeypatch):
    source = WebSearchSource(cache=None)
    monkeypatch.setattr(source, "_search", lambda query: [
        {"url": "https://example.com/notion-review", "title": "Notion Review", "snippet": "Notion is great for docs."}
    ])

    def raise_forbidden(url, max_chars=3000):
        raise requests.exceptions.HTTPError("403 Forbidden")

    monkeypatch.setattr(source, "_fetch_page_text", raise_forbidden)

    docs, skips = source.fetch("Notion", context_terms=[])

    assert len(docs) == 1
    assert docs[0].text == "Notion is great for docs."  # fell back to snippet, didn't crash or fabricate
    assert any(s.reason == "blocked" for s in skips)


def test_web_search_never_scrapes_linkedin_directly(monkeypatch):
    source = WebSearchSource(cache=None)
    monkeypatch.setattr(source, "_search", lambda query: [
        {"url": "https://www.linkedin.com/company/notion-hq", "title": "Notion | LinkedIn",
         "snippet": "Notion has 1,200 employees."}
    ])

    def fail_if_called(url, max_chars=3000):
        raise AssertionError("Should never attempt to fetch LinkedIn pages directly")

    monkeypatch.setattr(source, "_fetch_page_text", fail_if_called)

    docs, skips = source.fetch("Notion", context_terms=[])

    assert len(docs) == 1
    assert docs[0].platform == "linkedin_via_search"
    assert docs[0].text == "Notion has 1,200 employees."
