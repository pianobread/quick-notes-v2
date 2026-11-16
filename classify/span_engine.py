"""Engines that label parts of a block (a clause, a phrase), not only the whole block.

``RulesSpanEngine``: the block rules applied per clause, plus bold phrases. No model, no numpy.
``SpanEngine``: ``RulesSpanEngine`` plus a word head over the encoder's per-word states. The
word head is trained from block labels alone (multiple-instance), so it localises a label to
the clause around its confident words; per label the result is the head's spans, the rules'
spans, or both (``modes``).

The model path never stops the app: an encoder failure drops to the rules for the rest of the
session and is logged once. At most ``budget`` uncached blocks are encoded per call; the rest
get rule spans now and ``pending`` says how many are left, so a caller can refresh again.
"""
from __future__ import annotations

import logging
from dataclasses import dataclass, field
from typing import Dict, List, Optional, Sequence

from classify.cache import BoundedCache, block_key, text_key
from classify.segment import segment
from classify.span_rules import rule_spans
from classify.spans import DecodeConfig, decode_label, merge_spans
from classify.text import is_mostly_latin
from classify.types import EMPTY_RESULT, LABELS, BlockInfo, LabelResult, Span

logger = logging.getLogger(__name__)

#: ``rules``: rule spans only. ``model``: head spans only. ``both``: their union. ``off``: never.
MODES = ("rules", "model", "both", "off")


def _result(spans: Sequence[Span], source: str, scores: Optional[Dict[str, float]] = None) -> LabelResult:
    labels = frozenset(s.label for s in spans)
    base = {l: 0.0 for l in LABELS}
    for s in spans:
        base[s.label] = max(base[s.label], s.score)
    if scores:
        for l, v in scores.items():
            base[l] = max(base[l], v)
    return LabelResult(scores=base, labels=labels, source=source, spans=tuple(spans))


class RulesSpanEngine:
    name = "rules-spans"
    uses_position = False
    pending = 0

    def classify(self, blocks: Sequence[BlockInfo]) -> "list[LabelResult]":
        out = []
        for block in blocks:
            if not block.text or not is_mostly_latin(block.text):
                out.append(EMPTY_RESULT)
            else:
                out.append(_result(rule_spans(block), "rules"))
        return out


@dataclass
class SpanEngineConfig:
    thresholds: Dict[str, float] = field(default_factory=lambda: {l: 0.3 for l in LABELS})
    modes: Dict[str, str] = field(default_factory=lambda: {l: "both" for l in LABELS})
    use_context: bool = True
    grow: bool = True            # one confident word is enough; the span grows to its clause
    budget: int = 48             # uncached blocks to encode per call


