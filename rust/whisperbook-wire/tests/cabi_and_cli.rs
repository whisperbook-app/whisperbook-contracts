use serde_json::{Map, json};
use std::ffi::{CStr, CString, c_char, c_void};
use std::io::Cursor;
use std::sync::{
    Mutex,
    atomic::{AtomicBool, AtomicUsize, Ordering},
};
use std::thread;
use std::time::Duration;
use tempfile::TempDir;
use whisperbook_wire::{
    Capabilities, Coverage, CoverageStatus, ErrorCode, Event, ExecutionProfile, ExecutionResult,
    Invocation, Limits, OperationCapability, ProfileEntry, Provenance, Request, SchemaVersions,
    TransportKind, WIRE_VERSION, WireError, free_c_string, run_cabi_call,
    run_cabi_call_with_events, run_cli,
};

fn sample_invocation(limits: Option<Limits>) -> Invocation {
    Invocation {
        execution_id: "exec-cabi-1".into(),
        attempt_id: "att-1".into(),
        limits,
        request: Request {
            operation_id: "document.capture".into(),
            operation_version: 2,
            payload: json!({
                "content_utf8": "Hello",
                "media_type": "text/plain",
                "source_name": "hello.txt",
                "language": "en"
            }),
            input_artifacts: vec![],
            required_features: vec![],
            execution_profile: ExecutionProfile {
                profile_id: "default".into(),
                adapter_id: "whisperbook-document".into(),
                adapter_version: "2.0.0".into(),
                model_assets: vec![],
                semantic_settings: Map::new(),
                runtime_hints: None,
            },
        },
    }
}

fn sample_result(inv: &Invocation) -> ExecutionResult {
    ExecutionResult {
        input_dependencies: vec![],
        output_refs: vec![],
        coverage: Coverage {
            status: CoverageStatus::Complete,
            source_ranges: None,
            missing_ranges: None,
        },
        implementation_provenance: Provenance {
            adapter_id: inv.request.execution_profile.adapter_id.clone(),
            adapter_version: inv.request.execution_profile.adapter_version.clone(),
            execution_profile: inv.request.execution_profile.to_semantic(),
            diagnostic: false,
        },
        quality_observations: vec![],
    }
}

unsafe extern "C" fn collect_event_cb(event_json: *const c_char, user_data: *mut c_void) {
    let line = unsafe { CStr::from_ptr(event_json) }.to_str().unwrap();
    let ev: Event = serde_json::from_str(line).unwrap();
    let log = unsafe { &*(user_data as *const Mutex<Vec<Event>>) };
    log.lock().unwrap().push(ev);
}

#[test]
fn cabi_streams_events_and_returns_matching_array() {
    let dir = TempDir::new().unwrap();
    let inv = sample_invocation(None);
    let inv_c = CString::new(serde_json::to_string(&inv).unwrap()).unwrap();
    let store_c = CString::new(dir.path().to_str().unwrap()).unwrap();
    let streamed = Mutex::new(Vec::<Event>::new());

    let ptr = unsafe {
        run_cabi_call_with_events(
            inv_c.as_ptr(),
            store_c.as_ptr(),
            Some(collect_event_cb),
            None,
            (&streamed as *const Mutex<Vec<Event>>) as *mut c_void,
            |ctx| {
                ctx.emitter.progress(1, 2, Some("halfway".into()))?;
                let art =
                    ctx.store
                        .put_bytes("whisperbook.source_bytes", 2, "text/plain", b"hello")?;
                ctx.emitter.artifact(art.clone())?;
                let mut res = sample_result(&ctx.invocation);
                res.output_refs.push(art);
                ctx.emitter.completed(res)?;
                Ok(())
            },
        )
    };
    assert!(!ptr.is_null());
    let returned_json = unsafe { CStr::from_ptr(ptr) }.to_str().unwrap().to_string();
    unsafe { free_c_string(ptr) };

    let returned: Vec<Event> = serde_json::from_str(&returned_json).unwrap();
    let cb_events = streamed.into_inner().unwrap();
    assert_eq!(returned, cb_events);
    assert_eq!(returned.len(), 3);
    assert_eq!(returned[0].sequence(), 0);
    assert_eq!(returned[1].sequence(), 1);
    assert_eq!(returned[2].sequence(), 2);
    assert!(matches!(returned[2], Event::Completed { .. }));
}

