"""Engines behind one interface: ``classify(blocks) -> list[LabelResult]``.

``RulesEngine`` is the whole prototype until a model folder exists; a ``ModelEngine``
(phase 3) implements the same ``Classifier`` protocol.
"""
from __future__ import annotations

from typing import Protocol, Sequence

from classify.cache import BoundedCache, block_key
from classify.rules import rule_hits
from classify.text import is_mostly_latin
from classify.types import EMPTY_RESULT, BlockInfo, LabelResult


class Classifier(Protocol):
    name: str
    uses_position: bool

    def classify(self, blocks: Sequence[BlockInfo]) -> "list[LabelResult]": ...


class RulesEngine:
    name = "rules"
    uses_position = False

    def classify_one(self, block: BlockInfo) -> LabelResult:
        if not block.text or not is_mostly_latin(block.text):
            return EMPTY_RESULT
        hits = rule_hits(block)
        labels = frozenset(k for k, v in hits.items() if v)
        return LabelResult(scores={k: 1.0 if v else 0.0 for k, v in hits.items()},
                           labels=labels, source="rules")

    def classify(self, blocks: Sequence[BlockInfo]) -> "list[LabelResult]":
        return [self.classify_one(b) for b in blocks]


class CachedClassifier:
    """Wraps an engine with a content-keyed cache. Safe against position shifts."""

    def __init__(self, engine: Classifier, cache: "BoundedCache[LabelResult] | None" = None):
        self.engine = engine
        self.cache = cache if cache is not None else BoundedCache()

    @property
    def name(self) -> str:
        return self.engine.name

    def lookup(self, block: BlockInfo) -> "LabelResult | None":
        return self.cache.get(block_key(block, use_position=self.engine.uses_position))

    def classify(self, blocks: Sequence[BlockInfo]) -> "list[LabelResult]":
        out: "list[LabelResult | None]" = []
        missing = []
        for i, block in enumerate(blocks):
            hit = self.lookup(block)
            out.append(hit)
            if hit is None:
                missing.append(i)
        if missing:
            fresh = self.engine.classify([blocks[i] for i in missing])
            for i, result in zip(missing, fresh):
                key = block_key(blocks[i], use_position=self.engine.uses_position)
                self.cache.put(key, result, 160 + 24 * len(result.scores))
                out[i] = result
        return [r if r is not None else EMPTY_RESULT for r in out]
