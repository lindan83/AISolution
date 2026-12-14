"""Read interaction-document design sources without PRD/HTML manifest sidecars.

The normalized inventory is internal/output metadata, never an input authority.
HTML is projected in memory by state; original CSS and SVG definitions are retained.
"""

import copy
import json
import re
from collections import defaultdict
from html.parser import HTMLParser
from pathlib import Path
from urllib.parse import unquote, urlsplit

DOCUMENT_FILE = 'interaction_document.json'
INPUT_VERSION = 'interaction-source-v2'


def document_local_config(document, *, appid=None, required_country_dial_code=False):
    """Prefer document values and resolve a bundled fallback for an app build."""
    from .common_utils import read_app_local_config
    values = document.get('localConfig', {})
    if not isinstance(values, dict):
        raise ValueError('interaction_document.json.localConfig must be an object')
    application = document.get('application', {})
    if not isinstance(application, dict):
        raise ValueError('interaction_document.json.application must be an object')
    configuration = application.get('configuration', {})
    if not isinstance(configuration, dict):
        raise ValueError('application.configuration must be an object')
    required = configuration.get('requiredKeys', [])
    if not isinstance(required, list) or any(k != 'countryDialCode' for k in required):
        raise ValueError('Unsupported application.configuration.requiredKeys')
    return read_app_local_config(
        values=values, appid=appid, phone_country_code=application.get('phoneCountryCode'),
        required_country_dial_code=required_country_dial_code or 'countryDialCode' in required,
    )


def read_interaction_local_config(root, *, appid=None, required_country_dial_code=False):
    path = source_file(root, DOCUMENT_FILE, {'.json'})
    document = json.loads(path.read_text(encoding='utf-8'))
    if not isinstance(document, dict):
        raise ValueError('Interaction document must be an object')
    return document_local_config(document, appid=appid, required_country_dial_code=required_country_dial_code)


def source_file(root, value, suffixes=None):
    """Resolve current paths and the documented old working/ prefix, within root."""
    root = Path(root).resolve()
    if not isinstance(value, str) or not value or '\\' in value:
        raise ValueError(f'Invalid interaction source path: {value!r}')
    url = urlsplit(value)
    if url.scheme or url.netloc or Path(unquote(url.path)).is_absolute():
        raise ValueError(f'Interaction source must be a local relative path: {value}')
    relative = unquote(url.path)
    candidates = [relative]
    if relative.startswith('working/'):
        candidates.append(relative[len('working/'):])
    for candidate in candidates:
        path = (root / candidate).resolve()
        if not path.is_relative_to(root):
            raise ValueError(f'Interaction source escapes design directory: {value}')
        if path.is_file():
            if suffixes and path.suffix.lower() not in suffixes:
                raise ValueError(f'Unexpected interaction source type: {value}')
            return path
    raise ValueError(f'Interaction source missing: {value}')


def read_dependent_option_catalogs(document, root):
    """Extract two-level option data from field-declared JSON selectors."""
    fields = document.get('fields', [])
    catalogs = []
    arrays = r'[A-Za-z_]\w*(?:\.[A-Za-z_]\w*)*'
    fields_projection = r'\{\s*id\s*,\s*name\s*\}'
    child_selector = re.compile(rf'({arrays})\[[^\]]+\]\.({arrays})\[\]\.{fields_projection}')

    def read_options(value, path):
        for key in path.split('.'):
            value = value.get(key) if isinstance(value, dict) else None
        if not isinstance(value, list) or not value:
            raise ValueError(f'Missing or empty option list {path!r}')
        ids = set()
        for row in value:
            if not isinstance(row, dict):
                raise ValueError(f'Invalid option record in {path!r}')
            key, name = row.get('id'), row.get('name')
            if type(key) is int:
                key = str(key)
            if (not isinstance(key, str) or not key.strip() or key in ids
                    or not isinstance(name, str) or not name.strip()):
                raise ValueError(f'Missing name, invalid ID or duplicate option ID in {path!r}: {key!r}')
            ids.add(key)
            yield key, name, row

    sources = {}
    for field in fields:
        selector = child_selector.fullmatch(str(field.get('optionsSource', '')))
        if not selector:
            continue
        catalog = {'screenId': field['screenId'], 'field': field['field'], 'elementId': field['elementId']}
        if not field.get('dataSource'):
            catalogs.append(dict(catalog, dataSource=None, options=[]))
            continue
        parent_array, child_array = selector.groups()
        path = source_file(root, field['dataSource'], {'.json'})
        parents = [candidate for candidate in fields
                   if candidate.get('screenId') == field.get('screenId')
                   and candidate.get('dataSource') == field['dataSource']
                   and re.fullmatch(re.escape(parent_array) + r'\[\]\.' + fields_projection,
                                    str(candidate.get('optionsSource', '')))]
        if len(parents) != 1:
            raise ValueError(f"{field['dataSource']}: {field['field']} requires one parent field for {parent_array}")
        try:
            if path not in sources:
                sources[path] = json.loads(path.read_text(encoding='utf-8-sig'))
            options = [{'id': key, 'name': name, 'children': [
                {'id': child_id, 'name': child_name}
                for child_id, child_name, _ in read_options(row, child_array)
            ]} for key, name, row in read_options(sources[path], parent_array)]
        except (OSError, ValueError) as error:
            raise ValueError(f"{field['dataSource']} ({field['field']}): {error}") from error
        catalogs.append(dict(catalog, parentField=parents[0]['field'],
                             dataSource=path.relative_to(Path(root).resolve()).as_posix(), options=options))
    return catalogs


def dependent_option_resets(fields, catalogs):
    """Map each picker to all of its downstream pickers on the same form."""
    parents = {(row['screenId'], row['field']): row['parentField']
               for row in catalogs if row.get('parentField')}
    paths = defaultdict(list)
    nested = []
    for field in fields:
        selector = field.get('optionsSource') or ''
        if not re.search(r'\.\{\s*id\s*,\s*name\s*\}$', selector):
            continue
        path = selector.rsplit('.', 1)[0]
        prefix = (field['screenId'], field.get('dataSource'))
        paths[prefix + (re.sub(r'\[[^\]]*\]', '[]', path),)].append(field['field'])
        selected = list(re.finditer(r'\[[^\]]+\]', path))
        if selected:
            parent_path = re.sub(r'\[[^\]]*\]', '[]', path[:selected[-1].end()])
            nested.append((field, prefix + (parent_path,)))
    for field, parent_path in nested:
        candidates = paths[parent_path]
        if len(candidates) == 1:
            parents.setdefault((field['screenId'], field['field']), candidates[0])

    children = defaultdict(set)
    for (screen, child), parent in parents.items():
        children[screen, parent].add(child)
    result = {}
    for screen, parent in children:
        descendants = set()
        pending = list(children[screen, parent])
        while pending:
            field = pending.pop()
            if field == parent:
                raise ValueError(f'Cyclic option dependency on {screen}/{parent}')
            if field not in descendants:
                descendants.add(field)
                pending.extend(children.get((screen, field), ()))
        result.setdefault(screen, {})[parent] = sorted(descendants)
    return result




def render_compose_otp_registration_scene(namespace, navigation):
    if not any(action.get('authenticationRole') == 'registrationCheck' for action in navigation.get('actions', [])):
        return None
    package = f'{namespace}.authdata'
    return {
        'path': f'app/src/main/java/{package.replace(".", "/")}/OtpRegistrationScene.kt',
        'content': f'''package {package}

internal fun otpSceneForRegistration(registerFlag: Boolean?): String? = when (registerFlag) {{
    true -> "login"
    false -> "register"
    null -> null
}}

internal class OtpDeliveryRejected(val serverMessage: String) : Exception(serverMessage)
''',
    }


def render_compose_persisted_login(namespace):
    package = f'{namespace}.authdata'
    return {'path': f'app/src/main/java/{package.replace(".", "/")}/PersistedLogin.kt',
            'content': f'''package {package}

import androidx.compose.runtime.staticCompositionLocalOf

internal val LocalPersistedLogin = staticCompositionLocalOf<() -> Boolean> {{ {{ false }} }}
'''}


def render_compose_home_back(namespace, navigation):
    if not navigation.get('homeBack'):
        return None
    package = f'{namespace}.navigation'
    return {
        'path': f'app/src/main/java/{package.replace(".", "/")}/HomeBackHandler.kt',
        'content': f'''package {package}

import android.app.Activity
import android.content.ContextWrapper
import android.os.SystemClock
import android.widget.Toast
import androidx.activity.compose.BackHandler
import androidx.compose.runtime.Composable
import androidx.compose.runtime.DisposableEffect
import androidx.compose.runtime.remember
import androidx.compose.ui.platform.LocalContext

internal class HomeBackConfirmation {{
    private var promptedAt: Long? = null

    fun shouldExit(nowMs: Long): Boolean {{
        val lastPrompt = promptedAt
        val confirmed = lastPrompt != null && nowMs - lastPrompt in 0L..{HOME_BACK_CONFIRMATION_MS}L
        promptedAt = if (confirmed) null else nowMs
        return confirmed
    }}
}}

@Composable
internal fun HomeBackHandler(confirmationMessage: String?, enabled: Boolean = true) {{
    val context = LocalContext.current
    val activity = remember(context) {{
        generateSequence(context) {{ (it as? ContextWrapper)?.baseContext }}
            .filterIsInstance<Activity>()
            .firstOrNull()
    }}
    val confirmation = remember(activity, enabled, confirmationMessage) {{ HomeBackConfirmation() }}
    val activeToast = remember(confirmation) {{ arrayOfNulls<Toast>(1) }}
    DisposableEffect(confirmation) {{
        onDispose {{ activeToast[0]?.cancel() }}
    }}
    BackHandler(enabled = enabled && activity != null) {{
        activeToast[0]?.cancel()
        if (confirmationMessage == null || confirmation.shouldExit(SystemClock.elapsedRealtime())) {{
            activity?.finishAffinity()
        }} else {{
            activeToast[0] = Toast.makeText(context.applicationContext, confirmationMessage, Toast.LENGTH_SHORT)
                .also {{ it.show() }}
        }}
    }}
}}
''',
    }


