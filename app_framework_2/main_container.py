"""Document-backed ownership of a shared primary navigation container."""

import copy
import json
import re
import xml.etree.ElementTree as ET


def read_main_container(document):
    architecture = document.get('architecture') or {}
    if not isinstance(architecture, dict):
        raise ValueError('architecture must be an object')
    value = architecture.get('mainContainer')
    if value is None:
        return None
    if not isinstance(value, dict):
        raise ValueError('architecture.mainContainer must be an object')
    required = ('id', 'type', 'defaultTab', 'sharedSectionId', 'navigationOwner',
                'pageContentIncludesNavigation', 'tabs')
    if any(key not in value for key in required):
        raise ValueError('Incomplete architecture.mainContainer: ' + ', '.join(required))
    if (value['type'] != 'bottomTabs' or value['navigationOwner'] != 'container'
            or value['pageContentIncludesNavigation'] is not False):
        raise ValueError('mainContainer requires bottomTabs owned exclusively by the container')
    for key in ('id', 'sharedSectionId'):
        if not isinstance(value[key], str) or not re.fullmatch(r'[A-Za-z][A-Za-z0-9_-]*', value[key]):
            raise ValueError(f'Invalid mainContainer.{key}')
    tabs = value['tabs']
    if not isinstance(tabs, list) or len(tabs) < 2:
        raise ValueError('mainContainer.tabs must contain at least two tabs in display order')
    for tab in tabs:
        if not isinstance(tab, dict) or any(not isinstance(tab.get(key), str) or not tab[key]
                                             for key in ('id', 'screenId', 'elementId', 'label')):
            raise ValueError('Each mainContainer tab needs id, screenId, elementId and label')
    for key in ('id', 'screenId', 'elementId'):
        if len({tab[key] for tab in tabs}) != len(tabs):
            raise ValueError(f'Duplicate mainContainer tab {key}')
    if value['defaultTab'] not in {tab['id'] for tab in tabs}:
        raise ValueError('Unknown mainContainer.defaultTab')
    pages = {page['screenId']: page for page in document.get('pages', [])}
    for tab in tabs:
        page = pages.get(tab['screenId'])
        if page is None or page.get('type', 'page') != 'page':
            raise ValueError(f'Unknown mainContainer page: {tab["screenId"]}')
        sections = [section for section in page.get('sections', [])
                    if section.get('sectionId') == value['sharedSectionId']]
        if len(sections) != 1 or not {tab['elementId'] for tab in tabs} <= set(sections[0].get('elementIds', [])):
            raise ValueError(f'Missing mainContainer shared section/elements: {tab["screenId"]}')
    return copy.deepcopy(value)


def split_navigation_html(html, container):
    """Remove navigation from a state projection, retaining a separate visual reference."""
    from .interaction_inputs import Dom

    dom = Dom(html)
    sections = [node for node in dom.root.walk()
                if node.attrs.get('data-section-id') == container['sharedSectionId']]
    if len(sections) != 1:
        raise ValueError(f'Expected one shared navigation section {container["sharedSectionId"]}')
    section = sections[0]
    controls = {node.attrs.get('data-element-id') for node in section.walk()}
    if not {tab['elementId'] for tab in container['tabs']} <= controls:
        raise ValueError('Shared navigation HTML is missing declared tab elements')
    reference = section.render(('script',))
    head = next((node.render(('script',)) for node in dom.root.walk() if node.tag == 'head'), '<head/>')
    body = next(node for node in dom.root.walk() if node.tag == 'body')
    # A page projection can contain large illustration defs from other states. Only copy
    # SVG definitions actually referenced by the shared navigation or its stylesheet.
    pattern = r'(?:url\(\s*[\"\']?#|(?:href|xlink:href)=[\"\']#)([\w.-]+)'
    referenced = set(re.findall(pattern, reference + head))
    nodes = {node.attrs['id']: node for node in dom.root.walk() if node.attrs.get('id')}
    definitions = {}
    while referenced - definitions.keys():
        name = next(iter(referenced - definitions.keys()))
        content = nodes[name].render() if name in nodes else ''
        definitions[name] = content
        referenced.update(re.findall(pattern, content))
    defs = ''.join(definitions.values())
    for parent in dom.root.walk():
        parent.children = [child for child in parent.children if child is not section]
    # Keep CSS/defs and body classes for the host's navigation visual reference.
    reference = '<html>' + head + body.opening + '<svg>' + defs + '</svg>' + reference + '</body></html>'
    return dom.root.render(('script',)), reference


