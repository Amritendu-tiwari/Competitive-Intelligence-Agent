"""Required test 3: preservation of conflicting viewpoints about the same
company (e.g. some users praise a competitor's pricing, others criticize
it) -- these must NOT be collapsed into a single resolved verdict.
"""
from src.models import Claim
from src.analysis.comparison import group_claims, build_comparison
from src.analysis.pain_points import extract_pain_points


def _claims_for_conflicting_pricing():
    return [
        Claim(company="Coda", dimension="pricing",
              statement="Coda's pricing is very reasonable for what you get.",
              quote="Coda's pricing is very reasonable for what you get.",
              source_url="https://reddit.com/a", platform="reddit", stance="positive"),
        Claim(company="Coda", dimension="pricing",
              statement="Coda is way overpriced once you need more than a couple docs.",
              quote="Coda is way overpriced once you need more than a couple docs.",
              source_url="https://review.com/b", platform="web_search", stance="negative"),
    ]


def test_grouping_keeps_both_positive_and_negative_stance_claims():
    grouped = group_claims(_claims_for_conflicting_pricing())
    pricing = grouped["Coda"]["pricing"]
    stances = sorted(c.stance for c in pricing)
    assert stances == ["negative", "positive"]  # both kept, not merged/resolved


def test_comparison_matrix_surfaces_both_sides():
    grouped = group_claims(_claims_for_conflicting_pricing())
    comparison = build_comparison("Notion", ["Coda"], grouped)
    coda_pricing = comparison["matrix"]["pricing"]["Coda"]
    stances = sorted(c["stance"] for c in coda_pricing)
    assert stances == ["negative", "positive"]
    quotes = {c["quote"] for c in coda_pricing}
    assert "Coda's pricing is very reasonable for what you get." in quotes
    assert "Coda is way overpriced once you need more than a couple docs." in quotes


def test_pain_point_extraction_only_pulls_negative_side_but_does_not_erase_positive_claim():
    claims = _claims_for_conflicting_pricing()
    pain_points = extract_pain_points(claims)
    # exactly one negative claim -> one pain point cluster, tied to Coda only
    assert len(pain_points) == 1
    assert pain_points[0].companies == ["Coda"]
    # the positive claim must still be retrievable via grouping/comparison,
    # i.e. pain-point mining doesn't delete or overwrite it elsewhere
    grouped = group_claims(claims)
    assert any(c.stance == "positive" for c in grouped["Coda"]["pricing"])