class Node:
    def __init__(self, tag='', attrs=(), opening=''):
        self.tag, self.attrs, self.opening = tag, dict(attrs), opening
        self.children = []

    def walk(self):
        yield self
        for child in self.children:
            if isinstance(child, Node):
                yield from child.walk()

    def render(self, omit=()):
        if self.tag in omit:
            return ''
        contents = ''.join(c.render(omit) if isinstance(c, Node) else c for c in self.children)
        closing = f'</{self.tag}>' if self.tag and self.tag not in Dom.VOID and not self.opening.rstrip().endswith('/>') else ''
        return self.opening + contents + closing


class Dom(HTMLParser):
    VOID = {'area', 'base', 'br', 'col', 'embed', 'hr', 'img', 'input', 'link', 'meta',
            'param', 'source', 'track', 'wbr'}

    def __init__(self, code):
        super().__init__(convert_charrefs=False)
        self.root = Node()
        self.stack = [self.root]
        self.feed(code)

    def handle_starttag(self, tag, attrs):
        node = Node(tag, attrs, self.get_starttag_text())
        self.stack[-1].children.append(node)
        if tag not in self.VOID:
            self.stack.append(node)

    def handle_startendtag(self, tag, attrs):
        self.handle_starttag(tag, attrs)
        if tag not in self.VOID:
            self.handle_endtag(tag)

    def handle_endtag(self, tag):
        for index in range(len(self.stack) - 1, 0, -1):
            if self.stack[index].tag == tag:
                self.stack = self.stack[:index]
                break

    def handle_data(self, value):
        self.stack[-1].children.append(value)

    def handle_entityref(self, value):
        self.handle_data('&' + value + ';')

    def handle_charref(self, value):
        self.handle_data('&#' + value + ';')

    def handle_comment(self, value):
        self.handle_data('<!--' + value + '-->')

    def state(self, view):
        # State identity comes from JSON, not folder names or numeric PRD prefixes.
        state_id = view['stateId']
        selector = view.get('uiRef', {}).get('stateSelector', '')
        selected_id = re.search(r'\[id=["\']([^"\']+)["\']\]', selector)
        matches = [n for n in self.root.walk() if n.attrs.get('data-state') == state_id
                   and (not selected_id or n.attrs.get('id') == selected_id[1])]
        # Nested checkboxes also use data-state. A view must identify its root by ID.
        identified = [n for n in matches if n.attrs.get('id') == state_id]
        if identified:
            matches = identified
        if not matches and not selector:
            matches = [n for n in self.root.walk() if n.attrs.get('id') == state_id]
        if not matches:
            # Standalone exports may preserve a legacy HTML state name or omit it.
            # Accept a unique explicit root for the supported simple selectors.
            attribute = r'\[([\w-]+)=["\']([^"\']+)["\']\]'
            simple = re.fullmatch(r'([\w-]+)((?:' + attribute + r')*)', selector)
            if simple:
                attributes = re.findall(attribute, simple[2])
                matches = [n for n in self.root.walk() if n.tag == simple[1]
                           and all(n.attrs.get(key) == value for key, value in attributes)]
        if len(matches) != 1:
            raise ValueError(f'Expected one HTML state root for {view["id"]}: {state_id}')
        return matches[0]


def project_html(dom, view, overlay_sections=None):
    """Select a state or overlay while retaining CSS and out-of-state SVG defs."""
    state = dom.state(view)
    selected = [state]
    if overlay_sections is not None:
        selected = [n for n in state.walk() if n.attrs.get('data-section-id') in overlay_sections]
        # closed-* component views are caller snapshots, not additional components.
        if not selected:
            return ''
    selected_nodes = {id(n) for selected_root in selected for n in selected_root.walk()}
    defs = [n for n in dom.root.walk() if n.tag == 'defs' and id(n) not in selected_nodes]
    unique_defs = dict.fromkeys(n.render() for n in defs)
    head = next((n.render(('script',)) for n in dom.root.walk() if n.tag == 'head'), '<head></head>')
    body = next((n for n in dom.root.walk() if n.tag == 'body'), Node('body', opening='<body>'))
    symbols = ('<svg aria-hidden="true" style="position:absolute;width:0;height:0;overflow:hidden">' +
               ''.join(unique_defs) + '</svg>') if unique_defs else ''
    # Shade siblings are presentational parts of an overlay, never business controls.
    shades = [n for n in state.walk() if overlay_sections is not None and
              any('shade' in c or 'backdrop' in c for c in n.attrs.get('class', '').split())]
    contents = ''.join(n.render(('script',)) for n in shades + selected)
    return '<!DOCTYPE html><html lang="en">' + head + body.opening + symbols + contents + '</body></html>'


def _unique(records, key, label):
    result = {}
    if not isinstance(records, list):
        raise ValueError(f'Interaction document {label} must be an array')
    for record in records:
        value = record.get(key) if isinstance(record, dict) else None
        if not isinstance(value, str) or not value or value in result:
            raise ValueError(f'Missing/duplicate {label} identity: {value}')
        result[value] = record
    return result


def _classification(page, layers):
    explicit = page.get('type')
    if explicit in ('page', 'component'):
        return explicit, 'explicit type'
    level = page.get('hierarchyLevel')
    layer = str(layers.get(level, '')).lower()
    if page.get('callingPages') and (level in (3, 4) or any(
            term in layer for term in ('dialog', 'sheet', 'overlay', '浮层', '提示'))):
        return 'component', 'hierarchy layer and callingPages'
    if level == 1:
        return 'page', 'business page hierarchy layer'
    raise ValueError(f'Page/component classification unresolved: {page["screenId"]}; '
                     'supply type or consistent hierarchyLevel/callingPages')


