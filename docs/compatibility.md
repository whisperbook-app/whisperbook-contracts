# Evolution and interoperability

Wire versions use SemVer. 1.0.0 is the initial baseline and 1.1.0 the current
release; this tree is the unreleased proposal for 1.2.0, whose additions are
described below. A consumer accepts the
same major with known operation/artifact versions and supported required
features. A newer minor is not evidence that new semantics are understood.
Unknown required semantics, operation versions or artifact versions are typed
unsupported errors. Major changes require explicit negotiation.

Operation payloads, events, profiles and conductor/execution commands are closed
objects so misspelled or undeclared semantic fields fail validation. The only
open settings objects are exact adapter-owned profile/render settings: their
own implementation validates keys and values and rejects unknown semantics.
The generic schema does not claim model-specific validation.

Artifact top-level objects allow unknown **optional descriptive** metadata so
old consumers can use known required fields. Nested established structures are
closed. A new required field, changed meaning/unit, removed field or changed
nested structure requires a new artifact schema_version. Optional artifact
metadata may not change existing semantic behavior. Required behavior changes
must be negotiated, never smuggled through an ignored metadata field.

Wire 1.1.0 adds the Conductor commands `set_chapter_selection` and
`undo_correction`. Their feature tokens are `conductor.chapter_selection.v1` and
`conductor.undo_correction.v1`. A Conductor advertises these and
`conductor.snapshot.v2` in its existing `conductor.plan` capability `features`.
Clients require the appropriate token before sending either command, and
require snapshot-v2 support before consuming a version-2 snapshot. A higher
wire minor alone grants no such support. An unsupported command or snapshot
version fails with `unsupported`; it is never silently ignored or downgraded.

Snapshot version 2 introduces required semantic state `chapter_selection`,
correction-record `active` and accepted-character `anchors`. Its version is independent of the observation,
receipt and local-call envelope versions, which remain 1. The exact legacy
snapshot structure is retained in `conductor-snapshot-v1.schema.json`, while
`conductor-snapshot.schema.json` validates both versions. Existing version-1
snapshots migrate privately to version 2 with `chapter_selection:null` and
every existing correction `active:true`; existing characters without verified
source evidence use `anchors:[]`. A host must establish compatible
snapshot support through capabilities or an explicitly pinned binding before
opening the application boundary. No automatic version-1 projection may omit
selection or undo state from a book that uses these semantics.

Pending removal: `network_allowed` in the Conductor conditions (the
`set_conditions` payload and event, its result, and the snapshot) is deprecated
in 1.2.0. It never had defined semantics and no Conductor rule reads it. It
stays required in the closed version-1 and version-2 structures, so no stored
byte or existing request changes. A future snapshot version drops it, with the
`set_conditions` payload negotiated in the same step.

Proposed wire 1.2.0 adds the following. None changes an existing operation
version, an existing version-1 artifact, or the meaning of a request that does
not use it.

| Token | Advertised by | Meaning |
|---|---|---|
| `cast.chapter_slice.v1` | cast.segment, cast.mentions, cast.attribute | Required: payload names `chapter_slice` instead of `reading_book`; outputs are segmentation/mentions/attribution version 2 |
| `cast.chapter_slice.v1` | conductor.plan | Required: accepts version-2 segmentation and attribution and binds them through slice recomputation |
| `cast.chapter_slice.v1` | conductor.plan_window | Required: accepts version-2 segmentation and attribution and binds them through slice recomputation, as conductor.plan |
| `reading.block_language.v1` | document.prepare | Required: emits reading_book version 2 with block and in-block language tags |
| `reading.block_language.v1` | conductor.plan | Required: accepts reading_book version 2; emits Script version 2 with one text language per utterance |
| `reading.block_language.v1` | conductor.plan_window | Required with a version-2 reading_book, and only then: emits Script version 2 and `script_fragment` version 2 over the conductor.plan sequence |
| `reading.block_language.v1` | voice.prepare | Required: accepts Script version 2; render language is `read_as`, else the utterance language |
| `grants.dereferenced.v1` | any operation | Capability only, never required: accepts grants of the operation's dereferenced set |
| `conductor.cast_analysis.v1` | conductor.plan | Capability only: commands `set_cast_processor`, `adopt_analysis`; work `analysis` |
| `conductor.voice_languages.v1` | conductor.plan | Capability only: command `set_voice_capabilities`; `voice_language_policy`; `read_as` in effective Scripts |
| `conductor.character_identity.v1` | conductor.plan | Capability only: command `enable_character_identity` switches a book to identity rules I1–I12. On a switched book only: `accept_cast` `confirmed_merge`; commands `merge_characters`, `separate_characters`; snapshot and head `character_identity`; snapshot `identity_proposals`; derived speaker ids; one reconcile per chapter prefix |
| `conductor.utterance_anchor.v1` | conductor.plan | Capability only, never required: optional exact current covered utterance anchor on bounded page requests; resolved filtered cursor and explicit anchor_missing reset |
| `conductor.forget_book.v1` | conductor.plan | Capability only, never required: local C/JSON adapter actions `forget_book` and `referenced_digests` for transactional per-book row removal and host artifact-store reclamation |
| `conductor.unheld_model_assets.v1` | conductor.plan | Capability only, never required: during closure verification (`accept_artifacts`, `adopt_script_fragment`, `adopt_take`), accepts an absent, explicitly granted non-JSON `whisperbook.model_asset` matching a full pinned profile `model_assets` `ArtifactRef` (still verified when present) |
| `cast.candidate_gender.v1` | cast.reconcile | Required: outputs cast_candidates version 2, with a gender per candidate and the storyteller's gender |

