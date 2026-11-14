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
    check_cast_candidates(value, str(path))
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
            check_cast_candidates(value, language)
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
    """Per-byte effective language of a version-2 block, after checking its canonical language ranges."""
    data = block['text'].encode('utf-8')
    block_language = block.get('language', book_language)
    check(block_language != book_language or 'language' not in block, 'block language is not redundant')
    languages = [block_language] * len(data)
    previous = None
    for item in block.get('language_ranges', []):
        span = item['range']
        check((previous['range']['end'] if previous else 0) <= span['start'] < span['end'] <= len(data),
              'language ranges ordered, nonempty, in bounds')
        data[span['start']:span['end']].decode('utf-8')
        check(item['language'] != block_language, 'language range is not redundant')
        check(not previous or previous['range']['end'] < span['start'] or previous['language'] != item['language'],
              'adjacent language ranges never share a language')
        languages[span['start']:span['end']] = [item['language']] * (span['end'] - span['start'])
        previous = item
    return languages


def canonical_ranges(languages, block_language):
    """The one representation of per-byte languages: maximal runs that differ from the block language."""
    ranges = []
    for i, language in enumerate(languages):
        if language == block_language:
            continue
        if ranges and ranges[-1]['range']['end'] == i and ranges[-1]['language'] == language:
            ranges[-1]['range']['end'] = i + 1
        else:
            ranges.append({'range': {'start': i, 'end': i + 1}, 'language': language})
    return ranges


def project_block_language(book_language, block, edits):
    """docs/payloads.md: replacement text takes the language of the last byte it replaces; an insertion takes the
    language of the byte that follows it, or the block language at the end of the block."""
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
    projected = {'text': out.decode('utf-8')}
    if 'language' in block:
        projected['language'] = block['language']
    ranges = canonical_ranges(out_languages, block_language)
    if ranges:
        projected['language_ranges'] = ranges
    return projected


def check_language_projection():
    vectors = json.loads((ROOT / 'conformance' / 'language-projection.json').read_text())
    for case in vectors['cases']:
        projected = project_block_language(vectors['book_language'], case['block'], case['edits'])
        check(projected == case['expected'], case['id'] + ': replacement language follows the projection rule')
        effective_languages(vectors['book_language'], projected)


def ascii_lower(tag):
    return ''.join(chr(ord(c) + 32) if 'A' <= c <= 'Z' else c for c in tag)


def tag_supported(requested, advertised):
    """Exact, ASCII case-insensitive language tag match; no prefix or region fallback."""
    return ascii_lower(requested) in {ascii_lower(tag) for tag in advertised}


PROFILE_KEYS = ('profile_id', 'adapter_id', 'adapter_version', 'model_assets', 'settings')


def profile_identity(entry):
    return rfc8785.dumps({k: entry[k] for k in PROFILE_KEYS})


def check_capabilities(capabilities, name):
    validate('capabilities.schema.json', capabilities)
    for operation in capabilities['operations']:
        seen = set()
        for entry in operation['profiles']:
            identity = profile_identity(entry)
            check(identity not in seen, f'{name}: {operation["operation_id"]} profile entries are distinct tuples')
            seen.add(identity)
            languages = entry.get('languages', [])
            check(all(tag_supported(tag, operation['languages']) for tag in languages),
                  f'{name}: profile languages are operation languages')
            check(len({ascii_lower(tag) for tag in languages}) == len(languages), f'{name}: profile languages distinct')
            check(set(entry.get('features', [])) <= set(operation['features']), f'{name}: profile features are operation features')


def advertised_entry(operation, profile):
    matches = [e for e in operation['profiles'] if profile_identity(e) == profile_identity(profile)]
    check(len(matches) <= 1, 'a request profile matches at most one entry')
    return matches[0] if matches else None


def check_capability_profiles():
    vectors = json.loads((ROOT / 'conformance' / 'capability-profiles.json').read_text())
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


CAST_ANALYSIS = ('cast.segment', 'cast.mentions', 'cast.attribute')
CLOSURE_OPERATIONS = ('document.capture', 'document.extract', 'document.prepare', 'document.reconcile',
                      'cast.reconcile', 'cast.describe', 'voice.suggest')


