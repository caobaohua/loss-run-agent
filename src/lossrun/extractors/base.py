"""Extractor interface. Every extractor turns page text into an Extraction."""

from __future__ import annotations

from abc import ABC, abstractmethod

from lossrun.pdf_io import PageText
from lossrun.schemas import Extraction, RuleFailure


class Extractor(ABC):
    name: str = "base"
    can_repair: bool = False

    @abstractmethod
    def extract(self, pages: list[PageText], layout: str) -> Extraction: ...

    def repair(self, pages: list[PageText], layout: str, previous: Extraction,
               failures: list[RuleFailure]) -> Extraction:
        """Second attempt with the validator's findings. Deterministic extractors cannot improve."""
        return previous
