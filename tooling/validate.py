#!/usr/bin/env python3
"""Validate Contracts v2.0 schemas, examples, conformance vectors, and EN/FR CAS stores.

Each implementation repository owns its own conformance runner and runtime.
This script validates the specification artifacts only and is not a runtime dependency.
"""
from __future__ import annotations

from copy import deepcopy
import hashlib
import json
from pathlib import Path
import random
import sys

from jsonschema import Draft202012Validator, FormatChecker, ValidationError
from referencing import Registry, Resource
import rfc8785

ROOT = Path(__file__).resolve().parents[1]
SCHEMAS = {
    p.relative_to(ROOT / 'schemas').as_posix(): json.loads(p.read_text(encoding='utf-8'))
    for p in sorted((ROOT / 'schemas').rglob('*.schema.json'))
}
REGISTRY = Registry().with_resources((s['$id'], Resource.from_contents(s)) for s in SCHEMAS.values())
COUNT = 0
CHECKED_CONFORMANCE: set[str] = set()

MAX_SAFE_INT = 9007199254740991
PROFILE_KEYS = ('profile_id', 'adapter_id', 'adapter_version', 'model_assets', 'semantic_settings')
SLICE_BLOCK_KEYS = ('block_id', 'text', 'role', 'language', 'language_ranges', 'style_ranges')
CLOSURE_OPERATIONS = (
    'document.capture',
    'document.extract',
    'document.prepare',
    'document.reconcile',
    'cast.reconcile',
    'cast.describe',
    'voice.suggest',
)
PASSAGE_MAX_BYTES = 400
THRESHOLDS: dict = {}


def read_conformance(name: str):
    CHECKED_CONFORMANCE.add(name)
    return json.loads((ROOT / 'conformance' / name).read_text(encoding='utf-8'))


def check(condition: bool, message: str) -> None:
    global COUNT
    if not condition:
        raise AssertionError(message)
    COUNT += 1


def validate(name: str, value) -> None:
    Draft202012Validator(SCHEMAS[name], registry=REGISTRY, format_checker=FormatChecker()).validate(value)


def has_schema_errors(name: str, value) -> bool:
    return bool(list(Draft202012Validator(SCHEMAS[name], registry=REGISTRY, format_checker=FormatChecker()).iter_errors(value)))


