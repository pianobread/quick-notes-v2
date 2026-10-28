"""Component manifests: the small immutable record behind a component (plan 4.1a).

A component (a chemistry diagram, a mind map, ...) is one manifest::

    { "type": "chemistry", "schema_version": 1,
      "text":  { "smiles": "CCO", ... },          small strings, kept inline in SQLite
      "blobs": { "native": "<sha256 hex>", ... } } larger bytes, in the asset store

The manifest is serialised canonically and **identified by the SHA-256 of that
text**, so the same content is always the same manifest and an edit is a new
one. Old note revisions keep pointing at the old manifest.

This module knows only the *envelope*. What the fields mean belongs to each
component's own spec (``docs/components/<type>.md``, plan 4.1d). It never opens
a database or a file.

Two directions, two strictness levels:

* **Creating** a manifest (``ComponentManifest.build``) enforces the envelope
  and the size limits below.
* **Reading** one that is already stored (``parse_stored``) never rejects and
  never rewrites it. An unknown ``type``, a newer ``schema_version`` or extra
  envelope keys are kept byte-for-byte, so a newer or removed subsystem cannot
  damage stored data. Such a manifest is simply shown as an "unsupported" placeholder.
"""
from __future__ import annotations

import dataclasses
import hashlib
import json
import re
from typing import Any, Dict, Mapping, Optional

from storage.asset_store import check_hash

#: Size limits, enforced when a manifest is created (plan 4.1d left them to
#: implementation). Reading a stored manifest never applies them.
MAX_TEXT_FIELD_BYTES = 64 * 1024
MAX_MANIFEST_BYTES = 256 * 1024
MAX_TEXT_FIELDS = 32
MAX_BLOBS = 16

_TYPE_RE = re.compile(r"^[a-z][a-z0-9_-]{0,63}$")
_NAME_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9_.-]{0,63}$")
_ENVELOPE_KEYS = {"type", "schema_version", "text", "blobs"}


class ManifestError(ValueError):
    """A manifest does not satisfy the envelope or its limits."""


def canonical_json(data: Mapping[str, Any]) -> str:
    """Stable text for a JSON value: sorted keys, no spaces, UTF-8 characters kept."""
    return json.dumps(data, sort_keys=True, separators=(",", ":"), ensure_ascii=False)


def manifest_hash_of(json_text: str) -> str:
    return hashlib.sha256(json_text.encode("utf-8")).hexdigest()


@dataclasses.dataclass(frozen=True)
class ComponentManifest:
    type: str
    schema_version: int
    text: Dict[str, str]
    blobs: Dict[str, str]

    @classmethod
    def build(
        cls,
        type: str,
        schema_version: int,
        text: Optional[Mapping[str, str]] = None,
        blobs: Optional[Mapping[str, str]] = None,
        *,
        check_limits: bool = True,
    ) -> "ComponentManifest":
        """Validate the envelope and return a manifest. Raises ManifestError.

        ``check_limits=False`` skips the size and count limits (used only when
        reading something already stored, so a later change of the limits can
        never make an existing manifest unreadable)."""
        for label, part in (("text", text), ("blobs", blobs)):
            if part is not None and not isinstance(part, Mapping):
                raise ManifestError(f"{label} must be an object, not {part.__class__.__name__}")
        text = dict(text or {})
        blobs = dict(blobs or {})
        if not isinstance(type, str) or not _TYPE_RE.match(type):
            raise ManifestError(f"component type must match {_TYPE_RE.pattern!r}: {type!r}")
        if isinstance(schema_version, bool) or not isinstance(schema_version, int) or schema_version < 1:
            raise ManifestError(f"schema_version must be an integer >= 1: {schema_version!r}")
        if check_limits and len(text) > MAX_TEXT_FIELDS:
            raise ManifestError(f"too many text fields ({len(text)} > {MAX_TEXT_FIELDS})")
        if check_limits and len(blobs) > MAX_BLOBS:
            raise ManifestError(f"too many blobs ({len(blobs)} > {MAX_BLOBS})")
        for name, value in text.items():
            if not isinstance(name, str) or not _NAME_RE.match(name):
                raise ManifestError(f"bad text field name: {name!r}")
            if not isinstance(value, str):
                raise ManifestError(f"text field {name!r} must be a string")
            if check_limits and len(value.encode("utf-8")) > MAX_TEXT_FIELD_BYTES:
                raise ManifestError(f"text field {name!r} is larger than {MAX_TEXT_FIELD_BYTES} bytes")
        for name, asset_hash in blobs.items():
            if not isinstance(name, str) or not _NAME_RE.match(name):
                raise ManifestError(f"bad blob name: {name!r}")
            try:
                check_hash(asset_hash)
            except ValueError as exc:
                raise ManifestError(f"blob {name!r}: {exc}") from exc
        manifest = cls(type, schema_version, text, blobs)
        if check_limits and len(manifest.to_json().encode("utf-8")) > MAX_MANIFEST_BYTES:
            raise ManifestError(f"manifest is larger than {MAX_MANIFEST_BYTES} bytes")
        return manifest

    def to_json(self) -> str:
        return canonical_json(
            {"type": self.type, "schema_version": self.schema_version, "text": self.text, "blobs": self.blobs}
        )

    @property
    def hash(self) -> str:
        return manifest_hash_of(self.to_json())

    @property
    def blob_hashes(self) -> frozenset:
        return frozenset(self.blobs.values())


@dataclasses.dataclass(frozen=True)
class StoredManifest:
    """A manifest as found in the database. ``json`` is the stored text, kept
    verbatim. ``manifest`` is the parsed envelope when the text is a valid one,
    else None, with the reason in ``problem``. ``blob_hashes`` is read leniently
    (well-formed hashes under ``blobs``) so references are still found even if
    a newer build added envelope keys this build does not know."""

    hash: str
    json: str
    manifest: Optional[ComponentManifest]
    problem: Optional[str]
    blob_hashes: frozenset
    #: False when the stored text no longer hashes to its own key (damage).
    intact: bool

    @property
    def usable(self) -> bool:
        return self.manifest is not None and self.intact


def lenient_blob_hashes(data: Any) -> frozenset:
    """Well-formed hashes found under ``data["blobs"]``; never raises."""
    if not isinstance(data, dict) or not isinstance(data.get("blobs"), dict):
        return frozenset()
    found = set()
    for value in data["blobs"].values():
        try:
            found.add(check_hash(value))
        except ValueError:
            continue
    return frozenset(found)


def parse_stored(manifest_hash: str, json_text: str) -> StoredManifest:
    """Read a stored manifest without judging it. Never raises, never rewrites."""
    intact = manifest_hash_of(json_text) == manifest_hash
    try:
        data = json.loads(json_text)
    except ValueError as exc:
        return StoredManifest(manifest_hash, json_text, None, f"not valid JSON: {exc}", frozenset(), intact)
    blob_hashes = lenient_blob_hashes(data)
    if not isinstance(data, dict):
        return StoredManifest(manifest_hash, json_text, None, "not a JSON object", blob_hashes, intact)
    extra = set(data) - _ENVELOPE_KEYS
    try:
        manifest = ComponentManifest.build(
            data.get("type"), data.get("schema_version"), data.get("text"), data.get("blobs"),
            check_limits=False,
        )
        problem = f"has envelope keys this build does not know: {sorted(extra)}" if extra else None
        if extra:
            manifest = None  # keep the text, but do not pretend to understand it
    except ManifestError as exc:
        manifest, problem = None, str(exc)
    return StoredManifest(manifest_hash, json_text, manifest, problem, blob_hashes, intact)
