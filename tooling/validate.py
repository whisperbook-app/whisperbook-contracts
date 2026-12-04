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
from validate_script_windows import check_script_windows
from validate_utterance_anchor import check_utterance_anchor
from validate_plug_and_play import check_pack_options, check_telemetry
from validate_candidate_gender import check_candidate_gender

ROOT = Path(__file__).resolve().parents[1]
SCHEMAS = {p.relative_to(ROOT / 'schemas').as_posix(): json.loads(p.read_text())
           for p in (ROOT / 'schemas').rglob('*.schema.json')}
REGISTRY = Registry().with_resources((s['$id'], Resource.from_contents(s)) for s in SCHEMAS.values())
COUNT = 0
CHECKED_CONFORMANCE = set()


def read_conformance(name):
    CHECKED_CONFORMANCE.add(name)
    return json.loads((ROOT / 'conformance' / name).read_text())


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
    vectors = read_conformance('language-projection.json')
    for case in vectors['cases']:
        projected = project_block_language(vectors['book_language'], case['block'], case['edits'])
        check(projected == case['expected'], case['id'] + ': replacement language follows the projection rule')
        effective_languages(vectors['book_language'], projected)


def ascii_lower(tag):
    return ''.join(chr(ord(c) + 32) if 'A' <= c <= 'Z' else c for c in tag)


def tag_supported(requested, advertised):
    """Exact, ASCII case-insensitive language tag match; no prefix or region fallback."""
    return ascii_lower(requested) in {ascii_lower(tag) for tag in advertised}


def read_as_by_chapter(status, voice_languages, chapters):
    """docs/conductor-api.md#voice-languages. `chapters` maps a chapter to its planned Scripts: the accepted whole
    Script, or the Scripts of its current fragments. Under `supported` every such chapter has an entry, the number
    of its utterances read in the book language, zero included; under any other status the object is empty."""
    if status != 'supported':
        return {}
    return {chapter: sum(script['schema_version'] == 2 and not tag_supported(utterance['language'], voice_languages)
                         for script in scripts for utterance in script['utterances'])
            for chapter, scripts in chapters.items()}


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
    vectors = read_conformance('dereferenced-grants.json')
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
    # The accepted Scripts are planner outputs, without read_as; the effective ones carry it.
    accepted = {script['chapter_id']: [script] for _, script in scripts if not any('read_as' in u for u in script['utterances'])}
    check(policy['read_as_by_chapter'] == read_as_by_chapter(policy['status'], policy['voice_languages'], accepted),
          'read_as_by_chapter has one entry per chapter with an accepted Script under supported, zero included')
    for _, script in scripts:
        if any('read_as' in u for u in script['utterances']):
            check(policy['read_as_by_chapter'].get(script['chapter_id']) == sum('read_as' in u for u in script['utterances']),
                  'read_as_by_chapter counts the effective scripts')
    check(sorted(set(policy['text_languages'])) == sorted({l for b in book['blocks'] for l in effective_languages(book['language'], b)}),
          'text_languages are the languages of the accepted reading')


def check_book_title():
    """reading_book.title: optional, one line, no surrounding white space, at most 300 code points."""
    vectors = read_conformance('book-title.json')
    schema = Draft202012Validator(SCHEMAS['artifacts/reading_book.schema.json'], registry=REGISTRY)
    for name in vectors['bases']:
        book = json.loads((ROOT / name).read_text())
        check('title' not in book and not list(schema.iter_errors(book)), name + ' is valid without a title')
        for case in vectors['accepted']:
            check(not list(schema.iter_errors({**book, 'title': case['title']})), 'title accepted: ' + case['id'] + ' in ' + name)
        for case in vectors['rejected']:
            check(bool(list(schema.iter_errors({**book, 'title': case['title']}))), 'title rejected: ' + case['id'] + ' in ' + name)


def check_playback_end():
    """head.playback_ended: optional, exactly true, and only on a head whose playback holds no line."""
    vectors = read_conformance('playback-end.json')
    schema = Draft202012Validator(SCHEMAS['conductor-window-reader.schema.json'], registry=REGISTRY)

    def merged(head, members):
        result = {**head, **{k: v for k, v in members.items() if k != 'playback'}}
        if 'playback' in members:
            result['playback'] = {**head['playback'], **members['playback']}
        return result

    for name in vectors['bases']:
        head = json.loads((ROOT / name).read_text())
        check('playback_ended' not in head and not list(schema.iter_errors(head)), name + ' is a valid head without playback_ended')
        ended = merged(head, vectors['at_the_end'])
        check(not list(schema.iter_errors(ended)), 'head at its end accepted: ' + name)
        for case in vectors['rejected']:
            check(bool(list(schema.iter_errors(merged(ended, case['replace'])))), 'head rejected: ' + case['id'] + ' in ' + name)


def check_analysis_keys():
    vectors = read_conformance('analysis-derivation-keys.json')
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
    for case in read_conformance('conductor-editing.json')['cases']:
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


# ---------------------------------------------------------------- character identity (docs/conductor-api.md#character-identity)

def normalise_label(label):
    """Whitespace runs to one space, leading and trailing non-alphanumeric characters removed, lowercased."""
    text = ' '.join(label.split())
    start, end = 0, len(text)
    while start < end and not text[start].isalnum():
        start += 1
    while end > start and not text[end - 1].isalnum():
        end -= 1
    return text[start:end].lower()


def line_range(line):
    start = 1000 * line['chapter'] + line['offset']
    return start, start + len(line['text'].encode('utf-8'))


def line_end(line):
    return line['chapter'], 0, line['offset'] + len(line['text'].encode('utf-8'))


def reached(position, horizon):
    """I7/I8: a position is reached when it is at or before the horizon; nothing is reached before any heard line."""
    return horizon is not None and position <= (horizon['chapter'], 0, horizon['offset'])


def distinct_lines(lines):
    out = {}
    for line in sorted(lines, key=lambda l: (line_range(l), l['chapter'], l['offset'])):
        out.setdefault(line_range(line), line)
    return list(out.values())


def overlap(first, second):
    """Overlap of two line sets over the chapters in which both have a line (the region)."""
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


THRESHOLDS = {}


