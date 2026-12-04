use serde::{Deserialize, Serialize};
use thiserror::Error;

/// The seven normative Contracts v2.0 error codes (`common.schema.json#/$defs/error`).
#[derive(Debug, Clone, Copy, PartialEq, Eq, Hash, Serialize, Deserialize)]
#[serde(rename_all = "snake_case")]
pub enum ErrorCode {
    Unsupported,
    InvalidInput,
    Conflict,
    ResourceExhausted,
    Unavailable,
    IntegrityFailure,
    Cancelled,
}

impl ErrorCode {
    /// Default retryability guideline per protocol code.
    pub const fn default_retryable(self) -> bool {
        matches!(
            self,
            Self::ResourceExhausted | Self::Unavailable | Self::Cancelled
        )
    }
}

/// Wire-level error payload (`common.schema.json#/$defs/error`).
#[derive(Debug, Clone, PartialEq, Eq, Serialize, Deserialize)]
#[serde(deny_unknown_fields)]
pub struct ProtocolError {
    pub code: ErrorCode,
    pub message: String,
    pub retryable: bool,
}

/// Rich Rust error type used across `whisperbook-wire` and processors.
#[derive(Debug, Clone, Error)]
#[error("{code:?}: {message}")]
pub struct WireError {
    pub code: ErrorCode,
    pub message: String,
    pub retryable: bool,
}

impl WireError {
    pub fn new(code: ErrorCode, message: impl Into<String>) -> Self {
        let mut msg = message.into();
        if msg.is_empty() {
            msg = format!("{code:?}");
        }
        Self {
            code,
            message: msg,
            retryable: code.default_retryable(),
        }
    }

    pub fn with_retryable(mut self, retryable: bool) -> Self {
        self.retryable = retryable;
        self
    }

    pub fn unsupported(message: impl Into<String>) -> Self {
        Self::new(ErrorCode::Unsupported, message)
    }

    pub fn invalid_input(message: impl Into<String>) -> Self {
        Self::new(ErrorCode::InvalidInput, message)
    }

    pub fn conflict(message: impl Into<String>) -> Self {
        Self::new(ErrorCode::Conflict, message)
    }

    pub fn resource_exhausted(message: impl Into<String>) -> Self {
        Self::new(ErrorCode::ResourceExhausted, message)
    }

    pub fn unavailable(message: impl Into<String>) -> Self {
        Self::new(ErrorCode::Unavailable, message)
    }

    pub fn integrity_failure(message: impl Into<String>) -> Self {
        Self::new(ErrorCode::IntegrityFailure, message)
    }

    pub fn cancelled(message: impl Into<String>) -> Self {
        Self::new(ErrorCode::Cancelled, message)
    }

    pub fn to_protocol_error(&self) -> ProtocolError {
        ProtocolError {
            code: self.code,
            message: self.message.clone(),
            retryable: self.retryable,
        }
    }
}

impl From<std::io::Error> for WireError {
    fn from(err: std::io::Error) -> Self {
        match err.kind() {
            std::io::ErrorKind::NotFound => {
                Self::integrity_failure(format!("artifact store I/O not found: {err}"))
            }
            std::io::ErrorKind::PermissionDenied => {
                Self::unavailable(format!("permission denied: {err}"))
            }
            _ => Self::unavailable(format!("I/O error: {err}")),
        }
    }
}

impl From<serde_json::Error> for WireError {
    fn from(err: serde_json::Error) -> Self {
        Self::invalid_input(format!("JSON error: {err}"))
    }
}

pub type Result<T> = std::result::Result<T, WireError>;
