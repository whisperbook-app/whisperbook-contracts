# Bounded Script windows and book reads (1.2.0 proposal)

This opt-in vertical slice adds `conductor.plan_window` operation version 1 and
`conductor.script_windows.v1`. It does not change `conductor.plan`, any existing
Script, synthesis identity, source chapter, Cast analysis, character identity,
publication horizon, language policy, legacy snapshot or database layout.
This is an unreleased contract, not a claim of implementation or phone acceptance.
The window feature does not enable `conductor.character_identity.v1` or its
identity/publication-horizon rules. Those rules apply only to a book switched
by `enable_character_identity`
([Conductor API](conductor-api.md#character-identity)). Until identity in
window books is specified, a book that has adopted a fragment refuses that
command and a switched book refuses `adopt_script_fragment`, both as
unsupported; a window book therefore keeps the existing binding acceptance and
publication behavior.

## Negotiation and inputs

A processor advertises the new operation, its exact profiles, input versions,
`script_fragment` v1 and `script` v1 outputs, and the required feature token on
that operation and its supporting profile entries. A Conductor exposing the
book commands/reader below also advertises the token in `conductor.plan`
features (the existing book capability discovery surface). Clients check it
before using those calls. A valid plan_window request must require the token;
omission is invalid_input, an unsupported required token/profile/version is
unsupported. Never forward this planning token to Voice or synthesis identity.

The closed payload has the four complete original references `reading_book`,
`segmentation`, `attribution`, `voice_assignment`, exactly one of
`start_ordinal` or `cursor:{plan_key,ordinal}`, and optional `max_utterances`
(default and maximum 64, minimum 1) and `max_script_bytes` (default and maximum
131072, minimum 1). Defaults are operational defaults: generic request identity
still hashes the actual closed payload, so omitted and explicit defaults need
not have equal request keys. With version-1 inputs the operation emits an
ordinary Script v1. Version-2 inputs are accepted on this same operation
version under required features ([below](#version-2-inputs)); no language
information is discarded or downcast. Optional semantic inputs of
conductor.plan are deliberately absent; supplying constraints, context,
pronunciations or accepted_cast to this operation is invalid_input, never ignored.

The dereferenced set is the four payload references, plus profile model assets.
Dependency equality, header, full-ref grants, canonical JSON, byte length and
hash checks are unchanged. Without `grants.dereferenced.v1` the host supplies
the transitive closure as before; with it the direct set suffices. This is not
permission to omit validation of any byte the processor reads.

### Version-2 inputs

Operation version 1 also accepts version-2 inputs under two required features,
by the rules of `conductor.plan` ([compatibility](compatibility.md)). There is
no operation version 2.

- Under `cast.chapter_slice.v1` it accepts version-2 segmentation and
  attribution. Each names a `chapter_slice` instead of the reading_book and is
  bound by recomputing the slice of its chapter from the payload `reading_book`
  ([protocol](protocol.md#chapter-sized-analysis-inputs)), as `conductor.plan`
  does. A slice that does not recompute is `invalid_input` naming
  `dependency_mismatch`, like any input link that does not match. The slice is
  not dereferenced and need not be granted.
- Under `reading.block_language.v1` it accepts a version-2 reading_book.

A request naming a version-2 segmentation or attribution must require
`cast.chapter_slice.v1`. A request naming a version-2 reading_book must require
`reading.block_language.v1`. A request naming a version-1 reading_book must not
require `reading.block_language.v1`. The request and derivation-identity
schemas enforce the three rules, so a request that breaks one is invalid_input
everywhere. `conductor.script_windows.v1` stays required on every request.

The third rule belongs to this operation only. `conductor.plan` emits a Script
version 2 under that token whatever the version of the reading_book, and its
derivation key holds the required features. `plan_key` excludes them, so for
window planning the four references must determine the Script version.
Requiring `cast.chapter_slice.v1` with version-1 segmentation and attribution
stays valid: the token changes no output byte.

A processor that does not advertise one of the two features on
`conductor.plan_window` answers unsupported to a request that requires it,
through ordinary feature checking. A Conductor that advertises only
`conductor.script_windows.v1` on this operation, with version-1 inputs and
outputs, is fully conformant and needs no change. A processor that accepts
version-2 inputs advertises the tokens on the operation and its profile
entries and version 2 of those inputs in `input_schema_versions`; for
`reading.block_language.v1` it also advertises versions 1 and 2 of `script` and
`script_fragment` in `output_schema_versions`.

## Exact sequence, cursor and byte limit

The canonical sequence is exactly the sequence conductor.plan produces from
these four inputs under the same required input features
(`cast.chapter_slice.v1`, `reading.block_language.v1`): chapter block order,
then ascending byte ranges. For version-1 inputs it is the sequence of ordinary
version-1 conductor.plan, as before. For a version-2 reading it includes the
split of a span at a language boundary: one utterance per language run, each
with its own id, language and pause ([payloads](payloads.md), `script`).
Validate the entire input semantics as for full planning
(including unknown/duplicate decisions, overlaps, references and voice bindings)
even when the bad row lies outside the requested window. Output selection must
not turn an invalid full plan into a successful partial one. Implementations may
stream validation; they need not construct a full Script before selecting rows.

`plan_key` is the lowercase SHA-256 of RFC 8785 bytes of exactly:

```json
{"semantics":"whisperbook.conductor.plan_window.v1","inputs":{"reading_book":"<full ArtifactRef>","segmentation":"<full ArtifactRef>","attribution":"<full ArtifactRef>","voice_assignment":"<full ArtifactRef>"}}
```

The strings above stand for objects, not string encodings of references. Limits,
cursor, grants, execution/attempt IDs and producer profile are excluded. The
versioned semantics fix this sequence; outputs from different implementations
must satisfy that same sequence. The `semantics` string and the formula are the
same for version-2 inputs. This is sound because the four full references
determine which input features a valid request requires
([above](#version-2-inputs)), hence the sequence and the Script version: equal
references never yield two sequences, and an input of another version is
another reference. No existing plan key changes.
The ordinary request key still pins the
operation profile and required features. Cursor `plan_key` must equal the
recomputed value (else conflict); its ordinal is the next canonical utterance
index. `start_ordinal` addresses that same sequence without a prior cursor,
allowing explicit distant requests. An ordinal greater than total is invalid_input.

Select the longest contiguous prefix beginning there that fits both limits.
`max_script_bytes` measures the entire RFC 8785 UTF-8 Script artifact the
operation emits, whatever its version, including
its fixed metadata, not characters or just text. Every selected utterance is
byte-identical to its full-plan row: same chapter/span/block/range-derived id,
text, speaker, global Cast/assignment references, voice and pause, and in a
Script version 2 the same language. Never split,
retag, renumber, skip a large utterance or invent a chapter to make it fit.
A window may end between two parts of a span that the full plan split at a
language boundary; the parts are never merged, or split further, to fit. Like
conductor.plan, this operation never emits `read_as`.
If even one next utterance and the metadata cannot fit, return resource_exhausted
and no successful empty partial window. A too-small limit for the fixed empty
Script also returns resource_exhausted. An empty canonical sequence at ordinal 0,
or an explicit ordinal equal to total, may emit an empty final Script if it fits.

The emitted Script is a frozen rendering carrier for this explicit set of
utterances. Completeness is asserted only by the `script_fragment` manifest,
never by an ignored extension on the Script. The manifest's version equals the
version of the Script it binds, which is the version of the reading_book. A
version-1 reading_book yields a Script v1 and a `script_fragment` v1, also when
segmentation and attribution are version 2. A version-2 reading_book yields a
Script version 2 and a `script_fragment` version 2, which is identical to
version 1 except that its `script` reference is version 2. One plan key
therefore never yields two manifest versions.
The manifest binds the four inputs, plan_key,
original chapter_id, half-open `[start_ordinal,end_ordinal)`, total_utterances,
Script reference and status. Its Script's four refs equal `inputs` exactly.
Status is `final` iff end equals total, with next_cursor null; otherwise status
is `partial` and next_cursor is exactly `{plan_key,ordinal:end_ordinal}`.
Nonempty remaining work must make progress. A final tail is not complete chapter
coverage. Clients MUST route plan_window outputs through manifest adoption below, never
submit their inner Script through legacy accept_artifacts. Once a chapter is in
window mode, whole-Script replacement is unsupported; a known emitted/supplied
fragment-inner Script ref is also refused by the legacy path. There is an
explicit compatibility limit: before any manifest/known-inner association, an
ordinary bare Script, of either version, has no marker identifying its
producer. Its acceptance
continues to follow legacy rules. This feature does not promise universal
pre-manifest identification or silently revalidate every legacy Script as a
whole-plan result. A host ignoring the routing rule cannot obtain partial-coverage
semantics by sending an unmarked Script.

Both artifacts are emitted and durably available before completed. The completed
output_refs are `[script_fragment_ref,script_ref]` in that order. Result coverage
is complete only for start 0 and end total; all other windows are partial.
Completion means this bounded request completed, not that the book is complete.

## Passages

Under the required feature `conductor.passages.v1`, on `conductor.plan` and on
`conductor.plan_window`, the canonical sequence has one utterance per passage:
one speaker's consecutive sentences in one block, said in one take. A neural
voice says each take with falling energy, so a sentence said alone sounds cut
off. Start from the sequence the same four references give without the token,
in its order. A row joins the passage of the row before when all of these hold:

- both rows are in the same block;
- they have the same `speaker_kind`, `candidate_id` (or none), `voice_id`, and
  in version 2 the same `language`;
- the row starts at the byte where the row before ends;
- the passage, from its first row's start to this row's end, stays within 400
  bytes.

A span longer than 400 bytes stays alone, as without the token. A passage
spans the union of its rows' ranges, so its `text` is that slice of the block.
A passage of one row is that row, unchanged. A passage of several rows has the
id `u-` and the first 24 hex digits of the SHA-256 of the RFC 8785 bytes of
`{"chapter":chapter_id,"spans":[span ids in order, each once],"block":block_id,"range":range}`.
Its `pause_after_ms` is the last row's: 250 at a span's end, 0 at a language
cut inside a span.

Under the token the plan key's `semantics` is
`whisperbook.conductor.plan_window.v2`, with the same four inputs, so a cursor
or manifest of one sequence never binds the other. The token selects the
semantics; the other required features stay outside the key. Fragment adoption
reads which sequence a manifest binds from its `plan_key`. Without the token
nothing above changes. Vectors: `conformance/script-windows.json`, `passages`.

## Fragment adoption and gaps

`adopt_script_fragment {fragment,input_artifacts}` uses the existing immutable
BookCommand/receipt/revision transaction rules, including expected_revision.
The manifest and inner Script must be granted, available and fully verified,
with their required validation inputs; extra grants do not change semantics.
The Conductor validates exact input links and canonical sequence/interval,
ordinary Script structure of the manifest's version, accepted reading
placements, Cast acceptance and
scoped voice bindings just as for ordinary Script acceptance. Unsupported
versions/features reject. A malformed manifest/content is invalid_input;
bytes/ref/canonical mismatches are integrity_failure; a manifest whose input
basis is stale against current accepted reading/analysis/voice assignment is
conflict. Scope validation is against that chapter's currently selected plan
inputs; no ambient worker completion selects them. An unscripted chapter may
establish this basis from valid accepted inputs; another plan_key cannot replace
that still-current basis merely by arriving. A reading/analysis/assignment
change explicitly invalidates the old coverage basis before replacement.
Adopting a window into a chapter already represented by a complete legacy Script
is conflict in this vertical slice; existing legacy chapters/takes are retained.

Manifests from [version-2 inputs](#version-2-inputs) follow the same rules, with
these additions and no other change to this section:

- A Conductor accepts a `script_fragment` version 2 only if it advertises
  `reading.block_language.v1` on `conductor.plan_window`, and a manifest whose
  inputs name version-2 segmentation or attribution only if it advertises
  `cast.chapter_slice.v1` there. Otherwise the command is rejected as
  unsupported, like any unsupported version or feature. The same tokens in its
  `conductor.plan` features do not say this: there they are about whole Scripts.
- Version-2 segmentation and attribution are bound to the accepted reading by
  slice recomputation, as in planning. A slice that does not recompute is
  `invalid_input` naming `dependency_mismatch` here too: it is an input link
  that does not match, not a stale basis, which is about the references the
  manifest names against those the book accepted.
- A manifest whose version is not the version of the Script it binds, or whose
  Script version is not the version of its reading_book, is malformed:
  invalid_input. The schema states both for version 2. The version-1 schema
  does not pin the version of its reading_book, so for version 1 the second is
  a semantic check.
- A version-2 manifest is adopted only into a book whose accepted reading is
  the version-2 reading_book it names. Sent to a book whose accepted reading is
  another one, for example a version-1 reading, it is conflict by the
  stale-basis rule above.
- A chapter's plan basis is one plan key, and one plan key has one Script
  version, so one chapter never mixes manifest versions.

Order of refusals. A manifest can fail several of these checks at once. The
refusal is then the first of this order:

1. `unsupported`: a manifest or input version, or a feature, the Conductor does
   not have. Decided from the references the manifest names.
2. `invalid_input`: versions that do not agree (the manifest, its Script, its
   reading_book). Decided from the manifest alone.
3. `conflict`: the state of the book. A stale basis, a plan key other than the
   one of the chapter's current coverage, an overlap with that coverage.
4. `invalid_input`: the content, which needs the inputs read and the interval
   recomputed. A `plan_key` that is not the key of the manifest's `inputs`,
   an input link that does not match, an interval or a Script that is not the
   canonical one.

So a manifest whose plan key is wrong is `conflict` when its inputs are not the
book's, or when the chapter has coverage under another key, and `invalid_input`
otherwise: when its inputs are the book's and nothing in the chapter's coverage
stands against it. Unequal versions are `invalid_input` whatever book the
manifest is sent to. A version-1 manifest follows the same order.

Disjoint windows may arrive out of order. Exact already-adopted manifest refs
are idempotent: a new command adds zero utterances; retrying the original command
ID returns its exact original receipt with no extra revision/event. Any other
overlap with current accepted intervals is conflict, including a differently
partitioned window over equal text. Rejection changes no accepted placements,
takes, histories, receipts of other commands or coverage. Immutable output
artifacts may already exist, as under existing command behavior.

Merge by the existing logical source-placement identity, not fragment index.
Preserve realized request/key, adopted and prior takes, heard ranges and
corrections when effective scoped inputs match. Every placement retains the
exact effective Script reference to use for prepare; a single latest Script per
chapter is insufficient. Reading updates invalidate stale coverage without
erasing retained source/old Script/take/correction evidence. Fragment adoption
retains the existing heard-identity preservation rules. The proposed character
identity/horizon rules never apply to it: a switched book refuses fragments
(see the rule at the top of this document).

The result/event is `{fragment,chapter_id,plan_key,accepted_through,
total_utterances,coverage_complete,added_utterance_count}`. `accepted_through`
is the end of the contiguous covered prefix from zero. `coverage_complete` is
true only when the union covers `[0,total)`; it says nothing about available or
heard audio. `final` alone never makes it true. New-command duplicates follow
ordinary accepted-command revision/event rules with added_utterance_count 0.

An explicit seek may target an accepted far window without crediting any gap.
Automatic playback, contiguous-ready counting and completion stop at the next
uncovered interval, even if later windows/chapter audio are ready. At such a
boundary playback waits for planning; it must not mark the chapter completed or
advance to the next selected chapter. A chapter page's `ready` requires complete
coverage plus matching takes for every effectively included placement. Selection,
inclusion, finish-current-utterance, thermal/background policy and scoped stale
take rejection keep their existing semantics. Export must prove complete intended
coverage and exact takes, or explicitly export a declared partial selection;
this feature does not add a Voice export API or permit a partial Script to be
reported as complete chapter/book export.

## Voice languages and `read_as`

`conductor.voice_languages.v1`
([Conductor API](conductor-api.md#voice-languages)) applies to a window book by
the rules it states for a whole-Script book; only what follows is specific to
windows. `set_voice_capabilities` is valid in a window book, and the optional
`head.voice_language_policy` reports the policy.

- The command is valid before the first fragment as after it. Recorded
  capabilities are no reason to refuse a fragment, the first one included, and
  the policy does not depend on the order of the two.
- The head of a window book over a version-2 reading always reports the
  policy: `unverified` while no matching capabilities are recorded, as a
  whole-Script book does. The head of a window book over a version-1 reading
  reports it only once capabilities are recorded, and carries no
  `voice_language_policy` until then. A version-1 window book in which nothing
  was recorded therefore publishes what it published before this proposal,
  byte for byte, the rule a book that is not switched to character identity
  follows for its own bytes. While the head carries no policy, nothing is
  withheld and no `read_as` is set.

- Under a `supported` policy the rule for `read_as` applies to each utterance
  of a version-2 window Script. The Conductor sets it in the effective Script
  of that utterance's fragment, the Script its placements retain for prepare
  ([above](#fragment-adoption-and-gaps)). The manifest and the Script the
  planner emitted keep their bytes.
- `read_as_by_chapter` counts covered utterances only, in chapters with an
  accepted Script or adopted fragments. For a chapter that is not completely
  covered the count is partial: it is the number of utterances planned so far
  that are read in the book language, not the number the chapter holds, and it
  can grow with a later adoption. Under `supported` it has one entry per
  chapter with an accepted Script or with current fragments, 0 included; a
  chapter whose coverage was invalidated has none until a fragment of its new
  plan is adopted. Under any other status it is empty.
- The effective Script of a fragment may exceed the `max_script_bytes` of its
  request, and the 131072-byte cap, by its `read_as` members. The limit is
  defined on the planner's output. Voice reads the effective Script from the
  store; it is never delivered through a bounded reply.
- Under an `unsupported` policy no voice work is planned, as for a whole-Script
  book, and the `work` page is empty.

## Work features in a window book

`request_work {scope,required_features}` names the features the client relies
on for the work it asks for ([Conductor API](conductor-api.md#commands-events-and-work)).
A window book accepts the tokens of the features it has: those of 1.1.0
(`conductor.chapter_selection.v1`, `conductor.undo_correction.v1`,
`conductor.snapshot.v2`), `conductor.script_windows.v1`, and since version-2
inputs `cast.chapter_slice.v1`, `reading.block_language.v1` and
`conductor.voice_languages.v1`. Any other token is `unsupported` and the
command changes nothing: an unknown one, and the token of a feature a window
book does not have, `conductor.cast_analysis.v1` and
`conductor.character_identity.v1` among them.

## Bounded local reader

The local C/JSON envelope remains schema_version 1. New actions are `head`,
`page`, and `command_bounded`; exact shapes are in
`conductor-window-reader.schema.json`. They all require negotiated
conductor.script_windows.v1. Existing observe/work and snapshot v1/v2 are
unchanged for whole-Script books. Once any chapter uses fragments, legacy
observe/work return typed unsupported, including after restart. They must never
flatten fragments, truncate arrays, drop selection/undo semantics or masquerade
as snapshot v2. Unknown requested snapshot versions return unsupported.

`head {book_id,snapshot_versions:[3],max_bytes?}` explicitly offers snapshot
versions the client understands (a nonempty unique version list); version 3
must be offered or the call returns unsupported. It returns snapshot version 3,
view_type conductor.book_head: revision/cursor, immutable source/reading/Cast
refs, cast_revision, profile, playback, playback_locator, planning_locator,
conditions, selection mode, counts, contiguous readiness,
book language and optional negotiated voice_language_policy
([when a window book reports it](#voice-languages-and-read_as)). It carries no
ReadingBook/Script DOM or unbounded collection. A null selection remains `all`;
`explicit` means each chapter page row's selected flag is authoritative, including
an empty selected set. Counts and all pages describe that same accepted state.
Unopened reading has language `und` (a descriptive unknown, never a render tag).
The head's cast_snapshot_ref is available in the store and names the exact
accepted public Cast projection, retaining the existing publication rules.

`page {book_id,revision,collection,chapter_id?,cursor?,max_items?,max_bytes?}`
returns view_type conductor.book_page, schema_version 1. An absent or null
chapter_id means no chapter filter. Its collections are:

| Collection | Exact row and order |
|---|---|
| chapters | chapter_id, title, block_count, selected, coverage, ready; accepted reading chapter order |
| reading_blocks | chapter_id, exact reading block, that block's complete source_map; reading chapter/block order |
| utterances | `{utterance:<complete snapshot-v2 utterance>,script:<effective frozen Script ref>,ordinal}`; chapter/canonical ordinal order |
| readiness | existing complete readiness row; same utterance order |
| characters | `{logical_character_id,character:<complete existing accepted character>}`; logical id order |
| candidate_bindings | exact cast_snapshot.bindings row with candidate_id, logical_character_id and full cast_candidates ref; candidate_id then analysis digest order |
| corrections | complete existing correction record, including active and placement history; durable application order |
| events | complete existing typed book events; increasing event cursor |
| work | complete existing voice work intention; increasing priority then logical id; also required page.runnable |
| fragments | full adopted manifest refs; chapter, start, end, digest order |
| accepted_artifacts | full accepted references in existing acceptance order |
| identity_proposals | existing reached proposals in their normative order, never unpublished evidence |
| analysis_requests | existing analysis.requests rows in dependency order |
| analysis_ready | existing analysis.ready rows in reading order |

In a chapter's coverage row plan_key is null for legacy/unscripted chapters;
total_utterances is null until a valid plan establishes its total. complete means
coverage only. A full legacy Script establishes complete coverage; an unscripted
chapter does not. `ordinal` is within the chapter's complete canonical sequence,
not the fragment's local index. Uncovered stale historical placements remain
retained privately and are not published as current covered utterances.
A Script reference in an utterance row and a manifest reference in a fragments
row may be version 2; clients check `schema_version`.
Chapter filters are valid only for chapters, reading_blocks, utterances,
readiness, work, fragments, analysis_requests and analysis_ready.

head.playback_locator is null when no current covered playback placement exists;
otherwise it is exactly `{chapter_id,ordinal,utterance_offset}`. ordinal is the
chapter canonical ordinal, while utterance_offset is the index of that row in
the **global unfiltered current covered utterances collection** at head.revision.
With only [4,6) adopted, ordinal 4 has offset 0; after also adopting [0,2), it
has offset 2; filling the gap makes its offset 4. A restarting client can request
the unfiltered utterances page with cursor.offset=utterance_offset, collection
utterances, chapter_id null and that head revision. Never use the chapter ordinal
as a covered page offset or credit the missing intervals as heard/ready. The
revision-bound cursor resets normally if another adoption changes those offsets.

head.planning_locator is required and nullable, with exactly
`{chapter_id,ordinal}` when present. It exposes the authority's persisted pending
planning target, including when playback.logical_utterance_id and
playback_locator are null at an uncovered gap. Choose the target in this order:

1. The exact persisted waiting gap, only if its chapter exists in the current
   accepted ReadingBook and is selected, its plan basis is active/current, and
   `0 <= ordinal < total_utterances` is genuinely uncovered by that basis.
2. Otherwise, the explicitly persisted pending chapter at ordinal 0, only if
   that chapter exists in the current accepted ReadingBook and is selected.
   This includes an unplanned chapter or a chapter whose old plan was invalidated;
   an old waiting ordinal must not survive as a current-plan coordinate.
3. Otherwise null. Do not substitute the first chapter, a Java-visible/cached
   chapter, an event-derived position, or the coverage frontier.

The ordinal belongs to the chapter's canonical plan sequence. It is a planning
priority, never a covered-row offset, source anchor, authorization, or credit for
coverage, ready audio or heard text. For example, with [0,64) and [256,320)
covered, a saved waiting gap at 64 remains 64 after restart. An explicit covered
seek at 256 clears that pending cue; when playback later waits at 320, the
planning locator is 320 even though the contiguous coverage frontier remains
64. Filling a gap and resuming a covered placement clears the planning cue;
playback_locator then identifies the covered row. A pending next chapter without
an established plan starts at 0. Removed or excluded pending chapters yield null.

Like all head fields, this is derived from the same accepted revision without
mutating playback, coverage or heard evidence. Null means no authoritative
pending target, not that the chapter/book is complete. Subsequent planning and
adoption retain their existing exact-input/revision checks. A missing required
field is not equivalent to null: clients consuming this unreleased head-v3
contract must detect an incompatible producer instead of guessing a resume point.

head.playback_ended is optional and, when present, is exactly `true`. It says
that the story stands at its end, which neither locator can say: both are null
in a book with no Script yet, at an uncovered gap and at the end alike. It is present
when all three hold at head.revision, and absent otherwise:

1. playback.logical_utterance_id is null;
2. the authority has recorded a chapter as heard through, which it does when
   the last frame of the last line of a chapter is credited by
   `record_playback` on the line playback holds;
3. going on from its persisted marks (the pending chapter if any, else the
   chapter after the last one heard through), no selected chapter has a line to
   play, a gap to wait at or a Script to wait for.

So a book never played is not at its end, however much of it is ready. A book
waiting for the next chapter's plan is not at its end. A chapter left out by
the chapter selection does not hold the end back. Lines skipped on the way do
not prevent it: the mark is about where playback stands, not about how much
was heard. `set_listening_position` gives playback a line again and removes the
member; reaching the end again restores it. The member survives a restart, as
it is derived from persisted state alone. With it present,
playback.logical_utterance_id and playback_locator are null (the schema
requires this); planning_locator is not constrained by it.

The member belongs to the head of this proposal and is published for whole and
windowed books alike. It has no feature token: a head without it says exactly
what a head said before, so a client must read its absence as "not known to be
at its end", never as "not at its end", unless it knows the Conductor publishes
it. The full snapshot keeps its released shape and does not carry it.

Candidate-binding rows retain both candidate id and full analysis ref as
proposal provenance. On a book switched to character identity
([Conductor API](conductor-api.md#character-identity)), whose head carries the
optional `character_identity: true`, the pair identifies the binding and the
legacy id-only map is not authoritative. On a book that is not switched,
binding acceptance keeps the existing by-ID rules;
`conductor.script_windows.v1` alone does not strengthen identity semantics.
 Other uses are
invalid_input. The no-filter order remains deterministic. Reading blocks retain
source ranges/maps and language fields; reading text never becomes a fake Script.

The structured cursor is `{book_id,revision,collection,chapter_id:null|string,
offset}`. For events offset is the last delivered event cursor (rows are strictly
after it); without a cursor start at compacted_through. For other collections it
is the zero-based next row index, initially 0. All cursor scope fields must match
the request and cursor.revision must equal request.revision, else invalid_input.
No cursor is a source identity or permission to access a different book.

If current revision differs, return its revision with reset_required true,
reset_reason revision_changed, empty items, has_more false and next_cursor null.
An expired event cursor or cursor beyond the collection returns events_compacted
or cursor_ahead in the same reset shape; never silently start over or clamp.
The client discards its partial collection and obtains a new head. Every
successful nonreset page uses one consistent accepted revision. Retained event
cursor expiry remains explicit. A page with has_more true supplies the next
scope/revision-bound cursor; exhaustion has next_cursor null. Pagination does
not imply completion of missing chapter coverage.

## Exact utterance anchors

The separately negotiated, capability-only `conductor.utterance_anchor.v1` is
advertised on `conductor.plan.features`, the existing book-API discovery surface.
A client must check it before sending `page.anchor_logical_utterance_id`.
The token is never a processor request.required_features entry, never forwarded to
Voice, and does not change Script/synthesis identity. Stage execution requiring
this book-only token returns unsupported. Without the selector, page responses
keep their existing exact shape and omit resolved_cursor.

The optional selector is a nonempty logical utterance id, valid only for
collection utterances and mutually exclusive with cursor. The normal book_id,
revision, optional chapter filter, item limit and byte limit still apply.
Within the same consistent accepted revision, resolve the id only among the
requested book's currently covered utterance rows matching that filter, using
the same row eligibility and order as the ordinary utterances page. An included,
ready or heard-only search is not substituted: an excluded/skipped row may still
be a current covered row. Never search another book or resurrect stale historical
placements that are no longer in the current covered collection.

A successful anchored page starts with that exact row, retaining its complete
ordinary row shape. It adds resolved_cursor, the existing full PageCursor with
book_id, revision, collection utterances, normalized chapter_id and the actual
**filtered covered-row offset** at which this page starts. This is not the
chapter's canonical ordinal. Normal next_cursor, if any, follows the returned
rows; subsequent requests use that cursor without the anchor selector.
An anchored success must include resolved_cursor, even on its last page.
Ordinary unanchored responses and every reset response omit it, rather than
returning null or inventing an offset.

A missing id, an id only in another book/chapter filter, or a no-longer-current
covered placement returns reset_required true, reset_reason anchor_missing,
empty items, has_more false and next_cursor null. A stale requested revision
returns revision_changed before resolving the anchor, even if the id is also
missing. These resets retain the ordinary response scope/current revision and
have no resolved_cursor. The client obtains a fresh head instead of guessing a
row from the canonical ordinal, scanning earlier chapter pages or using a
one-row lookbehind. A malformed selector/cursor combination or selector on
another collection is invalid_input; an unadvertised anchor capability is
unsupported. Lookup does not mutate listening position, inclusion, coverage,
ready audio or heard evidence.

The unchanged item and full UTF-8 response byte budgets include resolved_cursor
and all other envelope fields. The first anchor row must fit intact; otherwise
resource_exhausted is returned. Never drop it to fit a later row, exceed a byte
cap, or return a successful empty anchored page. Authored scope, gap, reset,
negotiation and envelope-budget vectors are in
`conformance/utterance-anchor.json`.

## Response budgets

max_items defaults/caps at 64 (minimum 1). max_bytes defaults/caps at 131072
(minimum 4096). For head, page and command_bounded, max_bytes counts the full
actual UTF-8 success response including `{ok:true,result:...}`, JSON metadata,
commas and cursors. Bounded successes use RFC 8785 encoding, so the budget is
unambiguous across implementations. Pack the longest ordered row prefix fitting
both budgets; account for the real has_more/next_cursor envelope when measuring.
Never return an empty nonreset page with has_more true. If the head, a single
indivisible row, or acknowledgement cannot fit, return resource_exhausted;
never truncate text, anchors, histories or return false exhaustion. The same
budgets cover work and events. No full snapshot may be built/serialized merely
to slice its response; this bounds wire/Java delivery, not native process RSS.

## Bounded command acknowledgement

`command_bounded {command,store_path,max_bytes?}` executes the exact original
BookCommand, with unchanged command hash, expected-revision guard, durable
receipt and replay behavior. It publishes `command_receipt` v1 containing
`{schema_id,schema_version,receipt:<complete original receipt>}` to CAS, and
returns only view_type conductor.receipt_ref with command/book ids, accepted,
revision, event_cursor, receipt_ref and an error summary for rejections.
The summary keeps the original error code/retryable flag; message may be a
bounded diagnostic (at most 512 Unicode scalars), with the complete original
message/result preserved by receipt_ref. The wrapper is not the ordinary receipt
schema and never sets a fake accepted result to null. Clients needing result
collections use head/pages; they do not materialize the full receipt in Java.

Artifact publication must succeed before reporting a successful acknowledgement;
its bytes are derived from the durable original receipt. Failure must not turn
an uncommitted command into accepted state. If delivery fails after commit,
retrying the identical command returns the same durable receipt/reference and
never reapplies its effects, as for other response delivery failures. Oversized
preexisting receipts remain readable as artifacts without returning their bodies
through this bounded call. The C ABI ownership functions remain unchanged.

## Acceptance boundary

`conformance/script-windows.json` and tooling/validate_script_windows.py contain
authored Unicode specification vectors, not an SDK or processor implementation.
They cover full-plan ID equality, fixed windows, byte limits, distant adoption,
gaps/overlaps/stale bases, duplicates, retained evidence, cursor resets, unknown
features and unchanged legacy artifacts. Under `version_2_inputs` they cover a
language-tagged reading whose span splits at a language boundary, windows equal
to the full-plan rows, a byte limit inside the split, slice-bound analysis over
a version-1 reading, the plan keys, the version-2 manifest, the refused
redundant token, negotiation and adoption refusals, and `read_as` with its
partial count; then the policy each kind of book reports with its zero
entries, the work features of a window book, the order of refusals at
adoption and the slice that does not recompute.
`examples/script-windows-language` holds the receipts, events and head of a
real Conductor replaying that flow. Each independent repository owns its
runtime conformance tests. Actual first speech and peak Java/native memory must
be measured with real interfaces before claiming phone acceptance. Voice v1.1
still may load the full ReadingBook/assignment; this contract changes no Voice
operation and does not promise constant native working memory. No shared store,
SQL layout, scheduler, implementation dependency or cache is prescribed.
