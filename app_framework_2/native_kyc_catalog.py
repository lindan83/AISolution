"""Builder-owned KYC options for Kotlin Compose and Kotlin/Java Android."""

import hashlib
import json
import re
from pathlib import Path

from .compose_utils import _compose_vm_mask
from .flutter_local_catalogs import flutter_kyc_screens

MANIFEST_KEY = 'nativeKycCatalogContract'
VERSION = 1
SYMBOL = 'KycFormOptions'
HEADER = '// Generated KYC catalog. Owned by app_framework_2.'


def native_kyc_path(namespace, language):
    extension = 'java' if language == 'java' else 'kt'
    return f'app/src/main/java/{namespace.replace(".", "/")}/kycdata/{SYMBOL}.{extension}'


def native_kyc_prompt(namespace, language):
    choice = 'Choice.getLabel() and Choice.getValue()' if language == 'java' else 'Choice.label and Choice.value'
    years = 'BirthYears (getFirst(), getLast(), contains(year)), nullable' if language == 'java' else 'IntRange?'
    return f"""
NATIVE KYC CATALOG CONTRACT (provided by the builder):
- Import {namespace}.kycdata.KycFormOptions. The builder writes
  {native_kyc_path(namespace, language)}. Do not emit that file or redeclare
  KycFormOptions in another source file.
- Use KycFormOptions.options(screenId, field, confirmedValues) for parent and
  child selectors. confirmedValues maps field IDs to committed option values.
  The two-argument options(screenId, field) is only for independent selectors.
  Use choiceForValue(screenId, field, value, confirmedValues) to hydrate labels.
- Use {choice} for display and persisted IDs respectively.
  birthYears(screenId, field) returns {years}.
- On confirmation call KycFormOptions.fieldsToClear(screenId, field, previousValue,
  confirmedValue). Clear returned values, labels and pending choices in the
  same state update. An unavailable parent yields no dependent choices.
- Use the declared screenId and field IDs. Never allocate a writable catalog
  slot, attach it with an effect, or inline option data or a default parent.
"""


def _rows(manifest):
    form = manifest.get('kycFormData') or {}
    choices = {}
    for field in form.get('choiceFields', []):
        choices[field['screenId'], field['field']] = [
            ('', '', item['label'], item['value']) for item in field.get('options', [])
        ]
    dependent = {}
    for catalog in manifest.get('dependentOptionCatalogs', []):
        if not catalog.get('options'):
            continue
        screen, field, parent = (catalog[key] for key in ('screenId', 'field', 'parentField'))
        choices[screen, parent] = [
            ('', '', item['name'], item['id']) for item in catalog['options']
        ]
        dependent[screen, field] = [
            (parent, item['id'], child['name'], child['id'])
            for item in catalog['options'] for child in item['children']
        ]
    choices.update(dependent)

    resets = manifest.get('dependentOptionResets') or {}
    return {
        'choices': [(screen, field, *choice) for (screen, field), values in choices.items() for choice in values],
        'dates': [(field['screenId'], field['field'], field['birthYearMin'], field['birthYearMax'])
                  for field in form.get('birthYearFields', [])],
        'resets': [(screen, parent, child) for screen, fields in resets.items()
                   for parent, children in fields.items() for child in children],
    }


def _literal(value, language):
    if isinstance(value, int):
        return str(value)
    value = json.dumps(value, ensure_ascii=False).replace('\u2028', r'\u2028').replace('\u2029', r'\u2029')
    if language == 'kotlin':
        escapes = {r'\f': r'\u000c', '$': r'\$'}
        return re.sub(r'\\.|\$', lambda match: escapes.get(match[0], match[0]), value)
    return value


def _data_source(rows, language):
    """Split generated literals to stay within JVM per-method size limits."""
    java = language == 'java'
    lines = []
    for field, kind in (('choices', 'ChoiceRow'), ('dates', 'YearRow'), ('resets', 'ResetRow')):
        groups = [rows[field][i:i + 100] for i in range(0, len(rows[field]), 100)]
        if java:
            lines.append(f'    private static final List<{kind}> {field} = load{kind}();')
            lines.append(f'    private static List<{kind}> load{kind}() {{')
            lines.append(f'        List<{kind}> rows = new ArrayList<>();')
        else:
            lines.append(f'    private val {field}: List<{kind}> = buildList {{')
        for index, group in enumerate(groups):
            lines.append(f'        add{kind}{index}(' + ('rows);' if java else 'this)'))
        if java:
            lines.append('        return Collections.unmodifiableList(rows);')
        lines.extend(['    }', ''])
        for index, group in enumerate(groups):
            signature = (f'private static void add{kind}{index}(List<{kind}> rows)' if java
                         else f'private fun add{kind}{index}(rows: MutableList<{kind}>)')
            lines.append(f'    {signature} {{')
            for values in group:
                args = ', '.join(_literal(value, language) for value in values)
                prefix, suffix = ('new ', ';') if java else ('', '')
                lines.append(f'        rows.add({prefix}{kind}({args})){suffix}')
            lines.extend(['    }', ''])
    return '\n'.join(lines)


