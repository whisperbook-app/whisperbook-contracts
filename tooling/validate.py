#!/usr/bin/env python3
"""Validate this repository's schema/specification artifacts, never run processors.

Each implementation repository owns its own conformance runner and runtime.
This tool is not a supported import/API and is not a shared runtime dependency.
"""
from __future__ import annotations
import hashlib
import json
from pathlib import Path
import sys

from jsonschema import Draft202012Validator, FormatChecker
from referencing import Registry, Resource
import rfc8785

ROOT = Path(__file__).resolve().parents[1]
SCHEMAS = {p.relative_to(ROOT / 'schemas').as_posix(): json.loads(p.read_text())
           for p in (ROOT / 'schemas').rglob('*.schema.json')}
REGISTRY = Registry().with_resources((s['$id'], Resource.from_contents(s)) for s in SCHEMAS.values())
COUNT = 0


def check(condition, message):
    global COUNT
    if not condition:
        raise AssertionError(message)
    COUNT += 1


def validate(name, value):
    Draft202012Validator(SCHEMAS[name], registry=REGISTRY, format_checker=FormatChecker()).validate(value)


def digest(data):
    return hashlib.sha256(data).hexdigest()


def artifact_refs(value):
    if isinstance(value, dict):
        if {'schema_id', 'schema_version', 'sha256', 'media_type', 'byte_length'} <= value.keys():
            yield value
        else:
            for child in value.values():
                yield from artifact_refs(child)
    elif isinstance(value, list):
        for child in value:
            yield from artifact_refs(child)


def check_example(path):
    value = json.loads(path.read_text())
    parent = path.parent.name
    if parent == 'operations': name = 'invocation.schema.json'
    elif parent == 'artifacts': name = 'artifacts/' + path.stem + '.schema.json'
    elif parent == 'events': name = 'event.schema.json'
    else: name = path.stem + '.schema.json'
    validate(name, value)
    check(True, str(path))


def reject_duplicate_keys(pairs):
    result = {}
    for key, value in pairs:
        if key in result:
            raise ValueError('duplicate object key')
        result[key] = value
    return result


def load_interoperable(text):
    return json.loads(text, object_pairs_hook=reject_duplicate_keys,
                      parse_constant=lambda x: (_ for _ in ()).throw(ValueError('non-finite number')))


def check_fixture(language):
    directory = ROOT / 'conformance' / language
    manifest = json.loads((directory / 'manifest.json').read_text())
    validate('invocation.schema.json', manifest['invocation'])
    grants = {rfc8785.dumps(r) for r in manifest['invocation']['request']['input_artifacts']}
    for name, ref in manifest['artifacts'].items():
        data = (directory / 'objects' / ref['sha256']).read_bytes()
        check(digest(data) == ref['sha256'] and len(data) == ref['byte_length'], f'{language}: content identity {name}')
        check(rfc8785.dumps(ref) in grants, f'{language}: granted {name}')
        if ref['media_type'] == 'application/json':
            value = json.loads(data)
            validate('artifacts/' + name + '.schema.json', value)
            check(rfc8785.dumps(value) == data, f'{language}: canonical stored bytes {name}')
            for dependency in artifact_refs(value):
                check(rfc8785.dumps(dependency) in grants, f'{language}: granted transitive dependency of {name}')
    # Exact source and projection bytes in the authored corpus, including accented characters.
    source = (directory / 'objects' / manifest['artifacts']['source_bytes']['sha256']).read_bytes()
    reading = json.loads((directory / 'objects' / manifest['artifacts']['reading_book']['sha256']).read_bytes())
    for block in reading['blocks']:
        check(block['text'].encode('utf-8') == source, f'{language}: preserves source bytes')
        for span in block['source_ranges']:
            check(0 <= span['start'] <= span['end'] <= len(source), f'{language}: source range bounds')
            source[span['start']:span['end']].decode('utf-8')