def prepare_navigation_reference(html, resources):
    """Keep bar styles/assets without sending the entire page stylesheet to host generation."""
    from .interaction_inputs import Dom
    from .compose_utils import _compose_vm_mask, _compose_vm_close
    from .native_assets import replace_inline_bitmap_urls

    dom = Dom(html)
    nav = next(node for node in dom.root.walk() if node.tag == 'nav' or
               node.attrs.get('data-section-id'))
    classes = {name for node in nav.walk() for name in node.attrs.get('class', '').split()}
    ids = {node.attrs['id'] for node in nav.walk() if node.attrs.get('id')}
    selectors = [r'\.' + re.escape(name) + r'(?![\w-])' for name in classes]
    selectors += [r'#' + re.escape(name) + r'(?![\w-])' for name in ids]
    selectors += [r':root\b', r'(?:^|,)\s*(?:html|body|svg|path|a|span|\*)(?:\s*:[\w-]+(?:\([^)]*\))?)*\s*(?=,|$)',
                  r'\[aria-current(?:[\]=])']
    relevant = re.compile('|'.join(selectors))

    def css_subset(css):
        mask = _compose_vm_mask(css)
        cursor, kept = 0, []
        while (opening := mask.find('{', cursor)) >= 0:
            closing = _compose_vm_close(mask, opening)
            selector = mask[cursor:opening].strip()
            if re.search(r'@(?:media|supports|layer|container)\b', selector):
                contents = css_subset(css[opening + 1:closing])
                if contents:
                    kept.append(css[cursor:opening + 1] + contents + '}')
            elif relevant.search(selector) or re.search(r'@(?:font-face|keyframes|property)\b', selector):
                kept.append(css[cursor:closing + 1])
            cursor = closing + 1
        return ''.join(kept)

    for node in dom.root.walk():
        if node.tag == 'style':
            node.children = [css_subset(''.join(child for child in node.children if isinstance(child, str)))]
    html = replace_inline_bitmap_urls(dom.root.render(), resources)
    css_resources = [dict(resource, content=replace_inline_bitmap_urls(css_subset(resource['content']), resources)) for resource in resources
                     if resource.get('name', '').endswith('.css') and isinstance(resource.get('content'), str)]
    references = html + ''.join(resource['content'] for resource in css_resources)
    assets = [{key: value for key, value in resource.items() if key != 'inlineData'} for resource in resources
              if resource.get('asset') and (resource['name'] in references or
                  resource.get('inlineData') and resource['inlineData'] in references)]
    return html, [*css_resources, *assets]


def attach_main_container_actions(container, actions):
    """Move repeated page tab events to one local container owner without losing IDs."""
    pages = {tab['screenId'] for tab in container['tabs']}
    controls = {tab['elementId']: tab for tab in container['tabs']}
    covered = set()
    for action in actions:
        elements = action.get('triggerElementIds') or []
        if action['screen'] not in pages or not set(elements) & controls.keys():
            continue
        targets = {target['screen'] for target in action.get('targets', []) if target['type'] == 'page'}
        if len(elements) != 1 or elements[0] not in controls or targets != {controls[elements[0]]['screenId']}:
            raise ValueError(f'Conflicting mainContainer tab action: {action["id"]}')
        if action.get('apiBinding') or action.get('platformPermission'):
            raise ValueError(f'mainContainer tab action must be local navigation: {action["id"]}')
        action.update(navigationOwner=container['id'], actionKind='select_tab', execution='local',
                      tabId=controls[elements[0]]['id'], routeTypeAppliesTo='mainContainer.content')
        action.pop('requiresBusinessWiring', None)
        covered.add((action['screen'], elements[0]))
    missing = {(page, element) for page in pages for element in controls} - covered
    if missing:
        raise ValueError('Missing mainContainer tab actions: ' + str(sorted(missing)))