def native_kyc_files(namespace, language, manifest, navigation=None):
    if not flutter_kyc_screens(manifest, navigation):
        return []
    extension = 'java' if language == 'java' else 'kt'
    template = Path(__file__).with_name('resources') / f'native_kyc_catalog.{extension}.txt'
    text = template.read_text(encoding='utf-8').replace('__PACKAGE__', f'{namespace}.kycdata')
    text = text.replace('__DATA__', _data_source(_rows(manifest), language))
    return [{'path': native_kyc_path(namespace, language), 'content': text}]


def native_kyc_conflicts(files, owned=()):
    expected = {item['path']: item['content'] for item in owned}
    issues = {}
    for file in files:
        path = file['path']
        source = file['content']
        if Path(path).name in {f'{SYMBOL}.kt', f'{SYMBOL}.java'} and source != expected.get(path):
            issues[path] = f'{SYMBOL} is supplied by the builder'
        elif path.endswith(('.kt', '.java')) and path not in expected and SYMBOL in source and re.search(
            rf'\b(?:object|class|interface|typealias|enum|record)\s+{SYMBOL}\b', _compose_vm_mask(source)
        ):
            issues[path] = f'redeclares {SYMBOL}'
    return issues


class NativeKycOwnershipError(ValueError):
    pass


def require_native_kyc_ownership(files, owned=()):
    if issues := native_kyc_conflicts(files, owned):
        raise NativeKycOwnershipError('; '.join(f'{path}: {reason}' for path, reason in issues.items()))


def native_kyc_references(source, method):
    return bool(re.search(r'\bKycFormOptions\s*\.\s*' + re.escape(method) + r'\s*\(', _compose_vm_mask(source)))


def missing_native_kyc_calls(manifest, sources, screens=None):
    def in_scope(rows):
        return any(screens is None or row['screenId'] in screens for row in rows)

    form = manifest.get('kycFormData') or {}
    required = {
        'options': in_scope(manifest.get('dependentOptionCatalogs', [])) or in_scope(form.get('choiceFields', [])),
        'birthYears': in_scope(form.get('birthYearFields', [])),
        'fieldsToClear': any(fields and (screens is None or screen in screens)
                             for screen, fields in (manifest.get('dependentOptionResets') or {}).items()),
    }
    sources = [source for source in sources if SYMBOL in source]
    return [method for method, needed in required.items()
            if needed and not any(native_kyc_references(source, method) for source in sources)]


def is_native_kyc_file(path, content):
    return Path(path).name in {f'{SYMBOL}.kt', f'{SYMBOL}.java'} and content.startswith(HEADER)


def native_kyc_manifest(namespace, language, manifest):
    files = native_kyc_files(namespace, language, manifest)
    if not files:
        return None
    file, = files
    return {'version': VERSION, 'path': file['path'], 'sha256': _sha256(file['content'].encode('utf-8'))}


def _sha256(data):
    return hashlib.sha256(data).hexdigest()


def native_kyc_digest(language):
    extension = 'java' if language == 'java' else 'kt'
    path = Path(__file__).with_name('resources') / f'native_kyc_catalog.{extension}.txt'
    return f'{VERSION}:{_sha256(path.read_bytes())}'


def verify_native_kyc_sources(project, manifest):
    metadata = manifest.get(MANIFEST_KEY)
    if metadata != native_kyc_manifest(manifest['namespace'], manifest['language'], manifest):
        raise ValueError('Native KYC delivery does not match the builder contract')
    if metadata:
        path = Path(project) / metadata['path']
        if not path.is_file() or _sha256(path.read_bytes()) != metadata['sha256']:
            raise ValueError(f"Builder-owned native KYC source is missing or changed: {metadata['path']}")
