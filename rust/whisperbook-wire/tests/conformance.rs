use serde_json::{Map, Value};
use std::fs;
use std::path::PathBuf;
use whisperbook_wire::{
    Accelerator, ArtifactRef, Capabilities, DEFAULT_MAX_JSON_BYTES, DerivationIdentity, Event,
    ExecutionResult, Invocation, RuntimeHints, Store, StoreLimits, SynthesisIdentity,
    TelemetryRecord, WIRE_VERSION, canonical_bytes, canonical_sha256, derivation_key,
    from_str_strict, parse_strict_value, sha256_hex, synthesis_key,
};

fn repo_root() -> PathBuf {
    PathBuf::from(env!("CARGO_MANIFEST_DIR"))
        .join("../..")
        .canonicalize()
        .expect("contracts repo root")
}

#[test]
fn canonicalization_conformance_vectors_match_rfc8785() {
    let path = repo_root().join("conformance/canonicalization.json");
    let raw = fs::read_to_string(&path).expect("read canonicalization.json");
    let doc: Value = parse_strict_value(&raw).expect("strict parse canonicalization.json");

    for vec in doc["vectors"].as_array().expect("vectors array") {
        let id = vec["id"].as_str().unwrap();
        let val = &vec["value"];
        let (bytes, sha) = canonical_sha256(val, DEFAULT_MAX_JSON_BYTES).expect(id);
        let utf8 = std::str::from_utf8(&bytes).expect("utf8");
        assert_eq!(utf8, vec["canonical_utf8"].as_str().unwrap(), "{id} utf8");
        let hex: String = bytes.iter().map(|b| format!("{b:02x}")).collect();
        assert_eq!(hex, vec["canonical_hex"].as_str().unwrap(), "{id} hex");
        assert_eq!(
            bytes.len() as u64,
            vec["byte_length"].as_u64().unwrap(),
            "{id} byte_length"
        );
        assert_eq!(sha, vec["sha256"].as_str().unwrap(), "{id} sha256");
    }

    for rej in doc["rejections"].as_array().expect("rejections array") {
        let id = rej["id"].as_str().unwrap();
        let text = rej["json_text"].as_str().unwrap();
        let parsed = parse_strict_value(text);
        assert!(
            parsed.is_err(),
            "expected strict JSON rejection for vector {id}, got {parsed:?}"
        );
    }
}

#[test]
fn deserialize_and_roundtrip_all_v2_examples() {
    let examples = repo_root().join("examples");

    // All 18 operations
    let mut op_count = 0usize;
    for entry in fs::read_dir(examples.join("operations")).expect("read examples/operations") {
        let path = entry.unwrap().path();
        if path.extension().and_then(|s| s.to_str()) != Some("json") {
            continue;
        }
        let raw = fs::read_to_string(&path).unwrap();
        let inv: Invocation = from_str_strict(&raw)
            .unwrap_or_else(|e| panic!("failed parsing {}: {e}", path.display()));
        assert_eq!(inv.request.operation_version, 2);

        // Verify canonical round-trip preserves exact JSON value
        let original: Value = parse_strict_value(&raw).unwrap();
        let re_encoded = canonical_bytes(&inv, DEFAULT_MAX_JSON_BYTES).unwrap();
        let expected = canonical_bytes(&original, DEFAULT_MAX_JSON_BYTES).unwrap();
        assert_eq!(
            re_encoded,
            expected,
            "round-trip mismatch for {}",
            path.display()
        );
        op_count += 1;
    }
    assert_eq!(op_count, 18, "expected all 18 v2 operations");

    // All 6 events
    let mut ev_count = 0usize;
    for entry in fs::read_dir(examples.join("events")).expect("read examples/events") {
        let path = entry.unwrap().path();
        if path.extension().and_then(|s| s.to_str()) != Some("json") {
            continue;
        }
        let raw = fs::read_to_string(&path).unwrap();
        let ev: Event = from_str_strict(&raw)
            .unwrap_or_else(|e| panic!("failed parsing event {}: {e}", path.display()));
        let original: Value = parse_strict_value(&raw).unwrap();
        assert_eq!(
            canonical_bytes(&ev, DEFAULT_MAX_JSON_BYTES).unwrap(),
            canonical_bytes(&original, DEFAULT_MAX_JSON_BYTES).unwrap(),
            "event round-trip mismatch for {}",
            path.display()
        );
        ev_count += 1;
    }
    assert_eq!(ev_count, 6, "expected all 6 event examples");

    // Capabilities + ProfileEntry::to_execution_profile()
    let caps_raw = fs::read_to_string(examples.join("capabilities.json")).unwrap();
    let caps: Capabilities = from_str_strict(&caps_raw).expect("parse capabilities");
    assert_eq!(caps.wire_version, WIRE_VERSION);
    let profile_entry = &caps.operations[0].profiles[0];
    assert!(profile_entry.pack.is_some());
    assert!(profile_entry.licences.is_some());
    let exec_prof = profile_entry.to_execution_profile(None);
    let exec_json = serde_json::to_value(&exec_prof).unwrap();
    assert!(exec_json.get("pack").is_none());
    assert!(exec_json.get("option_values").is_none());
    assert!(exec_json.get("licences").is_none());
    assert!(exec_json.get("languages").is_none());
    assert!(exec_json.get("features").is_none());

    // TelemetryRecord v2
    let tel_raw = fs::read_to_string(examples.join("telemetry-record.json")).unwrap();
    let tel: TelemetryRecord = from_str_strict(&tel_raw).expect("parse telemetry");
    assert_eq!(tel.telemetry_version, 2);

    // DerivationIdentity, SynthesisIdentity, ExecutionResult
    let deriv_raw = fs::read_to_string(examples.join("derivation-identity.json")).unwrap();
    let _deriv: DerivationIdentity = from_str_strict(&deriv_raw).expect("parse derivation");

    let synth_raw = fs::read_to_string(examples.join("synthesis-identity.json")).unwrap();
    let _synth: SynthesisIdentity = from_str_strict(&synth_raw).expect("parse synthesis");

    let res_raw = fs::read_to_string(examples.join("result.json")).unwrap();
    let _res: ExecutionResult = from_str_strict(&res_raw).expect("parse result");
}

