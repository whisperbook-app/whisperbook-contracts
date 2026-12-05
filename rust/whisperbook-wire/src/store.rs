use crate::dto::{ARTIFACT_SCHEMA_VERSION, ArtifactRef, Limits, is_valid_sha256};
use crate::error::{Result, WireError};
use crate::jcs::{canonical_bytes, sha256_hex, sha256_reader, verify_canonical_json};
use serde::{Serialize, de::DeserializeOwned};
use serde_json::Value;
use sha2::{Digest, Sha256};
use std::collections::{HashMap, HashSet, VecDeque};
use std::fs::{self, File, OpenOptions};
use std::io::{Read, Write};
use std::path::{Path, PathBuf};
use std::sync::{
    Arc, Mutex,
    atomic::{AtomicU64, AtomicUsize, Ordering},
};
use std::time::{Duration, SystemTime, UNIX_EPOCH};

/// Default per-object in-memory read/JSON cap (32 MiB).
pub const DEFAULT_MAX_OBJECT_BYTES: usize = 32 * 1024 * 1024;
/// Default streaming binary verification cap for non-model artifacts (1 GiB).
pub const DEFAULT_MAX_STREAM_BYTES: u64 = 1024 * 1024 * 1024;
/// Default O(1)-RAM streaming verification cap for pinned `whisperbook.model_asset` weights (8 GiB).
pub const DEFAULT_MAX_MODEL_BYTES: u64 = 8 * 1024 * 1024 * 1024;
/// Default aggregate non-model input byte budget per invocation (512 MiB).
pub const DEFAULT_MAX_INPUT_BYTES: u64 = 512 * 1024 * 1024;
/// Default aggregate output byte budget per invocation (512 MiB).
pub const DEFAULT_MAX_OUTPUT_BYTES: u64 = 512 * 1024 * 1024;
/// Default maximum distinct object reads per invocation.
pub const DEFAULT_MAX_READS: usize = 16_384;

const PROCESS_VERIFIED_CAP: usize = 16 * 1024;
const SETTLED_DURATION: Duration = Duration::from_secs(2);

/// Effective I/O budgets applied to one [`Store`] instance.
#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub struct StoreLimits {
    pub max_object_bytes: usize,
    pub max_stream_bytes: u64,
    pub max_model_bytes: u64,
    pub max_input_bytes: u64,
    pub max_output_bytes: u64,
    pub max_reads: usize,
}

impl Default for StoreLimits {
    fn default() -> Self {
        Self {
            max_object_bytes: DEFAULT_MAX_OBJECT_BYTES,
            max_stream_bytes: DEFAULT_MAX_STREAM_BYTES,
            max_model_bytes: DEFAULT_MAX_MODEL_BYTES,
            max_input_bytes: DEFAULT_MAX_INPUT_BYTES,
            max_output_bytes: DEFAULT_MAX_OUTPUT_BYTES,
            max_reads: DEFAULT_MAX_READS,
        }
    }
}

impl StoreLimits {
    /// Overlay invocation-specified [`Limits`] onto defaults.
    pub fn from_invocation_limits(limits: Option<&Limits>) -> Self {
        let mut out = Self::default();
        if let Some(l) = limits {
            if let Some(max_in) = l.max_input_bytes {
                out.max_input_bytes = max_in;
                out.max_stream_bytes = out.max_stream_bytes.min(max_in);
                out.max_model_bytes = out.max_model_bytes.min(max_in);
            }
            if let Some(max_out) = l.max_output_bytes {
                out.max_output_bytes = max_out;
            }
        }
        out
    }
}

/// Runtime I/O counters for observability and testing.
#[derive(Debug, Clone, Copy, Default, PartialEq, Eq)]
pub struct StoreStats {
    pub disk_reads: usize,
    pub cache_hits: usize,
    pub disk_writes: usize,
    pub noop_writes: usize,
    pub bytes_read: u64,
    pub bytes_written: u64,
}

#[derive(Debug, Clone, Copy, PartialEq, Eq)]
struct FileFingerprint {
    dev: u64,
    ino: u64,
    len: u64,
    mtime: (i64, i64),
    ctime: (i64, i64),
}

