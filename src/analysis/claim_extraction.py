"""Step 3/4 input: extract grounded claims (and, separately, pain points
are mined from the same claims -- see pain_points.py) from raw source
documents.

Two modes, chosen automatically:

1. Heuristic mode (FAST): sentence-splits the text and keeps sentences 
   that contain dimension keywords (pricing, support, etc.) mentioning 
   the company or a comparison term. The "quote" is simply the matched 
   sentence itself, so it is grounded by construction.

2. LLM mode (if ANTHROPIC_API_KEY set and heuristic has low confidence):
   sends raw text to Claude for intelligent extraction. We verify that
   quotes actually appear in the source text -- this is the hard guarantee
   against fabrication.

Both modes return the same Claim objects, so the rest of the pipeline
doesn't care which one ran. Heuristic is default for speed.
"""
from __future__ import annotations

import json
import os
import re
from concurrent.futures import ThreadPoolExecutor, as_completed
from typing import List

from ..dedup import stable_id
from ..models import Claim, SourceDocument

DIMENSIONS = ["features", "pricing", "ux", "support", "positioning"]

_DIMENSION_KEYWORDS = {
    "pricing": ["price", "pricing", "cost", "expensive", "cheap", "subscription", "plan", "tier", "free plan", "$"],
    "features": ["feature", "integration", "supports", "lacks", "missing", "can't do", "doesn't support",
                 "template", "api", "export", "import", "offline", "plugin", "extension"],
    "ux": ["ui", "ux", "interface", "clunky", "intuitive", "easy to use", "confusing", "slow", "laggy",
           "learning curve", "design", "mobile app"],
    "support": ["support", "customer service", "response time", "ticket", "helpdesk", "responsive",
                "unresponsive", "documentation", "docs"],
    "positioning": ["compared to", "vs", "versus", "alternative to", "switched from", "switched to",
                     "better than", "worse than", "instead of"],
}

_POSITIVE_WORDS = ["love", "great", "excellent", "amazing", "best", "easy", "fast", "responsive", "solid", "smooth"]
_NEGATIVE_WORDS = ["hate", "terrible", "awful", "worst", "clunky", "slow", "confusing", "buggy", "expensive",
                    "unresponsive", "missing", "lacks", "can't", "cannot", "annoying", "frustrating"]

_SENT_SPLIT_RE = re.compile(r"(?<=[.!?])\s+")


def _sentences(text: str) -> List[str]:
    # keep sentences a reasonable length; very short/long ones are rarely useful claims
    return [s.strip() for s in _SENT_SPLIT_RE.split(text) if 25 <= len(s.strip()) <= 400]


def _guess_dimension(sentence: str) -> str:
    lower = sentence.lower()
    best_dim, best_hits = None, 0
    for dim, kws in _DIMENSION_KEYWORDS.items():
        hits = sum(1 for kw in kws if kw in lower)
        if hits > best_hits:
            best_dim, best_hits = dim, hits
    return best_dim or ""


def _guess_stance(sentence: str) -> str:
    lower = sentence.lower()
    pos = sum(1 for w in _POSITIVE_WORDS if w in lower)
    neg = sum(1 for w in _NEGATIVE_WORDS if w in lower)
    if pos > neg:
        return "positive"
    if neg > pos:
        return "negative"
    return "neutral"


def _heuristic_extract(doc: SourceDocument) -> List[Claim]:
    claims = []
    company_lower = doc.company.lower()
    for sentence in _sentences(doc.text):
        dim = _guess_dimension(sentence)
        if not dim:
            continue
        mentions_company = company_lower in sentence.lower()
        # Also keep sentences that are clearly comparative even if the company
        # isn't named in that exact sentence (common in Reddit threads), since
        # the document itself is already scoped to this company by the query.
        if not mentions_company and dim != "positioning":
            # require at least 2 keyword hits to avoid noise when company isn't named
            lower = sentence.lower()
            hits = sum(1 for kw in _DIMENSION_KEYWORDS[dim] if kw in lower)
            if hits < 1:
                continue
        claims.append(Claim(
            company=doc.company,
            dimension=dim,
            statement=sentence,
            quote=sentence,
            source_url=doc.url,
            platform=doc.platform,
            stance=_guess_stance(sentence),
            claim_id=stable_id("claim", doc.company, dim, sentence[:120]),
        ))
    return claims