class SpanEngine:
    name = "spans-model"
    uses_position = False

    def __init__(self, encoder, head, config: Optional[SpanEngineConfig] = None):
        self.encoder = encoder
        self.head = head
        self.config = config or SpanEngineConfig()
        self.pending = 0
        self.degraded = False
        self._enc_cache: "BoundedCache" = BoundedCache(max_bytes=24 * 1024 * 1024)
        self._rules = RulesSpanEngine()

    def _decode_cfg(self, label: str) -> DecodeConfig:
        thr = self.config.thresholds.get(label, 0.3)
        extra = {"min_words": 1, "snap_cover": 0.01} if self.config.grow else {}
        return DecodeConfig(high=thr, low=max(thr - 0.15, 0.2), **extra)

    def _encode_missing(self, blocks: Sequence[BlockInfo]) -> None:
        todo, seen = [], set()
        for b in blocks:
            key = text_key(b.text)
            if key not in seen and self._enc_cache.get(key) is None:
                seen.add(key)
                todo.append(b)
        self.pending = max(len(todo) - self.config.budget, 0)
        todo = todo[: self.config.budget]
        for k in range(0, len(todo), 16):
            chunk = todo[k:k + 16]
            for b, enc in zip(chunk, self.encoder.encode([c.text for c in chunk])):
                size = int(enc.word_states.nbytes + enc.pooled.nbytes) + 256
                self._enc_cache.put(text_key(b.text), enc, size)

    def _classify_one(self, block: BlockInfo, rules: List[Span]) -> Optional[LabelResult]:
        from classify.span_head import word_features

        enc = self._enc_cache.get(text_key(block.text))
        if enc is None:
            return None
        segs = segment(block.text)
        probs = self.head.proba(word_features(block, enc, segs, self.config.use_context)) \
            if enc.words else None
        spans: List[Span] = []
        scores: Dict[str, float] = {}
        for k, label in enumerate(LABELS):
            mode = self.config.modes.get(label, "both")
            if mode == "off":
                continue
            if label in self.head.labels and probs is not None:
                col = self.head.labels.index(label)
                scores[label] = float(probs[:, col].max()) if len(probs) else 0.0
                if mode in ("model", "both"):
                    spans.extend(decode_label(block.text, probs[:, col], label, segs, self._decode_cfg(label)))
            if mode in ("rules", "both"):
                spans.extend(s for s in rules if s.label == label)
        return _result(merge_spans(block.text, spans), "model", scores)

    def span_label_scores(self, block: BlockInfo, start: int, end: int) -> Dict[str, float]:
        """The head's strongest word probability per label inside ``block.text[start:end]``.
        Empty when the block has not been encoded or the model is off. Used by the training
        review to show a second guess for one stretch rather than for the whole block."""
        from classify.span_head import word_features

        enc = None if self.degraded else self._enc_cache.get(text_key(block.text))
        if enc is None or not enc.words:
            return {}
        probs = self.head.proba(word_features(block, enc, segment(block.text), self.config.use_context))
        inside = [w for w, (a, b) in enumerate(enc.words) if a < end and b > start]
        if not inside:
            return {}
        return {label: float(probs[inside, col].max()) for col, label in enumerate(self.head.labels)
                if self.config.modes.get(label, "both") != "off"}

    def classify(self, blocks: Sequence[BlockInfo]) -> "list[LabelResult]":
        usable = [b for b in blocks if b.text and is_mostly_latin(b.text)]
        if not self.degraded:
            try:
                self._encode_missing(usable)
            except Exception:  # noqa: BLE001 - the model must never take the app down
                logger.exception("Span encoder failed; using the rules for this session")
                self.degraded = True
                self.pending = 0
        out: List[LabelResult] = []
        for block in blocks:
            if not block.text or not is_mostly_latin(block.text):
                out.append(EMPTY_RESULT)
                continue
            rules = rule_spans(block)
            result = None if self.degraded else self._classify_one(block, rules)
            out.append(result if result is not None else _result(rules, "rules"))
        return out


class CachedSpanClassifier:
    """Content-keyed cache around a span engine. Results computed while blocks were still
    waiting for the model (``source == "rules"`` from a model engine) are not kept."""

    def __init__(self, engine, cache: "BoundedCache[LabelResult] | None" = None):
        self.engine = engine
        self.cache = cache if cache is not None else BoundedCache()

    @property
    def name(self) -> str:
        return self.engine.name

    @property
    def pending(self) -> int:
        return getattr(self.engine, "pending", 0)

    def classify(self, blocks: Sequence[BlockInfo]) -> "list[LabelResult]":
        out: "list[Optional[LabelResult]]" = [None] * len(blocks)
        missing = []
        for i, block in enumerate(blocks):
            hit = self.cache.get(block_key(block, use_position=self.engine.uses_position))
            out[i] = hit
            if hit is None:
                missing.append(i)
        if missing:
            fresh = self.engine.classify([blocks[i] for i in missing])
            model_engine = isinstance(self.engine, SpanEngine)
            for i, result in zip(missing, fresh):
                out[i] = result
                if model_engine and result.source == "rules" and not self.engine.degraded and result is not EMPTY_RESULT:
                    continue                      # still waiting for the model: do not cache
                key = block_key(blocks[i], use_position=self.engine.uses_position)
                self.cache.put(key, result, 200 + 48 * len(result.spans))
        return [r if r is not None else EMPTY_RESULT for r in out]
