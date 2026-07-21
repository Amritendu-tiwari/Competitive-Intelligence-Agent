"""Pluggable source interface.

Every ingestion source (Reddit, a search-engine surface, a review site,
Wikipedia, etc.) implements this one method. main.py doesn't know or care
which sources are wired in -- it just iterates over a list of Source
objects. This is what makes the source layer "pluggable" (stretch goal):
to add G2 or Hacker News, write a class with a `fetch()` method and add
it to the list in run.py.
"""
from __future__ import annotations

from abc import ABC, abstractmethod
from typing import List, Tuple

from ..models import SourceDocument, SkippedSource


class Source(ABC):
    name: str = "base"

    @abstractmethod
    def fetch(self, company: str, context_terms: List[str]) -> Tuple[List[SourceDocument], List[SkippedSource]]:
        """Return (documents, skips) for one company.

        Must never raise -- any network/parsing failure should be caught
        internally and returned as a SkippedSource so the pipeline can
        continue with whatever sources did work.
        """
        raise NotImplementedError
