"""Tests for the new structured report views added for the redesigned
web UI: feature matrix, per-competitor breakdown, and the opportunity
checklist. These are reshaping/derivation logic over claims that are
already grounded elsewhere -- these tests check the reshaping is correct,
not re-testing grounding itself.
"""
from src.models import Claim
from src.analysis.feature_matrix import build_feature_matrix
from src.analysis.comparison import group_claims, build_comparison, build_competitor_breakdown, build_opportunity_checklist


def _sample_claims():
    return [
        Claim(company="Notion", dimension="features", statement="Notion supports rich database views.",
              quote="Notion supports rich database views.", source_url="https://a.com", platform="web_search", stance="positive"),
        Claim(company="Coda", dimension="features", statement="Coda has powerful database views too.",
              quote="Coda has powerful database views too.", source_url="https://b.com", platform="web_search", stance="positive"),
        Claim(company="Coda", dimension="support", statement="Coda's support response times are slow.",
              quote="Coda's support response times are slow.", source_url="https://c.com", platform="reddit", stance="negative"),
        Claim(company="Notion", dimension="pricing", statement="Notion has a generous free tier.",
              quote="Notion has a generous free tier.", source_url="https://d.com", platform="web_search", stance="positive"),
    ]


def test_feature_matrix_groups_similar_topics_across_companies():
    claims = _sample_claims()
    matrix = build_feature_matrix(["Notion", "Coda"], claims, similarity_threshold=0.15)
    assert len(matrix["topics"]) >= 1
    # the two "database views" claims should land in the same topic (similar wording)
    db_topic = next(t for t in matrix["topics"] if "database" in t["label"].lower())
    assert db_topic["cells"]["Notion"] == "yes"
    assert db_topic["cells"]["Coda"] == "yes"


def test_feature_matrix_marks_unknown_when_company_has_no_claim_in_topic():
    claims = _sample_claims()
    matrix = build_feature_matrix(["Notion", "Coda"], claims)
    # pricing claim only exists for Notion -- if it clusters as its own topic,
    # Coda should show "unknown", never a false "no"
    pricing_topics = [t for t in matrix["topics"] if "free tier" in t["label"].lower()]
    if pricing_topics:
        assert pricing_topics[0]["cells"]["Coda"] == "unknown"


def test_competitor_breakdown_separates_strengths_and_weaknesses():
    claims = _sample_claims()
    grouped = group_claims(claims)
    comparison = build_comparison("Notion", ["Coda"], grouped)
    breakdown = build_competitor_breakdown("Notion", ["Coda"], grouped, comparison)

    assert "Coda" in breakdown
    assert len(breakdown["Coda"]["strengths"]) == 1
    assert breakdown["Coda"]["strengths"][0]["statement"] == "Coda has powerful database views too."
    assert len(breakdown["Coda"]["weaknesses"]) == 1
    assert breakdown["Coda"]["weaknesses"][0]["statement"] == "Coda's support response times are slow."


def test_competitor_breakdown_gaps_are_filtered_per_competitor():
    claims = _sample_claims()
    grouped = group_claims(claims)
    comparison = build_comparison("Notion", ["Coda"], grouped)
    breakdown = build_competitor_breakdown("Notion", ["Coda"], grouped, comparison)

    # Notion has a pricing claim, Coda doesn't -> that's an "our_advantages" entry for Coda
    assert any(g["dimension"] == "pricing" for g in breakdown["Coda"]["our_advantages"])
    # Coda has a support claim, Notion doesn't -> that's a "gap" entry for Coda
    assert any(g["dimension"] == "support" for g in breakdown["Coda"]["gaps"])


def test_opportunity_checklist_reframes_weaknesses_and_gaps():
    claims = _sample_claims()
    grouped = group_claims(claims)
    comparison = build_comparison("Notion", ["Coda"], grouped)
    checklist = build_opportunity_checklist("Notion", ["Coda"], grouped, comparison)

    assert len(checklist["exploit_weaknesses"]) == 1
    assert "Coda's weakness" in checklist["exploit_weaknesses"][0]["text"]
    assert any(g["dimension"] == "support" for g in checklist["feature_gaps"])
