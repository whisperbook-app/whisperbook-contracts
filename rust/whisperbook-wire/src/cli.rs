use crate::cabi::ExecutionContext;
use crate::control::{CancellationToken, EventEmitter, EventSink};
use crate::dto::{Capabilities, Event, Invocation};
use crate::error::{Result, WireError};
use crate::jcs::{DEFAULT_MAX_JSON_BYTES, canonical_bytes};
use crate::store::{Store, StoreLimits};
use crate::strict_json::from_str_strict;
use serde_json::Value;
use std::io::{Read, Write};
use std::path::PathBuf;

/// NDJSON stdout sink writing one compact JSON event per line and flushing immediately.
struct NdjsonSink<W: Write> {
    out: W,
    succeeded: bool,
}

impl<W: Write> EventSink for NdjsonSink<W> {
    fn emit(&mut self, event: Event) -> Result<()> {
        if matches!(event, Event::Completed { .. }) {
            self.succeeded = true;
        }
        let line = serde_json::to_string(&event)?;
        writeln!(self.out, "{line}")?;
        self.out.flush()?;
        Ok(())
    }
}

/// Uniform Contracts v2.0 CLI runner supporting:
/// - `describe` → prints canonical [`Capabilities`] JSON to stdout
/// - `execute --store <PATH>` → reads one [`Invocation`] strictly from stdin, executes, and
///   streams one JSON [`Event`] per line to stdout (diagnostics go only to stderr).
pub fn run_cli<D, E, R, WOut, WErr>(
    args: &[String],
    mut stdin: R,
    mut stdout: WOut,
    mut stderr: WErr,
    describe_fn: D,
    execute_fn: E,
) -> i32
where
    D: FnOnce() -> Result<Capabilities>,
    E: FnOnce(&mut ExecutionContext<'_>) -> Result<()>,
    R: Read,
    WOut: Write,
    WErr: Write,
{
    match args.first().map(String::as_str) {
        Some("describe") => match describe_fn() {
            Ok(caps) => match canonical_bytes(&caps, DEFAULT_MAX_JSON_BYTES) {
                Ok(bytes) => {
                    if stdout.write_all(&bytes).is_ok()
                        && stdout.write_all(b"\n").is_ok()
                        && stdout.flush().is_ok()
                    {
                        0
                    } else {
                        let _ = writeln!(stderr, "failed writing describe output");
                        1
                    }
                }
                Err(err) => {
                    let _ = writeln!(stderr, "describe serialization error: {err}");
                    1
                }
            },
            Err(err) => {
                let _ = writeln!(stderr, "describe error: {err}");
                1
            }
        },
        Some("execute") => {
            let store_path = match parse_store_flag(&args[1..]) {
                Ok(path) => path,
                Err(err) => {
                    let _ = writeln!(stderr, "{err}");
                    return 2;
                }
            };

            let mut raw = String::new();
            if let Err(err) = stdin.read_to_string(&mut raw) {
                let wire_err = WireError::invalid_input(format!("failed reading stdin: {err}"));
                let mut sink = NdjsonSink {
                    out: stdout,
                    succeeded: false,
                };
                let mut emitter = EventEmitter::new(&mut sink, "unknown", "unknown");
                let _ = emitter.terminal_error(&wire_err);
                return 1;
            }

            let (fallback_exec, fallback_attempt) = extract_ids_best_effort(&raw);
            let mut sink = NdjsonSink {
                out: stdout,
                succeeded: false,
            };

            let invocation: Invocation = match from_str_strict(&raw) {
                Ok(inv) => inv,
                Err(err) => {
                    let _ = writeln!(stderr, "invalid invocation: {err}");
                    let mut emitter = EventEmitter::new(&mut sink, fallback_exec, fallback_attempt);
                    let _ = emitter.terminal_error(&err);
                    return 1;
                }
            };

            let limits = StoreLimits::from_invocation_limits(invocation.limits.as_ref());
            let store = Store::granted(&store_path, &invocation.request.input_artifacts, limits);
            let cancel = CancellationToken::from_limits(invocation.limits.as_ref());
            let exec_id = invocation.execution_id.clone();
            let attempt_id = invocation.attempt_id.clone();

            let mut ctx = ExecutionContext {
                invocation,
                store,
                cancel,
                emitter: EventEmitter::new(&mut sink, exec_id, attempt_id),
            };

            let res = match ctx.cancel.check() {
                Ok(()) => execute_fn(&mut ctx),
                Err(err) => Err(err),
            };

            match res {
                Ok(()) => {
                    if !ctx.emitter.has_terminal() {
                        let err = WireError::unavailable(
                            "processor completed without emitting a terminal event",
                        );
                        let _ = ctx.emitter.failed(&err);
                    }
                }
                Err(err) => {
                    let _ = writeln!(stderr, "execution error: {err}");
                    if !ctx.emitter.has_terminal() {
                        let _ = ctx.emitter.terminal_error(&err);
                    }
                }
            }

            if sink.succeeded { 0 } else { 1 }
        }
        _ => {
            let _ = writeln!(
                stderr,
                "usage: <processor> describe | execute --store <PATH>"
            );
            2
        }
    }
}

fn parse_store_flag(rest: &[String]) -> Result<PathBuf> {
    let mut i = 0;
    while i < rest.len() {
        if rest[i] == "--store" {
            if let Some(val) = rest.get(i + 1)
                && !val.is_empty()
            {
                return Ok(PathBuf::from(val));
            }
            return Err(WireError::invalid_input(
                "--store requires a non-empty path",
            ));
        } else if let Some(val) = rest[i].strip_prefix("--store=") {
            if !val.is_empty() {
                return Ok(PathBuf::from(val));
            }
            return Err(WireError::invalid_input(
                "--store= requires a non-empty path",
            ));
        }
        i += 1;
    }
    Err(WireError::invalid_input("execute requires --store <PATH>"))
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