impl FileFingerprint {
    #[cfg(unix)]
    fn from_metadata(meta: &fs::Metadata) -> Option<Self> {
        use std::os::unix::fs::MetadataExt;
        Some(Self {
            dev: meta.dev(),
            ino: meta.ino(),
            len: meta.len(),
            mtime: (meta.mtime(), meta.mtime_nsec()),
            ctime: (meta.ctime(), meta.ctime_nsec()),
        })
    }

    #[cfg(not(unix))]
    fn from_metadata(_meta: &fs::Metadata) -> Option<Self> {
        None
    }

    fn is_settled(&self, now: Duration) -> bool {
        let to_ns = |(s, ns): (i64, i64)| i128::from(s) * 1_000_000_000 + i128::from(ns);
        let latest = to_ns(self.mtime).max(to_ns(self.ctime));
        (now.as_nanos() as i128) - latest >= SETTLED_DURATION.as_nanos() as i128
    }
}

struct ProcessVerifiedCache {
    entries: HashMap<(PathBuf, ArtifactRef), FileFingerprint>,
    order: VecDeque<(PathBuf, ArtifactRef)>,
}

static PROCESS_VERIFIED: Mutex<Option<ProcessVerifiedCache>> = Mutex::new(None);

fn with_process_verified<T>(f: impl FnOnce(&mut ProcessVerifiedCache) -> T) -> T {
    let mut guard = PROCESS_VERIFIED.lock().unwrap_or_else(|e| e.into_inner());
    let cache = guard.get_or_insert_with(|| ProcessVerifiedCache {
        entries: HashMap::new(),
        order: VecDeque::new(),
    });
    f(cache)
}

/// Clear all process-local verified fingerprints for a given store root (useful in tests).
pub fn forget_process_verified(root: &Path) {
    let canonical = fs::canonicalize(root).unwrap_or_else(|_| root.to_path_buf());
    with_process_verified(|c| {
        c.entries.retain(|(r, _), _| r != root && r != &canonical);
        c.order.retain(|(r, _)| r != root && r != &canonical);
    });
}

fn now_since_epoch() -> Duration {
    SystemTime::now()
        .duration_since(UNIX_EPOCH)
        .unwrap_or_default()
}

/// Unified Contracts v2.0 content-addressed artifact store (`<root>/objects/<sha256>`).
///
/// Features (ADR 0023):
/// - O(1) `HashSet<ArtifactRef>` grant enforcement with no artificial 1,024-grant cap.
/// - Per-invocation verified read & parsed JSON caches (eliminates triple disk reads).
/// - Process-local settled-mtime verify-once cache (`PROCESS_VERIFIED`) for streaming checks.
/// - Short-circuit no-op writes when identical content already exists (0 temp files, 0 `fsync`s).
/// - Symlink-safe `O_NOFOLLOW` opens and atomic `renameat2(RENAME_NOREPLACE)` / `hard_link` commit.
/// - `Invocation.limits` enforcement for both input and output byte budgets.
pub struct Store {
    root: PathBuf,
    grants: Option<HashSet<ArtifactRef>>,
    limits: StoreLimits,
    disk_reads: AtomicUsize,
    cache_hits: AtomicUsize,
    disk_writes: AtomicUsize,
    noop_writes: AtomicUsize,
    bytes_read: AtomicU64,
    model_bytes_read: AtomicU64,
    bytes_written: AtomicU64,
    read_cache: Mutex<HashMap<ArtifactRef, Arc<Vec<u8>>>>,
    parsed_cache: Mutex<HashMap<ArtifactRef, Arc<Value>>>,
}

impl Store {
    /// Create a processor-scoped store enforcing explicit O(1) grants and invocation limits.
    pub fn granted(root: impl AsRef<Path>, grants: &[ArtifactRef], limits: StoreLimits) -> Self {
        Self {
            root: root.as_ref().to_path_buf(),
            grants: Some(grants.iter().cloned().collect()),
            limits,
            disk_reads: AtomicUsize::new(0),
            cache_hits: AtomicUsize::new(0),
            disk_writes: AtomicUsize::new(0),
            noop_writes: AtomicUsize::new(0),
            bytes_read: AtomicU64::new(0),
            model_bytes_read: AtomicU64::new(0),
            bytes_written: AtomicU64::new(0),
            read_cache: Mutex::new(HashMap::new()),
            parsed_cache: Mutex::new(HashMap::new()),
        }
    }

