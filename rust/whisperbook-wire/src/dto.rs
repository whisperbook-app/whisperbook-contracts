use crate::error::{ProtocolError, Result, WireError};
use crate::jcs::{DEFAULT_MAX_JSON_BYTES, canonical_sha256};
use crate::strict_json::MAX_SAFE_INTEGER;
use serde::{Deserialize, Serialize};
use serde_json::{Map, Value};
use std::collections::{BTreeMap, BTreeSet};

pub const WIRE_VERSION: &str = "2.1.0";
pub const ARTIFACT_SCHEMA_VERSION: u32 = 2;
pub const OPERATION_VERSION: u32 = 2;
pub const TELEMETRY_VERSION: u32 = 2;

/// SemVer major-2 wire compatibility check (`2.x.y`, optional `-pre`/`+build`).
pub fn is_compatible_wire_version(version: &str) -> bool {
    let core = version.split(['-', '+']).next().unwrap_or("");
    let mut parts = core.split('.');
    match (parts.next(), parts.next(), parts.next(), parts.next()) {
        (Some("2"), Some(minor), Some(patch), None) => {
            !minor.is_empty()
                && minor.bytes().all(|b| b.is_ascii_digit())
                && !patch.is_empty()
                && patch.bytes().all(|b| b.is_ascii_digit())
        }
        _ => false,
    }
}

/// Content-addressed artifact pointer (`common.schema.json#/$defs/artifact_ref`).
#[derive(Debug, Clone, PartialEq, Eq, Hash, Serialize, Deserialize)]
#[serde(deny_unknown_fields)]
pub struct ArtifactRef {
    pub schema_id: String,
    pub schema_version: u32,
    pub sha256: String,
    pub media_type: String,
    pub byte_length: u64,
}

impl ArtifactRef {
    /// Validate structural wire format without performing store I/O.
    pub fn validate_format(&self) -> Result<()> {
        if !is_valid_schema_id(&self.schema_id) {
            return Err(WireError::invalid_input(format!(
                "invalid schema_id: {:?}",
                self.schema_id
            )));
        }
        if self.schema_version == 0 {
            return Err(WireError::invalid_input("schema_version must be >= 1"));
        }
        if !is_valid_sha256(&self.sha256) {
            return Err(WireError::invalid_input(format!(
                "invalid sha256 digest: {:?}",
                self.sha256
            )));
        }
        if self.media_type.is_empty() {
            return Err(WireError::invalid_input("media_type cannot be empty"));
        }
        if self.byte_length > MAX_SAFE_INTEGER as u64 {
            return Err(WireError::invalid_input(
                "byte_length exceeds IEEE-754 safe integer limit",
            ));
        }
        Ok(())
    }
}

/// Validate a 64-character lowercase hexadecimal SHA-256 string.
pub fn is_valid_sha256(s: &str) -> bool {
    s.len() == 64
        && s.bytes()
            .all(|b| b.is_ascii_digit() || (b'a'..=b'f').contains(&b))
}

/// Validate a Contracts `whisperbook.<ident>` schema identifier.
pub fn is_valid_schema_id(s: &str) -> bool {
    let Some(rest) = s.strip_prefix("whisperbook.") else {
        return false;
    };
    let mut bytes = rest.bytes();
    let Some(first) = bytes.next() else {
        return false;
    };
    first.is_ascii_lowercase()
        && bytes.all(|b| b.is_ascii_lowercase() || b.is_ascii_digit() || b == b'_')
}

/// Half-open UTF-8 byte interval `[start, end)`.
#[derive(Debug, Clone, Copy, PartialEq, Eq, Hash, Serialize, Deserialize)]
#[serde(deny_unknown_fields)]
pub struct ByteRange {
    pub start: u64,
    pub end: u64,
}

/// Half-open audio sample frame interval.
#[derive(Debug, Clone, Copy, PartialEq, Eq, Hash, Serialize, Deserialize)]
#[serde(deny_unknown_fields)]
pub struct SampleRange {
    pub start_frame: u64,
    pub end_frame: u64,
    pub sample_rate: u64,
}

