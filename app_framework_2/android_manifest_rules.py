"""Deterministic Android host manifest rules for all supported UI platforms."""

from pathlib import Path
import xml.etree.ElementTree as ET
from zipfile import ZipFile


ANDROID = 'http://schemas.android.com/apk/res/android'
TOOLS = 'http://schemas.android.com/tools'
DEBUG_INDEX = 'Builder2PrototypePagesActivity'
_FEATURES = {
    'android.permission.READ_SMS': 'android.hardware.telephony',
    'android.permission.ACCESS_WIFI_STATE': 'android.hardware.wifi',
}


def _read_manifest(path):
    return ET.parse(path, parser=ET.XMLParser(target=ET.TreeBuilder(insert_comments=True))).getroot()


def _write_manifest(path, root):
    ET.register_namespace('android', ANDROID)
    ET.register_namespace('tools', TOOLS)
    ET.indent(root, space='    ')
    path.parent.mkdir(parents=True, exist_ok=True)
    ET.ElementTree(root).write(path, encoding='utf-8', xml_declaration=True)


def ensure_optional_hardware_features(project_dir, platform):
    """Override permission-implied hardware requirements, including local AAR inputs."""
    project = Path(project_dir)
    app = project / ('android/app' if platform == 'flutter' else 'app')
    manifest = app / 'src/main/AndroidManifest.xml'
    if not manifest.is_file():
        return False
    name = f'{{{ANDROID}}}name'
    required = f'{{{ANDROID}}}required'
    tools_node = f'{{{TOOLS}}}node'
    manifests = {path: _read_manifest(path) for path in (app / 'src').rglob('AndroidManifest.xml')}
    permissions = set()
    for root in manifests.values():
        permissions.update(node.get(name) for node in root
                           if node.tag in {'uses-permission', 'uses-permission-sdk-23'}
                           and node.get(tools_node) not in {'remove', 'removeAll'})
    for path in sorted((app / 'libs').rglob('*.aar')):
        try:
            with ZipFile(path) as archive:
                root = ET.fromstring(archive.read('AndroidManifest.xml'))
        except (KeyError, ET.ParseError) as error:
            raise ValueError(f'Cannot read AAR Android manifest: {path}') from error
        permissions.update(node.get(name) for node in root
                           if node.tag in {'uses-permission', 'uses-permission-sdk-23'}
                           and node.get(tools_node) not in {'remove', 'removeAll'})
    changed = False
    for path, root in manifests.items():
        modified = False
        for permission, feature in _FEATURES.items():
            if permission not in permissions:
                continue
            nodes = [node for node in root.findall('uses-feature') if node.get(name) == feature]
            if path != manifest and not nodes:
                continue
            node = nodes[0] if nodes else ET.Element('uses-feature', {name: feature})
            if not nodes:
                root.insert(0, node)
                modified = True
            for duplicate in nodes[1:]:
                root.remove(duplicate)
                modified = True
            if node.get(required) != 'false':
                node.set(required, 'false')
                modified = True
            # Override a library's hardware requirement during manifest merging.
            replace = f'{{{TOOLS}}}replace'
            attributes = [value.strip() for value in node.get(replace, '').split(',') if value.strip()]
            if 'android:required' not in attributes:
                node.set(replace, ','.join([*attributes, 'android:required']))
                modified = True
            if node.get(tools_node) in {'remove', 'removeAll'}:
                node.attrib.pop(tools_node)
                modified = True
        if modified:
            _write_manifest(path, root)
            changed = True
    return changed


def ensure_debug_index_manifest(project_dir, namespace):
    """The builder owns the complete debug page-index manifest."""
    debug = Path(project_dir) / 'app/src/debug'
    qualified = f'{namespace}.{DEBUG_INDEX}'
    sources = [path for path in debug.rglob(DEBUG_INDEX + '.*') if path.suffix in {'.kt', '.java'}]
    if len(sources) != 1:
        raise ValueError('Expected one Android debug page index implementation')
    from .kotlin_source import child, declaration_name, parse, text
    source = sources[0].read_text(encoding='utf-8')
    if sources[0].suffix == '.kt':
        root = parse(source)
        package = child(root, 'package_header')
        package_name = text(child(package, 'qualified_identifier')) if package else ''
        classes = {declaration_name(node) for node in root.named_children if node.type == 'class_declaration'}
    else:
        import re
        from .compose_utils import _compose_vm_mask
        masked = _compose_vm_mask(source)
        package = re.search(r'(?m)^\s*package\s+([\w.]+)\s*;', masked)
        package_name = package[1] if package else ''
        classes = set(re.findall(r'\bclass\s+(\w+)\b', masked))
    if package_name != namespace or DEBUG_INDEX not in classes:
        raise ValueError(f'Debug page index source does not declare {qualified}')
    root = ET.Element('manifest')
    app = ET.SubElement(root, 'application')
    activity = ET.SubElement(app, 'activity', {
        f'{{{ANDROID}}}name': qualified, f'{{{ANDROID}}}label': 'Prototype pages',
        f'{{{ANDROID}}}exported': 'true',
    })
    launch = ET.SubElement(activity, 'intent-filter')
    ET.SubElement(launch, 'action', {f'{{{ANDROID}}}name': 'android.intent.action.MAIN'})
    ET.SubElement(launch, 'category', {f'{{{ANDROID}}}name': 'android.intent.category.LAUNCHER'})
    path = debug / 'AndroidManifest.xml'
    ET.indent(root, space='    ')
    if path.exists() and ET.tostring(_read_manifest(path)) == ET.tostring(root):
        return False
    _write_manifest(path, root)
    return True


def validate_project_activity_declarations(project_dir, platform, namespace):
    """Resolve application-owned Activity names in every host source-set manifest."""
    import re
    from .compose_utils import _compose_vm_mask
    from .kotlin_source import child, declaration_name, parse, text

    app = Path(project_dir) / ('android/app' if platform == 'flutter' else 'app')
    types = set()
    for path in (app / 'src').rglob('*'):
        if path.suffix == '.kt':
            root = parse(path.read_text(encoding='utf-8'))
            package = child(root, 'package_header')
            package_name = text(child(package, 'qualified_identifier')) if package else ''
            types.update(f'{package_name}.{declaration_name(node)}' for node in root.named_children
                         if node.type == 'class_declaration' or (
                             node.type == 'ERROR' and any(token.type == 'class' for token in node.children)))
        elif path.suffix == '.java':
            masked = _compose_vm_mask(path.read_text(encoding='utf-8'))
            package = re.search(r'(?m)^\s*package\s+([\w.]+)\s*;', masked)
            if package:
                types.update(f'{package[1]}.{name}' for name in re.findall(r'\bclass\s+(\w+)\b', masked))
    missing = []
    for path in (app / 'src').rglob('AndroidManifest.xml'):
        root = _read_manifest(path)
        package = root.get('package') or namespace
        for node in root.findall('application/activity'):
            if node.get(f'{{{TOOLS}}}node') in {'remove', 'removeAll'}:
                continue
            name = node.get(f'{{{ANDROID}}}name', '')
            name = package + name if name.startswith('.') else package + '.' + name if '.' not in name else name
            if name.startswith(namespace + '.') and name not in types:
                missing.append(f'{path}: {name}')
    if missing:
        raise ValueError('Android manifests declare missing project Activities: ' + ', '.join(missing))
