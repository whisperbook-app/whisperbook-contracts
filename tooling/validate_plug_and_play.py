"""Pack options on capability profile entries, and telemetry records (1.2.0 proposal).

Repository-local specification checks only; not a supported import/API.
"""
from __future__ import annotations
import json

from jsonschema import Draft202012Validator
import rfc8785


def ascii_lower(text):
    return ''.join(chr(ord(c) + 32) if 'A' <= c <= 'Z' else c for c in text)


def pack_error(capabilities):
    """Return the first rule a valid-shaped capabilities document breaks, else None."""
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


def select(operation, pack_id, option_values):
    """The one entry a full choice selects, else None. The caller uses its tuple verbatim."""
    matches = [e for e in operation['profiles']
               if e.get('pack', {}).get('pack_id') == pack_id and e.get('option_values') == option_values]
    return matches[0] if len(matches) == 1 else None


def check_pack_options(root, validate, check, schemas, registry):
    check(ascii_lower('EN-US') == 'en-us' and ascii_lower('ÉA-FR') == 'Éa-fr',
          'pack options: ascii_lower folds ASCII A-Z per character even in non-ASCII strings')
    vectors = json.loads((root / 'conformance' / 'pack-options.json').read_text())
    operations = {}
    for capabilities in vectors['capabilities']:
        validate('capabilities.schema.json', capabilities)
        check(pack_error(capabilities) is None, 'pack options: ' + capabilities['adapter_id'] + ' follows the rules')
        for operation in capabilities['operations']:
            operations[operation['operation_id']] = operation
    for case in vectors['selection_cases']:
        operation = operations.get(case['operation_id'])
        entry = select(operation, case['pack_id'], case['option_values']) if operation else None
        selected = entry['profile_id'] if entry else None
        check(selected == case['expected_profile_id'], 'pack selection ' + case['id'])
    for case in vectors['invalid_capabilities']:
        validate('capabilities.schema.json', case['capabilities'])
        check(pack_error(case['capabilities']) == case['expected_error'], 'pack rule ' + case['id'])
    # Capability-only fields never reach a request: an execution_profile carrying one is refused.
    execution_profile = Draft202012Validator(
        {'$ref': 'https://whisperbook.dev/contracts/v1/common.schema.json#/$defs/execution_profile'}, registry=registry)
    for operation in operations.values():
        for entry in operation['profiles']:
            profile = {k: entry[k] for k in ('profile_id', 'adapter_id', 'adapter_version', 'model_assets', 'settings')}
            check(not list(execution_profile.iter_errors(profile)), 'the selected tuple is a valid execution_profile')
            for field in ('pack', 'option_values', 'licences'):
                if field in entry:
                    check(bool(list(execution_profile.iter_errors(dict(profile, **{field: entry[field]})))),
                          f'an execution_profile carrying {field} is refused')


def check_telemetry(root, validate, check, schemas, registry):
    vectors = json.loads((root / 'conformance' / 'telemetry-records.json').read_text())
    schema = schemas['telemetry-record.schema.json']
    for record in vectors['accepted']:
        validate('telemetry-record.schema.json', record)
        check(True, 'telemetry accepted ' + record['name'])
    for case in vectors['rejected']:
        errors = list(Draft202012Validator(schema, registry=registry).iter_errors(case['record']))
        check(bool(errors), 'telemetry rejected ' + case['id'])
