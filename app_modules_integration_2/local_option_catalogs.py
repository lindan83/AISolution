"""Audit native KYC catalogs and wire older Compose deliveries."""

import hashlib
import json
import re
from pathlib import Path

from .kotlin_source import callback_references, catalog_callback_evidence


NATIVE_KYC_MANIFEST = 'nativeKycCatalogContract'


def is_builder_owned_native_catalog(path, source):
    return (Path(path).name in {'KycFormOptions.kt', 'KycFormOptions.java'}
            and source.startswith(b'// Generated KYC catalog. Owned by app_framework_2.'))


def verify_native_kyc_catalog(project, manifest):
    """Audit the builder-owned Kotlin/Java catalog without rewriting app sources."""
    metadata = manifest[NATIVE_KYC_MANIFEST]
    namespace = manifest.get('namespace', '')
    language = manifest.get('language')
    if (not isinstance(metadata, dict) or metadata.get('version') != 1
            or language not in ('kotlin', 'java')
            or not re.fullmatch(r'[A-Za-z_]\w*(?:\.[A-Za-z_]\w*)*', namespace)):
        raise ValueError('Invalid native KYC catalog contract')
    extension = 'java' if language == 'java' else 'kt'
    expected = f'app/src/main/java/{namespace.replace(".", "/")}/kycdata/KycFormOptions.{extension}'
    if metadata.get('path') != expected:
        raise ValueError('Native KYC catalog path does not match the application namespace and language')
    path = Path(project) / expected
    if not path.is_file() or hashlib.sha256(path.read_bytes()).hexdigest() != metadata.get('sha256'):
        raise ValueError(f'Builder-owned native KYC source is missing or changed: {expected}')
    actions = (manifest.get('interactionNavigation') or {}).get('actions', [])
    records = []
    for row in manifest.get('dependentOptionCatalogs', []):
        record = {field: row[field] for field in ('screenId', 'field', 'dataSource')}
        record.update(kind='local_options', status='review')
        ids = {action['id'] for action in actions
               if action.get('screen') == row['screenId'] and action.get('dependentOptionField') == row['field']
               and action.get('execution') == 'local' and action.get('mode') != 'ui-walkthrough'
               and action.get('definitionStatus') != 'out_of_scope'}
        if len(ids) == 1:
            record['interactionId'] = next(iter(ids))
        if options := row.get('options'):
            record.update(status='wired', source=expected, parentCount=len(options),
                          optionCount=sum(len(item['children']) for item in options))
        else:
            record['reason'] = 'The dependent field has no declared option data source'
        records.append(record)
    return records, set()


def _identifier(value):
    if not isinstance(value, str) or not re.fullmatch(r'[A-Za-z_]\w*', value):
        raise ValueError('Expected a Kotlin identifier for the local catalog')
    return value