def load_interaction_design(root, *, appid=None):
    from .kyc_options import read_kyc_form_data

    root = Path(root).resolve()
    document_path = source_file(root, DOCUMENT_FILE, {'.json'})
    document = json.loads(document_path.read_text(encoding='utf-8'))
    if not isinstance(document, dict):
        raise ValueError('Interaction document must be an object')
    local_config = document_local_config(document, appid=appid)
    dependent_options = read_dependent_option_catalogs(document, root)
    kyc_form_data = read_kyc_form_data(document, root, appid or root.name)
    pages = _unique(document.get('pages'), 'screenId', 'pages')
    views = _unique(document.get('stateViews'), 'id', 'stateViews')
    interactions = _unique(document.get('interactions'), 'id', 'interactions')
    from .main_container import read_main_container, split_navigation_html
    main_container = read_main_container(document)
    tab_pages = {tab['screenId'] for tab in main_container['tabs']} if main_container else set()
    navigation_references = []
    layers = {l.get('level'): l.get('name', '') for l in document.get('architecture', {}).get('layers', [])}
    paths, state_paths, doms, layouts, items, by_screen = {}, {}, {}, {}, [], defaultdict(list)
    layout_paths = {}
    for view in views.values():
        if view.get('screenId') not in pages or not isinstance(view.get('stateId'), str):
            raise ValueError(f'Unknown screen/state in stateViews: {view["id"]}')
        by_screen[view['screenId']].append(view)
    prd_aliases = {}
    elements = {}
    for screen_id, page in pages.items():
        if not re.fullmatch(r'[A-Za-z0-9][A-Za-z0-9_-]*', screen_id):
            raise ValueError(f'Unsafe screenId: {screen_id}')
        prd_id = page.get('prdId')
        if prd_id:
            if prd_id in prd_aliases:
                raise ValueError(f'Duplicate PRD identity: {prd_id}')
            prd_aliases[prd_id] = screen_id
        path = source_file(root, page.get('htmlPath') or page.get('uiRef', {}).get('file'), {'.html', '.htm'})
        paths[screen_id] = path
        layout_ref = page.get('layoutPath')
        layout_path = (
            source_file(root, layout_ref, {'.json'}) if layout_ref is not None
            else path.parent / 'screen_layout.draft.json'
        )
        if layout_path.is_file():
            layout_paths[screen_id] = layout_path
            layouts[screen_id] = json.loads(layout_path.read_text(encoding='utf-8'))
        screen_views = by_screen[screen_id]
        if not screen_views or len({v['stateId'] for v in screen_views}) != len(screen_views):
            raise ValueError(f'Missing/duplicate states for {screen_id}')
        if page.get('stateViewIds') is not None and set(page['stateViewIds']) != {v['id'] for v in screen_views}:
            raise ValueError(f'Page stateViewIds mismatch: {screen_id}')
        layout = layouts.get(screen_id, {})
        if layout.get('screen', {}).get('screenId', screen_id) != screen_id:
            raise ValueError(f'Layout screen identity mismatch: {screen_id}')
        if layout.get('states') and {s.get('id') for s in layout['states']} != {v['stateId'] for v in screen_views}:
            raise ValueError(f'Layout state identity mismatch: {screen_id}')
        for view in screen_views:
            ref = view.get('uiRef', {}).get('file')
            state_path = source_file(root, ref, {'.html', '.htm'}) if ref is not None else path
            state_paths[view['id']] = state_path
            if state_path not in doms:
                doms[state_path] = Dom(state_path.read_text(encoding='utf-8'))
            node = doms[state_path].state(view)
            elements[view['id']] = {n.attrs['data-element-id'] for n in node.walk()
                                    if n.attrs.get('data-element-id')}
            for ref in view.get('elementRefs', []):
                if ref.get('elementId') not in elements[view['id']]:
                    raise ValueError(f'State element missing: {view["id"]}/{ref.get("elementId")}')
        type_, reason = _classification(page, layers)
        overlay_sections = [s['sectionId'] for s in page.get('sections', []) if s.get('level', 0) >= 3]
        if type_ == 'component' and not overlay_sections:
            # Explicit standalone components can use their whole root.
            if page.get('type') != 'component':
                raise ValueError(f'Component overlay sections missing: {screen_id}')
            overlay_sections = None
        item = {'id': screen_id, 'name': page.get('name', screen_id), 'type': type_,
                'common': False, 'classificationReason': reason, 'prdSections': [prd_id] if prd_id else [],
                'module': page.get('module', ''), 'purpose': page.get('purpose', ''),
                'states': [], 'sourcePage': page}
        for view in screen_views:
            state_path = state_paths[view['id']]
            projected = project_html(doms[state_path], view, overlay_sections if type_ == 'component' else None)
            if screen_id in tab_pages:
                projected, navigation_html = split_navigation_html(projected, main_container)
                if not any(reference['screenId'] == screen_id for reference in navigation_references):
                    navigation_references.append({'screenId': screen_id, 'stateId': view['stateId'],
                                                  'htmlContent': navigation_html,
                                                  'relativeHtmlPath': state_path.relative_to(root).as_posix()})
            item['states'].append({'name': view['stateId'], 'relativeHtmlPath': state_path.relative_to(root).as_posix(),
                                   'description': view.get('description', ''), 'stateViewId': view['id'],
                                   'stateSelector': view.get('uiRef', {}).get('stateSelector', ''),
                                   'htmlContent': projected, 'callerSnapshot': type_ == 'component' and not projected})
        items.append(item)
    for interaction in interactions.values():
        if interaction.get('routeType', 'push') not in ('push', 'replace', 'replaceRoot', 'pop', 'restoreCaller'):
            raise ValueError(f'Invalid routeType: {interaction["id"]}')
        if interaction.get('execution', 'host_callback') not in ('local', 'host_callback'):
            raise ValueError(f'Invalid execution: {interaction["id"]}')
        if 'mode' in interaction and interaction['mode'] not in ('all', 'ui-walkthrough', 'external-business'):
            raise ValueError(f'Invalid mode: {interaction["id"]}')
        if (interaction.get('implementationStatus') == 'external-business-only' and
                (interaction.get('execution') == 'local' or interaction.get('mode', 'external-business') != 'external-business')):
            raise ValueError(f'Production action must use external-business/host_callback: {interaction["id"]}')
        delay = interaction.get('delayMs')
        if delay is not None and (type(delay) is not int or delay < 0):
            raise ValueError(f'Invalid delayMs: {interaction["id"]}')
        for key in ('source', 'target'):
            for state_id in interaction.get(key, []):
                if state_id not in views:
                    raise ValueError(f'Unknown interaction {key}: {interaction["id"]}/{state_id}')
        for ref in interaction.get('triggerUiRefs', []):
            candidates = [v for v in by_screen.get(ref.get('screenId'), []) if v['stateId'] == ref.get('stateId')]
            if len(candidates) != 1 or ref.get('elementId') not in elements[candidates[0]['id']]:
                raise ValueError(f'Trigger element missing: {interaction["id"]}/{ref.get("elementId")}')
        for element_id in interaction.get('triggerElementIds', []):
            if interaction.get('source') and not any(element_id in elements[s] for s in interaction['source']):
                raise ValueError(f'Interaction element missing: {interaction["id"]}/{element_id}')
    item_by_id = {i['id']: i for i in items}
    for item in items:
        if item['type'] != 'component':
            continue
        owners = []
        declared = []
        for caller in item['sourcePage'].get('callingPages', []):
            # A suffix such as （触发时机待确认） qualifies the relation; retain it.
            alias = re.split(r'[（(\s]', str(caller), maxsplit=1)[0]
            owner_id = prd_aliases.get(alias, alias)
            if owner_id not in item_by_id or item_by_id[owner_id]['type'] != 'page':
                raise ValueError(f'Unknown component caller: {item["id"]}/{caller}')
            declared.append(owner_id)
        for owner_id in declared:
            links = [i for i in interactions.values() if i.get('implementationStatus') != 'local-state-preview'
                     and any(views[s]['screenId'] == item['id'] for s in i.get('target', []))
                     and any(views[s]['screenId'] == owner_id for s in i.get('source', []))]
            if not links:
                owners.append({'pageId': owner_id, 'pageStates': [s['name'] for s in item_by_id[owner_id]['states']],
                               'trigger': {'kind': 'businessEvent', 'status': 'needsConfirmation'},
                               'pendingConfirmation': ['Component opening event/timing is not defined']})
            for link in links:
                states = [views[s]['stateId'] for s in link['source'] if views[s]['screenId'] == owner_id]
                for element_id in link.get('triggerElementIds', []) or [None]:
                    valid = [state for state in states if element_id is None or any(
                        v['stateId'] == state and element_id in elements[v['id']] for v in by_screen[owner_id])]
                    if valid:
                        owners.append({'pageId': owner_id, 'pageStates': valid,
                                       'trigger': {'kind': 'element' if element_id else 'businessEvent',
                                                   'elementId': element_id, 'event': link.get('eventType'),
                                                   'condition': link.get('guard', ''),
                                                   'status': 'confirmed' if link.get('boundary') == '确定' else 'needsConfirmation'},
                                       'interactionId': link['id']})
        item['owners'] = owners
        if not owners:
            item.update(ownershipStatus='unresolved', pendingConfirmation=['No declared component owner'])
    manifest = {'schemaVersion': 1, 'kind': 'interaction_design_inventory', 'inputVersion': INPUT_VERSION,
                'inputSource': DOCUMENT_FILE, 'pathBase': '.', 'items': items, 'issues': [],
                'pendingConfirmation': document.get('pendingProductConfirmation', []), 'missingDesigns': [],
                'statistics': {'pageCount': sum(i['type'] == 'page' for i in items),
                               'componentCount': sum(i['type'] == 'component' for i in items),
                               'htmlFileCount': len(set(paths.values()) | set(state_paths.values())), 'stateCount': len(views),
                               'interactionCount': len(interactions)}}
    if main_container:
        from .app_builder2 import read_html_resources
        from .main_container import prepare_navigation_reference
        for reference in navigation_references:
            resources = read_html_resources(root / reference['relativeHtmlPath'], root)
            reference['htmlContent'], reference['localResources'] = prepare_navigation_reference(
                reference['htmlContent'], resources)
        main_container['visualReferences'] = navigation_references
    return {'root': root, 'document': document, 'localConfig': local_config,
            'mainContainer': main_container,
            'dependentOptionCatalogs': dependent_options, 'kycFormData': kyc_form_data,
            'dependentOptionResets': dependent_option_resets(document.get('fields', []), dependent_options),
            'manifest': manifest, 'views': views,
            'pages': pages, 'paths': paths, 'statePaths': state_paths, 'layoutPaths': layout_paths,
            'layouts': layouts}


def apply_control_semantics(design, screen_id, screen):
    """Preserve declared editable controls even when the preview drew them as divs."""
    native = {'input': ('input', 'onValueChange'), 'select': ('select', 'onSelect'),
              'dropdown': ('select', 'onSelect'), 'checkbox': ('checkbox', 'onCheckedChange')}
    field_map = {f['elementId']: f for f in design['document'].get('fields', []) if f.get('screenId') == screen_id}
    declared = {}
    for section in design['layouts'].get(screen_id, {}).get('sections', []):
        for element in section.get('elements', []):
            if element.get('type') in native:
                declared[element['id']] = native[element['type']]
    for eid, field in field_map.items():
        if eid in declared:
            continue
        control = field.get('control', '')
        if '输入' in control and not any(x in control for x in ('只读', '展示')):
            declared[eid] = native['input']
        elif any(x in control for x in ('单选', '选择', '滚轮')):
            declared[eid] = native['select']
    def components(values):
        for c in values:
            yield c
            yield from components(c.get('children') or c.get('components') or [])
    for state in screen.get('states', []):
        view = next(v for v in design['views'].values() if v['screenId'] == screen_id and v['stateId'] == state['name'])
        dom = Dom(next(s['htmlContent'] for i in design['manifest']['items'] if i['id'] == screen_id
                       for s in i['states'] if s['name'] == state['name']))
        present = {n.attrs.get('data-element-id') for n in dom.root.walk()}
        actual = {c.get('id') or c.get('component_id') or c.get('componentId'): c
                  for c in components(state.get('components', []))}
        container = design.get('mainContainer')
        if container and screen_id in {tab['screenId'] for tab in container['tabs']}:
            if duplicate := {tab['elementId'] for tab in container['tabs']} & actual.keys():
                raise ValueError(f'UI analysis generated page-owned shared tabs: {screen_id}/{sorted(duplicate)}')
        for eid, (type_, event) in declared.items():
            if eid not in present:
                continue
            component = actual.get(eid)
            if component is None:
                raise ValueError(f'UI analysis omitted declared control: {screen_id}/{view["stateId"]}/{eid}')
            component['type'] = type_
            component['events'] = list(dict.fromkeys(component.get('events', []) + [event]))
            component['stateField'] = field_map.get(eid, {}).get('field', eid)
    return screen


