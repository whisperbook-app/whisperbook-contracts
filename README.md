<img src="docs/assets/repository-icon.png" width="112" height="112" alt="" align="right">

# Whisperbook Contracts

The shared wire specification for Whisperbook's independently released components. This repository defines JSON Schema 2020-12 formats, protocol semantics, examples and conformance fixtures for hosts and processors written in any language.

## Across the processor boundary

![Host-to-processor exchange showing operation selection, artifact grants, JSON invocation, execution, streamed events and verification.](docs/assets/workflow.webp)

<details>
<summary>Workflow in text</summary>

1. **Select an operation.** The host chooses an execution profile.
2. **Declare grants.** Name the exact inputs the processor can read.
3. **Send invocation JSON.** For the CLI transport, send one request on stdin.
4. **Run the operation.** The processor reads granted inputs and executes.
5. **Stream events.** Emit progress, artifact references and terminal status.
6. **Verify the outputs.** The host checks artifacts and records state.

</details>

For the CLI transport, the host sends one invocation on stdin. The processor emits one JSON event per stdout line and sends diagnostics to stderr. [Protocol](docs/protocol.md) specifies identity, grants, events and terminal races. [Payloads](docs/payloads.md) maps operations to their request and response types.

## Read the specification

| Document | What it covers |
|---|---|
| [Compatibility](docs/compatibility.md) and [changelog](CHANGELOG.md) | Version rules and negotiated features |
| [Conductor API](docs/conductor-api.md) and [script windows](docs/script-windows.md) | Accepted book state, receipts, work and bounded planning |
| [Model profiles](docs/model-profiles.md) and [pack options](docs/pack-options.md) | Model pins, execution profiles and host settings |
| [Telemetry](docs/telemetry.md) | Content-free logs and metrics |
| [Conformance fixtures](conformance/) | EN/FR artifact stores, negative cases and protocol vectors |

[VERSION](VERSION) tracks the specification in this checkout. See the changelog for the relationship between the 1.1 wire baseline and the 1.2 proposal.

## Validate the specification

```sh
python3 -m venv .venv
.venv/bin/python -m pip install -r requirements-dev.txt
.venv/bin/python tooling/validate.py
```

This checks local schemas and references, examples, negative cases, canonical JSON/SHA-256 vectors, UTF-8 ranges, compatibility fixtures and dependency grants. Runtime conformance is checked separately by the implementations and the [integration workspace](https://github.com/whisperbook-app/rune-whisperbook).

Contracts is part of the experimental Whisperbook project, built with help from Claude Code and Codex. Source is [MIT licensed](LICENSE). See the [journal](docs/journal.md) for specification history.
