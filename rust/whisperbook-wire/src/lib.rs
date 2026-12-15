//! Thin, pure-protocol Rust support crate for Whisperbook Contracts v2.0 (ADR 0023).
//!
//! Contains only wire DTOs, RFC 8785 JCS canonicalization, strict duplicate-key & IEEE-754
//! safe-integer JSON decoding, unified content-addressed storage, cooperative cancellation, and
//! uniform C ABI / CLI framing. Zero domain logic, zero SQLite, zero ML runtimes, zero HTTP.

pub mod cabi;
pub mod cli;
pub mod control;
pub mod dto;
pub mod error;
pub mod jcs;
pub mod store;
pub mod strict_json;

pub use cabi::{
    ExecutionContext, WbCancelCallback, WbEventCallback, free_c_string, into_c_string,
    run_cabi_call, run_cabi_call_with_events,
};
pub use cli::run_cli;
pub use control::{CancellationToken, CollectingSink, EventEmitter, EventSink};
pub use dto::{
    ARTIFACT_SCHEMA_VERSION, Accelerator, Anchor, ArtifactRef, AudioDurability, AudioEncoding,
    BlockRole, Bookmark, ByteRange, Capabilities, CommercialUse, ContextPosition, Coverage,
    CoverageStatus, DerivationIdentity, Event, ExecutionProfile, ExecutionResult, Gender,
    Invocation, LanguageRange, LicenceAppliesTo, LicenceInfo, Limits, MasteringOptions,
    MentionEvidence, OPERATION_VERSION, OperationCapability, PackAxis, PackAxisValue,
    PackDefinition, ProfileEntry, Provenance, QualityObservation, QualitySeverity, Request,
    RuntimeHints, SampleRange, SchemaVersions, SemanticExecutionProfile, SpanKind, SpeakerKind,
    StyleRange, SynthesisContext, SynthesisIdentity, SynthesisVoiceBinding, TELEMETRY_VERSION,
    TelemetryAttributes, TelemetryComponent, TelemetryHost, TelemetryKind, TelemetryProcess,
    TelemetryRecord, TelemetrySeverity, TextStyle, TimingInterval, TransportKind, WIRE_VERSION,
    derivation_key, is_compatible_wire_version, is_valid_schema_id, is_valid_sha256, synthesis_key,
};
pub use error::{ErrorCode, ProtocolError, Result, WireError};
pub use jcs::{
    DEFAULT_MAX_JSON_BYTES, JsonBudget, canonical_bytes, canonical_sha256, sha256_hex,
    sha256_reader, verify_canonical_json,
};
pub use store::{
    DEFAULT_MAX_INPUT_BYTES, DEFAULT_MAX_MODEL_BYTES, DEFAULT_MAX_OBJECT_BYTES,
    DEFAULT_MAX_OUTPUT_BYTES, DEFAULT_MAX_READS, DEFAULT_MAX_STREAM_BYTES, Store, StoreLimits,
    StoreStats, forget_process_verified,
};
pub use strict_json::{
    MAX_JSON_DEPTH, MAX_SAFE_INTEGER, MIN_SAFE_INTEGER, from_slice_strict, from_str_strict,
    parse_strict_value,
};