def unique_refs(refs):
    out, seen = [], set()
    for r in refs:
        key = rfc8785.dumps(r)
        if key not in seen:
            seen.add(key); out.append(r)
    return out


def closure(refs, index):
    """Transitive reference closure over the artifacts present in index (absent ones are leaves)."""
    out, queue = [], list(refs)
    while queue:
        r = queue.pop(0)
        if r in out:
            continue
        out.append(r)
        if r['sha256'] in index:
            queue.extend(artifact_refs(index[r['sha256']]))
    return out


def dereferenced_set(request, index):
    """docs/payloads.md: the references an operation dereferences, besides profile model assets."""
    operation, payload = request['operation_id'], request['payload']
    direct = list(artifact_refs(payload))
    get = lambda r: index[r['sha256']]

    def prepare_set(script_ref):
        script = get(script_ref)
        refs = [script_ref, script['reading_book'], script['voice_assignment'], get(script['voice_assignment'])['voice_library']]
        return refs + ([script['pronunciations']] if 'pronunciations' in script else [])

    if operation in CLOSURE_OPERATIONS or (operation in CAST_ANALYSIS and 'chapter_slice' not in payload):
        refs = closure(direct, index)
    elif operation in ('cast.segment', 'cast.mentions', 'conductor.plan'):
        refs = direct
    elif operation == 'cast.attribute':
        refs = direct + get(payload['cast_candidates'])['mention_sets']
    elif operation == 'voice.prepare':
        refs = prepare_set(payload['script'])
    elif operation == 'voice.synthesize':
        refs = direct + prepare_set(get(payload['render_request'])['script'])
    elif operation == 'voice.timing':
        refs = direct + [get(payload['take'])['audio']]
    else:  # voice.export
        takes = [get(t) for t in payload['takes']]
        refs = direct + [t['audio'] for t in takes] + [t['render_request'] for t in takes] + prepare_set(payload['script'])
    return unique_refs(refs + request['execution_profile']['model_assets'])


def check_grants(request, index, name):
    """Grants are exactly the dereferenced set: sufficient, and nothing nested beyond it."""
    wanted = {rfc8785.dumps(r) for r in dereferenced_set(request, index)}
    granted = {rfc8785.dumps(r) for r in request['input_artifacts']}
    check(granted == wanted, f'{name}: grants are exactly the dereferenced set')


def check_slice_request(request, index, name):
    """Slice mode: context excerpts hold no block of the analysed slice; constraints place by span id only."""
    payload = request['payload']
    analysed = {b['block_id'] for b in index[payload['chapter_slice']['sha256']]['blocks']}
    for item in payload.get('context', []):
        if item['schema_id'] == 'whisperbook.chapter_slice':
            excerpt = index[item['sha256']]
            check(excerpt['extent'] == 'excerpt' and not analysed & {b['block_id'] for b in excerpt['blocks']},
                  f'{name}: context excerpt contains no block of the analysed slice')
    if 'constraints' in payload:
        spans = {s['span_id'] for s in index[payload['segmentation']['sha256']]['spans']}
        for correction in index[payload['constraints']['sha256']]['corrections']:
            check(correction['kind'] == 'speaker' and correction['logical_target_id'] in spans,
                  f'{name}: slice-mode constraint targets a span id of the request segmentation')


def check_dereferenced_grants():
    vectors = json.loads((ROOT / 'conformance' / 'dereferenced-grants.json').read_text())
    index = {}
    for artifact in vectors['artifacts']:
        validate('artifacts/' + artifact['schema_id'].split('.', 1)[1] + '.schema.json', artifact)
        index[json_ref(artifact)['sha256']] = artifact
        check_cast_candidates(artifact, 'dereferenced-grants')
    for case in vectors['cases']:
        request = case['request']
        validate('request.schema.json', request)
        check_grants(request, index, case['id'])
        full = closure(list(artifact_refs(request['payload'])), index)
        granted = {rfc8785.dumps(r) for r in request['input_artifacts']}
        other = [r for r in full if r['schema_id'] == 'whisperbook.chapter_slice' and r['sha256'] in index
                 and index[r['sha256']]['extent'] == 'chapter' and index[r['sha256']]['chapter_id'] != case['analysed_chapter_id']]
        check(bool(other) and not any(rfc8785.dumps(r) in granted for r in other),
              case['id'] + ': another chapter slice is reachable but not granted')
        check(len(full) > len(granted), case['id'] + ': the transitive closure is strictly larger than the grants')
        if request['operation_id'] in CAST_ANALYSIS and 'chapter_slice' in request['payload']:
            check_slice_request(request, index, case['id'])


