"""Materialize Flutter's typed local picker data from the framework delivery manifest."""

import hashlib
import json
import re
from collections import defaultdict
from pathlib import Path

from .compose_utils import _compose_vm_close, _compose_vm_mask

CATALOG_FILENAME = 'kyc_local_catalog.dart'
CONTRACT_PATH = 'lib/shared/contracts/kyc.dart'
CATALOG_PATH = f'lib/shared/contracts/{CATALOG_FILENAME}'
MANIFEST_KEY = 'flutterKycCatalogContract'
GENERATED_HEADER = '// Generated from screens_manifest.json.'
PART = f"part '{CATALOG_FILENAME}';"
DEFAULTS = {
    'catalog': 'const _ManifestKycFormCatalog()',
    'localDependentCatalog': '_manifestDependentOptions',
    'resetRows': '_manifestDependentResets',
}

def _dart_string(value):
    return json.dumps(value, ensure_ascii=False).replace('$', r'\$')


def _choice(label, value):
    return f'KycChoice(label: {_dart_string(label)}, value: {_dart_string(value)})'


def _catalog_data(manifest, catalogs):
    options = defaultdict(dict)
    dates = defaultdict(dict)
    dependent = defaultdict(dict)
    for row in (manifest.get('kycFormData') or {}).get('choiceFields', []):
        options[row['screenId']][row['field']] = [
            (item['label'], item['value']) for item in row.get('options', [])
        ]
    for row in (manifest.get('kycFormData') or {}).get('birthYearFields', []):
        dates[row['screenId']][row['field']] = (
            row['birthYearMin'], row['birthYearMax']
        )
    for row in catalogs:
        screen, field, parent = row['screenId'], row['field'], row['parentField']
        dependent[screen][field] = (parent, {
            item['id']: [(child['name'], child['id']) for child in item['children']]
            for item in row['options']
        })
        options[screen][parent] = [(item['name'], item['id']) for item in row['options']]
    return options, dates, dependent


def _resets(manifest):
    for screen, fields in (manifest.get('dependentOptionResets') or {}).items():
        for parent, children in fields.items():
            for child in children:
                yield screen, parent, child


def _render_catalog(manifest, catalogs, owner):
    options, dates, dependent = _catalog_data(manifest, catalogs)
    lines = [GENERATED_HEADER, f'part of {_dart_string(owner.name)};', "",
             "final class _ManifestKycFormCatalog implements KycFormCatalog {",
             "  const _ManifestKycFormCatalog();", "", "  @override",
             "  List<KycChoice> options(String screenId, String fieldId) =>",
             "      _manifestOptions[screenId]?[fieldId] ?? const <KycChoice>[];", "",
             "  @override", "  BirthYearBounds? birthYears(String screenId, String fieldId) =>",
             "      _manifestBirthYears[screenId]?[fieldId];", "}", "",
             "DependentOptionsResult _manifestDependentOptions(DependentOptionsInput input) {",
             "  final entry = _manifestDependents[input.screenId]?[input.fieldId];",
             "  if (entry == null) return const DependentOptionsUnavailable();",
             "  final options = entry.$2[input.confirmedAncestorIds[entry.$1]];",
             "  return options == null ? const DependentOptionsUnavailable()",
             "      : DependentOptionsAvailable(options);", "}", "",
             "const _manifestOptions = <String, Map<String, List<KycChoice>>>{"]

    def append_choices(key, choices, indent):
        lines.append(f'{indent}{_dart_string(key)}: [')
        lines.extend(f'{indent}  {_choice(*choice)},' for choice in choices)
        lines.append(f'{indent}],')

    for screen, fields in options.items():
        lines.append(f'  {_dart_string(screen)}: {{')
        for field, choices in fields.items():
            append_choices(field, choices, '    ')
        lines.append('  },')
    lines.extend(['};', '', 'const _manifestBirthYears = <String, Map<String, BirthYearBounds>>{'])
    for screen, fields in dates.items():
        lines.append(f'  {_dart_string(screen)}: {{')
        lines.extend(f'    {_dart_string(field)}: BirthYearBounds(first: {first}, last: {last}),'
                     for field, (first, last) in fields.items())
        lines.append('  },')
    lines.extend(['};', '', 'const _manifestDependents =',
                  '    <String, Map<String, (String, Map<String, List<KycChoice>>)>>{'])
    for screen, fields in dependent.items():
        lines.append(f'  {_dart_string(screen)}: {{')
        for field, (parent, choices_by_parent) in fields.items():
            lines.append(f'    {_dart_string(field)}: ({_dart_string(parent)}, {{')
            for parent_id, choices in choices_by_parent.items():
                append_choices(parent_id, choices, '      ')
            lines.append('    }),')
        lines.append('  },')
    lines.extend(['};', '', 'const _manifestDependentResets = <DependentOptionResetRow>['])
    for screen, parent, child in _resets(manifest):
        lines.append('  DependentOptionResetRow('
                     f'screenId: {_dart_string(screen)}, field: {_dart_string(parent)}, '
                     f'clearField: {_dart_string(child)}),')
    lines.extend(['];', ''])
    return '\n'.join(lines)


