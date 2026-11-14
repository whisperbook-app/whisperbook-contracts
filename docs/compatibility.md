# Evolution and interoperability

Wire versions use SemVer. This release is 1.1.0; 1.0.0 is the initial baseline. A consumer accepts the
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
