# Conductor public book API v1

This is a versioned application boundary, separate from processor `execute` and
from the conductor's private persistence implementation. Android and companion
composition adapters consume these schemas, never a database row layout.

| Public call | Response schema | Meaning |
|---|---|---|
| command(BookCommand) | conductor-receipt | Durable acceptance/rejection of one intention; not completion of its requested work |
| observe(book_id,cursor) | conductor-observation | One consistent public snapshot plus ordered retained book events |
| work(book_id) | conductor-work | Prioritized desired work under current conditions; not a granted executable Invocation |

Every response envelope has `schema_version:1`. Observation contains snapshot,
events, cursor and reset_required. Snapshot has its own schema_version and typed
book revision, accepted artifact references, source/reading/script projections,
accepted characters/bindings, corrections, utterances, playback, conditions and
readiness. Known nested structures are closed; unknown top-level optional
**descriptive** snapshot/work metadata may be ignored. A new required meaning or
unit requires a new API/schema version. Local implementations may keep extra
private state internally; its accidental serialization does not establish an
API clients should consume.

Wire release 1.1.0 adds snapshot `schema_version:2` for persisted chapter
selection and correction activity. Snapshot version 1 retains its original
shape for legacy consumers; see [compatibility](compatibility.md) for explicit
feature negotiation and migration. Schema version 2 requires
`chapter_selection:null|[string]`, `active:boolean` on every correction
record, and `anchors:[Anchor]` on every accepted character value. These fields
carry required semantics, never ignorable metadata. Character anchors retain
verified immutable source evidence for accepted Cast identities. An empty array
is legal for explicitly created identities without verified source evidence;
it must not be presented as a grounded model discovery. Legacy persisted
characters migrate with empty anchors rather than fabricated evidence.

The unused draft `conductor-view` schema is deprecated and now aliases the real
`conductor-snapshot`. The old single readiness string was never the live API.
Applications consume `conductor-observation` for the complete observe response.

Under the proposed wire 1.2.0 feature `reading.block_language.v1`
([compatibility](compatibility.md)), snapshot `reading` may be a version-2
reading_book; clients check its `schema_version`. An utterance's
`voice_binding.language` is its render language, the `language` of the
synthesis identity behind `wanted_key`: `read_as` when present, else the
Script utterance language, and for a version-1 Script the voice-library
language. This settles, without a new snapshot version, what the field always
held: every book a 1.1.0 Conductor can produce has a version-1 Script, for which
render and voice-library language coincide, so no existing value changes. A
different value appears only in books whose reading is version 2, which a
client already detects from `reading.schema_version`. The text language is in
the Script (`script_refs`); the voice's own language is in its library entry.

## Readiness, selected audio and listening

Each snapshot.utterances entry has an accepted logical_utterance_id, its current
script_utterance_id/chapter_id/block_id/range, original_text and effective text,
logical_character_id and effective voice binding, inclusion/variant, semantic
and wanted identities, placement epoch, optional render_request, adopted_take,
prior_takes, alternatives, heard_ranges and heard_complete. Ranges in text use
half-open UTF-8 byte offsets. Heard ranges map an exact Take digest to ordered
half-open decoded sample-frame pairs. Heard evidence does not transfer to a
new text/audio identity automatically.

An adopted take binds exact Take/audio/timing refs, wanted_key, sample count,
rate, channel count and semantic_text_sha256. Nullable fields are explicit null;
they are not empty strings or absent objects. A chosen take is ready only while
its wanted_key matches current desired work. An active playback take may remain
pinned through its utterance boundary after a correction changes future work.
No model-generated take is auto-adopted just because execution completed.

readiness is an array with one entry per utterance: status skipped, ready or
missing_audio; timing_ready and heard_complete booleans; wanted_key and
placement_epoch. contiguous_ready_utterances counts playable included utterances
from the current position until the first missing one. It is not a count of
all background jobs. Playback contains intent playing/paused, nullable logical
utterance and active_take, sample_frame, plus derived can_play and
finish_current_utterance in snapshots. An accepted command may report the core
Playback value without those two derived observations.

## Corrections and source preservation