#[derive(Debug, Clone, Copy, PartialEq, Eq, Hash, Serialize, Deserialize)]
#[serde(rename_all = "snake_case")]
pub enum CoverageStatus {
    Partial,
    Complete,
}

#[derive(Debug, Clone, PartialEq, Eq, Serialize, Deserialize)]
#[serde(deny_unknown_fields)]
pub struct Coverage {
    pub status: CoverageStatus,
    #[serde(default, skip_serializing_if = "Option::is_none")]
    pub source_ranges: Option<Vec<ByteRange>>,
    #[serde(default, skip_serializing_if = "Option::is_none")]
    pub missing_ranges: Option<Vec<ByteRange>>,
}

#[derive(Debug, Clone, Copy, PartialEq, Eq, Hash, Serialize, Deserialize)]
#[serde(rename_all = "snake_case")]
pub enum Accelerator {
    Cpu,
    Gpu,
    Npu,
}

/// Advisory hardware execution hints excluded from derivation keys and cache identity.
#[derive(Debug, Clone, Default, PartialEq, Serialize, Deserialize)]
pub struct RuntimeHints {
    #[serde(default, skip_serializing_if = "Option::is_none")]
    pub num_threads: Option<u64>,
    #[serde(default, skip_serializing_if = "Option::is_none")]
    pub accelerator: Option<Accelerator>,
    #[serde(default, skip_serializing_if = "Option::is_none")]
    pub batch_size: Option<u64>,
    #[serde(flatten)]
    pub extra: BTreeMap<String, Value>,
}

/// Output-affecting profile identity hashed into `derivation_key` and `wanted_key`.
#[derive(Debug, Clone, PartialEq, Serialize, Deserialize)]
#[serde(deny_unknown_fields)]
pub struct SemanticExecutionProfile {
    pub profile_id: String,
    pub adapter_id: String,
    pub adapter_version: String,
    pub model_assets: Vec<ArtifactRef>,
    pub semantic_settings: Map<String, Value>,
}

/// Executable profile carried in a request (`common.schema.json#/$defs/execution_profile`).
#[derive(Debug, Clone, PartialEq, Serialize, Deserialize)]
#[serde(deny_unknown_fields)]
pub struct ExecutionProfile {
    pub profile_id: String,
    pub adapter_id: String,
    pub adapter_version: String,
    pub model_assets: Vec<ArtifactRef>,
    pub semantic_settings: Map<String, Value>,
    #[serde(default, skip_serializing_if = "Option::is_none")]
    pub runtime_hints: Option<RuntimeHints>,
}

impl ExecutionProfile {
    /// Strip advisory `runtime_hints` to obtain canonical semantic identity.
    pub fn to_semantic(&self) -> SemanticExecutionProfile {
        SemanticExecutionProfile {
            profile_id: self.profile_id.clone(),
            adapter_id: self.adapter_id.clone(),
            adapter_version: self.adapter_version.clone(),
            model_assets: self.model_assets.clone(),
            semantic_settings: self.semantic_settings.clone(),
        }
    }
}

/// Resource limits carried on an [`Invocation`] (`common.schema.json#/$defs/limits`).
#[derive(Debug, Clone, Default, PartialEq, Eq, Serialize, Deserialize)]
#[serde(deny_unknown_fields)]
pub struct Limits {
    #[serde(default, skip_serializing_if = "Option::is_none")]
    pub max_input_bytes: Option<u64>,
    #[serde(default, skip_serializing_if = "Option::is_none")]
    pub max_output_bytes: Option<u64>,
    #[serde(default, skip_serializing_if = "Option::is_none")]
    pub max_wall_ms: Option<u64>,
    #[serde(default, skip_serializing_if = "Option::is_none")]
    pub max_memory_bytes: Option<u64>,
}

/// Operation request (`request.schema.json`).
#[derive(Debug, Clone, PartialEq, Serialize, Deserialize)]
#[serde(deny_unknown_fields)]
pub struct Request {
    pub operation_id: String,
    pub operation_version: u32,
    pub payload: Value,
    pub input_artifacts: Vec<ArtifactRef>,
    pub required_features: Vec<String>,
    pub execution_profile: ExecutionProfile,
}

