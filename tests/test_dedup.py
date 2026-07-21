"""Required test 2: deduplication of the same claim/complaint appearing
across multiple sources (and document-level dedup within one platform).
"""
from src.dedup import dedup_documents, similarity
from src.models import Claim, SourceDocument
from src.analysis.comparison import group_claims
from src.intake import validate_and_dedup


def test_document_level_dedup_same_platform_same_text():
    docs = [
        SourceDocument(company="Notion", platform="reddit", url="https://reddit.com/1",
                        title="t1", text="Notion pricing is too expensive for small teams.", doc_id="a"),
        SourceDocument(company="Notion", platform="reddit", url="https://reddit.com/2",
                        title="t2", text="Notion pricing is too expensive for small teams.", doc_id="b"),
        SourceDocument(company="Notion", platform="web_search", url="https://review.com/1",
                        title="t3", text="Notion pricing is too expensive for small teams.", doc_id="c"),
    ]
    deduped = dedup_documents(docs)
    # the two reddit near-duplicates collapse; the web_search one is kept because
    # the same wording on a different platform is corroborating evidence, not noise
    assert len(deduped) == 2
    platforms = {d.platform for d in deduped}
    assert platforms == {"reddit", "web_search"}


def test_document_level_dedup_exact_doc_id_match():
    docs = [
        SourceDocument(company="Notion", platform="reddit", url="u1", title="t", text="x", doc_id="same-id"),
        SourceDocument(company="Notion", platform="reddit", url="u2", title="t2", text="y", doc_id="same-id"),
    ]
    deduped = dedup_documents(docs)
    assert len(deduped) == 1


def test_claim_level_dedup_across_platforms_merges_into_one_cluster():
    """The same complaint, worded slightly differently, on Reddit vs a review site
    should merge into a single representative claim per (company, dimension, stance)
    with the other occurrences kept as duplicate_evidence -- not reported twice.
    """
    claims = [
        Claim(company="Notion", dimension="pricing",
              statement="Notion's per-seat pricing gets expensive fast for growing teams.",
              quote="per-seat pricing gets expensive fast for growing teams",
              source_url="https://reddit.com/x", platform="reddit", stance="negative"),
        Claim(company="Notion", dimension="pricing",
              statement="Notion pricing gets expensive quickly as your team grows per seat.",
              quote="pricing gets expensive quickly as your team grows per seat",
              source_url="https://review.com/x", platform="web_search", stance="negative"),
    ]
    grouped = group_claims(claims)
    pricing_claims = grouped["Notion"]["pricing"]
    assert len(pricing_claims) == 1
    assert len(pricing_claims[0].duplicate_evidence) == 1


def test_intake_rejects_exact_and_near_duplicate_competitors():
    result = validate_and_dedup(
        target_name="Notion",
        target_description="workspace",
        seed_competitors=[
            {"name": "Obsidian", "domain": "obsidian.md", "description": "notes"},
            {"name": "Obsidian", "domain": "obsidian.md", "description": "exact dup"},
            {"name": "Notion Inc.", "domain": "", "description": "same as target, different suffix"},
        ],
    )
    accepted = [c for c in result if not c.is_target and not c.skipped_reason]
    rejected = [c for c in result if c.skipped_reason]
    assert [c.name for c in accepted] == ["Obsidian"]
    assert len(rejected) == 2