Correction records contain the original typed correction, current placement and
placement_history. A placement has status attached/unplaced/ambiguous, block_id
and range; the latter fields are null for unresolved placements. Unresolved
corrections remain durable. Accepted text corrections produce a new immutable
ReadingBook projection with optional typed fields projection_of, correction_ids
and correction_map. correction_map entries identify correction_id, block_id,
reading_range, original_reading_range and immutable source Anchor. The normal
source_map continues to map unchanged exact bytes; edited replacement text is
accounted for explicitly by correction_map. Original source snapshots and raw
text remain retained. Voice can verify effective Script text against this
projected reading artifact without hidden string overrides.

`undo_correction` has exactly `{correction_id:string}`. It targets an existing
active correction in the same book, marks it inactive, and retains its original
correction, anchor, current placement and placement history. Unknown or already
inactive IDs return `invalid_input` without changing state. The usual immutable
command identity still makes retrying the same accepted command idempotent.
Effective projections are rebuilt from the retained immutable base and active
corrections in original application order; deactivating one correction must not
erase other active corrections. Inactive corrections do not apply during later
reanchoring or replay. Redo is an ordinary `correct` command with a fresh
correction ID. Undo returns `{correction_id,affected_utterance_ids,
regeneration_pending}` and its book event has that same payload. Affected wanted
identities/readiness are recomputed; currently playing audio follows the
existing finish-current-utterance boundary rule. This contract does not promise
byte-identical model regeneration.

## Persisted chapter selection

`set_chapter_selection` has exactly `{chapter_ids:[string]}`. The array is the
complete persisted included-chapter set, with unique nonempty IDs. Every ID
must exist in the accepted ReadingBook; validation does not depend on Scripts
already being ready. Unknown IDs reject the whole command as `invalid_input`.
An empty array means no chapters; `snapshot.chapter_selection:null` means all
chapters under legacy behavior. Array order is not narration order: the accepted
ReadingBook determines order. New chapters after a reading update are included
only under the legacy-null policy or if explicitly selected by a later command.

Selection survives process restart and is independent of `request_work.scope`.
An utterance is effectively included only if its chapter is selected and its
active inclusion corrections permit it. Chapter selection cannot erase those
corrections or make an excluded utterance eligible merely by requesting broader
work. Readiness, work intentions, playback eligibility and export preparation
use effective inclusion; excluded chapters remain visible for review. The
command returns `{chapter_ids,affected_utterance_ids,finish_current_utterance}`
and its book event has the same payload. The returned chapter list is the
persisted selection; affected IDs identify changed effective inclusion. An
already active playback take may finish its utterance boundary.

## Commands, events and work

A receipt contains command_id, book_id, accepted, revision, event_cursor, typed
result and an error on rejection. A rejected result is null. An accepted result
is one of the exact shapes in conductor-command-result; no arbitrary object is
accepted. Public errors use the seven normative protocol codes; a precise local
reason may remain in message text. Receipts are idempotent by immutable command
identity. Revisions and scoped take-adoption rules are in [protocol](protocol.md).

Book events have cursor, revision, type and a payload typed to that exact command
type. Event cursors belong to the book observation stream, not processor
attempt.sequence. reset_required is explicit when retention expired or a cursor
is beyond the current log; the returned consistent snapshot permits recovery.