#[test]
fn derivation_and_synthesis_keys_match_python_conformance_and_ignore_runtime_hints() {
    // 1. Check derivation-keys.json (SynthesisIdentity)
    let raw = fs::read_to_string(repo_root().join("conformance/derivation-keys.json")).unwrap();
    let doc: Value = parse_strict_value(&raw).unwrap();
    for case in doc["cases"].as_array().unwrap() {
        let id = case["id"].as_str().unwrap();
        let proj: SynthesisIdentity = serde_json::from_value(case["projection"].clone()).expect(id);
        let key = synthesis_key(&proj).expect(id);
        assert_eq!(
            key,
            case["derivation_key"].as_str().unwrap(),
            "synthesis_key mismatch for {id}"
        );
    }

    // 2. Check analysis-derivation-keys.json + runtime_hints invariance on Request::derivation_key()
    let raw =
        fs::read_to_string(repo_root().join("conformance/analysis-derivation-keys.json")).unwrap();
    let doc: Value = parse_strict_value(&raw).unwrap();
    for case in doc["cases"].as_array().unwrap() {
        let id = case["id"].as_str().unwrap();
        let proj: DerivationIdentity =
            serde_json::from_value(case["projection"].clone()).expect(id);
        let (_, sha) = canonical_sha256(&proj, DEFAULT_MAX_JSON_BYTES).expect(id);
        assert_eq!(
            sha,
            case["derivation_key"].as_str().unwrap(),
            "derivation_key mismatch for {id}"
        );
    }

    // 3. Mutating runtime_hints or input_artifacts must never alter derivation_key(req)
    let inv_raw =
        fs::read_to_string(repo_root().join("examples/operations/voice.render.json")).unwrap();
    let mut inv_a: Invocation = from_str_strict(&inv_raw).unwrap();
    let mut inv_b = inv_a.clone();
    inv_b.request.execution_profile.runtime_hints = Some(RuntimeHints {
        num_threads: Some(1),
        accelerator: Some(Accelerator::Npu),
        batch_size: Some(16),
        extra: Default::default(),
    });
    inv_b.request.input_artifacts.clear();
    assert_eq!(
        derivation_key(&inv_a.request).unwrap(),
        derivation_key(&inv_b.request).unwrap(),
        "runtime_hints and input_artifacts must not affect derivation_key"
    );

    // Mutating semantic_settings MUST change derivation_key
    inv_a
        .request
        .execution_profile
        .semantic_settings
        .insert("speed".into(), Value::from(1.25));
    assert_ne!(
        derivation_key(&inv_a.request).unwrap(),
        derivation_key(&inv_b.request).unwrap(),
        "semantic_settings change must alter derivation_key"
    );

    // Ensure non-empty semantic_settings object key order doesn't matter (JCS sorts keys)
    let mut m1 = Map::new();
    m1.insert("b".into(), Value::from(2));
    m1.insert("a".into(), Value::from(1));
    let mut m2 = Map::new();
    m2.insert("a".into(), Value::from(1));
    m2.insert("b".into(), Value::from(2));
    inv_a.request.execution_profile.semantic_settings = m1;
    inv_b.request.execution_profile.semantic_settings = m2;
    assert_eq!(
        derivation_key(&inv_a.request).unwrap(),
        derivation_key(&inv_b.request).unwrap()
    );
}