impl Request {
    /// Construct the canonical [`DerivationIdentity`] (strips `runtime_hints` and `input_artifacts`).
    pub fn derivation_identity(&self) -> DerivationIdentity {
        let features: BTreeSet<String> = self.required_features.iter().cloned().collect();
        DerivationIdentity {
            operation_id: self.operation_id.clone(),
            operation_version: self.operation_version,
            payload: self.payload.clone(),
            required_features: features.into_iter().collect(),
            execution_profile: self.execution_profile.to_semantic(),
        }
    }

    /// Compute the deterministic RFC 8785 JCS + SHA-256 derivation key for this request.
    pub fn derivation_key(&self) -> Result<String> {
        derivation_key(self)
    }
}

/// Execution invocation envelope (`invocation.schema.json`).
#[derive(Debug, Clone, PartialEq, Serialize, Deserialize)]
#[serde(deny_unknown_fields)]
pub struct Invocation {
    pub execution_id: String,
    pub attempt_id: String,
    pub request: Request,
    #[serde(default, skip_serializing_if = "Option::is_none")]
    pub limits: Option<Limits>,
}

/// Canonical derivation identity (`derivation-identity.schema.json`).
#[derive(Debug, Clone, PartialEq, Serialize, Deserialize)]
#[serde(deny_unknown_fields)]
pub struct DerivationIdentity {
    pub operation_id: String,
    pub operation_version: u32,
    pub payload: Value,
    pub required_features: Vec<String>,
    pub execution_profile: SemanticExecutionProfile,
}

/// Compute the RFC 8785 + SHA-256 derivation key for any v2 [`Request`].
///
/// Strictly invariant to `execution_profile.runtime_hints` and `input_artifacts` grant ordering.
pub fn derivation_key(request: &Request) -> Result<String> {
    let identity = request.derivation_identity();
    let (_, sha) = canonical_sha256(&identity, DEFAULT_MAX_JSON_BYTES)?;
    Ok(sha)
}

#[derive(Debug, Clone, PartialEq, Eq, Serialize, Deserialize)]
#[serde(deny_unknown_fields)]
pub struct SynthesisVoiceBinding {
    pub engine_id: String,
    pub preset_id: String,
    pub model_assets: Vec<ArtifactRef>,
}

#[derive(Debug, Clone, Copy, PartialEq, Eq, Serialize, Deserialize)]
#[serde(rename_all = "snake_case")]
pub enum ContextPosition {
    Before,
    After,
}

#[derive(Debug, Clone, PartialEq, Eq, Serialize, Deserialize)]
#[serde(deny_unknown_fields)]
pub struct SynthesisContext {
    pub text: String,
    pub position: ContextPosition,
    pub language: String,
}

/// Canonical synthesis cache identity (`synthesis-identity.schema.json`).
#[derive(Debug, Clone, PartialEq, Serialize, Deserialize)]
#[serde(deny_unknown_fields)]
pub struct SynthesisIdentity {
    pub operation_id: String,
    pub operation_version: u32,
    pub engine_text: String,
    pub language: String,
    pub voice_binding: SynthesisVoiceBinding,
    pub execution_profile: SemanticExecutionProfile,
    pub output_settings: Map<String, Value>,
    #[serde(default, skip_serializing_if = "Option::is_none")]
    pub pronunciation_digest: Option<String>,
    pub context: Vec<SynthesisContext>,
    pub variant_id: String,
    pub required_features: Vec<String>,
}

/// Compute the deterministic RFC 8785 + SHA-256 synthesis cache key.
pub fn synthesis_key(identity: &SynthesisIdentity) -> Result<String> {
    let (_, sha) = canonical_sha256(identity, DEFAULT_MAX_JSON_BYTES)?;
    Ok(sha)
}

#[derive(Debug, Clone, Copy, PartialEq, Eq, Hash, Serialize, Deserialize)]
#[serde(rename_all = "snake_case")]
pub enum QualitySeverity {
    Info,
    Warning,
    Error,
}