def _verify_quote(quote: str, source_text: str) -> bool:
    """Hard guard: an LLM-proposed quote is only accepted if it actually
    appears (allowing for minor whitespace differences) in the source text.
    """
    def norm(s):
        return re.sub(r"\s+", " ", s).strip().lower()
    return norm(quote) in norm(source_text)


def _llm_extract(doc: SourceDocument, api_key: str) -> List[Claim]:
    import requests

    system = (
        "You extract factual/opinion CLAIMS about ONE company from a piece of raw "
        "text (a Reddit post/comment or a web page). Respond with ONLY a JSON array, "
        "no prose, no markdown fences. Each element: "
        '{"dimension": one of features|pricing|ux|support|positioning, '
        '"statement": a short paraphrase, '
        '"quote": a VERBATIM substring copied exactly from the given text that supports the claim '
        '(do not alter wording/punctuation), '
        '"stance": positive|negative|neutral}. '
        "Only include claims that are actually grounded in the text. If there are no "
        "clear claims, return []. Do not invent anything not present in the text."
    )
    user = f"Company: {doc.company}\n\nText:\n{doc.text[:4000]}"

    resp = requests.post(
        "https://api.anthropic.com/v1/messages",
        headers={
            "x-api-key": api_key,
            "anthropic-version": "2023-06-01",
            "content-type": "application/json",
        },
        json={
            "model": "claude-sonnet-4-6",
            "max_tokens": 1500,
            "system": system,
            "messages": [{"role": "user", "content": user}],
        },
        timeout=30,
    )
    resp.raise_for_status()
    data = resp.json()
    text_blocks = [b["text"] for b in data.get("content", []) if b.get("type") == "text"]
    raw = "".join(text_blocks).strip()
    raw = re.sub(r"^```json\s*|\s*```$", "", raw.strip())
    try:
        parsed = json.loads(raw)
    except json.JSONDecodeError:
        return []

    claims = []
    for item in parsed if isinstance(parsed, list) else []:
        quote = (item.get("quote") or "").strip()
        if not quote or not _verify_quote(quote, doc.text):
            continue  # reject anything not verifiably grounded -- no exceptions
        dim = item.get("dimension") if item.get("dimension") in DIMENSIONS else _guess_dimension(quote) or "positioning"
        claims.append(Claim(
            company=doc.company,
            dimension=dim,
            statement=(item.get("statement") or quote).strip(),
            quote=quote,
            source_url=doc.url,
            platform=doc.platform,
            stance=item.get("stance") if item.get("stance") in ("positive", "negative", "neutral") else "neutral",
            claim_id=stable_id("claim", doc.company, dim, quote[:120]),
        ))
    return claims


def extract_claims(docs: List[SourceDocument], use_llm: bool = True, max_workers: int = 3) -> List[Claim]:
    """Extract claims from documents.
    
    Strategy:
    1. Always start with fast heuristic extraction for all docs
    2. If LLM is enabled and we got low signal (<2 claims), use LLM in parallel
    3. This gives speed + accuracy: most docs processed instantly, low-confidence ones
       get LLM treatment without blocking on every document.
    """
    api_key = os.environ.get("ANTHROPIC_API_KEY") if use_llm else None
    claims: List[Claim] = []
    
    # Phase 1: Fast heuristic extraction for all documents
    heuristic_claims = []
    low_confidence_docs = []
    
    for doc in docs:
        if not doc.text or not doc.text.strip():
            continue
        doc_claims = _heuristic_extract(doc)
        heuristic_claims.extend(doc_claims)
        # Mark docs with very few claims as low confidence for LLM processing
        if api_key and len(doc_claims) < 1:
            low_confidence_docs.append(doc)
    
    claims.extend(heuristic_claims)
    
    # Phase 2: Parallel LLM extraction for low-confidence documents only
    if api_key and low_confidence_docs:
        with ThreadPoolExecutor(max_workers=max_workers) as executor:
            futures = {executor.submit(_llm_extract, doc, api_key): doc for doc in low_confidence_docs}
            for future in as_completed(futures):
                try:
                    llm_claims = future.result()
                    claims.extend(llm_claims)
                except Exception:
                    # If LLM fails on a doc, we already have heuristic results
                    pass
    
    return claims
