"""Keep Activity navigation wiring on the Application Android actually launches."""

import re
import xml.etree.ElementTree as ET
from pathlib import Path

from .compose_utils import _compose_vm_mask, _compose_vm_close


ANDROID_RUNTIME_RULES = '''
ANDROID RUNTIME WIRING (Java and Kotlin):
- Install navigation callbacks on actual Activity instances before dispatching startup or UI
  events. If using ActivityLifecycleCallbacks, register them in the Application.onCreate that
  is declared in the final Manifest. An unused Application class is not installed wiring.
- Preserve the generated Application in the Manifest; do not leave the template Application
  active while navigation registration exists only in another Application class.
- Splash's local deadline must execute a real destination even with the SDK port unavailable.
- Permission Disagree navigates locally without requesting permission. Agree requests the real
  SMS permission and navigates after the system result, including denial. Neither waits for an
  API response. Toolbar/system Back opens the owned exit-retention component immediately;
  Continue dismisses it and app.exit closes the app locally. Keep reading/availability guards.
- Record permissionPageTransitionCompleted only after the destination was launched. Startup and
  permission use the same persistence owner/key; preserve cancellation and existing drafts.
'''


def application_declarations(files):
    classes = {}
    for item in files:
        if not item['path'].endswith(('.kt', '.java')):
            continue
        mask = _compose_vm_mask(item['content'])
        package = re.search(r'\bpackage\s+([\w.]+)', mask)
        namespace = package[1] if package else ''
        imports = {name.rsplit('.', 1)[-1]: name for name in re.findall(r'\bimport\s+([\w.]+)', mask)}
        for declaration in re.finditer(r'\b(?:open\s+)?class\s+(\w+)\b([^{};]*)\{', mask):
            opening = declaration.end() - 1
            body = mask[opening + 1:_compose_vm_close(mask, opening)]
            parents = re.search(r'(?:extends\s+|:\s*)([\w.]+)', declaration[2])
            lifecycle = re.search(r'\b(?:fun|void)\s+onCreate\s*\(\s*\)\s*(?::\s*Unit)?\s*\{', body)
            initialized = body[lifecycle.end():_compose_vm_close(body, lifecycle.end() - 1)] if lifecycle else ''
            classes[(namespace + '.' if namespace else '') + declaration[1]] = {
                'parent': parents[1] if parents else '', 'body': body, 'path': item['path'],
                'imports': imports,
                'hasRegistration': bool(re.search(r'\bregisterActivityLifecycleCallbacks\s*\(', body)),
                'registers': bool(re.search(r'\bregisterActivityLifecycleCallbacks\s*\(', initialized)),
            }
        if item['path'].endswith('.kt'):
            for declaration in re.finditer(r'(?m)^\s*(?:open\s+)?class\s+(\w+)\s*:\s*([\w.]+)\([^{}\n]*\)\s*(?=\n|$)', mask):
                name = (namespace + '.' if namespace else '') + declaration[1]
                classes.setdefault(name, {'parent': declaration[2], 'body': '', 'path': item['path'],
                                          'imports': imports, 'hasRegistration': False, 'registers': False})
    return classes


def wired_application(classes, name):
    visited = set()
    while name in classes and name not in visited:
        visited.add(name)
        row = classes[name]
        if row['registers']:
            return True
        parent = row['parent']
        name = parent if '.' in parent else row['imports'].get(parent, name.rsplit('.', 1)[0] + '.' + parent)
    return False


def validate_android_runtime_application(files):
    from .builder2_utils import PhaseValidationError
    classes = application_declarations(files)
    if not any(row['hasRegistration'] for row in classes.values()):
        return  # Direct per-Activity callback installation is also supported.
    for item in files:
        if not item['path'].endswith('app/src/main/AndroidManifest.xml'):
            continue
        root = ET.fromstring(item['content'])
        app = root.find('application')
        name = app.get('{http://schemas.android.com/apk/res/android}name', '') if app is not None else ''
        if name.startswith('.'):
            name = root.get('package', '') + name
        if not wired_application(classes, name):
            locations = [item['path'], *(row['path'] for row in classes.values() if row['hasRegistration'])]
            raise PhaseValidationError('Activity navigation wiring is on an Application not activated by the Manifest, '
                                       'or is not registered in its onCreate', locations)


def resolve_application_name(project, fallback, namespace):
    """Retain a wired app; replace an empty template app only with an unambiguous wired app."""
    project = Path(project)
    files = [{'path': path.relative_to(project).as_posix(), 'content': path.read_text(encoding='utf-8')}
             for path in (project / 'app/src/main').rglob('*') if path.suffix in {'.kt', '.java'}]
    classes = application_declarations(files)
    manifest = project / 'app/src/main/AndroidManifest.xml'
    current = fallback
    if manifest.is_file():
        app = ET.parse(manifest).find('application')
        current = app.get('{http://schemas.android.com/apk/res/android}name', fallback) if app is not None else fallback
        if current.startswith('.'):
            current = namespace + current
    if wired_application(classes, current):
        return current
    candidates = [name for name, row in classes.items() if row['registers'] and
                  row['parent'].rsplit('.', 1)[-1] == 'Application']
    row = classes.get(current)
    if len(candidates) == 1 and (row is None or re.fullmatch(
            r'\s*(?:override\s+fun|(?:@Override\s+)?public\s+void)\s+onCreate\s*\(\s*\)\s*\{\s*super\.onCreate\(\)\s*;?\s*\}\s*', row['body']) or
            not row['body'].strip()):
        return candidates[0]
    return current


def validate_written_android_runtime(project):
    project = Path(project)
    files = [{'path': path.relative_to(project).as_posix(), 'content': path.read_text(encoding='utf-8')}
             for path in (project / 'app/src/main').rglob('*')
             if path.suffix in {'.kt', '.java'} or path.name == 'AndroidManifest.xml']
    validate_android_runtime_application(files)
