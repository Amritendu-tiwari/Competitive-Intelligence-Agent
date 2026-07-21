"""Step 1: Competitor Intake.

Takes the target company + a seed list of competitors, and produces a
clean, validated, de-duplicated list of Competitor objects with metadata.

Validation here is intentionally conservative and rule-based (no LLM
required to run this step) so the whole pipeline still works with zero
API keys configured:
  - must have a non-empty name
  - must not be literally the same as the target company
  - must not be a near-duplicate of another competitor already accepted
    (e.g. "Notion" vs "Notion Inc" vs "notion.so")
  - if a domain is supplied it is lightly sanity-checked (looks like a domain)

Anything rejected is kept in the output list with `skipped_reason` set,
rather than silently dropped, so the report can be transparent about it.
"""
from __future__ import annotations

import re
from typing import List, Optional

from .dedup import normalize, similarity
from .models import Competitor

_DOMAIN_RE = re.compile(r"^[a-z0-9.-]+\.[a-z]{2,}$", re.IGNORECASE)
_DROP_TOKENS = {
    "inc", "llc", "ltd", "corp", "co", "company", "corporation", "technologies", "tech",
    "com", "io", "so", "ai", "net", "org", "app",  # common domain-style TLD tokens
}
_TOKEN_RE = re.compile(r"[a-z0-9]+")


def _looks_like_domain(domain: str) -> bool:
    return bool(_DOMAIN_RE.match(domain.strip().lower().replace("https://", "").replace("http://", "").split("/")[0]))


def _core_name(name: str) -> str:
    """Tokenize and drop corporate-suffix / domain-TLD-style tokens, so
    'notion.so Inc', 'Notion.com', and 'Notion' all reduce to 'notion'.
    Order-independent, unlike a simple trailing-suffix strip.
    """
    tokens = _TOKEN_RE.findall(name.strip().lower())
    core_tokens = [t for t in tokens if t not in _DROP_TOKENS]
    return "".join(core_tokens) if core_tokens else "".join(tokens)


def validate_and_dedup(
    target_name: str,
    target_description: str,
    seed_competitors: List[dict],
    target_domain: Optional[str] = None,
) -> List[Competitor]:
    """
    seed_competitors: list of dicts like {"name": ..., "domain": ..., "description": ...}
    Returns: list of Competitor, target first, then accepted competitors, then
             rejected/duplicate ones (with skipped_reason set) for transparency.
    """
    target = Competitor(
        name=target_name.strip(),
        domain=target_domain,
        description=target_description.strip(),
        is_target=True,
    )

    accepted: List[Competitor] = []
    rejected: List[Competitor] = []
    seen_keys = {target.key()}

    for raw in seed_competitors:
        name = (raw.get("name") or "").strip()
        domain = (raw.get("domain") or "").strip() or None
        description = (raw.get("description") or "").strip()

        if not name:
            rejected.append(Competitor(name="(unnamed)", domain=domain, description=description,
                                        skipped_reason="missing name"))
            continue

        cand = Competitor(name=name, domain=domain, description=description)
        key = cand.key()
        core = _core_name(name)

        if key == target.key() or core == _core_name(target.name) or similarity(name, target.name) > 0.95:
            cand.skipped_reason = "same as target company"
            rejected.append(cand)
            continue

        if key in seen_keys:
            cand.skipped_reason = "exact duplicate of another competitor"
            rejected.append(cand)
            continue

        # near-duplicate name check against already-accepted competitors
        # (covers both fuzzy string similarity and corporate-suffix/TLD variants
        # like "Notion" vs "notion.so Inc")
        is_dupe = False
        for existing in accepted:
            if core == _core_name(existing.name) or similarity(existing.name, name) > 0.9:
                is_dupe = True
                cand.skipped_reason = f"near-duplicate of '{existing.name}'"
                break
        if is_dupe:
            rejected.append(cand)
            continue

        if domain and not _looks_like_domain(domain):
            # Not fatal -- just note it and keep the competitor, domain is optional metadata.
            cand.domain = None

        accepted.append(cand)
        seen_keys.add(key)

    return [target] + accepted + rejected


def summarize_intake(competitors: List[Competitor]) -> str:
    target = next(c for c in competitors if c.is_target)
    accepted = [c for c in competitors if not c.is_target and not c.skipped_reason]
    rejected = [c for c in competitors if c.skipped_reason]
    lines = [f"Target: {target.name}", f"Accepted competitors: {len(accepted)}"]
    for c in accepted:
        lines.append(f"  - {c.name} ({c.domain or 'no domain'})")
    if rejected:
        lines.append(f"Skipped: {len(rejected)}")
        for c in rejected:
            lines.append(f"  - {c.name}: {c.skipped_reason}")
    return "\n".join(lines)
