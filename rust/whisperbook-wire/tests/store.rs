use serde_json::json;
use std::fs;
use tempfile::TempDir;
use whisperbook_wire::{
    ArtifactRef, ErrorCode, Limits, Store, StoreLimits, forget_process_verified, sha256_hex,
};

#[test]
fn hashset_grants_exceed_old_1024_cap_in_o1() {
    let dir = TempDir::new().unwrap();
    let writer = Store::unrestricted(dir.path(), StoreLimits::default());
    let target = writer
        .put_json(
            "whisperbook.reading_book",
            &json!({"schema_id": "whisperbook.reading_book", "schema_version": 2, "tag": "target"}),
        )
        .unwrap();

    // Build 2,500 grants (well past Cast's old 1,024 ceiling)
    let mut grants: Vec<ArtifactRef> = (0..2_500u64)
        .map(|i| ArtifactRef {
            schema_id: "whisperbook.chapter_slice".into(),
            schema_version: 2,
            sha256: sha256_hex(&i.to_le_bytes()),
            media_type: "application/json".into(),
            byte_length: 100,
        })
        .collect();
    grants.push(target.clone());

    let reader = Store::granted(dir.path(), &grants, StoreLimits::default());
    let val = reader
        .read_json_value(&target, "whisperbook.reading_book", &[2])
        .unwrap();
    assert_eq!(val["tag"], "target");

    // Ungranted artifact is refused with InvalidInput
    let ungranted = writer
        .put_json(
            "whisperbook.reading_book",
            &json!({"schema_id": "whisperbook.reading_book", "schema_version": 2, "tag": "secret"}),
        )
        .unwrap();
    let err = reader.read_bytes(&ungranted).unwrap_err();
    assert_eq!(err.code, ErrorCode::InvalidInput);
}

#[test]
fn per_invocation_read_cache_reads_disk_once_and_charges_budget_once() {
    let dir = TempDir::new().unwrap();
    let writer = Store::unrestricted(dir.path(), StoreLimits::default());
    let payload = vec![b'a'; 4096];
    let r = writer
        .put_bytes("whisperbook.source_bytes", 2, "text/plain", &payload)
        .unwrap();

    // Budget only allows reading the 4096 bytes ONCE (not twice!)
    let limits = StoreLimits::from_invocation_limits(Some(&Limits {
        max_input_bytes: Some(5000),
        ..Default::default()
    }));
    let reader = Store::granted(dir.path(), std::slice::from_ref(&r), limits);

    for _ in 0..10 {
        let bytes = reader.read_bytes(&r).unwrap();
        assert_eq!(bytes.len(), 4096);
    }
    let stats = reader.stats();
    assert_eq!(stats.disk_reads, 1, "must only hit disk once");
    assert_eq!(
        stats.cache_hits, 9,
        "subsequent reads must hit per-invocation cache"
    );
    assert_eq!(stats.bytes_read, 4096, "budget charged only once");
}

#[test]
fn short_circuit_noop_write_preserves_inode_and_creates_no_temp_files() {
    let dir = TempDir::new().unwrap();
    let store = Store::unrestricted(dir.path(), StoreLimits::default());
    let doc = json!({"schema_id": "whisperbook.script", "schema_version": 2, "utterances": []});

    let ref1 = store.put_json("whisperbook.script", &doc).unwrap();
    let obj_path = dir.path().join("objects").join(&ref1.sha256);

    #[cfg(unix)]
    let ino_before = {
        use std::os::unix::fs::MetadataExt;
        fs::metadata(&obj_path).unwrap().ino()
    };

    let ref2 = store.put_json("whisperbook.script", &doc).unwrap();
    assert_eq!(ref1, ref2);

    let stats = store.stats();
    assert_eq!(stats.disk_writes, 1);
    assert_eq!(stats.noop_writes, 1);

    #[cfg(unix)]
    {
        use std::os::unix::fs::MetadataExt;
        let ino_after = fs::metadata(&obj_path).unwrap().ino();
        assert_eq!(
            ino_before, ino_after,
            "short-circuit write must preserve inode"
        );
    }

    // Confirm zero leftover temp files in objects/
    let entries: Vec<_> = fs::read_dir(dir.path().join("objects"))
        .unwrap()
        .map(|e| e.unwrap().file_name().to_string_lossy().into_owned())
        .collect();
    assert_eq!(entries, vec![ref1.sha256]);
}

