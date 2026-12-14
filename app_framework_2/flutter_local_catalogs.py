"""Framework-owned Flutter KYC contracts and generated manifest rows."""

from collections import defaultdict
import hashlib
import json
from pathlib import Path
import re

from .compose_utils import _compose_vm_mask

CONTRACT_PATH = 'lib/shared/contracts/kyc.dart'
CATALOG_PATH = 'lib/shared/contracts/kyc_local_catalog.dart'
MANIFEST_KEY = 'flutterKycCatalogContract'
CONTRACT_VERSION = 1
GENERATED_HEADER = '// Generated from screens_manifest.json.'
_TEMPLATE = Path(__file__).with_name('resources') / 'flutter_kyc_contract.dart'
_SYMBOLS = (
    'KycBindings', 'KycCatalog', 'KycChoice', 'KycChoiceRow', 'KycOptionResetRow',
    'KycBirthYears', 'KycBirthYearRow', 'KycDraft', 'KycSubmitOutcome',
    'KycProfileLoader', 'KycSubmitPolicy',
)
_DECLARATION = re.compile(r'\b(?:class|enum|mixin|typedef|extension\s+type)\s+('
                          + '|'.join(_SYMBOLS) + r')\b')


class FlutterKycOwnershipError(ValueError):
    def __init__(self, message, paths=()):
        super().__init__(message)
        self.paths = tuple(paths)


def uses_flutter_kyc(manifest, navigation=None):
    return bool(flutter_kyc_screens(manifest, navigation))


def flutter_kyc_screens(manifest, navigation=None):
    data = manifest.get('kycFormData') or {}
    navigation = navigation or manifest.get('interactionNavigation') or {}
    return {
        row['screenId'] for row in (
            *(manifest.get('dependentOptionCatalogs') or []),
            *data.get('choiceFields', []),
            *data.get('birthYearFields', []),
        )
    } | {
        action['screen'] for action in navigation.get('actions', [])
        if action.get('screen') and (
            action.get('kycSubmitStage') or action.get('contentRole') == 'kyc_profile'
        )
    }


def flutter_kyc_prompt():
    return f"""
FLUTTER KYC CONTRACT (provided by the project builder):
- Import the Python-owned {CONTRACT_PATH} from the route, model and view that
  use these types. Do not emit either {CONTRACT_PATH} or {CATALOG_PATH}.
  Do not redeclare any of the types or aliases below in another library.
- Pass the host's KycBindings to the page and model. An unbound route defaults
  to const KycBindings(), whose catalog already contains the manifest data.
- Use catalog.options for all selectors, birthYears for the date picker,
  choiceForValue for profile hydration, and fieldsToClear for parent changes.
  Clear confirmed values, labels and pending selections for every returned field.
  Display each choice's label and keep its value in KycDraft.fieldValues.
- loadProfile is an optional no-argument async port that returns confirmed
  field values. The page merges untouched fields and handles errors locally.
- Work and family steps use loadCachedProfile. Await submitPersonal, submitWork,
  submitFamily, or submitCombined according to the declared form stage.
  Await the matching port after local validation, and navigate only on
  KycSubmitOutcome.proceed. Surface exceptions on the form.
{_TEMPLATE.read_text(encoding='utf-8')}
"""


def flutter_kyc_contract_digest():
    return hashlib.sha256(_TEMPLATE.read_bytes()).hexdigest()


def is_framework_kyc_file(path, content):
    return (path == CONTRACT_PATH and content.startswith('// Owned by app_framework_2.')) or (
        path == CATALOG_PATH and content.startswith(GENERATED_HEADER))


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


def flutter_kyc_files(manifest, navigation=None):
    if not uses_flutter_kyc(manifest, navigation):
        return []
    catalogs = [row for row in manifest.get('dependentOptionCatalogs', []) if row.get('options')]
    return [
        {'path': CONTRACT_PATH, 'content': _TEMPLATE.read_text(encoding='utf-8')},
        {'path': CATALOG_PATH, 'content': _render_catalog_rows(manifest, catalogs, Path(CONTRACT_PATH))},
    ]


def authored_kyc_conflicts(files, owned=()):
    """Reject ownership conflicts regardless of the AI's choice of Dart filename."""
    expected = {file['path']: file['content'] for file in owned}
    conflicts = {}
    for file in files:
        path = file['path']
        if path in (CONTRACT_PATH, CATALOG_PATH):
            if path not in expected or file['content'] != expected[path]:
                conflicts[path] = 'reserved for the Flutter KYC generator'
        elif path.endswith('.dart') and any(symbol in file['content'] for symbol in _SYMBOLS):
            if names := sorted(set(_DECLARATION.findall(_compose_vm_mask(file['content'])))):
                conflicts[path] = 'redeclares ' + ', '.join(names)
    return conflicts


def require_kyc_source_ownership(files, owned=()):
    if conflicts := authored_kyc_conflicts(files, owned):
        detail = '; '.join(f'{path}: {reason}' for path, reason in conflicts.items())
        raise FlutterKycOwnershipError('Flutter KYC sources are supplied by the builder. ' + detail, conflicts)


def references_kyc_bindings(source):
    return bool(re.search(r'\bKycBindings\b', _compose_vm_mask(source)))


def materialize_flutter_kyc_sources(files, manifest, navigation=None):
    owned = flutter_kyc_files(manifest, navigation)
    if not owned:
        return files
    require_kyc_source_ownership(files, owned)
    installed = {file['path'] for file in files}
    return [*files, *(file for file in owned if file['path'] not in installed)]


def flutter_kyc_manifest(manifest):
    files = flutter_kyc_files(manifest)
    if not files:
        return None
    return {
        'version': CONTRACT_VERSION,
        'contractPath': CONTRACT_PATH,
        'catalogPath': CATALOG_PATH,
        'sha256': {file['path']: hashlib.sha256(file['content'].encode('utf-8')).hexdigest() for file in files},
    }


def verify_flutter_kyc_sources(project, manifest):
    metadata = manifest.get(MANIFEST_KEY)
    if metadata != flutter_kyc_manifest(manifest):
        raise ValueError('Flutter KYC delivery metadata differs from the builder contract')
    if metadata is None:
        return
    for path, expected in metadata['sha256'].items():
        target = Path(project) / path
        if not target.is_file() or hashlib.sha256(target.read_bytes()).hexdigest() != expected:
            raise ValueError(f'Builder-owned Flutter KYC source is missing or changed: {path}')