#[derive(Debug, Clone, PartialEq, Eq, Serialize, Deserialize)]
#[serde(deny_unknown_fields)]
pub struct QualityObservation {
    pub code: String,
    pub message: String,
    pub severity: QualitySeverity,
}

#[derive(Debug, Clone, PartialEq, Serialize, Deserialize)]
#[serde(deny_unknown_fields)]
pub struct Provenance {
    pub adapter_id: String,
    pub adapter_version: String,
    pub execution_profile: SemanticExecutionProfile,
    pub diagnostic: bool,
}

/// Terminal execution result (`result.schema.json`).
#[derive(Debug, Clone, PartialEq, Serialize, Deserialize)]
#[serde(deny_unknown_fields)]
pub struct ExecutionResult {
    pub input_dependencies: Vec<ArtifactRef>,
    pub output_refs: Vec<ArtifactRef>,
    pub coverage: Coverage,
    pub implementation_provenance: Provenance,
    pub quality_observations: Vec<QualityObservation>,
}

#[derive(Debug, Clone, Copy, PartialEq, Eq, Hash, Serialize, Deserialize)]
#[serde(rename_all = "snake_case")]
pub enum AudioEncoding {
    Opus,
    Wav,
    PcmS16le,
    M4b,
}

#[derive(Debug, Clone, Copy, PartialEq, Eq, Hash, Serialize, Deserialize)]
#[serde(rename_all = "snake_case")]
pub enum AudioDurability {
    Committed,
    Preview,
}

/// Streamed execution event (`event.schema.json`).
#[derive(Debug, Clone, PartialEq, Serialize, Deserialize)]
#[serde(tag = "type", rename_all = "snake_case", deny_unknown_fields)]
pub enum Event {
    Progress {
        execution_id: String,
        attempt_id: String,
        sequence: u64,
        done: u64,
        total: u64,
        #[serde(default, skip_serializing_if = "Option::is_none")]
        message: Option<String>,
    },
    Artifact {
        execution_id: String,
        attempt_id: String,
        sequence: u64,
        artifact: ArtifactRef,
    },
    AudioChunk {
        execution_id: String,
        attempt_id: String,
        sequence: u64,
        audio: ArtifactRef,
        sample_range: SampleRange,
        channels: u64,
        encoding: AudioEncoding,
        durability: AudioDurability,
    },
    Completed {
        execution_id: String,
        attempt_id: String,
        sequence: u64,
        result: ExecutionResult,
    },
    Failed {
        execution_id: String,
        attempt_id: String,
        sequence: u64,
        error: ProtocolError,
    },
    Cancelled {
        execution_id: String,
        attempt_id: String,
        sequence: u64,
        error: ProtocolError,
    },
}

impl Event {
    pub fn sequence(&self) -> u64 {
        match self {
            Self::Progress { sequence, .. }
            | Self::Artifact { sequence, .. }
            | Self::AudioChunk { sequence, .. }
            | Self::Completed { sequence, .. }
            | Self::Failed { sequence, .. }
            | Self::Cancelled { sequence, .. } => *sequence,
        }
    }

    pub fn is_terminal(&self) -> bool {
        matches!(
            self,
            Self::Completed { .. } | Self::Failed { .. } | Self::Cancelled { .. }
        )
    }
}

/// Anchor into a source snapshot (`common.schema.json#/$defs/anchor`).
#[derive(Debug, Clone, PartialEq, Eq, Serialize, Deserialize)]
#[serde(deny_unknown_fields)]
pub struct Anchor {
    pub source_snapshot: ArtifactRef,
    pub range: ByteRange,
    pub quote: String,
    pub prefix: String,
    pub suffix: String,
}

/// Source-anchored listener bookmark (`common.schema.json#/$defs/bookmark`).
#[derive(Debug, Clone, PartialEq, Eq, Serialize, Deserialize)]
#[serde(deny_unknown_fields)]
pub struct Bookmark {
    pub bookmark_id: String,
    pub anchor: Anchor,
    #[serde(default, skip_serializing_if = "Option::is_none")]
    pub note: Option<String>,
    pub created_at: String,
}