    /// Create an unrestricted host/Companion store (no grant filter; still enforces integrity & limits).
    pub fn unrestricted(root: impl AsRef<Path>, limits: StoreLimits) -> Self {
        Self {
            root: root.as_ref().to_path_buf(),
            grants: None,
            limits,
            disk_reads: AtomicUsize::new(0),
            cache_hits: AtomicUsize::new(0),
            disk_writes: AtomicUsize::new(0),
            noop_writes: AtomicUsize::new(0),
            bytes_read: AtomicU64::new(0),
            model_bytes_read: AtomicU64::new(0),
            bytes_written: AtomicU64::new(0),
            read_cache: Mutex::new(HashMap::new()),
            parsed_cache: Mutex::new(HashMap::new()),
        }
    }

    pub fn root(&self) -> &Path {
        &self.root
    }

    pub fn limits(&self) -> StoreLimits {
        self.limits
    }

    pub fn stats(&self) -> StoreStats {
        StoreStats {
            disk_reads: self.disk_reads.load(Ordering::Relaxed),
            cache_hits: self.cache_hits.load(Ordering::Relaxed),
            disk_writes: self.disk_writes.load(Ordering::Relaxed),
            noop_writes: self.noop_writes.load(Ordering::Relaxed),
            bytes_read: self.bytes_read.load(Ordering::Relaxed),
            bytes_written: self.bytes_written.load(Ordering::Relaxed),
        }
    }

    /// Check whether `r` is explicitly granted to this store (always `true` if unrestricted).
    pub fn authorize(&self, r: &ArtifactRef) -> Result<()> {
        if let Some(grants) = &self.grants
            && !grants.contains(r)
        {
            return Err(WireError::invalid_input(format!(
                "artifact {} ({}) is not in input_artifacts grants",
                r.schema_id, r.sha256
            )));
        }
        r.validate_format()
    }

    /// Check whether a raw digest currently exists as a regular non-symlink object file.
    pub fn contains(&self, sha256: &str) -> Result<bool> {
        if !is_valid_sha256(sha256) {
            return Err(WireError::invalid_input("invalid sha256 digest"));
        }
        let objects = self.objects_dir_checked()?;
        let path = objects.join(sha256);
        match fs::symlink_metadata(&path) {
            Ok(meta) => {
                if !meta.file_type().is_file() {
                    return Err(WireError::integrity_failure(
                        "object entry is not a regular file",
                    ));
                }
                Ok(true)
            }
            Err(e) if e.kind() == std::io::ErrorKind::NotFound => Ok(false),
            Err(e) => Err(e.into()),
        }
    }

    /// Read and verify an artifact into memory, using the per-invocation read cache to avoid
    /// redundant disk reads and duplicate read-budget charges.
    pub fn read_bytes(&self, r: &ArtifactRef) -> Result<Arc<Vec<u8>>> {
        self.authorize(r)?;

        if let Some(cached) = self
            .read_cache
            .lock()
            .unwrap_or_else(|e| e.into_inner())
            .get(r)
            .cloned()
        {
            self.cache_hits.fetch_add(1, Ordering::Relaxed);
            return Ok(cached);
        }

        if r.byte_length > self.limits.max_object_bytes as u64 {
            return Err(WireError::resource_exhausted(format!(
                "artifact {} ({} bytes) exceeds in-memory limit ({} bytes); use verify_binary_stream",
                r.sha256, r.byte_length, self.limits.max_object_bytes
            )));
        }
        self.charge_read_budget(r.byte_length)?;

        let objects = self.objects_dir_checked()?;
        let path = objects.join(&r.sha256);
        let file = open_regular_nofollow(&path)?;
        let meta = file.metadata()?;
        let fingerprint = FileFingerprint::from_metadata(&meta);

        let mut bytes = Vec::with_capacity(r.byte_length.min(1024 * 1024) as usize);
        file.take((self.limits.max_object_bytes as u64).saturating_add(1))
            .read_to_end(&mut bytes)?;

        if bytes.len() > self.limits.max_object_bytes {
            return Err(WireError::resource_exhausted(format!(
                "artifact {} exceeds max_object_bytes ({})",
                r.sha256, self.limits.max_object_bytes
            )));
        }
        if bytes.len() as u64 != r.byte_length || sha256_hex(&bytes) != r.sha256 {
            return Err(WireError::integrity_failure(format!(
                "artifact {} hash or length mismatch",
                r.sha256
            )));
        }

        if let Some(fp) = fingerprint {
            self.record_process_verified(r, fp);
        }

        let arc = Arc::new(bytes);
        self.read_cache
            .lock()
            .unwrap_or_else(|e| e.into_inner())
            .insert(r.clone(), arc.clone());
        Ok(arc)
    }

