"""cast.candidate_gender.v1 specification checks: the version-2 schemas and the voice.suggest rule.

A reference statement of the rule in docs/protocol.md, run against authored vectors; not a
shared runtime or SDK.
"""
from copy import deepcopy
import json

from jsonschema import ValidationError

KNOWN = ('female', 'male')


def suggest(voices, candidates, storyteller_gender):
    """The voice.suggest rule (docs/protocol.md#voices-by-gender), over the fields it reads.

    voices: library order, each {voice_id, engine_id, language, model_assets, gender?};
    candidates: {candidate_id: gender}; a missing gender (a version-1 artifact) is unknown.
    Returns (narrator_voice_id, {candidate_id: voice_id}).
    """
    first = voices[0]

    def compatible_with_first(voice):
        return (voice['engine_id'] == first['engine_id']
                and voice['language'].split('-')[0] == first['language'].split('-')[0]
                and voice['model_assets'] == first['model_assets'])

    def gender(voice):
        return voice.get('gender', 'unknown')

    compatible = [v for v in voices if compatible_with_first(v)]
    narrator = next((v for v in compatible if storyteller_gender in KNOWN and gender(v) == storyteller_gender), first)
    pool = [v for v in compatible if v is not narrator] or compatible
    uses = {v['voice_id']: 0 for v in compatible}
    assigned = {}
    for wanted in KNOWN:
        members = sorted(c for c, g in candidates.items() if g == wanted)
        matching = [v for v in pool if gender(v) == wanted] or [v for v in compatible if gender(v) == wanted]
        if not matching:
            continue
        for i, candidate in enumerate(members):
            voice = matching[i % len(matching)]
            assigned[candidate] = voice['voice_id']
            uses[voice['voice_id']] += 1
    order = sorted(pool, key=lambda v: (uses[v['voice_id']], pool.index(v)))
    for i, candidate in enumerate(sorted(c for c in candidates if c not in assigned)):
        assigned[candidate] = order[i % len(order)]['voice_id']
    return narrator['voice_id'], assigned


def round_robin_1_1(voices, candidates):
    """voice.suggest before cast.candidate_gender.v1: the first voice narrates, the others in turn."""
    first = voices[0]
    compatible = [v['voice_id'] for v in voices
                  if v['engine_id'] == first['engine_id']
                  and v['language'].split('-')[0] == first['language'].split('-')[0]
                  and v['model_assets'] == first['model_assets']]
    characters = compatible[1:] if len(compatible) > 1 else compatible
    return first['voice_id'], {c: characters[i % len(characters)] for i, c in enumerate(sorted(candidates))}


def check_candidate_gender(root, validate, check):
    vectors = json.loads((root / 'conformance/candidate-gender.json').read_text())
    bases = {name: json.loads((root / path).read_text()) for name, path in vectors['schemas']['bases'].items()}
    schema = {'cast_candidates': 'artifacts/cast_candidates.schema.json',
              'voice_library': 'artifacts/voice_library.schema.json'}
    member = {'cast_candidates': ('candidates', 'candidate_gender'), 'voice_library': ('voices', 'voice_gender')}

    def build(case):
        value = deepcopy(bases[case['artifact']])
        value.update(case['set'])
        items, key = member[case['artifact']]
        if key in case:
            for item in value[items]:
                item['gender'] = case[key]
        return value

    for name, base in bases.items():
        validate(schema[name], base)
        check(base['schema_version'] == 1, name + ' base is version 1')
    for case in vectors['schemas']['accepted']:
        validate(schema[case['artifact']], build(case))
        check(True, 'gender accepted: ' + case['id'])
    for case in vectors['schemas']['rejected']:
        try:
            validate(schema[case['artifact']], build(case))
            rejected = False
        except ValidationError:
            rejected = True
        check(rejected, 'gender rejected: ' + case['id'])

    template = bases['voice_library']['voices'][0]
    for case in vectors['suggest_cases']:
        named = vectors[case['voices']] if isinstance(case['voices'], str) else case['voices']
        voices = [{**template, 'preset_id': v['voice_id'], **v} for v in named]
        library = {**bases['voice_library'], 'schema_version': 2, 'voices': voices}
        validate(schema['voice_library'], library)
        candidates = {**bases['cast_candidates'], 'schema_version': 2, 'storyteller_gender': case['storyteller_gender'],
                      'candidates': [{'candidate_id': c, 'labels': [c], 'evidence': [], 'gender': g}
                                     for c, g in sorted(case['candidates'].items())]}
        validate(schema['cast_candidates'], candidates)
        narrator, assigned = suggest(voices, case['candidates'], case['storyteller_gender'])
        check(narrator == case['narrator_voice_id'], case['id'] + ': narrator voice')
        check(assigned == case['assignments'], case['id'] + ': character voices')
        check(set(assigned) == set(case['candidates']), case['id'] + ': every candidate has a voice')
        ids = {v['voice_id'] for v in voices if v.get('engine_id') == voices[0]['engine_id']}
        check(set(assigned.values()) <= ids and narrator in ids, case['id'] + ': only voices of the first voice engine')
        # Unknown everywhere is the 1.1 rule, so version-1 inputs keep their bytes.
        unknown = {c: 'unknown' for c in case['candidates']}
        check(suggest(voices, unknown, 'unknown') == round_robin_1_1(voices, case['candidates']),
              case['id'] + ': unknown candidates give the 1.1 assignment')
        bare = [{k: v for k, v in voice.items() if k != 'gender'} for voice in voices]
        check(suggest(bare, case['candidates'], case['storyteller_gender']) == round_robin_1_1(voices, case['candidates']),
              case['id'] + ': a version-1 library gives the 1.1 assignment')
