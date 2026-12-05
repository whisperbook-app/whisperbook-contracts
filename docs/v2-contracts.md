# Contracts v2.1 Specification Summary

Contracts v2.1 (`VERSION = 2.1.0`, `$id` root `https://whisperbook.dev/contracts/v2/`) is a backward-compatible minor evolution of the v2 clean-slate baseline (ADRs 0022–0029). All artifacts remain `schema_version: 2`, operations remain `operation_version: 2`, and telemetry remains `telemetry_version: 2`.

## 1. Schema Topology

- **69 Draft 2020-12 JSON Schemas** with zero `/contracts/v1/` references.
- **Single operation matrix:** `schemas/operations-matrix.schema.json` maps all 18 `operation_id`s to their closed payload schemas (`additionalProperties: false`) and is shared via `$ref` by both `request.schema.json` and `derivation-identity.schema.json`.
- **Open top-level artifacts:** All 26 `schemas/artifacts/*.schema.json` files set `schema_version: { const: 2 }` and `additionalProperties: true` so host projections (`projection_of`, `correction_map`) and minor forward-compatible metadata preserve content hashes cleanly.

## 2. Semantic Identity vs. Runtime Hints

- `common.schema.json#/$defs/execution_profile` carries required `semantic_settings` (canonicalized into `derivation_key` and `wanted_key`) and optional `runtime_hints` (`num_threads`, `accelerator`, `batch_size`, etc.).
- `common.schema.json#/$defs/semantic_execution_profile` excludes `runtime_hints` and capability-only metadata (`pack`, `option_values`, `licences`, `languages`, `features`).
- `derivation-identity.schema.json`, `synthesis-identity.schema.json`, and `common.schema.json#/$defs/provenance` reference `semantic_execution_profile` so thermal thread downshifts and cross-host Companion offloading reuse identical cache keys.

## 3. Unified Book Model

Every v2 book unconditionally uses:
- Bounded `script_fragment` windows (`script_mode: "windowed"`, hard caps `<= 64` utterances and `<= 131,072` bytes per window).
- Merged passages (`<= 400` UTF-8 bytes for touching same-speaker/same-language runs, keeping utterance 0 of a chapter unmerged for `<5 s` TTFA).
- Anchored character identity (rules I1–I12, `identity_proposals`, `merge_characters`, `separate_characters`, `accept_cast.confirmed_merge`).
- Per-block and per-utterance language (`language`, `language_ranges`, `read_as`).
- Chapter-slice Cast analysis (`chapter_slice` + prefix `cast.reconcile`).
- Dereferenced grants (`input_artifacts` contains only the references dereferenced by the operation plus `execution_profile.model_assets`).
- Mandatory `Invocation.limits` enforcement (`max_input_bytes`, `max_output_bytes`, `max_wall_ms`, `max_memory_bytes`).

## 4. Shared Pure-Protocol Crate (`rust/whisperbook-wire`)

Per ADR 0023, `rust/whisperbook-wire` provides the canonical Rust implementation of the wire layer:
- **Zero domain coupling:** No dependency on sibling processors (`document`, `cast`, `voice`, `conductor`, `companion`), and zero SQLite, ML/ONNX/TTS, JNI, or HTTP server dependencies.
- **RFC 8785 JCS + Strict JSON:** Canonical byte serialization (`canonical_bytes`, `sha256_hex`, single-pass `JsonBudget`) and strict parsing rejecting duplicate object keys, non-finite numbers, and integers outside `±(2^53 - 1)`.
- **Unified CAS `Store`:** `HashSet<ArtifactRef>` O(1) grant enforcement (no 1,024-grant ceiling), process-local settled-mtime verify-once cache + per-invocation read cache, short-circuit no-op writes (0 redundant temp files or `fsync`s), `O_NOFOLLOW` symlink rejection, atomic `renameat2(RENAME_NOREPLACE)` on Linux/Android with `hard_link` fallback, streaming O(1)-RAM large binary verification (`verify_binary_stream` + `put_binary_file`), isolated 8 GiB `max_model_bytes` budget for pinned `whisperbook.model_asset` weights, and strict `Invocation.limits` enforcement.
- **Cooperative Cancellation & Streaming C ABI / CLI:** `CancellationToken` (`AtomicBool` + `max_wall_ms` deadline + optional C poll callback), monotonic `EventSink`, panic-safe `run_cabi_call` / `run_cabi_call_with_events` guaranteeing a terminal `failed` or `cancelled` event on every refusal, and NDJSON `run_cli`.
