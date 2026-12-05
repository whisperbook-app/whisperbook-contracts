# Changelog

## 2.1.0 — Dereferenced `voice.suggest` grants & isolated model-asset streaming budgets

Backward-compatible SemVer minor release on the v2 wire (`VERSION = 2.1.0`, `schema_version: 2`, `operation_version: 2`, `telemetry_version: 2`).

- **Isolated model-asset streaming budget (`whisperbook-wire` `Store`):** Added `DEFAULT_MAX_MODEL_BYTES` (8 GiB) and `StoreLimits.max_model_bytes` so O(1)-RAM streaming SHA-256 verification of pinned `whisperbook.model_asset` files (Supertonic 3 145 MB, Speaker Ranker 325–605 MB, Qwen3 2.5 GB) no longer exhausts the invocation payload input budget (`DEFAULT_MAX_INPUT_BYTES` raised to 512 MiB; `DEFAULT_MAX_STREAM_BYTES` 1 GiB; `DEFAULT_MAX_OUTPUT_BYTES` 512 MiB). Explicit `Invocation.limits.max_input_bytes` continues to cap both payload and model-asset reads strictly. Added `Store::put_binary_file` for O(1)-RAM streaming CAS commits of large binary artifacts.
- **Dereferenced `voice.suggest` grants:** Moved `voice.suggest` out of full transitive closure into direct dereferenced grants (`[cast_candidates, voice_library]` + `execution_profile.model_assets`), eliminating O(book) mention-set/slice closure walks on large omnibuses while remaining backward-compatible with full-closure grant supersets.
- **SemVer major-2 compatibility helper:** Added `whisperbook_wire::is_compatible_wire_version` so v2.0.x and v2.1.x hosts, processors, plugins, and Companion servers interoperate without exact minor-string pinning.

## 2.0.0 — clean-slate Contracts v2.0 & `whisperbook-wire`

Clean-slate major specification release (ADR 0022, ADR 0023, ADR 0025, ADR 0026). Drops all pre-release v1.0/1.1/1.2 wire shims, feature-flag dualities, and retired schemas. `VERSION` is `2.0.0`; all `$id` URIs use `https://whisperbook.dev/contracts/v2/...`; all artifacts use `schema_version: 2`; all operations use `operation_version: 2`; telemetry uses `telemetry_version: 2`.

- **One unified book model (ADR 0022):** Bounded `script_fragment` windows, anchored character identity (rules I1–I12), merged passages (`<= 400` UTF-8 bytes with utterance 0 kept unmerged for fast TTFA), per-block `language`/`read_as`, chapter-slice Cast analysis, dereferenced grants, `Invocation.limits`, and pronunciation overrides are unconditional on every book. Removed `enable_character_identity`, `network_allowed`, `whole_book` analysis mode, `conductor-snapshot-v1.schema.json`, and `conductor-view.schema.json`.
- **Semantic identity vs. advisory runtime hints:** `ExecutionProfile` splits `semantic_settings` (canonicalized into `derivation_key` / `wanted_key`) from `runtime_hints` (`num_threads`, `accelerator`, `batch_size`, excluded from cache identity). `provenance` carries `semantic_execution_profile` and logical adapter version (no OS shared-library filenames).
- **Deduplicated operation matrix & new Voice operations:** Added `schemas/operations-matrix.schema.json` (shared by `request.schema.json` and `derivation-identity.schema.json`) covering 18 operations, adding `voice.render` (composite prepare + synthesize + optional inline timing) and `voice.preview` (ephemeral voice audition outputting `whisperbook.preview_audio`).
- **Ogg/Opus takes, word timing, mastering, and M4B export (ADR 0025):** `take` supports `encoding` (`opus` | `wav` | `pcm_s16le`), `pre_skip_frames`, `loudness_lufs`, and optional `inline_timing`; `timing` adds `granularity` (`sentence` | `word`); `render_request` and `voice.render` support `mastering` (`target_lufs`, `trim_ms`, `fade_ms`) and `pronunciations`; `voice.export` and `export_manifest` support `m4b` and `opus` with `title`, `author`, `cover`, and chapter markers.
- **Richer Document & Cast artifacts:** All 26 top-level artifact schemas are open (`additionalProperties: true`) while all 18 operation payload schemas remain strictly closed (`additionalProperties: false`). Added `style_ranges` (`italic` | `bold`), `block_role` (`verse`, `blockquote`, `table`), `raw_book`/`reading_book` metadata (`title`, `author`, `cover`), `attribution.decisions[].gender_hint` (valid only on `unknown` speech), structured `character_sheet.traits` & `mention_evidence`, and `prior_attribution` schema constraint.
- **Conductor v2 commands, events, and live CAS GC (ADR 0025, ADR 0026):** Added `add_bookmark`, `remove_bookmark`, `set_playback_speed`, `set_pronunciations`, and `evict_heard_audio`; tagged every `conductor-book-event` with `event_kind` (`structure` | `playback`); added `bookmarks` collection to `conductor-window-reader`; expanded `forget_book` row counts to all 7 normalized SQLite tables; added local housekeeping action `compact_book`.
- **Capabilities & telemetry v2:** Added `transport` (`in_process` | `plugin_binder` | `companion_https`) to `capabilities`, `permissive_fallback` to `pack-options` licences, and `host: "plugin"` / `process: "plugin"` to `telemetry-record` (`telemetry_version: 2`).
- **Shared pure-protocol Rust crate (`rust/whisperbook-wire`, ADR 0023):** Added `whisperbook-wire` (`2.0.0`) containing v2 DTOs, RFC 8785 JCS, strict duplicate-key & safe-integer JSON parsing, unified CAS `Store`, cooperative cancellation + streaming `EventSink`, panic-safe C ABI streaming/cancellation helpers, and CLI runner.