#[derive(Debug, Clone, Copy, PartialEq, Eq, Hash, Serialize, Deserialize)]
#[serde(rename_all = "snake_case")]
pub enum SpeakerKind {
    Candidate,
    Narrator,
    Unknown,
}

#[derive(Debug, Clone, Copy, PartialEq, Eq, Hash, Serialize, Deserialize)]
#[serde(rename_all = "snake_case")]
pub enum Gender {
    Female,
    Male,
    Unknown,
}

#[derive(Debug, Clone, Copy, PartialEq, Eq, Hash, Serialize, Deserialize)]
#[serde(rename_all = "snake_case")]
pub enum BlockRole {
    Narration,
    Dialogue,
    Heading,
    Note,
    Furniture,
    Verse,
    Blockquote,
    Table,
    Unknown,
}

#[derive(Debug, Clone, Copy, PartialEq, Eq, Hash, Serialize, Deserialize)]
#[serde(rename_all = "snake_case")]
pub enum SpanKind {
    Narration,
    Dialogue,
    Thought,
    StageDirection,
}

#[derive(Debug, Clone, PartialEq, Eq, Serialize, Deserialize)]
#[serde(deny_unknown_fields)]
pub struct LanguageRange {
    pub range: ByteRange,
    pub language: String,
}

#[derive(Debug, Clone, Copy, PartialEq, Eq, Hash, Serialize, Deserialize)]
#[serde(rename_all = "snake_case")]
pub enum TextStyle {
    Italic,
    Bold,
}

#[derive(Debug, Clone, PartialEq, Eq, Serialize, Deserialize)]
#[serde(deny_unknown_fields)]
pub struct StyleRange {
    pub range: ByteRange,
    pub style: TextStyle,
}

#[derive(Debug, Clone, PartialEq, Serialize, Deserialize)]
#[serde(deny_unknown_fields)]
pub struct MasteringOptions {
    #[serde(default, skip_serializing_if = "Option::is_none")]
    pub target_lufs: Option<f64>,
    #[serde(default, skip_serializing_if = "Option::is_none")]
    pub trim_ms: Option<u64>,
    #[serde(default, skip_serializing_if = "Option::is_none")]
    pub fade_ms: Option<u64>,
}

#[derive(Debug, Clone, PartialEq, Eq, Serialize, Deserialize)]
#[serde(deny_unknown_fields)]
pub struct TimingInterval {
    pub text_range: ByteRange,
    pub start_frame: u64,
    pub end_frame: u64,
}

#[derive(Debug, Clone, PartialEq, Eq, Serialize, Deserialize)]
#[serde(deny_unknown_fields)]
pub struct MentionEvidence {
    pub mentions: ArtifactRef,
    pub mention_id: String,
}

// ---- Capabilities & Pack Options (`capabilities.schema.json`, `pack-options.schema.json`) ----

#[derive(Debug, Clone, Copy, PartialEq, Eq, Hash, Serialize, Deserialize)]
#[serde(rename_all = "snake_case")]
pub enum TransportKind {
    InProcess,
    PluginBinder,
    CompanionHttps,
}

#[derive(Debug, Clone, PartialEq, Eq, Serialize, Deserialize)]
#[serde(deny_unknown_fields)]
pub struct SchemaVersions {
    pub schema_id: String,
    pub versions: Vec<u32>,
}

#[derive(Debug, Clone, PartialEq, Eq, Serialize, Deserialize)]
#[serde(deny_unknown_fields)]
pub struct PackAxisValue {
    pub value: String,
    pub labels: BTreeMap<String, String>,
}

#[derive(Debug, Clone, PartialEq, Eq, Serialize, Deserialize)]
#[serde(deny_unknown_fields)]
pub struct PackAxis {
    pub axis_id: String,
    pub labels: BTreeMap<String, String>,
    pub values: Vec<PackAxisValue>,
}

#[derive(Debug, Clone, PartialEq, Eq, Serialize, Deserialize)]
#[serde(deny_unknown_fields)]
pub struct PackDefinition {
    pub pack_id: String,
    pub labels: BTreeMap<String, String>,
    pub axes: Vec<PackAxis>,
}

