# Conductor public book API v1

This is a versioned application boundary, separate from processor `execute` and
from the conductor's private persistence implementation. Android and companion
composition adapters consume these schemas, never a database row layout.

| Public call | Response schema | Meaning |
|---|---|---|
| command(BookCommand) | conductor-receipt | Durable acceptance/rejection of one intention; not completion of its requested work |
| observe(book_id,cursor) | conductor-observation | One consistent public snapshot plus ordered retained book events |
| work(book_id) | conductor-work | Prioritized desired work under current conditions; not a granted executable Invocation |

The opt-in `conductor.script_windows.v1` proposal adds separate `head`, `page`
and `command_bounded` calls, snapshot-head version 3 and typed
`adopt_script_fragment`. See [Script windows](script-windows.md) for exact
bounded shapes, nonoverlapping out-of-order coverage and gap rules. These calls
do not truncate or reinterpret legacy responses. A book using fragments rejects
legacy observe/work as unsupported.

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
accepted. `request_work {scope,required_features}` names the features the
client relies on for the work it asks for: a token of a feature the book does
not have is `unsupported` and the command changes nothing
([window books](script-windows.md#work-features-in-a-window-book)). Public
errors use the seven normative protocol codes; a precise local reason may
remain in message text. Receipts are idempotent by immutable command
identity. Revisions and scoped take-adoption rules are in [protocol](protocol.md).

Known limitation: the `accept_artifacts` result `{accepted_artifacts,
utterance_count}`, and its book event, echo every artifact the book has
accepted so far, not those the command added. The list grows with the book:
about 240 KB per command at chapter 12 of a novel, returned to a host that
accepts each render request with this command. The schema is unchanged in this
release. The proposed direction is a result holding only what the command
added, negotiated by a feature token, so existing clients keep the full list.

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

`set_conditions` reports the device state the Conductor plans under. Work is
non-runnable while `thermal_state` is `critical` or `background_allowed` is
false. `power_connected` is recorded; no rule reads it yet.

`network_allowed` is deprecated and carries no meaning. The Conductor stores
and echoes it because the closed version-2 structures require it, and never
reads it: no plan, work view or result depends on its value. Consent to send
work off the device belongs to the host, which checks it before dispatch. Hosts
send `false`. The field is removed with the next snapshot version
([compatibility](compatibility.md)).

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
segment then mentions; then reconcile; then per chapter attribute, with the
chapter's speaker corrections as span-targeted `constraints` in slice mode.
Reconcile follows the book ([Character identity](#character-identity)). For a
book that is not switched there is one book-wide reconcile (`chapter_id` null)
over every chapter's mention set once all exist, and every chapter is
attributed against it. For a switched book, for each chapter N in reading order
there is one reconcile (`chapter_id` N) over the mention sets of chapters 1..N,
and N is attributed against its output; a chapter whose mentions are missing
holds back the reconcile and attribution of every later chapter. Chapter N's
keys then depend on nothing after N, so an edit in a later chapter neither
changes them nor schedules work for N (`conformance/slice-reconcile.json`,
`prefix_analysis`). Switching a book changes the wanted keys from the next
work view on: a result adopted for a key that is still wanted stays adopted,
and no result is converted. `ready` lists chapters whose four results are
adopted for the current text.

`adopt_analysis {operation_id,derivation_key,output,input_artifacts}` adopts a
result for a currently wanted key of that operation. The output must have the
mode's schema version and the request's chapter, its slice must recompute from
the accepted reading (or its reading_book equal it in whole-book mode), and its
links must equal the request's, `mention_sets` compared as a set. A key no
longer wanted or a slice that no longer matches is `conflict` and never
re-placed; a malformed output is invalid_input. Like adopt_take it may carry an
older expected_revision, the key being the guard; a second, different output for
an adopted key is `conflict`. It returns `{derivation_key,operation_id,output}`.

## Character identity

Character identity is a property of a book. A Conductor advertising
`conductor.character_identity.v1` can switch a book to the identity rules with
`enable_character_identity`. The rules below (I1–I12) apply to a book only once
it is switched; a book that is not switched keeps the 1.1.0 behaviour (see
*Switching a book* below). On a switched book the accepted characters are a
register the Conductor keeps, and Cast candidates are derived groupings it
recomputes whenever a reading, Script or the cast changes. The rules are
normative; `conformance/character-identity.json` states each as table cases,
including every threshold, and the switching rules as `book_cases`.

**Terms.** A *line* is a source range with a reading position: a candidate's
evidence mention resolved to its source Anchor (for version-2 mentions through
the slice rule of [protocol](protocol.md#chapter-sized-analysis-inputs); a
mention that does not resolve is no line), or an accepted character's anchor,
published or retained. A position is (chapter index in reading order, block
index in the chapter, byte offset); a line starts and ends at the positions of
its range ends. An *analysis* is one `cast_candidates` artifact; a *candidate*
is one of its `candidate_id`s as used by the accepted Scripts whose
`voice_assignment.cast_candidates` is that analysis. A candidate's *counted
lines* are, if it is used by one chapter N, its lines in chapters 1..N; if used
by several chapters (a book-wide analysis), all its lines. A candidate is
*description-only* when it has evidence and none of kind `name`; it is one
identity per chapter using it, and its counted lines are those in that chapter.
A grouping is *known at* the end of its last counted line. The *horizon* is the
end of the furthest utterance, in reading order, with heard evidence
(`heard_complete` or a nonempty heard range); a position is *reached* when it
is at or before the horizon, and nothing is reached before any heard line.

**Overlap** of line sets A and B is measured over the chapters in which both
have a line. In those chapters A has *a* lines, of which *a′* share a nonempty
byte intersection with a line of B in the same chapter (touching ranges do not
intersect); B likewise has *b* and *b′*. A *holds* B when a′ ≥ 1, b′ ≥ 1,
2a′ ≥ a and 2b′ ≥ b. Overlap is *strong* when a′ ≥ 2, b′ ≥ 2, 3a′ ≥ 2a and
3b′ ≥ 2b, or when a > 0, a′ = a and b′ = b. Between candidates holding one
character, the stronger has the larger (b′, a′), compared in that order.
Labels are compared *normalised*: whitespace runs become one space, leading and
trailing non-alphanumeric characters are removed, and the result is lowercased.

- **I1 Recognition by lines.** A candidate is an accepted character C only by
  an explicit binding of that candidate of that analysis (`accept_cast`, or a
  listener act on its identity), or when its counted lines hold C's anchors.
  Labels, candidate ids and voices never bind. Of the candidates of one
  analysis holding C, the strongest (then the earliest first line, then the
  candidate id) is C in the chapters both cover; another of the same analysis
  holding C in one of those chapters is *split* from C and has an identity of
  its own: the register entry follows its anchors.
- **I2 A tie binds neither.** A candidate holding two or more characters with
  equal greatest strength is none of them, and each tied pair is proposed. One
  holding C more strongly than D is C, and C–D is proposed.
- **I3 Existence.** An accepted character exists only by `accept_cast`, or when
  a derived identity is first heard (`record_playback` on one of its lines) or
  acted on (`set_voice`, a speaker correction naming it, `merge_characters`,
  `separate_characters`). It keeps the derived id.
- **I4 No automatic merge of accepted characters.** Only `merge_characters`
  makes two accepted characters one; evidence that they are is a proposal.
  `accept_cast` maps a candidate onto an existing character C only when its
  counted lines hold C and no other accepted character, when the same
  candidate of the same analysis is already bound to C, or with
  `confirmed_merge:true`; otherwise it is `invalid_input` naming
  `unconfirmed_merge`. Mapping to a new id a candidate whose lines hold an
  accepted character is `invalid_input`.
- **I5 Automatic merge only of unaccepted candidates, on strong evidence.**
  Named candidates nobody has accepted are taken in knowledge order (known-at,
  then analysis digest, then candidate id). Each joins the one identity known
  earlier with a member it strongly overlaps; one strongly overlapping members
  of two earlier identities joins neither. Candidates of one analysis never
  merge. A strong overlap with a candidate bound to an accepted character is a
  proposal.
- **I6 A later grouping never moves an earlier one.** A candidate's identity
  depends only on candidates known no later than it. The speaker of a line in
  chapter N therefore depends on nothing known after the end of N, and no
  identity depends on the horizon or on when it was computed.
- **I7 The horizon only grows.** It is derived from stored heard evidence;
  `set_listening_position` never moves it.
- **I8 Nothing beyond the horizon is published.** A proposal is known at the
  latest known-at of the groupings it rests on and is shown only once that is
  reached; its evidence lists only reached lines; a derived party's labels are
  only those named by its reached lines (an accepted party shows its published
  labels). What an accepted character publishes follows the horizon; see
  *Publication* below.
- **I9 A description-only identity stays in its chapter.** It is never bound,
  merged or proposed across chapters, except that a named candidate of another
  chapter whose lines hold its lines is proposed with it ("the girl" may be
  Anna). It is never party to a same-label proposal.
- **I10 Heard lines and heard voices are kept.** An utterance heard as
  accepted C speaks as C (following redirects) until a speaker correction says
  otherwise. A character keeps the voice its first heard line had unless the
  listener set one. A derived identity speaks in the voice suggested for its
  first line in reading order: one identity, one voice.
- **I11 No decision depends on input order.** Identities, proposals and every
  published value are functions of the sets of characters, candidates and
  lines and of the horizon (for publication, within the known limits stated
  under *Publication*).
- **I12 Answered questions stay answered.** A pair the listener separated is
  never proposed again, also after either is merged into another.

**Proposals.** Basis `shared_lines`: a candidate's lines hold or strongly
overlap both identities (I2, I4, I5, I9). Basis `same_label`: two identities,
at least one accepted and neither description-only, carry the same normalised
label; it is known at the latest, over its parties, end of the party's first
line naming the label (else its first line); a party without lines contributes
nothing, and two accepted characters are asked only if both have lines. Per
pair and basis the proposal known earliest counts.

**Publication (I8).** An accepted character's published anchors and labels
(snapshot `characters[].anchors` and `aliases`, cast_snapshot `anchors` and
`labels`) are one function of its lines, its labels and the horizon, used
whenever any of them changes, whatever the order in which analyses, acceptance
and heard lines came. Its *lines* are those it was accepted with (the counted
lines of the candidates of a derived identity when it was accepted, or of the
candidate an `accept_cast` entry maps to it) and the counted lines of the
candidates bound to it since. Its *labels* are the `accept_cast` labels the
host gave and the labels of those candidates. A line *names* a label when
its text and the label are equal normalised. Published are the lines
`accept_cast` published (known limits, below) and:

1. its lines that end at or before the horizon in a chapter before the
   horizon's chapter;
2. for each label, the earliest (in source order) line naming it that ends at
   or before the horizon;
3. while none of these lines names a label and the host gave no label, its
   earliest reached line, as a placeholder. A placeholder gives way, line and
   label, when a name is published, unless (1) publishes the line.

Its published labels are the host's, as given, then the other labels a
published anchor names, in the source order of the first anchor naming each;
while there are none, the texts of all its published anchors, in source order,
stand in. So a character
heard before the tag that names her is accepted with nothing to publish and
gains her name and that line when the tag's end is reached. The lines it was
accepted with recognise it (I1) whether published or not; lines published from
a candidate bound to it later are only shown and never used for recognition,
so no identity depends on when the horizon passed a line (I6).
`conformance/character-identity.json` (`publication_cases`) states this,
including an analysis arriving before and after the first heard line.

Known limits. `accept_cast` publishes what the host accepted: every line of
the mapped candidate (a description-only one's, in its first chapter) and the
labels they name, including lines beyond the horizon; a host that accepts a
candidate has read the analysis itself. Publication only grows, apart from a
placeholder giving way: when a later analysis finds, in the horizon's chapter,
an earlier line naming a label, or while none is named an earlier reached
line, the line published before stays published with it until the horizon
leaves that chapter, when (1) publishes both.

**Switching a book.** `enable_character_identity` has exactly the payload
`{}`. It is an ordinary BookCommand: the `expected_revision` guard, one
receipt, idempotent by immutable command identity, and one book event of type
`enable_character_identity` when accepted. It returns `{changed}` and its book
event has the same payload. `changed` is `true` when this command switched the
book and `false` when the book was already switched: a new command id on a
switched book is accepted under the ordinary revision and event rules and
changes nothing else. Retrying the command id that switched the book returns
its receipt, with `changed` `true`, and no second event. There is no command
to switch a book back; the register and the horizon only grow.

The command is refused, and nothing changes:

- by a Conductor that does not advertise the token: `unsupported`, as for any
  unadvertised command;
- on a window book, a book that has adopted a script fragment
  ([Script windows](script-windows.md)): `unsupported`, whatever its cast. A
  switched book in turn refuses `adopt_script_fragment` with `unsupported`, so
  no book is both. Both refusals stand until identity in window books is
  specified;
- on a book whose accepted cast cannot be converted (*Conversion* below):
  `conflict`.

**A book that is not switched** behaves exactly as under wire 1.1.0 for cast
acceptance, speakers and publication, whether or not its Conductor advertises
the token:

- `accept_cast` binds by candidate id, as the snapshot's `candidate_bindings`
  map states; no rule of this section refuses or confirms a mapping;
- no speaker id is derived (*Derived speaker ids* below);
- nothing is withheld by the horizon: *Publication* does not apply, and an
  accepted character shows the anchors and aliases 1.1.0 gives it;
- the snapshot carries neither `character_identity` nor `identity_proposals`;
- an `accept_cast` entry carrying `confirmed_merge`, whatever its value,
  `merge_characters` and `separate_characters` are refused with `unsupported`
  and change nothing;
- Cast analysis holds one book-wide reconcile
  ([Cast analysis](#cast-analysis));
- every 1.1.0 command, result, event and snapshot keeps its bytes.

**Conversion.** Switching a book that already has an accepted cast converts
that cast in the same command, under the rules above and no other:

- each accepted character becomes a register entry under its own id, with its
  voice and with its aliases as the labels the host gave. Its lines are its
  anchors at switching: they recognise it (I1) and stay published as lines
  `accept_cast` published (*Known limits*). A character without anchors is
  recognised only through its bindings;
- each binding in `cast_snapshot.bindings` is kept as the explicit binding of
  that candidate of that analysis (I1). From then on a candidate of another
  analysis is not that character through an equal candidate id; it is the
  character only when its counted lines hold the character's anchors;
- the horizon is what the stored heard evidence gives (I7), and heard lines
  and heard voices are kept (I10).

Nothing else is stored at switching: derived identities, proposals and
published values follow from the rules. The conversion takes each accepted
character as accepted by `accept_cast` on a switched book. I4 refuses a new id
for a candidate whose lines hold an accepted character, so a cast in which the
anchors of one accepted character hold those of another cannot be converted:
the command is refused as a whole with `conflict`, the book stays not switched
and nothing changes. The command can be sent again once the cast is repaired.
`book_cases` state the conversion on both sides of the *holds* threshold.

**Wire surface.** The token is capability only, advertised in the
`conductor.plan` features. It says that the Conductor can switch a book, not
that any book is switched. A client checks it before sending
`enable_character_identity`; a Conductor without it rejects that command, and
the commands and `confirmed_merge` below, as for any unadvertised command. A
client reads the book's `character_identity` flag before sending
`confirmed_merge`, `merge_characters` or `separate_characters` and before
relying on derived speaker ids. What follows describes a switched book.

- *Flag.* Snapshot version 2 has the optional field `character_identity`,
  present with the value `true` only on a switched book and absent otherwise.
  The bounded `head` ([Script windows](script-windows.md)) has the same field.
  A version-1 snapshot never carries it: as for selection and undo state, no
  automatic version-1 projection may be made of a switched book
  ([compatibility](compatibility.md)).
- *Derived speaker ids.* A snapshot utterance's `logical_character_id`, and a
  work item's `dependency_scope.logical_character_id`, may name a derived
  identity: an id that is neither in `characters` nor `narrator`/`unknown`.
  Effective Scripts keep naming candidates. A host may show and group lines by
  a derived id and name it in `set_voice`, a speaker correction value,
  `merge_characters` or `separate_characters`, which accept it under that id
  (I3), after which it is permanent. A host may not parse it, assume it
  survives a change of analyses (it may vanish or be replaced; naming one that
  is no longer current is `invalid_input`), or use it as an `accept_cast`
  `logical_character_id` (`invalid_input`). It has no published labels or
  anchors until accepted, apart from proposal party labels.
- *Bindings.* `cast_snapshot.bindings` holds one entry per analysis and
  candidate, ordered by `candidate_id` then `cast_candidates.sha256`; equal
  candidate ids of two analyses are a name, never a person, and may be bound to
  different characters. A host keys bindings by both. The snapshot's
  `candidate_bindings` map (by id alone) is a legacy projection and never
  authoritative on a switched book.
- *Redirects.* `merge_characters` appends `{from_logical_character_id,
  to_logical_character_id}` and rewrites every earlier redirect to the merged
  id, so a `to` id is always an accepted character, a `from` id never is, and
  one lookup resolves a stale id. The survivor takes the merged character's
  labels, anchors, bindings and heard lines; it keeps its own voice, taking the
  merged one's heard voice only if it has none.
- `accept_cast` entries may carry `confirmed_merge` (boolean, absent means
  false): I4.
- `merge_characters {logical_character_id, into_logical_character_id}`: both
  are resolved through redirects and accepted if derived (I3); the same
  character twice, `narrator`/`unknown`, or an unknown id is `invalid_input`.
  It returns `{logical_character_id, into_logical_character_id,
  affected_utterance_ids, finish_current_utterance, cast_snapshot}`, the ids as
  resolved and the utterances whose speaker or voice changed; a sounding take
  finishes its utterance.
- `separate_characters {logical_character_ids:[a,b]}`: two distinct ids,
  resolved and accepted as above; never proposed again (I12); no line changes
  speaker or voice. It returns `{logical_character_ids, cast_snapshot}`, the ids
  resolved, in request order.
- Their book events carry the result as payload.
- *Snapshot `identity_proposals`* is present, possibly empty, in every version-2
  snapshot of a switched book and absent from every other snapshot. It lists
  the reached
  proposals, one per pair (`shared_lines` preferred), ranked by basis
  (`shared_lines` first), then the number of heard parties (more first), then
  known-at, then the pair's ids, at most five. Each is `{parties, basis,
  label?, evidence}`: two parties `{logical_character_id, accepted, heard,
  labels}` ordered by id (`heard`: accepted and one of its lines heard);
  `label`, the normalised label, only for `same_label`; `evidence`, the anchors
  of the reached lines it rests on, by source range. Proposals are
  recomputed, never stored, and never become work. The bounded
  `identity_proposals` page collection of a book that is not switched is
  empty.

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
  with an accepted Script, so an app can tell the listener. Every such chapter
  has an entry, 0 when none of its utterances is read in the book language (a
  version-1 Script always counts 0); under `unsupported` and `unverified` the
  object is empty.
- `unsupported`: the book language itself is not advertised. No voice work is
  planned and `missing_languages` is `[book_language]`, so the listener picks
  another voice.
- `unverified`: no matching capabilities are recorded (`voice_languages` null).
  Nothing is withheld and no `read_as` is set; Voice may still fail
  `unsupported`.

`text_languages` lists every language of the accepted reading. After
`set_profile` the policy is recomputed for the new profile, and is `unverified`
when the recorded capabilities do not advertise it.

A window book follows the same rules, fragment by fragment
([Script windows](script-windows.md#voice-languages-and-read_as)): the command
is valid there, the bounded `head` reports the policy, and `read_as` is set in
the effective Script of each adopted fragment. `read_as_by_chapter` then counts
covered utterances only, so for a chapter that is not completely covered it is
partial; a chapter with current fragments has its entry, 0 included. The
command is valid before the first fragment as after it, and recorded
capabilities do not prevent a book from adopting one. The head of a window
book over a version-1 reading reports the policy only once capabilities are
recorded; over a version-2 reading it always does.

## Local C/JSON adapter

conductor-local-call and conductor-local-response describe the versioned local
binding. Calls have schema_version, action and action-specific typed fields;
store_path is optional host-local configuration (required for execute and
command_bounded), never a portable request field or derivation identity.
Database paths remain local C arguments. Success wraps a typed response in
`{ok:true,result:...}`; failure is `{ok:false,error:...}`. Consumers own and free
returned C buffers using the adapter's published ownership functions; they
exchange JSON, never Rust object layouts.

### Host housekeeping (`conductor.forget_book.v1`)

A Conductor advertising the capability-only token `conductor.forget_book.v1` on
`conductor.plan` (never on `conductor.plan_window`, and never accepted in a
request's `required_features`) exposes two closed local-adapter actions for
host lifecycle management and artifact-store garbage collection:

- `forget_book` (`{schema_version:1,action:"forget_book",book_id,store_path?}`):
  deletes all persisted rows belonging to the nonempty `book_id` (`books`,
  `book_readings`, `book_events`, and `receipts` for that book) in a single
  transaction, leaving every other book untouched. Because the artifact store is
  host-owned and shared across books and model packs, the Conductor deletes no
  store objects. Forgetting a book not held by the database changes nothing and
  succeeds with `forgotten:false`, making retries safe. Returns
  `{book_id,forgotten,rows:{books,book_readings,book_events,receipts}}`, where
  `forgotten` is `true` iff `rows.books > 0`.
- `referenced_digests` (`{schema_version:1,action:"referenced_digests",store_path?}`):
  scans the remaining database rows (states, readings, events, receipts) and
  returns `{sha256:[string]}` containing every 64-lowercase-hex digest named
  there, sorted ascending and deduplicated. It names every artifact digest still
  referenced by remaining books and may also include non-artifact 64-hex digests
  (such as derivation keys). A host reclaiming unreferenced objects in its
  artifact store retains every object whose digest appears in this list.

### Unheld model assets (`conductor.unheld_model_assets.v1`)

Under the capability-only token `conductor.unheld_model_assets.v1` (advertised
on `conductor.plan`, never on `conductor.plan_window`, and never accepted in
`required_features`), a Conductor verifying artifact closures (across
`accept_artifacts`, `adopt_script_fragment`, and `adopt_take`) accepts an
absent model asset on its pinned reference when all of the following hold:

- `schema_id` is `"whisperbook.model_asset"` and `media_type` is not
  `"application/json"`;
- the reference is explicitly granted in `input_artifacts` (otherwise
  `artifact_not_granted`);
- the full `ArtifactRef` matches an entry in the book's pinned profile
  `model_assets`;
- the object file is absent from the local artifact store (for example, when
  synthesis or attribution ran on a remote host).

When the model asset object is present in the local store, it is verified as
usual.
