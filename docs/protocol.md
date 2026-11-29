# Wire protocol (1.2.0, unreleased proposal)

## Boundary and ownership

Processors expose `describe` and `execute` through a library interface and CLI.
`execute --store PATH` reads one Invocation JSON value on stdin and writes one
Event JSON object per line on stdout. Diagnostics go to stderr. `--store` is a
host-local adapter detail; paths never occur in portable request/profile
identity. Host layout for this first CLI adapter is `STORE/objects/SHA256`.
A library adapter provides equivalent scoped input access, verified atomic
output writes, cancellation and resource limits. Separately released native
libraries never exchange Rust layouts or trait objects as an ABI.

Document owns capture/extraction/reading projection and reconciliation
proposals. Cast owns segmentation, mentions, candidate proposals, attribution
and character-description proposals. Voice owns voice suggestions, intended
engine text, synthesis, exact-media timing and export encoding. Conductor owns
accepted book revisions, logical character/utterance IDs, corrections, voice
assignments, scoped desired work and take adoption. Companion owns its durable
execution ledger, worker leases, fencing, transfer and controls. Android owns
native lifecycle, playback/notifications, platform conditions and composition.
Processor execution never reads conductor or host databases.

## Content and computation identity

An ArtifactRef is the complete tuple `schema_id, schema_version, sha256,
media_type, byte_length`; digests are 64 lowercase hex characters. JSON artifacts
contain schema_id and schema_version and are stored as exact RFC 8785 JSON
Canonicalization Scheme bytes, encoded UTF-8, with no trailing newline. SHA-256
is computed on those stored bytes. Text and media artifacts are exact bytes,
without parsing, normalization or re-encoding. `source_bytes` and `audio_bytes`
are byte artifacts: they have reference metadata but no JSON wrapper schema.
A hash collision never authorizes replacing existing bytes. Reads check hash,
length and declared media/schema metadata; malformed JSON or a different
schema identity is integrity_failure. Media byte validation belongs to its
owning adapter. Object names do not grant access.

Reject duplicate JSON object keys, nonfinite numbers, lone UTF-16 surrogates,
and integers outside [-9007199254740991,9007199254740991] before canonicalization.
JCS does not apply Unicode normalization. Examples in `examples/` are readable
JSON with synthetic references; they are not stored artifact bytes. Exact
canonical stored-byte examples are in `conformance/{en,fr}/objects/`.

The **request digest** is SHA-256 of JCS bytes of the entire `request`, including
its grant list. It binds a durable execution ID to one immutable request.
For operations other than voice.synthesize, the **derivation key** is SHA-256 of JCS bytes of the projection
`{operation_id,operation_version,payload,execution_profile,required_features}`.
For this projection only, required_features is sorted lexically and deduplicated;
other arrays retain their declared order. The schema is
`derivation-identity.schema.json`. Profile identity includes exact adapter ID,
version, ordered model asset references and every output-affecting setting.
Undeclared seed, realization version or engine configuration cannot influence
semantic output. Runtime caches are permitted when they do not add semantic
inputs. Hardware/runtime observations may be recorded in provenance without
promising numerically identical results.


Synthesis uses `synthesis-identity.schema.json` instead: operation_id/version,
engine_text, language, voice_binding {engine_id,preset_id,model_assets}, exact
execution_profile, output_settings, context, variant_id and sorted unique
required_features. output_settings contains every render_request.settings key
except reserved profile_hash/effective_key identity helpers. Absent context is
normalized to an empty array. `language` is the render language:
`render_request.language`, which is the Script utterance `read_as` when present
and its `language` otherwise. Setting `read_as` therefore changes the key, and
retagging the text language alone does not while the render language is
unchanged (vector `text-language-retag-read-as`). Script/whole-book hashes, realized-map provenance,
script-local utterance_id and display voice_id are excluded. Exact engine preset
and asset digests identify the effective voice. Hosts keep accepted logical
utterance IDs stable across unrelated Script updates. The derivation vectors
prove that changing an unrelated chapter or display alias preserves the key,
while changing actual text/voice/settings/context/variant changes it.

