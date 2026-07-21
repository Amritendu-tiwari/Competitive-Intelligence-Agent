"""Fallback claim generation using Claude's own knowledge, for when BOTH
live sources (Reddit + web search) are completely unreachable -- e.g. a
network that blocks outbound access to reddit.com / duckduckgo.com.

IMPORTANT HONESTY NOTE: this fallback produces claims that are NOT backed
by a live quote from a real document -- they come from the model's
training knowledge instead. That is fundamentally different from every
other claim this pipeline produces (which are hard-verified against
source text -- see analysis/claim_extraction.py). To avoid silently
passing off unverified claims as grounded evidence, every claim this
module produces is tagged platform="model_knowledge" and carries no
source_url, so it is visually and structurally distinguishable everywhere
downstream (the brief, the UI, evidence.json). This module only ever
activates when there is nothing else to show -- it is a last resort, not
a silent substitute for real evidence.

Requires ANTHROPIC_API_KEY. If that's not set, or the API call itself
fails (e.g. api.anthropic.com is also blocked on this network), this
returns an empty list and the pipeline proceeds with genuinely no data,
same as before -- it never raises and never fabricates a workaround.
"""
from __future__ import annotations

import json
import os
import re
from typing import List

import requests

from ..dedup import stable_id
from ..models import Claim
from .claim_extraction import DIMENSIONS

MODEL_KNOWLEDGE_PLATFORM = "model_knowledge"


def _call_claude(system: str, user: str, api_key: str, max_tokens: int = 2000) -> str:
    resp = requests.post(
        "https://api.anthropic.com/v1/messages",
        headers={"x-api-key": api_key, "anthropic-version": "2023-06-01", "content-type": "application/json"},
        json={"model": "claude-sonnet-4-6", "max_tokens": max_tokens,
              "system": system, "messages": [{"role": "user", "content": user}]},
        timeout=30,
    )
    resp.raise_for_status()
    data = resp.json()
    return "".join(b["text"] for b in data.get("content", []) if b.get("type") == "text").strip()


def generate_fallback_claims(target_name: str, target_description: str,
                              competitor_names: List[str]) -> List[Claim]:
    """Returns [] if no API key is set or the call fails for any reason --
    never raises, never fabricates a substitute for a failed call.
    """
    api_key = os.environ.get("ANTHROPIC_API_KEY")
    if not api_key:
        return []

    companies = [target_name] + competitor_names
    system = (
        "You are helping build a competitive analysis. Live web/forum sources were "
        "unreachable, so you must rely on your own general knowledge instead. For each "
        "company listed, produce claims about it across these dimensions: "
        f"{', '.join(DIMENSIONS)}. Respond with ONLY a JSON array, no prose, no markdown "
        'fences. Each element: {"company": "...", "dimension": "...", "statement": "...", '
        '"stance": "positive|negative|neutral"}. Be specific and only state things you are '
        "reasonably confident are true as of your training knowledge -- if you are not "
        "confident about a company, produce fewer or no claims for it rather than "
        "guessing. Do not fabricate specific numbers (prices, user counts) you are not sure of."
    )
    user = (
        f"Target company: {target_name}\nDescription: {target_description}\n"
        f"Competitors: {', '.join(competitor_names) if competitor_names else '(none)'}\n\n"
        "Produce claims for all of these companies."
    )

    try:
        text = _call_claude(system, user, api_key, max_tokens=2500)
    except Exception:
        return []

    text = re.sub(r"^```json\s*|\s*```$", "", text.strip())
    try:
        parsed = json.loads(text)
    except json.JSONDecodeError:
        return []
    if not isinstance(parsed, list):
        return []

    claims = []
    for item in parsed:
        company = (item.get("company") or "").strip()
        statement = (item.get("statement") or "").strip()
        dimension = item.get("dimension") if item.get("dimension") in DIMENSIONS else "positioning"
        stance = item.get("stance") if item.get("stance") in ("positive", "negative", "neutral") else "neutral"
        if not company or not statement or company not in companies:
            continue
        claims.append(Claim(
            company=company,
            dimension=dimension,
            statement=statement,
            quote=statement,  # no live document to quote -- statement stands in, but platform tag below makes that explicit
            source_url="",
            platform=MODEL_KNOWLEDGE_PLATFORM,
            stance=stance,
            claim_id=stable_id("model_knowledge", company, dimension, statement[:80]),
        ))
    return claims
