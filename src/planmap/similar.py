"""Cheap detection of titles that probably describe the same thing."""

from __future__ import annotations

import difflib
import re

_STOP = {"the", "a", "an", "and", "or", "to", "of", "for", "in", "on", "и", "в", "на", "для", "по", "с", "к", "из"}
RATIO = 0.8
OVERLAP = 0.6


def normalize(text: str) -> str:
    return " ".join(re.findall(r"\w+", text.casefold().replace("ё", "е")))


def stem(word: str) -> str:
    """Crude stemming that tolerates Russian and English endings."""
    return word if len(word) <= 4 else word[: max(4, len(word) - 3)]


def _stems(normalized: str) -> set[str]:
    return {stem(word) for word in normalized.split() if word not in _STOP}


class TitleIndex:
    def __init__(self, records):
        """`records` is an iterable of objects with .id and .title."""
        self.entries = []
        for record in records:
            self.add(record)

    def add(self, record) -> None:
        text = normalize(record.title)
        self.entries.append((record, text, _stems(text)))

    def find(self, title: str, limit: int = 5) -> list:
        text = normalize(title)
        stems = _stems(text)
        matcher = difflib.SequenceMatcher(autojunk=False)
        matcher.set_seq2(text)
        scored = []
        for record, other, other_stems in self.entries:
            union = stems | other_stems
            overlap = len(stems & other_stems) / len(union) if union else 0.0
            score = overlap if overlap >= OVERLAP else 0.0
            matcher.set_seq1(other)
            if matcher.real_quick_ratio() >= RATIO and matcher.quick_ratio() >= RATIO:
                ratio = matcher.ratio()
                if ratio >= RATIO:
                    score = max(score, ratio)
            if text == other:
                score = 1.0
            if score:
                scored.append((-score, record.id, record))
        return [record for _, _, record in sorted(scored, key=lambda item: item[:2])[:limit]]