#[test]
fn en_and_fr_conformance_stores_verify_through_unified_store() {
    for lang in ["en", "fr"] {
        let dir = repo_root().join("conformance").join(lang);
        let manifest_raw = fs::read_to_string(dir.join("manifest.json")).unwrap();
        let manifest: Value = parse_strict_value(&manifest_raw).unwrap();
        let inv: Invocation = serde_json::from_value(manifest["invocation"].clone()).unwrap();

        let all_refs: Vec<ArtifactRef> = manifest["artifacts"]
            .as_object()
            .unwrap()
            .values()
            .map(|v| serde_json::from_value(v.clone()).unwrap())
            .collect();

        // Granted store scoped to the manifest's voice.render invocation
        let scoped = Store::granted(
            &dir,
            &inv.request.input_artifacts,
            StoreLimits::from_invocation_limits(inv.limits.as_ref()),
        );
        for granted_ref in &inv.request.input_artifacts {
            let val = scoped
                .read_json_value(granted_ref, &granted_ref.schema_id, &[2])
                .unwrap_or_else(|e| panic!("{lang}: read {} failed: {e}", granted_ref.schema_id));
            assert_eq!(val["schema_version"], 2);
        }

        // Unrestricted check over every artifact in the EN/FR store
        let full = Store::unrestricted(&dir, StoreLimits::default());
        for r in &all_refs {
            assert!(full.contains(&r.sha256).unwrap());
            if r.media_type == "application/json" {
                let val = full
                    .read_json_value(r, &r.schema_id, &[2])
                    .unwrap_or_else(|e| panic!("{lang}: full read {} failed: {e}", r.schema_id));
                assert_eq!(val["schema_id"], r.schema_id);
            } else {
                let bytes = full.read_bytes(r).unwrap();
                assert_eq!(sha256_hex(&bytes), r.sha256);
            }
        }
    }
}

#[test]
fn strict_json_and_budget_and_emitter_edge_cases() {
    use whisperbook_wire::{CollectingSink, ErrorCode, EventEmitter, WireError};

    // Nested duplicate key
    assert_eq!(
        parse_strict_value(r#"{"a":{"k":1,"k":2}}"#)
            .unwrap_err()
            .code,
        ErrorCode::InvalidInput
    );
    // Negative and positive unsafe integers
    assert_eq!(
        parse_strict_value("-9007199254740992").unwrap_err().code,
        ErrorCode::InvalidInput
    );
    assert_eq!(
        parse_strict_value("9007199254740992").unwrap_err().code,
        ErrorCode::InvalidInput
    );
    // Boundary safe integers accepted
    assert!(parse_strict_value("9007199254740991").is_ok());
    assert!(parse_strict_value("-9007199254740991").is_ok());
    // Trailing garbage rejected
    assert_eq!(
        parse_strict_value("{} []").unwrap_err().code,
        ErrorCode::InvalidInput
    );
    // Surrogate pair decoded properly; lone low surrogate rejected
    let emoji = parse_strict_value(r#""\uD83D\uDE00""#).unwrap();
    assert_eq!(emoji.as_str().unwrap(), "😀");
    assert_eq!(
        parse_strict_value(r#""\uDE00""#).unwrap_err().code,
        ErrorCode::InvalidInput
    );
    // Excessive nesting rejected
    let deep = "[".repeat(200) + &"]".repeat(200);
    assert_eq!(
        parse_strict_value(&deep).unwrap_err().code,
        ErrorCode::ResourceExhausted
    );

    // JsonBudget preflight rejects oversized values
    let big = serde_json::json!({"blob": "x".repeat(4096)});
    assert_eq!(
        canonical_bytes(&big, 512).unwrap_err().code,
        ErrorCode::ResourceExhausted
    );

    // EventEmitter enforces single terminal event
    let mut sink = CollectingSink::new();
    let mut emitter = EventEmitter::new(&mut sink, "ex-1", "att-1");
    emitter.progress(1, 2, None).unwrap();
    emitter.failed(&WireError::invalid_input("bad")).unwrap();
    let err = emitter.progress(2, 2, None).unwrap_err();
    assert_eq!(err.code, ErrorCode::Conflict);
    assert_eq!(sink.events().len(), 2);
}
