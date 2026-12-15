use crate::error::{Result, WireError};
use crate::strict_json::parse_strict_value;
use serde::Serialize;
use serde_json::Value;
use sha2::{Digest, Sha256};
use std::io::{self, Read, Write};

/// Default maximum JSON artifact size (32 MiB).
pub const DEFAULT_MAX_JSON_BYTES: usize = 32 * 1024 * 1024;

/// Compute lowercase 64-character hexadecimal SHA-256 digest of a byte slice.
pub fn sha256_hex(bytes: &[u8]) -> String {
    let digest = Sha256::digest(bytes);
    hex_lower(&digest)
}

/// Stream-hash a reader in O(1) RAM while enforcing `max_bytes`.
pub fn sha256_reader<R: Read>(mut reader: R, max_bytes: u64) -> Result<(String, u64)> {
    let mut hasher = Sha256::new();
    let mut buf = [0u8; 64 * 1024];
    let mut total: u64 = 0;
    loop {
        let n = reader.read(&mut buf)?;
        if n == 0 {
            break;
        }
        total = total.saturating_add(n as u64);
        if total > max_bytes {
            return Err(WireError::resource_exhausted(format!(
                "stream exceeds byte limit ({max_bytes} bytes)"
            )));
        }
        hasher.update(&buf[..n]);
    }
    Ok((hex_lower(&hasher.finalize()), total))
}

fn hex_lower(bytes: &[u8]) -> String {
    const HEX: &[u8; 16] = b"0123456789abcdef";
    let mut out = String::with_capacity(bytes.len() * 2);
    for &b in bytes {
        out.push(HEX[(b >> 4) as usize] as char);
        out.push(HEX[(b & 0x0F) as usize] as char);
    }
    out
}

/// Non-allocating byte-budget preflight writer.
///
/// Rejects oversized values before canonicalization allocates object-sorting buffers.
pub struct JsonBudget {
    limit: usize,
    written: usize,
    attempted: usize,
}

impl JsonBudget {
    pub const fn new(limit: usize) -> Self {
        Self {
            limit,
            written: 0,
            attempted: 0,
        }
    }

    pub const fn written(&self) -> usize {
        self.written
    }

    pub const fn attempted(&self) -> usize {
        self.attempted
    }
}

impl Write for JsonBudget {
    fn write(&mut self, buf: &[u8]) -> io::Result<usize> {
        self.attempted = self.written.saturating_add(buf.len());
        if self.attempted > self.limit {
            return Err(io::Error::other("JSON byte budget exceeded"));
        }
        self.written = self.attempted;
        Ok(buf.len())
    }

    fn flush(&mut self) -> io::Result<()> {
        Ok(())
    }
}

struct BoundedVecWriter {
    bytes: Vec<u8>,
    limit: usize,
    attempted: usize,
}

impl BoundedVecWriter {
    fn new(limit: usize) -> Self {
        Self {
            bytes: Vec::new(),
            limit,
            attempted: 0,
        }
    }
}

impl Write for BoundedVecWriter {
    fn write(&mut self, buf: &[u8]) -> io::Result<usize> {
        self.attempted = self.bytes.len().saturating_add(buf.len());
        if self.attempted > self.limit {
            return Err(io::Error::other("canonical JSON byte budget exceeded"));
        }
        self.bytes.extend_from_slice(buf);
        Ok(buf.len())
    }

    fn flush(&mut self) -> io::Result<()> {
        Ok(())
    }
}