def check_script(script, index, name):
    """Script version 2: one effective text language per utterance, read_as rule, split ids and pauses."""
    book = index[script['reading_book']['sha256']]
    languages = {b['block_id']: effective_languages(book['language'], b) for b in book['blocks']}
    texts = {b['block_id']: b['text'].encode('utf-8') for b in book['blocks']}
    for u in script['utterances']:
        span = u['range']
        check(texts[u['block_id']][span['start']:span['end']].decode('utf-8') == u['text'], f'{name}: utterance text')
        check(set(languages[u['block_id']][span['start']:span['end']]) == {u['language']},
              f'{name}: utterance language is the one effective text language of its range')
        if 'read_as' in u:
            check(u['read_as'] != u['language'] and u['read_as'] == book['language'],
                  f'{name}: read_as differs from language and is the book language')
    check(len({u['utterance_id'] for u in script['utterances']}) == len(script['utterances']), f'{name}: unique utterance ids')
    if script['segmentation']['sha256'] not in index:
        return
    for span in index[script['segmentation']['sha256']]['spans']:
        parts = [u for u in script['utterances'] if u['block_id'] == span['block_id']
                 and span['range']['start'] <= u['range']['start'] and u['range']['end'] <= span['range']['end']]
        check(parts and parts[0]['range']['start'] == span['range']['start'] and parts[-1]['range']['end'] == span['range']['end']
              and all(a['range']['end'] == b['range']['start'] and a['language'] != b['language'] for a, b in zip(parts, parts[1:])),
              f'{name}: span {span["span_id"]} splits only at language boundaries, contiguously')
        check(all(p['pause_after_ms'] == 0 for p in parts[:-1]), f'{name}: only the last part of a split span pauses')


def check_cast_candidates(value, name):
    """E1: cast_candidates.mention_sets are in ascending sha256 order whatever the request order."""
    if value.get('schema_id') == 'whisperbook.cast_candidates':
        digests = [r['sha256'] for r in value['mention_sets']]
        check(digests == sorted(digests), f'{name}: cast_candidates mention_sets ascend by sha256')