Artifact digest, derivation key, execution_id, attempt_id, logical character ID,
logical utterance ID, variant_id and take_id are different identities. A
variant_id changes requested regeneration; a stochastic attempt can produce
another take without changing a derivation key. Multiple valid takes remain
immutable; the conductor selects one. No same-key determinism or first-worker
book-adoption guarantee is claimed.

## Explicit dependencies and scope

A request names typed payload references and `input_artifacts` grants. A
processor dereferences (reads the bytes of) only its operation's
**dereferenced set**, stated per operation in [payloads](payloads.md#dereferenced-references),
plus the execution profile's model assets. Before execution it validates that
each of them is granted as a full matching tuple. A reference nested inside a
granted artifact that the operation does not dereference is compared, copied or
recorded by value only: it need not be granted or transferred, and its absence
from the store is not an error. A reference contained in an authorized artifact
never grants its target. An adapter must not enumerate unrelated store objects,
query a host library database, or read undeclared chapters or model files. A
denied dereferenced reference is invalid_input; mismatched existing
bytes/metadata is integrity_failure. Missing authorized content is unavailable.
Extra grants are allowed and are not semantic inputs merely because they are
present. Every reference in an output names another output of the same
execution or a dereferenced input, so verifying outputs needs nothing else.
A worker transfers only granted objects, never an entire book library/store.

An operation that advertises the capability token `grants.dereferenced.v1` in
its `features` accepts any grant set containing its dereferenced set. The token
is never placed in `required_features`. Without it a host grants the transitive
closure of the payload references, as in 1.1.0; that superset stays valid for
every processor. `conformance/dereferenced-grants.json` shows a slice-mode
cast.attribute request whose grants hold no other chapter's slice.

Coverage `partial` means incomplete evidence/work, never permission to erase
omitted source content. Complete book revisions enumerate ordered slices,
source snapshots and reconciliation maps. A partial result must describe known
source_ranges/missing_ranges where available; absence of a future slice is not
proof that a book is complete. Hosts retain old source/revision artifacts needed
for correction reconciliation, active takes, in-flight work and export snapshots.

## Chapter-sized analysis inputs

In whole-book mode `cast.segment`, `cast.mentions` and `cast.attribute` name the
entire reading_book, so their derivation keys change whenever any block of the
book changes. Under the required feature `cast.chapter_slice.v1` they name a
`chapter_slice` instead: the normative projection of one chapter defined in
[payloads](payloads.md). It is unrelated to `book_revision.reading_slices`,
which are partial-coverage reading_book artifacts. The generic derivation key
is unchanged: it still hashes the payload, which now holds the slice reference,
so the key depends only on the chapter's own block IDs, text, roles, languages
and title, on the book's default language, and on the other declared inputs.
An edit, appended chapter or reordering elsewhere leaves the slice bytes, and
therefore the key, unchanged; an edit inside the chapter changes them.
`conformance/analysis-derivation-keys.json` proves both, plus the contrasting
whole-book coupling.

The party that builds the request, normally the Conductor, produces the slice
from its accepted reading_book and grants it like any other artifact. The
processor reads no other part of the book. Outputs are segmentation, mentions
and attribution version 2, which reference the slice instead of the
reading_book. A host resolves anything that names a slice (an adopted result,
candidate evidence in version-2 mentions when it accepts a cast, attribution
evidence) against a reading_book R only if recomputing the slice of that
chapter from R yields the referenced digest; block_ids and byte ranges then
apply to R directly, and source ranges and character anchors come from R's
blocks and source_map. A result whose slice no longer matches is stale and is
never re-placed by guessing; such evidence yields no anchor. Equality of slice
bytes is what lets the Conductor reuse a chapter's analysis across book
revisions that changed other chapters.

Text that legitimately crosses a chapter boundary is declared, never ambient.
In slice mode `context` may hold `chapter_slice` excerpts and other typed
artifacts, but never reading_book, raw_book, source_snapshot or book_revision
references; the schema rejects them. An excerpt contains no block of the
analysed slice. Excerpts precede the analysed chapter in reading order and are
listed in that order; following text is not supplied, so analysis cannot use
material beyond the listening position. An excerpt's bytes enter the key, so an
edit inside a declared excerpt changes the key and an edit elsewhere in that
chapter does not.

Cast knowledge from other chapters enters only through `cast_candidates`,
`accepted_cast` and `prior_attribution`, which keep their own content
identities. A host that attributes chapter N against candidates reconciled from
the mention sets of chapters 1..N, as a Conductor does for a book switched to
character identity ([Conductor API](conductor-api.md#cast-analysis)),
keeps every key of chapter N independent of later chapters. One book-wide
reconcile instead makes every chapter's attribution key depend on every
chapter's slice. `conformance/slice-reconcile.json` (`prefix_analysis`) shows
both.

In slice mode `constraints` carries speaker corrections only (any other kind is
invalid_input), each governing the one span of the request's segmentation
whose `span_id` equals its `logical_target_id`. A slice has no source ranges,
so anchors and quotes never place a constraint; they are carried by value and
not dereferenced. A host need not pass constraints at all: it may apply speaker
corrections to adopted attribution itself, as the Conductor does for every
accepted correction.

Whole-book mode remains valid and unchanged for clients and processors that do
not negotiate the feature.

### Reconciling chapter slices

`cast.reconcile` reads mention sets of one version; a request mixing versions
1 and 2 is invalid_input, decided from the references (the granted objects must
still be available). Over version-1 sets (whole-book mode) a name groups as
before; descriptions are covered below the list. Over version-2 sets (slice
mode) it groups across every given set:

- The processor gives each mention of kind `name` a *name key*, a function of
  the mention text alone, or no key. Mentions with equal keys are one
  candidate, whichever sets they come from; a mention without a key forms no
  candidate. Which texts share a key, and which get none (titles, initials,
  forms of address, sentence openers), is the processor's own behaviour and
  part of its profile, not of this contract.
- Every `description` forms a candidate scoped to its own set, with the
  descriptions of equal lowercased text (Unicode default case mapping) in that
  set: the same text in another set is another candidate. Names and
  descriptions are never one candidate. Pronouns form no candidate.
- `evidence` lists every grouped mention of every given set, ordered by
  mention-set `sha256` then `mention_id`; `labels` are the distinct mention
  texts in ascending code-point order.
- `candidate_id` is a function of the group alone: of the name key for a name,
  and of the set's `chapter_slice` digest, chapter id and lowercased text for a
  description. Output bytes depend only on the set of mention sets.
- Growth: when the sets of P are among those of P′, each candidate of P is in P′
  with the same id, its P′ evidence restricted to P's sets equals its P
  evidence, and its labels are among its P′ labels.

Over version-1 sets a `description` mention forms a candidate scoped to its
(reading_book, chapter), with the descriptions of equal lowercased text
(Unicode default case mapping) of the same reading_book and chapter. A name
and a description are never one candidate, even when their lowercased texts
are equal. Pronouns form none. `evidence` and `labels` follow the rules above.
The candidate_id is a function of four parts: the digest of the set's
`reading_book`, the chapter id, the literal `"description"` and the lowercased
text. A description candidate's id never equals a name candidate's id: this is
a requirement on the processor, whatever its id function. The contract does
not define the id function itself: a host compares ids for equality only. The
same text in another chapter is another candidate. This rule
is part of wire 1.2.0 (unreleased proposal); in 1.1.0 a version-1 description
formed no candidate, and a processor that emits none in whole-book mode is
unchanged. `conformance/book-reconcile.json` holds the
cases, written by hand to this text.

Equal candidate ids in two analyses denote the same name key (or the same
description of one slice), never the same person: two Catherines are one
candidate. A host keys every binding by `cast_candidates` reference and
candidate id, never by candidate id alone, and recognises people by their lines
([Conductor API](conductor-api.md#character-identity)). This is slice-mode
behaviour of `cast.chapter_slice.v1`, without a token of its own
([compatibility](compatibility.md)). `conformance/slice-reconcile.json`
(`grouping`) holds real outputs, with the name keys that processor gave
recorded as informative data.

## Voices by gender

`cast.reconcile` emits cast_candidates version 2 only when the request
requires `cast.candidate_gender.v1`; without it the output is version 1 and
keeps its bytes. Version 2 has the same candidates, ids, labels and evidence
as version 1 from the same request, and adds:

- `gender` on every candidate: `female`, `male` or `unknown`. It is what the
  book's own text says of the person the candidate's evidence names: pronouns
  that refer to them, titles and forms of address ("Mrs", "Mme", "Sir"),
  gendered nouns ("his sister Flora", "the queen"). A processor may read
  every mention of the same written name in the request's mention sets, so
  that one name has one gender across the chapters of a whole-book proposal,
  as slice mode already groups it. `unknown` is the answer whenever that text
  does not decide it, including when it is mixed. A processor never decides
  from a name alone, from a list of first names, or from anything outside
  the book. Which cues a processor reads and how it weighs them is its
  behaviour, not normative.
- `storyteller_gender` at the top level: the gender of a first-person
  narrator, under the same rule, from how the text refers to the narrator.
  It is `unknown` for a book told in the third person and for a first-person
  narrator the text does not gender.

voice_library version 2 adds `gender` to every voice, under the same enum.
The host that builds the library states it (from the voice pack's own
description); `unknown` is always allowed. Reading a version-1 artifact, every
gender in it is `unknown`.

`voice.suggest` accepts either version of each input and applies one rule.
Let *compatible* be the library voices, in library order, with the first
voice's `engine_id`, primary language subtag and `model_assets`:

1. **Narrator.** The first compatible voice of the storyteller's gender when it
   is `female` or `male` and there is one; otherwise the library's first voice.
2. **Pool.** The compatible voices other than the narrator's, or all compatible
   voices when that leaves none.
3. **Women, then men.** For `female`, then `male`: the candidates of that
   gender, in ascending candidate id, take in turn the pool voices of that
   gender, in library order. When the pool has none, they take the compatible
   voices of that gender (the narrator's included); when there are none either,
   they are handled as `unknown`.
4. **Everyone else.** The remaining candidates, in ascending candidate id,
   take the pool voices in library order, in turn: with no gender from the
   text, no voice is preferred over another.

`assignments` lists every candidate in ascending candidate id. When every
gender is `unknown`, as with two version-1 inputs, the rule is the 1.1.0 one:
the first voice narrates and the candidates take the other compatible voices
in turn, so a version-1 request keeps its bytes. The output stays
voice_assignment version 1. A suggestion is a proposal: a listener's choice
of a voice, for the narrator or a character, replaces it as before.
`conformance/candidate-gender.json` holds the schema cases and the rule's
vectors.

## Language per block and per utterance

A reading_book version 1 has one `language`. Version 2, produced by
`document.prepare` only when the request requires `reading.block_language.v1`,
may tag a block with `language` and a byte range inside a block with
`language_ranges`; anything untagged inherits the enclosing block, then book,
language. Document owns detection, which is best-effort and precision-first:
a short quote or a name may stay untagged, and absence of a tag is not a claim
that the text was checked. `conductor.plan`, under the same feature, emits
Script version 2 in which every utterance carries exactly one `language`, the
language of its text, splitting a segmentation span at a language boundary.

The engine stays fixed per book. A passage the book voice cannot speak is read
in the book language, explicitly and without blocking: the Conductor sets the
utterance `read_as` to the book language when the book voice's profile entry
does not advertise the utterance `language`. Nobody else sets `read_as`, and
`conductor.plan`, whose output depends only on its payload, never emits it; it
appears in the effective Script the Conductor hands to Voice. If the profile
does not advertise the book language itself there is no fallback: the
Conductor withholds voice work and reports the missing language
([Conductor API](conductor-api.md#voice-languages)). `voice.prepare`, under the
same feature, copies `read_as` when present, else `language`, to
`render_request.language` and to each context entry's `language`. Voice never
falls back: a render language its profile entry does not advertise fails
`unsupported`.

## Capability negotiation and errors

`describe` returns the capability catalogue. It advertises only implemented
operations, exact operation/artifact schema versions, features, languages,
media types and exact profiles. A required feature is semantic and mandatory.

A profile entry is identified by its complete execution_profile tuple
(profile_id, adapter_id, adapter_version, model_assets, settings); the same
profile_id may occur in several entries, for example one per adapter_version.
There is no setting-enum mechanism: each accepted value of a setting is its own
entry. A request's execution_profile selects the entry equal to it. An entry
may list `languages`, the exact tags it can speak or analyse, a subset of the
operation `languages`; absent means all of them. Language tags compare exactly,
ASCII case-insensitively, with no prefix or region fallback (`fr` does not
match `fr-FR`, nor `en-GB` match `en`). An entry may list `features`, the
operation features it honours. A host infers that an entry honours a feature
only from that entry's `features`, never from another entry, in particular not
from a prior-version entry with the same profile_id; a request requiring a
feature its entry does not honour fails unsupported.
`conformance/capability-profiles.json` holds the vectors.

A host plans a request only if the processor advertises the operation version,
the required features, and every artifact version the request will make it
dereference (`input_schema_versions`). A processor still checks: a reference
whose `schema_version` it does not advertise is unsupported, decided from the
reference before its bytes are read. Bytes whose embedded schema identity
differs from their reference are integrity_failure. Unknown required features,
unsupported language/format/model/profile version, or settings that an
implementation cannot interpret also produce unsupported. They never cause a
silent model/format fallback. A request that violates the request schema is
invalid_input, checked first: this includes a request naming `chapter_slice` or
a version-2 artifact without the feature token the schema requires, and a
conductor.plan_window request requiring `reading.block_language.v1` with a
version-1 reading_book. Invalid
payload structure, missing declared scope/grants or impossible ranges also
produce invalid_input.
Retryable resource/availability failures use resource_exhausted or unavailable.
Revision, immutable-ID or fence mismatch uses conflict. Invalid bytes use
integrity_failure. Explicit cancellation uses cancelled. Errors contain code,
message and retryable; stdout never contains debug prose or stack traces. Once
an Invocation has been read, every refusal, including one raised while opening
the store or checking grants, is a terminal `failed` event with its typed
error; a process exit without a terminal event is never an answer.
A diagnostic audio adapter declares diagnostic in capabilities and provenance;
it cannot serve as narration quality evidence.

## Event stream and terminal state

Every event contains execution_id, attempt_id, sequence and type. Sequence is
monotonic and contiguous from zero within an attempt. A host may replay the
same event only as identical bytes at the same identity/sequence. A conflicting
replacement or out-of-order publication is rejected. Progress has integer done
and total with 0 <= done <= total. Artifact events advertise verified available
objects. Completed carries result; failed/cancelled carry typed error.
A result lists input_dependencies (the semantic dependency closure actually
used), output_refs, coverage, exact implementation provenance, and typed quality
observations. Claiming completed requires durable availability and verification
of the output artifacts and their referenced closure. A schema-valid result
alone does not prove quality.

One attempt has exactly one terminal event. First durable terminal transition
wins: cancel cannot replace a committed completion, and completion cannot replace
committed cancellation. Late artifacts may be reusable only under independently
verified identities; they do not change terminal status or book adoption.
A host process loss may be recovered as unavailable with retryable true. The
normative error enum has no `worker_lost` value. A retry has a new attempt_id,
a sequence restarting at zero, and the same immutable request digest if it
remains the same execution. An altered request requires a new execution_id.

Companion `start` atomically binds execution_id to request_digest. An identical
repeat returns the existing receipt/snapshot; a different digest is conflict.
Claims increment a monotonic fence. Renew/publish require the active worker,
unexpired lease and current fence; stale owners cannot publish even if their
process still runs. Claim/renew lease duration is host-clock measured.
Polling returns a durable execution snapshot. HTTP wrappers may add cursor
expiry/next cursor/ledger revision, authentication and routing, but must retain
the portable request/events unchanged. An expired retained-event cursor returns
an explicit expiry indicator and current snapshot, including terminal manifest;
it does not silently imply no result. Authentication and secure pairing are
host transport responsibilities, never carried as portable profile secrets.

## Audio and timing

Audio chunks name exact bytes, attempt, sequence, channels, encoding and a
half-open decoded sample frame interval with sample_rate. A frame includes all
channels. Committed chunks are durable before advertisement; preview chunks
are explicitly ephemeral. Pin playback to one attempt and timeline. After
failure, restart at an utterance boundary unless an actual resumable-checkpoint
feature is negotiated. A lease cannot establish that different stochastic
attempts have identical audio. Postprocessing that changes committed audio
requires a new digest and timing; it cannot silently replace bytes already heard.

A Take names exact audio, sample rate, channel count, decoded sample_frames,
encoding, variant_id and distinct take_id. Timing names the exact Take AND audio
reference, render_request, sample_rate, method, confidence and sentence/word
intervals. Semantic checks enforce 0 <= start_frame <= end_frame <= take length,
consistent rates, monotonic intervals, valid UTF-8 text boundaries and exact
media bindings. Sentence or word timing is claimed only with actual evidence;
diagnostic whole-span timings have zero speech-quality confidence.
RealizedTextMap maps reading UTF-8 ranges to the intended engine submission;
it does not prove what was spoken. Alignment/transcription may provide observed
evidence separately. Pronunciation intents are explicit immutable artifacts.
An export consumes frozen Script/take/timing references (or a host-created
ExportSnapshot) and never chooses another speaker, take or text revision.

## Conductor intentions and adoption

Commands contain command_id, book_id, expected_revision, type and typed payload.
The host durably acknowledges accepted intentions separately from their later
processor results. Repeating a command ID with different payload is conflict.
Commands compare expected_revision to current revision. The sole scoped
exception is adopt_take: an older revision may be accepted when its
logical_utterance_id/derivation_key still exactly matches current desired work
and quality evidence permits adoption; an unrelated global revision change
alone must not discard usable work. A changed scoped requirement always rejects
stale adoption. Completion in the execution ledger/cache is not book adoption.

Corrections carry host logical_target_id and source snapshot plus position,
quote and context. They survive re-extraction/replacement. speaker correction
values are logical character IDs, never candidate IDs: accepted ones, or on a
book switched to character identity a current derived speaker id, which the
correction accepts ([Conductor API](conductor-api.md#character-identity)); explicit
cast_snapshot bindings resolve proposals. Unknown/ambiguous bindings remain
unresolved. Corrections are ordered by made_at then correction_id for ties in a
provided immutable list; the conductor retains its authoritative event order.
An unplaced/ambiguous correction stays visible and durable. Multi-block attached
placements use segments; no guessed singular placement is emitted. Cast
candidate IDs and labels are replaceable suggestions. Accepted logical IDs,
redirects, heard voice choices and corrections belong to conductor state.
Cast proposals include an explicit base_cast; stale proposals require
reconciliation before adoption. A collection can scope different works/chapters
explicitly; chapter ordering must not leak through undeclared ambient state.