## 1.2.0 — unreleased proposal

Additive and negotiated: no existing operation version, version-1 artifact,
request, derivation key or stored byte changes meaning. `VERSION` reads 1.2.0
for this proposal; implementations report `wire_version` "1.2.0".

- Description candidates over version-1 mention sets (whole-book mode,
  `docs/protocol.md#reconciling-chapter-slices`): every `description` mention
  forms a candidate scoped to its (reading_book, chapter), grouped with the
  descriptions of equal lowercased text of that reading_book and chapter, and
  never merged with a name. Its `candidate_id` is a function of the
  reading_book digest, the chapter id, the literal `"description"` and the
  lowercased text, and must never equal a name candidate's id. Until now a
  version-1 description formed no candidate. Vectors
  `conformance/book-reconcile.json`, written by hand to the contract text; their
  ids are illustrative distinct strings, compared for equality only.
- Pack options (capability only, `docs/pack-options.md`): a capability
  `profile_entry` may carry `pack` (id, labels, choice axes), `option_values`
  and `licences` (commercial-use flag, whether this host needs the listener's
  acceptance, optional licence text as an ArtifactRef). A full choice selects
  at most one advertised entry, whose tuple a request uses verbatim; an
  execution_profile carrying any of the three is invalid. Schema
  `pack-options.schema.json`, vectors `pack-options.json`, six schema
  rejections.
- Telemetry records (`docs/telemetry.md`): schema
  `telemetry-record.schema.json` for logs and metrics carried as
  OpenTelemetry, closed at every level, with no free-text field, fixed names
  that fix unit and required attributes, and salted SHA-256 hashes for book,
  job and device ids. Vectors `telemetry-records.json` (15 accepted, 22
  rejected).
- Voices by gender (`cast.candidate_gender.v1`, required on `cast.reconcile`):
  cast_candidates version 2 adds `gender` (female/male/unknown) to every
  candidate and `storyteller_gender`, the gender of a first-person narrator;
  both come only from the book's text, and `unknown` is the answer whenever
  it does not decide. voice_library version 2 adds `gender` to every voice.
  `voice.suggest` reads either version of each and gives the narrator and the
  characters voices of their gender, women and men in turn among their own
  voices, everyone else the other voices in turn; with every gender unknown
  the rule is the 1.1.0 round-robin, so version-1 outputs keep their bytes.
  A processor may read every mention of the same written name in the
  request, so one name has one gender across a whole-book proposal.
  `conformance/candidate-gender.json`: 14 schema cases and 10 rule vectors.
