# Evolution and interoperability

Wire versions use SemVer. This initial release is 1.0.0. A consumer accepts the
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