#[test]
fn cabi_cooperative_cancellation_emits_terminal_cancelled() {
    struct CancelState {
        polls: AtomicUsize,
        flag: AtomicBool,
    }
    unsafe extern "C" fn cancel_after_second_poll(user_data: *mut c_void) -> bool {
        let st = unsafe { &*(user_data as *const CancelState) };
        if st.polls.fetch_add(1, Ordering::Relaxed) >= 2 {
            st.flag.store(true, Ordering::Release);
            true
        } else {
            false
        }
    }

    let dir = TempDir::new().unwrap();
    let inv = sample_invocation(None);
    let inv_c = CString::new(serde_json::to_string(&inv).unwrap()).unwrap();
    let store_c = CString::new(dir.path().to_str().unwrap()).unwrap();
    let state = CancelState {
        polls: AtomicUsize::new(0),
        flag: AtomicBool::new(false),
    };

    let ptr = unsafe {
        run_cabi_call_with_events(
            inv_c.as_ptr(),
            store_c.as_ptr(),
            None,
            Some(cancel_after_second_poll),
            (&state as *const CancelState) as *mut c_void,
            |ctx| {
                for step in 0..10u64 {
                    ctx.cancel.check()?;
                    ctx.emitter.progress(step, 10, None)?;
                }
                ctx.emitter.completed(sample_result(&ctx.invocation))
            },
        )
    };
    let json_str = unsafe { CStr::from_ptr(ptr) }.to_str().unwrap().to_string();
    unsafe { free_c_string(ptr) };

    let events: Vec<Event> = serde_json::from_str(&json_str).unwrap();
    assert!(state.flag.load(Ordering::Acquire));
    assert!(matches!(events.last(), Some(Event::Cancelled { .. })));
}