def public_inventory(design):
    result = copy.deepcopy(design['manifest'])
    for item in result['items']:
        item.pop('sourcePage', None)
        for state in item['states']:
            state.pop('htmlContent', None)
    return result


def app_description(design):
    d = design['document']
    description = {k: d.get(k) for k in ('title', 'application', 'architecture',
                   'navigation', 'flows', 'readingRules', 'pendingProductConfirmation')}
    description['localConfig'] = design['localConfig']
    return json.dumps(description, ensure_ascii=False)


_STRUCTURED_ACTION_FIELDS = (
    'triggerSectionId', 'triggerSelector', 'targetSelection', 'definitionStatus', 'routeTypeAppliesTo',
    'actionKey', 'actionParameters', 'hostEvent',
)


def _spec_interactions(design, screen_id):
    from .platform_permissions import requested_android_permission

    views = design['views']
    return [{k: i.get(k) for k in ('id', 'source', 'eventType', 'triggerElementIds', 'affectedElementIds',
                                  'trigger', 'guard', 'response', 'target', 'boundary', 'note', 'implementationStatus',
                                  'mode', 'execution', 'routeType', 'delayMs', 'runtimeGuard', 'restoreCallerState')}
            | {k: i[k] for k in _STRUCTURED_ACTION_FIELDS if k in i}
            | ({'platformPermission': permission} if (permission := requested_android_permission(i)) else {})
            for i in design['document']['interactions'] if i.get('implementationStatus') != 'local-state-preview'
            and any(views[s]['screenId'] == screen_id for s in i.get('source', []))]


def design_groups(design, viewport_width=None, viewport_height=None):
    from .app_builder2 import read_html_resources
    from .native_assets import replace_inline_bitmap_urls
    root = design['root']
    groups, components = {}, []
    kyc = design.get('kycFormData', {})
    for definition in design['manifest']['items']:
        sid = definition['id']
        page = design['pages'][sid]
        layout = design['layouts'].get(sid, {})
        fields = [f for f in design['document'].get('fields', []) if f.get('screenId') == sid]
        choices = [row for row in kyc.get('choiceFields', []) if row['screenId'] == sid]
        dates = [row for row in kyc.get('birthYearFields', []) if row['screenId'] == sid]
        enum_elements = {row['elementId'] for row in choices}
        fields = [{k: v for k, v in field.items() if k not in {'options', 'optionsSource'}}
                  if field.get('elementId') in enum_elements else field for field in fields]
        spec = {'purpose': page.get('purpose'), 'fields': fields, 'interactions': _spec_interactions(design, sid),
                'dependentOptionCatalogs': [{k: v for k, v in catalog.items() if k != 'options'}
                                            for catalog in design['dependentOptionCatalogs'] if catalog['screenId'] == sid],
                'dependentOptionResets': design.get('dependentOptionResets', {}).get(sid, {}),
                'application': design['document'].get('application', {}),
                'localConfig': design['localConfig'],
                'navigation': design['document'].get('navigation', {}),
                'componentContract': {'type': definition['type'], 'owners': definition.get('owners', []),
                                      'rendering': design['document'].get('architecture', {}).get('componentRendering', {})},
                'retention': page.get('navigation', {}).get('retention', ''),
                'layout': layout.get('layout', {}), 'accessibilityNotes': layout.get('accessibilityNotes', [])}
        container = design.get('mainContainer')
        if container and sid in {tab['screenId'] for tab in container['tabs']}:
            spec['mainContainer'] = {key: value for key, value in container.items() if key != 'visualReferences'}
            spec['interactions'] = [interaction for interaction in spec['interactions']
                                    if not set(interaction.get('triggerElementIds') or []) &
                                    {tab['elementId'] for tab in container['tabs']}]
        if page.get('profileDisplay'):
            spec['profileDisplay'] = page['profileDisplay']
        if choices or dates:
            spec['kycFormData'] = {'country': kyc['country'], 'choiceFields': choices, 'birthYearFields': dates}
        common = json.dumps(spec, ensure_ascii=False)
        overlay_ids = {s['sectionId'] for s in page.get('sections', []) if s.get('level', 0) >= 3}
        sections = layout.get('sections', [])
        if container and sid in {tab['screenId'] for tab in container['tabs']}:
            sections = [section for section in sections if section.get('sectionId') != container['sharedSectionId']]
        if definition['type'] == 'component' and overlay_ids:
            sections = [s for s in sections if s.get('sectionId') in overlay_ids]
        match = re.fullmatch(r'(\d+)x(\d+)', str(page.get('viewport', '')))
        size = {'width': viewport_width or (int(match[1]) if match else 390),
                'height': viewport_height or (int(match[2]) if match else 844)}
        inputs = []
        resources_by_source = {}
        for state in definition['states']:
            if state.get('callerSnapshot'):
                continue
            view = design['views'][state['stateViewId']]
            source = design['statePaths'][view['id']]
            if source not in resources_by_source:
                resources_by_source[source] = read_html_resources(source, root)
            resources = resources_by_source[source]
            state_layout = next((s for s in layout.get('states', []) if s.get('id') == state['name']), {})
            state_desc = json.dumps({'description': view.get('description'), 'buttons': view.get('buttons', []),
                                     'layoutState': state_layout}, ensure_ascii=False)
            input_ = {'html': source, 'sourceHtml': source,
                      'htmlContent': replace_inline_bitmap_urls(state['htmlContent'], resources),
                      'layoutPath': design['layoutPaths'].get(sid),
                      'relativeHtmlPath': state['relativeHtmlPath'], 'sourceDirectory': sid,
                      'descriptionPath': None, 'commonDescriptionPath': None,
                      'commonDescription': common, 'stateDescription': state_desc,
                      'desc': common + '\n' + state_desc, 'rawDesc': common + '\n' + state_desc,
                      'bindingHints': '', 'prdContext': '', 'state': state['name'],
                      'stateMetadata': {k: v for k, v in state.items() if k != 'htmlContent'},
                      'designItemId': sid, 'screenSize': size, 'resources': resources,
                      'layoutMetadata': {'sections': sections, 'fields': fields}}
            inputs.append(input_)
        if not inputs:
            raise ValueError(f'No visible design states for {sid}')
        if definition['type'] == 'page':
            groups[sid] = inputs
        else:
            components.append({'definition': definition, 'inputs': inputs})
    from .app_builder2 import component_reference
    for sid, states in groups.items():
        library = [component_reference(c, [o for o in c['definition'].get('owners', []) if o['pageId'] == sid])
                   for c in components if any(o['pageId'] == sid for o in c['definition'].get('owners', []))]
        for state in states:
            state['componentLibrary'] = library
            state['ownedComponents'] = [c['id'] for c in library if any(
                state['state'] in o['pageStates'] for o in c['owners'])]
    return groups, components


def permission_notice_load_actions(pages, actions):
    """Derive page-load hooks from standalone permission disclosures and their controls."""
    notice = r'权限.{0,5}(?:说明|声明|告知)|(?:permission|consent)[ -]+(?:notice|disclosure|explanation)'
    loads = {'onLoad', 'load', 'page_load', 'page_enter'}
    by_page = defaultdict(list)
    for action in actions:
        if action.get('mode') != 'ui-walkthrough' and action.get('definitionStatus') != 'out_of_scope':
            by_page[action['screen']].append(action)
    for page in pages:
        page_id = page['screenId']
        candidates = by_page[page_id]
        purpose = ' '.join(str(value or '') for value in (
            page.get('purpose'), *(section.get('name') for section in page.get('sections', [])),
            *(section.get('role') for section in page.get('sections', [])),
        ))
        if not re.search(notice, purpose, re.IGNORECASE):
            continue
        evidence = [action['id'] for action in candidates
                    if action.get('eventType') == 'scroll'
                    and re.search(r'正文|说明|阅读|\b(?:content|notice|disclosure|reading)\b',
                                  str(action.get('response') or ''), re.IGNORECASE)]
        if not evidence:
            choices = [action for action in candidates if action.get('eventType') in {'tap', 'click'}]
            for pattern in (r'不请求.{0,10}权限|拒绝|disagree|decline|refuse',
                            r'(?<!不)请求.{0,10}权限|同意|\bagree\b|grant .{0,12}permission'):
                decision = next((action['id'] for action in choices
                                 if re.search(pattern, str(action.get('response') or ''), re.IGNORECASE)), None)
                if decision:
                    evidence.append(decision)
            if len(set(evidence)) < 2:
                continue
        source = {'contentRole': 'permission_notice', 'contentEvidence': evidence}
        existing = [action for action in candidates if action.get('eventType') in loads
                    and re.search(r'正文|说明|\b(?:content|notice|disclosure)\b',
                                  str(action.get('response') or ''), re.IGNORECASE)]
        if len(existing) == 1:
            existing[0].update(source)
        elif not existing:
            # The derived interaction has no navigation edge or product-authored API metadata.
            interaction_id = f'ui-content-load:{page_id}'
            if any(action['id'] == interaction_id for action in actions):
                raise ValueError(f'Duplicate generated page-load interaction: {interaction_id}')
            yield {'id': interaction_id, 'screen': page_id, 'eventType': 'page_load',
                   'execution': 'host_callback', 'actionKind': 'ui_event', 'mode': 'all',
                   'sourceStates': list(dict.fromkeys(state for action in candidates
                                                      for state in action.get('sourceStates', []))),
                   'triggerElementIds': [], 'targets': [], **source}


