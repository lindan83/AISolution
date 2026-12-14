"""Keep the configured Android application label through codegen and repairs."""

import xml.etree.ElementTree as ET
from pathlib import Path


def app_name_literal(appname):
    # Android's resource parser has its own quoting layer after XML decoding.
    value = str(appname).replace('\\', '\\\\').replace('"', '\\"')
    value = value.replace('\n', '\\n').replace('\r', '\\r').replace('\t', '\\t')
    return '"' + value + '"'


def _parse(source):
    return ET.fromstring(source, parser=ET.XMLParser(target=ET.TreeBuilder(insert_comments=True)))


def _is_app_name(node):
    return node.get('name') == 'app_name' and (node.tag == 'string' or
                                              (node.tag == 'item' and node.get('type') == 'string'))


def validate_app_name_files(files, appname):
    names = []
    for item in files:
        parts = Path(item['path']).parts
        if len(parts) < 3 or parts[-3:-1] != ('res', 'values') or not parts[-1].endswith('.xml'):
            continue
        for node in _parse(item['content']):
            if _is_app_name(node):
                names.append(node)
    if len(names) != 1 or names[0].text != app_name_literal(appname):
        raise ValueError('Framework-owned @string/app_name must exist exactly once with the configured appname')


def ensure_android_app_name(config, *, validate_only=False):
    if config.platform not in {'android', 'compose'}:
        return False
    values = Path(config.project_dir) / 'app/src/main/res/values'
    paths = sorted(values.glob('*.xml'))
    files = [{'path': path.as_posix(), 'content': path.read_text(encoding='utf-8')} for path in paths]
    if validate_only:
        validate_app_name_files(files, config.appname)
        return False
    target = values / 'strings.xml'
    trees = {path: _parse(path.read_text(encoding='utf-8')) for path in paths}
    trees.setdefault(target, ET.Element('resources'))
    changed = set()
    for path, root in trees.items():
        if root.tag != 'resources':
            raise ValueError(f'Invalid Android values resource: {path}')
        nodes = [node for node in root if _is_app_name(node)]
        if path == target and len(nodes) == 1 and nodes[0].text == app_name_literal(config.appname):
            continue
        for node in nodes:
            root.remove(node)
            changed.add(path)
        if path == target:
            node = ET.SubElement(root, 'string', name='app_name')
            node.text = app_name_literal(config.appname)
            changed.add(path)
    values.mkdir(parents=True, exist_ok=True)
    for path in changed:
        root = trees[path]
        ET.indent(root, space='    ')
        path.write_text(ET.tostring(root, encoding='unicode', xml_declaration=True) + '\n', encoding='utf-8')
    return bool(changed)