def share(o, kind):
    rule = THRESHOLDS[kind]
    num, den = rule['min_share']
    return (min(o['shared_first'], o['shared_second']) >= rule['min_shared_lines']
            and o['shared_first'] * den >= o['first'] * num and o['shared_second'] * den >= o['second'] * num)


def holds(o):
    return share(o, 'holds')


def strong(o):
    return share(o, 'strong') or (o['first'] > 0 and o['shared_first'] == o['first'] and o['shared_second'] == o['second'])


def strength(o):
    return o['shared_second'], o['shared_first']


def decide_identities(characters, candidates, horizon):
    """Reference model of rules I1-I12 over one situation; returns (identities, proposals) in vector terms."""
    views = []
    for c in candidates:
        description = bool(c['evidence']) and all(l.get('kind') != 'name' for l in c['evidence'])
        uses = [[ch] for ch in c['used_by']] if description and c['used_by'] else [c['used_by']]
        for use in uses:
            chapter = use[0] if len(use) == 1 else None
            scope = chapter
            if description and scope is None:
                scope = min((l['chapter'], l['offset']) for l in c['evidence'])[0]
            lines = distinct_lines([l for l in c['evidence'] if (l['chapter'] == scope if description else
                                                                    chapter is None or l['chapter'] <= chapter)])
            views.append({'c': c, 'key': (c['analysis'], c['candidate_id'], chapter), 'description': description,
                          'scope': scope, 'lines': lines, 'known': max((line_end(l) for l in lines), default=None),
                          'first': min(((l['chapter'], 0, l['offset']) for l in lines), default=None),
                          'labels': sorted({normalise_label(x) for x in c['labels']} - {''})})
    chars = [{'c': k, 'id': k['logical_character_id'], 'lines': distinct_lines(k['anchors']), 'scope': k.get('scope_chapter'),
              'distinct': set(k.get('distinct_from', []))} for k in characters]
    by_id = {k['id']: k for k in chars}
    decision, proposals = [None] * len(views), []
    party = lambda i: '~%s/%s' % views[i]['key'][:2]
    chapters_of = lambda lines: {l['chapter'] for l in lines}

    def propose(a, b, basis, known, label=None):
        proposals.append({'parties': (a, b), 'basis': basis, 'known': known})

    for i, v in enumerate(views):  # 1. explicit acts
        k = by_id.get(v['c'].get('explicit'))
        if k and (k['scope'] is None or (v['scope'] == k['scope'] if v['scope'] is not None else not v['description'])):
            decision[i] = ('explicit', k['id'])
    matches = {k['id']: [] for k in chars}  # 2. recognition by lines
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
        if len(tied) > 1:  # I2: a tie binds neither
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
    # 3. unaccepted named candidates merge on strong overlap, a later-known one into one earlier identity (I5, I6).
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
    for i, v in enumerate(views):  # 4. what is left
        if not decision[i]:
            decision[i] = ('description_scoped',) if v['description'] else ('derived',)
    # 5. same label without shared lines (I1: a question, never a binding).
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
    # Identities as the listener knows them; proposals one per pair and basis, the earliest known.
    def identity(p):
        if isinstance(p, str):
            return p
        d = decision[p]
        if d[0] in ('bound', 'explicit'):
            scoped = by_id[d[1]]['scope'] is not None and views[p]['key'][2] is None
            return party(p) if scoped else d[1]
        return party(d[1]) if d[0] == 'merged' else party(p)
    description_party = lambda p: (by_id[p]['scope'] is not None) if p in by_id else views[int_of[p]]['description']
    int_of = {party(i): i for i in range(len(views))}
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
    proposals = [{'parties': [a, b], 'basis': basis, 'reached': reached(known, horizon)} for (a, b, basis), known in best.items()]
    order_key = lambda x: json.dumps(x, sort_keys=True)
    return sorted(identities, key=order_key), sorted(proposals, key=order_key)


def surface(proposals, heard, horizon):
    """identity_proposals: reached ones, one per pair (shared_lines first), ranked, capped."""
    visible = [p for p in proposals if reached((p['known_at']['chapter'], 0, p['known_at']['offset']), horizon)]
    visible.sort(key=lambda p: (p['basis'] != 'shared_lines', -sum(x in heard for x in p['parties']),
                                (p['known_at']['chapter'], p['known_at']['offset']), sorted(p['parties'])))
    out, pairs = [], set()
    for p in visible:
        pair = tuple(sorted(p['parties']))
        if pair not in pairs:
            pairs.add(pair)
            out.append(list(pair))
    return out[:THRESHOLDS['max_surfaced_proposals']]


def accept_cast_outcome(characters, candidate, mapping):
    """I4: accept_cast maps a candidate onto an existing character only by its lines or a confirmed merge."""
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


IDENTITY_FEATURE = 'conductor.character_identity.v1'
WINDOWS_FEATURE = 'conductor.script_windows.v1'


def convertible(characters):
    """Conversion at switching: refused when the anchors of one accepted character hold those of another (I4)."""
    return not any(holds(overlap(a['anchors'], b['anchors'])) for n, a in enumerate(characters) for b in characters[n + 1:])


def book_command_outcome(book, command):
    """Switching a book: the outcome of one command on a book, and its effect on the book, in vector terms.

    Character identity is a property of the book: the token says the Conductor can switch one, the rules apply once
    enable_character_identity switched it, and a book that is not switched keeps the 1.1.0 behaviour."""
    refuse = lambda error, reason: {'accepted': False, 'error': error, 'reason': reason}
    kind, switched = command['type'], book['character_identity']
    identity_only = kind in ('enable_character_identity', 'merge_characters', 'separate_characters') or (
        kind == 'accept_cast' and 'confirmed_merge' in command['mapping'])
    if identity_only and IDENTITY_FEATURE not in book['features']:
        return refuse('unsupported', 'not_advertised')
    if kind == 'enable_character_identity':
        if switched:
            return {'accepted': True, 'changed': False}
        if book['fragments']:
            return refuse('unsupported', 'window_book')
        if not convertible(book['characters']):
            return refuse('conflict', 'cast_not_convertible')
        book['character_identity'] = True
        return {'accepted': True, 'changed': True}
    if kind == 'adopt_script_fragment':
        if WINDOWS_FEATURE not in book['features']:
            return refuse('unsupported', 'not_advertised')
        if switched:
            return refuse('unsupported', 'switched_book')
        book['fragments'] += 1
        return {'accepted': True}
    if kind == 'accept_cast':
        if switched:
            return accept_cast_outcome(book['characters'], command['candidate'], command['mapping'])
        return refuse('unsupported', 'not_switched') if identity_only else {'accepted': True}
    if not switched:
        return refuse('unsupported', 'not_switched')
    ids = (command['logical_character_ids'] if kind == 'separate_characters' else
           [command['logical_character_id'], command['into_logical_character_id']])
    if len(set(ids)) != 2 or not set(ids) <= {k['logical_character_id'] for k in book['characters']}:
        return refuse('invalid_input', 'unknown_or_same_character')
    return {'accepted': True}