- Passages (`conductor.passages.v1`, required on `conductor.plan` and
  `conductor.plan_window`): one utterance per passage, one speaker's
  consecutive spans in a block up to 400 bytes, under plan key semantics v2
  (`docs/script-windows.md#passages`). Without the token nothing changes; every
  earlier vector holds. Vectors `script-windows.json` `passages`.
- Bounded Script windows (`conductor.script_windows.v1`): distinct stateless
  `conductor.plan_window` v1, `script_fragment` v1 around an ordinary frozen
  Script v1, typed adoption, disjoint out-of-order intervals and explicit gaps.
  Version-2 inputs since round 6 (below).
  Negotiated snapshot-head v3, bounded revision-bound pages and command receipt
  references preserve legacy full responses. `docs/script-windows.md` and
  authored `conformance/script-windows.json` define the proposal; runtime and
  phone acceptance remain the independent implementations' responsibility.
- Exact bounded utterance lookup (`conductor.utterance_anchor.v1`, book
  capability only): optional utterance-page anchor, actual filtered
  resolved_cursor, explicit anchor_missing reset, unchanged response budgets
  and unanchored response shape. `conformance/utterance-anchor.json` holds
  authored scope, gap, negotiation and byte-limit vectors.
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
  Vectors `character-identity.json`. Applied per book, not per Conductor,
  since round 5 (below).
- Slice-mode `cast.reconcile` groups name mentions by the processor's name key
  across chapter slices, keeps descriptions in their chapter, refuses mixed
  mention-set versions and grows without moving earlier evidence. Vectors
  `slice-reconcile.json` hold real outputs, including prefix keys.
- The chapter-slices, block-language and conductor-analysis examples are
  regenerated from real Cast and Conductor outputs.
- `tooling/validate.py` checks all of the above on examples and vectors.

Revised in contract round 4 (still the 1.2.0 proposal; `VERSION` unchanged):

- Publication follows the horizon (I8, *Publication* in conductor-api.md): an
  accepted character's anchors and labels are one function of its lines, its
  labels and the horizon (lines of earlier chapters; the first reached line
  naming each label; a placeholder while none is named), no longer fixed at
  acceptance. Lines of candidates bound later are shown, never used for
  recognition. Known limits: `accept_cast` publishes everything the host
  accepted, beyond the horizon too; an earlier naming (or placeholder) line
  found later in the horizon's chapter stays published beside the first until
  the horizon leaves the chapter. `character-identity.json`
  `promotion_cases` become `publication_cases` (timelines of steps).
- Twelve identity cases put the horizon strictly inside a line, between two
  parties' naming lines and exactly at a line's end, so "reached" by a line's
  start and a `same_label` question resting on one party both fail.
- Slice-mode `cast.reconcile`: which name texts share a key (titles, initials,
  sentence openers) is the processor's behaviour, not normative; a name
  mention may get no key and then forms no candidate. The rule that a title or
  an initial alone is a chapter-scoped candidate is withdrawn: Cast 61acfdc
  emits no such candidate. `slice-reconcile.json` is regenerated with Cast
  61acfdc and records its name keys as informative data.
- Examples regenerated with Cast 61acfdc and Conductor 230ed23. Cast no longer
  takes a word that only opens sentences for a name, so the example book names
  Mathilde mid-sentence (blocks b4 and b6); the reading_book digest and every
  artifact downstream of it change.
- Document adapter 1.1.0 (whisperbook-document, informative: the contract does
  not define what roles or block boundaries a processor produces): a paragraph
  opening with `--` or an en dash is dialogue, and a line break inside a
  hard-wrapped plain-text paragraph is not a block boundary. Requests pinned
  to adapter 1.0.0 keep their output byte for byte.
- Known limitation recorded, no schema change: the `accept_artifacts` result
  echoes every accepted artifact, about 240 KB per command at chapter 12 of a
  novel; proposed direction, a result of only what the command added behind a
  feature token.

Revised in contract round 5 (still the 1.2.0 proposal; `VERSION` unchanged):

- Character identity is switched on per book. This reverses the earlier
  wording of this same unreleased proposal, in which a Conductor advertising
  `conductor.character_identity.v1` applied rules I1–I12 to every book and
  what it did differently was "visible without a command". The token now says
  that the Conductor can switch a book. No released Conductor advertised it,
  so the token keeps its name.