def main():
    for schema in SCHEMAS.values():
        Draft202012Validator.check_schema(schema)
        # Resolve every reference locally: no network or silent missing schema.
        def refs(value):
            if isinstance(value, dict):
                if '$ref' in value: yield value['$ref']
                for child in value.values(): yield from refs(child)
            elif isinstance(value, list):
                for child in value: yield from refs(child)
        for reference in refs(schema):
            REGISTRY.resolver().lookup(reference)
        check(True, schema['$id'])
    for path in sorted((ROOT / 'examples').rglob('*.json')):
        check_example(path)
    for case in json.loads((ROOT / 'conformance' / 'conductor-editing.json').read_text())['cases']:
        validate(case['schema'], case['instance'])
        check(True, 'Conductor editing acceptance: ' + case['id'])
    for case in json.loads((ROOT / 'conformance' / 'schema-rejections.json').read_text())['cases']:
        errors = list(Draft202012Validator(SCHEMAS[case['schema']], registry=REGISTRY).iter_errors(case['instance']))
        check(bool(errors), 'Expected schema rejection: ' + case['id'])
    vectors = json.loads((ROOT / 'conformance' / 'canonicalization.json').read_text())
    for vector in vectors['vectors']:
        data = rfc8785.dumps(vector['value'])
        check(data.decode() == vector['canonical_utf8'], vector['id'] + ' canonical string')
        check(data.hex() == vector['canonical_hex'], vector['id'] + ' canonical hex')
        check(len(data) == vector['byte_length'] and digest(data) == vector['sha256'], vector['id'] + ' digest')
    for vector in vectors['rejections']:
        try:
            rfc8785.dumps(load_interoperable(vector['json_text']))
        except (ValueError, rfc8785.CanonicalizationError):
            check(True, vector['id'])
        else:
            raise AssertionError('Expected canonicalization rejection: ' + vector['id'])
    for vector in json.loads((ROOT / 'conformance' / 'utf8-ranges.json').read_text())['vectors']:
        data = vector['text'].encode('utf-8'); span = vector['range']
        check(data.hex() == vector['utf8_hex'], vector['language'] + ' source bytes')
        check(data[span['start']:span['end']].decode('utf-8') == vector['selected'], vector['language'] + ' selected text')
        bad = vector['invalid_range']
        try: data[bad['start']:bad['end']].decode('utf-8')
        except UnicodeDecodeError: check(True, vector['language'] + ' invalid boundary')
        else: raise AssertionError('Expected invalid UTF-8 boundary')
    for case in json.loads((ROOT / 'conformance' / 'compatibility.json').read_text())['cases']:
        validate('artifacts/source_snapshot.schema.json', case['value'])
        stored = case['stored_utf8'].encode('utf-8')
        check(digest(stored) == case['sha256'], 'Compatibility opaque-byte preservation')
        check(rfc8785.dumps(case['value']) == stored, 'Compatibility canonical bytes')
    for case in json.loads((ROOT / 'conformance' / 'compatibility.json').read_text())['feature_cases']:
        expected = 'accept' if set(case['required_features']) <= set(case['advertised_features']) else 'unsupported'
        check(expected == case['expected'], 'Compatibility required-feature negotiation')
    key_cases = json.loads((ROOT / 'conformance' / 'derivation-keys.json').read_text())['cases']
    baseline = key_cases[0]['derivation_key']
    for case in key_cases:
        validate('synthesis-identity.schema.json', case['projection'])
        check(digest(rfc8785.dumps(case['projection'])) == case['derivation_key'], case['id'] + ' key digest')
        render = case['render_request_content']
        projected = {
            'operation_id': 'voice.synthesize', 'operation_version': 1,
            'engine_text': render['engine_text'], 'language': render['language'],
            'voice_binding': {k: render[k] for k in ('engine_id', 'preset_id', 'model_assets')},
            'execution_profile': case['execution_profile'],
            'output_settings': {k: v for k, v in render['settings'].items() if k not in ('profile_hash', 'effective_key')},
            'context': render.get('context', []), 'variant_id': render['variant_id'],
            'required_features': sorted(set(case['required_features'])),
        }
        check(projected == case['projection'], case['id'] + ' effective-content projection')
        if case['expected_relation'] == 'same':
            check(case['derivation_key'] == baseline, case['id'] + ' unaffected by provenance/display change')
        elif case['expected_relation'] == 'different':
            check(case['derivation_key'] != baseline, case['id'] + ' changes for semantic work')
    for language in ('en', 'fr'):
        check_fixture(language)
    validate('conformance-cases.schema.json', json.loads((ROOT / 'conformance' / 'protocol-cases.json').read_text()))
    print(f'PASS: {len(SCHEMAS)} schemas; {COUNT} specification checks; all examples, rejections, JCS/SHA-256 vectors and EN/FR fixture stores valid.')
    print('Runtime protocol and speech-quality conformance must be verified in each implementation repository.')


if __name__ == '__main__':
    try:
        main()
    except Exception as error:
        print(f'FAIL: {error}', file=sys.stderr)
        sys.exit(1)
