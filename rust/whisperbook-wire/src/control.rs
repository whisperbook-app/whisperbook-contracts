use crate::dto::{
    ArtifactRef, AudioDurability, AudioEncoding, Event, ExecutionResult, Limits, SampleRange,
};
use crate::error::{ErrorCode, ProtocolError, Result, WireError};
use std::sync::{
    Arc,
    atomic::{AtomicBool, Ordering},
};
use std::time::{Duration, Instant};

type CancelPollFn = dyn Fn() -> bool + Send + Sync;

/// Cooperative cancellation token combining an in-process flag, optional `Limits.max_wall_ms`
/// deadline, and an optional external poll callback (such as a C ABI cancel function).
#[derive(Clone)]
pub struct CancellationToken {
    cancelled: Arc<AtomicBool>,
    deadline: Option<Instant>,
    external_poll: Option<Arc<CancelPollFn>>,
}

impl Default for CancellationToken {
    fn default() -> Self {
        Self::new()
    }
}

impl CancellationToken {
    pub fn new() -> Self {
        Self {
            cancelled: Arc::new(AtomicBool::new(false)),
            deadline: None,
            external_poll: None,
        }
    }

    pub fn from_limits(limits: Option<&Limits>) -> Self {
        let mut token = Self::new();
        if let Some(ms) = limits.and_then(|l| l.max_wall_ms) {
            token.deadline = Instant::now().checked_add(Duration::from_millis(ms));
        }
        token
    }

    pub fn with_deadline(mut self, duration: Duration) -> Self {
        self.deadline = Instant::now().checked_add(duration);
        self
    }

    pub fn with_external_poll<F>(mut self, poll: F) -> Self
    where
        F: Fn() -> bool + Send + Sync + 'static,
    {
        self.external_poll = Some(Arc::new(poll));
        self
    }

    /// Signal cancellation to all clones of this token.
    pub fn cancel(&self) {
        self.cancelled.store(true, Ordering::Release);
    }

    /// Returns true if cancelled locally or via external poll callback.
    pub fn is_cancelled(&self) -> bool {
        if self.cancelled.load(Ordering::Acquire) {
            return true;
        }
        if let Some(poll) = &self.external_poll
            && poll()
        {
            self.cancelled.store(true, Ordering::Release);
            return true;
        }
        false
    }

    /// Returns true if the `max_wall_ms` deadline has elapsed.
    pub fn is_expired(&self) -> bool {
        self.deadline.is_some_and(|d| Instant::now() >= d)
    }

    /// Cooperative check returning `Err(Cancelled)` or `Err(ResourceExhausted)` when triggered.
    pub fn check(&self) -> Result<()> {
        if self.is_cancelled() {
            return Err(WireError::cancelled("execution cancelled by caller"));
        }
        if self.is_expired() {
            return Err(WireError::resource_exhausted(
                "execution exceeded max_wall_ms wall-clock limit",
            ));
        }
        Ok(())
    }
}

/// Sink receiving streamed Contracts v2.0 execution events.
pub trait EventSink {
    fn emit(&mut self, event: Event) -> Result<()>;
}

/// In-memory event collector implementing [`EventSink`].
#[derive(Debug, Default)]
pub struct CollectingSink {
    events: Vec<Event>,
}

impl CollectingSink {
    pub fn new() -> Self {
        Self::default()
    }

    pub fn events(&self) -> &[Event] {
        &self.events
    }

    pub fn into_events(self) -> Vec<Event> {
        self.events
    }
}

impl EventSink for CollectingSink {
    fn emit(&mut self, event: Event) -> Result<()> {
        self.events.push(event);
        Ok(())
    }
}

/// Enforces monotonic zero-based event sequences and single-terminal-event semantics.
pub struct EventEmitter<'a> {
    sink: &'a mut dyn EventSink,
    execution_id: String,
    attempt_id: String,
    next_sequence: u64,
    terminal_emitted: bool,
}

impl<'a> EventEmitter<'a> {
    pub fn new(
        sink: &'a mut dyn EventSink,
        execution_id: impl Into<String>,
        attempt_id: impl Into<String>,
    ) -> Self {
        Self {
            sink,
            execution_id: execution_id.into(),
            attempt_id: attempt_id.into(),
            next_sequence: 0,
            terminal_emitted: false,
        }
    }

    pub fn has_terminal(&self) -> bool {
        self.terminal_emitted
    }

    pub fn next_sequence(&self) -> u64 {
        self.next_sequence
    }

    fn emit_inner(&mut self, event: Event) -> Result<()> {
        if self.terminal_emitted {
            return Err(WireError::conflict(
                "cannot emit event after a terminal event has been published",
            ));
        }
        let is_term = event.is_terminal();
        self.sink.emit(event)?;
        self.next_sequence += 1;
        if is_term {
            self.terminal_emitted = true;
        }
        Ok(())
    }

    pub fn progress(&mut self, done: u64, total: u64, message: Option<String>) -> Result<()> {
        let event = Event::Progress {
            execution_id: self.execution_id.clone(),
            attempt_id: self.attempt_id.clone(),
            sequence: self.next_sequence,
            done,
            total,
            message,
        };
        self.emit_inner(event)
    }

    pub fn artifact(&mut self, artifact: ArtifactRef) -> Result<()> {
        let event = Event::Artifact {
            execution_id: self.execution_id.clone(),
            attempt_id: self.attempt_id.clone(),
            sequence: self.next_sequence,
            artifact,
        };
        self.emit_inner(event)
    }

    pub fn audio_chunk(
        &mut self,
        audio: ArtifactRef,
        sample_range: SampleRange,
        channels: u64,
        encoding: AudioEncoding,
        durability: AudioDurability,
    ) -> Result<()> {
        let event = Event::AudioChunk {
            execution_id: self.execution_id.clone(),
            attempt_id: self.attempt_id.clone(),
            sequence: self.next_sequence,
            audio,
            sample_range,
            channels,
            encoding,
            durability,
        };
        self.emit_inner(event)
    }

    pub fn completed(&mut self, result: ExecutionResult) -> Result<()> {
        let event = Event::Completed {
            execution_id: self.execution_id.clone(),
            attempt_id: self.attempt_id.clone(),
            sequence: self.next_sequence,
            result,
        };
        self.emit_inner(event)
    }

    pub fn failed(&mut self, error: &WireError) -> Result<()> {
        let event = Event::Failed {
            execution_id: self.execution_id.clone(),
            attempt_id: self.attempt_id.clone(),
            sequence: self.next_sequence,
            error: error.to_protocol_error(),
        };
        self.emit_inner(event)
    }

    pub fn cancelled(&mut self, message: impl Into<String>) -> Result<()> {
        let mut msg = message.into();
        if msg.is_empty() {
            msg = "cancelled".into();
        }
        let event = Event::Cancelled {
            execution_id: self.execution_id.clone(),
            attempt_id: self.attempt_id.clone(),
            sequence: self.next_sequence,
            error: ProtocolError {
                code: ErrorCode::Cancelled,
                message: msg,
                retryable: true,
            },
        };
        self.emit_inner(event)
    }

    /// Emit either `Cancelled` (if `error.code == ErrorCode::Cancelled`) or `Failed`.
    pub fn terminal_error(&mut self, error: &WireError) -> Result<()> {
        if error.code == ErrorCode::Cancelled {
            self.cancelled(error.message.clone())
        } else {
            self.failed(error)
        }
    }
}
