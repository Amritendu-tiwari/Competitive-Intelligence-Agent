"""Core pipeline logic, factored out of run.py so both the CLI (run.py)
and the web UI (app.py) call the exact same code path.
"""
from __future__ import annotations

import os
from typing import Callable, Optional

from .cache import Cache
from .dedup import dedup_documents
from .discovery import discover_competitors
from .intake import validate_and_dedup, summarize_intake
from .sources import RedditSource, WebSearchSource
from .analysis import (
    extract_claims, group_claims, build_comparison, extract_pain_points,
    generate_fallback_claims, build_competitor_breakdown, build_opportunity_checklist,
    build_feature_matrix,
)
from .report import generate_brief_md, generate_evidence_json

Logger = Optional[Callable[[str], None]]


def run_pipeline_from_payload(
    payload: dict,
    cache_dir: str = "cache",
    use_cache: bool = True,
    auto_discover: bool = True,
    max_discovered_competitors: int = 5,
    log: Logger = None,
) -> dict:
    """Runs the full pipeline given an in-memory payload (no file I/O for
    input). Returns a dict with everything a caller might want:
    {
      "target": {...}, "competitors_summary": str,
      "brief_md": str, "evidence": {...},
      "skips": [...], "discovered": bool,
    }

    `payload["competitors"]` may be omitted or empty -- in that case, if
    `auto_discover` is True, competitors are found automatically via
    src/discovery.py using only the target company's name/description.
    """
    def _log(msg: str):
        if log:
            log(msg)

    target_info = payload["target"]
    seed_competitors = payload.get("competitors") or []
    discovered = False

    if not seed_competitors and auto_discover:
        _log(f"No competitors supplied -- searching the web for {target_info['name']}'s competitors...")
        seed_competitors = discover_competitors(
            company_name=target_info["name"],
            description=target_info.get("description", ""),
            max_competitors=max_discovered_competitors,
        )
        discovered = True
        if seed_competitors:
            _log(f"Discovered {len(seed_competitors)} candidate competitor(s): "
                 + ", ".join(c["name"] for c in seed_competitors))
        else:
            _log("No competitors could be discovered from public search -- continuing with none.")

    # --- Step 1: Competitor Intake ---
    _log("Step 1: Competitor Intake")
    competitors = validate_and_dedup(
        target_name=target_info["name"],
        target_description=target_info.get("description", ""),
        seed_competitors=seed_competitors,
        target_domain=target_info.get("domain"),
    )
    _log(summarize_intake(competitors))

    target = next(c for c in competitors if c.is_target)
    accepted_competitors = [c for c in competitors if not c.is_target and not c.skipped_reason]
    all_companies = [target] + accepted_competitors

    # --- Step 2: Multi-Platform Data Ingestion ---
    _log("Step 2: Multi-Platform Data Ingestion")
    cache = Cache(cache_dir=cache_dir) if use_cache else None
    sources = [RedditSource(cache=cache), WebSearchSource(cache=cache)]

    all_docs = []
    all_skips = []
    for company in all_companies:
        for source in sources:
            docs, skips = source.fetch(company.name, context_terms=[c.name for c in accepted_competitors])
            all_docs.extend(docs)
            all_skips.extend(skips)
            status = f"{len(docs)} doc(s)" if docs else "0 docs"
            _log(f"  [{source.name}] {company.name}: {status}"
                 + (f" | skipped: {[s.reason for s in skips]}" if skips else ""))

    all_docs = dedup_documents(all_docs)
    _log(f"  Total documents after dedup: {len(all_docs)}")

    used_fallback = False
    if len(all_docs) == 0:
        _log("  Live sources returned nothing (network issue or all sources blocked) -- "
             "trying Claude's general knowledge as a fallback so this isn't a blank report.")
        fallback_claims = generate_fallback_claims(
            target_name=target.name,
            target_description=target.description,
            competitor_names=[c.name for c in accepted_competitors],
        )
        if fallback_claims:
            used_fallback = True
            _log(f"  Fallback produced {len(fallback_claims)} claim(s) from model knowledge "
                 "(clearly marked as such, not live citations -- set ANTHROPIC_API_KEY to enable this).")
        else:
            _log("  Fallback unavailable (no ANTHROPIC_API_KEY set, or that call also failed) -- "
                 "continuing with no data, same as before.")

    # --- Claim extraction (feeds both Step 3 and Step 4) ---
    _log("Extracting grounded claims")
    claims = extract_claims(all_docs)
    if used_fallback:
        claims = claims + fallback_claims
    _log(f"  Extracted {len(claims)} claim(s)" + (" (includes model-knowledge fallback claims)" if used_fallback else ""))

    # --- Step 3: Comparative Analysis ---
    _log("Step 3: Comparative Analysis")
    grouped = group_claims(claims)
    comparison = build_comparison(target.name, [c.name for c in accepted_competitors], grouped)

    # --- Step 4: Pain Point & Domain Gap Extraction ---
    _log("Step 4: Pain Point & Domain Gap Extraction")
    pain_points = extract_pain_points(claims)
    domain_wide_n = sum(1 for p in pain_points if p.is_domain_wide)
    _log(f"  Found {len(pain_points)} pain point cluster(s), {domain_wide_n} domain-wide")

    # --- Structured views for the web UI (reshaping data already computed above) ---
    competitor_names = [c.name for c in accepted_competitors]
    competitors_table = [
        {"name": target.name, "domain": target.domain, "description": target.description, "role": "target"}
    ] + [
        {"name": c.name, "domain": c.domain, "description": c.description, "role": "competitor"}
        for c in accepted_competitors
    ]
    feature_matrix = build_feature_matrix([target.name] + competitor_names, claims)
    competitor_breakdown = build_competitor_breakdown(target.name, competitor_names, grouped, comparison)
    opportunity_checklist = build_opportunity_checklist(target.name, competitor_names, grouped, comparison)

    # --- Step 5: Structured Report Generation ---
    _log("Step 5: Structured Report Generation")
    brief_md = generate_brief_md(target, competitors, comparison, pain_points, all_skips, used_fallback=used_fallback)
    evidence = generate_evidence_json(comparison, pain_points)

    return {
        "target": {"name": target.name, "domain": target.domain, "description": target.description},
        "competitors_summary": summarize_intake(competitors),
        "accepted_competitors": competitor_names,
        "competitors_table": competitors_table,
        "feature_matrix": feature_matrix,
        "competitor_breakdown": competitor_breakdown,
        "opportunity_checklist": opportunity_checklist,
        "pain_points_view": [
            {"cluster_id": p.cluster_id, "summary": p.summary, "companies": p.companies,
             "is_domain_wide": p.is_domain_wide, "quotes": p.quotes}
            for p in pain_points
        ],
        "discovered": discovered,
        "used_fallback": used_fallback,
        "brief_md": brief_md,
        "evidence": evidence,
        "skip_count": len(all_skips),
        "claim_count": len(claims),
        "pain_point_count": len(pain_points),
    }


def write_outputs(result: dict, output_dir: str) -> dict:
    import json
    os.makedirs(output_dir, exist_ok=True)
    brief_path = os.path.join(output_dir, "competitive_brief.md")
    evidence_path = os.path.join(output_dir, "evidence.json")
    with open(brief_path, "w", encoding="utf-8") as f:
        f.write(result["brief_md"])
    with open(evidence_path, "w", encoding="utf-8") as f:
        json.dump(result["evidence"], f, indent=2)
    return {"brief_path": brief_path, "evidence_path": evidence_path}