Work has schema_version, book_id, revision, runnable, ordered work intentions,
render_dependency_order and descriptive note. Each intention pins logical and
script-local utterance IDs, wanted_key/semantic_key, key_phase semantic/realized,
placement_epoch, priority, operation/version, exact typed prepare/synthesize
payload, profile and bounded dependency_scope. A host constructs an Invocation
and the `input_artifacts` grants of the operation's dereferenced set
([protocol](protocol.md#explicit-dependencies-and-scope)) before dispatch, with
exactly the item's `required_features`. An item names them whenever the request
needs any, for example `reading.block_language.v1` for a version-2 Script, and
omits the field when there are none. A work intention is not authorization to
enumerate the artifact store. The prepare
phase has no final audio key yet; after realization the exact synthesis key
controls adoption. Thermal/background conditions can make work non-runnable
without losing accepted intentions.

## Cast analysis

Under `conductor.cast_analysis.v1` the Conductor plans Cast analysis; a host
that orchestrates Cast itself and accepts results with `accept_artifacts`
remains valid and never sends these commands. `set_cast_processor
{profile,capabilities}` pins the Cast profile and that processor's `describe`
output: `capabilities` validates as capabilities, its adapter_id and
adapter_version equal the profile's, and the profile is an advertised entry of
cast.segment, cast.mentions, cast.reconcile and cast.attribute; otherwise
invalid_input. It returns `{analysis_mode}`:

- `chapter_slice` when segment, mentions and attribute advertise
  `cast.chapter_slice.v1` (on the pinned entry, if it lists `features`),
  `chapter_slice` version 1 input, version-2 segmentation input for mentions and
  attribute, and version-2 output; and reconcile and attribute accept mentions
  version 2;
- otherwise `whole_book` when all four advertise the accepted reading_book
  version as input (and, for mentions and attribute, segmentation version 1);
- otherwise `unavailable`: nothing is planned and work lists
  `missing_input_versions`, for example a version-2 reading with a processor
  that advertises neither slices nor reading_book version 2.

The mode is recomputed when the reading changes. Work then carries
`analysis:{mode,requests,ready}`. Each request is `{chapter_id|null,
derivation_key,request}`, where `request` is a complete Request with its
`required_features` and grants (the dereferenced set when the operation
advertises `grants.dereferenced.v1`, otherwise the closure), dispatchable
unchanged; every artifact it names is in the store when work returns. Requests
are wanted analysis without an adopted result, in dependency order: per chapter
segment then mentions; one book-wide reconcile over every chapter's mention set
once all exist; then per chapter attribute, with the chapter's speaker
corrections as span-targeted `constraints` in slice mode. `ready` lists
chapters whose four results are adopted for the current text.

`adopt_analysis {operation_id,derivation_key,output,input_artifacts}` adopts a
result for a currently wanted key of that operation. The output must have the
mode's schema version and the request's chapter, its slice must recompute from
the accepted reading (or its reading_book equal it in whole-book mode), and its
links must equal the request's, `mention_sets` compared as a set. A key no
longer wanted or a slice that no longer matches is `conflict` and never
re-placed; a malformed output is invalid_input. Like adopt_take it may carry an
older expected_revision, the key being the guard; a second, different output for
an adopted key is `conflict`. It returns `{derivation_key,operation_id,output}`.

## Voice languages

Under `conductor.voice_languages.v1`, `set_voice_capabilities {capabilities}`
records the `describe` output of the pinned Voice adapter (same adapter_id and
adapter_version, pinned profile advertised by voice.prepare and
voice.synthesize; otherwise invalid_input) and returns
`{voice_language_policy}`. The voice languages are the languages of the pinned
profile entry, else its operation's, for both operations. The policy, also in
work and in snapshot version 2 as optional `voice_language_policy`, is
`{status,book_language,text_languages,voice_languages,missing_languages,
read_as_by_chapter}`:

- `supported`: the book language is advertised. Each Script version 2
  utterance whose language is not advertised gets `read_as` equal to the book
  language in the effective Script; `read_as_by_chapter` counts them per chapter
  with an accepted Script, so an app can tell the listener.
- `unsupported`: the book language itself is not advertised. No voice work is
  planned and `missing_languages` is `[book_language]`, so the listener picks
  another voice.
- `unverified`: no matching capabilities are recorded (`voice_languages` null).
  Nothing is withheld and no `read_as` is set; Voice may still fail
  `unsupported`.

`text_languages` lists every language of the accepted reading. After
`set_profile` the policy is recomputed for the new profile, and is `unverified`
when the recorded capabilities do not advertise it.

## Local C/JSON adapter

conductor-local-call and conductor-local-response describe the versioned local
binding. Calls have schema_version, action and action-specific typed fields;
store_path is optional host-local configuration (required for execute), never a
portable request field or derivation identity. Database paths remain local C
arguments. Success wraps a typed response in `{ok:true,result:...}`; failure is
`{ok:false,error:...}`. Consumers own and free returned C buffers using the
adapter's published ownership functions; they exchange JSON, never Rust object
layouts.
