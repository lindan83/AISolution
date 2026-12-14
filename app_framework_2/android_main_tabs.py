"""Materialize one Android host for a repeated, document-backed bottom navigation."""

import json
import re
from pathlib import Path
import xml.etree.ElementTree as ET

from .android_ui_rules import _write
from .kotlin_source import callee, functions, parse, text, walk
from .native_navigation import android_page_activities


_MARKER = '// Builder-owned primary-tab Activity delegate.'
_ANDROID = '{http://schemas.android.com/apk/res/android}'


def _group(navigation):
    routes = {}
    for action in navigation.get('actions', []):
        targets = {target['screen'] for target in action.get('targets', []) if target.get('type') == 'page'}
        controls = action.get('triggerElementIds', [])
        if action.get('routeType') == 'replaceRoot' and len(targets) == len(controls) == 1:
            routes.setdefault(action['screen'], {})[controls[0]] = next(iter(targets))
    for owner, controls in routes.items():
        pages = set(controls.values())
        if len(pages) > 1 and owner in pages and all(set(routes.get(page, {}).values()) == pages for page in pages):
            return controls
    return {}


def _navigation_bar(root, controls):
    nodes = {node.get(_ANDROID + 'id', '').removeprefix('@+id/'): node for node in root.iter()}
    if not set(controls) <= nodes.keys():
        return None
    parents = {child: parent for parent in root.iter() for child in parent}
    ancestor = nodes[next(iter(controls))]
    while ancestor in parents:
        ancestor = parents[ancestor]
        if all(nodes[name] in list(ancestor.iter()) for name in controls):
            return ancestor
    return None


def _fragment_source(source, old_name, state_type, namespace, callback, bar_id, tab_ids):
    create, = [fn for fn in functions(source) if fn['name'] == 'onCreate']
    body = source[create['open'] + 1:create['end']]
    body = re.sub(r'\bsuper\.onCreate\([^\n]*\)', '', body, count=1)
    if callback:
        body = f'''
        {callback} = {{ request ->
            (requireActivity() as {namespace}.builder2.MainTabsActivity).openPage(
                request.destination, request.inputs, request.routeType.name == "REPLACE_ROOT")
        }}
''' + body
    source = source[:create['start']] + 'fun createPage(savedInstanceState: Bundle?) {' + body + source[create['end']:]
    source = source.replace('import androidx.activity.viewModels', 'import androidx.fragment.app.viewModels')
    source = source.replace(f'class {old_name}', f'class {old_name}Fragment', 1)
    source = re.sub(r'(:\s*)\w+<' + re.escape(state_type) + r'>\(\)',
                    rf'\g<1>{namespace}.builder2.MainTabPage<{state_type}>()', source, count=1)
    declaration = re.search(r'class\s+' + re.escape(old_name + 'Fragment') + r'[^\{]+\{', source)
    source = (source[:declaration.end()] + f'\n    override val navigationBarId = {namespace}.R.id.{bar_id}\n'
              + f'    override val navigationIds = intArrayOf({tab_ids})\n'
              + source[declaration.end():])
    raw = source.encode('utf-8')
    edits = []
    for node in walk(parse(source)):
        if node.type != 'this_expression':
            continue
        parent = node.parent
        if parent.type != 'value_argument':
            continue
        call = parent.parent.parent
        name = text(callee(call)).rsplit('.', 1)[-1] if call.type == 'call_expression' else ''
        if name not in {'observe', 'addCallback'}:
            edits.append((node.start_byte, node.end_byte, b'requireContext()'))
    for start, end, replacement in reversed(edits):
        raw = raw[:start] + replacement + raw[end:]
    return raw.decode('utf-8')


