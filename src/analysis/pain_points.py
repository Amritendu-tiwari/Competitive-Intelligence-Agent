"""Step 4: Pain Point & Domain Gap Extraction.

Mines the SAME grounded claim pool used for comparison, but this time
ignores company boundaries: we cluster all NEGATIVE-stance claims (i.e.
complaints/unmet needs) across every company, so a complaint that shows
up about both the target and two competitors becomes one cluster tagged
with all three companies -- which is what makes it "domain-wide" rather
than company-specific.

is_domain_wide = True when a cluster's complaints are tied to >= 2
distinct companies (the same unmet need keeps coming up regardless of
which product people use -- e.g. "no good offline mode" across several
note-taking apps). A cluster tied to a single company is a
company-specific weakness, not a domain gap.
"""
from __future__ import annotations

from collections import defaultdict
from typing import Dict, List

from ..dedup import stable_id
from ..models import Claim, PainPoint
from .clustering import cluster_texts


def extract_pain_points(claims: List[Claim], min_cluster_size: int = 1,
                          similarity_threshold: float = 0.3) -> List[PainPoint]:
    negative_claims = [c for c in claims if c.stance == "negative"]
    if not negative_claims:
        return []

    texts = [c.statement for c in negative_claims]
    labels = cluster_texts(texts, threshold=similarity_threshold)

    clusters: Dict[int, List[Claim]] = defaultdict(list)
    for claim, label in zip(negative_claims, labels):
        clusters[label].append(claim)

    pain_points: List[PainPoint] = []
    for label, members in clusters.items():
        if len(members) < min_cluster_size:
            continue
        companies = sorted(set(m.company for m in members))
        # pick the shortest statement as a readable cluster summary
        summary = min((m.statement for m in members), key=len)
        pp = PainPoint(
            cluster_id=stable_id("pain", str(label), summary[:80]),
            summary=summary,
            companies=companies,
            is_domain_wide=len(companies) >= 2,
            quotes=[{"quote": m.quote, "source_url": m.source_url,
                     "platform": m.platform, "company": m.company} for m in members],
        )
        pain_points.append(pp)

    # domain-wide, most-evidenced pain points first
    pain_points.sort(key=lambda p: (not p.is_domain_wide, -len(p.quotes)))
    return pain_points
