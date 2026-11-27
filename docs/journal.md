# Journal

Dated project notes; older material moved here from the README.

## 2026-11-27: former README

### Whisperbook contracts

Language-neutral wire contracts for independently released Whisperbook
repositories: wire 1.2.0, an unreleased proposal on top of 1.1.0. This repository contains JSON Schema 2020-12 schemas, normative
documentation, examples and conformance vectors. It contains no production
SDK, storage implementation, dispatcher, scheduler, transport, or inference
runtime. Schema-generated DTOs and third-party libraries are permitted;
implementations never import this repository's validation tooling.

1. Read [payloads](../docs/payloads.md) for the exact 16 operation contracts and
   [protocol](../docs/protocol.md) for identity, access, events and terminal races.
   The [Conductor API](../docs/conductor-api.md) specifies application observations,
   receipts, work intentions and the local native boundary.
   [Model profiles](../docs/model-profiles.md) explains pinned neural assets,
   private manifests, exact prepared settings and grounded Cast proposals.
2. Validate messages against [schemas](../schemas/) and apply the documented
   semantic checks in the owning implementation repository.
3. Use [EN](../conformance/en/manifest.json) and [FR](../conformance/fr/manifest.json)
   stores as authored Unicode fixtures. They contain no speech or quality proof.
4. Apply [compatibility](../docs/compatibility.md) and the machine-readable
   [rejection cases](../conformance/schema-rejections.json) plus
   [protocol scenarios](../conformance/protocol-cases.json) in each repository's
   own tests. Character identity and slice-mode reconcile have table vectors in
   [character-identity](../conformance/character-identity.json) and
   [slice-reconcile](../conformance/slice-reconcile.json).
   [Script windows](../docs/script-windows.md) specifies fixed-size planning,
   explicit coverage and the negotiated bounded book reader; its authored
   [vectors](../conformance/script-windows.json) retain ordinary Script rendering,
   version 2 for a language-tagged reading.
5. [Pack options](../docs/pack-options.md) let a client draw a part's settings
   screen from any host's `describe()`; [telemetry](../docs/telemetry.md) fixes
   the content-free shape of logs and metrics.

Repository-local specification verification:

```sh
python3 -m venv .venv
.venv/bin/python -m pip install -r requirements-dev.txt
.venv/bin/python tooling/validate.py
```

The command checks schema self-consistency and reference resolution, every
example, negative schema fixtures, JCS/SHA-256 vectors, UTF-8 byte ranges, minor
compatibility fixtures, and complete EN/FR fixture dependency grants. It does
not run processor implementations or establish their runtime conformance.

Wire 1.1.0 adds persistent chapter selection and correction undo. These require
advertised Conductor features and snapshot schema version 2; legacy snapshot
version 1 remains available for validation. See [Conductor API](../docs/conductor-api.md)
for migration and exact semantics.

Wire 1.2.0 (unreleased proposal) adds chapter-sized analysis inputs
(`cast.chapter_slice.v1`), per-block and per-utterance language
(`reading.block_language.v1`), per-profile languages, dereferenced grants and
the Conductor's Cast-analysis and voice-language surface, all additive and
negotiated. See [compatibility](../docs/compatibility.md) and the
[changelog](../CHANGELOG.md).

Own specification and validation code: [MIT](../LICENSE). This release is
unpublished; the schema `$id` URLs are stable identifiers resolved from local
files, not an assertion that an online registry is deployed.