def _render_catalog_rows(manifest, catalogs, owner):
    options, dates, dependent = _catalog_data(manifest, catalogs)
    lines = [GENERATED_HEADER, f'part of {_dart_string(owner.name)};', '',
             'const _manifestChoiceRows = <KycChoiceRow>[']
    for screen, fields in options.items():
        for field, choices in fields.items():
            if field in dependent.get(screen, {}):
                continue
            for choice in choices:
                lines.append(f'  KycChoiceRow(screenId: {_dart_string(screen)}, fieldId: {_dart_string(field)}, '
                             f'choice: {_choice(*choice)}),')
    for screen, fields in dependent.items():
        for field, (parent, by_parent) in fields.items():
            for parent_id, choices in by_parent.items():
                for choice in choices:
                    lines.append(f'  KycChoiceRow(screenId: {_dart_string(screen)}, fieldId: {_dart_string(field)}, '
                                 f'choice: {_choice(*choice)}, '
                                 f'parentValues: {{{_dart_string(parent)}: {_dart_string(parent_id)}}}),')
    lines.extend(['];', '', 'const _manifestResetRows = <KycOptionResetRow>['])
    for screen, parent, child in _resets(manifest):
        lines.append(f'  KycOptionResetRow(screenId: {_dart_string(screen)}, '
                     f'parentFieldId: {_dart_string(parent)}, childFieldId: {_dart_string(child)}),')
    lines.extend(['];', '', 'const _manifestBirthYearRows = <KycBirthYearRow>['])
    for screen, fields in dates.items():
        for field, (first, last) in fields.items():
            lines.append(f'  KycBirthYearRow(screenId: {_dart_string(screen)}, fieldId: {_dart_string(field)}, '
                         f'years: KycBirthYears(first: {first}, last: {last})),')
    return '\n'.join([*lines, '];', ''])


ROW_DEFAULTS = {
    'choiceRows': '_manifestChoiceRows',
    'resetRows': '_manifestResetRows',
    'birthYearRows': '_manifestBirthYearRows',
}


class FlutterLocalCatalogContractError(ValueError):
    def __init__(self, message, paths=()):
        super().__init__(message)
        self.paths = tuple(paths)


def _class_sources(sources, symbol):
    declaration = re.compile(r'\bclass\s+' + re.escape(symbol) + r'\b[^;{]*\{')
    return [(path, source, masked, match.end(), _compose_vm_close(masked, match.end() - 1))
            for path, source, masked in sources for match in declaration.finditer(masked)]


def _wire_constructor(contract, symbol, defaults, *, attach_part=True):
    path, source, masked, start, end = contract
    constructors = list(re.finditer(r'\bconst\s+' + re.escape(symbol) + r'\s*\(\s*\{', masked[start:end]))
    if len(constructors) != 1:
        raise FlutterLocalCatalogContractError(
            f'Expected one const {symbol} constructor with named field parameters in {path}', [path])
    first = start + constructors[0].end() - 1
    last = _compose_vm_close(masked, first)
    edits = {}
    parameter_start = pos = first + 1
    while pos <= last:
        if pos == last or masked[pos] == ',':
            parameter = masked[parameter_start:pos]
            field = re.match(r'\s*this\s*\.\s*(\w+)\b', parameter)
            if field and field[1] in defaults:
                begin = parameter_start + field.end()
                stop = parameter_start + len(parameter.rstrip())
                default = defaults[field[1]]
                existing = parameter[field.end():]
                replacement = f' = {default}'
                if default == 'const KycCatalog()' and re.match(r'\s*=\s*const\s+KycCatalog\s*\(', existing):
                    if any(re.search(r'\b' + key + r'\s*:', existing) for key in ROW_DEFAULTS):
                        raise FlutterLocalCatalogContractError(
                            f'KycBindings catalog in {path} overrides builder-owned catalog rows', [path])
                    replacement = source[begin:stop]
                edits[field[1]] = (begin, stop, replacement)
            parameter_start = pos + 1
        elif masked[pos] in '({[':
            pos = _compose_vm_close(masked, pos)
        pos += 1
    if missing := defaults.keys() - edits.keys():
        raise FlutterLocalCatalogContractError(
            f'{symbol} in {path} must expose named fields {", ".join(sorted(missing))}', [path])
    for begin, stop, replacement in sorted(edits.values(), reverse=True):
        source = source[:begin] + replacement + source[stop:]
    if attach_part and re.search(r'(?m)^\s*part\s+of\b', masked):
        raise FlutterLocalCatalogContractError(
            f'Flutter local catalog owner {path} must be a standalone shared library', [path])
    if attach_part and not re.search(r'(?m)^\s*part\s+([\'"])' + re.escape(CATALOG_FILENAME) + r'\1\s*;', source):
        directives = list(re.finditer(r'(?m)^\s*(?:library|import|export|part)\b[^;]*;', source))
        end = directives[-1].end() if directives else 0
        source = source[:end] + ('\n' if end else '') + PART + '\n' + source[end:]
    return source