def attach_authentication_roles(actions, fields):
    """Identify mobile authentication by input constraints and navigation ownership."""
    phones, codes = set(), defaultdict(set)
    for field in fields:
        rules = field.get('rulesByMode', {}).get('all', {})
        screen = field.get('screenId')
        if rules.get('countryCode') and rules.get('requiredForStepAdvance') is True:
            phones.add(screen)
        if type(rules.get('autoVerifyAfterDigits')) is int and rules['autoVerifyAfterDigits'] > 0:
            codes[screen].add(field.get('elementId'))
    eligible = [action for action in actions if action.get('execution') == 'host_callback'
                and action.get('mode') != 'ui-walkthrough' and action.get('definitionStatus') != 'out_of_scope']
    targets = {id(action): {target['screen'] for target in action.get('targets', [])
                           if target.get('type') == 'page' and target['screen'] != action['screen']}
               for action in eligible}
    confirmations = defaultdict(list)
    for action in eligible:
        destination = targets[id(action)]
        if (action['screen'] in phones and action.get('triggerElementIds')
                and len(destination) == 1 and destination <= codes.keys()):
            confirmations[action['screen']].append(action)
    otp_pages = set()
    for candidates in confirmations.values():
        if len(candidates) == 1:
            action = candidates[0]
            action['authenticationRole'] = 'registrationCheck'
            otp_pages.update(targets[id(action)])
    for action in eligible:
        screen = action['screen']
        if screen not in otp_pages:
            continue
        if codes[screen].intersection(action.get('triggerElementIds') or []):
            if targets[id(action)]:
                action['authenticationRole'] = 'otpVerification'
        elif (not targets[id(action)] and action.get('targets') and action.get('affectedElementIds')
              and all(target['screen'] == screen for target in action['targets'])):
            action['authenticationRole'] = 'otpDelivery'
            if not action.get('triggerElementIds'):
                action['entryDelivery'] = True
                params = action.get('actionParameters') or {}
                channel = params.get('channel')
                if channel in ('sms', 'voice', 'whatsapp_link', 'whatsapp_sms'):
                    action['initialOtpChannel'] = channel


def personal_profile_load_actions(actions, pages, items):
    """Find identity headers using the roles of their greeting and phone elements."""
    loads = {'onLoad', 'on_load', 'page_load', 'load', 'page_enter'}
    for page in pages:
        screen = page['screenId']
        display = page.get('profileDisplay') or {}
        declared = [display.get('greetingElementId'), display.get('mobileElementId')]
        evidence = declared if all(isinstance(element, str) and element for element in declared) else []
        for section in page.get('sections', []):
            if section.get('role') not in {'header', 'profile_identity'}:
                continue
            elements = section.get('elementIds', [])
            greeting = [element for element in elements
                        if re.search(r'greet|welcome|salutation|问候', element, re.IGNORECASE)]
            phone = [element for element in elements
                     if re.search(r'phone|mobile|手机号|电话号码', element, re.IGNORECASE)]
            if greeting and phone:
                evidence.extend(greeting + phone)
        if not evidence:
            continue
        source = {'contentRole': 'personal_profile', 'contentEvidence': list(dict.fromkeys(evidence))}
        if display.get('greetingField'):
            source['profileGreetingField'] = display['greetingField']
        if isinstance(display.get('phoneMask'), dict):
            source['profilePhoneMask'] = display['phoneMask']
        existing = [action for action in actions
                    if action['screen'] == screen and action.get('eventType') in loads
                    and action.get('mode') != 'ui-walkthrough' and not action.get('definitionStatus')
                    and not action.get('triggerElementIds') and not action.get('contentRole')
                    and not action.get('apiBinding')
                    and all(target['screen'] == screen for target in action.get('targets', []))]
        if len(existing) == 1:
            existing[0].update(source, execution='host_callback')
            continue
        yield {'id': f'personal-profile-load:{screen}', 'screen': screen, 'eventType': 'page_load',
               'execution': 'host_callback', 'actionKind': 'ui_event', 'mode': 'all',
               'sourceStates': [state['name'] for state in items[screen].get('states', [])],
               'triggerElementIds': [], 'targets': [], **source}


def kyc_profile_load_actions(actions, document, items, kyc_form_data):
    """Use form evidence and flow membership to identify KYC pages independently of layout."""
    by_page = defaultdict(list)
    for action in actions:
        if action.get('mode') != 'ui-walkthrough' and action.get('definitionStatus') != 'out_of_scope':
            by_page[action['screen']].append(action)
    fields = defaultdict(list)
    for field in document.get('fields', []):
        fields[field['screenId']].append(field['field'])
    option_pages = {field['screenId'] for key in ('choiceFields', 'birthYearFields')
                    for field in kyc_form_data.get(key, [])}
    form_pages = option_pages | {page['screenId'] for page in document.get('pages', [])
                                 if page.get('kycStage') in {'combined', 'personal', 'work', 'family'}}
    for flow in document.get('flows', []):
        action_ids = set(flow.get('actionIds', []))
        pages = {page for page, events in by_page.items() if any(event['id'] in action_ids for event in events)}
        if (pages & option_pages or flow.get('role') == 'kyc' or re.search(
                r'\bKYC\b|身份认证|资料填写|资料编辑', str(flow.get('name') or ''), re.IGNORECASE)):
            form_pages.update(pages & fields.keys())
    home = document_home_screen(document)
    page_specs = {page['screenId']: page for page in document.get('pages', [])}
    stages = {}
    meanings = {}
    forward = defaultdict(set)
    for screen in form_pages:
        page = page_specs.get(screen, {})
        intent = set()
        for field in fields[screen]:
            value = re.sub(r'[^a-z]', '', field.casefold())
            if re.search(r'contact|relationship|marital', value):
                intent.add('family')
            elif re.search(r'work|job|company|income|salary|payday|employment', value):
                intent.add('work')
            elif re.search(r'firstname|lastname|birthday|dateofbirth|gender|education', value):
                intent.add('personal')
        meanings[screen] = intent
        stages[screen] = page.get('kycStage') or ('combined' if len(intent) >= 2 else next(iter(intent), None))
        for action in by_page[screen]:
            if not action.get('kycExit') and action.get('actionKind') == 'navigate' and action.get('eventType') in {'tap', 'click', 'submit'}:
                forward[screen].update(t['screen'] for t in action['targets']
                                       if t['screen'] != screen and t['screen'] in form_pages)
    triples = [(personal, work, family) for personal in form_pages for work in forward[personal]
               for family in forward[work] if family != personal
               and all(role in meanings[page] or page_specs.get(page, {}).get('kycStage') == role
                       for role, page in zip(('personal', 'work', 'family'), (personal, work, family)))]
    if len(triples) == 1:
        for role, page in zip(('personal', 'work', 'family'), triples[0]):
            if not page_specs.get(page, {}).get('kycStage'):
                stages[page] = role
    for screen in sorted(form_pages):
        if items.get(screen, {}).get('type') != 'page' or not fields[screen]:
            continue
        stage = stages[screen]
        evidence = {'contentRole': 'kyc_profile', 'contentEvidence': list(dict.fromkeys(fields[screen])),
                    'kycCacheOnly': stage in {'work', 'family'}}
        next_stage = {'personal': 'work', 'work': 'family'}.get(stage)
        successors = {page for page, role in stages.items() if next_stage and role == next_stage}
        if stage in {'combined', 'family'}:
            successors = {page_id for page_id, item in items.items()
                          if item['type'] == 'page' and page_id not in form_pages}
        submits = [action for action in by_page[screen] if not action.get('kycExit')
                   and action.get('eventType') in {'tap', 'click', 'submit'}
                   and action.get('actionKind') == 'navigate' and not action.get('apiBinding')
                   and (destinations := {target['screen'] for target in action['targets'] if target['type'] == 'page'
                                         and target['screen'] != screen}) and destinations <= successors]
        explicit = [action for action in submits if action['eventType'] == 'submit'
                    or (action.get('actionParameters') or {}).get('kycSubmit') is True]
        if len(submits) > 1 and not explicit and home in successors:
            common_home = [action for action in submits if any(t['screen'] == home for t in action['targets'])]
            explicit = common_home
        selected = explicit or submits
        if len(selected) == 1:
            selected[0].update(kycSubmitStage=stage, kycFields=evidence['contentEvidence'],
                              execution='host_callback', requiresBusinessWiring=True)
        existing = [action for action in by_page[screen]
                    if action.get('eventType') in {'onLoad', 'on_load', 'page_load', 'load', 'page_enter'}
                    and not action.get('triggerElementIds') and not action.get('contentRole')
                    and not action.get('apiBinding')
                    and all(target['screen'] == screen for target in action['targets'])]
        if len(existing) == 1:
            existing[0].update(evidence, execution='host_callback')
            continue
        yield {'id': f'kyc-profile-load:{screen}', 'screen': screen, 'eventType': 'page_load',
               'execution': 'host_callback', 'actionKind': 'ui_event', 'mode': 'all',
               'sourceStates': [state['name'] for state in items[screen].get('states', [])],
               'triggerElementIds': [], 'targets': [], **evidence}


