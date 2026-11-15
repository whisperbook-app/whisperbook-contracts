"""Finite authored anchor-page specification checks; not a shared runtime or SDK."""
from copy import deepcopy
import hashlib
import json
import rfc8785


def check_utterance_anchor(root, validate, check):
    fixture = json.loads((root / 'conformance/utterance-anchor.json').read_text())
    feature = fixture['capability']
    rows = deepcopy(fixture['rows'])
    for run in fixture['runs']:
        rows.extend({'book_id': run['book_id'], 'chapter_id': run['chapter_id'],
                     'logical_utterance_id': run['logical_prefix'] + str(i),
                     'ordinal': run['start_ordinal'] + i, 'covered': run['covered'],
                     'included': run['included']} for i in range(run['count']))
    rows.sort(key=lambda r: (r['book_id'], fixture['chapter_order'][r['book_id']].index(r['chapter_id']), r['ordinal']))

    def eligible(query):
        return [r for r in rows if r['book_id'] == query['book_id'] and r['covered']
                and (query.get('chapter_id') is None or query['chapter_id'] == r['chapter_id'])]

    def typed_row(row, text=None):
        value = deepcopy(fixture['row_template'])
        value['utterance'].update(logical_utterance_id=row['logical_utterance_id'], chapter_id=row['chapter_id'], included=row['included'])
        value['ordinal'] = row['ordinal']
        if text is not None:
            value['utterance'].update(text=text, original_text=text)
        return value

    def cursor(query, revision, offset):
        return {'book_id': query['book_id'], 'revision': revision, 'collection': 'utterances',
                'chapter_id': query.get('chapter_id'), 'offset': offset}

    def envelope(query, available, start, count, reason=None, text=None):
        revision = fixture['current_revisions'][query['book_id']]
        more = reason is None and start + count < len(available)
        value = {'schema_version': 1, 'view_type': 'conductor.book_page', 'book_id': query['book_id'],
                 'revision': revision, 'collection': 'utterances', 'chapter_id': query.get('chapter_id'),
                 'items': [] if reason else [typed_row(row, text) for row in available[start:start + count]],
                 'next_cursor': cursor(query, revision, start + count) if more else None,
                 'has_more': more, 'reset_required': reason is not None, 'reset_reason': reason}
        if reason is None:
            value['resolved_cursor'] = cursor(query, revision, start)
        return value

    def page(query, text=None):
        # A stale revision wins even when the target is missing from the current book.
        if query['revision'] != fixture['current_revisions'][query['book_id']]:
            return envelope(query, [], 0, 0, 'revision_changed')
        available = eligible(query)
        matches = [i for i, row in enumerate(available) if row['logical_utterance_id'] == query['anchor_logical_utterance_id']]
        if not matches:
            return envelope(query, [], 0, 0, 'anchor_missing')
        start, count = matches[0], 0
        while count < min(query.get('max_items', 64), len(available) - start):
            candidate = envelope(query, available, start, count + 1, text=text)
            if len(rfc8785.dumps({'ok': True, 'result': candidate})) > query.get('max_bytes', 131072):
                break
            count += 1
        return envelope(query, available, start, count, text=text) if count else 'resource_exhausted'

    def paired(query, response):
        if response['reset_required'] or 'anchor_logical_utterance_id' not in query:
            return 'resolved_cursor' not in response
        expected = next((i for i, row in enumerate(eligible(query))
                         if row['logical_utterance_id'] == query['anchor_logical_utterance_id']), None)
        return (expected is not None and response.get('resolved_cursor') == cursor(query, query['revision'], expected)
                and bool(response['items']) and response['items'][0]['utterance']['logical_utterance_id'] == query['anchor_logical_utterance_id'])

    before = deepcopy(rows)
    for case in fixture['cases']:
        query = {**fixture['base_request'], **case['patch']}
        validate('conductor-local-call.schema.json', query)
        result = page(query)
        check(isinstance(result, dict), 'anchor result fits bounded response ' + case['id'])
        validate('conductor-window-reader.schema.json', result)
        check(paired(query, result), 'anchor request/response cursor contract ' + case['id'])
        if 'expected_reset' in case:
            check(result['reset_reason'] == case['expected_reset'] and result['items'] == []
                  and result['has_more'] is False and result['next_cursor'] is None
                  and 'resolved_cursor' not in result, 'explicit anchor reset ' + case['id'])
        else:
            check(result['reset_required'] is False and result['resolved_cursor']['offset'] == case['expected_offset']
                  and result['items'][0]['utterance']['logical_utterance_id'] == case['expected_first']
                  and result['has_more'] == case['expected_has_more'], 'exact filtered anchor row ' + case['id'])
            if case['id'] in ('old-media-beyond-one-row-lookbehind', 'chapter-filter-offset-differs-from-global', 'current-last-row'):
                check(result['resolved_cursor']['offset'] != result['items'][0]['ordinal'],
                      'resolved offset is a covered index, not canonical ordinal')
    check(rows == before, 'anchored lookup changes no inclusion/coverage/listening evidence')
    current = next(c for c in fixture['cases'] if c['id'] == 'current-last-row')
    old = next(c for c in fixture['cases'] if c['id'] == 'old-media-beyond-one-row-lookbehind')
    check(current['expected_offset'] - old['expected_offset'] > 64, 'arbitrary excluded rows defeat one-row/page lookbehind')
    for case in fixture['schema_rejections']:
        query = {**fixture['base_request'], **case['patch']}
        try:
            validate('conductor-local-call.schema.json', query)
        except Exception:
            check(True, 'anchor selector schema rejects ' + case['id'])
        else:
            raise AssertionError('invalid anchor query accepted ' + case['id'])
    for case in fixture['negotiation_cases']:
        outcome = ('accept' if case['surface'] == 'book_page' and feature in case['advertised']
                   and 'conductor.script_windows.v1' in case['advertised'] else 'unsupported')
        check(outcome == case['expected'], 'capability-only anchor negotiation ' + case['id'])
    caps = json.loads((root / 'examples/script-windows/capabilities.json').read_text())
    check(feature in next(o for o in caps['operations'] if o['operation_id'] == 'conductor.plan')['features'], 'anchor book capability advertised on plan')
    check(all(feature not in p.get('features', []) for o in caps['operations'] for p in o['profiles']), 'anchor token never becomes a stage profile feature')
    for case in fixture['budget_cases']:
        query = {**fixture['base_request'], 'max_items': case['max_items'], 'max_bytes': case['max_bytes']}
        validate('conductor-local-call.schema.json', query)
        result = page(query, case['text'])
        if 'expected_error' in case:
            check(result == case['expected_error'], 'anchored first row refuses byte overflow ' + case['id'])
            available = eligible(query)
            start = next(i for i, row in enumerate(available) if row['logical_utterance_id'] == query['anchor_logical_utterance_id'])
            one = envelope(query, available, start, 1, text=case['text'])
            without = {k: v for k, v in one.items() if k != 'resolved_cursor'}
            check(len(rfc8785.dumps({'ok': True, 'result': without})) <= case['max_bytes'], 'resolved_cursor bytes make the frozen boundary decisive')
        else:
            check(len(result['items']) == case['expected_items'] and paired(query, result), 'anchor item/UTF-8 budget ' + case['id'])
            validate('conductor-window-reader.schema.json', result)
            check(len(rfc8785.dumps({'ok': True, 'result': result})) <= query['max_bytes'], 'entire anchored response including resolved cursor fits')
    good_query = fixture['base_request']
    good = page(good_query)
    missing = {k: v for k, v in good.items() if k != 'resolved_cursor'}
    validate('conductor-window-reader.schema.json', missing)  # Still a valid ordinary page; context supplies the additional requirement.
    check(not paired(good_query, missing), 'anchored success must include resolved cursor')
    wrong = deepcopy(good); wrong['resolved_cursor']['offset'] = good['items'][0]['ordinal']
    validate('conductor-window-reader.schema.json', wrong)
    check(not paired(good_query, wrong), 'canonical ordinal cannot masquerade as filtered covered offset')
    wrong = deepcopy(good); wrong['resolved_cursor']['book_id'] = 'another-book'
    validate('conductor-window-reader.schema.json', wrong)
    check(not paired(good_query, wrong), 'resolved cursor cannot cross book scope')
    for patch in ({'collection': 'work'}, {'chapter_id': 'another-chapter'}, {'revision': 9}):
        wrong = deepcopy(good); wrong['resolved_cursor'].update(patch)
        check(not paired(good_query, wrong), 'resolved cursor retains complete request scope')
    ordinary_query = {k: v for k, v in good_query.items() if k != 'anchor_logical_utterance_id'}
    check(not paired(ordinary_query, good), 'ordinary page must not gain resolved_cursor')
    reset = page({**good_query, 'anchor_logical_utterance_id': 'missing'})
    reset['resolved_cursor'] = good['resolved_cursor']
    try:
        validate('conductor-window-reader.schema.json', reset)
    except Exception:
        check(True, 'reset response cannot assert a resolved cursor')
    else:
        raise AssertionError('resolved cursor accepted on reset')
    for name, expected in fixture['nonanchor_example_sha256'].items():
        check(hashlib.sha256((root / name).read_bytes()).hexdigest() == expected, 'nonanchor example bytes remain unchanged ' + name)