def digest(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def json_ref(value: dict) -> dict:
    data = rfc8785.dumps(value)
    return {
        'schema_id': value['schema_id'],
        'schema_version': value['schema_version'],
        'sha256': digest(data),
        'media_type': 'application/json',
        'byte_length': len(data),
    }


def ascii_lower(text: str) -> str:
    return ''.join(chr(ord(c) + 32) if 'A' <= c <= 'Z' else c for c in text)


def tag_supported(requested: str, advertised: list[str]) -> bool:
    return ascii_lower(requested) in {ascii_lower(tag) for tag in advertised}


def profile_identity(entry: dict) -> bytes:
    return rfc8785.dumps({k: entry[k] for k in PROFILE_KEYS})


def strip_hints(profile: dict) -> dict:
    return {k: profile[k] for k in PROFILE_KEYS}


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


def unique_refs(refs: list[dict]) -> list[dict]:
    out, seen = [], set()
    for r in refs:
        k = rfc8785.dumps(r)
        if k not in seen:
            seen.add(k)
            out.append(r)
    return out


def closure(refs: list[dict], index: dict[str, dict]) -> list[dict]:
    out, seen, queue = [], set(), list(refs)
    while queue:
        r = queue.pop(0)
        k = rfc8785.dumps(r)
        if k in seen:
            continue
        seen.add(k)
        out.append(r)
        if r['sha256'] in index:
            queue.extend(artifact_refs(index[r['sha256']]))
    return out


def dereferenced_set(request: dict, index: dict[str, dict]) -> list[dict]:
    op, payload = request['operation_id'], request['payload']
    direct = list(artifact_refs(payload))
    get = lambda r: index[r['sha256']]

    def prepare_set(script_ref):
        script = get(script_ref)
        refs = [script_ref, script['reading_book'], script['voice_assignment'], get(script['voice_assignment'])['voice_library']]
        if 'pronunciations' in script:
            refs.append(script['pronunciations'])
        return refs

    if op in CLOSURE_OPERATIONS:
        refs = closure(direct, index)
    elif op in ('cast.segment', 'cast.mentions', 'conductor.plan', 'conductor.plan_window', 'voice.preview'):
        refs = direct
    elif op == 'cast.attribute':
        refs = direct + get(payload['cast_candidates'])['mention_sets']
    elif op in ('voice.prepare', 'voice.render'):
        refs = direct + prepare_set(payload['script'])
    elif op == 'voice.synthesize':
        refs = direct + prepare_set(get(payload['render_request'])['script'])
    elif op == 'voice.timing':
        refs = direct + [get(payload['take'])['audio']]
    elif op == 'voice.export':
        takes = [get(t) for t in payload['takes']]
        refs = direct + [t['audio'] for t in takes] + [t['render_request'] for t in takes]
        for sref in payload['scripts']:
            refs.extend(prepare_set(sref))
    else:
        raise AssertionError(f'Unknown operation {op}')
    return unique_refs(refs + request['execution_profile']['model_assets'])


def check_cast_candidates(value: dict, name: str) -> None:
    if value.get('schema_id') == 'whisperbook.cast_candidates':
        digests = [r['sha256'] for r in value['mention_sets']]
        check(digests == sorted(digests), f'{name}: cast_candidates.mention_sets ascend by sha256')


def chapter_slice(reading_book: dict, chapter_id: str, first: str | None = None, last: str | None = None) -> dict:
    chapters = [c for c in reading_book['chapters'] if c['chapter_id'] == chapter_id]
    check(len(chapters) == 1, f'slice: chapter {chapter_id} exists once')
    ids = list(chapters[0]['block_ids'])
    if first is not None:
        ids = ids[ids.index(first): ids.index(last) + 1]
        check(len(ids) > 0, 'slice: excerpt is a nonempty contiguous run')
    blocks = {b['block_id']: b for b in reading_book['blocks']}
    return {
        'schema_id': 'whisperbook.chapter_slice',
        'schema_version': 2,
        'chapter_id': chapter_id,
        'title': chapters[0]['title'],
        'language': reading_book['language'],
        'extent': 'chapter' if first is None else 'excerpt',
        'blocks': [{k: blocks[i][k] for k in SLICE_BLOCK_KEYS if k in blocks[i]} for i in ids],
    }


def effective_languages(book_language: str, block: dict) -> list[str]:
    data = block['text'].encode('utf-8')
    block_language = block.get('language', book_language)
    check(block_language != book_language or 'language' not in block, 'block language is not redundant')
    languages = [block_language] * len(data)
    previous = None
    for item in block.get('language_ranges', []):
        span = item['range']
        check((previous['range']['end'] if previous else 0) <= span['start'] < span['end'] <= len(data),
              'language ranges ordered, nonempty, in bounds')
        data[span['start']: span['end']].decode('utf-8')
        check(item['language'] != block_language, 'language range is not redundant')
        check(not previous or previous['range']['end'] < span['start'] or previous['language'] != item['language'],
              'adjacent language ranges never share a language')
        languages[span['start']: span['end']] = [item['language']] * (span['end'] - span['start'])
        previous = item
    return languages


def canonical_ranges(languages: list[str], block_language: str) -> list[dict]:
    ranges = []
    for i, language in enumerate(languages):
        if language == block_language:
            continue
        if ranges and ranges[-1]['range']['end'] == i and ranges[-1]['language'] == language:
            ranges[-1]['range']['end'] = i + 1
        else:
            ranges.append({'range': {'start': i, 'end': i + 1}, 'language': language})
    return ranges


def project_block_language(book_language: str, block: dict, edits: list[dict]) -> dict:
    data = block['text'].encode('utf-8')
    languages = effective_languages(book_language, block)
    block_language = block.get('language', book_language)
    out, out_languages, cursor = b'', [], 0
    for edit in edits:
        start, end = edit['range']['start'], edit['range']['end']
        check(cursor <= start <= end <= len(data), 'projection edits ascend without overlap')
        replacement = edit['replacement'].encode('utf-8')
        language = languages[end - 1] if start < end else (languages[start] if start < len(data) else block_language)
        out += data[cursor:start] + replacement
        out_languages += languages[cursor:start] + [language] * len(replacement)
        cursor = end
    out += data[cursor:]
    out_languages += languages[cursor:]
    projected: dict = {'text': out.decode('utf-8')}
    if 'language' in block:
        projected['language'] = block['language']
    ranges = canonical_ranges(out_languages, block_language)
    if ranges:
        projected['language_ranges'] = ranges
    return projected


def reject_duplicate_keys(pairs):
    result = {}
    for key, value in pairs:
        if key in result:
            raise ValueError('duplicate object key')
        result[key] = value
    return result


def check_safe_integers(value):
    if isinstance(value, bool):
        return
    if isinstance(value, int) and abs(value) > MAX_SAFE_INT:
        raise ValueError('integer outside IEEE-754 safe range')
    if isinstance(value, list):
        for item in value:
            check_safe_integers(item)
    elif isinstance(value, dict):
        for item in value.values():
            check_safe_integers(item)


def load_interoperable(text: str):
    val = json.loads(
        text,
        object_pairs_hook=reject_duplicate_keys,
        parse_constant=lambda x: (_ for _ in ()).throw(ValueError('non-finite number')),
    )
    check_safe_integers(val)
    return val


def check_capabilities(capabilities: dict, name: str) -> None:
    validate('capabilities.schema.json', capabilities)
    for operation in capabilities['operations']:
        seen = set()
        for entry in operation['profiles']:
            ident = profile_identity(entry)
            check(ident not in seen, f'{name}: {operation["operation_id"]} profile entries are distinct tuples')
            seen.add(ident)
            languages = entry.get('languages', [])
            check(all(tag_supported(tag, operation['languages']) for tag in languages),
                  f'{name}: profile languages are operation languages')
            check(len({ascii_lower(tag) for tag in languages}) == len(languages), f'{name}: profile languages distinct')
            check(set(entry.get('features', [])) <= set(operation['features']), f'{name}: profile features are operation features')


def advertised_entry(operation: dict, profile: dict):
    matches = [e for e in operation['profiles'] if profile_identity(e) == profile_identity(profile)]
    check(len(matches) <= 1, 'a request profile matches at most one entry')
    return matches[0] if matches else None


def check_schemas() -> None:
    for rel, schema in SCHEMAS.items():
        Draft202012Validator.check_schema(schema)
        check('/contracts/v1/' not in json.dumps(schema), f'{rel}: contains no v1 URI')

        def refs(value):
            if isinstance(value, dict):
                if '$ref' in value:
                    yield value['$ref']
                for child in value.values():
                    yield from refs(child)
            elif isinstance(value, list):
                for child in value:
                    yield from refs(child)

        for reference in refs(schema):
            REGISTRY.resolver().lookup(reference)
        if rel.startswith('artifacts/'):
            check(schema.get('additionalProperties') is True, f'{rel}: top-level artifact schema must be open')
            check(schema['properties']['schema_version'] == {'const': 2}, f'{rel}: artifact schema_version must be const 2')
        if rel.startswith('operations/'):
            check(schema.get('additionalProperties') is False, f'{rel}: operation payload schema must be closed')
        check(True, schema['$id'])


def check_examples() -> None:
    artifact_index: dict[str, dict] = {}
    op_examples = set()
    art_examples = set()
    event_examples = set()
    for path in sorted((ROOT / 'examples').rglob('*.json')):
        value = json.loads(path.read_text(encoding='utf-8'))
        parts = path.relative_to(ROOT / 'examples').parts[:-1]
        if 'operations' in parts:
            schema_name = 'invocation.schema.json'
            op_examples.add(path.stem)
        elif 'artifacts' in parts:
            schema_name = 'artifacts/' + path.stem + '.schema.json'
            art_examples.add(path.stem)
            artifact_index[json_ref(value)['sha256']] = value
        elif 'events' in parts:
            schema_name = 'event.schema.json'
            event_examples.add(path.stem)
        else:
            schema_name = path.stem + '.schema.json'
        validate(schema_name, value)
        check_cast_candidates(value, str(path))
        if schema_name == 'capabilities.schema.json':
            check_capabilities(value, str(path))
        check(True, str(path.relative_to(ROOT)))

    expected_ops = {name.removeprefix('operations/').removesuffix('.schema.json') for name in SCHEMAS if name.startswith('operations/')}
    expected_arts = {name.removeprefix('artifacts/').removesuffix('.schema.json') for name in SCHEMAS if name.startswith('artifacts/')}
    check(op_examples == expected_ops, f'examples/operations matches all 18 operations: diff={op_examples ^ expected_ops}')
    check(art_examples == expected_arts, f'examples/artifacts matches all 26 artifacts: diff={art_examples ^ expected_arts}')
    check(event_examples == {'progress', 'artifact', 'audio_chunk', 'completed', 'failed', 'cancelled'}, 'all 6 event examples present')

    # Verify dereferenced grants on every operation example
    for op_name in sorted(op_examples):
        inv = json.loads((ROOT / 'examples/operations' / f'{op_name}.json').read_text(encoding='utf-8'))
        req = inv['request']
        wanted = {rfc8785.dumps(r) for r in dereferenced_set(req, artifact_index)}
        granted = {rfc8785.dumps(r) for r in req['input_artifacts']}
        check(granted == wanted, f'examples/operations/{op_name}.json: grants equal exact dereferenced set')


def check_operation_catalogue() -> None:
    catalogue = read_conformance('operation-catalogue.json')
    expected_version = (ROOT / 'VERSION').read_text(encoding='utf-8').strip()
    check(catalogue.get('wire_version') == expected_version, f'operation-catalogue wire_version matches VERSION ({expected_version})')
    expected_ops = sorted(name.removeprefix('operations/').removesuffix('.schema.json') for name in SCHEMAS if name.startswith('operations/'))
    expected_arts = sorted('whisperbook.' + name.removeprefix('artifacts/').removesuffix('.schema.json') for name in SCHEMAS if name.startswith('artifacts/'))
    check(sorted(catalogue['operation_ids']) == expected_ops, 'operation-catalogue operation_ids match schemas/operations/')
    check(sorted(catalogue['artifact_schema_ids']) == expected_arts, 'operation-catalogue artifact_schema_ids match schemas/artifacts/')


def check_canonicalization() -> None:
    vectors = read_conformance('canonicalization.json')
    for vector in vectors['vectors']:
        data = rfc8785.dumps(vector['value'])
        check(data.decode('utf-8') == vector['canonical_utf8'], vector['id'] + ' canonical string')
        check(data.hex() == vector['canonical_hex'], vector['id'] + ' canonical hex')
        check(len(data) == vector['byte_length'] and digest(data) == vector['sha256'], vector['id'] + ' digest')
    for vector in vectors['rejections']:
        try:
            rfc8785.dumps(load_interoperable(vector['json_text']))
        except (ValueError, rfc8785.CanonicalizationError):
            check(True, vector['id'])
        else:
            raise AssertionError('Expected canonicalization rejection: ' + vector['id'])


def check_utf8_ranges() -> None:
    for vector in read_conformance('utf8-ranges.json')['vectors']:
        data = vector['text'].encode('utf-8')
        span = vector['range']
        check(data.hex() == vector['utf8_hex'], vector['language'] + ' source bytes')
        check(data[span['start']: span['end']].decode('utf-8') == vector['selected'], vector['language'] + ' selected text')
        bad = vector['invalid_range']
        try:
            data[bad['start']: bad['end']].decode('utf-8')
        except UnicodeDecodeError:
            check(True, vector['language'] + ' invalid boundary')
        else:
            raise AssertionError('Expected invalid UTF-8 boundary')


def check_compatibility() -> None:
    compat = read_conformance('compatibility.json')
    for case in compat['cases']:
        validate('artifacts/source_snapshot.schema.json', case['value'])
        stored = case['stored_utf8'].encode('utf-8')
        check(digest(stored) == case['sha256'], 'compatibility opaque-byte preservation')
        check(rfc8785.dumps(case['value']) == stored, 'compatibility canonical bytes')
    for case in compat['feature_cases']:
        expected = 'accept' if set(case['required_features']) <= set(case['advertised_features']) else 'unsupported'
        check(expected == case['expected'], 'compatibility feature negotiation')


def check_derivation_keys() -> None:
    cases = read_conformance('derivation-keys.json')['cases']
    baseline = cases[0]['derivation_key']
    for case in cases:
        validate('synthesis-identity.schema.json', case['projection'])
        check(digest(rfc8785.dumps(case['projection'])) == case['derivation_key'], case['id'] + ' key digest')
        rr = case['render_request_content']
        projected = {
            'operation_id': 'voice.render',
            'operation_version': 2,
            'engine_text': rr['engine_text'],
            'language': rr['language'],
            'voice_binding': {k: rr[k] for k in ('engine_id', 'preset_id', 'model_assets')},
            'execution_profile': strip_hints(case['execution_profile']),
            'output_settings': rr['semantic_settings'],
            'pronunciation_digest': rr['pronunciations']['sha256'] if 'pronunciations' in rr else None,
            'context': rr.get('context', []),
            'variant_id': rr['variant_id'],
            'required_features': sorted(set(case['required_features'])),
        }
        check(projected == case['projection'], case['id'] + ' projection matches semantic identity (runtime_hints stripped)')
        if case['expected_relation'] == 'same':
            check(case['derivation_key'] == baseline, case['id'] + ' preserves key')
        elif case['expected_relation'] == 'different':
            check(case['derivation_key'] != baseline, case['id'] + ' changes key')


def check_analysis_keys() -> None:
    vectors = read_conformance('analysis-derivation-keys.json')
    books = vectors['reading_books']
    for name, book in books.items():
        validate('artifacts/reading_book.schema.json', book)
        for block in book['blocks']:
            effective_languages(book['language'], block)
        check(True, 'analysis vector book ' + name)
    baselines: dict[str, str] = {}
    for case in vectors['cases']:
        book = books[case['reading_book']]
        projection = case['projection']
        validate('derivation-identity.schema.json', projection)
        check(projection['execution_profile'] == strip_hints(case['execution_profile']), case['id'] + ' strips runtime_hints')
        for item in case['slices']:
            expected = chapter_slice(book, item['chapter_id'], item.get('first_block_id'), item.get('last_block_id'))
            check(item['content'] == expected, case['id'] + ' normative slice projection')
            validate('artifacts/chapter_slice.schema.json', item['content'])
            check(item['ref'] == json_ref(item['content']), case['id'] + ' slice ref matches content')
        check(digest(rfc8785.dumps(projection)) == case['derivation_key'], case['id'] + ' key digest')
        if case['expected_relation'] == 'baseline':
            baselines[case['group']] = case['derivation_key']
        elif case['expected_relation'] == 'same':
            check(case['derivation_key'] == baselines[case['group']], case['id'] + ' preserves key')
        else:
            check(case['derivation_key'] != baselines[case['group']], case['id'] + ' changes key')


def check_dereferenced_grants() -> None:
    vectors = read_conformance('dereferenced-grants.json')
    index = {}
    for artifact in vectors['artifacts']:
        validate('artifacts/' + artifact['schema_id'].split('.', 1)[1] + '.schema.json', artifact)
        index[json_ref(artifact)['sha256']] = artifact
        check_cast_candidates(artifact, 'dereferenced-grants')
    for case in vectors['cases']:
        req = case['request']
        validate('request.schema.json', req)
        wanted = {rfc8785.dumps(r) for r in dereferenced_set(req, index)}
        granted = {rfc8785.dumps(r) for r in req['input_artifacts']}
        check(granted == wanted, case['id'] + ': grants equal dereferenced set')
        full = closure(list(artifact_refs(req['payload'])), index)
        other = [
            r for r in full
            if r['schema_id'] == 'whisperbook.chapter_slice'
            and r['sha256'] in index
            and index[r['sha256']]['extent'] == 'chapter'
            and index[r['sha256']]['chapter_id'] != case['analysed_chapter_id']
        ]
        check(bool(other) and not any(rfc8785.dumps(r) in granted for r in other), case['id'] + ': unanalysed chapter slice is not granted')
        check(len(full) > len(granted), case['id'] + ': transitive closure strictly larger than grants')


def check_language_projection() -> None:
    vectors = read_conformance('language-projection.json')
    for case in vectors['cases']:
        projected = project_block_language(vectors['book_language'], case['block'], case['edits'])
        check(projected == case['expected'], case['id'] + ': language projection')
        effective_languages(vectors['book_language'], projected)


def check_capability_profiles() -> None:
    vectors = read_conformance('capability-profiles.json')
    for case in vectors['tag_cases']:
        check(tag_supported(case['requested'], case['advertised']) == (case['expected'] == 'match'), 'tag match ' + case['id'])
    check_capabilities(vectors['capabilities'], 'capability-profiles')
    operations = {o['operation_id']: o for o in vectors['capabilities']['operations']}
    for case in vectors['cases']:
        operation = operations[case['operation_id']]
        entry = advertised_entry(operation, case['profile'])
        if entry is None:
            outcome = 'unsupported'
        elif 'language' in case:
            outcome = 'accept' if tag_supported(case['language'], entry.get('languages', operation['languages'])) else 'unsupported'
        else:
            feature = case['required_feature']
            if feature not in operation['features']:
                outcome = 'unsupported'
            elif 'features' in entry:
                outcome = 'accept' if feature in entry['features'] else 'unsupported'
            else:
                outcome = 'not_inferable'
        check(outcome == case['expected'], 'capability profile case ' + case['id'])


def check_pack_options() -> None:
    def pack_error(capabilities):
        packs = {}
        for operation in capabilities['operations']:
            choices = set()
            for entry in operation['profiles']:
                pack = entry.get('pack')
                values = entry.get('option_values')
                if pack is None:
                    if values is not None:
                        return 'option_values_without_pack'
                    continue
                canonical = rfc8785.dumps(pack)
                if packs.setdefault(pack['pack_id'], canonical) != canonical:
                    return 'pack_mismatch'
                if len({ascii_lower(tag) for tag in pack['labels']}) != len(pack['labels']):
                    return 'duplicate_label_tag'
                axes = [axis['axis_id'] for axis in pack['axes']]
                if len(set(axes)) != len(axes):
                    return 'duplicate_axis'
                for axis in pack['axes']:
                    if len({ascii_lower(tag) for tag in axis['labels']}) != len(axis['labels']):
                        return 'duplicate_label_tag'
                    declared = [ascii_lower(v['value']) for v in axis['values']]
                    if len(set(declared)) != len(declared):
                        return 'duplicate_value'
                    for value in axis['values']:
                        if len({ascii_lower(tag) for tag in value['labels']}) != len(value['labels']):
                            return 'duplicate_label_tag'
                if values is None or set(values) != set(axes):
                    return 'option_values_mismatch'
                for axis in pack['axes']:
                    if values[axis['axis_id']] not in [v['value'] for v in axis['values']]:
                        return 'option_values_mismatch'
                choice = (pack['pack_id'], rfc8785.dumps(values))
                if choice in choices:
                    return 'duplicate_choice'
                choices.add(choice)
                licences = [(licence['name'], licence['applies_to']) for licence in entry.get('licences', [])]
                if len(set(licences)) != len(licences):
                    return 'duplicate_licence'
            for entry in operation['profiles']:
                if 'licences' in entry and 'pack' not in entry:
                    return 'licences_without_pack'
        return None

    vectors = read_conformance('pack-options.json')
    operations = {}
    for capabilities in vectors['capabilities']:
        check_capabilities(capabilities, 'pack-options:' + capabilities['adapter_id'])
        check(pack_error(capabilities) is None, 'pack-options valid: ' + capabilities['adapter_id'])
        for operation in capabilities['operations']:
            operations[operation['operation_id']] = operation
    for case in vectors['selection_cases']:
        operation = operations.get(case['operation_id'])
        matches = [
            e for e in (operation['profiles'] if operation else [])
            if e.get('pack', {}).get('pack_id') == case['pack_id'] and e.get('option_values') == case['option_values']
        ]
        selected = matches[0]['profile_id'] if len(matches) == 1 else None
        check(selected == case['expected_profile_id'], 'pack selection ' + case['id'])
    for case in vectors['invalid_capabilities']:
        validate('capabilities.schema.json', case['capabilities'])
        check(pack_error(case['capabilities']) == case['expected_error'], 'pack rule ' + case['id'])
    ep_validator = Draft202012Validator(
        {'$ref': 'https://whisperbook.dev/contracts/v2/common.schema.json#/$defs/execution_profile'}, registry=REGISTRY
    )
    for operation in operations.values():
        for entry in operation['profiles']:
            profile = strip_hints(entry)
            check(not list(ep_validator.iter_errors(profile)), 'selected tuple is valid execution_profile')
            for field in ('pack', 'option_values', 'licences', 'languages', 'features'):
                if field in entry:
                    check(bool(list(ep_validator.iter_errors(dict(profile, **{field: entry[field]})))),
                          f'execution_profile rejects capability-only {field}')


def check_telemetry() -> None:
    vectors = read_conformance('telemetry-records.json')
    for record in vectors['accepted']:
        validate('telemetry-record.schema.json', record)
        check(True, 'telemetry accepted ' + record['name'])
    for case in vectors['rejected']:
        check(has_schema_errors('telemetry-record.schema.json', case['record']), 'telemetry rejected ' + case['id'])


def check_candidate_gender() -> None:
    KNOWN = ('female', 'male')

    def suggest(voices, candidates, storyteller_gender):
        first = voices[0]
        compatible = [
            v for v in voices
            if v['engine_id'] == first['engine_id']
            and v['language'].split('-')[0] == first['language'].split('-')[0]
            and v['model_assets'] == first['model_assets']
        ]
        narrator = next((v for v in compatible if storyteller_gender in KNOWN and v['gender'] == storyteller_gender), first)
        pool = [v for v in compatible if v is not narrator] or compatible
        assigned = {}
        for wanted in KNOWN:
            members = sorted(c for c, g in candidates.items() if g == wanted)
            matching = [v for v in pool if v['gender'] == wanted] or [v for v in compatible if v['gender'] == wanted]
            if not matching:
                continue
            for i, c in enumerate(members):
                assigned[c] = matching[i % len(matching)]['voice_id']
        for i, c in enumerate(sorted(c for c in candidates if c not in assigned)):
            assigned[c] = pool[i % len(pool)]['voice_id']
        return narrator['voice_id'], assigned

    vectors = read_conformance('candidate-gender.json')
    bases = {name: json.loads((ROOT / path).read_text(encoding='utf-8')) for name, path in vectors['schemas']['bases'].items()}
    schema_map = {
        'cast_candidates': 'artifacts/cast_candidates.schema.json',
        'voice_library': 'artifacts/voice_library.schema.json',
        'attribution': 'artifacts/attribution.schema.json',
    }

    def build(case):
        val = deepcopy(bases[case['artifact']])
        val.update(case.get('set', {}))
        if 'candidate_gender' in case:
            for item in val['candidates']:
                item['gender'] = case['candidate_gender']
        if 'voice_gender' in case:
            for item in val['voices']:
                item['gender'] = case['voice_gender']
        if 'decision_patch' in case:
            val['decisions'] = [case['decision_patch']]
        return val

    for name, base in bases.items():
        validate(schema_map[name], base)
        check(base['schema_version'] == 2, f'gender base {name} is v2')
    for case in vectors['schemas']['accepted']:
        validate(schema_map[case['artifact']], build(case))
        check(True, 'gender accepted: ' + case['id'])
    for case in vectors['schemas']['rejected']:
        check(has_schema_errors(schema_map[case['artifact']], build(case)), 'gender rejected: ' + case['id'])

    template = bases['voice_library']['voices'][0]
    for case in vectors['suggest_cases']:
        named = vectors[case['voices']] if isinstance(case['voices'], str) else case['voices']
        voices = [{**template, 'preset_id': v['voice_id'], **v} for v in named]
        library = {**bases['voice_library'], 'voices': voices}
        validate('artifacts/voice_library.schema.json', library)
        cands = {
            **bases['cast_candidates'],
            'storyteller_gender': case['storyteller_gender'],
            'candidates': [{'candidate_id': c, 'labels': [c], 'evidence': [], 'gender': g} for c, g in sorted(case['candidates'].items())],
        }
        validate('artifacts/cast_candidates.schema.json', cands)
        narrator, assigned = suggest(voices, case['candidates'], case['storyteller_gender'])
        check(narrator == case['narrator_voice_id'], case['id'] + ': narrator voice')
        check(assigned == case['assignments'], case['id'] + ': character voices')


def check_book_title() -> None:
    vectors = read_conformance('book-title.json')
    for name in vectors['bases']:
        book = json.loads((ROOT / name).read_text(encoding='utf-8'))
        no_title = {k: v for k, v in book.items() if k != 'title'}
        check(not has_schema_errors('artifacts/reading_book.schema.json', no_title), name + ' valid without title')
        for case in vectors['accepted']:
            check(not has_schema_errors('artifacts/reading_book.schema.json', {**no_title, 'title': case['title']}), 'title accepted: ' + case['id'])
        for case in vectors['rejected']:
            check(has_schema_errors('artifacts/reading_book.schema.json', {**no_title, 'title': case['title']}), 'title rejected: ' + case['id'])


def check_playback_end() -> None:
    vectors = read_conformance('playback-end.json')

    def merged(head, members):
        result = {**head, **{k: v for k, v in members.items() if k != 'playback'}}
        if 'playback' in members:
            result['playback'] = {**head['playback'], **members['playback']}
        return result

    for name in vectors['bases']:
        head = json.loads((ROOT / name).read_text(encoding='utf-8'))
        check('playback_ended' not in head and not has_schema_errors('conductor-window-reader.schema.json', head), name + ' valid head')
        ended = merged(head, vectors['at_the_end'])
        check(not has_schema_errors('conductor-window-reader.schema.json', ended), 'head at end accepted: ' + name)
        for case in vectors['rejected']:
            check(has_schema_errors('conductor-window-reader.schema.json', merged(ended, case['replace'])), 'head rejected: ' + case['id'])


def check_conductor_editing() -> None:
    for case in read_conformance('conductor-editing.json')['cases']:
        validate(case['schema'], case['instance'])
        if case['schema'] == 'conductor-command.schema.json' and case['instance']['type'] == 'set_cast_processor':
            caps = case['instance']['payload']['capabilities']
            profile = case['instance']['payload']['profile']
            check_capabilities(caps, case['id'])
            ops = {o['operation_id']: o for o in caps['operations']}
            check(all(n in ops and advertised_entry(ops[n], profile) is not None
                      for n in ('cast.segment', 'cast.mentions', 'cast.reconcile', 'cast.attribute')),
                  case['id'] + ': pinned cast profile advertised')
        check(True, 'conductor-editing: ' + case['id'])


def check_conductor_housekeeping() -> None:
    vectors = read_conformance('conductor-housekeeping.json')
    for case in vectors['accepted_calls']:
        validate('conductor-local-call.schema.json', case['instance'])
        check(True, 'housekeeping call accepted: ' + case['id'])
    for case in vectors['rejected_calls']:
        check(has_schema_errors('conductor-local-call.schema.json', case['instance']), 'housekeeping call rejected: ' + case['id'])
    for case in vectors['accepted_responses']:
        validate('conductor-local-response.schema.json', case['instance'])
        res = case['instance']['result']
        if case['kind'] == 'forget_book':
            check(res['forgotten'] == (res['rows']['books'] > 0), 'forget_book forgotten matches rows.books > 0')
        elif case['kind'] == 'referenced_digests':
            check(res['sha256'] == sorted(set(res['sha256'])), 'referenced_digests sorted and unique')
        elif case['kind'] == 'compact_book':
            check(res['reclaimable_sha256'] == sorted(set(res['reclaimable_sha256'])), 'compact_book reclaimable sorted and unique')
        check(True, 'housekeeping response accepted: ' + case['id'])
    for case in vectors['rejected_responses']:
        check(has_schema_errors('conductor-local-response.schema.json', case['instance']), 'housekeeping response rejected: ' + case['id'])


def check_slice_reconcile() -> None:
    vectors = read_conformance('slice-reconcile.json')
    grouping = vectors['grouping']
    name_keys = grouping['name_keys']['keys']
    sets = {}
    for name, value in grouping['mention_sets'].items():
        validate('artifacts/mentions.schema.json', value)
        piece = grouping['slices'][value['chapter_id']]
        validate('artifacts/chapter_slice.schema.json', piece)
        check(value['chapter_slice'] == json_ref(piece), name + ': mention set names its slice')
        check(value['segmentation'] == json_ref(grouping['segmentations'][value['chapter_id']]), name + ': names its segmentation')
        blocks = {b['block_id']: b['text'].encode('utf-8') for b in piece['blocks']}
        for m in value['mentions']:
            check(blocks[m['block_id']][m['range']['start']: m['range']['end']].decode('utf-8') == m['text'], name + ': mention text')
        sets[name] = (json_ref(value), value)

    ids, outputs = {}, {}
    for case in grouping['cases']:
        given = [sets[n] for n in case['mention_sets']]
        output = case['output']
        validate('artifacts/cast_candidates.schema.json', output)
        check_cast_candidates(output, case['id'])
        groups = {}
        for ref, mv in given:
            for m in mv['mentions']:
                if m['kind'] == 'pronoun' or not m['text'].strip():
                    continue
                if m['kind'] == 'description':
                    key = ('description', ref['sha256'], m['text'].lower())
                elif name_keys.get(m['text']) is None:
                    continue
                else:
                    key = ('name', name_keys[m['text']])
                groups.setdefault(key, []).append((ref['sha256'], m['mention_id'], m['text']))
        got = {}
        for c in output['candidates']:
            ev = [(e['mentions']['sha256'], e['mention_id']) for e in c['evidence']]
            check(ev == sorted(ev), case['id'] + ': sorted evidence')
            got[frozenset(ev)] = c
        check(set(got) == {frozenset((s, i) for s, i, _ in g) for g in groups.values()}, case['id'] + ': grouping matches')
        for key, members in groups.items():
            c = got[frozenset((s, i) for s, i, _ in members)]
            check(c['labels'] == sorted({t for _, _, t in members}), case['id'] + ': labels match')
            check(ids.setdefault(key, c['candidate_id']) == c['candidate_id'], case['id'] + ': stable candidate id')
        outputs[case['id']] = (set(case['mention_sets']), output)

    for small, (p, out) in outputs.items():
        for large, (q, wider) in outputs.items():
            if p < q:
                digests = {sets[n][0]['sha256'] for n in p}
                by_id = {c['candidate_id']: c for c in wider['candidates']}
                for c in out['candidates']:
                    grown = by_id.get(c['candidate_id'])
                    check(grown is not None
                          and [e for e in grown['evidence'] if e['mentions']['sha256'] in digests] == c['evidence']
                          and set(c['labels']) <= set(grown['labels']),
                          f'{small} grows monotonically into {large}')

    prefix = vectors['prefix_analysis']
    baselines = {}
    for case in prefix['cases']:
        proj = case['projection']
        validate('derivation-identity.schema.json', proj)
        check(digest(rfc8785.dumps(proj)) == case['derivation_key'], case['id'] + ': prefix key digest')
        if case['expected_relation'] == 'baseline':
            baselines[case['group']] = case['derivation_key']
        else:
            check((case['derivation_key'] == baselines[case['group']]) == (case['expected_relation'] == 'same'),
                  case['id'] + ': prefix independence')


# ---- Anchored character identity (built-in Contracts v2.0, unified with script windows) ----

def normalise_label(label: str) -> str:
    text = ' '.join(label.split())
    start, end = 0, len(text)
    while start < end and not text[start].isalnum():
        start += 1
    while end > start and not text[end - 1].isalnum():
        end -= 1
    return text[start:end].lower()


def line_range(line: dict) -> tuple[int, int]:
    start = 1000 * line['chapter'] + line['offset']
    return start, start + len(line['text'].encode('utf-8'))


def line_end(line: dict) -> tuple[int, int, int]:
    return line['chapter'], 0, line['offset'] + len(line['text'].encode('utf-8'))


def reached(position, horizon) -> bool:
    return horizon is not None and position <= (horizon['chapter'], 0, horizon['offset'])


def distinct_lines(lines: list[dict]) -> list[dict]:
    out = {}
    for line in sorted(lines, key=lambda l: (line_range(l), l['chapter'], l['offset'])):
        out.setdefault(line_range(line), line)
    return list(out.values())


def overlap(first: list[dict], second: list[dict]) -> dict:
    region = {l['chapter'] for l in first} & {l['chapter'] for l in second}

    def count(xs, ys):
        lines = shared = 0
        for x in xs:
            if x['chapter'] in region:
                lines += 1
                a = line_range(x)
                shared += any(y['chapter'] == x['chapter'] and a[0] < line_range(y)[1] and line_range(y)[0] < a[1] for y in ys)
        return lines, shared

    (a, a2), (b, b2) = count(first, second), count(second, first)
    return {'first': a, 'shared_first': a2, 'second': b, 'shared_second': b2}


def share(o: dict, kind: str) -> bool:
    rule = THRESHOLDS[kind]
    num, den = rule['min_share']
    return (min(o['shared_first'], o['shared_second']) >= rule['min_shared_lines']
            and o['shared_first'] * den >= o['first'] * num
            and o['shared_second'] * den >= o['second'] * num)


def holds(o: dict) -> bool:
    return share(o, 'holds')


def strong(o: dict) -> bool:
    return share(o, 'strong') or (o['first'] > 0 and o['shared_first'] == o['first'] and o['shared_second'] == o['second'])


def strength(o: dict) -> tuple[int, int]:
    return o['shared_second'], o['shared_first']


def decide_identities(characters, candidates, horizon):
    views = []
    for c in candidates:
        description = bool(c['evidence']) and all(l.get('kind') != 'name' for l in c['evidence'])
        uses = [[ch] for ch in c['used_by']] if description and c['used_by'] else [c['used_by']]
        for use in uses:
            chapter = use[0] if len(use) == 1 else None
            scope = chapter
            if description and scope is None:
                scope = min((l['chapter'], l['offset']) for l in c['evidence'])[0]
            lines = distinct_lines([l for l in c['evidence'] if (l['chapter'] == scope if description else chapter is None or l['chapter'] <= chapter)])
            views.append({
                'c': c,
                'key': (c['analysis'], c['candidate_id'], chapter),
                'description': description,
                'scope': scope,
                'lines': lines,
                'known': max((line_end(l) for l in lines), default=None),
                'first': min(((l['chapter'], 0, l['offset']) for l in lines), default=None),
                'labels': sorted({normalise_label(x) for x in c['labels']} - {''}),
            })
    chars = [{'c': k, 'id': k['logical_character_id'], 'lines': distinct_lines(k['anchors']),
              'scope': k.get('scope_chapter'), 'distinct': set(k.get('distinct_from', []))} for k in characters]
    by_id = {k['id']: k for k in chars}
    decision, proposals = [None] * len(views), []
    party = lambda i: '~%s/%s' % views[i]['key'][:2]
    chapters_of = lambda lines: {l['chapter'] for l in lines}

    def propose(a, b, basis, known):
        proposals.append({'parties': (a, b), 'basis': basis, 'known': known})

    for i, v in enumerate(views):
        k = by_id.get(v['c'].get('explicit'))
        if k and (k['scope'] is None or (v['scope'] == k['scope'] if v['scope'] is not None else not v['description'])):
            decision[i] = ('explicit', k['id'])
    matches = {k['id']: [] for k in chars}
    for i, v in enumerate(views):
        if decision[i]:
            continue
        for k in chars:
            if k['scope'] is not None and v['key'][2] is None and not v['description']:
                o = overlap([l for l in v['lines'] if l['chapter'] == k['scope']], k['lines'])
                if holds(o):
                    matches[k['id']].append((i, o))
                    if any(l.get('kind') == 'name' and l['chapter'] != k['scope'] for l in v['lines']):
                        propose(k['id'], i, 'shared_lines', v['known'])
            elif k['scope'] is not None and v['scope'] != k['scope']:
                if not v['description'] and holds(overlap(v['lines'], k['lines'])):
                    propose(k['id'], i, 'shared_lines', v['known'])
            else:
                o = overlap(v['lines'], k['lines'])
                if holds(o):
                    matches[k['id']].append((i, o))
    claims, splits = {}, {}
    for k in chars:
        found = sorted(matches[k['id']], key=lambda m: (tuple(-x for x in strength(m[1])), views[m[0]]['first'] or (), views[m[0]]['key'][:2]))
        held = {}
        for i, v in enumerate(views):
            if decision[i] == ('explicit', k['id']):
                held.setdefault(v['key'][0], set()).update(chapters_of(v['lines']) & chapters_of(k['lines']))
        for i, o in found:
            within = chapters_of(views[i]['lines']) & chapters_of(k['lines'])
            taken = held.setdefault(views[i]['key'][0], set())
            if taken.isdisjoint(within):
                taken.update(within)
                claims.setdefault(i, []).append((k['id'], o))
            else:
                splits.setdefault(i, []).append((k['id'], o))
    ambiguous = set()
    for i, held in claims.items():
        held.sort(key=lambda m: (tuple(-x for x in strength(m[1])), m[0]))
        tied = [m for m in held if strength(m[1]) == strength(held[0][1])]
        if len(tied) > 1:
            decision[i] = ('derived',)
            ambiguous.add(i)
            for n, (a, _) in enumerate(tied):
                for b, _ in tied[n + 1:]:
                    propose(a, b, 'shared_lines', views[i]['known'])
            continue
        decision[i] = ('bound', held[0][0])
        for other, _ in held[1:]:
            propose(held[0][0], other, 'shared_lines', views[i]['known'])
    for i, held in splits.items():
        if not decision[i]:
            decision[i] = ('split', sorted(held, key=lambda m: (tuple(-x for x in strength(m[1])), m[0]))[0][0])
    order = sorted((i for i, v in enumerate(views) if not decision[i] and not v['description']),
                   key=lambda i: (views[i]['known'] is None, views[i]['known'] or (), views[i]['key'][:2]))
    root_of = {}
    for x in order:
        targets = set()
        for y, w in enumerate(views):
            if y == x or w['key'][0] == views[x]['key'][0] or not strong(overlap(views[x]['lines'], w['lines'])):
                continue
            if decision[y] and decision[y][0] in ('bound', 'explicit'):
                propose(decision[y][1], x, 'shared_lines', max(views[x]['known'], w['known']))
            elif y in root_of:
                targets.add(root_of[y])
        root_of[x] = targets.pop() if len(targets) == 1 else x
    for x, root in root_of.items():
        decision[x] = ('derived',) if x == root else ('merged', root)
    for i, v in enumerate(views):
        if not decision[i]:
            decision[i] = ('description_scoped',) if v['description'] else ('derived',)

    def first_named(lines, label):
        named = [l for l in lines if normalise_label(l['text']) == label] or lines
        return min(named, key=lambda l: (l['chapter'], l['offset'])) if named else None

    groups = {}
    for x, root in root_of.items():
        groups.setdefault(root, []).append(x)
    for i in ambiguous | {i for i, d in enumerate(decision) if d[0] == 'description_scoped'}:
        groups[i] = [i]
    for root, members in groups.items():
        lines = distinct_lines([l for m in members for l in views[m]['lines']])
        asked = set()
        for label in sorted({x for m in members for x in views[m]['labels']}):
            for k in chars:
                if label not in {normalise_label(x) for x in k['c']['labels']} or k['id'] in asked:
                    continue
                mine, theirs = first_named(lines, label), first_named(k['lines'], label)
                if mine is None:
                    continue
                asked.add(k['id'])
                propose(k['id'], root, 'same_label', max([line_end(mine)] + ([line_end(theirs)] if theirs else [])))
    asked = set()
    for label in sorted({normalise_label(x) for k in chars for x in k['c']['labels']} - {''}):
        holders = [k for k in chars if label in {normalise_label(x) for x in k['c']['labels']}]
        for n, a in enumerate(holders):
            for b in holders[n + 1:]:
                p, q = first_named(a['lines'], label), first_named(b['lines'], label)
                pair = tuple(sorted((a['id'], b['id'])))
                if p and q and pair not in asked:
                    asked.add(pair)
                    propose(a['id'], b['id'], 'same_label', max(line_end(p), line_end(q)))

    def identity(p):
        if isinstance(p, str):
            return p
        d = decision[p]
        if d[0] in ('bound', 'explicit'):
            scoped = by_id[d[1]]['scope'] is not None and views[p]['key'][2] is None
            return party(p) if scoped else d[1]
        return party(d[1]) if d[0] == 'merged' else party(p)

    int_of = {party(i): i for i in range(len(views))}
    description_party = lambda p: (by_id[p]['scope'] is not None) if p in by_id else views[int_of[p]]['description']
    best = {}
    for p in proposals:
        a, b = sorted((identity(p['parties'][0]), identity(p['parties'][1])))
        if a == b or (a in by_id and b in by_id and (b in by_id[a]['distinct'] or a in by_id[b]['distinct'])):
            continue
        if p['basis'] == 'same_label' and any(description_party(x) for x in (a, b)):
            continue
        k = (a, b, p['basis'])
        if k not in best or p['known'] < best[k]:
            best[k] = p['known']
    identities = []
    for i, v in enumerate(views):
        d = decision[i]
        out = {'analysis': v['key'][0], 'candidate_id': v['key'][1], 'chapter': v['key'][2], 'decision': d[0]}
        if d[0] in ('bound', 'explicit', 'split'):
            out['character'] = d[1]
        if d[0] == 'merged':
            out['into'] = party(d[1])
        identities.append(out)
    out_props = [{'parties': [a, b], 'basis': basis, 'reached': reached(known, horizon)} for (a, b, basis), known in best.items()]
    order_key = lambda x: json.dumps(x, sort_keys=True)
    return sorted(identities, key=order_key), sorted(out_props, key=order_key)


def check_character_identity() -> None:
    vectors = read_conformance('character-identity.json')
    THRESHOLDS.update(vectors['thresholds'])
    for case in vectors['overlap_cases']:
        o = overlap(case['first'], case['second'])
        check(dict(o, holds=holds(o), strong=strong(o)) == case['expected'], 'overlap ' + case['id'])
    rng = random.Random(20261204)
    for case in vectors['identity_cases']:
        expected = case['expected']
        identities, proposals = decide_identities(case['characters'], case['candidates'], case['horizon'])
        order_key = lambda x: json.dumps(x, sort_keys=True)
        check(identities == sorted(expected['identities'], key=order_key), case['id'] + ': identities')
        check(proposals == sorted(expected['proposals'], key=order_key), case['id'] + ': proposals')
        for _ in range(4):
            chars = [dict(k, anchors=rng.sample(k['anchors'], len(k['anchors']))) for k in case['characters']]
            cands = [dict(c, evidence=rng.sample(c['evidence'], len(c['evidence']))) for c in case['candidates']]
            shuffled = decide_identities(rng.sample(chars, len(chars)), rng.sample(cands, len(cands)), case['horizon'])
            check(shuffled == (identities, proposals), case['id'] + ': order independent')

    def accept_cast_outcome(characters, candidate, mapping):
        lines = candidate['evidence']
        if lines and all(l.get('kind') != 'name' for l in lines):
            first = min((l['chapter'], l['offset']) for l in lines)[0]
            lines = [l for l in lines if l['chapter'] == first]
        overlapping = [k['logical_character_id'] for k in characters if holds(overlap(lines, k['anchors']))]
        target = mapping['logical_character_id']
        if target in {k['logical_character_id'] for k in characters}:
            if not mapping.get('confirmed_merge') and (any(x != target for x in overlapping) or target not in overlapping):
                return {'accepted': False, 'error': 'invalid_input', 'reason': 'unconfirmed_merge'}
        elif overlapping:
            return {'accepted': False, 'error': 'invalid_input', 'reason': 'lines_of_accepted_character'}
        return {'accepted': True}

    for case in vectors['accept_cast_cases']:
        check(accept_cast_outcome(case['characters'], case['candidate'], case['mapping']) == case['expected'], 'accept_cast ' + case['id'])

    # Unified v2 book cases: anchored character identity works seamlessly alongside adopt_script_fragment
    for case in vectors['book_cases']:
        book = deepcopy(case['book'])
        events, receipts = 0, {}
        for n, cmd in enumerate(case['commands']):
            sent = {k: v for k, v in cmd.items() if k != 'expected'}
            if cmd['command_id'] in receipts:
                first, outcome = receipts[cmd['command_id']]
                check(first == sent, f'{case["id"]} cmd {n + 1}: retry matches')
            else:
                kind = cmd['type']
                if kind == 'adopt_script_fragment':
                    book['fragments'] += 1
                    outcome = {'accepted': True}
                elif kind == 'accept_cast':
                    outcome = accept_cast_outcome(book['characters'], cmd['candidate'], cmd['mapping'])
                else:
                    ids = cmd['logical_character_ids'] if kind == 'separate_characters' else [cmd['logical_character_id'], cmd['into_logical_character_id']]
                    if len(set(ids)) != 2 or not set(ids) <= {k['logical_character_id'] for k in book['characters']}:
                        outcome = {'accepted': False, 'error': 'invalid_input', 'reason': 'unknown_or_same_character'}
                    else:
                        outcome = {'accepted': True}
                receipts[cmd['command_id']] = (sent, outcome)
                events += int(outcome['accepted'])
            state = {'fragments': book['fragments'], 'events': events}
            check(dict(outcome, book=state) == cmd['expected'], f'{case["id"]} cmd {n + 1}')

    # Publication (I8) & surfacing
    def counted_lines(instances):
        counted, labels = [], []
        for c in instances:
            description = bool(c['evidence']) and all(l.get('kind') != 'name' for l in c['evidence'])
            limit = max(c['used_by'])
            counted += [l for l in c['evidence'] if (l['chapter'] == limit if description else l['chapter'] <= limit)]
            labels += [x for x in c['labels'] if x not in labels]
        return distinct_lines(counted), labels

    def publication(step):
        strip = lambda ls: [{k: v for k, v in l.items() if k != 'kind'} for l in ls]
        committed, labels = counted_lines(step['committed'])
        host_labels, host_anchors = step.get('host', {}).get('labels', []), []
        accepted = step.get('host', {}).get('candidate')
        if accepted:
            lines = accepted['evidence']
            if lines and all(l.get('kind') != 'name' for l in lines):
                lines = [l for l in lines if l['chapter'] == min(l['chapter'] for l in lines)]
            host_anchors = strip(distinct_lines(lines))
            labels += [x for x in accepted['labels'] if x not in labels]
        bound, more = counted_lines(step.get('bound', []))
        labels += [x for x in more if x not in labels]
        lines = strip(distinct_lines(committed + bound))
        horizon = step['horizon']
        reach = [l for l in lines if reached(line_end(l), horizon)]
        shown = {line_range(l): l for l in reach if l['chapter'] < horizon['chapter']}
        known = list(dict.fromkeys(x for x in map(normalise_label, host_labels + labels) if x))
        pool = host_anchors + reach
        for label in known:
            naming = [l for l in pool if normalise_label(l['text']) == label]
            if naming:
                first = min(naming, key=line_range)
                shown.setdefault(line_range(first), first)
        if pool and not any(normalise_label(l['text']) in known for l in pool) and not host_labels:
            first = min(pool, key=line_range)
            shown.setdefault(line_range(first), first)
        anchors = sorted({line_range(l): l for l in host_anchors + list(shown.values())}.values(), key=line_range)
        first_named = {}
        for a in anchors:
            first_named.setdefault(normalise_label(a['text']), line_range(a)[0])
        named_labels = sorted((first_named[normalise_label(x)], x) for x in labels if x not in host_labels and normalise_label(x) in first_named)
        shown_labels = host_labels + [x for _, x in named_labels]
        if not shown_labels:
            shown_labels = list(dict.fromkeys(a['text'] for a in anchors))
        recognition = sorted({line_range(l): l for l in host_anchors + strip(committed)}.values(), key=line_range)
        return {'labels': shown_labels, 'anchors': anchors, 'recognition': recognition}

    for case in vectors['publication_cases']:
        for name, steps in case['timelines'].items():
            for n, step in enumerate(steps):
                got = publication(step)
                check(got == step['expected'], f'publication {case["id"]} {name} step {n + 1}')

    for case in vectors['surfacing_cases']:
        visible = [p for p in case['proposals'] if reached((p['known_at']['chapter'], 0, p['known_at']['offset']), case['horizon'])]
        heard = set(case['heard'])
        visible.sort(key=lambda p: (p['basis'] != 'shared_lines', -sum(x in heard for x in p['parties']),
                                    (p['known_at']['chapter'], p['known_at']['offset']), sorted(p['parties'])))
        out, pairs = [], set()
        for p in visible:
            pair = tuple(sorted(p['parties']))
            if pair not in pairs:
                pairs.add(pair)
                out.append(list(pair))
        check(out[:THRESHOLDS['max_surfaced_proposals']] == case['expected'], 'surfacing ' + case['id'])


def check_script_windows() -> None:
    fixture = read_conformance('script-windows.json')
    index = {}
    for artifact in fixture['artifacts']:
        validate('artifacts/' + artifact['schema_id'].split('.', 1)[1] + '.schema.json', artifact)
        index[json_ref(artifact)['sha256']] = artifact
    whole = fixture['whole_script']
    validate('artifacts/script.schema.json', whole)
    check(json_ref(whole) == fixture['whole_script_ref'], 'window whole_script ref')
    # Verify utterance 0 stays unmerged, utterance 1 is merged passage <= 400B, and long spans >400B stay separate
    check(whole['utterances'][0]['text'].startswith('First sentence'), 'utterance 0 stays unmerged for TTFA')
    check('Second sentence' in whole['utterances'][1]['text'] and 'Third sentence' in whole['utterances'][1]['text'],
          'utterance 1 merges touching same-speaker spans within 400B')
    check(len(whole['utterances'][1]['text'].encode('utf-8')) <= PASSAGE_MAX_BYTES, 'merged passage <= 400 UTF-8 bytes')
    check(any(u['language'] == 'fr' for u in whole['utterances']), 'language boundary split preserved in window script')

    expected_plan_key = digest(rfc8785.dumps({'semantics': 'whisperbook.conductor.plan_window.v2', 'inputs': fixture['inputs']}))
    check(expected_plan_key == fixture['plan_key'], 'window plan_key matches')

    joined = []
    for idx, win in enumerate(fixture['windows']):
        validate('request.schema.json', win['request'])
        validate('artifacts/script_fragment.schema.json', win['fragment'])
        validate('artifacts/script.schema.json', win['script'])
        check(json_ref(win['script']) == win['fragment']['script'] == win['script_ref'], f'window {idx} script ref')
        check(json_ref(win['fragment']) == win['fragment_ref'], f'window {idx} fragment ref')
        s, e = win['fragment']['start_ordinal'], win['fragment']['end_ordinal']
        check(win['script']['utterances'] == whole['utterances'][s:e], f'window {idx} half-open slice')
        if idx < 3:
            joined.extend(win['script']['utterances'])
    check(joined == whole['utterances'], 'concatenated windows equal whole_script')

    for case in fixture['adoption_cases']:
        accepted, added, error = [], [], None
        for widx in case['windows']:
            w = fixture['windows'][widx]
            s, e = w['fragment']['start_ordinal'], w['fragment']['end_ordinal']
            if w['fragment_ref'] in [a['fragment_ref'] for a in accepted]:
                added.append(0)
            elif any(s < a['fragment']['end_ordinal'] and e > a['fragment']['start_ordinal'] for a in accepted):
                error = 'conflict'
                break
            else:
                accepted.append(w)
                added.append(e - s)
        frontier = 0
        for w in sorted(accepted, key=lambda x: x['fragment']['start_ordinal']):
            if w['fragment']['start_ordinal'] == frontier:
                frontier = w['fragment']['end_ordinal']
        check(frontier == case['expected_through'] and (frontier == len(whole['utterances'])) == case['expected_coverage_complete'],
              'window adoption ' + case['id'])
        check(error == case['expected_error'], 'window adoption error ' + case['id'])
        if 'expected_added' in case:
            check(added == case['expected_added'], 'window duplicate adds zero')

    for case in fixture['planning_rejections']:
        req = deepcopy(fixture['windows'][0]['request'])
        req['payload'].update(case['patch'])
        for k in case.get('remove', []):
            req['payload'].pop(k, None)
        if case['stage'] == 'schema':
            check(has_schema_errors('request.schema.json', req), 'window schema rejects ' + case['id'])
        else:
            validate('request.schema.json', req)
            if 'cursor' in req['payload'] and req['payload']['cursor']['plan_key'] != expected_plan_key:
                got = 'conflict'
            elif req['payload'].get('start_ordinal', 0) > len(whole['utterances']):
                got = 'invalid_input'
            else:
                got = None
            check(got == case['expected'], 'window runtime refusal ' + case['id'])


def check_utterance_anchor() -> None:
    fixture = read_conformance('utterance-anchor.json')
    rows = deepcopy(fixture['rows'])
    for run in fixture['runs']:
        rows.extend(
            {
                'book_id': run['book_id'],
                'chapter_id': run['chapter_id'],
                'logical_utterance_id': run['logical_prefix'] + str(i),
                'ordinal': run['start_ordinal'] + i,
                'covered': run['covered'],
                'included': run['included'],
            }
            for i in range(run['count'])
        )
    rows.sort(key=lambda r: (r['book_id'], fixture['chapter_order'][r['book_id']].index(r['chapter_id']), r['ordinal']))

    def eligible(query):
        return [r for r in rows if r['book_id'] == query['book_id'] and r['covered']
                and (query.get('chapter_id') is None or query['chapter_id'] == r['chapter_id'])]

    def cursor(query, revision, offset):
        return {'book_id': query['book_id'], 'revision': revision, 'collection': 'utterances',
                'chapter_id': query.get('chapter_id'), 'offset': offset}

    def typed_row(row, text=None):
        val = deepcopy(fixture['row_template'])
        val['utterance'].update(logical_utterance_id=row['logical_utterance_id'], chapter_id=row['chapter_id'], included=row['included'])
        val['ordinal'] = row['ordinal']
        if text is not None:
            val['utterance'].update(text=text, original_text=text)
        return val

    def envelope(query, available, start, count, reason=None, text=None):
        rev = fixture['current_revisions'][query['book_id']]
        more = reason is None and start + count < len(available)
        val = {
            'schema_version': 2,
            'view_type': 'conductor.book_page',
            'book_id': query['book_id'],
            'revision': rev,
            'collection': 'utterances',
            'chapter_id': query.get('chapter_id'),
            'items': [] if reason else [typed_row(r, text) for r in available[start: start + count]],
            'next_cursor': cursor(query, rev, start + count) if more else None,
            'has_more': more,
            'reset_required': reason is not None,
            'reset_reason': reason,
        }
        if reason is None:
            val['resolved_cursor'] = cursor(query, rev, start)
        return val

    def page(query, text=None):
        if query['revision'] != fixture['current_revisions'][query['book_id']]:
            return envelope(query, [], 0, 0, 'revision_changed')
        available = eligible(query)
        matches = [i for i, r in enumerate(available) if r['logical_utterance_id'] == query['anchor_logical_utterance_id']]
        if not matches:
            return envelope(query, [], 0, 0, 'anchor_missing')
        start, count = matches[0], 0
        while count < min(query.get('max_items', 64), len(available) - start):
            cand = envelope(query, available, start, count + 1, text=text)
            if len(rfc8785.dumps({'ok': True, 'result': cand})) > query.get('max_bytes', 131072):
                break
            count += 1
        return envelope(query, available, start, count, text=text) if count else 'resource_exhausted'

    for case in fixture['cases']:
        query = {**fixture['base_request'], **case['patch']}
        validate('conductor-local-call.schema.json', query)
        res = page(query)
        check(isinstance(res, dict), 'anchor result fits ' + case['id'])
        validate('conductor-window-reader.schema.json', res)
        if 'expected_reset' in case:
            check(res['reset_reason'] == case['expected_reset'] and 'resolved_cursor' not in res, 'anchor reset ' + case['id'])
        else:
            check(res['resolved_cursor']['offset'] == case['expected_offset']
                  and res['items'][0]['utterance']['logical_utterance_id'] == case['expected_first']
                  and res['has_more'] == case['expected_has_more'], 'anchor lookup ' + case['id'])

    for case in fixture['schema_rejections']:
        query = {**fixture['base_request'], **case['patch']}
        check(has_schema_errors('conductor-local-call.schema.json', query), 'anchor schema rejects ' + case['id'])


def check_fixture(language: str) -> None:
    directory = ROOT / 'conformance' / language
    manifest = json.loads((directory / 'manifest.json').read_text(encoding='utf-8'))
    check(manifest['wire_version'] == (ROOT / 'VERSION').read_text(encoding='utf-8').strip(), f'{language}: manifest wire_version')
    validate('invocation.schema.json', manifest['invocation'])
    index = {}
    for name, ref in manifest['artifacts'].items():
        data = (directory / 'objects' / ref['sha256']).read_bytes()
        check(digest(data) == ref['sha256'] and len(data) == ref['byte_length'], f'{language}: content identity {name}')
        if ref['media_type'] == 'application/json':
            value = json.loads(data)
            validate('artifacts/' + name + '.schema.json', value)
            check(rfc8785.dumps(value) == data, f'{language}: canonical stored bytes {name}')
            check_cast_candidates(value, language)
            index[ref['sha256']] = value
    wanted = {rfc8785.dumps(r) for r in dereferenced_set(manifest['invocation']['request'], index)}
    granted = {rfc8785.dumps(r) for r in manifest['invocation']['request']['input_artifacts']}
    check(granted == wanted, f'{language}: invocation grants equal exact dereferenced set')
    source = (directory / 'objects' / manifest['artifacts']['source_bytes']['sha256']).read_bytes()
    reading = index[manifest['artifacts']['reading_book']['sha256']]
    for block in reading['blocks']:
        check(block['text'].encode('utf-8') == source, f'{language}: preserves source bytes')
        for span in block['source_ranges']:
            check(0 <= span['start'] <= span['end'] <= len(source), f'{language}: source range bounds')
            source[span['start']: span['end']].decode('utf-8')


def main() -> None:
    check_schemas()
    check_examples()
    check_operation_catalogue()
    check_canonicalization()
    check_utf8_ranges()
    check_compatibility()
    check_derivation_keys()
    check_analysis_keys()
    check_dereferenced_grants()
    check_language_projection()
    check_capability_profiles()
    check_pack_options()
    check_telemetry()
    check_candidate_gender()
    check_book_title()
    check_playback_end()
    check_conductor_editing()
    check_conductor_housekeeping()
    check_slice_reconcile()
    check_character_identity()
    check_script_windows()
    check_utterance_anchor()
    for case in read_conformance('schema-rejections.json')['cases']:
        check(has_schema_errors(case['schema'], case['instance']), 'schema rejection: ' + case['id'])
    validate('conformance-cases.schema.json', read_conformance('protocol-cases.json'))
    for language in ('en', 'fr'):
        check_fixture(language)

    on_disk = {p.name for p in (ROOT / 'conformance').glob('*.json')}
    unreferenced = sorted(on_disk - CHECKED_CONFORMANCE)
    check(not unreferenced, f'unreferenced conformance files: {unreferenced}')
    check(CHECKED_CONFORMANCE == on_disk, f'conformance coverage mismatch: {sorted(CHECKED_CONFORMANCE ^ on_disk)}')
    print(f'PASS: {len(SCHEMAS)} schemas; {COUNT} specification checks; all v2.0 examples, rejections, JCS/SHA-256 vectors and EN/FR fixture stores valid.')


if __name__ == '__main__':
    try:
        main()
    except Exception as error:
        print(f'FAIL: {error}', file=sys.stderr)
        sys.exit(1)
