use crate::control::{CancellationToken, EventEmitter, EventSink};
use crate::dto::{Event, Invocation};
use crate::error::{Result, WireError};
use crate::store::{Store, StoreLimits};
use crate::strict_json::from_str_strict;
use serde_json::Value;
use std::ffi::{CStr, CString, c_char, c_void};
use std::panic::{AssertUnwindSafe, catch_unwind};
use std::path::Path;

/// C callback invoked once per emitted event with a NUL-terminated UTF-8 JSON line.
pub type WbEventCallback = unsafe extern "C" fn(event_json: *const c_char, user_data: *mut c_void);

/// C callback polled cooperatively by processors; returning `true` requests cancellation.
pub type WbCancelCallback = unsafe extern "C" fn(user_data: *mut c_void) -> bool;

/// Execution context passed to processor handlers invoked via C ABI or CLI.
pub struct ExecutionContext<'a> {
    pub invocation: Invocation,
    pub store: Store,
    pub cancel: CancellationToken,
    pub emitter: EventEmitter<'a>,
}

/// Free a C string previously returned by [`run_cabi_call`], [`run_cabi_call_with_events`],
/// or [`into_c_string`]. Safe to call with NULL.
///
/// # Safety
/// `ptr` must be either null or a pointer previously allocated by `CString::into_raw` from this library.
pub unsafe fn free_c_string(ptr: *mut c_char) {
    if !ptr.is_null() {
        // SAFETY: Caller guarantees `ptr` came from `CString::into_raw` and is freed once.
        unsafe {
            drop(CString::from_raw(ptr));
        }
    }
}

/// Allocate a NUL-terminated C string from UTF-8 Rust text (replacing interior NULs defensively).
pub fn into_c_string(text: String) -> *mut c_char {
    let clean = if text.as_bytes().contains(&0) {
        text.replace('\0', "\u{FFFD}")
    } else {
        text
    };
    CString::new(clean)
        .unwrap_or_else(|_| CString::new("{\"error\":\"c_string_encoding_failed\"}").unwrap())
        .into_raw()
}