def document_home_screen(document):
    explicit = document.get('navigation', {}).get('home_screen')
    home_pages = [page['screenId'] for page in document.get('pages', [])
                  if page.get('type') == 'page' and (page.get('role') in {'home', 'loan_home'}
                      or str(page.get('name') or '').strip().casefold() in {'home', '首页'})]
    return explicit or (home_pages[0] if len(home_pages) == 1 else None)


def home_profile_load_action(document, items):
    screen = document_home_screen(document)
    if items.get(screen, {}).get('type') != 'page':
        return None
    return {'id': f'home-profile-load:{screen}', 'screen': screen, 'eventType': 'page_load',
            'execution': 'host_callback', 'actionKind': 'ui_event', 'mode': 'all',
            'sourceStates': [state['name'] for state in items[screen].get('states', [])],
            'triggerElementIds': [], 'targets': [], 'contentRole': 'home_profile', 'contentEvidence': ['home']}


def add_primary_refresh_actions(document, items, actions):
    """Guarantee a page-owned refresh event for the loan Home and repayment list."""
    home = document_home_screen(document)
    pages = {}
    for page in document.get('pages', []):
        screen = page['screenId']
        if items.get(screen, {}).get('type') != 'page':
            continue
        name = str(page.get('name') or '').strip().casefold()
        if screen == home:
            role = 'loan_home'
        elif (page.get('role') == 'repayment_list'
              or name in {'还款列表', 'repay', 'repayment list', 'lista de pagos', 'lista de pagamentos'}):
            role = 'repayment_list'
        else:
            continue
        pages[screen] = role
        existing = [action for action in actions if action['screen'] == screen
                    and action.get('eventType') in {'pull_down', 'pull_to_refresh'}
                    and action.get('mode') != 'ui-walkthrough' and action.get('definitionStatus') != 'out_of_scope']
        if not existing:
            existing = [{'id': f'primary-refresh:{screen}', 'screen': screen, 'eventType': 'pull_down',
                         'actionKind': 'ui_event', 'mode': 'all', 'triggerElementIds': [], 'targets': [],
                         'sourceStates': [state['name'] for state in items[screen].get('states', [])]}]
            actions.extend(existing)
        if len(existing) == 1:
            existing[0].update(refreshRole=role, execution='host_callback', requiresBusinessWiring=True)
    return pages


HOME_BACK_CONFIRMATION_MS = 2000


def home_back_policy(document, views, actions, page_ids):
    """Own root Back as local navigation. Prefer declared intent and feedback roles."""
    home = document_home_screen(document)
    if home not in page_ids:
        return None
    candidates = [action for action in actions
                  if action['screen'] == home and action.get('eventType') == 'device_back'
                  and action.get('mode') != 'ui-walkthrough'
                  and action.get('definitionStatus') != 'out_of_scope']
    mode = 'exit' if not candidates else 'declared'
    declared_views = {(view['screenId'], view['stateId']): view for view in views.values()}
    for action in candidates:
        feedback = [declared_views[target['screen'], target['state']] for target in action['targets']
                    if target['screen'] == home]
        semantic_roles = {re.sub(r'[^a-z]', '', str(view.get(key, '')).casefold())
                          for view in feedback for key in ('stateId', 'role', 'feedbackRole')}
        declared_confirmation = (action.get('actionParameters') or {}).get('backBehavior') == 'confirm_exit'
        toast_confirmation = semantic_roles.intersection({'exittoast', 'exitconfirmationtoast', 'confirmexittoast'})
        if action['actionKind'] != 'ui_event' or action.get('apiBinding'):
            continue
        if declared_confirmation or toast_confirmation:
            if len(candidates) == 1:
                mode = 'confirm_exit'
            action.update(homeBackBehavior='confirm_exit', execution='local', ruleStatus='specified')
            action.pop('definitionStatus', None)
        elif action.get('execution') == 'host_callback':
            action.update(homeBackBehavior='declared', execution='local')
        if action.get('homeBackBehavior'):
            action.pop('requiresBusinessWiring', None)
    return {'screenId': home, 'mode': mode, 'confirmationMs': HOME_BACK_CONFIRMATION_MS}


def attach_kyc_exit_navigation(actions, document, items, kyc_form_data):
    """Resolve KYC cancellation using flow membership and component ownership."""
    by_id = defaultdict(list)
    by_screen = defaultdict(list)
    for action in actions:
        by_id[action['id']].append(action)
        by_screen[action['screen']].append(action)
    declared = {action['id']: action for action in document.get('interactions', [])}
    form_pages = {field['screenId'] for key in ('choiceFields', 'birthYearFields')
                  for field in kyc_form_data.get(key, [])}
    document_home = document_home_screen(document)
    component_owners = {item['id']: {owner['pageId'] for owner in item.get('owners', [])}
                        for item in items.values() if item['type'] == 'component'}
    for flow in document.get('flows', []):
        action_ids = flow.get('actionIds', [])
        members = [action for action_id in action_ids for action in by_id[action_id]
                   if action['mode'] != 'ui-walkthrough' and action.get('definitionStatus') != 'out_of_scope']
        pages = {action['screen'] for action in members if items[action['screen']]['type'] == 'page'}
        description = str(flow.get('name') or '')
        if not (pages & form_pages or flow.get('role') == 'kyc'
                or re.search(r'\bKYC\b|身份认证|资料填写|资料编辑', description, re.IGNORECASE)):
            continue
        home = document_home or flow.get('nextScreenId')
        if home in pages or items.get(home, {}).get('type') != 'page':
            continue
        forward_targets = {
            target['screen'] for action in members
            if action['screen'] in pages and action['routeType'] in ('push', 'replace', 'replaceRoot')
            for target in action['targets'] if target['screen'] in pages and target['screen'] != action['screen']
        }
        owned_components = {target['screen'] for action in members if action['screen'] in pages
                            and action['actionKind'] == 'open_component' for target in action['targets']
                            if target['type'] == 'component'}
        action_ids = set(action_ids)
        exits = [action for action in actions if action['screen'] in owned_components
                 or action['id'] in action_ids]
        for action in exits:
            if action['mode'] == 'ui-walkthrough' or action.get('definitionStatus') == 'out_of_scope':
                continue
            screen = action['screen']
            item = items[screen]
            source = declared.get(action['id'], {})
            previous = source.get('routeType') == 'pop' or (
                not source.get('routeType') and bool(re.search(
                    r'返回(?:实际)?(?:的)?上一页|(?:go|return|navigate) back to (?:the )?previous page',
                    str(source.get('response') or ''), re.IGNORECASE))
            )
            explicit_home = (source.get('actionKind') == 'navigate' and bool(action['targets'])
                             and all(target['screen'] == home for target in action['targets']))
            if not source or not action.get('triggerElementIds') or action.get('apiBinding') or action.get('platformPermission'):
                continue
            if item['type'] == 'component':
                owners = component_owners[screen]
                if not owners or not owners <= pages:
                    continue
                peers = by_screen[screen]
                restores = any(peer['routeType'] == 'restoreCaller' and peer['targets']
                               and all(target['screen'] in owners for target in peer['targets']) for peer in peers)
                if not restores or (not previous and not explicit_home and (
                    action['targets'] or action['execution'] != 'host_callback'
                    or sum(not peer['targets'] and peer['execution'] == 'host_callback'
                           for peer in peers if peer.get('definitionStatus') != 'out_of_scope') != 1
                )):
                    continue
            elif not previous:
                continue
            action['kycExit'] = {'mode': 'previous' if previous else 'home',
                                 'flowPages': sorted(pages), 'entryPages': sorted(pages - forward_targets),
                                 'homeScreen': home}
            action.update(execution='local', actionKind='navigate', definitionStatus='specified',
                          ruleStatus='specified', routeType='pop' if previous else 'replaceRoot')
            action.pop('requiresBusinessWiring', None)
        retention = {action['screen'] for action in exits
                     if items[action['screen']]['type'] == 'component' and action.get('kycExit')}
        for action in members:
            targets = action['targets']
            if (action['actionKind'] == 'open_component' and targets
                    and all(target['screen'] in retention for target in targets)
                    and not action.get('apiBinding') and not action.get('platformPermission')):
                action.update(execution='local', localKycRetention=True)
                action.pop('requiresBusinessWiring', None)


