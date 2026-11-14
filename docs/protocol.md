# Wire v1.0.0 protocol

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
normalized to an empty array. Script/whole-book hashes, realized-map provenance,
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

A request names typed payload references and `input_artifacts` grants. Before
execution, the adapter validates that every directly or transitively resolved
reference, including profile/model assets, is in that explicit grant set as a
full matching tuple. A reference contained in an authorized artifact does not
implicitly grant its target. An adapter must not enumerate unrelated store
objects, query a host library database, or read undeclared chapters or model
files. A denied declared dependency is invalid_input; mismatched existing
bytes/metadata is integrity_failure. Missing authorized content is unavailable.
Extra grants are not semantic inputs merely because they are present. Any
reference actually used must be represented by the typed effective payload or
its transitive inputs. A worker transfers only this closure, never an entire
book library/store. Model assets and neighbor context are explicit inputs.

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
from its accepted reading_book and grants it like any other artifact; only the
slice and declared inputs are transferred. The processor reads no other part of
the book. Outputs are segmentation, mentions and attribution version 2, which
reference the slice instead of the reading_book. A host applies such a result
to a reading_book R only if recomputing the slice of that chapter from R yields
the referenced digest; block_ids and byte ranges then apply to R directly, and
source ranges come from R's blocks and source_map. A result whose slice no
longer matches is stale and is never re-placed by guessing. Equality of slice
bytes is what lets the Conductor reuse a chapter's analysis across book
revisions that changed other chapters.

Text that legitimately crosses a chapter boundary is declared, never ambient.
In slice mode `context` may hold `chapter_slice` excerpts (a contiguous run of
blocks of another chapter) and other typed artifacts, but never reading_book,
raw_book, source_snapshot or book_revision references; the schema rejects
them. Context excerpts precede the analysed chapter in reading order and are
listed in that order; following text is not supplied, so analysis cannot use
material beyond the listening position. An excerpt's bytes enter the key, so an
edit inside a declared excerpt changes the key and an edit elsewhere in that
chapter does not. Cast knowledge from other chapters enters only through
`cast_candidates`, `accepted_cast` and `prior_attribution`, which keep their
own content identities: a book-wide `cast_candidates` changes whenever any
chapter's mentions change, so a host wanting chapter-stable attribution keys
passes candidates reconciled from the declared mention sets only. Likewise
`constraints` in slice mode holds only corrections placed in that chapter; a
book-wide corrections artifact would reintroduce cross-chapter coupling.

Whole-book mode remains valid and unchanged for clients and processors that do
not negotiate the feature.

## Language per block and per utterance

A reading_book version 1 has one `language`. Version 2, produced by
`document.prepare` only when the request requires `reading.block_language.v1`,
may tag a block with `language` and a byte range inside a block with
`language_ranges`; anything untagged inherits the enclosing block, then book,
language. Document owns detection. The engine stays fixed per book and the
language is set per utterance: `conductor.plan`, under the same feature,
emits Script version 2 in which every utterance carries exactly one effective
language, splitting a segmentation span at a language boundary.
`voice.prepare`, under the same feature, copies that value to
`render_request.language` and to each context entry's `language`, instead of
copying the voice-library entry's language. Synthesis identity already
includes `language`, so retagging text changes the synthesis key
(`conformance/derivation-keys.json`, case `utterance-language-change`).
An engine or voice not advertised for the utterance language fails with
`unsupported`; it never falls back to the voice's language. Choosing a book
voice whose engine is advertised for every language present in the book is
Conductor policy.

## Capability negotiation and errors

`describe` returns the capability catalogue. It advertises only implemented
operations, exact operation/artifact schema versions, features, languages,
media types and exact profiles. A required feature is semantic and mandatory.
Unknown required features, unsupported language/format/model/profile version,
or settings that an implementation cannot interpret produce unsupported.
They never cause a silent model/format fallback. Invalid payload structure,
missing declared scope/grants or impossible ranges produce invalid_input.
Retryable resource/availability failures use resource_exhausted or unavailable.
Revision, immutable-ID or fence mismatch uses conflict. Invalid bytes use
integrity_failure. Explicit cancellation uses cancelled. Errors contain code,
message and retryable; stdout never contains debug prose or stack traces.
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
values are accepted logical character IDs, never derived candidate IDs; explicit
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