def _resolve_targets(files, manifest, catalogs):
    sources = [(path, source, _compose_vm_mask(source)) for path, source in files.items()
               if re.search(r'\b(?:KycBindings|KycCatalog)\b', source)]
    bindings = _class_sources(sources, 'KycBindings')
    if len(bindings) != 1:
        raise FlutterLocalCatalogContractError(
            'Flutter local catalogs require exactly one shared KycBindings declaration', [item[0] for item in bindings])
    owner, symbol, body, render = bindings[0], 'KycBindings', DEFAULTS, _render_catalog
    targets = {}
    _, _, masked, start, end = owner
    if re.search(r'\bKycCatalog\??\s+catalog\s*;', masked[start:end]):
        matches = _class_sources(sources, 'KycCatalog')
        if len(matches) != 1:
            raise FlutterLocalCatalogContractError(
                'KycBindings.catalog requires one shared KycCatalog declaration', [owner[0], *(item[0] for item in matches)])
        binding_path = owner[0]
        binding_source = _wire_constructor(owner, 'KycBindings', {'catalog': 'const KycCatalog()'}, attach_part=False)
        owner, symbol, body, render = matches[0], 'KycCatalog', ROW_DEFAULTS, _render_catalog_rows
        if binding_path == owner[0]:
            owner, = _class_sources([(binding_path, binding_source, _compose_vm_mask(binding_source))], symbol)
        else:
            targets[binding_path] = binding_source
    path = owner[0]
    catalog_path = path.with_name(CATALOG_FILENAME)
    previous = files.get(catalog_path)
    if previous is not None and not previous.startswith(GENERATED_HEADER):
        raise FlutterLocalCatalogContractError(f'{catalog_path} is reserved for builder-generated data', [catalog_path])
    targets[path] = _wire_constructor(owner, symbol, body)
    targets[catalog_path] = render(manifest, catalogs, path)
    return targets


def verify_owned_flutter_kyc(project, manifest):
    """Read the fixed framework contract. Modern delivery bytes are never patched."""
    if MANIFEST_KEY not in manifest:
        return None
    metadata = manifest[MANIFEST_KEY]
    paths = {CONTRACT_PATH, CATALOG_PATH}
    if (not isinstance(metadata, dict) or metadata.get('version') != 1
            or metadata.get('contractPath') != CONTRACT_PATH or metadata.get('catalogPath') != CATALOG_PATH
            or not isinstance(metadata.get('sha256'), dict) or set(metadata['sha256']) != paths):
        raise ValueError('Invalid Flutter KYC contract metadata in screens_manifest.json')
    for path in sorted(paths):
        source = Path(project) / path
        if not source.is_file() or hashlib.sha256(source.read_bytes()).hexdigest() != metadata['sha256'][path]:
            raise ValueError(f'Builder-owned Flutter KYC source is missing or changed: {path}')
    return Path(project) / CONTRACT_PATH


def wire_flutter_local_catalogs(project, manifest, *, apply=True):
    project = Path(project)
    catalogs = manifest.get('dependentOptionCatalogs') or []
    actions = (manifest.get('interactionNavigation') or {}).get('actions', [])
    records = []
    for row in catalogs:
        record = {key: row[key] for key in ('screenId', 'field', 'dataSource')}
        ids = {action['id'] for action in actions
               if action.get('screen') == row['screenId']
               and action.get('dependentOptionField') == row['field']
               and action.get('execution') == 'local' and action.get('mode') != 'ui-walkthrough'
               and action.get('definitionStatus') != 'out_of_scope'}
        if len(ids) == 1:
            record['interactionId'] = next(iter(ids))
        record.update(kind='local_options', status='review',
                      reason='The dependent field has no declared option data source')
        records.append(record)

    declared = [(row, record) for row, record in zip(catalogs, records) if row.get('options')]
    changed = set()
    if MANIFEST_KEY in manifest:
        verify_owned_flutter_kyc(project, manifest)
        for row, record in declared:
            record.update(status='wired', source=CATALOG_PATH, parentCount=len(row['options']),
                          optionCount=sum(len(item['children']) for item in row['options']))
            record.pop('reason')
        return records, changed
    if not declared:
        return records, changed
    try:
        sources = {path.relative_to(project): path.read_text(encoding='utf-8')
                   for path in sorted((project / 'lib').rglob('*.dart')) if not path.name.endswith('.g.dart')}
        targets = _resolve_targets(sources, manifest, [row for row, _ in declared])
        for relative, expected in targets.items():
            path = project / relative
            if path.is_file() and path.read_text(encoding='utf-8') == expected:
                continue
            if not apply:
                raise ValueError(f'Local catalog data or attachment is missing or changed at {relative}')
            path.write_text(expected, encoding='utf-8')
            changed.add(str(path))
        catalog_path = next(path for path in targets if path.name == CATALOG_FILENAME)
        for row, record in declared:
            record.update(status='wired', source=catalog_path.as_posix(), parentCount=len(row['options']),
                          optionCount=sum(len(item['children']) for item in row['options']))
            record.pop('reason')
    except (OSError, TypeError, KeyError, ValueError) as error:
        for _, record in declared:
            record['reason'] = str(error)
    return records, changed