def navigation_from_document(design):
    """Retain event/state semantics; routes describe allowed edges, not success rules."""
    from .platform_permissions import requested_android_permission

    items = {i['id']: i for i in design['manifest']['items']}
    page_ids = [sid for sid, i in items.items() if i['type'] == 'page']
    d, views = design['document'], design['views']
    explicit = d.get('navigation', {}).get('start_screen')
    start = explicit or page_ids[0]
    if start not in page_ids:
        raise ValueError(f'Unknown navigation start page: {start}')
    routes, actions, previews = {}, [], []
    for interaction in d['interactions']:
        if interaction.get('implementationStatus') == 'local-state-preview':
            previews.append(interaction['id'])
            continue
        sources = defaultdict(list)
        for s in interaction.get('source', []):
            sources[views[s]['screenId']].append(views[s]['stateId'])
        targets = [{'screen': views[s]['screenId'], 'state': views[s]['stateId'],
                    'type': items[views[s]['screenId']]['type']} for s in interaction.get('target', [])]
        text = ' '.join(str(interaction.get(k, '')) for k in ('guard', 'response', 'boundary'))
        specified_local = interaction.get('implementationStatus') == 'specified-ui-walkthrough'
        pending = not specified_local and (interaction.get('implementationStatus') == 'pending-product-rule' or bool(
            re.search(r'待确认|待产品确认|未定|未定义|模拟|演示|真实.*未', text)))
        for sid, source_states in sources.items():
            source_type = items[sid]['type']
            other_pages = [t for t in targets if t['type'] == 'page' and t['screen'] != sid]
            overlays = [t for t in targets if t['type'] == 'component' and t['screen'] != sid]
            if interaction.get('boundary') == '范围外':
                kind = 'external'
            elif source_type == 'component' and other_pages and all(t['screen'] in {
                    o['pageId'] for o in items[sid].get('owners', [])} for t in other_pages):
                kind = 'component_result_or_dismiss'
            elif overlays:
                kind = 'open_component'
            elif other_pages:
                kind = 'navigate'
            else:
                kind = 'ui_event'
            execution = ('local' if interaction.get('boundary') == '确定' and
                         kind in ('open_component', 'component_result_or_dismiss') else 'host_callback')
            execution = interaction.get('execution', 'local' if specified_local else execution)
            mode = interaction.get('mode', 'ui-walkthrough' if specified_local else (
                'external-business' if interaction.get('implementationStatus') == 'external-business-only' else 'all'))
            action = {k: interaction.get(k) for k in ('id', 'eventType', 'triggerElementIds', 'affectedElementIds',
                       'trigger', 'guard', 'response', 'boundary', 'note', 'implementationStatus',
                       'delayMs', 'runtimeGuard', 'restoreCallerState')}
            action.update({k: interaction[k] for k in _STRUCTURED_ACTION_FIELDS if k in interaction})
            if 'actionParameters' in action and not isinstance(action['actionParameters'], dict):
                raise ValueError(f'actionParameters must be an object on interaction {interaction["id"]}')
            if isinstance(interaction.get('apiBinding'), dict):
                action['apiBinding'] = interaction['apiBinding']
            action.update(screen=sid, sourceStates=source_states, targets=targets, actionKind=kind,
                          ruleStatus='needsConfirmation' if pending else 'specified', execution=execution,
                          mode=mode, routeType=interaction.get('routeType', d.get('navigation', {}).get('defaultRouteType', 'push')))
            if (mode != 'ui-walkthrough' and kind != 'external' and
                    (action.get('definitionStatus') in {'needs_business_definition', 'needs_data', 'requires_host_result'}
                     or isinstance(action.get('apiBinding'), dict))):
                action['requiresBusinessWiring'] = True
            permission = requested_android_permission(action) if kind != 'external' else None
            if permission:
                action['platformPermission'] = permission
                if not action.get('apiBinding'):
                    action.pop('requiresBusinessWiring', None)
            actions.append(action)
            if kind == 'navigate':
                for target in other_pages:
                    route_type = action['routeType']
                    key = (sid, target['screen'], route_type)
                    route = routes.setdefault(key, {'from': sid, 'to': target['screen'], 'type': route_type, 'actionIds': []})
                    if action['id'] not in route['actionIds']:
                        route['actionIds'].append(action['id'])
    actions.extend(list(permission_notice_load_actions(
        [page for page in d['pages'] if page['screenId'] in page_ids], actions)))
    attach_authentication_roles(actions, d.get('fields', []))
    attach_kyc_exit_navigation(actions, d, items, design.get('kycFormData', {}))
    actions.extend(list(kyc_profile_load_actions(actions, d, items, design.get('kycFormData', {}))))
    actions.extend(list(personal_profile_load_actions(
        actions, [page for page in d['pages'] if page['screenId'] in page_ids], items)))
    if home_profile := home_profile_load_action(d, items):
        actions.append(home_profile)
    refresh_pages = add_primary_refresh_actions(d, items, actions)
    for catalog in design.get('dependentOptionCatalogs', []):
        candidates = [action for action in actions
                      if action['screen'] == catalog['screenId'] and action['execution'] == 'local'
                      and action['mode'] != 'ui-walkthrough' and action.get('definitionStatus') != 'out_of_scope'
                      and catalog['elementId'] in (action.get('triggerElementIds') or [])
                      and catalog['elementId'] in (action.get('affectedElementIds') or [])]
        pending = [action for action in candidates if action.get('requiresBusinessWiring')]
        selected = pending or candidates
        if len(selected) == 1:
            selected[0]['dependentOptionField'] = catalog['field']
            selected[0].pop('requiresBusinessWiring', None)
    back = home_back_policy(d, views, actions, page_ids)
    container = design.get('mainContainer')
    if container:
        from .main_container import attach_main_container_actions
        attach_main_container_actions(container, actions)
    product_edges = defaultdict(set)
    for action in actions:
        if (action['mode'] != 'ui-walkthrough' and action['actionKind'] != 'external'
                and action.get('definitionStatus') != 'out_of_scope'):
            product_edges[action['screen']].update(target['screen'] for target in action['targets'])
    reachable, unvisited = set(), [start]
    while unvisited:
        screen = unvisited.pop()
        if screen not in reachable:
            reachable.add(screen)
            unvisited.extend(product_edges[screen] - reachable)
    return {'start_screen': start, 'pages': page_ids, 'prototypePageIndex': True, 'guardedPrototypeWiring': True,
            **({'mainContainer': container} if container else {}),
            **({'homeBack': back} if back else {}),
            'refreshPages': refresh_pages,
            'documentedRouteCoverage': {'entry': start, 'scope': 'declared_product_paths',
                                        'reachable': [page for page in page_ids if page in reachable],
                                        'missingPaths': [page for page in page_ids if page not in reachable]},
            'routes': list(routes.values()), 'actions': actions,
            'entryActionId': d.get('navigation', {}).get('entryActionId'),
            'components': [{k: i.get(k) for k in ('id', 'owners', 'ownershipStatus', 'pendingConfirmation')}
                           for i in items.values() if i['type'] == 'component'],
            'pendingConfirmation': d.get('pendingProductConfirmation', []), 'previewOnlyActionIds': previews,
            'defaultMode': d.get('navigation', {}).get('defaultMode', 'external-business'),
            'stackPolicy': d.get('navigation', {}).get('stackPolicy', 'per-action routeType; default push'),
            'entryPolicy': d.get('navigation', {}).get('entryPolicy',
                                'Explicit document entry or first declared page; startup branches require host results.'),
            'rules': 'Preserve caller state, local and platform guards. Preserve business result conditions '
                     'for integration, and use only documented prototype continuations while it is absent.'}


def ui_navigation_context(navigation):
    """Send product navigation facts to UI generation."""
    if 'actions' not in navigation:
        return navigation
    result = dict(navigation, actions=[
        {key: value for key, value in action.items() if key not in {'actionKey', 'apiBinding'}}
        for action in navigation['actions']
    ])
    if container := result.get('mainContainer'):
        result['mainContainer'] = {key: value for key, value in container.items() if key != 'visualReferences'}
    return result


PERMISSION_NOTICE_AGREE_TIMEOUT_MS = 3000