def wire_command(case_id, command, revision):
    """The wire BookCommand a table command stands for, or None for adopt_script_fragment (a valid fragment)."""
    kind = command['type']
    if kind == 'enable_character_identity':
        payload = {}
    elif kind == 'accept_cast':
        candidate = command['candidate']
        proposal = {'schema_id': 'whisperbook.cast_candidates', 'schema_version': 1, 'sha256': digest(candidate['analysis'].encode()),
                    'media_type': 'application/json', 'byte_length': 2}
        entry = dict(command['mapping'], candidate_id=candidate['candidate_id'], aliases=candidate['labels'])
        payload = {'proposal': proposal, 'base_revision': 0, 'characters': [entry]}
    elif kind in ('merge_characters', 'separate_characters'):
        payload = {k: v for k, v in command.items() if k.endswith(('logical_character_id', 'logical_character_ids'))}
    else:
        return None
    return {'command_id': command['command_id'], 'book_id': case_id, 'expected_revision': revision, 'type': kind, 'payload': payload}


def check_book_cases(vectors):
    for case in vectors['book_cases']:
        book = json.loads(json.dumps(case['book']))
        check(IDENTITY_FEATURE in book['features'] or not book['character_identity'],
              f'book {case["id"]}: only a Conductor advertising the token holds a switched book')
        check(not (book['character_identity'] and book['fragments']), f'book {case["id"]}: a switched book is never a window book')
        events, receipts = 0, {}
        for n, command in enumerate(case['commands']):
            name = f'book {case["id"]} command {n + 1}'
            sent = {k: v for k, v in command.items() if k != 'expected'}
            wire = wire_command(case['id'], command, events)
            if wire is not None:
                validate('conductor-command.schema.json', wire)
            if command['command_id'] in receipts:  # a retry returns the first receipt: no second event, no effect
                first, outcome = receipts[command['command_id']]
                check(first == sent, name + ': a retry repeats the command')
            else:
                before = json.loads(json.dumps(book))
                outcome = book_command_outcome(book, command)
                receipts[command['command_id']] = (sent, outcome)
                events += outcome['accepted']
                check(outcome['accepted'] or book == before, name + ': a refusal changes nothing')
                check(book['character_identity'] or not before['character_identity'], name + ': no command switches a book back')
            state = {'character_identity': book['character_identity'], 'fragments': book['fragments'], 'events': events}
            check(dict(outcome, book=state) == command['expected'], name)
            receipt = {'schema_version': 1, 'command_id': command['command_id'], 'book_id': case['id'],
                       'accepted': outcome['accepted'], 'revision': events, 'event_cursor': events, 'result': None}
            if not outcome['accepted']:  # the code is one of the seven protocol codes
                error = {'code': outcome['error'], 'message': outcome['reason'], 'retryable': False}
                validate('conductor-receipt.schema.json', dict(receipt, error=error))
            elif command['type'] == 'enable_character_identity':
                result = {'changed': outcome['changed']}
                validate('conductor-command-result.schema.json', result)
                validate('conductor-receipt.schema.json', dict(receipt, result=result))
                validate('conductor-book-event.schema.json', {'cursor': events, 'revision': events, 'type': command['type'],
                                                              'payload': result})
            check(True, name + ': wire shapes')


def counted_lines(instances):
    """A grouping's counted lines (Terms): up to its using chapter; a description-only candidate's, in that chapter."""
    counted, labels = [], []
    for c in instances:
        description = bool(c['evidence']) and all(l.get('kind') != 'name' for l in c['evidence'])
        limit = max(c['used_by'])
        counted += [l for l in c['evidence'] if (l['chapter'] == limit if description else l['chapter'] <= limit)]
        labels += [x for x in c['labels'] if x not in labels]
    return distinct_lines(counted), labels


def publication(step):
    """I8: what an accepted character publishes, one function of its lines, its labels and the horizon.

    committed: the instances it was accepted with (their counted lines recognise it); bound: candidates bound to it
    later (their lines are only shown); host: accept_cast's labels, as given, and the candidate it accepted, whose lines
    (a description-only one's: those of its first chapter) are published at once and recognise the character."""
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
    shown = {line_range(l): l for l in reach if l['chapter'] < horizon['chapter']}  # (a) earlier chapters
    known = list(dict.fromkeys(x for x in map(normalise_label, host_labels + labels) if x))
    pool = host_anchors + reach
    for label in known:  # (b) the earliest reached line naming each label
        naming = [l for l in pool if normalise_label(l['text']) == label]
        if naming:
            first = min(naming, key=line_range)
            shown.setdefault(line_range(first), first)
    named = any(normalise_label(l['text']) in known for l in pool)
    if pool and not named and not host_labels:  # (c) a placeholder while no label is named
        first = min(pool, key=line_range)
        shown.setdefault(line_range(first), first)
    anchors = sorted({line_range(l): l for l in host_anchors + list(shown.values())}.values(), key=line_range)
    first_named = {}
    for a in anchors:
        first_named.setdefault(normalise_label(a['text']), line_range(a)[0])
    named_labels = sorted((first_named[normalise_label(x)], x) for x in labels
                          if x not in host_labels and normalise_label(x) in first_named)
    shown_labels = host_labels + [x for _, x in named_labels]
    if not shown_labels:
        shown_labels = list(dict.fromkeys(a['text'] for a in anchors))
    recognition = sorted({line_range(l): l for l in host_anchors + strip(committed)}.values(), key=line_range)
    return {'labels': shown_labels, 'anchors': anchors, 'recognition': recognition}