    /// Verify a potentially large binary artifact in O(1) RAM via streaming SHA-256 and return its
    /// verified regular-file path. Reuses settled `PROCESS_VERIFIED` fingerprints across calls.
    ///
    /// Pinned `whisperbook.model_asset` files use the dedicated `max_model_bytes` streaming budget
    /// (8 GiB default) so multi-hundred-MB neural model packs do not exhaust invocation payload
    /// budgets, while still honoring any explicit `Invocation.limits.max_input_bytes` ceiling.
    pub fn verify_binary_stream(&self, r: &ArtifactRef) -> Result<PathBuf> {
        self.authorize(r)?;
        let is_model = r.schema_id == "whisperbook.model_asset";
        let stream_cap = if is_model {
            self.limits.max_model_bytes
        } else {
            self.limits.max_stream_bytes
        };
        if r.byte_length > stream_cap {
            return Err(WireError::resource_exhausted(format!(
                "binary artifact {} ({} bytes) exceeds {} ({} bytes)",
                r.sha256,
                r.byte_length,
                if is_model {
                    "max_model_bytes"
                } else {
                    "max_stream_bytes"
                },
                stream_cap
            )));
        }

        let objects = self.objects_dir_checked()?;
        let path = objects.join(&r.sha256);
        let file = open_regular_nofollow(&path)?;
        let meta = file.metadata()?;
        if meta.len() != r.byte_length {
            return Err(WireError::integrity_failure(format!(
                "binary artifact {} length mismatch: expected {}, got {}",
                r.sha256,
                r.byte_length,
                meta.len()
            )));
        }

        if let Some(fp) = FileFingerprint::from_metadata(&meta)
            && self.is_process_verified_settled(r, fp)
        {
            self.cache_hits.fetch_add(1, Ordering::Relaxed);
            return Ok(path);
        }

        if is_model && self.limits.max_model_bytes > self.limits.max_input_bytes {
            self.charge_model_read_budget(r.byte_length)?;
        } else {
            self.charge_read_budget(r.byte_length)?;
        }
        let (actual_sha, actual_len) = sha256_reader(file, stream_cap)?;
        if actual_len != r.byte_length || actual_sha != r.sha256 {
            return Err(WireError::integrity_failure(format!(
                "binary artifact {} digest or length mismatch",
                r.sha256
            )));
        }

        if let Some(fp) = FileFingerprint::from_metadata(&meta) {
            self.record_process_verified(r, fp);
        }
        Ok(path)
    }

    /// Read, verify canonical RFC 8785 JCS bytes & schema envelope, and cache a parsed JSON value.
    pub fn read_json_value(
        &self,
        r: &ArtifactRef,
        expected_schema_id: &str,
        accepted_versions: &[u32],
    ) -> Result<Arc<Value>> {
        self.authorize(r)?;
        if r.schema_id != expected_schema_id || r.media_type != "application/json" {
            return Err(WireError::invalid_input(format!(
                "expected JSON artifact {expected_schema_id}, got {} ({})",
                r.schema_id, r.media_type
            )));
        }
        if !accepted_versions.contains(&r.schema_version) {
            return Err(WireError::unsupported(format!(
                "unsupported schema_version {} for {}",
                r.schema_version, r.schema_id
            )));
        }

        if let Some(cached) = self
            .parsed_cache
            .lock()
            .unwrap_or_else(|e| e.into_inner())
            .get(r)
            .cloned()
        {
            self.cache_hits.fetch_add(1, Ordering::Relaxed);
            return Ok(cached);
        }

        let bytes = self.read_bytes(r)?;
        let value = verify_canonical_json(&bytes)?;

        let sid = value.get("schema_id").and_then(Value::as_str);
        let sv = value.get("schema_version").and_then(Value::as_u64);
        if sid != Some(expected_schema_id) || sv != Some(u64::from(r.schema_version)) {
            return Err(WireError::integrity_failure(format!(
                "JSON envelope mismatch for {}: expected ({expected_schema_id}, {}), got ({sid:?}, {sv:?})",
                r.sha256, r.schema_version
            )));
        }

        let arc = Arc::new(value);
        self.parsed_cache
            .lock()
            .unwrap_or_else(|e| e.into_inner())
            .insert(r.clone(), arc.clone());
        Ok(arc)
    }