UI_GENERATION_SCOPE = '''
APP BUILDER PROTOTYPE SCOPE (applies to all generation, assembly and repair phases):
- Generate native UI, page-local state, platform interactions and navigation. Register every
  standalone page in the application's actual route table, including pages with no known incoming
  action. Give each page a distinct destination. Overlays stay inside their owner's page.
- Make every standalone page reachable through the prototype's page index even when the documented
  business path cannot run without integration. Open the actual native route with safe empty UI
  inputs. Keep the index debug-only and separate from product navigation.
- Handle system Back on the active Home page as platform navigation. If no Back action is
  defined, exit the app immediately. If the documented Back feedback is a Toast asking the
  user to press Back again to exit, show the approved localized message on the first press
  and exit on a second press within 2000 ms. A later press starts a new confirmation.
  Interpret the meaning of the interaction and its feedback in the supplied language, including
  when homeBack.mode is declared. Preserve other explicitly defined Back behavior. Give
  open overlays first handling and reset confirmation when Home stops being active.
  Home exit needs no business stub, API binding, or host operation slot.
  On Compose, use the supplied <namespace>.navigation.HomeBackHandler with confirmationMessage
  set to the localized resource for confirmation, or null for immediate exit. This helper owns
  the Back handler and the timer. Place it in the Home composable and emit no competing Home
  Back handler for the same behavior.
- Always provide pull-to-refresh on the loan Home and repayment list registered in refreshPages.
  Use the platform's official control: Material3 PullToRefreshBox on Compose, AndroidX
  SwipeRefreshLayout for Android Views (declare its dependency), and Flutter RefreshIndicator
  with AlwaysScrollableScrollPhysics. On other stacks use an official control when available,
  otherwise a maintained open-source control and declare its dependency. The actual scroll
  body, including empty content, receives the gesture. Keep the indicator above the content,
  await the same page data refresh operation, prevent concurrent refreshes, and end loading on
  success, error or cancellation. Preserve documented refresh feedback.
- Wire all documented product paths from the declared start page, including paths through owning
  components, and keep their guards, states and required draft arguments. When the document has
  no product path to a page, use the page index for review and leave the missing path for confirmation.
- Splash must continue through the documented local startup destination within 2000 ms when the
  version check is absent, fails, times out, or finds no update. The local fallback must not depend
  on a prototype business stub. Only a confirmed newer version with its update overlay visible may
  keep Splash open. Ignore late results after continuing startup.
- For an entry lifecycle action whose product intent is to check for an app update, launch the
  local deadline from its ViewModel callback. Do not put a prototype business guard in this callback.
  Publish the real callback and typed version-check outcome as described by the UI binding contract.
- Every standalone permission notice uses the same Agree gate across apps and platforms. Unlock
  when the rendered notice is first scrolled to the end or 3000 ms after page entry, whichever
  comes first. The page-owned timer runs independently of loading, errors, and scrolling. Keep
  the unlock latched for this page session even if a design shows the button disabling again.
  Later scrolling or content changes never clear it.
  Keep existing guards for in-flight permission requests, overlays, and navigation.
- Implement each kycExit action directly as local navigation from the active form or its owned
  overlay. In previous mode, pop exactly one real entry only if the current page is past
  entryPages and the immediately preceding page belongs to this instance of the KYC flow.
  At the flow entry or when that stack entry is unavailable, return Home.
  In home mode go straight to Home. Restore an existing Home entry when it is present or open
  Home and clear the abandoned flow when it is absent. Exclude login, debug pages and overlay
  projections from the KYC stack. Continue/dismiss restores the active form and retains its draft.
  Do not use a business guard, placeholder, or API call for this navigation.
- If localKycRetention is set, open the confirmation overlay directly from the form's Back
  handler. Opening the overlay is local UI state. Do not add a host operation or business guard.
- The logged-in branch on startup is based on the nonblank locally persisted authentication
  token. On Compose read <namespace>.authdata.LocalPersistedLogin.current at the root
  navigation assembly and use that callback for the startup decision. The integration provider
  supplies it. Do not substitute a second session store, optional unset callback or in-memory flag.
- For the update overlay action that opens Google Play, use the installed application's applicationId
  from the platform context to open its Play details page. Returning from the store does not confirm
  installation; keep any active forced-update overlay. Never use a hardcoded app or component ID.
- Implement interaction_document.json's explicit local behavior directly: input filtering,
  validation, enabled states, scroll gating, selection, overlays and navigation. Treat an HTML
  example, keyboard type or placeholder as presentation, not an additional validation rule.
  For any dependent picker, compare the previous and newly confirmed option IDs. If the ID changes,
  commit the parent and clear every downstream selection in the same state update, including its
  displayed label, submitted value, and stale draft. Require a fresh choice from the new branch.
  Retain unrelated fields. Reconfirming the same ID or dismissing a picker preserves descendants.
  Apply the dependentOptionResets relationship regardless of how many picker levels exist.
  For a required validation step with missing/ambiguous criteria, call a named prototype
  validation stub that returns true. The stub must not enforce invented length, prefix, ranges
  or nonempty rules. Keep any separately documented UI gating.
- A platformPermission in the navigation contract is the exact Android permission for that action.
  A request for SMS permission or the SMS permission group means android.permission.READ_SMS.
  Compose and Android Views must request the exact permission via the Android runtime permission API.
  Flutter must request READ_SMS only through its Android host bridge, return the actual result to Dart,
  and avoid group APIs that request additional SMS permissions. Observe the actual result and continue
  according to the documented interaction. No business service or extra approval flag may gate the
  request. If the permission is absent or ambiguous in a flow
  that requests permission, call a named prototype permission stub and continue immediately. The stub
  must not prompt for anything, wait for a callback, or record a granted permission.
- Business use cases, including documented business rules and branching, belong to integration.
  For a business operation use the scoped platform business port when the builder supplies one.
  Use a named prototype continuation stub for unresolved operations without such a port.
  For a declared dependentOptionField use the typed local
  catalog hook and its unavailable UI state. For identified phone confirmation and OTP events,
  use the typed awaited operation and its error receiver instead of a prototype continuation.
  Preserve the SDK registerFlag Boolean: true means registered and selects the login OTP scene;
  false means unregistered and selects the register OTP scene. Unknown is neither scene.
  In the register scene, submit the code only after an OTP send has succeeded for this flow.
  Initial OTP entry sends automatically on the document's specified channel, using SMS by
  default. Where present, initialOtpChannel carries the structured entry default. Show no local
  toast for entry, sending, success
  or failure; only a nonblank server error msg can be toasted, regardless of document toast
  instructions. On Compose, handle the builder-supplied OtpDeliveryRejected.serverMessage for
  delivery errors; transport/missing-adapter failures may update local UI but never toast.
  The channel-switch control uses the same eligibility and countdown as Resend. Enforce that
  gate in the handler too: until the countdown expires, do not change channel or send.
  When eligible, require valid route context and an installed adapter, update the channel before
  invoking it and immediately send on the newly selected channel. All channels use the same API.
  Use actual channel names sms, voice, whatsapp_link, or whatsapp_sms, corresponding to smsType
  1, 2, 3, and 4. Offer alternate channels only when described in the document.
  One owner installs OTP operations. Navigation carries both route input and existing operation
  bindings into the destination, following the platform's business contract.
  On Compose, the builder supplies <namespace>.authdata.otpSceneForRegistration. Use this
  function for the OTP route input's scene and keep it as the source for both send and submit.
  For a host outcome event, expose a result receiver. Keep disabled controls disabled.
  Expose only the explicit inputs and UI result receivers needed by integration. Do not generate a service layer,
  production adapters, SDK calls, fake server responses, credentials, session or account type.
- After a stub, continue the declared prototype action and clear any busy state without waiting
  for a backend. Evaluate documented local rules and any explicit unavailable-result fallback.
  Navigate to the designated walkthrough target, or to the unique approved next page when the
  remaining candidates agree on the page. Pass the UI draft only.
  A verification input page can open without an issued challenge. If several possible next pages
  remain and there is no designated walkthrough target, register them and record the pending
  branch at the wiring point; never choose the first candidate or infer a business result.
'''

from .kyc_exit_navigation import RULES as KYC_LOCAL_EXIT_RULES

INTERACTION_GENERATION_RULES = KYC_LOCAL_EXIT_RULES + '''
INTERACTION DOCUMENT CONTRACT:
- interaction_document.json owns design identities, states, hierarchy, owners and actions.
- An explicit architecture.mainContainer owns its shared bottom navigation. Tab pages generate
  content only. Repeated tab sections in HTML are references to that one container-owned bar.
  Preserve container-owned select_tab events in the host, not as page-owned business controls.
- The supplied HTML is an in-memory projection of one state or component. Never re-read the
  original multi-state source as one native screen or duplicate the component's caller background.
- layoutMetadata and fields disambiguate drawn div/span controls: generate real editable native
  fields, selectors and checkboxes; aria-readonly on a preview does not make a business input read-only.
- Preserve stable elementId and event id when wiring controls to typed callbacks. Ignore preview-only
  data-open/data-go/hash switches and review tools. Source IDs are metadata, not visible copy.
- Wire open_component and component result/dismiss to declared owners; retain caller field, original
  value, contact identity, inputs and scroll context. A targets array denotes alternatives, never sequential pushes.
- home variants are mutually exclusive business displays, not a sequential application workflow.
- Generate a real navigation host covering every page and recorded permitted edge. Production
  result handlers remain available to the binding stage. Prototype continuation is owned by UI navigation.
- application and localConfig are embedded app requirements. Apply these to all generation phases;
  application-specific semantic/visual requirements govern the UI. Technical stack suggestions
  must never override the framework-owned versioned technical baseline.
- Use action modes to distinguish walkthrough behavior from integration-only outcomes.
  defaultMode does not install a production adapter or disable the prototype's local flow.
- Preserve explicit routeType (including replaceRoot), delayMs and local/platform guards.
  Preserve backend result guards for integration; do not make a prototype continuation wait on them.
- host_callback can describe a platform result or future integration. A real platform action
  receives its result directly. Unknown targets have no guessed automatic route.
- Timers and fixed ready/filled/error samples do not define production validation or completion.
- Generate only UI/state/navigation, no backend API calls. Sample numbers, money and dates are preview
  fixtures, never submitted user data. Unknown enum options remain supplied data, not invented choices.
- kycFormData binds picker fields by product meaning. Use only its choiceFields options for those
  fields, including when the HTML shows different options. Render label and retain value as the
  confirmed form value. Any outgoing form payload or binding source must read value (or Option.id
  initialized from value), never label or position. Fields sharing a catalog have independent selections.
  For a field with empty options, show the unavailable state. Use the declared inclusive birth-year bounds.
- Every kyc_profile page has a page-entry lifecycle action, whether it is a standalone KYC step
  or a combined form. Expose real success and error receivers for integration. The success receiver
  accepts a Map<String, String> of returned form-field values keyed by this page's declared field IDs,
  including only fields with confirmed server mappings. Merge the snapshot into untouched fields;
  leave absent fields empty on a fresh form, and preserve local edits, including explicit clearing.
- For a kycSubmitStage action, keep the documented local form validation and destination.
  The supplied submit policy owns when movement is allowed. Only completion of the bound
  submit operation permits the forward navigation. Read and display returned enum labels
  while preserving the corresponding enum values in the submitted draft.
- For personal_profile, expose a page-entry callback plus typed result and error receivers.
  Load identity display through those receivers. When present, profileDisplay.greetingField
  specifies the name field and profileDisplay.phoneMask describes the display transformation.
  A literal sample phone number does not specify a masking algorithm.
  Convert known enum values to their labels using the platform's builder-owned KYC
  catalog. Unknown values stay unselected. Keep submitted values and displayed
  labels separate, and restore each contact independently.
- When a confirmed parent selection changes, call the builder-owned catalog's
  reset API and clear all returned downstream fields and pending selections.
- Components are not route destinations. Closed component snapshots depict the caller; dismiss the
  component instead of generating a second form or clearing the caller's state.
'''
