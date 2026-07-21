"""Tiny on-disk cache so re-running the pipeline doesn't re-hit the network
or duplicate work (stretch goal: caching).

Keyed by a hash of (source_name, query/company). Not a general-purpose
cache -- deliberately dumb and file-based so the whole repo has zero
external services to stand up.
"""
from __future__ import annotations

import json
import os
import time
from typing import Optional

from .dedup import stable_id


class Cache:
    def __init__(self, cache_dir: str = "cache", ttl_seconds: int = 60 * 60 * 24):
        self.cache_dir = cache_dir
        self.ttl_seconds = ttl_seconds
        os.makedirs(cache_dir, exist_ok=True)

    def _path(self, namespace: str, key: str) -> str:
        return os.path.join(self.cache_dir, f"{namespace}_{stable_id(namespace, key)}.json")

    def get(self, namespace: str, key: str) -> Optional[dict]:
        path = self._path(namespace, key)
        if not os.path.exists(path):
            return None
        try:
            with open(path, "r", encoding="utf-8") as f:
                payload = json.load(f)
        except (json.JSONDecodeError, OSError):
            return None
        if time.time() - payload.get("_cached_at", 0) > self.ttl_seconds:
            return None
        return payload.get("data")

    def set(self, namespace: str, key: str, data) -> None:
        path = self._path(namespace, key)
        with open(path, "w", encoding="utf-8") as f:
            json.dump({"_cached_at": time.time(), "data": data}, f)