/// Write a `serde_json::Value` in exact RFC 8785 JCS canonical form.
///
/// Object keys are ordered strictly by UTF-16 code units (RFC 8785 §3.2.3),
/// and scalar numbers/strings use RFC 8785 / ES6 formatting via `serde_jcs`.
fn write_jcs_value<W: Write>(writer: &mut W, value: &Value) -> io::Result<()> {
    match value {
        Value::Object(map) => {
            let mut entries: Vec<(&str, &Value)> =
                map.iter().map(|(k, v)| (k.as_str(), v)).collect();
            entries.sort_by(|(a, _), (b, _)| a.encode_utf16().cmp(b.encode_utf16()));
            writer.write_all(b"{")?;
            for (idx, (k, v)) in entries.iter().enumerate() {
                if idx > 0 {
                    writer.write_all(b",")?;
                }
                serde_jcs::to_writer(&mut *writer, k).map_err(io::Error::other)?;
                writer.write_all(b":")?;
                write_jcs_value(writer, v)?;
            }
            writer.write_all(b"}")
        }
        Value::Array(items) => {
            writer.write_all(b"[")?;
            for (idx, item) in items.iter().enumerate() {
                if idx > 0 {
                    writer.write_all(b",")?;
                }
                write_jcs_value(writer, item)?;
            }
            writer.write_all(b"]")
        }
        Value::Number(num) => {
            // Normalize -0.0 to 0 per RFC 8785 §3.2.2.3 before delegating to serde_jcs.
            if let Some(f) = num.as_f64()
                && f == 0.0
            {
                return writer.write_all(b"0");
            }
            serde_jcs::to_writer(writer, num).map_err(io::Error::other)
        }
        Value::Null | Value::Bool(_) | Value::String(_) => {
            serde_jcs::to_writer(writer, value).map_err(io::Error::other)
        }
    }
}

/// Serialize a value to RFC 8785 JCS canonical UTF-8 bytes with single-pass budget preflight.
pub fn canonical_bytes<T: Serialize>(value: &T, max_bytes: usize) -> Result<Vec<u8>> {
    let mut budget = JsonBudget::new(max_bytes);
    if let Err(err) = serde_json::to_writer(&mut budget, value) {
        if budget.attempted() > max_bytes {
            return Err(WireError::resource_exhausted(format!(
                "JSON payload exceeds limit ({} > {} bytes)",
                budget.attempted(),
                max_bytes
            )));
        }
        return Err(WireError::invalid_input(format!(
            "JSON serialization failed: {err}"
        )));
    }
    let json_val = serde_json::to_value(value)
        .map_err(|err| WireError::invalid_input(format!("JSON value conversion failed: {err}")))?;
    let mut out = BoundedVecWriter::new(max_bytes);
    if let Err(err) = write_jcs_value(&mut out, &json_val) {
        if out.attempted > max_bytes {
            return Err(WireError::resource_exhausted(format!(
                "canonical JSON payload exceeds limit ({} > {} bytes)",
                out.attempted, max_bytes
            )));
        }
        return Err(WireError::invalid_input(format!(
            "RFC 8785 canonicalization failed: {err}"
        )));
    }
    Ok(out.bytes)
}

/// Serialize a value to RFC 8785 JCS bytes and compute its SHA-256 hex digest.
pub fn canonical_sha256<T: Serialize>(value: &T, max_bytes: usize) -> Result<(Vec<u8>, String)> {
    let bytes = canonical_bytes(value, max_bytes)?;
    let digest = sha256_hex(&bytes);
    Ok((bytes, digest))
}

/// Strictly parse UTF-8 bytes and verify they are exact RFC 8785 JCS canonical JSON.
pub fn verify_canonical_json(bytes: &[u8]) -> Result<Value> {
    let text = std::str::from_utf8(bytes)
        .map_err(|e| WireError::integrity_failure(format!("artifact is not valid UTF-8: {e}")))?;
    let value = parse_strict_value(text).map_err(|e| {
        WireError::integrity_failure(format!("strict JSON check failed: {}", e.message))
    })?;
    let mut expected = Vec::with_capacity(bytes.len());
    write_jcs_value(&mut expected, &value).map_err(|e| {
        WireError::integrity_failure(format!("artifact cannot be canonicalized: {e}"))
    })?;
    if expected != bytes {
        return Err(WireError::integrity_failure(
            "JSON artifact is not RFC 8785 canonical JSON",
        ));
    }
    Ok(value)
}
