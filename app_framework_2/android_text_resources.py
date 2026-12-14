"""Extract confirmed XML text attributes without changing layout or preview metadata."""

import html
import re
import xml.etree.ElementTree as ET
from pathlib import Path


ANDROID = 'http://schemas.android.com/apk/res/android'
APP = 'http://schemas.android.com/apk/res-auto'
TEXT_ATTRIBUTES = {'text', 'hint', 'title', 'subtitle', 'contentDescription', 'textOn', 'textOff',
                   'prompt', 'label', 'dialogTitle', 'summary', 'summaryOn', 'summaryOff',
                   'imeActionLabel', 'tooltipText', 'stateDescription', 'placeholderText',
                   'helperText', 'error', 'prefixText', 'suffixText'}


def is_xml_ui_resource(path):
    parts = Path(str(path).replace('\\', '/')).parts
    return any(part == 'res' and index + 1 < len(parts) and not parts[index + 1].startswith('values')
               for index, part in enumerate(parts)) and str(path).endswith('.xml')


def xml_text_attributes(source):
    # Validate the XML, then edit only attribute value spans so namespaces, comments
    # and layout formatting remain unchanged.
    ET.fromstring(source)
    namespaces = dict(re.findall(r'xmlns:([\w.-]+)\s*=\s*["\']([^"\']+)["\']', source))
    visible = re.sub(r'<!--[\s\S]*?-->|<!\[CDATA\[[\s\S]*?\]\]>',
                     lambda match: ' ' * len(match[0]), source)
    for tag in re.finditer(r'<(?![!?/])(?:[^<>"\']|"[^"]*"|\'[^\']*\')*>', visible):
        for match in re.finditer(r'([\w.:-]+)\s*=\s*(["\'])([\s\S]*?)\2', tag[0]):
            qualified = match[1].split(':', 1)
            prefix, name = qualified if len(qualified) == 2 else ('', qualified[0])
            if name not in TEXT_ATTRIBUTES or (prefix and namespaces.get(prefix) not in {ANDROID, APP}):
                continue
            value = html.unescape(match[3])
            if not value.strip() or value.lstrip().startswith(('@', '?')):
                continue
            start, end = tag.start() + match.start(3), tag.start() + match.end(3)
            yield start, end, value, match[1]


def replace_xml_text(source, collector):
    spans = list(xml_text_attributes(source))
    for start, end, value, _ in reversed(spans):
        key = collector.add_xml(value)
        source = source[:start] + '@string/' + key + source[end:]
    return source, bool(spans)


def seed_existing_strings(collector, files):
    from .app_builder2 import decode_source_string
    for item in files:
        parts = Path(item['path']).parts
        if len(parts) < 3 or parts[-3] != 'res' or not parts[-2].startswith('values') or not parts[-1].endswith('.xml'):
            continue
        root = ET.fromstring(item['content'])
        for node in root:
            key = node.get('name')
            if key:
                collector.used_keys.add(key)
            if node.tag == 'string' and key and parts[-2] == 'values' and len(node) == 0 and node.text is not None:
                value = node.text
                if value.startswith('"') and value.endswith('"'):
                    value = value[1:-1]
                collector.value_to_key.setdefault(decode_source_string(value), key)


def externalize_project_xml(config):
    from .app_builder2 import TextResourceCollector
    from .android_app_identity import app_name_literal
    if config.platform not in {'android', 'compose'}:
        return {'changedFiles': [], 'resourceCount': 0}
    project = Path(config.project_dir)
    paths = sorted((project / 'app/src').glob('*/res/**/*.xml'))
    files = [{'path': path.relative_to(project).as_posix(), 'content': path.read_text(encoding='utf-8')}
             for path in paths]
    collector = TextResourceCollector()
    seed_existing_strings(collector, files)
    changed = []
    pending = []
    for path, item in zip(paths, files):
        if is_xml_ui_resource(item['path']):
            source, modified = replace_xml_text(item['content'], collector)
            if modified:
                pending.append((path, source))
                changed.append(item['path'])
    if collector.key_to_value:
        target = project / 'app/src/main/res/values/strings_gen.xml'
        root = ET.fromstring(target.read_text(encoding='utf-8')) if target.is_file() else ET.Element('resources')
        for key, value in sorted(collector.key_to_value.items()):
            node = ET.SubElement(root, 'string', name=key)
            if '%' in value:
                node.set('formatted', 'false')
            node.text = app_name_literal(value)
        ET.indent(root, space='    ')
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(ET.tostring(root, encoding='unicode', xml_declaration=True) + '\n', encoding='utf-8')
    for path, source in pending:
        path.write_text(source, encoding='utf-8')
    return {'changedFiles': changed, 'resourceCount': len(collector.key_to_value)}