#[derive(Debug, Clone, Copy, PartialEq, Eq, Hash, Serialize, Deserialize)]
#[serde(rename_all = "snake_case")]
pub enum LicenceAppliesTo {
    Model,
    Runtime,
    Voice,
    Data,
}

#[derive(Debug, Clone, Copy, PartialEq, Eq, Hash, Serialize, Deserialize)]
#[serde(rename_all = "snake_case")]
pub enum CommercialUse {
    Allowed,
    Blocked,
    Unknown,
}

#[derive(Debug, Clone, PartialEq, Eq, Serialize, Deserialize)]
#[serde(deny_unknown_fields)]
pub struct LicenceInfo {
    pub name: String,
    #[serde(default, skip_serializing_if = "Option::is_none")]
    pub spdx: Option<String>,
    pub applies_to: LicenceAppliesTo,
    pub commercial_use: CommercialUse,
    pub acceptance_required: bool,
    #[serde(default, skip_serializing_if = "Option::is_none")]
    pub text: Option<ArtifactRef>,
    #[serde(default, skip_serializing_if = "Option::is_none")]
    pub permissive_fallback: Option<String>,
}

#[derive(Debug, Clone, PartialEq, Serialize, Deserialize)]
#[serde(deny_unknown_fields)]
pub struct ProfileEntry {
    pub profile_id: String,
    pub adapter_id: String,
    pub adapter_version: String,
    pub model_assets: Vec<ArtifactRef>,
    pub semantic_settings: Map<String, Value>,
    #[serde(default, skip_serializing_if = "Option::is_none")]
    pub default_runtime_hints: Option<RuntimeHints>,
    #[serde(default, skip_serializing_if = "Option::is_none")]
    pub languages: Option<Vec<String>>,
    #[serde(default, skip_serializing_if = "Option::is_none")]
    pub features: Option<Vec<String>>,
    #[serde(default, skip_serializing_if = "Option::is_none")]
    pub pack: Option<PackDefinition>,
    #[serde(default, skip_serializing_if = "Option::is_none")]
    pub option_values: Option<BTreeMap<String, String>>,
    #[serde(default, skip_serializing_if = "Option::is_none")]
    pub licences: Option<Vec<LicenceInfo>>,
}

impl ProfileEntry {
    /// Extract the pure semantic identity tuple (excludes all capability-only fields).
    pub fn to_semantic_profile(&self) -> SemanticExecutionProfile {
        SemanticExecutionProfile {
            profile_id: self.profile_id.clone(),
            adapter_id: self.adapter_id.clone(),
            adapter_version: self.adapter_version.clone(),
            model_assets: self.model_assets.clone(),
            semantic_settings: self.semantic_settings.clone(),
        }
    }

    /// Construct a valid request [`ExecutionProfile`] from this capability entry, stripping
    /// capability-only metadata (`pack`, `option_values`, `licences`, `languages`, `features`).
    pub fn to_execution_profile(&self, hints: Option<RuntimeHints>) -> ExecutionProfile {
        ExecutionProfile {
            profile_id: self.profile_id.clone(),
            adapter_id: self.adapter_id.clone(),
            adapter_version: self.adapter_version.clone(),
            model_assets: self.model_assets.clone(),
            semantic_settings: self.semantic_settings.clone(),
            runtime_hints: hints.or_else(|| self.default_runtime_hints.clone()),
        }
    }
}

#[derive(Debug, Clone, PartialEq, Serialize, Deserialize)]
#[serde(deny_unknown_fields)]
pub struct OperationCapability {
    pub operation_id: String,
    pub operation_versions: Vec<u32>,
    pub input_schema_versions: Vec<SchemaVersions>,
    pub output_schema_versions: Vec<SchemaVersions>,
    pub features: Vec<String>,
    pub languages: Vec<String>,
    pub media_types: Vec<String>,
    pub profiles: Vec<ProfileEntry>,
}

