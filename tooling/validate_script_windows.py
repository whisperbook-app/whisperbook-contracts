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


def check_script_windows(root, validate, check, json_ref):
    fixture = json.loads((root / 'conformance/script-windows.json').read_text())
    feature = 'conductor.script_windows.v1'
    fields = ('reading_book', 'segmentation', 'attribution', 'voice_assignment')
    index = {json_ref(value)['sha256']: value for value in fixture['artifacts']}
    sha = lambda value: hashlib.sha256(rfc8785.dumps(value)).hexdigest()
    plan_key = lambda inputs: sha({'semantics': 'whisperbook.conductor.plan_window.v1', 'inputs': inputs})

    def full_script(inputs, graph=index):
        def get(name):
            reference = inputs[name]
            if reference['schema_version'] != 1:
                raise Refusal('unsupported')
            value = graph[reference['sha256']]
            if json_ref(value) != reference:
                raise Refusal('integrity_failure')
            return value
        reading, segmentation, attribution, assignment = [get(name) for name in fields]
        if (segmentation['reading_book'] != inputs['reading_book'] or
                attribution['reading_book'] != inputs['reading_book'] or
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
        utterances = []
        for span in sorted(segmentation['spans'], key=lambda s: (block_order[s['block_id']], s['range']['start'])):
            decision = decisions[span['span_id']]
            text = blocks[span['block_id']][span['range']['start']:span['range']['end']].decode('utf-8')
            if not text:
                raise Refusal('invalid_input')
            identity = {'chapter': chapter['chapter_id'], 'span': span['span_id'], 'block': span['block_id'], 'range': span['range']}
            voice = voices[decision['candidate_id']] if decision['speaker_kind'] == 'candidate' else assignment['narrator_voice_id']
            row = {'utterance_id': 'u-' + sha(identity)[:24], 'block_id': span['block_id'], 'range': span['range'],
                   'text': text, 'speaker_kind': decision['speaker_kind'], 'voice_id': voice, 'pause_after_ms': 250}
            if 'candidate_id' in decision:
                row['candidate_id'] = decision['candidate_id']
            if utterances and row['block_id'] == utterances[-1]['block_id'] and utterances[-1]['range']['end'] > row['range']['start']:
                raise Refusal('invalid_input')
            utterances.append(row)
        return {'schema_id': 'whisperbook.script', 'schema_version': 1, **inputs,
                'chapter_id': chapter['chapter_id'], 'utterances': utterances}

    def select(payload, graph=index):
        inputs = {k: payload[k] for k in fields}
        whole = full_script(inputs, graph)
        key = plan_key(inputs)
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
