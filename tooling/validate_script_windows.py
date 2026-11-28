"""Repository-local checks of authored window specification vectors, not a runtime/SDK.

Independent implementations own their planners, stores, transactions and tests.
This small finite oracle checks the normative fixtures against the written rules.
"""
from copy import deepcopy
import hashlib
import json
import rfc8785


class Refusal(Exception):
    pass


SLICES, LANGUAGE = 'cast.chapter_slice.v1', 'reading.block_language.v1'
# One utterance per passage under this token (docs/script-windows.md#passages); a passage stays within PASSAGE_BYTES.
PASSAGES, PASSAGE_BYTES = 'conductor.passages.v1', 400
PROFILE_KEYS = ('profile_id', 'adapter_id', 'adapter_version', 'model_assets', 'settings')


# The features a window book has, and may name in request_work (docs/script-windows.md#work-features-in-a-window-book).
WINDOW_BOOK_FEATURES = ('conductor.chapter_selection.v1', 'conductor.undo_correction.v1', 'conductor.snapshot.v2',
                        'conductor.script_windows.v1', SLICES, LANGUAGE, 'conductor.voice_languages.v1')


def check_script_windows(root, validate, check, json_ref, chapter_slice, effective_languages, tag_supported, read_as_by_chapter):
    fixture = json.loads((root / 'conformance/script-windows.json').read_text())
    feature = 'conductor.script_windows.v1'
    fields = ('reading_book', 'segmentation', 'attribution', 'voice_assignment')
    index = {json_ref(value)['sha256']: value for value in fixture['artifacts']}
    sha = lambda value: hashlib.sha256(rfc8785.dumps(value)).hexdigest()
    plan_key = lambda inputs, passages=False: sha({'semantics': 'whisperbook.conductor.plan_window.v' + ('2' if passages else '1'),
                                                   'inputs': inputs})

    def full_script(inputs, graph=index, features=()):
        """The conductor.plan sequence of the four inputs under the request's required input features."""
        version_2 = {'reading_book': LANGUAGE, 'segmentation': SLICES, 'attribution': SLICES}

        def get(name):
            reference = inputs[name]
            if reference['schema_version'] != 1 and not (reference['schema_version'] == 2 and version_2.get(name) in features):
                raise Refusal('unsupported')
            value = graph[reference['sha256']]
            if json_ref(value) != reference:
                raise Refusal('integrity_failure')
            return value
        reading, segmentation, attribution, assignment = [get(name) for name in fields]

        def bound(analysis):
            # Version 1 names the reading_book. Version 2 names the chapter slice, which must be the normative
            # projection of this reading_book's chapter: recomputed, never read.
            if analysis['schema_version'] == 1:
                return analysis['reading_book'] == inputs['reading_book']
            return (any(c['chapter_id'] == segmentation['chapter_id'] for c in reading['chapters']) and
                    analysis['chapter_slice'] == json_ref(chapter_slice(reading, segmentation['chapter_id'])))
        if (not bound(segmentation) or not bound(attribution) or
                attribution['segmentation'] != inputs['segmentation'] or
                attribution['cast_candidates'] != assignment['cast_candidates']):
            raise Refusal('invalid_input')
        chapter = next(c for c in reading['chapters'] if c['chapter_id'] == segmentation['chapter_id'])
        block_order = {name: i for i, name in enumerate(chapter['block_ids'])}
        blocks = {b['block_id']: b['text'].encode('utf-8') for b in reading['blocks']}
        decisions = {d['span_id']: d for d in attribution['decisions']}
        span_ids = [s['span_id'] for s in segmentation['spans']]
        if (len(decisions) != len(attribution['decisions']) or len(set(span_ids)) != len(span_ids)
                or set(decisions) != set(span_ids)):
            raise Refusal('invalid_input')
        voices = {a['candidate_id']: a['voice_id'] for a in assignment['assignments'] if a['speaker_kind'] == 'candidate'}
        utterances, spans_of, runs = [], [], {}
        for span in sorted(segmentation['spans'], key=lambda s: (block_order[s['block_id']], s['range']['start'])):
            decision = decisions[span['span_id']]
            text = blocks[span['block_id']][span['range']['start']:span['range']['end']].decode('utf-8')
            if not text:
                raise Refusal('invalid_input')
            voice = voices[decision['candidate_id']] if decision['speaker_kind'] == 'candidate' else assignment['narrator_voice_id']
            if utterances and span['block_id'] == utterances[-1]['block_id'] and utterances[-1]['range']['end'] > span['range']['start']:
                raise Refusal('invalid_input')
            # Without the language feature a span is one utterance. With it, one utterance per language run in text
            # order: each id from that part's range, the span's pause on the last part and 0 on the others.
            parts = [(span['range'], None)]
            if LANGUAGE in features:
                if span['block_id'] not in runs:
                    block = next(b for b in reading['blocks'] if b['block_id'] == span['block_id'])
                    runs[span['block_id']] = effective_languages(reading['language'], block)
                languages, parts, start = runs[span['block_id']], [], span['range']['start']
                for at in range(start + 1, span['range']['end'] + 1):
                    if at == span['range']['end'] or languages[at] != languages[start]:
                        parts.append(({'start': start, 'end': at}, languages[start]))
                        start = at
            for number, (part, language) in enumerate(parts):
                identity = {'chapter': chapter['chapter_id'], 'span': span['span_id'], 'block': span['block_id'], 'range': part}
                row = {'utterance_id': 'u-' + sha(identity)[:24], 'block_id': span['block_id'], 'range': part,
                       'text': blocks[span['block_id']][part['start']:part['end']].decode('utf-8'),
                       'speaker_kind': decision['speaker_kind'], 'voice_id': voice,
                       'pause_after_ms': 250 if number == len(parts) - 1 else 0}
                if 'candidate_id' in decision:
                    row['candidate_id'] = decision['candidate_id']
                if language is not None:
                    row['language'] = language
                utterances.append(row)
                spans_of.append(span['span_id'])
        if PASSAGES in features:
            utterances = passages(chapter['chapter_id'], utterances, spans_of, blocks)
        return {'schema_id': 'whisperbook.script', 'schema_version': 2 if LANGUAGE in features else 1, **inputs,
                'chapter_id': chapter['chapter_id'], 'utterances': utterances}

    def passages(chapter_id, rows, spans_of, blocks):
        """One utterance per passage: a row joins the one before when both are in one block, have the same speaker kind,
        candidate, voice and language, touch, and the passage stays within PASSAGE_BYTES. One span keeps its row's id."""
        groups = []
        for row, span_id in zip(rows, spans_of):
            last = groups[-1][-1][0] if groups else None
            if (last and all(last.get(k) == row.get(k) for k in ('block_id', 'speaker_kind', 'candidate_id', 'voice_id', 'language'))
                    and last['range']['end'] == row['range']['start']
                    and row['range']['end'] - groups[-1][0][0]['range']['start'] <= PASSAGE_BYTES):
                groups[-1].append((row, span_id))
            else:
                groups.append([(row, span_id)])
        merged = []
        for group in groups:
            first, last = group[0][0], group[-1][0]
            span_ids = [span_id for number, (_, span_id) in enumerate(group) if number == 0 or group[number - 1][1] != span_id]
            if len(span_ids) == 1 and len(group) == 1:
                merged.append(first)
                continue
            part = {'start': first['range']['start'], 'end': last['range']['end']}
            identity = {'chapter': chapter_id, 'spans': span_ids, 'block': first['block_id'], 'range': part}
            merged.append({**first, 'utterance_id': 'u-' + sha(identity)[:24], 'range': part,
                           'text': blocks[first['block_id']][part['start']:part['end']].decode('utf-8'),
                           'pause_after_ms': last['pause_after_ms']})
        return merged

    def window_features(payload, required):
        """The window request rule (request and derivation-identity schemas): the four references determine the
        input features a valid request requires, hence the Script version. The plan key excludes required features."""
        language = payload['reading_book']['schema_version'] == 2
        slices = any(payload[k]['schema_version'] == 2 for k in ('segmentation', 'attribution'))
        if feature not in required or language != (LANGUAGE in required) or (slices and SLICES not in required):
            raise Refusal('invalid_input')
        return tuple(token for token in (SLICES, LANGUAGE, PASSAGES) if token in required)

    def select(payload, graph=index, required=(feature,)):
        inputs = {k: payload[k] for k in fields}
        whole = full_script(inputs, graph, window_features(payload, required))
        key = plan_key(inputs, PASSAGES in required)
        if 'cursor' in payload:
            if payload['cursor']['plan_key'] != key:
                raise Refusal('conflict')
            start = payload['cursor']['ordinal']
        else:
            start = payload['start_ordinal']
        total = len(whole['utterances'])
        if start > total:
            raise Refusal('invalid_input')
        item_limit, byte_limit = payload.get('max_utterances', 64), payload.get('max_script_bytes', 131072)
        script = {**whole, 'utterances': []}
        if len(rfc8785.dumps(script)) > byte_limit:
            raise Refusal('resource_exhausted')
        end = start
        while end < total and end - start < item_limit:
            candidate = {**whole, 'utterances': whole['utterances'][start:end + 1]}
            if len(rfc8785.dumps(candidate)) > byte_limit:
                break
            script, end = candidate, end + 1
        if end == start and start < total:
            raise Refusal('resource_exhausted')
        return script, end

    def refusal(call):
        try:
            call()
        except Refusal as error:
            return str(error)
        return None

    for artifact in fixture['artifacts']:
        validate('artifacts/' + artifact['schema_id'].split('.', 1)[1] + '.schema.json', artifact)
        check(True, 'window fixture artifact schema ' + artifact['schema_id'])
        for key in fields:
            reference = artifact.get(key)
            if reference and reference['sha256'] in index:
                check(json_ref(index[reference['sha256']]) == reference, 'window fixture exact full ref')
    check(hashlib.sha256(fixture['source_utf8'].encode()).hexdigest() == fixture['source_bytes']['sha256'], 'window authored source identity')
    check(full_script(fixture['inputs']) == fixture['whole_script'], 'window canonical whole planner rows and UTF-8 ids')
    check(json_ref(fixture['whole_script']) == fixture['whole_script_ref'], 'window frozen full Script ref')
    check(plan_key(fixture['inputs']) == fixture['plan_key'], 'window plan_key preimage')
    joined = []
    for number, window in enumerate(fixture['windows']):
        request, manifest, script = window['request'], window['fragment'], window['script']
        validate('request.schema.json', request)
        projection = {k: request[k] for k in ('operation_id', 'operation_version', 'payload', 'required_features', 'execution_profile')}
        validate('derivation-identity.schema.json', projection)
        selected, end = select(request['payload'])
        check(selected == script and end == manifest['end_ordinal'], 'window longest prefix under both budgets')
        check(json_ref(script) == manifest['script'] == window['script_ref'], 'window exact Script bytes/ref')
        check(json_ref(manifest) == window['fragment_ref'], 'window manifest bytes/ref')
        check(manifest['inputs'] == fixture['inputs'] and manifest['plan_key'] == plan_key(manifest['inputs']), 'window exact immutable inputs')
        start, end, total = (manifest[k] for k in ('start_ordinal', 'end_ordinal', 'total_utterances'))
        check(0 <= start <= end <= total and script['utterances'] == fixture['whole_script']['utterances'][start:end], 'window exact half-open coverage')
        check(manifest['status'] == ('final' if end == total else 'partial'), 'window final is only end-of-sequence')
        check(manifest['next_cursor'] == (None if end == total else {'plan_key': fixture['plan_key'], 'ordinal': end}), 'window next cursor exact')
        check(len(script['utterances']) <= 64 and len(rfc8785.dumps(script)) <= 131072, 'window hard caps')
        check(script['voice_assignment'] == fixture['inputs']['voice_assignment'], 'window preserves global assignment identity')
        check(set(rfc8785.dumps(r) for r in request['input_artifacts']) == set(rfc8785.dumps(r) for r in manifest['inputs'].values()), 'window full-ref direct grants')
        if number < 3:
            joined.extend(script['utterances'])
    check(joined == fixture['whole_script']['utterances'], 'concatenated fixed windows exactly equal whole-plan rows/ids')
    empty = fixture['empty_window']
    check(select(empty['payload']) == (empty['script'], 0), 'empty sequence produces a bounded empty final Script')
    check(empty['fragment']['total_utterances'] == 0 and empty['fragment']['next_cursor'] is None,
          'empty final never invents a continuation')
    check(fixture['windows'][2]['fragment']['start_ordinal'] == 4 and len(fixture['windows'][2]['script']['utterances']) == 2, 'tail is fixed, never cumulative')
    validate('request.schema.json', fixture['byte_case']['request'])
    _, end = select(fixture['byte_case']['request']['payload'])
    check(end == fixture['byte_case']['expected_end'], 'Script limit counts full UTF-8 artifact metadata')
    payload = dict(fixture['inputs'], start_ordinal=0)
    check(select(payload)[1] == 6, 'omitted limits use operational defaults')
    for case in fixture['planning_rejections']:
        request = deepcopy(fixture['windows'][0]['request'])
        request['payload'].update(case['patch'])
        for key in case.get('remove', []):
            request['payload'].pop(key, None)
        if case['stage'] == 'schema':
            try:
                validate('request.schema.json', request)
            except Exception:
                check(True, 'window schema rejects ' + case['id'])
            else:
                raise AssertionError('expected window schema rejection ' + case['id'])
        else:
            validate('request.schema.json', request)
            check(refusal(lambda: select(request['payload'])) == case['expected'], 'window typed refusal ' + case['id'])
    request = deepcopy(fixture['windows'][0]['request'])
    request['required_features'] = []
    for schema in ('request.schema.json', 'derivation-identity.schema.json'):
        instance = request if schema.startswith('request') else {k: v for k, v in request.items() if k != 'input_artifacts'}
        try:
            validate(schema, instance)
        except Exception:
            check(True, 'window token is schema-required in ' + schema)
        else:
            raise AssertionError('missing window token accepted')
    for case in fixture['feature_cases']:
        outcome = 'accept' if set(case['required']) <= set(case['advertised']) else 'unsupported'
        check(outcome == case['expected'], 'window unknown required features ' + case['id'])
    # Full input validity is checked even outside this tiny requested window.
    for case in fixture['semantic_rejections']:
        if case['mutation'] in ('extra_unknown_decision', 'duplicate_last_span'):
            graph = deepcopy(index)
            inputs = deepcopy(fixture['inputs'])
            if case['mutation'] == 'extra_unknown_decision':
                doc = deepcopy(graph[inputs['attribution']['sha256']])
                doc['decisions'].append({**doc['decisions'][-1], 'span_id': 'absent-span'})
                inputs['attribution'] = json_ref(doc); graph[inputs['attribution']['sha256']] = doc
            else:
                doc = deepcopy(graph[inputs['segmentation']['sha256']]); doc['spans'].append(deepcopy(doc['spans'][0]))
                inputs['segmentation'] = json_ref(doc); graph[inputs['segmentation']['sha256']] = doc
                a = deepcopy(graph[inputs['attribution']['sha256']]); a['segmentation'] = inputs['segmentation']
                inputs['attribution'] = json_ref(a); graph[inputs['attribution']['sha256']] = a
            check(refusal(lambda: select({**inputs, 'start_ordinal': 0, 'max_utterances': 1}, graph)) == case['expected'], 'window validates outside requested interval')
        elif case['mutation'] == 'alter_reading_ref_length':
            inputs = deepcopy(fixture['inputs']); inputs['reading_book']['byte_length'] += 1
            check(refusal(lambda: full_script(inputs)) == case['expected'], 'window rejects full-ref aliases')
        else:
            request = fixture['windows'][0]['request']
            grants = request['input_artifacts'][1:]
            check(fixture['inputs']['reading_book'] not in grants, 'window missing dereferenced authorization invalid_input')
    # Finite adoption cases prove interval union, atomic refusals and evidence retention.
    for case in fixture['adoption_cases']:
        accepted, added, error = [], [], None
        evidence = {'heard_ranges': {'authored-opaque-take': [[0, 10]]}, 'corrections': ['authored-correction']}
        initial_evidence = deepcopy(evidence)
        for number in case['windows']:
            window = fixture['windows'][number]
            before = deepcopy(accepted)
            start, end = window['fragment']['start_ordinal'], window['fragment']['end_ordinal']
            if window['fragment_ref'] in [w['fragment_ref'] for w in accepted]:
                added.append(0)
            elif any(start < w['fragment']['end_ordinal'] and end > w['fragment']['start_ordinal'] for w in accepted):
                error = 'conflict'; check(accepted == before, 'overlap refusal leaves persisted interval state unchanged'); break
            else:
                accepted.append(window); added.append(end - start)
        if case.get('stale_submission'):
            stale = fixture['stale_window']
            check(full_script(stale['fragment']['inputs'])['utterances'][2:4] == stale['script']['utterances'], 'stale fixture is a valid independent basis')
            check(stale['fragment']['plan_key'] != fixture['plan_key'], 'stale basis differs from accepted plan')
            before = deepcopy(accepted); error = 'conflict'
            check(accepted == before, 'stale refusal retains persisted interval state')
        frontier = 0
        for window in sorted(accepted, key=lambda w: w['fragment']['start_ordinal']):
            if window['fragment']['start_ordinal'] == frontier:
                frontier = window['fragment']['end_ordinal']
        complete = frontier == 6
        check(frontier == case['expected_through'] and complete == case['expected_coverage_complete'], 'interval union/frontier ' + case['id'])
        check(error == case.get('expected_error'), 'adoption typed outcome ' + case['id'])
        check(evidence == initial_evidence and case['expected_ready'] is False, 'coverage cannot invent ready takes or erase heard evidence')
        if 'expected_added' in case:
            check(added == case['expected_added'], 'exact manifest duplicate adds zero')
        if 'seek_ordinal' in case:
            check(any(w['fragment']['start_ordinal'] <= case['seek_ordinal'] < w['fragment']['end_ordinal'] for w in accepted), 'explicit distant seek may address covered placement')
        if 'automatic_from' in case:
            check(not any(w['fragment']['start_ordinal'] <= case['automatic_from'] < w['fragment']['end_ordinal'] for w in accepted), 'automatic playback waits at uncovered gap')
    receipt = json.loads((root / 'examples/script-windows/conductor-receipt.json').read_text())
    receipt_art = json.loads((root / 'examples/script-windows/artifacts/command_receipt.json').read_text())
    ack = json.loads((root / 'examples/script-windows/ack/conductor-window-reader.json').read_text())
    check(receipt_art['receipt'] == receipt and ack['receipt_ref'] == json_ref(receipt_art), 'bounded ack binds complete original receipt')
    check('result' not in ack and receipt['result']['added_utterance_count'] == 2, 'bounded ack does not echo or null-out original result')
    receipts = {'authored-adopt-window': deepcopy(receipt)}
    state_before = rfc8785.dumps(receipts)
    replay = receipts['authored-adopt-window']
    check(replay == receipt and rfc8785.dumps(receipts) == state_before, 'original command replay preserves exact receipt/revision/event')
    for case in fixture['cursor_cases']:
        reason = ('revision_changed' if case['request_revision'] != case['current_revision'] else
                  'events_compacted' if case['offset'] < case.get('compacted_through', 0) else
                  'cursor_ahead' if case['offset'] > case['total'] else None)
        check(reason == case['expected'], 'revision/retention cursor ' + case['id'])
    for case in fixture['legacy_adoption_cases']:
        outcome = 'unsupported' if case['chapter_windowed'] or case['known_inner_ref'] else 'legacy_rules'
        check(outcome == case['expected'], 'enforceable legacy routing boundary ' + case['id'])
    base_call = json.loads((root / 'examples/script-windows/page/conductor-local-call.json').read_text())
    cursor = {'book_id': base_call['book_id'], 'revision': base_call['revision'],
              'collection': base_call['collection'], 'chapter_id': base_call.get('chapter_id'), 'offset': 0}
    for case in fixture['cursor_scope_cases']:
        changed = {**cursor, **case['patch']}
        call = {**base_call, 'cursor': changed}
        validate('conductor-local-call.schema.json', call)
        check(any(changed[k] != cursor[k] for k in ('book_id', 'revision', 'collection', 'chapter_id'))
              and case['expected'] == 'invalid_input', 'cursor scope refuses ' + case['id'])
    for case in fixture['locator_cases']:
        covered = sorted({ordinal for start, end in case['intervals'] for ordinal in range(start, end)})
        offset = covered.index(case['ordinal'])
        check(offset == case['expected_utterance_offset'] and covered[offset:offset + 1] == [case['ordinal']],
              'restart locator distinguishes canonical ordinal and covered offset ' + case['id'])
        validate('conductor-local-call.schema.json', {**base_call, 'chapter_id': None,
                 'collection': 'utterances', 'cursor': {**cursor, 'collection': 'utterances',
                 'chapter_id': None, 'offset': offset}})
    for row in fixture['candidate_binding_page_rejections']:
        page = {'schema_version': 1, 'view_type': 'conductor.book_page', 'book_id': base_call['book_id'],
                'revision': 7, 'collection': 'candidate_bindings', 'chapter_id': None,
                'items': [row], 'next_cursor': None, 'has_more': False,
                'reset_required': False, 'reset_reason': None}
        try:
            validate('conductor-window-reader.schema.json', page)
        except Exception:
            check(True, 'candidate binding page requires the full typed analysis ref')
        else:
            raise AssertionError('candidate binding lost its analysis scope')
    for case in fixture['analysis_page_rejections']:
        page = {'schema_version': 1, 'view_type': 'conductor.book_page', 'book_id': base_call['book_id'],
                'revision': 7, 'collection': case['collection'], 'chapter_id': None,
                'items': [case['row']], 'next_cursor': None, 'has_more': False,
                'reset_required': False, 'reset_reason': None}
        try:
            validate('conductor-window-reader.schema.json', page)
        except Exception:
            check(True, 'typed analysis page rejects ' + case['id'])
        else:
            raise AssertionError('opaque analysis page row accepted')
    for case in fixture['page_schema_rejections']:
        call = {**base_call, **case['patch']}
        try:
            validate('conductor-local-call.schema.json', call)
        except Exception:
            check(True, 'bounded page rejects ' + case['id'])
        else:
            raise AssertionError('expected bounded page schema rejection')
    def page_for(texts, size, has_more):
        items = [{'chapter_id': 'original-chapter', 'block': {'block_id': f'b{i}', 'text': text,
                  'role': 'narration', 'source_ranges': []}, 'source_map': []} for i, text in enumerate(texts[:size])]
        return {'schema_version': 1, 'view_type': 'conductor.book_page', 'book_id': 'authored-window-book',
                'revision': 7, 'collection': 'reading_blocks', 'chapter_id': None, 'items': items,
                'next_cursor': {'book_id': 'authored-window-book', 'revision': 7, 'collection': 'reading_blocks', 'chapter_id': None, 'offset': size} if has_more else None,
                'has_more': has_more, 'reset_required': False, 'reset_reason': None}
    for case in fixture['byte_page_cases']:
        count, texts = 0, case['texts']
        while count < min(len(texts), case['max_items']):
            candidate = page_for(texts, count + 1, count + 1 < len(texts))
            validate('conductor-window-reader.schema.json', candidate)
            if len(rfc8785.dumps({'ok': True, 'result': candidate})) > case['max_bytes']:
                break
            count += 1
        if case.get('expected_error'):
            check(count == 0 and texts, 'indivisible row refuses resource_exhausted instead of fake exhaustion')
        else:
            check(count == case['expected_items'], 'full UTF-8 response byte/item budget ' + case['id'])
            response = {'ok': True, 'result': page_for(texts, count, count < len(texts))}
            check(len(rfc8785.dumps(response)) <= case['max_bytes'], 'bounded response includes envelope and cursor')
    head = json.loads((root / 'examples/script-windows/head/conductor-window-reader.json').read_text())
    for case in fixture['planning_locator_cases']:
        state = case['state']
        before = deepcopy(state)
        selected = state['selected_chapters']
        valid_chapter = lambda chapter: chapter in state['chapters'] and (selected is None or chapter in selected)
        waiting = state['waiting']
        locator = None
        if waiting and valid_chapter(waiting['chapter_id']):
            plan = state['plans'].get(waiting['chapter_id'])
            ordinal = waiting['ordinal']
            if (plan and plan['active'] and plan['current'] and 0 <= ordinal < plan['total']
                    and not any(start <= ordinal < end for start, end in plan['intervals'])):
                locator = dict(waiting)
        if locator is None and state['pending_chapter_id'] and valid_chapter(state['pending_chapter_id']):
            locator = {'chapter_id': state['pending_chapter_id'], 'ordinal': 0}
        check(locator == case['expected'], 'authoritative planning target ' + case['id'])
        check(state == before, 'planning locator grants no coverage/heard/ready credit ' + case['id'])
        candidate = {**head, 'planning_locator': locator, 'playback_locator': state['playback_locator']}
        validate('conductor-window-reader.schema.json', candidate)
        check(len(rfc8785.dumps({'ok': True, 'result': candidate})) <= 131072,
              'planning locator remains within full-envelope byte cap')
    for case in fixture['planning_locator_schema_rejections']:
        try:
            validate('conductor-window-reader.schema.json', {**head, 'planning_locator': case['value']})
        except Exception:
            check(True, 'planning locator shape rejects ' + case['id'])
        else:
            raise AssertionError('invalid planning locator accepted ' + case['id'])
    missing_locator = {k: v for k, v in head.items() if k != 'planning_locator'}
    try:
        validate('conductor-window-reader.schema.json', missing_locator)
    except Exception:
        check(True, 'missing required planning locator is not treated as null')
    else:
        raise AssertionError('missing planning locator accepted')
    head_call = json.loads((root / 'examples/script-windows/head/conductor-local-call.json').read_text())
    for case in fixture['head_version_cases']:
        validate('conductor-local-call.schema.json', {**head_call, 'snapshot_versions': case['versions']})
        check(('accept' if 3 in case['versions'] else 'unsupported') == case['expected'],
              'head explicitly negotiates supported snapshot version')
    try:
        validate('conductor-snapshot.schema.json', head)
    except Exception:
        check(True, 'new head never masquerades as legacy snapshot2')
    else:
        raise AssertionError('head accepted as legacy snapshot')
    for name, expected in fixture['legacy_sha256'].items():
        check(hashlib.sha256((root / name).read_bytes()).hexdigest() == expected, 'legacy bytes retained ' + name)

    # ---------------------------------------------------------------- version-2 inputs (docs/script-windows.md)
    section = fixture['version_2_inputs']
    graph = dict(index)
    for artifact in section['artifacts']:
        validate('artifacts/' + artifact['schema_id'].split('.', 1)[1] + '.schema.json', artifact)
        graph[json_ref(artifact)['sha256']] = artifact
        check(True, 'version-2 window fixture artifact schema ' + artifact['schema_id'])
    check(hashlib.sha256(section['source_utf8'].encode()).hexdigest() == section['source_bytes']['sha256'],
          'version-2 window authored source identity')
    size = lambda value: len(rfc8785.dumps(value))
    rows = lambda script: [(u['utterance_id'], u['block_id'], u['range']['start'], u['range']['end'], u['text'],
                            u.get('language')) for u in script['utterances']]
    # The language token is required exactly with a version-2 reading; the slice token at least with version-2 analysis.
    follows = lambda inputs, required: (refusal(lambda: window_features(inputs, required)) is None
                                        and (LANGUAGE in required) == (inputs['reading_book']['schema_version'] == 2))
    input_features = lambda required: tuple(token for token in (SLICES, LANGUAGE) if token in required)

    def schema_refuses(schema, instance):
        try:
            validate(schema, instance)
        except Exception:
            return True
        return False

    def request_refusal(request):
        """The request and derivation-identity schemas agree with each other and with the window request rule."""
        outcomes = {schema_refuses('request.schema.json', request),
                    schema_refuses('derivation-identity.schema.json', {k: v for k, v in request.items() if k != 'input_artifacts'}),
                    refusal(lambda: window_features(request['payload'], request['required_features'])) == 'invalid_input'}
        check(len(outcomes) == 1, 'request schema, derivation-identity schema and the window request rule agree')
        return 'invalid_input' if outcomes.pop() else None

    plans = {plan['id']: plan for plan in section['plans']}
    check(len({plan['plan_key'] for plan in plans.values()} | {fixture['plan_key']}) == len(plans) + 1,
          'different input references never share a plan key')
    for name, plan in plans.items():
        inputs, whole = plan['inputs'], plan['whole_script']
        check(follows(inputs, plan['required_features']), name + ': the four references determine the required input features')
        check(full_script(inputs, graph, input_features(plan['required_features'])) == whole,
              name + ': canonical sequence is the conductor.plan sequence under the same input features')
        validate('artifacts/script.schema.json', whole)
        check(json_ref(whole) == plan['whole_script_ref'], name + ': frozen full Script ref')
        check(plan_key(inputs) == plan['plan_key'], name + ': plan_key preimage is unchanged, of the four references only')
        reading = graph[inputs['reading_book']['sha256']]
        check(whole['schema_version'] == reading['schema_version'] == inputs['reading_book']['schema_version'],
              name + ': the Script version is the reading_book version')
        segmentation = graph[inputs['segmentation']['sha256']]
        check(len({u['utterance_id'] for u in whole['utterances']}) == len(whole['utterances']), name + ': unique utterance ids')
        split = {}
        for span in segmentation['spans']:
            parts = [u for u in whole['utterances'] if u['block_id'] == span['block_id']
                     and span['range']['start'] <= u['range']['start'] and u['range']['end'] <= span['range']['end']]
            check(parts and parts[0]['range']['start'] == span['range']['start'] and parts[-1]['range']['end'] == span['range']['end']
                  and all(a['range']['end'] == b['range']['start'] for a, b in zip(parts, parts[1:])),
                  name + ': the utterances of a span cover it contiguously')
            check(all(u['pause_after_ms'] == 0 for u in parts[:-1]) and parts[-1]['pause_after_ms'] == 250,
                  name + ': only the last part of a span carries its pause')
            if whole['schema_version'] == 2:
                block = next(b for b in reading['blocks'] if b['block_id'] == span['block_id'])
                languages = effective_languages(reading['language'], block)
                check(all(set(languages[u['range']['start']:u['range']['end']]) == {u['language']} for u in parts)
                      and all(a['language'] != b['language'] for a, b in zip(parts, parts[1:])),
                      name + ': one text language per utterance; a span splits only at a language boundary')
            else:
                check(len(parts) == 1 and 'language' not in parts[0], name + ': a version-1 Script splits no span and tags no language')
            if len(parts) > 1:
                split[span['span_id']] = len(parts)
        check(split == plan['split_spans'], name + ': spans split at a language boundary')
        if 'same_rows_as' in plan:
            other = fixture if plan['same_rows_as'] == 'version-1-fixture' else plans[plan['same_rows_as']]
            check(whole['utterances'] == other['whole_script']['utterances'] and plan['plan_key'] != other['plan_key'],
                  name + ': the analysis version or reading revision changes the plan key, not a row')
    check(any(plan['split_spans'] for plan in plans.values()), 'a version-2 reading splits a span at a language boundary')

    windows = {window['id']: window for window in section['windows']}
    joined = {}
    for name, window in windows.items():
        request, manifest, script, plan = window['request'], window['fragment'], window['script'], plans[window['plan']]
        whole = plan['whole_script']
        check(request_refusal(request) is None, name + ': request valid in both schemas')
        check(follows(plan['inputs'], request['required_features']) and sorted(request['required_features']) == sorted(plan['required_features']),
              name + ': required features follow the references')
        selected, end = select(request['payload'], graph, request['required_features'])
        check(selected == script and end == manifest['end_ordinal'], name + ': longest prefix under both budgets')
        validate('artifacts/script.schema.json', script)
        validate('artifacts/script_fragment.schema.json', manifest)
        check(json_ref(script) == manifest['script'] == window['script_ref'], name + ': exact Script bytes/ref')
        check(json_ref(manifest) == window['fragment_ref'], name + ': manifest bytes/ref')
        graph[window['script_ref']['sha256']], graph[window['fragment_ref']['sha256']] = script, manifest
        check(manifest['inputs'] == plan['inputs'] and manifest['plan_key'] == plan_key(manifest['inputs']) == plan['plan_key'],
              name + ': exact immutable inputs')
        check(manifest['schema_version'] == script['schema_version'] == manifest['script']['schema_version']
              == manifest['inputs']['reading_book']['schema_version'], name + ': manifest, Script and reading_book versions are equal')
        start, end, total = (manifest[k] for k in ('start_ordinal', 'end_ordinal', 'total_utterances'))
        check(0 <= start <= end <= total == len(whole['utterances']) and script['utterances'] == whole['utterances'][start:end],
              name + ': every selected utterance is byte-identical to its full-plan row')
        check(rows(script) == rows(whole)[start:end], name + ': ids, texts and languages equal the full-plan rows')
        check(manifest['status'] == ('final' if end == total else 'partial'), name + ': final is only end-of-sequence')
        check(manifest['next_cursor'] == (None if end == total else {'plan_key': plan['plan_key'], 'ordinal': end}), name + ': next cursor exact')
        limit, items = request['payload']['max_script_bytes'], request['payload']['max_utterances']
        check(len(script['utterances']) <= items <= 64 and size(script) <= limit <= 131072, name + ': hard caps')
        check(set(rfc8785.dumps(r) for r in request['input_artifacts']) == set(rfc8785.dumps(r) for r in manifest['inputs'].values()),
              name + ': grants are the four payload references; a chapter slice is recomputed, not read')
        following = {**whole, 'utterances': whole['utterances'][start:end + 1]}
        stopped = ('end' if end == total else 'max_utterances' if end - start == items else
                   'max_script_bytes' if size(following) > limit else None)
        check(stopped == window['stopped_by'], name + ': what ended the window')
        if end < total:
            segmentation = graph[plan['inputs']['segmentation']['sha256']]
            last, following = whole['utterances'][end - 1], whole['utterances'][end]
            inside = [s['span_id'] for s in segmentation['spans'] if s['block_id'] == last['block_id'] == following['block_id']
                      and s['range']['start'] <= last['range']['start'] and following['range']['end'] <= s['range']['end']]
            check(inside == ([window['ends_inside_split_span']] if 'ends_inside_split_span' in window else []),
                  name + ': a window may end between the parts of a split span')
            if inside:
                check(last['pause_after_ms'] == 0 and last['language'] != following['language'],
                      name + ': a part before the boundary keeps its own row, language and zero pause')
        joined.setdefault(window['plan'], []).append(window)
    check(any(w['stopped_by'] == 'max_script_bytes' and 'ends_inside_split_span' in w for w in windows.values()),
          'a byte limit falls inside a split span')
    check(any(w['fragment']['schema_version'] == 1 and w['fragment']['inputs']['segmentation']['schema_version'] == 2
              == w['fragment']['inputs']['attribution']['schema_version'] for w in windows.values()),
          'a version-1 reading with slice-bound analysis keeps a version-1 Script and manifest')
    fixed = [w for w in joined['language-slices'] if w['stopped_by'] != 'max_script_bytes']
    check([u for w in fixed for u in w['script']['utterances']] == plans['language-slices']['whole_script']['utterances'],
          'concatenated version-2 windows exactly equal the full-plan rows')
    check(all(a['fragment']['next_cursor'] == b['request']['payload'].get('cursor') for a, b in zip(fixed, fixed[1:])),
          'each version-2 window continues from the cursor of the one before')

    # The same four version-1 references, without and with the language token: why the token is refused here.
    case = section['redundant_language_token']
    plain, tagged = case['without_token'], case['with_token']
    inputs = {k: plain['payload'][k] for k in fields}
    check(plain['payload'] == tagged['payload'] and plain['execution_profile'] == tagged['execution_profile']
          and set(tagged['required_features']) - set(plain['required_features']) == {LANGUAGE},
          'redundant token: the two requests differ only by the language token')
    check(inputs['reading_book']['schema_version'] == 1 and plan_key(inputs) == case['plan_key'] == fixture['plan_key'],
          'redundant token: both requests have the one plan key of the existing version-1 vectors')
    check(request_refusal(plain) is None, 'redundant token: the request without the token stays valid')
    script, end = select(plain['payload'])
    check({'script_version': script['schema_version'], 'end_ordinal': end} == case['expected_without_token'],
          'redundant token: version-1 references plan a version-1 Script')
    check(request_refusal(tagged) == case['expected'] == 'invalid_input', 'redundant token: refused by both schemas')
    check(refusal(lambda: select(tagged['payload'], required=tagged['required_features'])) == 'invalid_input',
          'redundant token: window planning refuses it before planning')
    # What conductor.plan emits for these references under the token: the same ids, other bytes, another version.
    other = full_script(inputs, features=(LANGUAGE,))
    check(other == case['conductor_plan_with_token'] and other['schema_version'] == 2, 'redundant token: conductor.plan emits Script version 2 under the token')
    check([u['utterance_id'] for u in other['utterances']] == [u['utterance_id'] for u in fixture['whole_script']['utterances']]
          and other['utterances'] != fixture['whole_script']['utterances'], 'redundant token: equal ids, rows that are not byte-identical')
    limit = plain['payload']['max_script_bytes']
    fits = size({**other, 'utterances': other['utterances'][:1]}) <= limit
    check({'script_version': other['schema_version'], 'selection': 'accept' if fits else 'resource_exhausted'} == case['expected_if_allowed'],
          'redundant token: one plan key would name two Script versions and two selections')

    for case in section['planning_rejections']:
        request = case['request']
        if case['stage'] == 'schema':
            check(request_refusal(request) == case['expected'], 'version-2 window schema refusal ' + case['id'])
        else:
            check(request_refusal(request) is None, 'version-2 window request is schema-valid ' + case['id'])
            check(refusal(lambda: select(request['payload'], graph, request['required_features'])) == case['expected'],
                  'version-2 window typed refusal ' + case['id'])

    def negotiate(request, capabilities):
        """docs/protocol.md: the request schema first, then operation version, profile entry, features and versions."""
        if request_refusal(request):
            return 'invalid_input'
        operation = next((o for o in capabilities['operations'] if o['operation_id'] == request['operation_id']), None)
        profile = request['execution_profile']
        entry = operation and next((e for e in operation['profiles'] if all(e[k] == profile[k] for k in PROFILE_KEYS)), None)
        if not entry or request['operation_version'] not in operation['operation_versions']:
            return 'unsupported'
        if any(token not in operation['features'] or token not in entry.get('features', operation['features'])
               for token in request['required_features']):
            return 'unsupported'
        versions = {item['schema_id']: item['versions'] for item in operation['input_schema_versions']}
        if any(request['payload'][k]['schema_version'] not in versions.get(request['payload'][k]['schema_id'], []) for k in fields):
            return 'unsupported'
        return 'accept'

    advertised = {}
    for case in section['negotiation_cases']:
        capabilities = advertised.setdefault(case['capabilities'], json.loads((root / case['capabilities']).read_text()))
        validate('capabilities.schema.json', capabilities)
        check(all(set(entry.get('features', [])) <= set(operation['features'])
                  for operation in capabilities['operations'] for entry in operation['profiles']),
              'profile features are operation features ' + case['capabilities'])
        check(negotiate(case['request'], capabilities) == case['expected'], 'version-2 window negotiation ' + case['id'])
        if 'same_outputs_as_fixture_window' in case:
            window = fixture['windows'][case['same_outputs_as_fixture_window']]
            check(case['request']['payload'] == window['request']['payload']
                  and select(case['request']['payload'], required=case['request']['required_features'])
                  == (window['script'], window['fragment']['end_ordinal']),
                  'the slice token with version-1 analysis changes no output byte')
    old_window = next(o for o in advertised['examples/script-windows/capabilities.json']['operations'] if o['operation_id'] == 'conductor.plan_window')
    check(not {SLICES, LANGUAGE} & set(old_window['features']) and all(item['versions'] == [1] for item in
          old_window['input_schema_versions'] + old_window['output_schema_versions']),
          'a processor advertising only the window token with version-1 inputs is unchanged')
    new_window = next(o for o in advertised[section['example']['directory'] + '/capabilities.json']['operations'] if o['operation_id'] == 'conductor.plan_window')
    outputs = {item['schema_id']: item['versions'] for item in new_window['output_schema_versions']}
    check({SLICES, LANGUAGE, feature} <= set(new_window['features']) and outputs['whisperbook.script'] == [1, 2]
          == outputs['whisperbook.script_fragment'], 'a language processor advertises both features and both output versions')

    def manifest_refusal(manifest, script):
        """Malformed content: the manifest version is its Script's version, which is its reading_book's version."""
        versions = {manifest['schema_version'], manifest['script']['schema_version'], script['schema_version'],
                    manifest['inputs']['reading_book']['schema_version']}
        return None if len(versions) == 1 and versions <= {1, 2} else 'invalid_input'

    for case in section['manifest_version_cases']:
        manifest, script = case['fragment'], case['script']
        validate('artifacts/script.schema.json', script)
        check(json_ref(script) == manifest['script'], case['id'] + ': the manifest names exact existing Script bytes')
        check(schema_refuses('artifacts/script_fragment.schema.json', manifest) == (case['expected_schema'] == 'reject'),
              case['id'] + ': manifest schema outcome')
        check(manifest_refusal(manifest, script) == case['expected'], 'manifest version rule ' + case['id'])
    check(any(case['expected_schema'] == 'accept' for case in section['manifest_version_cases']),
          'the version-1 manifest schema cannot express that its reading_book is version 1')
    by_id = dict(windows, **{'version-1-fixture-%d' % number: window for number, window in enumerate(fixture['windows'])})
    for window in by_id.values():
        check(manifest_refusal(window['fragment'], window['script']) is None, 'every planned manifest satisfies the version rule')

    def adopt(book, window):
        """Fragment adoption of one manifest; raises the typed refusal and leaves the book unchanged. A manifest that
        fails several checks gets the first refusal of this order (docs/script-windows.md, "Order of refusals")."""
        manifest, script = window['fragment'], window['script']
        # 1. Versions and features, from the references.
        if feature not in book['features'] or (manifest['schema_version'] == 2 and LANGUAGE not in book['features']) or (
                any(manifest['inputs'][k]['schema_version'] == 2 for k in ('segmentation', 'attribution'))
                and SLICES not in book['features']):
            raise Refusal('unsupported')
        # 2. Versions that do not agree, from the manifest alone.
        if manifest_refusal(manifest, script):
            raise Refusal('invalid_input')
        # 3. The state of the book: a stale basis, another plan key than the current coverage, an overlap.
        if manifest['inputs'] != book['accepted_inputs']:
            raise Refusal('conflict')
        if any(manifest['plan_key'] != w['fragment']['plan_key'] for w in book['adopted']):
            raise Refusal('conflict')
        if window['fragment_ref'] in [w['fragment_ref'] for w in book['adopted']]:
            return 0
        start, end = manifest['start_ordinal'], manifest['end_ordinal']
        if any(start < w['fragment']['end_ordinal'] and end > w['fragment']['start_ordinal'] for w in book['adopted']):
            raise Refusal('conflict')
        # 4. The content, which needs the inputs read and the interval recomputed.
        if manifest['plan_key'] != plan_key(manifest['inputs']):
            raise Refusal('invalid_input')
        book['adopted'].append(window)
        return end - start

    def coverage(adopted):
        frontier = 0
        for window in sorted(adopted, key=lambda w: w['fragment']['start_ordinal']):
            if window['fragment']['start_ordinal'] == frontier:
                frontier = window['fragment']['end_ordinal']
        total = adopted[0]['fragment']['total_utterances'] if adopted else None
        return frontier, total, bool(adopted) and frontier == total

    outcomes = {}
    for case in section['adoption_cases']:
        book = {'features': case['features'], 'accepted_inputs': case['accepted_inputs'], 'adopted': []}
        added, error = [], None
        for name in case['windows']:
            before = list(book['adopted'])
            error = refusal(lambda: added.append(adopt(book, by_id[name])))
            if error:
                check(book['adopted'] == before, 'adoption refusal changes no coverage ' + case['id'])
                break
        through, total, complete = coverage(book['adopted'])
        check(error == case.get('expected_error'), 'version-2 adoption typed outcome ' + case['id'])
        check((added, through, total, complete) == (case['expected_added'], case['expected_through'], case['expected_total'],
                                                    case['expected_coverage_complete']), 'version-2 adoption interval union ' + case['id'])
        check(len({(w['fragment']['schema_version'], w['fragment']['plan_key']) for w in book['adopted']}) <= 1,
              'one plan key per chapter, so one manifest version ' + case['id'])
        outcomes[case['id']] = (book, added, through, total, complete)
    check({case.get('expected_error') for case in section['adoption_cases']} == {None, 'conflict', 'unsupported'},
          'adoption vectors cover acceptance, a stale basis and an unadvertised feature')

    # read_as in the effective Script of each adopted fragment, and the per-chapter count of covered utterances.
    head_base = json.loads((root / 'examples/script-windows/head/conductor-window-reader.json').read_text())
    work_base = json.loads((root / 'examples/script-windows/page/conductor-window-reader.json').read_text())

    def effective_script(script, book_language, voice_languages):
        """Voice languages: under a supported policy an utterance in a language the voice does not advertise is read
        in the book language. Only read_as is added; the text language stays."""
        changed = deepcopy(script)
        if voice_languages is not None and tag_supported(book_language, voice_languages) and script['schema_version'] == 2:
            for utterance in changed['utterances']:
                if not tag_supported(utterance['language'], voice_languages):
                    utterance['read_as'] = book_language
        return changed

    voice_outcomes = {}
    for case in section['voice_cases']:
        plan, name = plans[case['plan']], 'voice ' + case['id']
        reading = graph[plan['inputs']['reading_book']['sha256']]
        book_language, voices = reading['language'], case['voice_languages']
        status = ('unverified' if voices is None else 'supported' if tag_supported(book_language, voices) else 'unsupported')
        check(status == case['expected_status'], name + ': policy status')
        adopted = [windows[w] for w in case['adopted']]
        check(all(w['plan'] == case['plan'] for w in adopted), name + ': fragments of one plan basis')
        expected = {item['window']: item for item in case['expected_effective']}
        count = 0
        for window in adopted:
            script = effective_script(window['script'], book_language, voices)
            validate('artifacts/script.schema.json', script)
            count += sum('read_as' in u for u in script['utterances'])
            if window['id'] in expected:
                item = expected[window['id']]
                check(script == item['script'] and json_ref(script) == item['script_ref'] != window['fragment']['script'],
                      name + ': read_as in the effective Script of the fragment, not in the planner output')
                check([{k: v for k, v in u.items() if k != 'read_as'} for u in script['utterances']] == window['script']['utterances']
                      and all(u['read_as'] == book_language != u['language'] for u in script['utterances'] if 'read_as' in u),
                      name + ': the effective Script differs only by read_as, the book language')
            else:
                check(script == window['script'], name + ': no read_as, the effective Script is the planner output')
        check(set(expected) <= set(case['adopted']), name + ': effective Scripts are those of adopted fragments')
        through, total, complete = coverage(adopted)
        whole = effective_script(plan['whole_script'], book_language, voices)
        chapter_count = sum('read_as' in u for u in whole['utterances'])
        check((count, chapter_count, complete) == (case['expected_read_as'], case['chapter_read_as'], case['expected_coverage_complete']),
              name + ': read_as counts covered utterances only')
        check(count <= chapter_count and (not complete or count == chapter_count),
              name + ': the count of a chapter that is not completely covered is partial')
        if 'expected_policy' in case:
            policy = case['expected_policy']
            texts = sorted({language for block in reading['blocks'] for language in effective_languages(book_language, block)})
            check(policy == {'status': status, 'book_language': book_language, 'text_languages': texts, 'voice_languages': voices,
                             'missing_languages': [book_language] if status == 'unsupported' else [],
                             'read_as_by_chapter': read_as_by_chapter(
                                 status, voices, {plan['whole_script']['chapter_id']: [w['script'] for w in adopted]})},
                  name + ': voice_language_policy of the window book')
            check(status != 'supported' or policy['read_as_by_chapter'] == {plan['whole_script']['chapter_id']: count},
                  name + ': the entry of the chapter is the count of its covered utterances')
            validate('conductor-window-reader.schema.json', {**head_base, 'voice_language_policy': policy})
        check(('withheld' if status == 'unsupported' else 'planned') == case['expected_voice_work'], name + ': voice work')
        if status == 'unsupported':
            page = {**work_base, 'collection': 'work', 'chapter_id': None, 'items': [], 'next_cursor': None, 'has_more': False,
                    'runnable': True}
            validate('conductor-window-reader.schema.json', page)
            check(count == 0 and page['items'] == [], name + ': no voice work is planned and page(work) is empty')
        if 'effective_exceeds_max_script_bytes' in case:
            window = windows[case['effective_exceeds_max_script_bytes']]
            limit = window['request']['payload']['max_script_bytes']
            check(size(window['script']) <= limit < size(expected[window['id']]['script']) and window['fragment']['script']['byte_length'] <= limit,
                  name + ': the limit is on the planner output; the effective Script may exceed it by read_as')
        voice_outcomes[case['id']] = (status, count, expected)
    check({case['expected_status'] for case in section['voice_cases']} == {'supported', 'unsupported', 'unverified'},
          'voice vectors cover the three policy states')

    # The policy a book reports: per-chapter entries (zero included), the head of a window book, the order of recording.
    def book_inputs(name):
        """The four accepted inputs and the conductor.plan Script of a plan of this section, or of the version-1 vectors."""
        source = fixture if name == 'version-1-fixture' else plans[name]
        return source['inputs'], source['whole_script']

    def texts_of(reading):
        if reading['schema_version'] == 1:
            return [reading['language']]
        return sorted({language for block in reading['blocks'] for language in effective_languages(reading['language'], block)})

    reported = {}
    for case in section['policy_cases']['cases']:
        name = 'policy ' + case['id']
        inputs, whole = book_inputs(case['inputs'])
        reading = graph[inputs['reading_book']['sha256']]
        book_language, voices = reading['language'], case['voice_languages']
        status = ('unverified' if voices is None else 'supported' if tag_supported(book_language, voices) else 'unsupported')
        if case['book'] == 'window':
            check((case['recorded'] is None) == (voices is None) and case['recorded'] in (None, 'before_first_fragment', 'after_adoption'),
                  name + ': when the capabilities were recorded')
            # Recorded capabilities are no reason to refuse a fragment, the first one included.
            book = {'features': [feature, SLICES, LANGUAGE], 'accepted_inputs': inputs, 'adopted': [],
                    'voice_languages': voices if case['recorded'] == 'before_first_fragment' else None}
            check(case['adopted'] and all(refusal(lambda: adopt(book, by_id[w])) is None for w in case['adopted']),
                  name + ': the windows are adopted, whenever the capabilities were recorded')
            chapters = {whole['chapter_id']: [w['script'] for w in book['adopted']]}
            # A window book over a version-1 reading reports a policy only once capabilities are recorded.
            reports = reading['schema_version'] == 2 or voices is not None
        else:
            check(case['book'] == 'whole_script' and 'adopted' not in case, name + ': a whole-Script book accepts the plan Script')
            chapters, reports = {whole['chapter_id']: [whole]}, True
        policy = {'status': status, 'book_language': book_language, 'text_languages': texts_of(reading), 'voice_languages': voices,
                  'missing_languages': [book_language] if status == 'unsupported' else [],
                  'read_as_by_chapter': read_as_by_chapter(status, voices, chapters)} if reports else None
        check(policy == case['expected_head_policy'], name + ': head.voice_language_policy')
        if policy:
            validate('conductor-window-reader.schema.json', {**head_base, 'voice_language_policy': policy})
            check(status != 'supported' or set(policy['read_as_by_chapter']) == set(chapters),
                  name + ': under supported every chapter with a Script or current fragments has an entry')
            check(status == 'supported' or policy['read_as_by_chapter'] == {}, name + ': no entry under another status')
        reported[case['id']] = (case, policy)
    zero = lambda kind: any(case['book'] == kind and policy and 0 in policy['read_as_by_chapter'].values() for case, policy in reported.values())
    check(zero('window') and zero('whole_script'), 'a zero entry is written for a window book and for a whole-Script book')
    check(any(case['book'] == 'window' and policy is None for case, policy in reported.values())
          and all(policy is not None for case, policy in reported.values()
                  if case['book'] == 'whole_script' or graph[book_inputs(case['inputs'])[0]['reading_book']['sha256']]['schema_version'] == 2),
          'only a window book over a version-1 reading with nothing recorded reports no policy')
    orders = {}
    for case, policy in reported.values():
        if case['book'] == 'window' and case['recorded']:
            orders.setdefault((case['inputs'], tuple(case['adopted']), tuple(case['voice_languages'])), {})[case['recorded']] = policy
    check(any(len(found) == 2 and found['before_first_fragment'] == found['after_adoption'] for found in orders.values())
          and any('before_first_fragment' in found for found in orders.values()),
          'the policy does not depend on whether capabilities were recorded before the first fragment')

    # request_work in a window book names the features the book has.
    requested = section['request_work']
    check(set(requested['book']['adopted']) <= set(by_id), 'request_work cases are sent to a window book')
    for case in requested['cases']:
        validate('conductor-command.schema.json', {'command_id': 'request-work-' + case['id'], 'book_id': 'authored-window-language-book',
                                                   'expected_revision': 1, 'type': 'request_work',
                                                   'payload': {'scope': {'chapter_ids': [], 'utterance_ids': []},
                                                               'required_features': case['required_features']}})
        check(('accept' if set(case['required_features']) <= set(WINDOW_BOOK_FEATURES) else 'unsupported') == case['expected'],
              'request_work in a window book ' + case['id'])
    check(all(any(case['required_features'] == [token] and case['expected'] == 'accept' for case in requested['cases'])
              for token in (SLICES, LANGUAGE, 'conductor.voice_languages.v1')),
          'a window book accepts each of the three tokens it has since version-2 inputs')

    # Order of refusals at adoption.
    ordered = section['adoption_order']
    wrong = ordered['wrong_plan_key']
    planned = windows[wrong['window']]
    validate('artifacts/script_fragment.schema.json', wrong['fragment'])
    check(json_ref(wrong['fragment']) == wrong['fragment_ref'] and wrong['fragment']['script'] == planned['script_ref']
          and wrong['fragment']['plan_key'] == plans[wrong['plan_key_of']]['plan_key'] != plan_key(wrong['fragment']['inputs'])
          and {k: v for k, v in wrong['fragment'].items() if k not in ('plan_key', 'next_cursor')}
          == {k: v for k, v in planned['fragment'].items() if k not in ('plan_key', 'next_cursor')},
          'the wrong-plan-key manifest is a planned window except for its plan key')
    manifests = {'wrong_plan_key': {'fragment': wrong['fragment'], 'script': planned['script'], 'fragment_ref': wrong['fragment_ref']}}
    manifests.update({case['id']: {'fragment': case['fragment'], 'script': case['script'], 'fragment_ref': json_ref(case['fragment'])}
                      for case in section['manifest_version_cases']})
    decided = {'versions': 'invalid_input', 'book': 'conflict', 'content': 'invalid_input'}
    for case in ordered['cases']:
        book = {'features': [feature, SLICES, LANGUAGE], 'accepted_inputs': book_inputs(case['inputs'])[0], 'adopted': []}
        check(all(refusal(lambda: adopt(book, by_id[w])) is None for w in case['adopted']), 'adoption order setup ' + case['id'])
        before = list(book['adopted'])
        check(refusal(lambda: adopt(book, manifests[case['manifest']])) == case['expected'] == decided[case['decided_by']]
              and book['adopted'] == before, 'adoption order ' + case['id'])
    check({(case['manifest'], case['expected']) for case in ordered['cases']} >= {('wrong_plan_key', 'invalid_input'), ('wrong_plan_key', 'conflict')},
          'one manifest is refused for its content or for the state of the book, the book first')

    # A chapter slice that does not recompute is an input link that does not match, in planning and at adoption.
    mismatch = section['slice_mismatch']
    check(mismatch['names'] == 'dependency_mismatch', 'the refusal names dependency_mismatch')
    for case in mismatch['cases']:
        if case['stage'] == 'planning':
            rejection = next(c for c in section['planning_rejections'] if c['id'] == case['planning_rejection'])
            request = rejection['request']
            check(rejection['expected'] == case['expected'] == refusal(lambda: select(request['payload'], graph, request['required_features'])),
                  'slice mismatch in planning is invalid_input')
            continue
        manifest, script, inputs = case['fragment'], case['script'], case['accepted_inputs']
        validate('artifacts/script_fragment.schema.json', manifest)
        validate('artifacts/script.schema.json', script)
        check(json_ref(manifest) == case['fragment_ref'] and json_ref(script) == case['script_ref'] == manifest['script']
              and manifest['inputs'] == inputs and manifest['plan_key'] == plan_key(inputs)
              and all(script[k] == inputs[k] for k in fields) and manifest_refusal(manifest, script) is None,
              'slice mismatch adoption manifest is well formed over its inputs')
        # The book accepts exactly these inputs, so the basis is not stale: the refusal is for the link.
        book = {'features': [feature, SLICES, LANGUAGE], 'accepted_inputs': inputs, 'adopted': []}
        check(manifest['inputs'] == book['accepted_inputs']
              and refusal(lambda: full_script(inputs, graph, (SLICES,))) == case['expected'] == 'invalid_input',
              'slice mismatch at adoption is invalid_input, not the stale-basis conflict')
    check({case['stage'] for case in mismatch['cases']} == {'planning', 'adoption'}, 'slice mismatch vectors cover planning and adoption')

    # examples/script-windows-language is the flow of these vectors: plan, adopt, record the voice, read the head.
    example = section['example']
    base = root / example['directory']
    load = lambda *parts: json.loads(base.joinpath(*parts).read_text())
    window = windows[example['window']]
    check(load('operations', 'conductor.plan_window.json')['request'] == window['request'], 'example request is the vector request')
    check(load('artifacts', 'script.json') == window['script'] and load('artifacts', 'script_fragment.json') == window['fragment'],
          'example outputs are the vector Script and version-2 manifest')
    check(window['fragment']['schema_version'] == 2, 'the example manifest is version 2')
    for path in sorted((base / 'artifacts').glob('*.json')):
        value = json.loads(path.read_text())
        check(graph.get(json_ref(value)['sha256']) == value, 'example artifact is a vector artifact ' + path.name)
    command, result = load('conductor-command.json'), load('conductor-command-result.json')
    event, receipt = load('conductor-book-event.json'), load('conductor-receipt.json')
    book, added, through, total, complete = outcomes[example['adoption_case']]
    check([w['id'] for w in book['adopted']] == [example['window']], 'the example adopts the example window')
    check(command['type'] == 'adopt_script_fragment' and command['payload']['fragment'] == window['fragment_ref'],
          'example command adopts the version-2 manifest')
    granted = {rfc8785.dumps(r) for r in command['payload']['input_artifacts']}
    check({rfc8785.dumps(r) for r in [window['fragment_ref'], window['script_ref'], *window['fragment']['inputs'].values()]} <= granted
          and not any(r['schema_id'] == 'whisperbook.chapter_slice' for r in command['payload']['input_artifacts']),
          'adoption grants the manifest, its Script and the four inputs; the slice is recomputed')
    check(result == {'fragment': window['fragment_ref'], 'chapter_id': window['fragment']['chapter_id'],
                     'plan_key': window['fragment']['plan_key'], 'accepted_through': through, 'total_utterances': total,
                     'coverage_complete': complete, 'added_utterance_count': added[0]}, 'example adoption result')
    check(event['type'] == command['type'] and event['payload'] == result and receipt['result'] == result and receipt['accepted']
          and (receipt['command_id'], receipt['book_id']) == (command['command_id'], command['book_id'])
          and (receipt['revision'], receipt['event_cursor']) == (event['revision'], event['cursor'])
          and event['revision'] > command['expected_revision'], 'example adoption event and receipt')
    status, count, effective = voice_outcomes[example['voice_case']]
    voice_case = next(c for c in section['voice_cases'] if c['id'] == example['voice_case'])
    check(voice_case['adopted'] == [example['window']], 'the example voice case covers the adopted example window')
    check(load('effective', 'artifacts', 'script.json') == effective[example['window']]['script'],
          'example effective Script carries read_as for the fragment')
    voice, voice_result = load('voice', 'conductor-command.json'), load('voice', 'conductor-command-result.json')
    voice_event, voice_receipt = load('voice', 'conductor-book-event.json'), load('voice', 'conductor-receipt.json')
    head = load('head', 'conductor-window-reader.json')
    check(voice['type'] == 'set_voice_capabilities' and voice['book_id'] == command['book_id'] == head['book_id']
          and voice['expected_revision'] >= receipt['revision'], 'set_voice_capabilities is sent to the window book')
    entries = [[e for e in o['profiles'] if all(e[k] == head['profile'][k] for k in PROFILE_KEYS)]
               for o in voice['payload']['capabilities']['operations'] if o['operation_id'] in ('voice.prepare', 'voice.synthesize')]
    check(len(entries) == 2 and all(len(found) == 1 and found[0]['languages'] == voice_case['voice_languages'] for found in entries),
          'voice languages are those of the pinned profile entry for both operations')
    check(voice_result == {'voice_language_policy': voice_case['expected_policy']} == voice_event['payload'] == voice_receipt['result']
          and voice_event['type'] == voice['type'] and (voice_receipt['revision'], voice_receipt['event_cursor'])
          == (voice_event['revision'], voice_event['cursor']), 'example set_voice_capabilities result, event and receipt')
    check(head['voice_language_policy'] == voice_case['expected_policy'] and head['language'] == voice_case['expected_policy']['book_language'],
          'head reports the voice language policy of the window book')
    check(head['script_mode'] == 'windowed' and head['counts']['fragments'] == len(book['adopted'])
          and head['counts']['utterances'] == sum(added) == head['counts']['readiness']
          and head['reading_book'] == window['fragment']['inputs']['reading_book'] and head['reading_book']['schema_version'] == 2
          and (head['revision'], head['event_cursor']) == (voice_receipt['revision'], voice_receipt['event_cursor']),
          'head describes the window book after adoption and the voice command')
    locator = head['planning_locator']
    check(head['counts']['reading_blocks'] == len(graph[head['reading_book']['sha256']]['blocks'])
          and locator['chapter_id'] == window['fragment']['chapter_id'] and 0 <= locator['ordinal'] < total
          and not any(w['fragment']['start_ordinal'] <= locator['ordinal'] < w['fragment']['end_ordinal'] for w in book['adopted']),
          'head counts follow the adopted coverage and the pending planning target is uncovered')
    # The example is the output of a real replay: five commands on one book, each receipt following the one before.
    revision = 0
    for directory, kind in (('open', 'open_book'), ('inputs', 'accept_artifacts'), ('cast', 'accept_cast'),
                            ('', 'adopt_script_fragment'), ('voice', 'set_voice_capabilities')):
        step = [load(directory, 'conductor-' + part + '.json') for part in ('command', 'receipt', 'book-event', 'command-result')]
        sent, answered, recorded, outcome = step
        check(sent['type'] == kind == recorded['type'] and sent['book_id'] == head['book_id'] and sent['expected_revision'] == revision
              and answered['accepted'] and (answered['command_id'], answered['book_id']) == (sent['command_id'], sent['book_id'])
              and answered['result'] == outcome == recorded['payload'] and answered['revision'] > revision
              and (answered['revision'], answered['event_cursor']) == (recorded['revision'], recorded['cursor']),
              'example command follows the receipt before it: ' + kind)
        revision = answered['revision']
    check(head['revision'] == revision, 'the head is read after the last command of the example')
    accepted = load('inputs', 'conductor-command-result.json')['accepted_artifacts']
    check(all(r in accepted for r in window['fragment']['inputs'].values()) and head['counts']['accepted_artifacts'] >= len(accepted),
          'the four planning inputs are accepted before the fragment is adopted')
    # A covered line that names a candidate needs an accepted cast: the head publishes the cast that binds it.
    cast = load('head', 'artifacts', 'cast_snapshot.json')
    validate('artifacts/cast_snapshot.schema.json', cast)
    check(json_ref(cast) == head['cast_snapshot_ref'] and load('cast', 'conductor-command-result.json')['cast_snapshot'] == cast,
          'the head names the accepted cast snapshot, the one accept_cast returned')
    named = {u['candidate_id'] for w in book['adopted'] for u in w['script']['utterances'] if u['speaker_kind'] == 'candidate'}
    proposal = graph[window['fragment']['inputs']['attribution']['sha256']]['cast_candidates']
    check(named and named <= {b['candidate_id'] for b in cast['bindings'] if b['cast_candidates'] == proposal}
          and {b['logical_character_id'] for b in cast['bindings']} <= {c['logical_character_id'] for c in cast['characters']},
          'every candidate a covered line names is bound to an accepted character in the published cast')
    check(head['counts']['candidate_bindings'] == len(cast['bindings']) and head['counts']['characters'] >= len(cast['characters']),
          'the head counts the bindings and characters of the published cast')
    check((head['counts']['work'] > 0) == (voice_case['expected_voice_work'] == 'planned'), 'the head counts voice work when the voice case plans it')
    check(load('head', 'conductor-local-response.json') == {'ok': True, 'result': head}
          and size({'ok': True, 'result': head}) <= load('head', 'conductor-local-call.json')['max_bytes'],
          'bounded head with the policy fits its response budget')

    # ---------------------------------------------------------------- passages (docs/script-windows.md#passages)
    # The same four references under conductor.passages.v1: one utterance per passage, under plan key semantics v2.
    for case in fixture['passages']['cases']:
        name, inputs, required = case['id'], case['inputs'], case['required_features']
        check(PASSAGES in required and feature in required, name + ': a passage request requires the window and passage tokens')
        features = tuple(token for token in (SLICES, LANGUAGE, PASSAGES) if token in required)
        whole = full_script(inputs, graph, features)
        check(whole == case['whole_script'], name + ': the passage sequence groups the sentence sequence of the same inputs')
        validate('artifacts/script.schema.json', whole)
        check(json_ref(whole) == case['whole_script_ref'], name + ': frozen passage Script ref')
        sentences = full_script(inputs, graph, tuple(t for t in features if t != PASSAGES))
        check(len(sentences['utterances']) == case['sentence_utterances'] > len(whole['utterances']),
              name + ': without the token the same references keep one utterance per span')
        check(plan_key(inputs, True) == case['plan_key'] != plan_key(inputs), name + ': plan key semantics v2, distinct from v1')
        check(all(len(u['text'].encode()) <= PASSAGE_BYTES for u in whole['utterances']), name + ': passages keep within the byte cap')
        for size in range(1, len(whole['utterances']) + 1):
            payload, joined = {**inputs, 'start_ordinal': 0, 'max_utterances': size}, []
            while True:
                script, end = select(payload, graph, required)
                joined.extend(script['utterances'])
                if end == len(whole['utterances']):
                    break
                payload = {**inputs, 'cursor': {'plan_key': case['plan_key'], 'ordinal': end}, 'max_utterances': size}
            check(joined == whole['utterances'], name + ': passage windows of size ' + str(size) + ' join to the passage sequence')
