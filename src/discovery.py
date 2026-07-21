"""Auto-discovery of competitors from just the target company name (+
optional description), using public web search -- no seed list required.

Two modes, same as claim extraction:

1. LLM mode (ANTHROPIC_API_KEY set): aggregates search-result titles/snippets
   about "<company> alternatives" / "<company> competitors" and asks Claude
   to return a clean, deduplicated JSON list of {name, domain, description}.
   More accurate, handles messy listicle formatting well.

2. Heuristic mode (no API key): regex-extracts Title Case candidate phrases
   from the same search results, filters obvious noise words (Review, Best,
   Top, Guide, Pricing, ...), counts how many distinct result snippets each
   candidate appears in, and keeps the most frequently-mentioned ones. Not
   as clean as LLM mode, but works with zero external dependencies.

Either way, the output feeds straight into intake.validate_and_dedup(), so
the same validation/dedup rules apply to discovered competitors as to a
manually supplied seed list -- discovery never bypasses that check.
"""
from __future__ import annotations

import json
import os
import re
from collections import Counter
from typing import List
import requests

from .sources.duckduckgo import ddg_search, fetch_page_text

_STOPWORDS = {
    "The", "This", "That", "These", "Those", "Best", "Top", "Review", "Reviews", "Guide", "Guides",
    "Pricing", "Features", "Alternative", "Alternatives", "Competitor", "Competitors",
    "Vs", "Versus", "App", "Apps", "Software", "Tool", "Tools", "Company", "Companies",
    "Free", "Paid", "Pros", "Cons", "Comparison", "List", "Overview", "Complete", "Ultimate",
    "New", "How", "What", "Why", "For", "And", "Or", "In", "On", "Of", "To", "A", "An",
    "We", "You", "Your", "Our", "Find", "Get", "See", "Read", "Discover", "Compare", "Check",
    "Here", "Some", "Many", "All", "Its", "Is", "Are", "Was", "Were", "Which", "Who", "When",
    "Sign", "Login", "Log", "Privacy", "Terms", "Cookie", "Cookies", "Policy", "Contact",
    "About", "Home", "Blog", "Help", "Support", "Menu", "Search", "Subscribe", "Newsletter",
    "January", "February", "March", "April", "May", "June", "July", "August", "September",
    "October", "November", "December", "Monday", "Tuesday", "Wednesday", "Thursday", "Friday",
    "Saturday", "Sunday", "Faq", "Verdict", "Honest", "Explore", "Learn", "More", "Try", "Start",
    "Team", "Teams", "User", "Users", "Plan", "Plans", "Feature", "Product", "Products",
    "Table", "Contents", "Conclusion", "Summary", "Introduction", "Bottom", "Line",
    "Let", "Fortune", "Also", "Even", "Both", "Each", "Every", "Most", "Other", "Others",
    "Such", "Very", "Really", "Well", "Still", "Yet", "Now", "Then", "Thus", "However",
    "Overall", "Finally", "First", "Second", "Third", "Next", "Last", "Note", "Notes",
    "Update", "Updated", "Image", "Screenshot", "Source", "Via", "Credit",
    "Example", "Examples", "Info", "Information", "Page", "Post", "Article", "Content",
    "2024", "2025", "2026", "2027",
}
_CANDIDATE_RE = re.compile(r"\b([A-Z][a-zA-Z0-9]*(?:\s[A-Z][a-zA-Z0-9]*){0,2})\b")


def _clean_candidate(phrase: str) -> str:
    words = [w for w in phrase.split() if w not in _STOPWORDS]
    return " ".join(words).strip()


def _heuristic_discover(company_name: str, description: str, max_competitors: int) -> List[dict]:
    """Cross-document frequency approach: fetch several independently-written
    'alternatives'/'vs' pages, extract Title Case candidate phrases from each,
    and only keep names that show up in at least 2 DISTINCT documents.

    This is what actually filters noise -- a random capitalized phrase from
    one article's prose ("Table Of Contents", "Get Started") essentially
    never repeats verbatim across multiple independently-written articles,
    but a real competitor's product name does.
    """
    queries = [f"{company_name} alternatives", f"{company_name} vs", f"{company_name} competitors"]
    doc_frequency: Counter = Counter()   # candidate -> number of distinct documents it appeared in
    total_mentions: Counter = Counter()  # candidate -> total mentions (tiebreaker)
    seen_urls = set()

    for q in queries:
        try:
            results = ddg_search(q, max_results=5)
        except requests.exceptions.RequestException:
            continue
        for r in results:
            if r["url"] in seen_urls:
                continue
            seen_urls.add(r["url"])
            try:
                text = fetch_page_text(r["url"], max_chars=4000)
            except Exception:
                text = r["snippet"]
            if not text:
                continue

            candidates_in_doc = set()
            for match in _CANDIDATE_RE.findall(text):
                candidate = _clean_candidate(match)
                if (len(candidate) < 3 or candidate.lower() == company_name.lower()
                        or candidate.lower() in company_name.lower()
                        or company_name.lower() in candidate.lower()):
                    continue
                candidates_in_doc.add(candidate)
                total_mentions[candidate] += 1

            for candidate in candidates_in_doc:
                doc_frequency[candidate] += 1

    # keep only candidates corroborated by 2+ independent documents
    ranked = sorted(
        (c for c in doc_frequency if doc_frequency[c] >= 2),
        key=lambda c: (doc_frequency[c], total_mentions[c]),
        reverse=True,
    )
    return [{"name": name, "domain": None, "description": ""} for name in ranked[:max_competitors]]


