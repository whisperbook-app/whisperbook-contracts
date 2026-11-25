# Telemetry records (1.2.0 proposal)

Whisperbook's phones and servers may report logs and metrics to a collector.
This document fixes what a record may hold, so that no record can carry book
content. Schema: [telemetry-record.schema.json](../schemas/telemetry-record.schema.json).
Vectors: [telemetry-records.json](../conformance/telemetry-records.json).

The transport is OpenTelemetry (OTLP). A record maps onto it directly: `name` is
the instrument or event name, `unit` the UCUM unit, `attributes` the attribute
set, `time_unix_ms` the timestamp. This contract does not choose a collector,
an exporter library or a sampling policy.

## Consent belongs to the host

A phone keeps its records on the device and sends nothing unless its listener
turned sending on and chose the destination. A server sends its own records to
its owner's collector. These are host policies; the schema only makes sure that
what is sent is content-free.

## Closed at every level

A record is closed: no field or attribute outside the schema is valid. There is
no message, description or other free-text field anywhere.

- **Names** come from a fixed list. Each name fixes its kind, its unit and the
  attributes it must carry.
- **Enumerated attributes:** `component`, `host`, `process`, `accelerator`,
  `screen_on`, `charging`, `thermal_status` (Android's 0–6).
- **Restricted patterns:** `operation_id`, `profile_id`, `error_code` (the
  contract's error codes, never an error message), `adapter_version` and
  `app_version`.
- **Hashed identifiers:** `book_hash`, `job_hash` and `device_hash` are the
  lower-case hex SHA-256 of a random 32-byte salt followed by the identifier's
  UTF-8 bytes. Each installation draws its own salt and never sends it, so a
  collector can count and join records from one installation without learning
  a book, job or device id.

Book text, titles, character names, file names, paths, IP addresses and pairing
tokens have no field to go in.

## Metrics

| Name | Unit | Required attributes |
|---|---|---|
| `preparation.audio_rate` | `1` (seconds of audio per second of preparation) | host |
| `stage.duration` | `ms` | component, host, operation_id |
| `job.duration` | `ms` | component, host, operation_id |
| `cast.line_time` | `ms` per dialogue line | host, profile_id |
| `process.peak_memory` | `By` | host, process |
| `device.thermal_status` | `1`, integer 0–6 | host |
| `queue.depth` | `{job}` | component, host |
| `job.attempts` | `{attempt}` | component, host, operation_id |
| `job.failures` | `{job}` | component, host, error_code |
| `chapter.first_recording_delay` | `s`, from an import's end to the chapter's first recording | host |

A metric's `value` is a non-negative number.

## Logs

| Name | Required attributes |
|---|---|
| `job.submitted`, `job.completed`, `job.retried` | component, host, operation_id |
| `job.failed` | component, host, error_code |
| `server.unreachable`, `preparation.paused`, `book.restarted` | host |
| `pack.installed` | host, component, profile_id |

A log has a `severity` (`info`, `warn`, `error`) and no `value` or `unit`.

## Changing the lists

Adding a name or an attribute is a contract change, made here with its vectors,
never by an implementation on its own. A reviewer asks one question of every
addition: can this value ever contain text from a book or identify a person?