def main_container_prompt(navigation, platform):
    container = navigation.get('mainContainer')
    if not container:
        return ''
    from .app_builder2 import deduplicate_prompt_resources
    payload = deduplicate_prompt_resources([container])
    platform_rules = {
        'compose': '''Implement @Composable Builder2MainContainer and @Composable Builder2MainBottomTabs.
Builder2MainContainer alone calls Builder2MainBottomTabs once in its bottomBar. The latter renders
the declared tabs from the supplied visual reference. Put the active tab content/child navigation
inside the container. Keep each page's existing typed composable destination and callback contract.
Page composables must not render the shared bar, including through helper composables.''',
        'flutter': '''Implement Builder2MainContainer and Builder2MainBottomTabs widgets (their State classes
may own rendering). Builder2MainContainer alone instantiates Builder2MainBottomTabs once as its
bottomNavigationBar. Keep the existing standalone typed GoRouteData page routes. In the product
MaterialApp.router.builder, wrap the router child in the main container only when its active route
is a declared tab page. Derive selectedTab from the active route and use router.go on a different
tab; reselect is a no-op. Preserve a stable container key. This builder is preserved by the script's
debug-index wrapper. All tab page routes and prototype page-index routes enter this same container.
Page widgets must not render the shared bar, including through helper widgets.''',
        'android': '''Implement Builder2MainContainerActivity, using one builder2_main_container.xml layout
with a content frame and one include of builder2_main_bottom_tabs.xml. The included layout owns
all declared tab element IDs and their listeners are installed only by the container Activity.
Tab pages are content-only Fragments/Views. Preserve their page/model interfaces and entry
Activities as delegates to the container with the requested tab. Do not start another container
on a tab click. Both Java and Kotlin must follow this contract. No page layout includes the bar.''',
    }
    if platform == 'android':
        from .fragment_lifecycle import RULES
        platform_rules[platform] += RULES
    return '\nSHARED MAIN CONTAINER CONTRACT:\n' + json.dumps(payload, ensure_ascii=False) + '\n' + '''
The document explicitly assigns one bottom navigation to one main container. Repeated navigation
in page HTML is a visual reference to the same bar, never page-owned UI. Page projections omit it.
Generate the shared bar during foundation planning; reserve the container implementation for host
assembly. Page batches generate content only. Preserve every original tab interaction ID as a
container-owned local select_tab event; do not require a page control for these events.
Use the declared tab order/default. Selected styling comes from the active tab, never a fixed
aria-current sample. Clicking the current tab is a no-op. Switching tabs replaces the content
inside the existing container, without pushing another main container. For select_tab actions,
routeType applies to mainContainer.content; replaceRoot does not recreate the application host.
Entering a tab page from
startup, Back, a deep link or the debug page index must use the same container and select that tab.
Non-tab routes must follow the documented navigation; do not add the bar to unrelated pages.
Do not remove callbacks, data receivers, page identity or state contracts to share navigation.
''' + platform_rules[platform] + '\n'


