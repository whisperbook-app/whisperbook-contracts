# Immutable model profiles

The existing `execution_profile` and `ArtifactRef` contracts carry neural models
without a shared inference SDK or model installation interface. Each processor
owns its model loading, supported settings, manifest format, native adapter and
release process. A profile name alone does not identify model bytes: the full
profile includes the adapter ID/version, ordered model asset references and
exact semantic settings.

## Model bytes and private manifests

Publish SHA-256 and byte length from the exact files used by the adapter, with
an explicit schema identity and media type. Weights, tokenizer data, speaker
embeddings and configuration are immutable inputs when they affect output.
Changing any such input changes its reference and the profile identity. Download
locations, installed filenames, unpacking directories and process environment
are host-local details; they never appear in portable profiles or identities.
A release descriptor may record upstream source, immutable upstream revision,
license and measured file metadata without redistributing the weights.

An adapter may use a JSON model-pack manifest as one model asset. Its private
versioned format maps semantic roles to full ArtifactRefs, for example a role
for a tokenizer or an acoustic model; an untyped filename or array position
must not silently select another model. JSON manifest bytes follow the normal
JCS rules and include their own schema_id/schema_version. This repository does
not standardize private role names, model tensor layouts or loaders. A consumer
that interprets that manifest validates its supported version and roles.

Every referenced asset actually loaded, including references nested in a
manifest, must have a full matching tuple in `request.input_artifacts`. Reading
a manifest does not grant its targets. The owning adapter checks each target's
hash, length, schema/media metadata and required roles before model execution.
A host can satisfy that dependency closure from installed or transferred bytes;
it cannot substitute a same-name local model or silently fall back to another
profile when bytes are absent or unsupported.

## Exact settings and prepared speech

Profile settings are adapter-owned semantic inputs. An adapter validates every
supplied key and value, rejects unsupported semantics, and makes its resolved
defaults explicit in prepared speech. Scheduling, thermal policy and local
paths belong to the host boundary rather than model settings.

For Voice, every explicitly supplied profile setting is preserved with the same
canonical JSON value in `render_request.settings`, except `variant_id`, which binds the
separate `render_request.variant_id` field. Additional resolved defaults and
output-affecting settings are allowed and enter the synthesis identity. The
reserved `profile_hash` and `effective_key` helpers belong only to render
settings and are not accepted as profile settings. No engine-specific setting
whitelist is needed for the conductor to check this projection when binding a
prepared render or adopting its take. The owning Voice adapter still validates
that those settings are supported and actually used.
Equality uses JCS values, including nested settings: `1.0` and `1` serialize to
the same canonical JSON number and must not cause a profile mismatch.

The voice library entry, render request and execution profile bind identical
ordered model asset references. Engine/preset/language remain explicit voice
binding fields. The synthesis derivation includes the exact execution profile
and effective render settings; matching hashes are identity evidence, not
proof of speech quality or deterministic inference. Real EN/FR narration still
requires explicit non-diagnostic quality acceptance before take adoption.

## Grounded Cast proposals

A local language model or classifier produces the same existing Cast artifacts.
It does not receive access to a host database or accepted identity namespace.
Mention text and evidence ranges refer to supplied reading blocks with half-open
UTF-8 byte offsets. Candidate evidence resolves to an existing mention in a
supplied mention set; attribution candidate IDs resolve within the supplied
candidate artifact. The immutable `base_cast` records the accepted snapshot
against which a reconciliation proposal was produced, or null when none was
supplied.

Confidence is null unless the adapter has meaningful confidence evidence;
a parseable model answer is not a calibrated probability. Unsupported names,
ambiguous speakers and invalid generated ranges remain unresolved rather than
being promoted to accepted characters. Candidate labels, descriptions and voice
suggestions remain proposals. The conductor owns accepted logical identities,
voice choices and corrections.
