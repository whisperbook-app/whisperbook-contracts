# Changelog

## Proposed 1.2.0 — unreleased

Additive, negotiated; no existing operation version or version-1 artifact changes.
This file has no 1.1.0 entry although docs/compatibility.md and README.md
describe wire 1.1.0 (chapter selection, correction undo, snapshot v2), and
VERSION still reads 1.0.0. That drift is left for the release owner.

- Chapter-sized analysis inputs (feature `cast.chapter_slice.v1`): new artifact
  `chapter_slice`, the normative per-chapter projection of a reading_book.
  `cast.segment`, `cast.mentions` and `cast.attribute` accept it in place of
  `reading_book`, so their derivation keys no longer change when another
  chapter changes. Declared context excerpts carry cross-chapter text; whole-book
  artifacts are rejected as context in this mode. Segmentation, mentions and
  attribution version 2 reference the slice. New vectors in
  `conformance/analysis-derivation-keys.json`.
- Language per block (feature `reading.block_language.v1`): reading_book
  version 2 adds optional `blocks[].language` and in-block `language_ranges`;
  Script version 2 requires one `language` per utterance; voice.prepare sets
  `render_request.language` from it rather than from the voice library.
  New synthesis key case `utterance-language-change`.
- Request and derivation-identity schemas require the matching feature token
  whenever a payload uses the new shapes. Schema rejections, feature
  negotiation fixtures and protocol scenarios cover both features; examples in
  `examples/chapter-slices/` and `examples/block-language/`.
- `tooling/validate.py` resolves example schemas from nested `artifacts/` and
  `operations/` directories, recomputes slices and analysis keys, and checks
  the language examples semantically.

## 1.0.0 — unreleased

Initial transport independent JSON Schema 2020-12 contracts: 15 operations,
immutable artifacts, events, exact profiles, conductor intentions, companion
execution controls, SHA-256/JCS vectors, EN/FR byte ranges, and compatibility
and protocol rejection fixtures. No runtime, SDK, model or executable shared
processor implementation is provided.

Clarified immutable model assets, private manifests, grounded Cast evidence and
adapter-independent profile/render setting agreement for neural integrations.