def validate_main_container_sources(files, navigation, platform, *, phase='complete'):
    """Reject missing/duplicated bar ownership before accepting generated or repaired sources.

    This verifies source ownership, not runtime route/state behavior. Existing navigation and
    compilation checks still validate the full generated project.
    """
    container = navigation.get('mainContainer')
    if not container:
        return
    from .builder2_utils import PhaseValidationError
    from .compose_utils import _compose_vm_mask

    paths = [item['path'] for item in files if item['path'].endswith(('.kt', '.java', '.dart', '.xml'))]

    def fail(message, locations=None):
        raise PhaseValidationError('Shared main container: ' + message, locations or paths)

    if platform == 'android':
        suffix = '/res/layout/builder2_main_bottom_tabs.xml'
        bars = [item for item in files if item['path'].endswith(suffix)]
        if phase == 'batch':
            if bars:
                fail('page batch must not own the shared navigation layout')
        elif len(bars) != 1:
            fail('need exactly one builder2_main_bottom_tabs.xml')
        elements = {tab['elementId'] for tab in container['tabs']}
        hosts = []
        for item in files:
            if not item['path'].endswith('.xml') or '/res/layout/' not in item['path']:
                continue
            try:
                root = ET.fromstring(item['content'])
            except ET.ParseError:
                continue  # XML syntax is checked by the normal project validator/compiler.
            ids = {node.get('{http://schemas.android.com/apk/res/android}id', '').rsplit('/', 1)[-1]
                   for node in root.iter()}
            if ids & elements and not item['path'].endswith(suffix):
                fail('tab controls may only be declared in the shared navigation layout', [item['path']])
            includes = [node for node in root.iter() if node.tag == 'include'
                        and node.get('layout') == '@layout/builder2_main_bottom_tabs']
            if includes:
                if not item['path'].endswith('/res/layout/builder2_main_container.xml') or len(includes) != 1:
                    fail('only the main container may include the shared bar once', [item['path']])
                hosts.append(item['path'])
        if bars:
            ids = {node.get('{http://schemas.android.com/apk/res/android}id', '').rsplit('/', 1)[-1]
                   for node in ET.fromstring(bars[0]['content']).iter()}
            if not elements <= ids:
                fail('shared navigation layout is missing declared tab controls', [bars[0]['path']])
        if phase == 'complete':
            if len(hosts) != 1:
                fail('the main container must include the shared bar exactly once')
            host_sources = [item for item in files if item['path'].endswith(('.kt', '.java'))
                            and re.search(r'\bclass\s+Builder2MainContainerActivity\b', _compose_vm_mask(item['content']))]
            if len(host_sources) != 1 or not re.search(r'\b(?:R\.layout\.builder2_main_container|Builder2MainContainerBinding)\b',
                                                     _compose_vm_mask(host_sources[0]['content'])):
                fail('the container Activity must inflate its declared container layout')
        from .fragment_lifecycle import validate_fragment_lifecycle
        validate_fragment_lifecycle(files)
        return

    # Track declaration bodies rather than accepting comments, string literals or unused imports.
    declarations, calls = [], []
    custom_bars = []
    for item in files:
        suffix = '.kt' if platform == 'compose' else '.dart'
        if not item['path'].endswith(suffix):
            continue
        mask = _compose_vm_mask(item['content'])
        if platform == 'compose':
            from .kotlin_source import function_nodes, child, text, walk, parse, callee
            raw = item['content'].encode('utf-8')
            scopes = []
            callbacks = {}
            state_inputs = {}
            for node in function_nodes(item['content']):
                name = text(node.child_by_field_name('name'))
                body = child(node, 'function_body')
                if body:
                    start = len(raw[:body.start_byte].decode('utf-8'))
                    end = len(raw[:body.end_byte].decode('utf-8'))
                    scopes.append((name, start, end))
                    parameters = text(child(node, 'function_value_parameters'))
                    callbacks[name] = set(re.findall(r'\b(\w+)\s*:\s*\([^)]*\)\s*->\s*Unit', parameters))
                    state_inputs[name] = {parameter for parameter, type_ in re.findall(r'\b(\w+)\s*:\s*([\w.]+)', parameters)
                                          if type_.rsplit('.', 1)[-1] not in {'Modifier', 'Boolean'}
                                          and parameter not in callbacks[name]}
        else:
            from .native_navigation import _dart_class_bodies
            scopes = list(_dart_class_bodies(mask))
        for name, start, end in scopes:
            declarations.append((name, item['path']))
        symbols = {'Builder2MainContainer', 'Builder2MainBottomTabs', 'NavigationBar', 'NavigationRail',
                   'BottomNavigationBar', 'NavigationBarItem', 'BottomNavigationView'}
        if platform == 'compose':
            # A parameterized call with a trailing lambda has nested call_expression
            # nodes for the same invocation; count the callee location only once.
            nodes = [node for node in walk(parse(item['content'])) if node.type == 'call_expression']
            found = list(dict.fromkeys((text(callee(node)).rsplit('.', 1)[-1],
                                       len(raw[:node.start_byte].decode('utf-8'))) for node in nodes))
            imports = {alias or target.rsplit('.', 1)[-1]: target for target, alias in re.findall(
                r'(?m)^\s*import\s+([\w.]+)(?:\s+as\s+(\w+))?\s*$', mask)}
            wildcard_row = bool(re.search(r'(?m)^\s*import\s+androidx\.compose\.foundation\.layout\.\*', mask))
            seen_groups = set()
            for node in nodes:
                called = text(callee(node))
                resolved = imports.get(called, called)
                if resolved != 'androidx.compose.foundation.layout.Row' and not (called == 'Row' and wildcard_row):
                    continue
                lambda_ = child(node, 'annotated_lambda')
                inner = next((part for part in node.named_children if part.type == 'call_expression'), node)
                args = text(child(inner, 'value_arguments'))
                if lambda_ is None or not re.search(r'\bselectableGroup\s*\(', _compose_vm_mask(args)):
                    continue
                position = len(raw[:node.start_byte].decode('utf-8'))
                owner = next((name for name, start, end in sorted(scopes, key=lambda row: row[2] - row[1])
                              if start <= position < end), '')
                if owner != 'Builder2MainBottomTabs':
                    continue
                body = _compose_vm_mask(text(lambda_))
                from .compose_utils import _compose_vm_arguments, _compose_vm_close
                for selection in re.finditer(r'\bselectable\s*\(', body):
                    opening = selection.end() - 1
                    args = _compose_vm_arguments(body, opening, _compose_vm_close(body, opening))
                    named = {match[1]: match[2] for arg in args
                             if (match := re.fullmatch(r'\s*(\w+)\s*=\s*([\s\S]+)', arg))}
                    selected = named.get('selected', '').strip()
                    comparison = selected
                    if re.fullmatch(r'\w+', selected):
                        declaration = re.search(rf'\bval\s+{re.escape(selected)}\s*=\s*([\w.]+\s*==\s*[\w.]+)', body)
                        comparison = declaration[1] if declaration else ''
                    operands = re.fullmatch(r'([\w.]+)\s*==\s*([\w.]+)', comparison)
                    state_driven = bool(operands and operands[1] != operands[2] and any(
                        re.search(r'\b' + re.escape(parameter) + r'\b', comparison)
                        for parameter in state_inputs.get(owner, set())))
                    has_callback = any(re.search(r'\b' + re.escape(name) + r'\s*\(', named.get('onClick', ''))
                                       for name in callbacks.get(owner, set()))
                    if state_driven and has_callback and named.get('role', '').strip() == 'Role.Tab':
                        seen_groups.add(position)
            custom_bars.extend(item['path'] for _ in seen_groups)
        else:
            found = [(call[1], call.start()) for call in re.finditer(
                r'\b(Builder2MainContainer|Builder2MainBottomTabs|NavigationBar|NavigationRail|BottomNavigationBar|NavigationBarItem|BottomNavigationView)\s*\(', mask)]
        for symbol, position in found:
            if symbol not in symbols:
                continue
            scope = next((name for name, start, end in sorted(scopes, key=lambda row: row[2] - row[1])
                          if start <= position < end), '')
            if platform == 'flutter' and symbol == scope:
                continue  # The widget constructor declaration is not a render call.
            calls.append((symbol, scope, item['path']))
    bar_owners = {'Builder2MainBottomTabs', '_Builder2MainBottomTabsState'}
    host_owners = {'Builder2MainContainer', '_Builder2MainContainerState'}
    for symbol, owner, path in calls:
        if symbol == 'Builder2MainContainer':
            if phase == 'batch':
                fail('page batches must not create another main container', [path])
            continue
        if symbol == 'Builder2MainBottomTabs':
            if owner not in host_owners:
                fail('only Builder2MainContainer may render Builder2MainBottomTabs', [path])
        elif owner not in bar_owners:
            fail(f'{symbol} is page-owned or outside Builder2MainBottomTabs', [path])
    bars = [path for name, path in declarations if name == 'Builder2MainBottomTabs']
    if phase == 'batch':
        if bars or any(name in host_owners for name, path in declarations):
            fail('page batch must not implement the container or shared navigation')
        return
    if len(bars) != 1:
        fail('need exactly one Builder2MainBottomTabs implementation')
    native_bars = [path for symbol, owner, path in calls
                   if symbol in {'NavigationBar', 'BottomNavigationBar', 'BottomNavigationView'} and owner in bar_owners]
    if len(native_bars) + len(custom_bars) != 1:
        fail('shared navigation must render exactly one native bottom navigation widget', bars)
    if phase == 'complete':
        hosts = [path for name, path in declarations if name == 'Builder2MainContainer']
        if (len(hosts) != 1 or sum(symbol == 'Builder2MainBottomTabs' for symbol, owner, path in calls) != 1
                or sum(symbol == 'Builder2MainContainer' for symbol, owner, path in calls) != 1):
            fail('one main container must actually render the shared bottom navigation exactly once')
        if platform == 'compose':
            from .builder2_utils import _functions, _reaches_graph
            functions = _functions(files)
            roots = [function for function in functions if function['name'] == 'AppNavHost'
                     and not function['private'] and not function.get('owner_class')]
            reachable = {}
            for root in roots:
                _reaches_graph(root, functions, set(), reachable, files)
            if not any(function['name'] == 'Builder2MainContainer' for function in reachable.values()):
                fail('AppNavHost must actually render Builder2MainContainer', hosts)
        else:
            from .native_navigation import _named_arguments, _flutter_product_builder
            rendered = False
            for item in files:
                if not item['path'].endswith('.dart'):
                    continue
                for call in re.finditer(r'\bMaterialApp\s*\.\s*router\s*\(', _compose_vm_mask(item['content'])):
                    args = _named_arguments(item['content'], call.end() - 1)
                    builder = _flutter_product_builder(args.get('builder', ''))
                    if re.search(r'\bBuilder2MainContainer\s*\(', _compose_vm_mask(builder)):
                        rendered = True
            if not rendered:
                fail('MaterialApp.router product builder must actually render Builder2MainContainer', hosts)
