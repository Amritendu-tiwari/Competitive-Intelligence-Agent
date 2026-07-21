"""Builds a fixed feature-comparison matrix (topic x company -> status)
from the claims already collected -- the "Feature Comparison Matrix"
view in the web UI.

This is genuinely new analysis, not just re-formatting: the rest of the
pipeline organizes claims as (company, dimension) -> [claims], which is
naturally *per-company*. A matrix view needs the opposite axis -- a fixed
set of feature *topics* shared across companies, with each company scored
against each topic. Since this tool works across arbitrary company
domains (not just one hardcoded feature list), the topics themselves are
discovered from the data: claims in the "features" and "ux" dimensions
are clustered ACROSS all companies together (ignoring company boundaries,
same clustering approach as pain_points.py), and the resulting clusters
become the matrix rows.

Status per (topic, company) cell:
  - "yes"     : company has a positive or neutral claim in this topic
  - "limited" : company's only claim(s) in this topic are hedged/mixed
                (heuristic: neutral claim alongside a negative one, or
                explicit hedge words in the statement)
  - "no"      : company has a negative claim indicating absence/weakness
  - "unknown" : no claim at all for this company in this topic (rendered
                as a dash, not a hard "no" -- absence of discussion isn't
                evidence of absence of the feature)
"""
from __future__ import annotations

from collections import defaultdict
from typing import Dict, List

from ..dedup import stable_id
from ..models import Claim
from .clustering import cluster_texts

_HEDGE_WORDS = ("limited", "basic", "only some", "partial", "lacks full", "somewhat")


def _cell_status(claims_for_cell: List[Claim]) -> str:
    if not claims_for_cell:
        return "unknown"
    stances = [c.stance for c in claims_for_cell]
    texts = " ".join(c.statement.lower() for c in claims_for_cell)
    has_hedge = any(w in texts for w in _HEDGE_WORDS)
    if "negative" in stances and ("positive" in stances or has_hedge):
        return "limited"
    if "negative" in stances:
        return "no"
    if "positive" in stances:
        return "yes"
    if has_hedge:
        return "limited"
    return "yes" if "neutral" in stances else "unknown"


def build_feature_matrix(companies: List[str], claims: List[Claim],
                          max_topics: int = 6, similarity_threshold: float = 0.32) -> dict:
    """Returns {"topics": [{"label": str, "cells": {company: status}}]}"""
    relevant = [c for c in claims if c.dimension in ("features", "ux")]
    if not relevant:
        return {"topics": []}

    texts = [c.statement for c in relevant]
    labels = cluster_texts(texts, threshold=similarity_threshold)

    clusters: Dict[int, List[Claim]] = defaultdict(list)
    for claim, label in zip(relevant, labels):
        clusters[label].append(claim)

    # rank topics by how many distinct companies discuss them (broadest
    # comparison value first), tiebreak by total claim volume
    ranked = sorted(
        clusters.items(),
        key=lambda kv: (len({c.company for c in kv[1]}), len(kv[1])),
        reverse=True,
    )

    topics = []
    for _, members in ranked[:max_topics]:
        label = min((m.statement for m in members), key=len)
        if len(label) > 70:
            label = label[:67] + "..."
        by_company: Dict[str, List[Claim]] = defaultdict(list)
        for m in members:
            by_company[m.company].append(m)
        cells = {company: _cell_status(by_company.get(company, [])) for company in companies}
        topics.append({
            "topic_id": stable_id("feature_topic", label),
            "label": label,
            "cells": cells,
        })

    return {"topics": topics}
