"""Encoders that return per-word states as well as the pooled block vector, from ONE forward
pass. The block head, the clause head and the word head all read from that single result.

``OnnxTokenEncoder`` runs a BERT-style encoder exported to ONNX (``onnxruntime`` + the
``tokenizers`` package, no PyTorch). ``FakeTokenEncoder`` is deterministic and needs nothing,
for tests. numpy is required; onnxruntime and tokenizers only for the ONNX encoder.
"""
from __future__ import annotations

import hashlib
from dataclasses import dataclass
from typing import List, Optional, Protocol, Sequence

import numpy as np

from classify.spans import word_ranges


@dataclass
class Encoded:
    """What the heads need for one block of cleaned text."""

    words: List[tuple]              # (start, end) per whitespace word of the text
    word_states: np.ndarray         # (n_words, dim); all-zero rows for words past the length limit
    word_valid: np.ndarray          # (n_words,) bool: False when the word got no token
    pooled: np.ndarray              # (dim,) mean of all token states, L2-normalised


class TokenEncoder(Protocol):
    dim: int

    def encode(self, texts: Sequence[str]) -> List[Encoded]: ...


def _l2(v: np.ndarray) -> np.ndarray:
    n = float(np.linalg.norm(v))
    return v / n if n > 0 else v


def words_from_tokens(text: str, offsets: Sequence[tuple], special: Sequence[int],
                      states: np.ndarray, pooled_states: np.ndarray) -> Encoded:
    """Aggregate token states into word states (mean over the word-pieces that overlap the word)."""
    words = word_ranges(text)
    dim = states.shape[1]
    out = np.zeros((len(words), dim), dtype=np.float32)
    valid = np.zeros(len(words), dtype=bool)
    token_idx = [i for i in range(len(offsets)) if not special[i] and offsets[i][1] > offsets[i][0]]
    t = 0
    for w, (ws, we) in enumerate(words):
        while t < len(token_idx) and offsets[token_idx[t]][1] <= ws:
            t += 1
        j = t
        picked = []
        while j < len(token_idx) and offsets[token_idx[j]][0] < we:
            picked.append(token_idx[j])
            j += 1
        if picked:
            out[w] = states[picked].mean(axis=0)
            valid[w] = True
    return Encoded(words, out, valid, _l2(pooled_states.mean(axis=0)).astype(np.float32))


class OnnxTokenEncoder:
    """int8 or fp32 ONNX encoder with a ``last_hidden_state`` output.

    ``tokenizer`` is a ``tokenizer.json`` (production) or a BERT ``vocab.txt`` (development
    with a bare vocabulary, lower-casing assumed). Texts are truncated to ``max_len`` tokens.
    """

    def __init__(self, model_path: str, tokenizer: str, max_len: int = 128, threads: int = 2):
        import onnxruntime as ort
        from tokenizers import BertWordPieceTokenizer, Tokenizer

        options = ort.SessionOptions()
        options.intra_op_num_threads = threads
        options.inter_op_num_threads = 1
        self._session = ort.InferenceSession(model_path, options, providers=["CPUExecutionProvider"])
        names = {i.name for i in self._session.get_inputs()}
        self._has_types = "token_type_ids" in names
        if tokenizer.endswith(".json"):
            self._tok = Tokenizer.from_file(tokenizer)
        else:
            self._tok = BertWordPieceTokenizer(tokenizer, lowercase=True)
        self._tok.enable_truncation(max_len)
        self._max_len = max_len
        self.dim = int(self._session.get_outputs()[0].shape[-1])

    def encode(self, texts: Sequence[str]) -> List[Encoded]:
        if not texts:
            return []
        enc = self._tok.encode_batch(list(texts))
        length = max(len(e.ids) for e in enc)
        ids = np.zeros((len(enc), length), dtype=np.int64)
        mask = np.zeros((len(enc), length), dtype=np.int64)
        for i, e in enumerate(enc):
            ids[i, : len(e.ids)] = e.ids
            mask[i, : len(e.ids)] = 1
        feeds = {"input_ids": ids, "attention_mask": mask}
        if self._has_types:
            feeds["token_type_ids"] = np.zeros_like(ids)
        hidden = self._session.run(None, feeds)[0]
        out: List[Encoded] = []
        for i, (text, e) in enumerate(zip(texts, enc)):
            n = len(e.ids)
            out.append(words_from_tokens(text, e.offsets, e.special_tokens_mask,
                                         hidden[i, :n], hidden[i, :n]))
        return out


class FakeTokenEncoder:
    """Deterministic stand-in: a word's state is its hashed embedding mixed with its
    neighbours' (so states are 'contextual' in a trivial way). No model, no network."""

    def __init__(self, dim: int = 32, context: float = 0.3):
        self.dim = dim
        self._context = context

    def _word_vec(self, word: str) -> np.ndarray:
        digest = hashlib.blake2b(word.lower().strip(".,;:!?()\"'").encode(), digest_size=16).digest()
        rng = np.random.default_rng(int.from_bytes(digest[:8], "little"))
        return rng.standard_normal(self.dim).astype(np.float32)

    def encode(self, texts: Sequence[str]) -> List[Encoded]:
        out: List[Encoded] = []
        for text in texts:
            words = word_ranges(text)
            base = np.stack([self._word_vec(text[a:b]) for a, b in words]) if words else \
                np.zeros((0, self.dim), dtype=np.float32)
            states = base.copy()
            if len(words) > 1:
                states[1:] += self._context * base[:-1]
                states[:-1] += self._context * base[1:]
            pooled = _l2(states.mean(axis=0)) if len(words) else np.zeros(self.dim, dtype=np.float32)
            out.append(Encoded(words, states.astype(np.float32), np.ones(len(words), dtype=bool),
                               pooled.astype(np.float32)))
        return out


def load_onnx_encoder(model_dir: str, manifest: Optional[dict] = None, threads: int = 2) -> OnnxTokenEncoder:
    import json
    import os

    if manifest is None:
        with open(os.path.join(model_dir, "manifest.json"), encoding="utf-8") as handle:
            manifest = json.load(handle)
    info = manifest["encoder"]
    return OnnxTokenEncoder(os.path.join(model_dir, info["file"]),
                            os.path.join(model_dir, info.get("tokenizer", "tokenizer.json")),
                            max_len=int(info.get("max_len", 128)), threads=threads)