    /// Read and deserialize a typed Contracts v2.0 JSON artifact (`schema_version == 2`).
    pub fn read_json<T: DeserializeOwned>(
        &self,
        r: &ArtifactRef,
        expected_schema_id: &str,
    ) -> Result<T> {
        self.read_json_versions(r, expected_schema_id, &[ARTIFACT_SCHEMA_VERSION])
    }

    /// Read and deserialize a typed JSON artifact accepting explicit `accepted_versions`.
    pub fn read_json_versions<T: DeserializeOwned>(
        &self,
        r: &ArtifactRef,
        expected_schema_id: &str,
        accepted_versions: &[u32],
    ) -> Result<T> {
        let val = self.read_json_value(r, expected_schema_id, accepted_versions)?;
        serde_json::from_value((*val).clone())
            .map_err(|e| WireError::invalid_input(format!("artifact deserialization failed: {e}")))
    }

    /// Write raw bytes content-addressed by SHA-256.
    ///
    /// Short-circuits as a zero-write / zero-fsync no-op when `objects/<sha256>` already exists
    /// with identical bytes. Never overwrites on collision (`IntegrityFailure`).
    pub fn put_bytes(
        &self,
        schema_id: &str,
        schema_version: u32,
        media_type: &str,
        bytes: &[u8],
    ) -> Result<ArtifactRef> {
        let byte_len = bytes.len() as u64;
        if bytes.len() > self.limits.max_object_bytes {
            return Err(WireError::resource_exhausted(format!(
                "output {schema_id} ({byte_len} bytes) exceeds max_object_bytes ({})",
                self.limits.max_object_bytes
            )));
        }
        self.charge_write_budget(byte_len)?;

        let artifact = ArtifactRef {
            schema_id: schema_id.to_string(),
            schema_version,
            sha256: sha256_hex(bytes),
            media_type: media_type.to_string(),
            byte_length: byte_len,
        };
        artifact.validate_format()?;

        let objects = self.ensure_objects_dir()?;
        let dest = objects.join(&artifact.sha256);

        // Fast-path no-op: avoid temp file creation and fsync when identical object already exists.
        match fs::symlink_metadata(&dest) {
            Ok(_) => {
                if !existing_matches(&dest, bytes)? {
                    return Err(WireError::integrity_failure(format!(
                        "digest collision: existing object {} differs from new bytes",
                        artifact.sha256
                    )));
                }
                self.noop_writes.fetch_add(1, Ordering::Relaxed);
                return Ok(artifact);
            }
            Err(e) if e.kind() == std::io::ErrorKind::NotFound => {}
            Err(e) => return Err(e.into()),
        }

        let mut tmp = tempfile::NamedTempFile::new_in(&objects)?;
        tmp.as_file_mut().write_all(bytes)?;
        tmp.as_file_mut().sync_all()?;

        let tmp_path = tmp.into_temp_path();
        let commit_res = commit_no_replace(tmp_path.as_ref(), &dest);
        match commit_res {
            Ok(()) => {
                // On renameat2(RENAME_NOREPLACE), tmp_path was atomically moved to dest;
                // on hard_link, dropping tmp_path unlinks the temporary name cleanly.
                let _ = tmp_path.close();
                open_dir_nofollow(&objects)?.sync_all()?;
                self.disk_writes.fetch_add(1, Ordering::Relaxed);
                Ok(artifact)
            }
            Err(e) if e.kind() == std::io::ErrorKind::AlreadyExists => {
                let _ = tmp_path.close();
                if !existing_matches(&dest, bytes)? {
                    return Err(WireError::integrity_failure(format!(
                        "digest collision during concurrent commit for {}",
                        artifact.sha256
                    )));
                }
                self.noop_writes.fetch_add(1, Ordering::Relaxed);
                Ok(artifact)
            }
            Err(e) => {
                let _ = tmp_path.close();
                Err(e.into())
            }
        }
    }