def _llm_discover(company_name: str, description: str, max_competitors: int, api_key: str) -> List[dict]:
    queries = [f"{company_name} alternatives", f"{company_name} competitors"]
    blob_parts = []
    for q in queries:
        try:
            results = ddg_search(q, max_results=6)
        except requests.exceptions.RequestException:
            continue
        for r in results:
            blob_parts.append(f"- {r['title']}: {r['snippet']}")
    blob = "\n".join(blob_parts)
    if not blob:
        return []

    system = (
        "You identify real, distinctly-named competitor companies/products for a given "
        "target company, based only on the search-result snippets provided. Respond with "
        "ONLY a JSON array, no prose, no markdown fences. Each element: "
        '{"name": "...", "domain": "example.com" or null, "description": "one-line description"}. '
        f"Return at most {max_competitors} entries. Do not include the target company itself, "
        "and do not invent companies that aren't mentioned in the snippets."
    )
    user = f"Target company: {company_name}\nDescription: {description}\n\nSearch snippets:\n{blob[:4000]}"

    resp = requests.post(
        "https://api.anthropic.com/v1/messages",
        headers={"x-api-key": api_key, "anthropic-version": "2023-06-01", "content-type": "application/json"},
        json={"model": "claude-sonnet-4-6", "max_tokens": 1000,
              "system": system, "messages": [{"role": "user", "content": user}]},
        timeout=30,
    )
    resp.raise_for_status()
    data = resp.json()
    text = "".join(b["text"] for b in data.get("content", []) if b.get("type") == "text").strip()
    text = re.sub(r"^```json\s*|\s*```$", "", text.strip())
    try:
        parsed = json.loads(text)
    except json.JSONDecodeError:
        return []
    if not isinstance(parsed, list):
        return []
    return [
        {"name": (item.get("name") or "").strip(), "domain": item.get("domain"),
         "description": (item.get("description") or "").strip()}
        for item in parsed if item.get("name")
    ]


def _pure_knowledge_discover(company_name: str, description: str, max_competitors: int, api_key: str) -> List[dict]:
    """Last-resort discovery when web search itself is unreachable: ask
    Claude directly, from training knowledge only, with no search snippets
    to ground it. Marked identically to the claim-level fallback in spirit --
    this is why callers should treat a "discovered=True" result as lower
    confidence when it came from here vs. from search-grounded discovery.
    """
    system = (
        "You know about many companies and products. Based only on your own knowledge "
        "(no web search available), name real, distinctly-named competitors for the given "
        "target company. Respond with ONLY a JSON array, no prose, no markdown fences. Each "
        'element: {"name": "...", "domain": "example.com" or null, "description": "one-line description"}. '
        f"Return at most {max_competitors} entries. Only include companies you are reasonably "
        "confident actually exist and compete in the same space -- return fewer entries rather "
        "than guessing if you're not sure."
    )
    user = f"Target company: {company_name}\nDescription: {description}"

    resp = requests.post(
        "https://api.anthropic.com/v1/messages",
        headers={"x-api-key": api_key, "anthropic-version": "2023-06-01", "content-type": "application/json"},
        json={"model": "claude-sonnet-4-6", "max_tokens": 800,
              "system": system, "messages": [{"role": "user", "content": user}]},
        timeout=30,
    )
    resp.raise_for_status()
    data = resp.json()
    text = "".join(b["text"] for b in data.get("content", []) if b.get("type") == "text").strip()
    text = re.sub(r"^```json\s*|\s*```$", "", text.strip())
    parsed = json.loads(text)
    if not isinstance(parsed, list):
        return []
    return [
        {"name": (item.get("name") or "").strip(), "domain": item.get("domain"),
         "description": (item.get("description") or "").strip()}
        for item in parsed if item.get("name")
    ]


def discover_competitors(company_name: str, description: str = "", max_competitors: int = 5) -> List[dict]:
    """Returns a list of {name, domain, description} dicts, ready to hand
    straight to intake.validate_and_dedup(). Never raises -- falls back
    through search-grounded modes and, as a last resort, pure model
    knowledge (if an API key is set), since "sparse discoverable
    competitors" is an explicitly supported case, and a fully offline
    network shouldn't leave the brief empty when an API key is available.
    """
    api_key = os.environ.get("ANTHROPIC_API_KEY")
    if api_key:
        try:
            found = _llm_discover(company_name, description, max_competitors, api_key)
            if found:
                return found
        except Exception:
            pass  # fall through to heuristic mode below

    try:
        found = _heuristic_discover(company_name, description, max_competitors)
        if found:
            return found
    except Exception:
        pass  # fall through to pure-knowledge mode below

    # Both search-grounded modes came up empty -- most likely because web
    # search itself is unreachable (blocked network) rather than because
    # there's genuinely nothing to find. If an API key is available, ask
    # Claude directly rather than returning an empty competitor list.
    if api_key:
        try:
            return _pure_knowledge_discover(company_name, description, max_competitors, api_key)
        except Exception:
            return []
    return []
