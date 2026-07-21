"""Step 5: Structured Report Generation.

Produces:
  - competitive_brief.md : human-readable sectioned report
  - evidence.json         : every claim + pain point with its grounding
                            quote, source URL, platform, and company tags

Nothing in this module invents content -- it only formats data structures
that were already built (and grounded) upstream in intake/, sources/, and
analysis/.
"""
from __future__ import annotations

import json
from typing import List

from ..models import Competitor, PainPoint, SkippedSource


def _fmt_claim_line(c: dict) -> str:
    stance_tag = {"positive": "👍", "negative": "👎", "neutral": "•"}.get(c["stance"], "•")
    if c["platform"] == "model_knowledge":
        return f"  {stance_tag} {c['statement']} — *(from Claude's general knowledge — no live source available)*"
    return f"  {stance_tag} {c['statement']} — *\"{c['quote'][:160]}\"* [{c['platform']}]({c['source_url']})"


def generate_brief_md(
    target: Competitor,
    competitors: List[Competitor],
    comparison: dict,
    pain_points: List[PainPoint],
    skips: List[SkippedSource],
    used_fallback: bool = False,
) -> str:
    accepted = [c for c in competitors if not c.is_target and not c.skipped_reason]
    rejected = [c for c in competitors if c.skipped_reason]

    lines = []
    lines.append(f"# Competitive Brief: {target.name}")
    lines.append("")

    if used_fallback:
        lines.append("> **Note:** Live sources (Reddit, web search) couldn't be reached from this "
                      "network, so this brief uses Claude's general knowledge instead. Claims marked "
                      "*(from Claude's general knowledge)* below aren't backed by a specific quote or "
                      "URL the way the rest of this tool's output normally is -- treat them as a "
                      "starting point, not verified evidence.")
        lines.append("")

    lines.append("## 1. Company Overview")
    lines.append(f"**{target.name}** — {target.description or '(no description provided)'}")
    if target.domain:
        lines.append(f"Domain: {target.domain}")
    lines.append("")

    lines.append("## 2. Competitor Landscape")
    if accepted:
        for c in accepted:
            lines.append(f"- **{c.name}** ({c.domain or 'domain unknown'}) — {c.description or 'no description supplied'}")
    else:
        lines.append("_No competitors passed validation._")
    if rejected:
        lines.append("")
        lines.append("**Skipped from seed list (validation/dedup):**")
        for c in rejected:
            lines.append(f"- {c.name}: {c.skipped_reason}")
    lines.append("")

    lines.append("## 3. Feature & Positioning Comparison")
    for dim, per_company in comparison["matrix"].items():
        has_any = any(per_company.get(name) for name in per_company)
        if not has_any:
            continue
        lines.append(f"### {dim.capitalize()}")
        for company, claim_list in per_company.items():
            if not claim_list:
                continue
            label = "🎯 " + company if company == target.name else company
            lines.append(f"**{label}**")
            # Limit to 5 bullet points per company per dimension for conciseness
            for c in claim_list[:5]:
                lines.append(_fmt_claim_line(c))
        lines.append("")

    lines.append("### Gaps: things competitors do that the target doesn't appear to")
    if comparison["target_gaps"]:
        # Limit to 5 gaps for conciseness
        for g in comparison["target_gaps"][:5]:
            lines.append(f"- [{g['dimension']}] {g['detail']}")
    else:
        lines.append("- No clear gaps surfaced in the collected discussion.")
    lines.append("")

    lines.append(f"### Gaps: things {target.name} does that competitors don't appear to")
    if comparison["competitor_gaps"]:
        # Limit to 5 gaps for conciseness
        for g in comparison["competitor_gaps"][:5]:
            lines.append(f"- [{g['dimension']}] {g['detail']}")
    else:
        lines.append("- No clear gaps surfaced in the collected discussion.")
    lines.append("")

    lines.append("## 4. Domain-Wide Pain Points & Target Weaknesses")
    domain_wide = [p for p in pain_points if p.is_domain_wide]
    company_specific = [p for p in pain_points if not p.is_domain_wide]

    if domain_wide:
        # Limit to 5 domain-wide pain points
        for p in domain_wide[:5]:
            lines.append(f"- **{p.summary}** — seen across: {', '.join(p.companies)} "
                         f"({len(p.quotes)} supporting mention(s))")
    else:
        lines.append("_No complaint recurred across more than one company in the collected discussion._")
    lines.append("")

    lines.append("### Company-Specific Weaknesses")
    # Highlight target company weaknesses prominently
    target_weaknesses = [p for p in company_specific if target.name in p.companies]
    other_weaknesses = [p for p in company_specific if target.name not in p.companies]
    
    if target_weaknesses:
        lines.append(f"**🎯 {target.name} Weaknesses (Target Company):**")
        # Limit to 5 target weaknesses
        for p in target_weaknesses[:5]:
            lines.append(f"- **{p.summary}** ({len(p.quotes)} mention(s))")
        lines.append("")
    
    if other_weaknesses:
        lines.append("**Competitor Weaknesses:**")
        # Limit to 5 other company weaknesses
        for p in other_weaknesses[:5]:
            lines.append(f"- **{p.companies[0]}**: {p.summary} ({len(p.quotes)} mention(s))")
    elif not target_weaknesses:
        lines.append("_None isolated to a single company._")
    lines.append("")

    lines.append(f"## 5. Opportunities & Gaps for {target.name}")
    opportunities = []
    for g in comparison["target_gaps"]:
        opportunities.append(f"Consider addressing **{g['dimension']}** — {g['competitor']} has public "
                              f"traction here that {target.name} currently lacks visible discussion of.")
    for p in domain_wide:
        if target.name not in p.companies:
            opportunities.append(f"Unmet domain need not yet tied to {target.name}: *{p.summary}* — "
                                  f"potential differentiator if addressed.")
    if opportunities:
        # Limit to 5 opportunities
        for o in opportunities[:5]:
            lines.append(f"- {o}")
    else:
        lines.append("- Insufficient signal to surface concrete opportunities from public discussion alone.")
    lines.append("")

    if skips and not used_fallback:
        lines.append("## Appendix: Ingestion Skips")
        lines.append("_Sources that were unreachable, blocked, rate-limited, or empty were skipped rather than faked:_")
        for s in skips:
            lines.append(f"- [{s.platform}] {s.company}: {s.reason} — {s.detail}")
        lines.append("")

    return "\n".join(lines)


def generate_evidence_json(
    comparison: dict,
    pain_points: List[PainPoint],
) -> dict:
    claims_evidence = []
    for dim, per_company in comparison["matrix"].items():
        for company, claim_list in per_company.items():
            for c in claim_list:
                claims_evidence.append({
                    "claim_id": c["claim_id"],
                    "type": "claim",
                    "company": company,
                    "dimension": dim,
                    "statement": c["statement"],
                    "stance": c["stance"],
                    "quote": c["quote"],
                    "source_url": c["source_url"],
                    "platform": c["platform"],
                    "duplicate_evidence": c.get("duplicate_evidence", []),
                })

    pain_point_evidence = []
    for p in pain_points:
        pain_point_evidence.append({
            "cluster_id": p.cluster_id,
            "type": "pain_point",
            "summary": p.summary,
            "companies": p.companies,
            "is_domain_wide": p.is_domain_wide,
            "evidence": p.quotes,
        })

    return {
        "claims": claims_evidence,
        "pain_points": pain_point_evidence,
        "gaps": {
            "target_gaps": comparison["target_gaps"],
            "competitor_gaps": comparison["competitor_gaps"],
        },
    }