    /// Stream a potentially large binary file (such as a multi-hundred-MB model asset) directly into
    /// the CAS store in O(1) RAM without hitting `max_object_bytes`.
    pub fn put_binary_file(
        &self,
        schema_id: &str,
        schema_version: u32,
        media_type: &str,
        src_path: &Path,
    ) -> Result<ArtifactRef> {
        let mut src = open_regular_nofollow(src_path)?;
        let byte_len = src.metadata()?.len();
        let is_model = schema_id == "whisperbook.model_asset";
        let cap = if is_model {
            self.limits.max_model_bytes
        } else {
            self.limits
                .max_stream_bytes
                .min(self.limits.max_output_bytes)
        };
        if byte_len > cap {
            return Err(WireError::resource_exhausted(format!(
                "streamed output {schema_id} ({byte_len} bytes) exceeds limit ({cap} bytes)"
            )));
        }
        if !is_model {
            self.charge_write_budget(byte_len)?;
        }

        let objects = self.ensure_objects_dir()?;
        let mut tmp = tempfile::NamedTempFile::new_in(&objects)?;
        let mut hasher = Sha256::new();
        let mut buf = [0u8; 64 * 1024];
        let mut written = 0u64;
        loop {
            let n = src.read(&mut buf)?;
            if n == 0 {
                break;
            }
            written = written.saturating_add(n as u64);
            if written > cap {
                return Err(WireError::resource_exhausted(format!(
                    "streamed output {schema_id} exceeded limit ({cap} bytes)"
                )));
            }
            hasher.update(&buf[..n]);
            tmp.as_file_mut().write_all(&buf[..n])?;
        }
        tmp.as_file_mut().sync_all()?;

        let sha = format!("{:x}", hasher.finalize());
        let artifact = ArtifactRef {
            schema_id: schema_id.to_string(),
            schema_version,
            sha256: sha,
            media_type: media_type.to_string(),
            byte_length: written,
        };
        artifact.validate_format()?;

        let dest = objects.join(&artifact.sha256);
        let tmp_path = tmp.into_temp_path();
        match commit_no_replace(tmp_path.as_ref(), &dest) {
            Ok(()) => {
                let _ = tmp_path.close();
                open_dir_nofollow(&objects)?.sync_all()?;
                self.disk_writes.fetch_add(1, Ordering::Relaxed);
                Ok(artifact)
            }
            Err(e) if e.kind() == std::io::ErrorKind::AlreadyExists => {
                let _ = tmp_path.close();
                let existing = open_regular_nofollow(&dest)?;
                let (existing_sha, existing_len) = sha256_reader(existing, cap)?;
                if existing_len != artifact.byte_length || existing_sha != artifact.sha256 {
                    return Err(WireError::integrity_failure(format!(
                        "digest collision: existing object {} differs from streamed file",
                        artifact.sha256
                    )));
                }
                self.noop_writes.fetch_add(1, Ordering::Relaxed);
                Ok(artifact)
            }
            Err(e) => {
                let _ = tmp_path.close();
                Err(e.into())
            }
        }
    }

    /// Serialize `value` to canonical RFC 8785 JCS bytes with single-pass budget preflight and
    /// store it as a Contracts v2.0 JSON artifact (`schema_version = 2`).
    pub fn put_json<T: Serialize>(&self, schema_id: &str, value: &T) -> Result<ArtifactRef> {
        self.put_json_versioned(schema_id, ARTIFACT_SCHEMA_VERSION, value)
    }

    /// Serialize `value` to canonical RFC 8785 JCS bytes with an explicit `schema_version`.
    pub fn put_json_versioned<T: Serialize>(
        &self,
        schema_id: &str,
        schema_version: u32,
        value: &T,
    ) -> Result<ArtifactRef> {
        let bytes = canonical_bytes(value, self.limits.max_object_bytes)?;
        self.put_bytes(schema_id, schema_version, "application/json", &bytes)
    }