def check_character_identity():
    vectors = read_conformance('character-identity.json')
    THRESHOLDS.update(vectors['thresholds'])
    for case in vectors['overlap_cases']:
        o = overlap(case['first'], case['second'])
        check(dict(o, holds=holds(o), strong=strong(o)) == case['expected'], 'overlap ' + case['id'])
    rng = __import__('random').Random(20261115)
    for case in vectors['identity_cases']:
        expected = case['expected']
        identities, proposals = decide_identities(case['characters'], case['candidates'], case['horizon'])
        order_key = lambda x: json.dumps(x, sort_keys=True)
        check(identities == sorted(expected['identities'], key=order_key), case['id'] + ': identities')
        check(proposals == sorted(expected['proposals'], key=order_key), case['id'] + ': proposals')
        for _ in range(8):  # I11: no decision depends on the order of any input list
            characters = [dict(k, anchors=rng.sample(k['anchors'], len(k['anchors']))) for k in case['characters']]
            candidates = [dict(c, evidence=rng.sample(c['evidence'], len(c['evidence']))) for c in case['candidates']]
            shuffled = decide_identities(rng.sample(characters, len(characters)), rng.sample(candidates, len(candidates)), case['horizon'])
            check(shuffled == (identities, proposals), case['id'] + ': independent of input order')
    for case in vectors['accept_cast_cases']:
        check(accept_cast_outcome(case['characters'], case['candidate'], case['mapping']) == case['expected'], 'accept_cast ' + case['id'])
    check_book_cases(vectors)
    for case in vectors['publication_cases']:
        published = {}
        for name, steps in case['timelines'].items():
            for n, step in enumerate(steps):
                got = publication(step)
                check(got == step['expected'], f'publication {case["id"]} {name} step {n + 1}')
                # Only what is reached, a host's accept_cast aside, is ever published.
                host = {line_range(a) for a in step.get('host', {}).get('candidate', {}).get('evidence', [])}
                check(all(line_range(a) in host or reached(line_end(a), step['horizon']) for a in got['anchors']),
                      f'publication {case["id"]} {name} step {n + 1}: nothing beyond the horizon')
                published.setdefault(n, []).append((step['horizon'], got['labels'], got['anchors']))
        # The same lines, labels and horizon publish the same value, whichever order analysis and hearing came in.
        for n, values in published.items():
            check(all(v == values[0] for v in values), f'publication {case["id"]} step {n + 1}: same value on every timeline')
    for case in vectors['surfacing_cases']:
        check(surface(case['proposals'], set(case['heard']), case['horizon']) == case['expected'], 'surfacing ' + case['id'])


# ---------------------------------------------------------------- slice-mode cast.reconcile (docs/protocol.md#reconciling-chapter-slices)

def expected_groups(sets, name_keys):
    """Name mentions group by their name key across every set (the key is the processor's, recorded in the vectors;
    no key, no candidate); a description groups by its lowercased text within its own set; pronouns form none."""
    groups = {}
    for ref, mentions in sets:
        for m in mentions['mentions']:
            if m['kind'] == 'pronoun' or not m['text'].strip():
                continue
            if m['kind'] == 'description':
                key = ('description', ref['sha256'], m['text'].lower())
            elif name_keys[m['text']] is None:
                continue
            else:
                key = ('name', name_keys[m['text']])
            groups.setdefault(key, []).append((ref['sha256'], m['mention_id'], m['text']))
    return groups


def check_book_reconcile():
    """Whole-book (version-1) cast.reconcile: a description is a candidate of its own set, never merged with a name."""
    vectors = read_conformance('book-reconcile.json')
    check(vectors['wire_version'] == (ROOT / 'VERSION').read_text().strip(), 'book-reconcile: wire version is VERSION')
    check('Over version-1 sets a `description` mention' in (ROOT / 'docs' / 'protocol.md').read_text(),
          'book-reconcile: protocol states the version-1 description rule')
    book = vectors['reading_book']
    validate('artifacts/reading_book.schema.json', book)
    blocks = {b['block_id']: b['text'].encode('utf-8') for b in book['blocks']}
    sets = {}
    for name, value in vectors['mention_sets'].items():
        validate('artifacts/mentions.schema.json', value)
        check(value['schema_version'] == 1 and value['reading_book'] == json_ref(book), name + ': version-1 set of this reading book')
        piece = vectors['segmentations'][value['chapter_id']]
        validate('artifacts/segmentation.schema.json', piece)
        check(value['segmentation'] == json_ref(piece), name + ': and its segmentation')
        for m in value['mentions']:
            check(blocks[m['block_id']][m['range']['start']:m['range']['end']].decode('utf-8') == m['text'], name + ': mention text')
        sets[name] = (json_ref(value), value)
    for case in vectors['cases']:
        output = case['output']
        validate('artifacts/cast_candidates.schema.json', output)
        check_cast_candidates(output, case['id'])
        given = [sets[n] for n in case['mention_sets']]
        check(sorted(r['sha256'] for r in output['mention_sets']) == sorted(r['sha256'] for r, _ in given), case['id'] + ': mention sets')
        # Version-1 groups: a name by its lowercased text, a description by the literal "description" and its lowercased text,
        # each within its own set; pronouns form none. A name and a description are therefore never one group.
        groups = {}
        for ref, mentions in given:
            for m in mentions['mentions']:
                if m['kind'] != 'pronoun' and m['text'].strip():
                    groups.setdefault((ref['sha256'], m['kind'] == 'description', m['text'].lower()), []).append((ref['sha256'], m['mention_id'], m['text']))
        got = {}
        for c in output['candidates']:
            evidence = [(e['mentions']['sha256'], e['mention_id']) for e in c['evidence']]
            check(evidence == sorted(evidence), case['id'] + ': evidence by mention set digest then mention id')
            got[frozenset(evidence)] = c
        check(set(got) == {frozenset((s, i) for s, i, _ in g) for g in groups.values()}, case['id'] + ': grouping within each set')
        for g in groups.values():
            c = got[frozenset((s, i) for s, i, _ in g)]
            check(c['labels'] == sorted({t for _, _, t in g}), case['id'] + ': labels are the distinct mention texts')
        check(len({c['candidate_id'] for c in output['candidates']}) == len(output['candidates']), case['id'] + ': distinct ids')
    # An id is a function of the group alone: the same group has the same id in every case, and no two groups share one.
    seen = {}
    for case in vectors['cases']:
        for c in case['output']['candidates']:
            key = frozenset((e['mentions']['sha256'], e['mention_id']) for e in c['evidence'])
            check(seen.setdefault(c['candidate_id'], key) == key, case['id'] + ': one id, one group')
            seen.setdefault(key, c['candidate_id'])
            check(seen[key] == c['candidate_id'], case['id'] + ': one group, one id')