The `conductor.script_windows.v1` proposal adds the required token on the new
`conductor.plan_window` v1 operation, producing `script_fragment` v1 and Script
v1 from a version-1 reading_book. The same token on `conductor.plan` is
capability-only for fragment adoption
and separate head/page/command_bounded calls, with explicit snapshot-head v3
negotiation. [Script windows](script-windows.md) defines the complete opt-in
surface. It changes no legacy Script/plan/snapshot/work/synthesis or identity
semantics. A window book rejects old observe/work. Version-2 inputs are
accepted on the same operation version under the two required features in the
table. A processor that does not advertise them on `conductor.plan_window`
answers `unsupported` to a request that requires them and stays conformant
with version-1 inputs; language information is never downcast.

A request naming `chapter_slice`, and a conductor.plan or conductor.plan_window
request naming version-2 segmentation or attribution, must require
`cast.chapter_slice.v1`; a conductor.plan or conductor.plan_window request
naming a version-2 reading_book and a voice.prepare
request naming a version-2 Script must require `reading.block_language.v1`.
The request and derivation-identity schemas enforce these rules, so a request
that omits the token is invalid_input everywhere, and an old processor given a
valid request answers `unsupported` through feature checking. A
conductor.plan_window request naming a version-1 reading_book must not require
`reading.block_language.v1`, under the same schemas: its plan key excludes
required features, so the four references must determine the Script version
([Script windows](script-windows.md#version-2-inputs)). conductor.plan has no
such rule, and the plan key formula and every existing plan key are unchanged.
Clients check the
capability-only Conductor tokens before sending the commands, as for 1.1.0.
`conductor.forget_book.v1` and `conductor.unheld_model_assets.v1` are
capability-only tokens advertised on `conductor.plan` (never on
`conductor.plan_window`, and never accepted in `required_features`); both are
strictly additive and leave existing 1.1.0 and 1.2.0 requests, commands,
snapshots and artifact bytes unchanged.

The new artifact `chapter_slice` and the version-2 artifacts are advertised
through `input_schema_versions` and `output_schema_versions` as usual.
Consumers that only read an artifact need no token: they advertise its version
2 once they accept it (document.reconcile and whole-book Cast analysis for
reading_book; cast.reconcile, cast.attribute and cast.describe for mentions)
and otherwise reject it as `unsupported`. A host must not request version-2
output from a producer whose downstream consumers have not advertised that
version. Once accepted, a version-2 reading_book can appear in Conductor
snapshots as `reading`; snapshot clients check its `schema_version`.

`conductor.character_identity.v1` changes nothing for a client that does not
negotiate it. The token says that the Conductor can switch a book to the
identity rules; it switches none. A book is switched only by the command
`enable_character_identity`, and a book that is not switched behaves as under
1.1.0 for cast acceptance, speakers and publication, on a Conductor that
advertises the token as on one that does not: bindings are by candidate id, no
speaker id is derived, nothing is withheld by the listening horizon, analysis
work holds one book-wide reconcile, and every 1.1.0 command, result, event and
snapshot keeps its bytes. Its commands, `confirmed_merge` and the optional
snapshot fields `character_identity` and `identity_proposals` are new;
`confirmed_merge`, `merge_characters` and `separate_characters` are refused
with `unsupported` on a book that is not switched.

What a switched book does differently is stated by `character_identity: true`
in its snapshot and its bounded head: utterances may name derived speaker ids
that are not in `characters`, some cast mappings that 1.1.0 accepts are refused
(I4), publication follows the listening horizon, and analysis work holds one
reconcile per chapter prefix. Switching is one way. A host that switches a book
must not give that book to a client that cannot handle these, and no automatic
version-1 projection may be made of it, as for selection and undo state above.
The command is refused on a window book, and a switched book refuses
`adopt_script_fragment`, until identity in window books is specified
([Conductor API](conductor-api.md#character-identity)).

Slice-mode grouping in `cast.reconcile` ([protocol](protocol.md#reconciling-chapter-slices))
belongs to `cast.chapter_slice.v1` and has no token of its own. Version-2
mention sets exist only under this unreleased proposal, so no released output
changes; reconcile over version-1 sets keeps its bytes; the input version is in
the payload references, hence in the derivation key, so a slice-mode result is
never confused with a whole-book one. A token would add identity only between
builds of the proposal itself. Correctness does not depend on the grouping
either: the Conductor recognises people by their lines (I1), so a processor
that groups less yields more proposals, never a wrong identity.

`cast.candidate_gender.v1` ([protocol](protocol.md#voices-by-gender)) changes
no version-1 artifact and no request that does not require it. Without the
token `cast.reconcile` keeps its version-1 bytes and keys; with it the output
is cast_candidates version 2, with the same candidate ids, so bindings and
evidence matching carry over. voice_library version 2 is a host artifact and
needs no token. Consumers advertise the versions they read, as for the other
version-2 artifacts: `voice.suggest` (both), `cast.attribute` and
`cast.describe` (cast_candidates), the voice operations whose dereferenced set
holds a library (voice_library), and a Conductor that accepts either through
`accept_artifacts`, `accept_cast` or a voice assignment's closure. A host
requires the token only when every one of these that will meet the version-2
artifacts accepts them. `voice.suggest` applies one rule to every version
pair, and with version-1 inputs that rule is the 1.1.0 one, so its existing
outputs keep their bytes.

Capability profile entries may add `languages` and `features`; entries without
them keep their 1.1.0 meaning (all operation languages, no per-entry feature
claim), so every existing capability document stays valid. `chapter_slice` is
closed; every slice the normative projection produces already validates, so
no digest changes. `cast_candidates.mention_sets` is now ordered by digest; all
published examples and fixtures already were. Voice work items gain an optional
`required_features`, omitted when empty, so 1.1.0 work documents are unchanged
and an old client meets the field only for requests it could not send correctly.

Existing whole-book requests remain valid and keep their keys, and full
transitive grant closures remain valid grant sets. Results computed in
whole-book mode are not converted: a host adopting slices reruns analysis per
chapter once, after which unrelated chapter edits stop invalidating segmentation
and mentions. Version-1 reading books migrate to version 2 by relabelling, with
no language tags, which means every block is in the book language; that is a
new artifact digest, not a byte-preserving relay. Tagging languages later is a
new Document derivation.

An old consumer retains original stored artifact bytes and reference metadata.
Parsing/re-serializing known fields can produce another digest and is not a
byte-preserving relay. No Unicode normalization is implicit. An added optional
field changes artifact content identity even when known semantics remain
compatible. Derivation keys include their actual referenced content identities.
Known request semantics and exact provenance remain explicit; compatibility
does not promise old/new model quality or deterministic stochastic output.

The fixtures exercise old/new minor metadata, required-feature acceptance and
rejection, unsupported major/artifact versions, canonical-byte retention,
Unicode offsets and typed structural rejections. Each processor/host repository
owns and executes its own runtime conformance tests against this data. The
contracts repository validates its schemas, examples and mathematical vectors
only; it is never a common executable test runner or authored runtime package.

Normative encoding references: [JSON Schema 2020-12](https://json-schema.org/draft/2020-12)
and [RFC 8785 JSON Canonicalization Scheme](https://www.rfc-editor.org/rfc/rfc8785).
