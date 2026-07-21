"""Step 3: Comparative Analysis.

Takes the flat list of grounded Claims (already tagged with company +
dimension + stance) and builds:
  - a per-company, per-dimension summary (what's said, keeping BOTH
    positive and negative claims -- conflicting opinions are preserved,
    never resolved into a single verdict)
  - explicit gap lists: dimensions where a competitor has notable claims
    (positive coverage / features mentioned) that the target has no
    claims for at all, and vice versa

"Gap" here is defined at the dimension+keyword level: if competitor X has
several distinct claims in a dimension (e.g. "features") and the target
company has zero claims in that dimension, that's surfaced as a gap. This
is necessarily a proxy for "things they do that we don't" since we only
have what's discussed publicly -- documented as a limitation in the README.
"""
from __future__ import annotations

from collections import defaultdict
from typing import Dict, List

from ..dedup import stable_id
from ..models import Claim
from .clustering import cluster_texts

DIMENSIONS = ["features", "pricing", "ux", "support", "positioning"]


def group_claims(claims: List[Claim]) -> Dict[str, Dict[str, List[Claim]]]:
    """company -> dimension -> [claims], with near-duplicate claims (same
    company+dimension, similar wording, possibly different platforms)
    merged into clusters so the same complaint isn't listed N times.
    """
    by_company: Dict[str, Dict[str, List[Claim]]] = defaultdict(lambda: defaultdict(list))
    raw_by_bucket: Dict[tuple, List[Claim]] = defaultdict(list)
    for c in claims:
        raw_by_bucket[(c.company, c.dimension)].append(c)

    for (company, dim), bucket in raw_by_bucket.items():
        texts = [c.statement for c in bucket]
        labels = cluster_texts(texts, threshold=0.4)
        clusters: Dict[int, List[Claim]] = defaultdict(list)
        for claim, label in zip(bucket, labels):
            clusters[label].append(claim)
        # Keep one representative claim per cluster PER STANCE, so we don't
        # collapse "some love the price" and "some hate the price" into one.
        for label, members in clusters.items():
            by_stance: Dict[str, List[Claim]] = defaultdict(list)
            for m in members:
                by_stance[m.stance].append(m)
            for stance, stance_members in by_stance.items():
                rep = stance_members[0]
                rep_merged = Claim(
                    company=rep.company,
                    dimension=rep.dimension,
                    statement=rep.statement,
                    quote=rep.quote,
                    source_url=rep.source_url,
                    platform=rep.platform,
                    stance=rep.stance,
                    claim_id=stable_id("merged", company, dim, stance, rep.quote[:80]),
                    duplicate_evidence=[
                        {"quote": m.quote, "source_url": m.source_url, "platform": m.platform}
                        for m in stance_members[1:]
                    ],
                )
                by_company[company][dim].append(rep_merged)

    return by_company


def build_comparison(target_name: str, competitor_names: List[str],
                      grouped: Dict[str, Dict[str, List[Claim]]]) -> dict:
    """Returns a JSON-friendly comparison structure with claims limited to 5 per dimension.
    {
      "dimensions": {...per dim per company summary...},
      "target_gaps": [ {competitor, dimension, detail} ... ]   # competitor has it, target doesn't
      "competitor_gaps": [ {competitor, dimension, detail} ... ]  # target has it, competitor doesn't
    }
    """
    result = {"matrix": {}, "target_gaps": [], "competitor_gaps": []}

    all_companies = [target_name] + competitor_names
    for dim in DIMENSIONS:
        result["matrix"][dim] = {}
        for company in all_companies:
            company_claims = grouped.get(company, {}).get(dim, [])
            # Limit to 5 claims per dimension per company for conciseness
            result["matrix"][dim][company] = [
                {"statement": c.statement, "stance": c.stance, "quote": c.quote,
                 "source_url": c.source_url, "platform": c.platform, "claim_id": c.claim_id,
                 "duplicate_evidence": c.duplicate_evidence}
                for c in company_claims[:5]
            ]

        target_claims = grouped.get(target_name, {}).get(dim, [])
        for comp in competitor_names:
            comp_claims = grouped.get(comp, {}).get(dim, [])
            if comp_claims and not target_claims:
                result["target_gaps"].append({
                    "competitor": comp,
                    "dimension": dim,
                    "detail": f"{comp} has discussed {dim} ({len(comp_claims)} claim(s)) "
                              f"but no public discussion surfaced {target_name}'s {dim}.",
                    "example_claim_ids": [c.claim_id for c in comp_claims[:3]],
                })
            if target_claims and not comp_claims:
                result["competitor_gaps"].append({
                    "competitor": comp,
                    "dimension": dim,
                    "detail": f"{target_name} has discussed {dim} ({len(target_claims)} claim(s)) "
                              f"but no public discussion surfaced {comp}'s {dim}.",
                    "example_claim_ids": [c.claim_id for c in target_claims[:3]],
                })

    return result