#[derive(Debug, Clone, PartialEq, Serialize, Deserialize)]
#[serde(deny_unknown_fields)]
pub struct Capabilities {
    pub wire_version: String,
    pub adapter_id: String,
    pub adapter_version: String,
    #[serde(default, skip_serializing_if = "Option::is_none")]
    pub transport: Option<TransportKind>,
    pub operations: Vec<OperationCapability>,
    pub diagnostic: bool,
}

// ---- Telemetry (`telemetry-record.schema.json`) ----

#[derive(Debug, Clone, Copy, PartialEq, Eq, Hash, Serialize, Deserialize)]
#[serde(rename_all = "snake_case")]
pub enum TelemetryKind {
    Metric,
    Log,
}

#[derive(Debug, Clone, Copy, PartialEq, Eq, Hash, Serialize, Deserialize)]
#[serde(rename_all = "snake_case")]
pub enum TelemetrySeverity {
    Info,
    Warn,
    Error,
}

#[derive(Debug, Clone, Copy, PartialEq, Eq, Hash, Serialize, Deserialize)]
#[serde(rename_all = "snake_case")]
pub enum TelemetryComponent {
    App,
    Document,
    Cast,
    Voice,
    Conductor,
    Companion,
}

#[derive(Debug, Clone, Copy, PartialEq, Eq, Hash, Serialize, Deserialize)]
#[serde(rename_all = "snake_case")]
pub enum TelemetryHost {
    Phone,
    Plugin,
    Server,
}

#[derive(Debug, Clone, Copy, PartialEq, Eq, Hash, Serialize, Deserialize)]
#[serde(rename_all = "snake_case")]
pub enum TelemetryProcess {
    Main,
    Import,
    Preparation,
    Modelsetup,
    Plugin,
    Worker,
    Server,
}

#[derive(Debug, Clone, Default, PartialEq, Eq, Serialize, Deserialize)]
#[serde(deny_unknown_fields)]
pub struct TelemetryAttributes {
    #[serde(default, skip_serializing_if = "Option::is_none")]
    pub component: Option<TelemetryComponent>,
    #[serde(default, skip_serializing_if = "Option::is_none")]
    pub host: Option<TelemetryHost>,
    #[serde(default, skip_serializing_if = "Option::is_none")]
    pub process: Option<TelemetryProcess>,
    #[serde(default, skip_serializing_if = "Option::is_none")]
    pub operation_id: Option<String>,
    #[serde(default, skip_serializing_if = "Option::is_none")]
    pub profile_id: Option<String>,
    #[serde(default, skip_serializing_if = "Option::is_none")]
    pub accelerator: Option<Accelerator>,
    #[serde(default, skip_serializing_if = "Option::is_none")]
    pub adapter_version: Option<String>,
    #[serde(default, skip_serializing_if = "Option::is_none")]
    pub app_version: Option<String>,
    #[serde(default, skip_serializing_if = "Option::is_none")]
    pub error_code: Option<String>,
    #[serde(default, skip_serializing_if = "Option::is_none")]
    pub book_hash: Option<String>,
    #[serde(default, skip_serializing_if = "Option::is_none")]
    pub job_hash: Option<String>,
    #[serde(default, skip_serializing_if = "Option::is_none")]
    pub device_hash: Option<String>,
    #[serde(default, skip_serializing_if = "Option::is_none")]
    pub thermal_status: Option<u8>,
    #[serde(default, skip_serializing_if = "Option::is_none")]
    pub screen_on: Option<bool>,
    #[serde(default, skip_serializing_if = "Option::is_none")]
    pub charging: Option<bool>,
}

#[derive(Debug, Clone, PartialEq, Serialize, Deserialize)]
#[serde(deny_unknown_fields)]
pub struct TelemetryRecord {
    pub telemetry_version: u32,
    pub kind: TelemetryKind,
    pub name: String,
    pub time_unix_ms: u64,
    #[serde(default, skip_serializing_if = "Option::is_none")]
    pub value: Option<f64>,
    #[serde(default, skip_serializing_if = "Option::is_none")]
    pub unit: Option<String>,
    #[serde(default, skip_serializing_if = "Option::is_none")]
    pub severity: Option<TelemetrySeverity>,
    pub attributes: TelemetryAttributes,
}