def check_slice_reconcile():
    vectors = read_conformance('slice-reconcile.json')
    grouping = vectors['grouping']
    name_keys = grouping['name_keys']['keys']
    sets = {}
    for name, value in grouping['mention_sets'].items():
        validate('artifacts/mentions.schema.json', value)
        sets[name] = (json_ref(value), value)
        if value['schema_version'] == 2:
            piece = grouping['slices'][value['chapter_id']]
            validate('artifacts/chapter_slice.schema.json', piece)
            check(value['chapter_slice'] == json_ref(piece), name + ': mention set names its slice')
            check(value['segmentation'] == json_ref(grouping['segmentations'][value['chapter_id']]), name + ': and its segmentation')
            blocks = {b['block_id']: b['text'].encode('utf-8') for b in piece['blocks']}
            for m in value['mentions']:
                check(blocks[m['block_id']][m['range']['start']:m['range']['end']].decode('utf-8') == m['text'], name + ': mention text')
    ids, outputs = {}, {}
    for case in grouping['cases']:
        given = [sets[n] for n in case['mention_sets']]
        versions = {r['schema_version'] for r, _ in given}
        if 'expected_error' in case:
            check(len(versions) > 1 and case['expected_error'] == 'invalid_input', case['id'] + ': mixed versions are invalid_input')
            continue
        output = case['output']
        validate('artifacts/cast_candidates.schema.json', output)
        check_cast_candidates(output, case['id'])
        check(sorted(r['sha256'] for r in output['mention_sets']) == sorted(r['sha256'] for r, _ in given), case['id'] + ': mention sets')
        groups = expected_groups(given, name_keys)
        got = {}
        for c in output['candidates']:
            evidence = [(e['mentions']['sha256'], e['mention_id']) for e in c['evidence']]
            check(evidence == sorted(evidence), case['id'] + ': evidence by mention set digest then mention id')
            got[frozenset(evidence)] = c
        check(set(got) == {frozenset((s, i) for s, i, _ in g) for g in groups.values()}, case['id'] + ': grouping across chapters')
        for key, members in groups.items():
            c = got[frozenset((s, i) for s, i, _ in members)]
            check(c['labels'] == sorted({t for _, _, t in members}), case['id'] + ': labels are the distinct mention texts')
            # The id is a function of the group alone: of the name key for a name, of the set and text for a description.
            check(ids.setdefault(key, c['candidate_id']) == c['candidate_id'], case['id'] + ': candidate id depends on the group alone')
        check(len({c['candidate_id'] for c in output['candidates']}) == len(output['candidates']), case['id'] + ': distinct ids')
        outputs[case['id']] = (set(case['mention_sets']), output)
    # Growth: a candidate over P keeps its id and its evidence, unchanged, in any P' that contains P.
    for small, (p, out) in outputs.items():
        for large, (q, wider) in outputs.items():
            if p < q:
                digests = {sets[n][0]['sha256'] for n in p}
                by_id = {c['candidate_id']: c for c in wider['candidates']}
                for c in out['candidates']:
                    grown = by_id.get(c['candidate_id'])
                    check(grown is not None and [e for e in grown['evidence'] if e['mentions']['sha256'] in digests] == c['evidence']
                          and set(c['labels']) <= set(grown['labels']), f'{small} grows into {large}')
    # Prefix analysis: chapter N's keys do not depend on chapter N+1.
    prefix = vectors['prefix_analysis']
    index = {json_ref(a)['sha256']: a for a in prefix['artifacts']}
    for value in index.values():
        validate('artifacts/' + value['schema_id'].split('.', 1)[1] + '.schema.json', value)
    baselines = {}
    for case in prefix['cases']:
        book = prefix['reading_books'][case['reading_book']]
        projection, payload = case['projection'], case['projection']['payload']
        validate('derivation-identity.schema.json', projection)
        check(digest(rfc8785.dumps(projection)) == case['derivation_key'], case['id'] + ': key digest')
        order = [c['chapter_id'] for c in book['chapters']]
        if projection['operation_id'] == 'cast.attribute':
            check(chapter_slice(book, case['chapter_id']) == index[payload['chapter_slice']['sha256']], case['id'] + ': slice of this book')
            candidates = index[payload['cast_candidates']['sha256']]
            covered = [index[r['sha256']]['chapter_id'] for r in candidates['mention_sets']]
        else:
            covered = [index[r['sha256']]['chapter_id'] for r in payload['mention_sets']]
        for r in (payload['mention_sets'] if projection['operation_id'] == 'cast.reconcile' else candidates['mention_sets']):
            mentions = index[r['sha256']]
            check(chapter_slice(book, mentions['chapter_id']) == index[mentions['chapter_slice']['sha256']], case['id'] + ': mention set of this book')
        is_prefix = sorted(covered, key=order.index) == order[:order.index(case['chapter_id']) + 1]
        check(is_prefix != case['group'].startswith('book-wide'), case['id'] + ': candidates reconciled from chapters 1..N, or book-wide')
        if case['expected_relation'] == 'baseline':
            baselines[case['group']] = case['derivation_key']
        else:
            check((case['derivation_key'] == baselines[case['group']]) == (case['expected_relation'] == 'same'),
                  case['id'] + ': ' + case['expected_relation'] + ' key after an edit in a later chapter')


def snapshots_in(value):
    """Every book snapshot inside an example or acceptance instance (a snapshot, an observation, a local response)."""
    if isinstance(value, dict):
        if {'schema_version', 'book_id', 'utterances', 'characters'} <= value.keys():
            yield value
        else:
            for child in value.values():
                yield from snapshots_in(child)