- New command `enable_character_identity` with the closed empty payload;
  result and event `{changed}`. It is an ordinary BookCommand and one way:
  sent again on a switched book it is accepted with `changed:false`. It is
  refused with `unsupported` by a Conductor without the token and on a window
  book, and with `conflict` when the accepted cast cannot be converted. A
  switched book refuses `adopt_script_fragment` with `unsupported`. Both
  window refusals stand until identity in window books is specified.
- A book that is not switched behaves as under 1.1.0 for cast acceptance,
  speakers and publication: bindings by candidate id, no derived speaker ids,
  no `identity_proposals`, nothing withheld by the horizon, one book-wide
  reconcile. `confirmed_merge`, `merge_characters` and `separate_characters`
  are refused there with `unsupported`.
- Switching converts an accepted cast: each character becomes a register
  entry recognised by its anchors, bindings are kept, and the horizon is what
  the heard evidence gives. A cast in which the anchors of one accepted
  character hold those of another (I4) is not converted.
- Snapshot version 2 and the bounded head gain the optional
  `character_identity`, `true` only on a switched book; `identity_proposals`
  is present exactly when it is. The version-1 snapshot schema is unchanged.
- Cast analysis follows the book: one reconcile per chapter prefix for a
  switched book, one book-wide reconcile otherwise. Work carries no flag; the
  conductor-analysis example is the work of a switched book.
- `docs/script-windows.md` states these rules where it said "separately
  negotiated". The window fixture's pinned digest of
  `conductor-snapshot.schema.json` follows the new optional field.
- `character-identity.json` gains `book_cases`; examples
  `character-identity/enable*` and `character-identity/head`; the identity
  snapshot example is the snapshot of a switched book; schema rejections for
  the payload, the result, the event and the flag. `tooling/validate.py`
  checks them.

Revised in contract round 6 (still the 1.2.0 proposal; `VERSION` unchanged):

- Window planning accepts version-2 inputs on operation version 1, by required
  features as `conductor.plan` does: version-2 segmentation and attribution
  under `cast.chapter_slice.v1`, bound by slice recomputation, and a version-2
  reading_book under `reading.block_language.v1`. This replaces the sentence
  of this same unreleased proposal that left version-2 planning to a future
  operation version. There is no operation version 2.
- The canonical sequence is the `conductor.plan` sequence of the four inputs
  under the same input features, including the split of a span at a language
  boundary. The plan key keeps its `semantics` string and formula, and no
  existing plan key changes.
- A `conductor.plan_window` request naming a version-1 reading_book must not
  require `reading.block_language.v1` (`invalid_input`, request and
  derivation-identity schemas). The plan key excludes required features, so
  for this operation the four references must determine the Script version.
  `conductor.plan` has no such rule.
- `script_fragment` version 2: identical to version 1 except that its `script`
  reference is version 2. The manifest version equals the version of its
  Script, which is the version of the reading_book; a version-1 reading with
  version-2 analysis keeps a version-1 Script and manifest. The schema file
  validates both versions.
- Adoption accepts a version-2 manifest when the Conductor advertises
  `reading.block_language.v1` on `conductor.plan_window` and the book's accepted
  reading is the version-2 reading_book it names; otherwise `unsupported`
  (feature), `invalid_input` (versions that do not agree) or `conflict` (stale
  basis).
- `conductor.voice_languages.v1` in window books: `set_voice_capabilities` is
  valid, `read_as` is set in the effective Script of each fragment, the head
  reports the policy, `read_as_by_chapter` is partial for a chapter that is not
  completely covered, and an effective Script may exceed `max_script_bytes` by
  its `read_as` members.
- Version-1 inputs, outputs and every existing vector are unchanged. A
  processor that advertises only `conductor.script_windows.v1` on
  `conductor.plan_window` answers `unsupported` to the new requests and stays
  conformant.
- `conformance/script-windows.json` gains `version_2_inputs`; examples
  `script-windows-language/`; schema rejections for the tokens and the
  manifest versions. `tooling/validate_script_windows.py` recomputes them.