def wire_dependent_option_catalogs(project, screens_manifest, contract, *, validate_page_source, apply=True):
    """Connect declared local catalogs to the corresponding typed Compose model slots."""
    project = Path(project).resolve()
    navigation = screens_manifest.get('interactionNavigation') or {}
    records, changed = [], set()
    for catalog in screens_manifest.get('dependentOptionCatalogs', []):
        record = {key: catalog[key] for key in ('screenId', 'field', 'dataSource')}
        record.update(kind='local_options', status='review')
        records.append(record)
        actions = {action['id'] for action in navigation.get('actions', [])
                   if action.get('screen') == catalog['screenId'] and action.get('execution') == 'local'
                   and action.get('mode') != 'ui-walkthrough' and action.get('definitionStatus') != 'out_of_scope'
                   and (action.get('dependentOptionField') == catalog['field']
                        or (catalog['elementId'] in (action.get('triggerElementIds') or [])
                            and catalog['elementId'] in (action.get('affectedElementIds') or [])))}
        events = [(page, event) for page in (contract or {}).get('pages', [])
                  if catalog['screenId'] in [page.get('name'), *page.get('aliases', [])]
                  for event in page.get('events', [])
                  if event.get('interactionId') in actions
                  and (event.get('dependentOptions') or {}).get('field') == catalog['field']]
        try:
            if not catalog.get('options'):
                if len(actions) == 1:
                    record['interactionId'] = next(iter(actions))
                raise ValueError('The dependent field has no declared option data source')
            if len(events) != 1:
                raise ValueError('Catalog needs one matching local child-picker UI contract')
            page, event = events[0]
            record.update(interactionId=event['interactionId'], eventId=event['eventId'])
            path, code, function, vm = validate_page_source(project, page)
            model = page['source']['modelParameter']
            slot = _identifier(event['dependentOptions'].get('catalogMember'))
            option_type = event['dependentOptions'].get('optionType', '')
            if not re.fullmatch(r'[A-Za-z_]\w*(?:\.[A-Za-z_]\w*)+', option_type):
                raise ValueError('Catalog needs a qualified Kotlin option type')
            trigger = event.get('trigger', {})
            method = _identifier(trigger.get('method'))
            typed, reads_catalog = catalog_callback_evidence(vm, method, slot, option_type)
            if not typed:
                raise ValueError('Catalog slot must be a writable nullable map of parent and child options')
            body = code[function['open']+1:function['end']]
            if (trigger.get('kind') != 'callback' or not callback_references(body, model, method)
                    or not reads_catalog):
                raise ValueError('Child picker needs a real callback without a prototype guard and a model that reads its catalog')
            package = re.search(r'(?m)^\s*package\s+([\w.]+)', code)[1]
            tag = hashlib.sha256((page['pageId'] + '.' + catalog['field']).encode()).hexdigest()[:16]
            key = 'dependentOptions_' + tag
            option = lambda item: option_type + '(' + ', '.join(
                json.dumps(item[k], ensure_ascii=False).replace('$', '\\$') for k in ('id', 'name')) + ')'
            parents, lists = [], []
            for index, parent in enumerate(catalog['options']):
                helper = f'{key}_choices{index}'
                parents.append(f'        {option(parent)} to {helper}(),')
                options = '\n'.join(f'    {option(child)},' for child in parent['children'])
                lists.append(f'private fun {helper}(): List<{option_type}> = listOf(\n{options}\n)')
            catalog_code = (f'package {package}\n\n'
                            f'internal val {key}: Map<{option_type}, List<{option_type}>> by lazy {{\n'
                            '    linkedMapOf(\n' + '\n'.join(parents) + '\n    )\n}\n\n'
                            + '\n\n'.join(lists) + '\n')
            catalog_path = path.with_name(f'DependentOptions_{tag}.kt')
            marker = '// LOCAL_OPTIONS_GENERATED ' + tag
            block = (f'    {marker}\n'
                     f'    androidx.compose.runtime.DisposableEffect({model}) {{\n'
                     f'        {model}.{slot} = {key}\n'
                     f'        onDispose {{ if ({model}.{slot} === {key}) {model}.{slot} = null }}\n'
                     f'    }}\n    {marker} END\n')
            if marker in code:
                original = re.compile(r'^    ' + re.escape(marker) + r'\n.*?^    '
                                      + re.escape(marker + ' END') + r'\n', re.M | re.S)
                code, count = original.subn(lambda _: block, code)
                if count != 1:
                    raise ValueError('Cannot update generated catalog adapter')
            else:
                code = code[:function['open']+1] + '\n' + block + code[function['open']+1:]
            for target, expected_code in ((catalog_path, catalog_code), (path, code)):
                if target.is_file() and target.read_text(encoding='utf-8') == expected_code:
                    continue
                if not apply:
                    raise ValueError('Local catalog adapter or generated data is missing or changed')
                target.write_text(expected_code, encoding='utf-8')
                changed.add(str(target))
            record.update(status='wired', source=str(catalog_path.relative_to(project)),
                          parentCount=len(parents), optionCount=sum(len(p['children']) for p in catalog['options']))
        except (AttributeError, KeyError, OSError, TypeError, ValueError) as error:
            record['reason'] = str(error)
    return records, changed


def require_declared_catalogs(catalogs, records):
    required = {(row['screenId'], row['field']) for row in catalogs if row.get('options')}
    failures = [f"{row['screenId']}/{row['field']}: {row.get('reason', 'catalog is not wired')}"
                for row in records
                if (row['screenId'], row['field']) in required and row['status'] != 'wired']
    if failures:
        raise ValueError('Declared local option catalogs failed wiring: ' + '; '.join(failures))
