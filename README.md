# Whisperbook contracts

Language-neutral wire contracts (JSON Schema 2020-12 schemas, normative docs, examples and conformance vectors) for independently released Whisperbook repositories.

**About.** Whisperbook is a personal, experimental project, built with substantial help from AI coding agents (Claude Code and Codex); commits they helped write carry `Co-Authored-By` trailers. There is no app-store release and no APK is distributed. The integration workspace, with architecture records and status, is [rune-whisperbook](https://github.com/whisperbook-app/rune-whisperbook); its working notes are written to "the owner", meaning the maintainer.

It contains no production SDK, storage, dispatcher, scheduler, transport or inference runtime. Implementations never import its validation tooling.

```mermaid
flowchart LR
  subgraph repo["This repository"]
    docs["docs/ (normative)"]
    schemas["schemas/"]
    conf["conformance/ (EN/FR stores, vectors)"]
  end
  repo --> doc["Document"]
  repo --> cast["Cast"]
  repo --> voice["Voice"]
  repo --> cond["Conductor"]
  repo --> comp["Companion"]
  repo --> android["Android"]
```

```mermaid
flowchart LR
  host["Host (Companion)"] -- "Invocation JSON on stdin" --> proc["Processor: execute --store PATH"]
  proc -- "one Event per line on stdout" --> host
  proc -. "diagnostics" .-> err["stderr"]
  host --> snap["Execution snapshot: queued, running, completed, failed, cancelled"]
  host -. "content-free telemetry records" .-> otlp["OTLP collector"]
```

| Wire version | Status | Adds |
|---|---|---|
| 1.1.0 | base for 1.2.0 | Persistent chapter selection, correction undo (snapshot schema v2) |
| 1.2.0 | unreleased proposal (`VERSION`) | Chapter slices, per-block/utterance language, per-profile languages, dereferenced grants, Cast-analysis and voice-language surface, voices by gender (cast_candidates and voice_library v2), pack options, telemetry records; all additive and negotiated |

| Read | For |
|---|---|
| [payloads](docs/payloads.md) | Operation contracts |
| [protocol](docs/protocol.md) | Identity, access, events, terminal races |
| [Conductor API](docs/conductor-api.md) | Observations, receipts, work intentions, native boundary |
| [model profiles](docs/model-profiles.md) | Pinned neural assets, prepared settings, Cast proposals |
| [script windows](docs/script-windows.md) | Fixed-size planning and bounded book reader |
| [pack options](docs/pack-options.md) | Settings screens drawn from a host's `describe()` |
| [telemetry](docs/telemetry.md) | Content-free shape of logs and metrics |
| [compatibility](docs/compatibility.md) | Version rules; see also [CHANGELOG](CHANGELOG.md) |

Conformance inputs: [EN](conformance/en/manifest.json) and [FR](conformance/fr/manifest.json) fixture stores (authored Unicode, no speech or quality proof), [schema rejections](conformance/schema-rejections.json), [protocol cases](conformance/protocol-cases.json) and the other vectors in [conformance/](conformance/).

## Validate

```sh
python3 -m venv .venv
.venv/bin/python -m pip install -r requirements-dev.txt
.venv/bin/python tooling/validate.py
```

This checks schemas, references, examples, negative fixtures, JCS/SHA-256 vectors, UTF-8 ranges, compatibility fixtures and EN/FR dependency grants. It does not run processors or prove their runtime conformance.

License: [MIT](LICENSE). No tagged release; schema `$id` URLs are stable identifiers resolved from local files, not a deployed registry.

History and detailed notes: [docs/journal.md](docs/journal.md)
