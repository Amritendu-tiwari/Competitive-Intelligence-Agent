"""Tests for the model-knowledge fallback (src/analysis/llm_fallback.py)
and its wiring into the pipeline: it must never crash, must never silently
pass off model-knowledge claims as live-sourced, and must only engage when
live ingestion returned nothing at all.
"""
import os

from src.analysis.llm_fallback import generate_fallback_claims, MODEL_KNOWLEDGE_PLATFORM
from src.report.generate import generate_brief_md
from src.models import Claim


def test_fallback_returns_empty_list_without_api_key(monkeypatch):
    monkeypatch.delenv("ANTHROPIC_API_KEY", raising=False)
    claims = generate_fallback_claims("Notion", "workspace app", ["Obsidian", "Coda"])
    assert claims == []


def test_fallback_never_raises_on_api_failure(monkeypatch):
    monkeypatch.setenv("ANTHROPIC_API_KEY", "fake-key-that-will-fail")
    # no network mocking -- this will genuinely fail to authenticate, which is the point:
    # it must degrade to [] rather than raising
    claims = generate_fallback_claims("Notion", "workspace app", ["Obsidian"])
    assert claims == []


def test_fallback_claims_are_tagged_distinctly(monkeypatch):
    """Even if the LLM call succeeded, every resulting claim must carry the
    model_knowledge platform tag and no source_url -- so it's structurally
    impossible to confuse with a real, grounded claim downstream.
    """
    import src.analysis.llm_fallback as fallback_module

    def fake_call_claude(system, user, api_key, max_tokens=2000):
        import json
        return json.dumps([
            {"company": "Notion", "dimension": "pricing", "statement": "Notion has a generous free tier.",
             "stance": "positive"},
            {"company": "Obsidian", "dimension": "pricing", "statement": "Obsidian core app is free.",
             "stance": "positive"},
        ])

    monkeypatch.setattr(fallback_module, "_call_claude", fake_call_claude)
    monkeypatch.setenv("ANTHROPIC_API_KEY", "fake-key")

    claims = generate_fallback_claims("Notion", "workspace app", ["Obsidian"])
    assert len(claims) == 2
    for c in claims:
        assert c.platform == MODEL_KNOWLEDGE_PLATFORM
        assert c.source_url == ""


def test_brief_shows_calm_notice_and_no_scary_appendix_when_fallback_used():
    """When used_fallback=True, the brief must show the calm explanatory
    note and must NOT show the raw 'Ingestion Skips' appendix (which reads
    like an error dump) -- that's the whole point of the fallback UX.
    """
    from src.models import Competitor
    target = Competitor(name="Notion", domain="notion.so", description="workspace", is_target=True)
    comparison = {"matrix": {"pricing": {"Notion": []}}, "target_gaps": [], "competitor_gaps": []}

    brief = generate_brief_md(
        target=target, competitors=[target], comparison=comparison,
        pain_points=[], skips=[], used_fallback=True,
    )
    assert "Claude's general knowledge" in brief
    assert "Appendix: Ingestion Skips" not in brief


def test_brief_shows_ingestion_skips_appendix_when_fallback_not_used():
    """The normal (non-fallback) path must still show the transparent skip
    appendix -- we only suppress it specifically when the fallback explains
    the situation instead.
    """
    from src.models import Competitor, SkippedSource
    target = Competitor(name="Notion", domain="notion.so", description="workspace", is_target=True)
    comparison = {"matrix": {"pricing": {"Notion": []}}, "target_gaps": [], "competitor_gaps": []}
    skips = [SkippedSource(company="Notion", platform="reddit", reason="blocked", detail="HTTP 403")]

    brief = generate_brief_md(
        target=target, competitors=[target], comparison=comparison,
        pain_points=[], skips=skips, used_fallback=False,
    )
    assert "Appendix: Ingestion Skips" in brief
