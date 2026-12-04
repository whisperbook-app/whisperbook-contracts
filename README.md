<img src="docs/assets/repository-icon.png" width="112" height="112" alt="" align="right">

# Whisperbook Contracts (v2.0)

The shared wire specification and thin pure-protocol Rust crate (`whisperbook-wire`) for Whisperbook's independently released components. This repository defines JSON Schema 2020-12 formats (`https://whisperbook.dev/contracts/v2/...`), protocol semantics, examples, conformance fixtures, and the shared wire/CAS support crate for hosts and processors.

## Across the processor boundary

![Host-to-processor exchange showing operation selection, artifact grants, JSON invocation, execution, streamed events and verification.](docs/assets/workflow.webp)

<details>
<summary>Workflow in text</summary>

1. **Select an operation.** The host chooses an execution profile (`semantic_settings` + optional advisory `runtime_hints`).
2. **Declare dereferenced grants.** Name the exact inputs the processor will dereference.
3. **Send invocation JSON.** Pass an `Invocation` (with optional `limits`) via CLI stdin, C ABI (`wb_<mod>_call_with_events`), Binder IPC (`IWhisperbookProcessor`), or Companion HTTPS.
4. **Run the operation.** The processor reads verified granted inputs and executes.
5. **Stream events.** Emit `progress`, `artifact`, `audio_chunk`, and one terminal event (`completed`, `failed`, or `cancelled`).
6. **Verify the outputs.** The host verifies content-addressed outputs and records state.

</details>

## Contracts v2.0 highlights

- **Clean-slate unified book model (ADR 0022):** Bounded `script_fragment` windows, anchored character identity, merged passages (`<= 400` UTF-8 bytes with unmerged utterance 0 for fast TTFA), per-block `language`/`read_as`, chapter-slice Cast analysis, and pronunciation overrides are unconditional on every book — zero v1 feature-flag dualities.
- **Semantic identity vs. runtime hints:** `ExecutionProfile` separates `semantic_settings` (canonicalized into `derivation_key`/`wanted_key`) from `runtime_hints` (`num_threads`, `accelerator`, `batch_size`, excluded from cache identity).
- **18 operations & 26 open artifact schemas:** Deduplicated `operations-matrix.schema.json`, adding composite `voice.render` (Ogg/Opus + inline word/sentence timing) and lightweight `voice.preview`, plus `gender_hint` on unresolved speech, structured `character_sheet` traits/evidence, `permissive_fallback` licences, `compact_book` live CAS GC, bookmarks, playback speed, and `event_kind` (`structure` | `playback`).
- **Shared pure-protocol Rust crate (`rust/whisperbook-wire`, ADR 0023):** Typed v2 DTOs, RFC 8785 JCS, strict duplicate-key & IEEE-754 safe-integer JSON parser, unified hardware-accelerated CAS `Store` (`HashSet` grants, verify-once + per-invocation caches, short-circuit no-op writes, `O_NOFOLLOW`/`renameat2`), cooperative cancellation, streaming C ABI helpers, and CLI runner — with zero sibling processor, SQLite, ML, or HTTP dependencies.

## Read the specification

| Document | What it covers |
|---|---|
| [Contracts v2.0 Overview](docs/v2-contracts.md) and [changelog](CHANGELOG.md) | Clean-slate v2.0 specification deltas and `whisperbook-wire` crate contract |
| [Protocol](docs/protocol.md) and [Payloads](docs/payloads.md) | Identity, dereferenced grants, events, terminal races, and operation/artifact mappings |
| [Compatibility](docs/compatibility.md) | Version rules (`wire_version: "2.0.0"`) and open-world artifact handling |
| [Conductor API](docs/conductor-api.md) and [script windows](docs/script-windows.md) | Accepted book state, bookmarks, housekeeping (`compact_book`, `forget_book`), and bounded planning |
| [Model profiles](docs/model-profiles.md) and [pack options](docs/pack-options.md) | Semantic profiles, runtime hints, pack choice axes, and licences |
| [Telemetry](docs/telemetry.md) | Content-free salted OpenTelemetry logs and metrics (`telemetry_version: 2`) |
| [Conformance fixtures](conformance/) | EN/FR canonical CAS stores, negative cases, JCS/SHA-256 and protocol vectors |

[VERSION](VERSION) tracks the specification version in this checkout (`2.0.0`).

## Validate the specification & Rust wire crate

```sh
# 1. Validate all 69 v2.0 JSON Schemas, examples, conformance vectors, and EN/FR CAS stores
.venv/bin/python tooling/validate.py

# 2. Format, lint, and test the shared pure-protocol Rust crate
cd rust/whisperbook-wire
cargo fmt --check
cargo clippy --all-targets -- -D warnings
cargo test
```

Runtime speech-quality and end-to-end processor conformance are verified by each independent implementation and the [integration workspace](https://github.com/whisperbook-app/rune-whisperbook). Source is [MIT licensed](LICENSE).
