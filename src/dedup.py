"""Text cleaning and de-duplication helpers.

Two levels of dedup are needed in this system:
  1. Document-level: don't keep the same Reddit post / page twice.
  2. Claim/pain-point level: the same complaint said in different words on
     two different platforms should collapse into one cluster, not be
     reported twice.

We keep this dependency-light: stdlib `difflib` for near-duplicate ratio,
plus a normalize() used everywhere before comparing.
"""
from __future__ import annotations

import hashlib
import re
from difflib import SequenceMatcher


_WS_RE = re.compile(r"\s+")
_URL_RE = re.compile(r"https?://\S+")


def normalize(text: str) -> str:
    text = text or ""
    text = _URL_RE.sub(" ", text)
    text = text.replace("\u200b", " ")
    text = _WS_RE.sub(" ", text).strip().lower()
    return text


def stable_id(*parts: str) -> str:
    h = hashlib.sha256("||".join(parts).encode("utf-8", "ignore")).hexdigest()
    return h[:16]


def similarity(a: str, b: str) -> float:
    """Cheap near-duplicate ratio in [0, 1]. Good enough for short posts/claims."""
    if not a or not b:
        return 0.0
    return SequenceMatcher(None, normalize(a), normalize(b)).ratio()


def dedup_documents(docs: list, threshold: float = 0.92) -> list:
    """Remove exact and near-duplicate SourceDocuments (same platform+company only,
    since the same phrase on two different platforms is *evidence*, not a duplicate).
    """
    seen_ids = set()
    kept = []
    for d in docs:
        if d.doc_id and d.doc_id in seen_ids:
            continue
        is_dupe = False
        for k in kept:
            if k.company == d.company and k.platform == d.platform:
                if similarity(k.text[:500], d.text[:500]) >= threshold:
                    is_dupe = True
                    break
        if not is_dupe:
            kept.append(d)
            if d.doc_id:
                seen_ids.add(d.doc_id)
    return kept