    /// Read raw object bytes directly by digest (permitted only on [`Store::unrestricted`]).
    pub fn read_raw_ungranted(&self, sha256: &str) -> Result<Vec<u8>> {
        if self.grants.is_some() {
            return Err(WireError::invalid_input(
                "ungranted raw read is forbidden on a grant-enforcing store",
            ));
        }
        if !is_valid_sha256(sha256) {
            return Err(WireError::invalid_input("invalid sha256 digest"));
        }
        let objects = self.objects_dir_checked()?;
        let path = objects.join(sha256);
        let file = open_regular_nofollow(&path)?;
        let len = file.metadata()?.len();
        if len > self.limits.max_object_bytes as u64 {
            return Err(WireError::resource_exhausted(format!(
                "object {sha256} exceeds max_object_bytes"
            )));
        }
        self.charge_read_budget(len)?;
        let mut bytes = Vec::with_capacity(len.min(1024 * 1024) as usize);
        file.take((self.limits.max_object_bytes as u64).saturating_add(1))
            .read_to_end(&mut bytes)?;
        if sha256_hex(&bytes) != sha256 {
            return Err(WireError::integrity_failure(format!(
                "object {sha256} digest mismatch on disk"
            )));
        }
        Ok(bytes)
    }

    fn charge_read_budget(&self, byte_len: u64) -> Result<()> {
        let reads = self.disk_reads.fetch_add(1, Ordering::Relaxed);
        if reads >= self.limits.max_reads {
            return Err(WireError::resource_exhausted(format!(
                "store read count exceeded limit ({})",
                self.limits.max_reads
            )));
        }
        let prev = self.bytes_read.fetch_add(byte_len, Ordering::Relaxed);
        if prev.saturating_add(byte_len) > self.limits.max_input_bytes {
            return Err(WireError::resource_exhausted(format!(
                "store input byte budget exceeded ({} > {} bytes)",
                prev.saturating_add(byte_len),
                self.limits.max_input_bytes
            )));
        }
        Ok(())
    }

    fn charge_model_read_budget(&self, byte_len: u64) -> Result<()> {
        let reads = self.disk_reads.fetch_add(1, Ordering::Relaxed);
        if reads >= self.limits.max_reads {
            return Err(WireError::resource_exhausted(format!(
                "store read count exceeded limit ({})",
                self.limits.max_reads
            )));
        }
        let prev = self.model_bytes_read.fetch_add(byte_len, Ordering::Relaxed);
        if prev.saturating_add(byte_len) > self.limits.max_model_bytes {
            return Err(WireError::resource_exhausted(format!(
                "store model byte budget exceeded ({} > {} bytes)",
                prev.saturating_add(byte_len),
                self.limits.max_model_bytes
            )));
        }
        Ok(())
    }

    fn charge_write_budget(&self, byte_len: u64) -> Result<()> {
        let prev = self.bytes_written.fetch_add(byte_len, Ordering::Relaxed);
        if prev.saturating_add(byte_len) > self.limits.max_output_bytes {
            return Err(WireError::resource_exhausted(format!(
                "store output byte budget exceeded ({} > {} bytes)",
                prev.saturating_add(byte_len),
                self.limits.max_output_bytes
            )));
        }
        Ok(())
    }

    fn objects_dir_checked(&self) -> Result<PathBuf> {
        let objects = self.root.join("objects");
        let meta = fs::symlink_metadata(&objects)?;
        if meta.file_type().is_symlink() || !meta.file_type().is_dir() {
            return Err(WireError::integrity_failure(
                "objects directory cannot be a symlink or non-directory",
            ));
        }
        Ok(objects)
    }

    fn ensure_objects_dir(&self) -> Result<PathBuf> {
        let objects = self.root.join("objects");
        fs::create_dir_all(&objects)?;
        let meta = fs::symlink_metadata(&objects)?;
        if meta.file_type().is_symlink() || !meta.file_type().is_dir() {
            return Err(WireError::integrity_failure(
                "objects directory cannot be a symlink or non-directory",
            ));
        }
        Ok(objects)
    }

    fn cache_root_key(&self) -> PathBuf {
        fs::canonicalize(&self.root).unwrap_or_else(|_| self.root.clone())
    }