#[test]
fn tamper_and_collision_and_non_canonical_json_rejected() {
    let dir = TempDir::new().unwrap();
    let store = Store::unrestricted(dir.path(), StoreLimits::default());
    let r = store
        .put_bytes("whisperbook.source_bytes", 2, "text/plain", b"hello world")
        .unwrap();

    // Tamper bytes on disk under the existing digest
    let obj_path = dir.path().join("objects").join(&r.sha256);
    fs::write(&obj_path, b"hello XXXXX").unwrap();

    // Re-putting the original bytes MUST detect collision and refuse overwrite
    let col_err = store
        .put_bytes("whisperbook.source_bytes", 2, "text/plain", b"hello world")
        .unwrap_err();
    assert_eq!(col_err.code, ErrorCode::IntegrityFailure);
    assert_eq!(fs::read(&obj_path).unwrap(), b"hello XXXXX");

    // Reading the tampered digest MUST fail with IntegrityFailure
    let reader = Store::granted(dir.path(), std::slice::from_ref(&r), StoreLimits::default());
    let read_err = reader.read_bytes(&r).unwrap_err();
    assert_eq!(read_err.code, ErrorCode::IntegrityFailure);

    // Non-canonical JSON (pretty-printed / unsorted keys) stored under its own digest
    let non_canon = br#"{ "schema_version": 2, "schema_id": "whisperbook.script" }"#;
    let nc_ref = store
        .put_bytes("whisperbook.script", 2, "application/json", non_canon)
        .unwrap();
    let nc_reader = Store::granted(
        dir.path(),
        std::slice::from_ref(&nc_ref),
        StoreLimits::default(),
    );
    let nc_err = nc_reader
        .read_json_value(&nc_ref, "whisperbook.script", &[2])
        .unwrap_err();
    assert_eq!(nc_err.code, ErrorCode::IntegrityFailure);

    // Duplicate-key JSON stored under its own digest
    let dup_json = br#"{"schema_id":"whisperbook.script","schema_id":"whisperbook.script","schema_version":2}"#;
    let dup_ref = store
        .put_bytes("whisperbook.script", 2, "application/json", dup_json)
        .unwrap();
    let dup_reader = Store::granted(
        dir.path(),
        std::slice::from_ref(&dup_ref),
        StoreLimits::default(),
    );
    let dup_err = dup_reader
        .read_json_value(&dup_ref, "whisperbook.script", &[2])
        .unwrap_err();
    assert_eq!(dup_err.code, ErrorCode::IntegrityFailure);

    // Unsupported schema_version returns ErrorCode::Unsupported
    let v1_doc = json!({"schema_id": "whisperbook.script", "schema_version": 1});
    let v1_ref = store
        .put_json_versioned("whisperbook.script", 1, &v1_doc)
        .unwrap();
    let v1_reader = Store::granted(
        dir.path(),
        std::slice::from_ref(&v1_ref),
        StoreLimits::default(),
    );
    let ver_err = v1_reader
        .read_json_value(&v1_ref, "whisperbook.script", &[2])
        .unwrap_err();
    assert_eq!(ver_err.code, ErrorCode::Unsupported);
}

#[cfg(unix)]
#[test]
fn symlink_in_store_rejected_via_o_nofollow() {
    use std::os::unix::fs::symlink;

    let dir = TempDir::new().unwrap();
    let outside = TempDir::new().unwrap();
    let secret = outside.path().join("secret.txt");
    fs::write(&secret, b"top secret").unwrap();

    let sha = sha256_hex(b"top secret");
    fs::create_dir_all(dir.path().join("objects")).unwrap();
    symlink(&secret, dir.path().join("objects").join(&sha)).unwrap();

    let r = ArtifactRef {
        schema_id: "whisperbook.source_bytes".into(),
        schema_version: 2,
        sha256: sha,
        media_type: "text/plain".into(),
        byte_length: 10,
    };
    let store = Store::granted(dir.path(), std::slice::from_ref(&r), StoreLimits::default());
    let err = store.read_bytes(&r).unwrap_err();
    assert_eq!(err.code, ErrorCode::IntegrityFailure);
    let stream_err = store.verify_binary_stream(&r).unwrap_err();
    assert_eq!(stream_err.code, ErrorCode::IntegrityFailure);
}