def check_feature_examples():
    """examples/block-language, examples/chapter-slices and examples/conductor-analysis form one artifact graph."""
    base = ROOT / 'examples'
    index, capabilities, invocations, renders, scripts = {}, [], [], [], []
    for directory in ('block-language', 'chapter-slices', 'conductor-analysis'):
        for path in sorted((base / directory).rglob('*.json')):
            value = json.loads(path.read_text())
            parts = path.relative_to(base).parts
            if 'artifacts' in parts:
                index[json_ref(value)['sha256']] = value
                renders += [value] if value['schema_id'] == 'whisperbook.render_request' else []
                scripts += [(path, value)] if value['schema_id'] == 'whisperbook.script' else []
            elif 'operations' in parts:
                invocations.append((path, value['request']))
            elif path.stem == 'capabilities':
                capabilities.append((path, value))
    for path, value in capabilities:
        check_capabilities(value, str(path))
    book = json.loads((base / 'block-language/artifacts/reading_book.json').read_text())
    for value in index.values():
        if value['schema_id'] == 'whisperbook.chapter_slice':
            ids = [b['block_id'] for b in value['blocks']]
            run = (ids[0], ids[-1]) if value['extent'] == 'excerpt' else (None, None)
            check(chapter_slice(book, value['chapter_id'], *run) == value, 'example slice is the projection of the example book')
    for path, script in scripts:
        check_script(script, index, str(path))
    for render in renders:
        script = index[render['script']['sha256']]
        utterances = {u['utterance_id']: u for u in script['utterances']}
        u = utterances[render['utterance_id']]
        check(render['language'] == u.get('read_as', u['language']), 'render_request.language is read_as, else language')
        for item in render.get('context', []):
            check(any(c['text'] == item['text'] and item['language'] == c.get('read_as', c['language']) for c in utterances.values()),
                  'render context language is that utterance render language')
    for path, request in invocations:
        validate('request.schema.json', request)
        check_grants(request, index, str(path))
        if request['operation_id'] in CAST_ANALYSIS and 'chapter_slice' in request['payload']:
            check_slice_request(request, index, str(path))
    work = json.loads((base / 'conductor-analysis/conductor-work.json').read_text())
    for item in work['analysis']['requests']:
        request = item['request']
        projection = {k: request[k] for k in ('operation_id', 'operation_version', 'payload', 'execution_profile')}
        projection['required_features'] = sorted(set(request['required_features']))
        check(digest(rfc8785.dumps(projection)) == item['derivation_key'], 'analysis request derivation key')
        check_grants(request, index, 'analysis work request')
        basis = request['payload'].get('chapter_slice')
        check(basis is None or index[basis['sha256']]['chapter_id'] == item['chapter_id'], 'analysis request chapter')
    for item in work['work']:
        # E4: the item names every feature its request must require; the request schema enforces the version-2 tokens.
        validate('request.schema.json', {'operation_id': item['operation_id'], 'operation_version': item['operation_version'],
                                         'payload': item['payload'], 'input_artifacts': [],
                                         'required_features': item.get('required_features', []),
                                         'execution_profile': item['execution_profile']})
        check(True, 'voice work item carries its required features')
    for value in index.values():
        check_cast_candidates(value, 'feature example')
    policy = work['voice_language_policy']
    read_as = {}
    for _, script in scripts:
        if any('read_as' in u for u in script['utterances']):
            read_as[script['chapter_id']] = sum('read_as' in u for u in script['utterances'])
    check(policy['read_as_by_chapter'] == read_as, 'read_as_by_chapter counts the effective scripts')
    check(sorted(set(policy['text_languages'])) == sorted({l for b in book['blocks'] for l in effective_languages(book['language'], b)}),
          'text_languages are the languages of the accepted reading')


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
                analysed = {b['block_id'] for s in case['slices'] if s['use'] == 'chapter_slice' for b in s['content']['blocks']}
                check(not analysed & {b['block_id'] for b in item['content']['blocks']},
                      case['id'] + ' context excerpt contains no block of the analysed slice')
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


def check_conductor_editing_capabilities():
    """Capabilities recorded by set_cast_processor/set_voice_capabilities follow the profile rules."""
    for case in json.loads((ROOT / 'conformance' / 'conductor-editing.json').read_text())['cases']:
        instance = case['instance']
        if case['schema'] != 'conductor-command.schema.json' or 'capabilities' not in instance.get('payload', {}):
            continue
        capabilities = instance['payload']['capabilities']
        check_capabilities(capabilities, case['id'])
        if instance['type'] == 'set_cast_processor':
            profile = instance['payload']['profile']
            operations = {o['operation_id']: o for o in capabilities['operations']}
            check(all(name in operations and advertised_entry(operations[name], profile) is not None
                      for name in ('cast.segment', 'cast.mentions', 'cast.reconcile', 'cast.attribute')),
                  case['id'] + ': pinned Cast profile is an advertised entry of every analysis operation')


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
        utterance = case.get('script_utterance')
        if utterance is not None:
            # render_request.language is read_as when present, else the utterance (text) language.
            check(render['language'] == utterance.get('read_as', utterance['language'])
                  and utterance.get('read_as') != utterance['language'], case['id'] + ' render language from the Script utterance')
        if case['expected_relation'] == 'same':
            check(case['derivation_key'] == baseline, case['id'] + ' unaffected by provenance/display change')
        elif case['expected_relation'] == 'different':
            check(case['derivation_key'] != baseline, case['id'] + ' changes for semantic work')
    check_analysis_keys()
    check_feature_examples()
    check_dereferenced_grants()
    check_language_projection()
    check_capability_profiles()
    check_conductor_editing_capabilities()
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