    fn is_process_verified_settled(&self, r: &ArtifactRef, fp: FileFingerprint) -> bool {
        let now = now_since_epoch();
        if !fp.is_settled(now) {
            return false;
        }
        let key = (self.cache_root_key(), r.clone());
        with_process_verified(|c| c.entries.get(&key).is_some_and(|saved| *saved == fp))
    }

    fn record_process_verified(&self, r: &ArtifactRef, fp: FileFingerprint) {
        let key = (self.cache_root_key(), r.clone());
        with_process_verified(|c| {
            if c.entries.insert(key.clone(), fp).is_none() {
                c.order.push_back(key);
                while c.order.len() > PROCESS_VERIFIED_CAP {
                    if let Some(evicted) = c.order.pop_front() {
                        c.entries.remove(&evicted);
                    }
                }
            }
        });
    }
}

#[cfg(any(target_os = "android", target_os = "linux"))]
fn commit_no_replace(tmp: &Path, dest: &Path) -> std::io::Result<()> {
    use std::ffi::CString;
    use std::os::unix::ffi::OsStrExt;
    let tmp_c = CString::new(tmp.as_os_str().as_bytes())
        .map_err(|_| std::io::Error::new(std::io::ErrorKind::InvalidInput, "NUL in store path"))?;
    let dest_c = CString::new(dest.as_os_str().as_bytes())
        .map_err(|_| std::io::Error::new(std::io::ErrorKind::InvalidInput, "NUL in store path"))?;
    // SAFETY: Both CString pointers are valid NUL-terminated path strings for the duration of the syscall.
    let status = unsafe {
        libc::syscall(
            libc::SYS_renameat2,
            libc::AT_FDCWD,
            tmp_c.as_ptr(),
            libc::AT_FDCWD,
            dest_c.as_ptr(),
            libc::RENAME_NOREPLACE,
        )
    };
    if status == 0 {
        Ok(())
    } else {
        Err(std::io::Error::last_os_error())
    }
}

#[cfg(not(any(target_os = "android", target_os = "linux")))]
fn commit_no_replace(tmp: &Path, dest: &Path) -> std::io::Result<()> {
    fs::hard_link(tmp, dest)
}

fn open_regular_nofollow(path: &Path) -> Result<File> {
    let meta = fs::symlink_metadata(path)?;
    if meta.file_type().is_symlink() || !meta.file_type().is_file() {
        return Err(WireError::integrity_failure(
            "artifact object must be a regular non-symlink file",
        ));
    }
    let mut opts = OpenOptions::new();
    opts.read(true);
    #[cfg(unix)]
    {
        use std::os::unix::fs::OpenOptionsExt;
        opts.custom_flags(libc::O_NOFOLLOW);
    }
    let file = opts.open(path).map_err(|e| {
        #[cfg(unix)]
        if e.raw_os_error() == Some(libc::ELOOP) {
            return WireError::integrity_failure(
                "artifact object must be a regular non-symlink file",
            );
        }
        WireError::from(e)
    })?;
    if !file.metadata()?.file_type().is_file() {
        return Err(WireError::integrity_failure(
            "artifact object must be a regular non-symlink file",
        ));
    }
    Ok(file)
}

fn open_dir_nofollow(path: &Path) -> Result<File> {
    let mut opts = OpenOptions::new();
    opts.read(true);
    #[cfg(unix)]
    {
        use std::os::unix::fs::OpenOptionsExt;
        opts.custom_flags(libc::O_NOFOLLOW);
    }
    let file = opts.open(path).map_err(|e| {
        #[cfg(unix)]
        if e.raw_os_error() == Some(libc::ELOOP) {
            return WireError::integrity_failure("objects directory cannot be a symlink");
        }
        WireError::from(e)
    })?;
    if !file.metadata()?.file_type().is_dir() {
        return Err(WireError::integrity_failure(
            "objects directory must be a directory",
        ));
    }
    Ok(file)
}

fn existing_matches(path: &Path, expected: &[u8]) -> Result<bool> {
    let file = open_regular_nofollow(path)?;
    if file.metadata()?.len() != expected.len() as u64 {
        return Ok(false);
    }
    let mut actual = Vec::with_capacity(expected.len().min(1024 * 1024));
    file.take((expected.len() as u64).saturating_add(1))
        .read_to_end(&mut actual)?;
    Ok(actual == expected)
}