/// Uniform non-streaming C ABI entry point (`wb_<mod>_call`).
///
/// Returns a newly allocated JSON array string containing all emitted [`Event`]s, guaranteed to
/// end with a contract-compliant terminal event (`completed`, `failed`, or `cancelled`) even on
/// pre-execution parse errors or Rust panics. Free with [`free_c_string`].
///
/// # Safety
/// `invocation_json` and `store_path` must be valid NUL-terminated UTF-8 strings (or null, in
/// which case a terminal `failed` event is returned safely).
pub unsafe fn run_cabi_call<F>(
    invocation_json: *const c_char,
    store_path: *const c_char,
    handler: F,
) -> *mut c_char
where
    F: FnOnce(&mut ExecutionContext<'_>) -> Result<()>,
{
    // SAFETY: Forwarding pointers directly with no callbacks.
    unsafe {
        run_cabi_call_with_events(
            invocation_json,
            store_path,
            None,
            None,
            std::ptr::null_mut(),
            handler,
        )
    }
}

/// Uniform streaming + cancellable C ABI entry point (`wb_<mod>_call_with_events`).
///
/// Streams every event live via `event_cb` (when `Some`) AND returns the complete JSON array of
/// emitted events as a newly allocated C string (free with [`free_c_string`]).
///
/// # Safety
/// - `invocation_json` and `store_path` must be valid NUL-terminated C strings or null.
/// - If `event_cb` or `cancel_cb` are `Some`, they and `user_data` must remain valid for the
///   entire duration of this call (and `cancel_cb` must be safe to call from processor threads if
///   the handler clones [`CancellationToken`]).
pub unsafe fn run_cabi_call_with_events<F>(
    invocation_json: *const c_char,
    store_path: *const c_char,
    event_cb: Option<WbEventCallback>,
    cancel_cb: Option<WbCancelCallback>,
    user_data: *mut c_void,
    handler: F,
) -> *mut c_char
where
    F: FnOnce(&mut ExecutionContext<'_>) -> Result<()>,
{
    let raw_user_data = user_data as usize;
    let outcome = catch_unwind(AssertUnwindSafe(|| {
        let mut sink = CabiSink {
            events: Vec::new(),
            event_cb,
            user_data: raw_user_data,
        };

        let inv_str = match read_c_str(invocation_json, "invocation_json") {
            Ok(s) => s,
            Err(err) => {
                emit_pre_exec_failure(&mut sink, "unknown", "unknown", &err);
                return sink.events;
            }
        };

        let (fallback_exec_id, fallback_attempt_id) = extract_ids_best_effort(&inv_str);

        let store_str = match read_c_str(store_path, "store_path") {
            Ok(s) if !s.is_empty() => s,
            Ok(_) => {
                let err = WireError::invalid_input("store_path cannot be empty");
                emit_pre_exec_failure(&mut sink, &fallback_exec_id, &fallback_attempt_id, &err);
                return sink.events;
            }
            Err(err) => {
                emit_pre_exec_failure(&mut sink, &fallback_exec_id, &fallback_attempt_id, &err);
                return sink.events;
            }
        };

        let invocation: Invocation = match from_str_strict(&inv_str) {
            Ok(inv) => inv,
            Err(err) => {
                emit_pre_exec_failure(&mut sink, &fallback_exec_id, &fallback_attempt_id, &err);
                return sink.events;
            }
        };

        if invocation.execution_id.is_empty() || invocation.attempt_id.is_empty() {
            let err = WireError::invalid_input("execution_id and attempt_id must be non-empty");
            emit_pre_exec_failure(&mut sink, &fallback_exec_id, &fallback_attempt_id, &err);
            return sink.events;
        }

        let limits = StoreLimits::from_invocation_limits(invocation.limits.as_ref());
        let store = Store::granted(
            Path::new(&store_str),
            &invocation.request.input_artifacts,
            limits,
        );
        let mut cancel = CancellationToken::from_limits(invocation.limits.as_ref());
        if let Some(cb) = cancel_cb {
            cancel = cancel.with_external_poll(move || {
                // SAFETY: Caller guarantees `cancel_cb` and `user_data` are valid during the call.
                unsafe { cb(raw_user_data as *mut c_void) }
            });
        }

        let exec_id = invocation.execution_id.clone();
        let attempt_id = invocation.attempt_id.clone();
        let mut ctx = ExecutionContext {
            invocation,
            store,
            cancel,
            emitter: EventEmitter::new(&mut sink, exec_id, attempt_id),
        };

        let res = match ctx.cancel.check() {
            Ok(()) => handler(&mut ctx),
            Err(err) => Err(err),
        };

        match res {
            Ok(()) => {
                if !ctx.emitter.has_terminal() {
                    let err = WireError::unavailable(
                        "processor handler returned Ok without emitting a terminal event",
                    );
                    let _ = ctx.emitter.failed(&err);
                }
            }
            Err(err) => {
                if !ctx.emitter.has_terminal() {
                    let _ = ctx.emitter.terminal_error(&err);
                }
            }
        }

        sink.events
    }));

    let events = match outcome {
        Ok(ev) => ev,
        Err(payload) => {
            let panic_msg = panic_payload_message(&payload);
            let err = WireError::unavailable(format!("processor panicked: {panic_msg}"));
            let mut sink = CabiSink {
                events: Vec::new(),
                event_cb,
                user_data: raw_user_data,
            };
            emit_pre_exec_failure(&mut sink, "unknown", "unknown", &err);
            sink.events
        }
    };

    let serialized = serde_json::to_string(&events).unwrap_or_else(|_| "[]".to_string());
    into_c_string(serialized)
}

struct CabiSink {
    events: Vec<Event>,
    event_cb: Option<WbEventCallback>,
    user_data: usize,
}

impl EventSink for CabiSink {
    fn emit(&mut self, event: Event) -> Result<()> {
        if let Some(cb) = self.event_cb {
            let line = serde_json::to_string(&event)?;
            let cstr = CString::new(line.replace('\0', "\u{FFFD}"))
                .map_err(|e| WireError::unavailable(format!("CString failure: {e}")))?;
            // SAFETY: `cstr` is valid NUL-terminated UTF-8 for the synchronous duration of `cb`.
            unsafe {
                cb(cstr.as_ptr(), self.user_data as *mut c_void);
            }
        }
        self.events.push(event);
        Ok(())
    }
}

fn emit_pre_exec_failure(sink: &mut CabiSink, exec_id: &str, attempt_id: &str, err: &WireError) {
    let mut emitter = EventEmitter::new(sink, exec_id, attempt_id);
    let _ = emitter.terminal_error(err);
}

fn read_c_str(ptr: *const c_char, name: &str) -> Result<String> {
    if ptr.is_null() {
        return Err(WireError::invalid_input(format!("{name} pointer is null")));
    }
    // SAFETY: Caller guarantees non-null pointers are valid NUL-terminated C strings.
    let cstr = unsafe { CStr::from_ptr(ptr) };
    cstr.to_str()
        .map(ToOwned::to_owned)
        .map_err(|e| WireError::invalid_input(format!("{name} is not valid UTF-8: {e}")))
}

fn extract_ids_best_effort(raw: &str) -> (String, String) {
    if let Ok(Value::Object(map)) = serde_json::from_str::<Value>(raw) {
        let exec = map
            .get("execution_id")
            .and_then(Value::as_str)
            .filter(|s| !s.is_empty())
            .unwrap_or("unknown")
            .to_string();
        let attempt = map
            .get("attempt_id")
            .and_then(Value::as_str)
            .filter(|s| !s.is_empty())
            .unwrap_or("unknown")
            .to_string();
        return (exec, attempt);
    }
    ("unknown".to_string(), "unknown".to_string())
}

fn panic_payload_message(payload: &Box<dyn std::any::Any + Send>) -> String {
    if let Some(s) = payload.downcast_ref::<&str>() {
        (*s).to_string()
    } else if let Some(s) = payload.downcast_ref::<String>() {
        s.clone()
    } else {
        "unknown panic payload".to_string()
    }
}