def check_books_not_switched():
    """A book that is not switched keeps the 1.1.0 surface: no flag, no identity_proposals, no derived speaker id."""
    found = [(str(p.relative_to(ROOT)), s) for p in sorted((ROOT / 'examples').rglob('*.json'))
             if 'artifacts' not in p.relative_to(ROOT).parts for s in snapshots_in(json.loads(p.read_text()))]
    found += [(case['id'], s) for case in read_conformance('conductor-editing.json')['cases']
              for s in snapshots_in(case['instance'])]
    check(sum(s.get('character_identity') is True for _, s in found) == 1 and len(found) > 5,
          'the examples hold one switched book and several that are not switched')
    for name, snapshot in found:
        switched = snapshot.get('character_identity') is True
        check(switched == ('character_identity' in snapshot) == ('identity_proposals' in snapshot),
              name + ': the flag is true or absent, and identity_proposals is present only with it')
        check(switched <= (snapshot['schema_version'] == 2), name + ': only a version-2 snapshot carries the flag')
        derived = {u['logical_character_id'] for u in snapshot['utterances']} - set(snapshot['characters']) - {'narrator', 'unknown'}
        check(switched or not derived, name + ': a book that is not switched names no derived speaker id')


def check_switch_examples(base, snapshot):
    """enable_character_identity: command, result, event and receipt; sent again; refused; the flag in snapshot and head."""
    load = lambda *parts: json.loads(base.joinpath(*parts).read_text())
    sent = []
    for directory, changed in (('enable', True), ('enable-again', False)):
        command, result = load(directory, 'conductor-command.json'), load(directory, 'conductor-command-result.json')
        event, receipt = load(directory, 'conductor-book-event.json'), load(directory, 'conductor-receipt.json')
        check(command['type'] == 'enable_character_identity' and command['payload'] == {} and command['book_id'] == snapshot['book_id'],
              directory + ': the command has the empty payload')
        check(result == {'changed': changed}, directory + ': changed says whether this command switched the book')
        check(event['type'] == command['type'] and event['payload'] == result, directory + ': the event payload is the result')
        check(receipt['accepted'] and receipt['result'] == result
              and (receipt['command_id'], receipt['book_id']) == (command['command_id'], command['book_id'])
              and (receipt['revision'], receipt['event_cursor']) == (event['revision'], event['cursor'])
              and event['revision'] > command['expected_revision'], directory + ': one receipt and one event under the ordinary revision rules')
        sent.append((command, event))
    (first, switched_at), (again, _) = sent
    check(first['command_id'] != again['command_id'] and switched_at['revision'] <= again['expected_revision'],
          'changed is false for a new command id on the switched book')
    check(switched_at['revision'] <= snapshot['revision'], 'the snapshot with the flag follows the switch')
    for directory in ('accept-cast', 'merge', 'separate'):
        command = load(directory, 'conductor-command.json')
        check(command['book_id'] == snapshot['book_id'] and command['expected_revision'] >= switched_at['revision'],
              directory + ': identity commands and confirmed_merge are sent to the switched book')
    window_head = json.loads((ROOT / 'examples/script-windows/head/conductor-window-reader.json').read_text())
    for directory, code in (('enable-window-book', 'unsupported'), ('enable-unconvertible-cast', 'conflict')):
        command, receipt = load(directory, 'conductor-command.json'), load(directory, 'conductor-receipt.json')
        check(command['type'] == 'enable_character_identity' and command['payload'] == {}
              and (receipt['command_id'], receipt['book_id']) == (command['command_id'], command['book_id'])
              and not receipt['accepted'] and receipt['result'] is None and receipt['error']['code'] == code
              and receipt['revision'] == command['expected_revision'], directory + ': refused with ' + code + ', nothing changes')
    refused = load('enable-window-book', 'conductor-receipt.json')
    check(refused['book_id'] == window_head['book_id'] and window_head['counts']['fragments'] > 0
          and 'character_identity' not in window_head
          and (refused['revision'], refused['event_cursor']) == (window_head['revision'], window_head['event_cursor']),
          'the refusing book is the window example book, which is not switched')
    head = load('head', 'conductor-window-reader.json')
    same = ('book_id', 'revision', 'event_cursor', 'compacted_through', 'source_snapshot', 'reading_book', 'cast_snapshot_ref',
            'profile', 'playback', 'conditions', 'contiguous_ready_utterances', 'cast_revision')
    check(all(head[k] == snapshot[k] for k in same) and head['language'] == snapshot['reading']['language'],
          'the head and the snapshot describe the same revision of the same book')
    check(head.get('character_identity') is True, 'the bounded head carries the flag of a switched book')
    check(head['script_mode'] == 'whole' and head['counts']['fragments'] == 0, 'a switched book is not a window book')
    counts = {'chapters': len(snapshot['reading']['chapters']), 'utterances': len(snapshot['utterances']),
              'readiness': len(snapshot['readiness']), 'characters': len(snapshot['characters']),
              'corrections': len(snapshot['corrections']), 'accepted_artifacts': len(snapshot['accepted_artifacts']),
              'identity_proposals': len(snapshot['identity_proposals']), 'reading_blocks': len(snapshot['reading']['blocks']),
              'candidate_bindings': len(snapshot['cast_snapshot']['bindings'])}
    check(all(head['counts'][k] == v for k, v in counts.items()), 'head counts are those of the snapshot collections')
    ids = [u['logical_utterance_id'] for u in snapshot['utterances']]
    locator = head['playback_locator']
    row = snapshot['utterances'][locator['utterance_offset']]
    chapter = [u['logical_utterance_id'] for u in snapshot['utterances'] if u['chapter_id'] == locator['chapter_id']]
    check(ids[locator['utterance_offset']] == snapshot['playback']['logical_utterance_id'] and row['chapter_id'] == locator['chapter_id']
          and chapter[locator['ordinal']] == row['logical_utterance_id'], 'head playback locator names the snapshot playback utterance')


