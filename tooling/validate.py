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
    # Feature example sets (e.g. examples/chapter-slices/artifacts/...) reuse the same directory roles.
    parts = path.relative_to(ROOT / 'examples').parts[:-1]
    if 'operations' in parts: name = 'invocation.schema.json'
    elif 'artifacts' in parts: name = 'artifacts/' + path.stem + '.schema.json'
    elif 'events' in parts: name = 'event.schema.json'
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


def json_ref(value):
    data = rfc8785.dumps(value)
    return {'schema_id': value['schema_id'], 'schema_version': value['schema_version'], 'sha256': digest(data),
            'media_type': 'application/json', 'byte_length': len(data)}


SLICE_BLOCK_KEYS = ('block_id', 'text', 'role', 'language', 'language_ranges')


def chapter_slice(reading_book, chapter_id, first=None, last=None):
    """The normative chapter_slice projection (docs/payloads.md)."""
    chapter = [c for c in reading_book['chapters'] if c['chapter_id'] == chapter_id]
    check(len(chapter) == 1, f'slice: chapter {chapter_id} exists once')
    ids = chapter[0]['block_ids']
    if first is not None:
        ids = ids[ids.index(first):ids.index(last) + 1]
        check(len(ids) > 0, 'slice: excerpt is a nonempty contiguous run')
    blocks = {b['block_id']: b for b in reading_book['blocks']}
    return {'schema_id': 'whisperbook.chapter_slice', 'schema_version': 1, 'chapter_id': chapter_id,
            'title': chapter[0]['title'], 'language': reading_book['language'],
            'extent': 'chapter' if first is None else 'excerpt',
            'blocks': [{k: blocks[i][k] for k in SLICE_BLOCK_KEYS if k in blocks[i]} for i in ids]}


def effective_languages(book_language, block):
    """Per-byte effective language of a version-2 block, after checking its language ranges."""
    data = block['text'].encode('utf-8')
    block_language = block.get('language', book_language)
    check(block_language != book_language or 'language' not in block, 'block language is not redundant')
    languages = [block_language] * len(data)
    previous_end = 0
    for item in block.get('language_ranges', []):
        span = item['range']
        check(previous_end <= span['start'] < span['end'] <= len(data), 'language ranges ordered, nonempty, in bounds')
        data[span['start']:span['end']].decode('utf-8')
        check(item['language'] != block_language, 'language range is not redundant')
        languages[span['start']:span['end']] = [item['language']] * (span['end'] - span['start'])
        previous_end = span['end']
    return languages


def check_block_language_examples():
    base = ROOT / 'examples'
    book = json.loads((base / 'block-language/artifacts/reading_book.json').read_text())
    slice_value = json.loads((base / 'chapter-slices/artifacts/chapter_slice.json').read_text())
    check(chapter_slice(book, slice_value['chapter_id']) == slice_value, 'example chapter_slice is the projection of the example book')
    excerpt = json.loads((base / 'chapter-slices/artifacts/excerpt/chapter_slice.json').read_text())
    ids = [b['block_id'] for b in excerpt['blocks']]
    check(chapter_slice(book, excerpt['chapter_id'], ids[0], ids[-1]) == excerpt, 'example excerpt is the projection of the example book')
    segmentation = json.loads((base / 'chapter-slices/artifacts/segmentation.json').read_text())
    check(segmentation['chapter_slice'] == json_ref(slice_value), 'example segmentation binds the exact slice')
    for operation in ('cast.segment', 'cast.mentions'):
        request = json.loads((base / f'chapter-slices/operations/{operation}.json').read_text())['request']
        check(request['payload']['chapter_slice'] == json_ref(slice_value), f'example {operation} names the exact slice')
    attribute = json.loads((base / 'chapter-slices/operations/cast.attribute.json').read_text())['request']['payload']
    check(attribute['chapter_slice'] == json_ref(chapter_slice(book, 'ch2')), 'example cast.attribute names the ch2 slice')
    check(attribute['context'] == [json_ref(excerpt)], 'example cast.attribute declares its context excerpt')
    languages = {b['block_id']: effective_languages(book['language'], b) for b in book['blocks']}
    texts = {b['block_id']: b['text'].encode('utf-8') for b in book['blocks']}
    script = json.loads((base / 'block-language/artifacts/script.json').read_text())
    check(script['reading_book'] == json_ref(book), 'example script binds the example book')
    for utterance in script['utterances']:
        span = utterance['range']
        check(texts[utterance['block_id']][span['start']:span['end']].decode('utf-8') == utterance['text'], 'utterance text')
        check(set(languages[utterance['block_id']][span['start']:span['end']]) == {utterance['language']},
              'utterance has one effective language and does not straddle a language boundary')
    render = json.loads((base / 'block-language/artifacts/render_request.json').read_text())
    check(render['script'] == json_ref(script), 'example render_request binds the example script')
    utterance = next(u for u in script['utterances'] if u['utterance_id'] == render['utterance_id'])
    check(render['language'] == utterance['language'], 'render_request.language is the utterance language')
    library = json.loads((base / 'block-language/artifacts/voice_library.json').read_text())
    voice = next(v for v in library['voices'] if v['voice_id'] == render['voice_id'])
    check(voice['language'] != render['language'], 'example renders another language than the library entry')


def check_analysis_keys():
    vectors = json.loads((ROOT / 'conformance' / 'analysis-derivation-keys.json').read_text())
    books = vectors['reading_books']
    for name, book in books.items():
        validate('artifacts/reading_book.schema.json', book)
        for block in book['blocks']:
            effective_languages(book['language'], block)
        check(True, 'analysis vector book ' + name)
    baselines = {}
    for case in vectors['cases']:
        book = books[case['reading_book']]
        projection = case['projection']
        payload = projection['payload']
        validate('derivation-identity.schema.json', projection)
        check(projection['operation_id'] == case['operation_id'], case['id'] + ' operation')
        check(projection['required_features'] == sorted(set(projection['required_features'])), case['id'] + ' sorted features')
        context = []
        for item in case['slices']:
            expected = chapter_slice(book, item['chapter_id'], item.get('first_block_id'), item.get('last_block_id'))
            check(item['content'] == expected, case['id'] + ' slice is the normative projection')
            validate('artifacts/chapter_slice.schema.json', item['content'])
            check(item['ref'] == json_ref(item['content']), case['id'] + ' slice content identity')
            if item['use'] == 'chapter_slice':
                check(payload['chapter_slice'] == item['ref'] and item['chapter_id'] == case['chapter_id'], case['id'] + ' primary slice')
            else:
                context.append(item['ref'])
        if case['slices']:
            check(payload.get('context', []) == context, case['id'] + ' declared context slices')
            check('reading_book' not in payload, case['id'] + ' no whole-book payload in slice mode')
        else:
            check(payload['reading_book'] == json_ref(book), case['id'] + ' legacy whole-book identity')
        check(digest(rfc8785.dumps(projection)) == case['derivation_key'], case['id'] + ' analysis key digest')
        if case['expected_relation'] == 'baseline':
            baselines[case['group']] = case['derivation_key']
        elif case['expected_relation'] == 'same':
            check(case['derivation_key'] == baselines[case['group']], case['id'] + ' unaffected by edits outside its inputs')
        else:
            check(case['derivation_key'] != baselines[case['group']], case['id'] + ' changes with its own inputs')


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
    check_analysis_keys()
    check_block_language_examples()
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
