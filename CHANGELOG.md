# Changelog

## 1.2.0 — unreleased proposal

Additive and negotiated: no existing operation version, version-1 artifact,
request, derivation key or stored byte changes meaning. `VERSION` reads 1.2.0
for this proposal; implementations report `wire_version` "1.2.0".

- Chapter-sized analysis inputs (`cast.chapter_slice.v1`): artifact
  `chapter_slice` (closed), the normative per-chapter projection of a
  reading_book; segmentation, mentions and attribution version 2. Context
  excerpts hold no block of the analysed slice. Slice-mode `constraints` carry
  speaker corrections placed by span id. Evidence in version-2 artifacts
  resolves through slice recomputation. `cast_candidates.mention_sets` ascends
  by digest. With one book-wide reconcile, attribution reruns for every chapter
  when any chapter's slice changes; per-prefix reconcile (below) removes that.
- Language per block and per utterance (`reading.block_language.v1`):
  reading_book version 2 tags (best-effort), Script version 2 `language` (text)
  and `read_as` (render, set by the Conductor), split ids and pauses, language
  of replacement text. Vectors `language-projection.json` and key case
  `text-language-retag-read-as`.
- Capability profile entries may list `languages` and `features`; entry
  identity, exact ASCII case-insensitive tag matching, `capability-profiles.json`.
- Dereferenced grants (`grants.dereferenced.v1`): per-operation dereferenced
  sets in payloads.md; `dereferenced-grants.json`.
- Conductor surface (`conductor.cast_analysis.v1`, `conductor.voice_languages.v1`):
  commands `set_cast_processor`, `adopt_analysis`, `set_voice_capabilities`;
  work `analysis` and `voice_language_policy` (also in snapshot version 2);
  voice work items name their `required_features`.
- Errors: an unadvertised artifact version is `unsupported`; a request missing
  a schema-required token is `invalid_input`; every refusal after reading an
  Invocation is a terminal `failed` event.
- Character identity (`conductor.character_identity.v1`, capability only): rules
  I1–I12 in conductor-api.md (recognition by overlap of anchored lines, defined
  thresholds, the listening horizon, no automatic merge of accepted
  characters); `accept_cast` `confirmed_merge`; commands `merge_characters` and
  `separate_characters` with typed results and events; snapshot
  `identity_proposals`; derived speaker ids; chapter N attributed against
  `cast.reconcile` over chapters 1..N, so a later edit leaves its keys.
  Vectors `character-identity.json`.
- Slice-mode `cast.reconcile` groups a name across chapter slices, keeps titles,
  initials and descriptions in their chapter, refuses mixed mention-set
  versions and grows without moving earlier evidence. Vectors
  `slice-reconcile.json` hold real outputs, including prefix keys.
- The chapter-slices, block-language and conductor-analysis examples are
  regenerated from real Cast and Conductor outputs.
- `tooling/validate.py` checks all of the above on examples and vectors.

## 1.1.0

- Conductor commands `set_chapter_selection` and `undo_correction`, negotiated
  by `conductor.chapter_selection.v1` and `conductor.undo_correction.v1`.
- Snapshot `schema_version:2` (`conductor.snapshot.v2`): `chapter_selection`,
  correction `active`, and accepted-character source `anchors`; snapshot
  version 1 retained in `conductor-snapshot-v1.schema.json`.

## 1.0.0 — unreleased

Initial transport independent JSON Schema 2020-12 contracts: 15 operations,
immutable artifacts, events, exact profiles, conductor intentions, companion
execution controls, SHA-256/JCS vectors, EN/FR byte ranges, and compatibility
and protocol rejection fixtures. No runtime, SDK, model or executable shared
processor implementation is provided.

Clarified immutable model assets, private manifests, grounded Cast evidence and
adapter-independent profile/render setting agreement for neural integrations.