- Not part of this round: character identity in window books, where the
  existing refusals stand, and Cast analysis planned by the Conductor in
  window books, which stays unspecified. A host that runs Cast itself and
  accepts the results with `accept_artifacts` supplies the analysis.

Revised in contract round 7 (still the 1.2.0 proposal; `VERSION` unchanged).
Each point below is a rule proposed after the first implementation of round 6
(Conductor 90123d2), where the text of round 6 was silent or its vectors and
its example disagreed with that implementation:

- `read_as_by_chapter`: under `supported`, one entry per chapter with an
  accepted Script or with current fragments, 0 included; otherwise empty. The
  text said "per chapter with an accepted Script" and the two validator
  formulas dropped zero entries; they now write them. Vectors `policy_cases`
  hold a zero entry for a window book and for a whole-Script book.
- `set_voice_capabilities` is valid before the first fragment as after it:
  recorded capabilities do not prevent a book from adopting a fragment, and
  the policy does not depend on the order.
- The head of a window book over a version-2 reading always reports
  `voice_language_policy`. Over a version-1 reading it reports it only once
  capabilities are recorded, so a version-1 window book in which nothing was
  recorded keeps the bytes it published before this proposal.
- `request_work` in a window book accepts `cast.chapter_slice.v1`,
  `reading.block_language.v1` and `conductor.voice_languages.v1` beside the
  tokens of 1.1.0 and the window token; any other token is `unsupported`.
  Vectors `request_work`.
- A chapter slice that does not recompute is `invalid_input` naming
  `dependency_mismatch`, in window planning and at fragment adoption; it is
  not the stale-basis `conflict`. Vectors `slice_mismatch`.
- Order of refusals at fragment adoption, which the text did not state:
  unsupported version or feature, versions that do not agree, the state of
  the book (stale basis, another plan key than the current coverage, overlap),
  then the content that needs the inputs read (a plan key that is not the key
  of the manifest's inputs among it). The validator put the wrong plan key
  before the stale basis; it now follows the Conductor. Vectors
  `adoption_order`.
- `examples/script-windows-language` is regenerated from Conductor 90123d2:
  the receipts, results and book events of its five commands (`open/`,
  `inputs/`, `cast/`, the adoption, `voice/`), the head and the cast snapshot
  it names are real output. The authored head had an empty cast and counted
  no character, binding, accepted artifact or work for a book whose covered
  lines name a candidate and whose voice case plans work. The adoption
  command now grants the source text, which the Conductor reads to verify the
  manifest's closure. The validator checks the chain of revisions, that the
  planning inputs were accepted, and that the published cast binds every
  candidate a covered line names.

- Book title (no feature token): optional top-level `reading_book.title`, the
  title as the source gives it (one line, no surrounding white space, at most
  300 code points), in both artifact versions. Nothing carried a book title
  before, so a host could only show the file name. Readers ignore it,
  projections keep it, `chapter_slice` does not carry it. A producer adds it
  only from an adapter version that says so, since it changes artifact bytes.
  `conformance/book-title.json` holds accepted and rejected values. Not yet
  covered by a vector: that a projection keeps the title.
- The end of a story in the bounded head: optional `head.playback_ended`,
  exactly `true` while playback holds no line because the last line of a
  chapter was heard through and nothing is left to play or to wait for after
  it; absent otherwise. Until now a head could not tell a finished book from
  one with no Script yet: both have a null place and null locators. Defined in
  `docs/script-windows.md`; the schema requires a null place and a null
  playback locator beside it. No feature token (a head without the member says
  what it said before) and nothing in the full snapshot, which keeps its
  released shape. `conformance/playback-end.json` holds the schema cases. Not
  yet covered by a vector: the state cases (never played, waiting for a plan,
  a chapter left out, hearing again); the Conductor's own tests hold them.

Deprecated in the 1.2.0 proposal (no shape, stored byte or request changes):

- `network_allowed` in the Conductor conditions carries no meaning: the
  Conductor stores and echoes it and never reads it, and consent to send work
  off the device belongs to the host. Schema descriptions, conductor-api.md
  and compatibility.md say so; removal waits for the next snapshot version.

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