def materialize_android_main_tabs(project_dir, namespace, navigation):
    project = Path(project_dir)
    controls = _group(navigation)
    if not controls:
        return False
    sources = [{'path': path.relative_to(project).as_posix(), 'content': path.read_text(encoding='utf-8')}
               for path in (project / 'app/src/main').rglob('*.kt')]
    entries = android_page_activities(sources, {'pages': list(dict.fromkeys(controls.values()))})
    if any(_MARKER in item['content'] for item in sources):
        return False
    layouts = {''.join(part[:1].upper() + part[1:] for part in path.stem.split('_')) + 'Binding': path
               for path in (project / 'app/src/main/res/layout').glob('*.xml')}
    page_sources = []
    for page, qualified in entries.items():
        page_controls = {
            control: next(iter(targets))
            for action in navigation.get('actions', []) if action.get('screen') == page
            and action.get('routeType') == 'replaceRoot'
            and len(targets := {target['screen'] for target in action.get('targets', []) if target.get('type') == 'page'}) == 1
            for control in action.get('triggerElementIds', [])
            if next(iter(targets)) in controls.values()
        }
        name = qualified.rsplit('.', 1)[-1]
        item, = [item for item in sources if re.search(r'\bclass\s+' + re.escape(name) + r'\b', item['content'])]
        source = item['content']
        binding = re.search(r'\b(\w+Binding)\.inflate\(', source)
        if binding is None or binding[1] not in layouts:
            raise ValueError(f'Primary tab must expose its ViewBinding layout: {page}')
        root = ET.parse(layouts[binding[1]]).getroot()
        bar = _navigation_bar(root, page_controls)
        if bar is None or not bar.get(_ANDROID + 'id'):
            raise ValueError(f'Primary tab has no declared navigation container: {page}')
        page_sources.append((page, qualified, item, bar, page_controls))
    reference = next(item for item in page_sources if set(controls) <= {
        node.get(_ANDROID + 'id', '').removeprefix('@+id/') for node in item[3]
    })
    order = [node.get(_ANDROID + 'id', '').removeprefix('@+id/') for node in reference[3]]
    order = [name for name in order if name in controls]
    pages = [controls[name] for name in order]
    if len(pages) != len(controls):
        raise ValueError('Primary navigation layout order is ambiguous')
    package = namespace + '.builder2'
    base = None
    renderer = None
    factories = []
    for page, qualified, item, bar, page_controls in page_sources:
        name = qualified.rsplit('.', 1)[-1]
        source = item['content']
        header = re.search(r'\bclass\s+' + re.escape(name) + r'\s*:\s*(\w+)<([^>]+)>\(\)', source)
        if header is None:
            raise ValueError(f'Primary page must expose a typed render contract: {qualified}')
        base_import = re.search(r'(?m)^import\s+([\w.]+\.' + header[1] + r')\s*$', source)
        if base_import is None:
            raise ValueError(f'Primary page base class import is missing: {qualified}')
        base = base_import[1]
        callback = re.search(r'(?m)^\s*var\s+(\w+)\s*:\s*\(\(PageNavigation\)', source)
        bar_id = bar.get(_ANDROID + 'id').removeprefix('@+id/')
        tab_ids = ','.join(namespace + '.R.id.' + next(control for control, target in page_controls.items() if target == page)
                           for page in pages)
        fragment = _fragment_source(source, name, header[2], namespace, callback[1] if callback else None, bar_id, tab_ids)
        path = project / item['path']
        fragment_path = path.with_name(name + 'Fragment.kt')
        fragment_path.write_text(fragment, encoding='utf-8')
        factories.append(f'{pages.index(page)} -> {qualified}Fragment()')
        imports = source[:source.index('class ' + name)]
        page_id = re.search(r'(?m)^\s*override val pageId[^\n]+', source)[0].strip()
        properties = re.findall(r'(?m)^\s*var\s+\w+\s*:[^\n]+', source)
        path.write_text(_MARKER + '\n' + imports + f'''
class {name} : {header[1]}<{header[2]}>() {{
    {page_id}
    {chr(10).join(properties)}
    override fun render(state: {header[2]}) = Unit
    override fun onCreate(state: Bundle?) {{
        super.onCreate(state)
        startActivity(android.content.Intent(this, {package}.MainTabsActivity::class.java)
            .putExtras(intent).putExtra("primaryPage", pageId)
            .addFlags(android.content.Intent.FLAG_ACTIVITY_CLEAR_TOP or android.content.Intent.FLAG_ACTIVITY_SINGLE_TOP))
        finish()
    }}
}}
''', encoding='utf-8')
    for item in sources:
        if re.search(r'\binterface\s+PageRenderer\b', item['content']):
            renderer = re.search(r'(?m)^package\s+([\w.]+)', item['content'])[1] + '.PageRenderer'
            break
    if renderer is None:
        raise ValueError('Primary tabs need their declared PageRenderer interface')
    template = (Path(__file__).parent / 'resources/android_main_tabs.kt.txt').read_text()
    values = {
        'PACKAGE': package, 'RENDERER': renderer, 'ACTIVITY_BASE': base,
        'BASE_SIMPLE': base.rsplit('.', 1)[-1],
        'PAGES': ','.join(json.dumps(page) for page in pages),
        'CONTENT_ID': namespace + '.R.id.builder2_primary_content',
        'FACTORIES': '; '.join(factories),
        'DESTINATIONS': ','.join(json.dumps(page) + ' to ' + json.dumps(activity)
                                 for page, activity in android_page_activities(sources, navigation).items()),
        'CONFIRM_BACK': str(navigation.get('homeBack', {}).get('mode') == 'confirm_exit').lower(),
        'BACK_MESSAGE': f'getString({namespace}.R.string.builder2_main_exit)',
    }
    host = re.sub(r'__(\w+)__', lambda match: values[match[1]], template)
    output = project / 'app/src/main/java' / package.replace('.', '/')
    output.mkdir(parents=True, exist_ok=True)
    (output / 'MainTabsActivity.kt').write_text(host, encoding='utf-8')
    resources = ET.Element('resources')
    ET.SubElement(resources, 'item', {'name': 'builder2_primary_content', 'type': 'id'})
    ET.SubElement(resources, 'string', {'name': 'builder2_main_exit'}).text = 'Press again to exit the program'
    _write(project / 'app/src/main/res/values/builder2_main_tabs.xml', resources)
    manifest = project / 'app/src/main/AndroidManifest.xml'
    tree = ET.parse(manifest)
    ET.SubElement(tree.find('application'), 'activity', {
        _ANDROID + 'name': package + '.MainTabsActivity', _ANDROID + 'exported': 'false',
    })
    _write(manifest, tree.getroot())
    gradle = project / 'app/build.gradle.kts'
    content = gradle.read_text()
    if 'androidx.fragment:fragment-ktx' not in content:
        gradle.write_text(content + '\ndependencies { implementation("androidx.fragment:fragment-ktx:1.8.5") }\n')
    return True