#[test]
fn cabi_enforces_wall_clock_limit_and_pre_exec_errors_and_panics() {
    let dir = TempDir::new().unwrap();
    let store_c = CString::new(dir.path().to_str().unwrap()).unwrap();

    // 1. max_wall_ms deadline expiry -> ResourceExhausted
    let inv_timeout = sample_invocation(Some(Limits {
        max_wall_ms: Some(15),
        ..Default::default()
    }));
    let inv_c = CString::new(serde_json::to_string(&inv_timeout).unwrap()).unwrap();
    let ptr = unsafe {
        run_cabi_call(inv_c.as_ptr(), store_c.as_ptr(), |ctx| {
            thread::sleep(Duration::from_millis(30));
            ctx.cancel.check()?;
            ctx.emitter.completed(sample_result(&ctx.invocation))
        })
    };
    let out = unsafe { CStr::from_ptr(ptr) }.to_str().unwrap().to_string();
    unsafe { free_c_string(ptr) };
    let events: Vec<Event> = serde_json::from_str(&out).unwrap();
    match events.last().unwrap() {
        Event::Failed { error, .. } => assert_eq!(error.code, ErrorCode::ResourceExhausted),
        other => panic!("expected Failed(ResourceExhausted), got {other:?}"),
    }

    // 2. Pre-execution duplicate key JSON -> terminal Failed preserving execution_id
    let dup_c =
        CString::new(r#"{"execution_id":"ex-dup","attempt_id":"att-9","request":{"a":1,"a":2}}"#)
            .unwrap();
    let ptr = unsafe { run_cabi_call(dup_c.as_ptr(), store_c.as_ptr(), |_| Ok(())) };
    let out = unsafe { CStr::from_ptr(ptr) }.to_str().unwrap().to_string();
    unsafe { free_c_string(ptr) };
    let events: Vec<Event> = serde_json::from_str(&out).unwrap();
    match &events[0] {
        Event::Failed {
            execution_id,
            attempt_id,
            error,
            ..
        } => {
            assert_eq!(execution_id, "ex-dup");
            assert_eq!(attempt_id, "att-9");
            assert_eq!(error.code, ErrorCode::InvalidInput);
        }
        other => panic!("expected Failed, got {other:?}"),
    }

    // 3. Panic inside handler is caught safely across FFI
    let inv_ok = sample_invocation(None);
    let inv_ok_c = CString::new(serde_json::to_string(&inv_ok).unwrap()).unwrap();
    let ptr = unsafe {
        run_cabi_call(inv_ok_c.as_ptr(), store_c.as_ptr(), |_| {
            panic!("boom inside processor");
        })
    };
    let out = unsafe { CStr::from_ptr(ptr) }.to_str().unwrap().to_string();
    unsafe { free_c_string(ptr) };
    let events: Vec<Event> = serde_json::from_str(&out).unwrap();
    match &events[0] {
        Event::Failed { error, .. } => {
            assert_eq!(error.code, ErrorCode::Unavailable);
            assert!(error.message.contains("boom inside processor"));
        }
        other => panic!("expected Failed on panic, got {other:?}"),
    }
}

#[test]
fn cli_describe_and_execute_ndjson_roundtrip() {
    let dir = TempDir::new().unwrap();
    let describe_fn = || {
        Ok(Capabilities {
            wire_version: WIRE_VERSION.into(),
            adapter_id: "whisperbook-test".into(),
            adapter_version: "2.0.0".into(),
            transport: Some(TransportKind::InProcess),
            diagnostic: true,
            operations: vec![OperationCapability {
                operation_id: "document.capture".into(),
                operation_versions: vec![2],
                input_schema_versions: vec![],
                output_schema_versions: vec![SchemaVersions {
                    schema_id: "whisperbook.source_snapshot".into(),
                    versions: vec![2],
                }],
                features: vec![],
                languages: vec!["en".into()],
                media_types: vec!["text/plain".into()],
                profiles: vec![ProfileEntry {
                    profile_id: "default".into(),
                    adapter_id: "whisperbook-test".into(),
                    adapter_version: "2.0.0".into(),
                    model_assets: vec![],
                    semantic_settings: Map::new(),
                    default_runtime_hints: None,
                    languages: Some(vec!["en".into()]),
                    features: Some(vec![]),
                    pack: None,
                    option_values: None,
                    licences: None,
                }],
            }],
        })
    };

    // describe
    let mut out = Vec::new();
    let mut err = Vec::new();
    let code = run_cli(
        &["describe".into()],
        Cursor::new(b""),
        &mut out,
        &mut err,
        describe_fn,
        |_| Ok(()),
    );
    assert_eq!(code, 0);
    let caps: Capabilities = serde_json::from_slice(&out).unwrap();
    assert_eq!(caps.wire_version, WIRE_VERSION);

    // execute --store <PATH> success
    let inv = sample_invocation(None);
    let inv_bytes = serde_json::to_vec(&inv).unwrap();
    out.clear();
    err.clear();
    let code = run_cli(
        &[
            "execute".into(),
            "--store".into(),
            dir.path().to_str().unwrap().into(),
        ],
        Cursor::new(inv_bytes),
        &mut out,
        &mut err,
        describe_fn,
        |ctx| {
            ctx.emitter.progress(1, 1, Some("done".into()))?;
            ctx.emitter.completed(sample_result(&ctx.invocation))
        },
    );
    assert_eq!(code, 0);
    let lines: Vec<Event> = std::str::from_utf8(&out)
        .unwrap()
        .lines()
        .map(|l| serde_json::from_str(l).unwrap())
        .collect();
    assert_eq!(lines.len(), 2);
    assert!(matches!(lines[1], Event::Completed { .. }));

    // execute error emits terminal Failed event on stdout and returns non-zero
    out.clear();
    err.clear();
    let code = run_cli(
        &[
            "execute".into(),
            "--store".into(),
            dir.path().to_str().unwrap().into(),
        ],
        Cursor::new(serde_json::to_vec(&inv).unwrap()),
        &mut out,
        &mut err,
        describe_fn,
        |_| Err(WireError::unsupported("feature missing")),
    );
    assert_ne!(code, 0);
    let lines: Vec<Event> = std::str::from_utf8(&out)
        .unwrap()
        .lines()
        .map(|l| serde_json::from_str(l).unwrap())
        .collect();
    assert_eq!(lines.len(), 1);
    assert!(matches!(
        &lines[0],
        Event::Failed { error, .. } if error.code == ErrorCode::Unsupported
    ));
}