def build_competitor_breakdown(target_name: str, competitor_names: List[str],
                                 grouped: Dict[str, Dict[str, List[Claim]]],
                                 comparison: dict) -> dict:
    """Per-competitor view: {competitor_name: {strengths, weaknesses, gaps, our_advantages}}

    - strengths / weaknesses: that competitor's own positive / negative
      claims across all dimensions (their side of the comparison)
    - gaps: things that competitor appears to do that the target doesn't
      (pulled from comparison["target_gaps"], filtered to this competitor)
    - our_advantages: things the target appears to do that this
      competitor doesn't (pulled from comparison["competitor_gaps"])

    Reuses data already computed by group_claims()/build_comparison() --
    this is a reshaping step, not new claim extraction.
    """
    breakdown = {}
    for comp in competitor_names:
        comp_claims = [c for dim_claims in grouped.get(comp, {}).values() for c in dim_claims]
        strengths = [c for c in comp_claims if c.stance == "positive"]
        weaknesses = [c for c in comp_claims if c.stance == "negative"]
        gaps = [g for g in comparison["target_gaps"] if g["competitor"] == comp]
        our_advantages = [g for g in comparison["competitor_gaps"] if g["competitor"] == comp]

        def _fmt(c: Claim) -> dict:
            return {"statement": c.statement, "quote": c.quote, "source_url": c.source_url,
                    "platform": c.platform, "dimension": c.dimension, "claim_id": c.claim_id}

        breakdown[comp] = {
            "strengths": [_fmt(c) for c in strengths],
            "weaknesses": [_fmt(c) for c in weaknesses],
            "gaps": gaps,
            "our_advantages": our_advantages,
        }
    return breakdown


def build_opportunity_checklist(target_name: str, competitor_names: List[str],
                                  grouped: Dict[str, Dict[str, List[Claim]]],
                                  comparison: dict) -> dict:
    """Two checklists for the "Strategic Opportunity Checklist" view:

    - exploit_weaknesses: every competitor's negative claims, reframed as
      an opportunity for the target to differentiate
    - feature_gaps: comparison["target_gaps"] reframed as checklist items
      (dimensions where a competitor has visible traction the target doesn't)

    Both are pure reformatting of data already computed upstream -- no new
    claims or gaps are invented here.
    """
    exploit_weaknesses = []
    for comp in competitor_names:
        for c in grouped.get(comp, {}).values():
            for claim in c:
                if claim.stance != "negative":
                    continue
                exploit_weaknesses.append({
                    "text": f"{comp}'s weakness: {claim.statement}",
                    "competitor": comp,
                    "dimension": claim.dimension,
                    "quote": claim.quote,
                    "source_url": claim.source_url,
                    "platform": claim.platform,
                    "claim_id": claim.claim_id,
                })

    feature_gaps = [
        {"text": f"Address gap in {g['dimension']}: {g['detail']}",
         "competitor": g["competitor"], "dimension": g["dimension"]}
        for g in comparison["target_gaps"]
    ]

    return {"exploit_weaknesses": exploit_weaknesses, "feature_gaps": feature_gaps}