def check_identity_examples():
    """A switched book: the flag, identity_proposals, derived speaker ids, bindings and redirects; the switching
    command; merge/separate commands and results."""
    base = ROOT / 'examples' / 'character-identity'
    snapshot = json.loads((base / 'conductor-snapshot.json').read_text())
    check(snapshot.get('character_identity') is True, 'the identity example is the snapshot of a switched book')
    check_switch_examples(base, snapshot)
    characters, cast = snapshot['characters'], snapshot['cast_snapshot']
    redirected = {r['from_logical_character_id'] for r in cast['redirects']}
    check(all(r['to_logical_character_id'] in characters and r['from_logical_character_id'] not in characters
              for r in cast['redirects']), 'redirects lead from a merged id to an accepted character in one step')
    keys = [(b['cast_candidates']['sha256'], b['candidate_id']) for b in cast['bindings']]
    check(len(keys) == len(set(keys)), 'one binding per analysis and candidate')
    derived = set()
    for u in snapshot['utterances']:
        lc = u['logical_character_id']
        if lc not in characters and lc not in ('narrator', 'unknown'):
            check(lc not in redirected, 'a derived speaker id is never a merged id')
            derived.add(lc)
    check(bool(derived), 'example names a derived speaker id')
    proposals = snapshot['identity_proposals']
    check(len(proposals) <= 5, 'at most five proposals')
    pairs = [tuple(p['logical_character_id'] for p in x['parties']) for x in proposals]
    check(all(a < b for a, b in pairs) and len(set(pairs)) == len(pairs), 'parties ordered by id; one proposal per pair')
    for x in proposals:
        check(('label' in x) == (x['basis'] == 'same_label') and ('label' not in x or normalise_label(x['label']) == x['label']),
              'same_label proposals carry the normalised label')
        for p in x['parties']:
            check(p['accepted'] == (p['logical_character_id'] in characters) and (p['accepted'] or not p['heard']),
                  'party accepted iff in characters; only an accepted party is heard')
            check(p['accepted'] or p['logical_character_id'] in derived, 'an unaccepted party is a current derived identity')
    merge = json.loads((base / 'merge' / 'conductor-command.json').read_text())
    result = json.loads((base / 'merge' / 'conductor-command-result.json').read_text())
    event = json.loads((base / 'merge' / 'conductor-book-event.json').read_text())
    check(event['type'] == merge['type'] and event['payload'] == result, 'merge event payload is the result')
    check({r['from_logical_character_id']: r['to_logical_character_id'] for r in result['cast_snapshot']['redirects']}.get(
        result['logical_character_id']) == result['into_logical_character_id'], 'merge records a redirect to the survivor')
    check(all(c['logical_character_id'] != result['logical_character_id'] for c in result['cast_snapshot']['characters']),
          'the merged id is no longer an accepted character')
    separate = json.loads((base / 'separate' / 'conductor-command.json').read_text())
    result = json.loads((base / 'separate' / 'conductor-command-result.json').read_text())
    event = json.loads((base / 'separate' / 'conductor-book-event.json').read_text())
    check(event['type'] == separate['type'] and event['payload'] == result
          and set(result['logical_character_ids']) <= {c['logical_character_id'] for c in result['cast_snapshot']['characters']},
          'separate_characters accepts both identities and reports them')


def check_prefix_work():
    """For a switched book, chapter N is attributed against candidates of chapters 1..N; the conductor-analysis
    example is the work of a book switched by enable_character_identity (work itself carries no flag)."""
    base = ROOT / 'examples'
    index = {}
    for path in base.rglob('*.json'):
        value = json.loads(path.read_text())
        if 'artifacts' in path.relative_to(base).parts:
            index[json_ref(value)['sha256']] = value
    conductor = json.loads((base / 'block-language/conductor/capabilities.json').read_text())
    check('conductor.character_identity.v1' in conductor['operations'][0]['features'], 'example Conductor can switch a book to identity')
    book = json.loads((base / 'block-language/artifacts/reading_book.json').read_text())
    order = [c['chapter_id'] for c in book['chapters']]
    work = json.loads((base / 'conductor-analysis/conductor-work.json').read_text())
    uses = [(i['chapter_id'], i['cast_candidates']) for i in work['analysis']['ready']]
    uses += [(r['chapter_id'], r['request']['payload']['cast_candidates']) for r in work['analysis']['requests']
             if r['request']['operation_id'] == 'cast.attribute']
    for chapter, ref in uses:
        covered = sorted((index[m['sha256']]['chapter_id'] for m in index[ref['sha256']]['mention_sets']), key=order.index)
        check(covered == order[:order.index(chapter) + 1], f'{chapter}: attributed against the prefix 1..N')
    for r in work['analysis']['requests']:
        if r['request']['operation_id'] == 'cast.reconcile':
            covered = sorted((index[m['sha256']]['chapter_id'] for m in r['request']['payload']['mention_sets']), key=order.index)
            check(r['chapter_id'] is not None and covered == order[:order.index(r['chapter_id']) + 1], 'reconcile request covers 1..N')


def check_operation_catalogue():
    """conformance/operation-catalogue.json matches VERSION, schemas/operations/, and schemas/artifacts/."""
    catalogue = read_conformance('operation-catalogue.json')
    expected_version = (ROOT / 'VERSION').read_text().strip()
    check(catalogue.get('wire_version') == expected_version,
          f'operation-catalogue wire_version matches VERSION ({expected_version})')
    op_ids = catalogue['operation_ids']
    expected_ops = sorted(name.removeprefix('operations/').removesuffix('.schema.json')
                          for name in SCHEMAS if name.startswith('operations/'))
    check(len(op_ids) == len(set(op_ids)), 'operation-catalogue operation_ids are unique')
    check(sorted(op_ids) == expected_ops,
          f'operation-catalogue operation_ids match schemas/operations/: diff={set(op_ids) ^ set(expected_ops)}')
    artifact_ids = catalogue['artifact_schema_ids']
    expected_artifacts = sorted('whisperbook.' + name.removeprefix('artifacts/').removesuffix('.schema.json')
                                for name in SCHEMAS if name.startswith('artifacts/'))
    check(len(artifact_ids) == len(set(artifact_ids)), 'operation-catalogue artifact_schema_ids are unique')
    check(sorted(artifact_ids) == expected_artifacts,
          f'operation-catalogue artifact_schema_ids match schemas/artifacts/: diff={set(artifact_ids) ^ set(expected_artifacts)}')


