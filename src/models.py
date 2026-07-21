"""Core data structures shared across the pipeline.

Everything here is a plain dataclass so it serializes trivially to JSON
for evidence.json and is easy to unit test.
"""
from __future__ import annotations

from dataclasses import dataclass, field, asdict
from typing import Optional


@dataclass
class Competitor:
    name: str
    domain: Optional[str] = None
    description: str = ""
    is_target: bool = False
    skipped_reason: Optional[str] = None  # set if flagged as duplicate/invalid

    def key(self) -> str:
        """Normalized identity used for de-duplication."""
        return self.name.strip().lower()


@dataclass
class SourceDocument:
    """One piece of raw text collected about one company from one platform."""
    company: str
    platform: str          # e.g. "reddit", "web_search", "wikipedia"
    url: str
    title: str
    text: str
    date: Optional[str] = None      # ISO date if the source exposes one
    doc_id: str = ""                 # stable id for dedup (e.g. reddit post id or url hash)

    def to_dict(self):
        return asdict(self)


@dataclass
class SkippedSource:
    company: str
    platform: str
    reason: str          # "unreachable" | "blocked" | "empty" | "rate_limited"
    detail: str = ""


@dataclass
class Claim:
    """An extracted, grounded statement about a company along one dimension."""
    company: str
    dimension: str        # features | pricing | ux | support | positioning
    statement: str        # Claude's/heuristic's paraphrase of the claim
    quote: str             # verbatim supporting snippet from the source text
    source_url: str
    platform: str
    stance: str = "neutral"  # positive | negative | neutral
    claim_id: str = ""
    duplicate_evidence: list = field(default_factory=list)  # other (platform, url, quote) saying the same thing

    def to_dict(self):
        return asdict(self)


@dataclass
class PainPoint:
    """A recurring complaint / unmet need, possibly shared across companies."""
    cluster_id: str
    summary: str
    companies: list = field(default_factory=list)   # companies this shows up for
    is_domain_wide: bool = False
    quotes: list = field(default_factory=list)       # list of {quote, source_url, platform, company}

    def to_dict(self):
        return asdict(self)