#[test]
fn streaming_binary_verification_and_output_limits() {
    let dir = TempDir::new().unwrap();
    let data = vec![0x5Au8; 256 * 1024]; // 256 KiB binary
    let sha = sha256_hex(&data);
    fs::create_dir_all(dir.path().join("objects")).unwrap();
    fs::write(dir.path().join("objects").join(&sha), &data).unwrap();

    let r = ArtifactRef {
        schema_id: "whisperbook.audio_bytes".into(),
        schema_version: 2,
        sha256: sha,
        media_type: "audio/ogg".into(),
        byte_length: data.len() as u64,
    };

    // Restrict in-memory max_object_bytes to 64 KiB, but allow streaming up to 1 MiB
    let limits = StoreLimits {
        max_object_bytes: 64 * 1024,
        max_stream_bytes: 1024 * 1024,
        max_input_bytes: 1024 * 1024,
        max_output_bytes: 1024,
        max_reads: 100,
        ..StoreLimits::default()
    };
    let store = Store::granted(dir.path(), std::slice::from_ref(&r), limits);

    // In-memory read refuses > 64 KiB cleanly
    assert_eq!(
        store.read_bytes(&r).unwrap_err().code,
        ErrorCode::ResourceExhausted
    );

    // Streaming verify succeeds in O(1) RAM!
    let verified_path = store.verify_binary_stream(&r).unwrap();
    assert!(verified_path.is_file());
    forget_process_verified(dir.path());

    // Output byte limit enforced
    let out_err = store
        .put_bytes("whisperbook.audio_bytes", 2, "audio/ogg", &[0u8; 2048])
        .unwrap_err();
    assert_eq!(out_err.code, ErrorCode::ResourceExhausted);
}

#[test]
fn model_asset_stream_budget_is_isolated_from_payload_budget_unless_explicit_limit_set() {
    let dir = TempDir::new().unwrap();
    let src_dir = TempDir::new().unwrap();
    let model_a = src_dir.path().join("model_a.onnx");
    let model_b = src_dir.path().join("model_b.onnx");
    let payload_data = vec![b'x'; 40_000];
    fs::write(&model_a, vec![0x11u8; 80_000]).unwrap();
    fs::write(&model_b, vec![0x22u8; 80_000]).unwrap();

    // Stream-commit large models into CAS even when max_object_bytes is only 64 KiB.
    let installer = Store::unrestricted(
        dir.path(),
        StoreLimits {
            max_object_bytes: 64 * 1024,
            max_model_bytes: 256 * 1024,
            max_input_bytes: 64 * 1024,
            max_output_bytes: 64 * 1024,
            ..StoreLimits::default()
        },
    );
    let ref_a = installer
        .put_binary_file(
            "whisperbook.model_asset",
            2,
            "application/octet-stream",
            &model_a,
        )
        .unwrap();
    let ref_b = installer
        .put_binary_file(
            "whisperbook.model_asset",
            2,
            "application/octet-stream",
            &model_b,
        )
        .unwrap();
    // Re-putting identical model is an idempotent no-op.
    assert_eq!(
        installer
            .put_binary_file(
                "whisperbook.model_asset",
                2,
                "application/octet-stream",
                &model_a
            )
            .unwrap(),
        ref_a
    );
    let payload_ref = installer
        .put_bytes("whisperbook.source_bytes", 2, "text/plain", &payload_data)
        .unwrap();

    // Payload budget = 64 KiB, model budget = 256 KiB: verifying 160 KiB of models + 40 KiB payload succeeds!
    let grants = vec![ref_a.clone(), ref_b.clone(), payload_ref.clone()];
    let limits = StoreLimits {
        max_object_bytes: 64 * 1024,
        max_stream_bytes: 64 * 1024,
        max_model_bytes: 256 * 1024,
        max_input_bytes: 64 * 1024,
        ..StoreLimits::default()
    };
    let reader = Store::granted(dir.path(), &grants, limits);
    assert_eq!(reader.read_bytes(&payload_ref).unwrap().len(), 40_000);
    assert!(reader.verify_binary_stream(&ref_a).unwrap().is_file());
    assert!(reader.verify_binary_stream(&ref_b).unwrap().is_file());

    // Explicit Invocation.limits.max_input_bytes caps BOTH payload and model_asset verification.
    let strict = StoreLimits::from_invocation_limits(Some(&Limits {
        max_input_bytes: Some(100_000),
        ..Default::default()
    }));
    let strict_reader = Store::granted(dir.path(), &grants, strict);
    assert_eq!(
        strict_reader.read_bytes(&payload_ref).unwrap().len(),
        40_000
    );
    let err = strict_reader.verify_binary_stream(&ref_a).unwrap_err();
    assert_eq!(err.code, ErrorCode::ResourceExhausted);
}

#[test]
fn compatible_wire_version_accepts_semver_major_2() {
    assert!(whisperbook_wire::is_compatible_wire_version("2.0.0"));
    assert!(whisperbook_wire::is_compatible_wire_version("2.1.0"));
    assert!(whisperbook_wire::is_compatible_wire_version("2.14.3-rc1"));
    assert!(!whisperbook_wire::is_compatible_wire_version("1.2.0"));
    assert!(!whisperbook_wire::is_compatible_wire_version("3.0.0"));
    assert!(!whisperbook_wire::is_compatible_wire_version("2.1"));
    assert!(!whisperbook_wire::is_compatible_wire_version(""));
}