def check_conductor_housekeeping():
    """forget_book, referenced_digests, and capability-only conductor.forget_book.v1 / conductor.unheld_model_assets.v1."""
    vectors = read_conformance('conductor-housekeeping.json')
    capabilities = vectors['capabilities']
    check_capabilities(capabilities, 'conductor-housekeeping')
    operations = {o['operation_id']: o for o in capabilities['operations']}
    for token in vectors['capability_tokens']:
        check(token in operations['conductor.plan']['features'],
              f'housekeeping: {token} advertised on conductor.plan')
        check(token not in operations['conductor.plan_window']['features'],
              f'housekeeping: {token} not advertised on conductor.plan_window')
        check(all(token not in p.get('features', []) for o in capabilities['operations'] for p in o['profiles']),
              f'housekeeping: {token} never becomes a profile feature')
    for case in vectors['negotiation_cases']:
        outcome = ('accept' if case['surface'] != 'required_features' and case['token'] in case['advertised']
                   else 'unsupported')
        check(outcome == case['expected'], 'housekeeping negotiation ' + case['id'])
    call_validator = Draft202012Validator(SCHEMAS['conductor-local-call.schema.json'], registry=REGISTRY)
    response_validator = Draft202012Validator(SCHEMAS['conductor-local-response.schema.json'], registry=REGISTRY)
    for case in vectors['accepted_calls']:
        validate('conductor-local-call.schema.json', case['instance'])
        check(True, 'housekeeping call accepted: ' + case['id'])
    for case in vectors['rejected_calls']:
        check(bool(list(call_validator.iter_errors(case['instance']))),
              'housekeeping call rejected: ' + case['id'])
    for case in vectors['accepted_responses']:
        validate('conductor-local-response.schema.json', case['instance'])
        result = case['instance']['result']
        if case['kind'] == 'forget_book':
            check(result['forgotten'] == (result['rows']['books'] > 0),
                  'housekeeping forget_book forgotten matches rows.books > 0: ' + case['id'])
        else:
            check(result['sha256'] == sorted(set(result['sha256'])),
                  'housekeeping referenced_digests sorted and unique: ' + case['id'])
    for case in vectors['rejected_responses']:
        check(bool(list(response_validator.iter_errors(case['instance']))),
              'housekeeping response rejected: ' + case['id'])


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
    for case in read_conformance('conductor-editing.json')['cases']:
        validate(case['schema'], case['instance'])
        check(True, 'Conductor editing acceptance: ' + case['id'])
    for case in read_conformance('schema-rejections.json')['cases']:
        errors = list(Draft202012Validator(SCHEMAS[case['schema']], registry=REGISTRY).iter_errors(case['instance']))
        check(bool(errors), 'Expected schema rejection: ' + case['id'])
    vectors = read_conformance('canonicalization.json')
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
    for vector in read_conformance('utf8-ranges.json')['vectors']:
        data = vector['text'].encode('utf-8'); span = vector['range']
        check(data.hex() == vector['utf8_hex'], vector['language'] + ' source bytes')
        check(data[span['start']:span['end']].decode('utf-8') == vector['selected'], vector['language'] + ' selected text')
        bad = vector['invalid_range']
        try: data[bad['start']:bad['end']].decode('utf-8')
        except UnicodeDecodeError: check(True, vector['language'] + ' invalid boundary')
        else: raise AssertionError('Expected invalid UTF-8 boundary')
    compat = read_conformance('compatibility.json')
    for case in compat['cases']:
        validate('artifacts/source_snapshot.schema.json', case['value'])
        stored = case['stored_utf8'].encode('utf-8')
        check(digest(stored) == case['sha256'], 'Compatibility opaque-byte preservation')
        check(rfc8785.dumps(case['value']) == stored, 'Compatibility canonical bytes')
    for case in compat['feature_cases']:
        expected = 'accept' if set(case['required_features']) <= set(case['advertised_features']) else 'unsupported'
        check(expected == case['expected'], 'Compatibility required-feature negotiation')
    key_cases = read_conformance('derivation-keys.json')['cases']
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
    check_book_title()
    check_playback_end()
    check_feature_examples()
    check_dereferenced_grants()
    check_language_projection()
    check_capability_profiles()
    check_conductor_editing_capabilities()
    check_character_identity()
    check_slice_reconcile()
    check_book_reconcile()
    check_identity_examples()
    check_books_not_switched()
    check_prefix_work()
    check_operation_catalogue()
    check_conductor_housekeeping()
    check_script_windows(ROOT, validate, check, json_ref, chapter_slice, effective_languages, tag_supported, read_as_by_chapter)
    CHECKED_CONFORMANCE.add('script-windows.json')
    check_utterance_anchor(ROOT, validate, check)
    CHECKED_CONFORMANCE.add('utterance-anchor.json')
    check_pack_options(ROOT, validate, check, SCHEMAS, REGISTRY)
    CHECKED_CONFORMANCE.add('pack-options.json')
    check_telemetry(ROOT, validate, check, SCHEMAS, REGISTRY)
    CHECKED_CONFORMANCE.add('telemetry-records.json')
    check_candidate_gender(ROOT, validate, check)
    CHECKED_CONFORMANCE.add('candidate-gender.json')
    for language in ('en', 'fr'):
        check_fixture(language)
    validate('conformance-cases.schema.json', read_conformance('protocol-cases.json'))
    on_disk = {p.name for p in (ROOT / 'conformance').glob('*.json')}
    unreferenced = sorted(on_disk - CHECKED_CONFORMANCE)
    check(not unreferenced, f'unreferenced conformance files: {unreferenced}')
    check(CHECKED_CONFORMANCE == on_disk, f'conformance coverage matches disk: {sorted(CHECKED_CONFORMANCE ^ on_disk)}')
    print(f'PASS: {len(SCHEMAS)} schemas; {COUNT} specification checks; all examples, rejections, JCS/SHA-256 vectors and EN/FR fixture stores valid.')
    print('Runtime protocol and speech-quality conformance must be verified in each implementation repository.')


if __name__ == '__main__':
    try:
        main()
    except Exception as error:
        print(f'FAIL: {error}', file=sys.stderr)
        sys.exit(1)
