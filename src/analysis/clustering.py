"""Lightweight clustering used to group near-duplicate claims/complaints
that are worded differently across platforms (e.g. a Reddit comment and a
review-site sentence both complaining about the same thing).

Uses TF-IDF + cosine similarity + a simple greedy union over a threshold.
No embeddings/API calls needed, so this step works fully offline.
"""
from __future__ import annotations

from typing import List

import numpy as np
from sklearn.feature_extraction.text import TfidfVectorizer
from sklearn.metrics.pairwise import cosine_similarity

from ..dedup import normalize


def cluster_texts(texts: List[str], threshold: float = 0.35) -> List[int]:
    """Return a list of cluster labels (same length as `texts`), grouping
    texts whose cosine similarity (TF-IDF) exceeds `threshold`.

    Greedy approach: process in order, assign to the first existing
    cluster whose centroid-ish representative is similar enough,
    otherwise start a new cluster. Deterministic and simple to test.
    """
    n = len(texts)
    if n == 0:
        return []
    if n == 1:
        return [0]

    normalized = [normalize(t) for t in texts]
    try:
        vec = TfidfVectorizer(stop_words="english", min_df=1)
        matrix = vec.fit_transform(normalized)
    except ValueError:
        # e.g. all-stopword/empty corpus -- fall back to one cluster per text
        return list(range(n))

    sims = cosine_similarity(matrix)
    labels = [-1] * n
    next_label = 0
    cluster_reps = []  # indices representing each cluster, for comparison

    for i in range(n):
        best_label, best_sim = -1, 0.0
        for rep_idx, label in cluster_reps:
            sim = sims[i][rep_idx]
            if sim > best_sim:
                best_sim, best_label = sim, label
        if best_sim >= threshold:
            labels[i] = best_label
        else:
            labels[i] = next_label
            cluster_reps.append((i, next_label))
            next_label += 1

    return labels
