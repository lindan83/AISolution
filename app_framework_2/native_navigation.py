"""Source checks for standalone interaction-document routes outside Compose."""

import json
import posixpath
import re
import xml.etree.ElementTree as ET
from functools import lru_cache
from pathlib import Path

from .android_utils import normalize_screen_id
from .compose_utils import _compose_vm_arguments, _compose_vm_close, _compose_vm_mask


FLUTTER_PROTOTYPE_INDEX = 'lib/core/router/builder2_prototype_navigation.dart'
FLUTTER_PROTOTYPE_ROUTES = 'lib/core/router/builder2_page_registry.dart'
_FLUTTER_REGISTRY_ALIAS = 'builder2PageRegistry'


NATIVE_PROTOTYPE_NAVIGATION_RULES = {
    'android': '''
ANDROID PROTOTYPE NAVIGATION:
- Implement one distinct registered Activity for each standalone page. Use the page ID in
  PascalCase followed by Activity (e.g. login_by_otp -> LoginByOtpActivity).
- The builder supplies the debug-only page index Activity. Keep the product launcher on the
  declared start screen. Use explicit Activity destinations for all documented product transitions.
- The builder also owns app/src/debug/AndroidManifest.xml. Do not generate another debug
  launcher, index Activity or index manifest declaration.
- Each Activity must render with initial UI state if opened without Intent extras for UI review.
''',
    'flutter': '''
FLUTTER PROTOTYPE NAVIGATION:
- Put the actual application router in one GoRouter declaration with routes: $appRoutes. Supply
  one top-level GoRouteData class per standalone page in that library or one of its part files.
  Use the page ID in PascalCase followed by Route. The route build method must
  render its corresponding <PageId>Page or <PageId>Screen directly. Each route must render its own
  page without required preview parameters. Keep the constructors and product transitions typed.
- The framework supplies the @TypedGoRoute annotations, startup location, generated router part
  directive and debug index. Do not emit route annotations, duplicate path tables, or debug
  index code. For new routes the path is '/' followed by the exact page ID. Use the typed
  route's location if product navigation needs the URI.
- In the actual MaterialApp.router reference the GoRouter above as routerConfig. The framework
  wraps its child for debug review and preserves an existing product MaterialApp builder.
- A MaterialApp.router builder is above the routed Navigator. Product feedback controls there
  must work without that Navigator's Overlay. For icon buttons above it, give the button an
  accessible Semantics label without an IconButton tooltip. Use a tooltip only inside an Overlay.
- Implement back actions through public navigation APIs. When returning to a caller, pop the
  existing route so its input is retained. For a system-style fallback use the active GoRouter's
  routerDelegate.popRoute() and honor its boolean result (including intercepted pops).
  Call SystemNavigator.pop() from package:flutter/services.dart only if the back action's
  fallback is to close the app. Never dispatch a binding-level handlePopRoute call from app code.
- For a generated Android host using the template's AGP 9 built-in Kotlin, preserve
  the standard android { ... } block and compilerOptions. Flutter needs the
  namespace declaration inside that block to launch before the APK exists.
  Do not apply org.jetbrains.kotlin.android alongside built-in Kotlin.
''',
}


def validate_flutter_back_dispatch(files):
    """Reject the protected binding entry point on generated Flutter source."""
    from .builder2_utils import PhaseValidationError

    findings = []
    for item in files:
        path = item['path']
        if not path.endswith('.dart') or path.endswith('.g.dart'):
            continue
        source = _compose_vm_mask(item['content'])
        call = re.search(r'\bWidgetsBinding\s*\.\s*instance\s*\.\s*handlePopRoute\b', source)
        if call:
            findings.append((path, source.count('\n', 0, call.start()) + 1))
    if findings:
        locations = ', '.join(f'{path}:{line}' for path, line in findings)
        raise PhaseValidationError(
            f'{locations}: WidgetsBinding.instance.handlePopRoute is protected. '
            'Use public Navigator or GoRouter APIs and preserve the declared back behavior.',
            [path for path, _ in findings],
        )


def include_flutter_prototype_index(files):
    template = Path(__file__).parent / 'template/flutter/Builder2PrototypeNavigation.dart'
    source = template.read_text(encoding='utf-8')
    return [item for item in files if item['path'] != FLUTTER_PROTOTYPE_INDEX] + [
        {'path': FLUTTER_PROTOTYPE_INDEX, 'content': source}
    ]


def android_page_activities(files, navigation):
    from .kotlin_source import child, children, declaration_name, parse, text, type_key, type_names

    pages = navigation['pages']
    activities = {page: [] for page in pages}
    declarations = {}
    for item in files:
        suffix = Path(item['path']).suffix
        if suffix == '.kt':
            root = parse(item['content'])
            package = child(root, 'package_header')
            namespace = text(child(package, 'qualified_identifier')) if package is not None else ''
            classes = [node for node in root.named_children if node.type == 'class_declaration' or (
                node.type == 'ERROR' and any(token.type == 'class' for token in node.children)
                and child(node, 'delegation_specifiers') is not None
            )]
            for declaration in classes:
                name = declaration_name(declaration)
                names = type_names(root, declaration)
                parents = []
                delegation = child(declaration, 'delegation_specifiers')
                specs = children(delegation, 'delegation_specifier') if delegation is not None else []
                for spec in specs:
                    parent = child(spec, 'user_type')
                    constructor = child(spec, 'constructor_invocation')
                    if parent is None and constructor is not None:
                        parent = child(constructor, 'user_type')
                    if parent is not None:
                        parents.append(type_key(parent, names).split('<', 1)[0])
                qualified = f'{namespace}.{name}' if namespace else name
                declarations.setdefault(qualified, []).append((name, namespace, parents))
        elif suffix == '.java':
            mask = _compose_vm_mask(item['content'])
            package = re.search(r'(?m)^\s*package\s+([\w.]+)', mask)
            if not package:
                continue
            namespace = package[1]
            imports = {name.rsplit('.', 1)[-1]: name for name in re.findall(
                r'(?m)^\s*import\s+([\w.]+)\s*;', mask)}
            for name, parent in re.findall(r'\bclass\s+(\w+)\s*(?:<[^{};]+>)?\s+extends\s+([\w.]+)', mask):
                qualified = f'{namespace}.{name}'
                declarations.setdefault(qualified, []).append((name, namespace, [imports.get(parent, parent)]))

    terminals = {'android.app.Activity', 'androidx.activity.ComponentActivity',
                 'androidx.appcompat.app.AppCompatActivity'}

    def is_activity(qualified, seen):
        if qualified in terminals:
            return True
        candidates = declarations.get(qualified, [])
        if len(candidates) != 1 or qualified in seen:
            return False
        _, namespace, parents = candidates[0]
        for parent in parents:
            target = parent if '.' in parent else f'{namespace}.{parent}'
            if ('.' not in parent and target not in declarations
                    and parent in {'Activity', 'ComponentActivity', 'AppCompatActivity'}):
                return True
            if is_activity(target, seen | {qualified}):
                return True
        return False

    for qualified, candidates in declarations.items():
        if len(candidates) != 1 or not is_activity(qualified, set()):
            continue
        name = candidates[0][0]
        for page in pages:
            if normalize_screen_id(page) + 'activity' == normalize_screen_id(name):
                activities[page].append(qualified)
    problems = [page for page, sources in activities.items() if len(sources) != 1]
    if problems:
        raise ValueError('Standalone pages need distinct Android Activity destinations: ' + ', '.join(problems))
    destinations = {page: names[0] for page, names in activities.items()}
    if len(set(destinations.values())) != len(pages):
        raise ValueError('Standalone pages share an Android Activity destination')
    return destinations


def install_android_prototype_index(config, navigation, files):
    """Install an explicit-intent page index in the Android debug source set."""
    from .android_utils import android_source_language

    activities = android_page_activities(files, navigation)
    debug = Path(config.project_dir) / 'app/src/debug'
    class_name = 'Builder2PrototypePagesActivity'
    path = debug / 'java' / config.namespace.replace('.', '/') / class_name
    path.parent.mkdir(parents=True, exist_ok=True)
    if android_source_language(config) == 'java':
        buttons = '\n'.join(f'        addPage(list, "{page}", {activity}.class);'
                            for page, activity in activities.items())
        code = f'''package {config.namespace};

import android.app.Activity;
import android.content.Intent;
import android.os.Bundle;
import android.widget.Button;
import android.widget.LinearLayout;
import android.widget.ScrollView;

public final class {class_name} extends Activity {{
    @Override protected void onCreate(Bundle state) {{
        super.onCreate(state);
        ScrollView scroll = new ScrollView(this);
        LinearLayout list = new LinearLayout(this);
        list.setOrientation(LinearLayout.VERTICAL);
        scroll.addView(list);
        setContentView(scroll);
{buttons}
    }}

    private void addPage(LinearLayout list, String label, Class<? extends Activity> destination) {{
        Button button = new Button(this);
        button.setText(label);
        button.setOnClickListener(view -> startActivity(new Intent(this, destination)));
        list.addView(button);
    }}
}}
'''
        path.with_suffix('.java').write_text(code, encoding='utf-8')
    else:
        buttons = '\n'.join(f'        addPage(list, "{page}", {activity}::class.java)'
                            for page, activity in activities.items())
        code = f'''package {config.namespace}

import android.app.Activity
import android.content.Intent
import android.os.Bundle
import android.widget.Button
import android.widget.LinearLayout
import android.widget.ScrollView

class {class_name} : Activity() {{
    override fun onCreate(state: Bundle?) {{
        super.onCreate(state)
        val list = LinearLayout(this).apply {{ orientation = LinearLayout.VERTICAL }}
        setContentView(ScrollView(this).apply {{ addView(list) }})
{buttons}
    }}

    private fun addPage(list: LinearLayout, label: String, destination: Class<out Activity>) {{
        val button = Button(this)
        button.text = label
        button.setOnClickListener {{ startActivity(Intent(this, destination)) }}
        list.addView(button)
    }}
}}
'''
        path.with_suffix('.kt').write_text(code, encoding='utf-8')
    from .android_manifest_rules import ensure_debug_index_manifest
    ensure_debug_index_manifest(config.project_dir, config.namespace)


def validate_written_android_navigation(config, navigation):
    from .android_manifest_rules import validate_project_activity_declarations
    validate_project_activity_declarations(config.project_dir, 'android', config.namespace)
    main = Path(config.project_dir) / 'app/src/main'
    files = [{'path': path.name, 'content': path.read_text(encoding='utf-8')}
             for source in ('java', 'kotlin') for path in (main / source).rglob('*')
             if path.suffix in {'.java', '.kt'}]
    activities = android_page_activities(files, navigation)
    android = '{http://schemas.android.com/apk/res/android}name'
    manifest = ET.parse(main / 'AndroidManifest.xml')
    declared = {node.get(android): node for node in manifest.findall('application/activity')}
    missing = sorted(set(activities.values()) - declared.keys())
    if missing:
        raise ValueError('Android manifest is missing standalone Activity destinations: ' + ', '.join(missing))
    launchers = {name for name, node in declared.items() if any(
        filter_.find(f'action[@{android}="android.intent.action.MAIN"]') is not None
        and filter_.find(f'category[@{android}="android.intent.category.LAUNCHER"]') is not None
        for filter_ in node.findall('intent-filter'))}
    if launchers != {activities[navigation['start_screen']]}:
        raise ValueError('Android launcher must render the declared start page: ' + navigation['start_screen'])
    debug = main.parent / 'debug'
    index = 'Builder2PrototypePagesActivity'
    if not any(node.get(android) == config.namespace + '.' + index
               for node in ET.parse(debug / 'AndroidManifest.xml').findall('application/activity')):
        raise ValueError('Android debug page index is missing from the manifest')
    indexes = [path for path in debug.rglob(index + '.*') if path.suffix in {'.java', '.kt'}]
    if len(indexes) != 1:
        raise ValueError('Expected one Android debug page index implementation')
    source = indexes[0].read_text(encoding='utf-8')
    for page, activity in activities.items():
        if not re.search(r'\baddPage\(list,\s*"' + re.escape(page + '", ' + activity) + r'(?:\.class|::class\.java)\)', source):
            raise ValueError('Android debug page index cannot open: ' + page)


def _flutter_application_router(files):
    sources = {Path(item['path']): item['content'] for item in files
               if item['path'].endswith('.dart') and not item['path'].endswith('.g.dart')}
    active_sources = _dart_import_closure(sources, Path('lib/main.dart'))
    hosts = [(path, code, match) for path, code in active_sources.items()
             for match in re.finditer(r'\bMaterialApp\.router\s*\(', _compose_vm_mask(code))]
    if len(hosts) != 1:
        raise ValueError('Flutter prototype needs one MaterialApp.router host')
    host_path, host, host_call = hosts[0]
    host_args = _named_arguments(host, host_call.end() - 1)
    router = host_args.get('routerConfig', '')
    if not re.fullmatch(r'(?:\w+\.)?\w+', router):
        raise ValueError('Flutter MaterialApp.router must reference the application GoRouter')
    owner, _, member = router.rpartition('.')
    package = _flutter_app_package(files)
    visible = _dart_router_libraries(sources, host_path, owner or member, package)
    masks = {path: _compose_vm_mask(sources[path]) for path in visible}
    host_mask = masks[host_path]
    host_classes = [(start, end) for _, start, end in _dart_class_bodies(host_mask)
                    if start <= host_call.start() < end]
    assignment = re.compile(r'(?<![\w.])' + re.escape(member) + r'\s*=(?!=)\s*')
    if not owner and host_classes:
        start, end = host_classes[0]
        assignments = [(host_path, match) for match in assignment.finditer(host_mask, start, end)]
    else:
        assignments = []
    if not assignments:
        for path, mask in masks.items():
            if owner:
                for name, start, end in _dart_class_bodies(mask):
                    if name == owner:
                        assignments.extend((path, match) for match in _dart_scope_matches(mask, assignment, start, end))
            else:
                assignments.extend((path, match) for match in _dart_scope_matches(mask, assignment))
    if len(assignments) == 1:
        path, match = assignments[0]
        constructor = _dart_router_initializer(masks[path], match.end())
        if constructor:
            name, opening = constructor
            locations = [(path, opening)] if name == 'GoRouter' else _dart_router_factories(sources, path, name, package)
            if len(locations) == 1:
                path, opening = locations[0]
                return sources, host_path, host_call.end() - 1, router, path, opening
    raise ValueError(f'Flutter application GoRouter definition is missing or ambiguous: '
                     f'{host_path} routerConfig: {router}. Use one GoRouter initializer or a function '
                     'that directly returns its constructor.')


def _dart_scope_matches(mask, pattern, start=0, end=None):
    """Find declarations at one delimiter level, skipping nested Dart expressions."""
    end = len(mask) if end is None else end
    boundary = re.compile(r'[({\[]')
    cursor = start
    for match in pattern.finditer(mask, start, end):
        if match.start() < cursor:
            continue
        while opening := boundary.search(mask, cursor, match.start()):
            cursor = _compose_vm_close(mask, opening.start()) + 1
            if cursor > match.start():
                break
        if cursor <= match.start():
            yield match
            cursor = match.start()


def _dart_class_bodies(mask):
    declaration = re.compile(r'\bclass\s+(\w+)\b[^{};]*\{')
    for match in _dart_scope_matches(mask, declaration):
        opening = match.end() - 1
        yield match[1], opening + 1, _compose_vm_close(mask, opening)


def _dart_router_libraries(sources, path, name, package):
    yield path
    if name.startswith('_'):
        return
    seen = {path}
    pending = [(path, 'import')]
    while pending:
        origin, directive = pending.pop()
        for target, alias, filters in _dart_library_imports(sources, origin, directive, package):
            if alias or target in seen or not all((name in names) == (kind == 'show') for kind, names in filters):
                continue
            seen.add(target)
            yield target
            pending.append((target, 'export'))


def _dart_router_initializer(mask, start):
    call = re.match(r'(\w+)\s*\(', mask[start:])
    if call:
        opening = start + call.end() - 1
        closing = _compose_vm_close(mask, opening)
        if re.match(r'\s*;', mask[closing + 1:]):
            return call[1], opening
    return None


def _dart_router_factories(sources, path, name, package):
    declaration = re.compile(r'\bGoRouter\s+' + re.escape(name) + r'\s*\(')
    factories = []
    for target in _dart_router_libraries(sources, path, name, package):
        mask = _compose_vm_mask(sources[target])
        for match in _dart_scope_matches(mask, declaration):
            parameters_end = _compose_vm_close(mask, match.end() - 1)
            body = re.match(r'\s*(=>|\{\s*return\b)\s*', mask[parameters_end + 1:])
            if not body:
                continue
            constructor = _dart_router_initializer(mask, parameters_end + 1 + body.end())
            if constructor and constructor[0] == 'GoRouter':
                opening = constructor[1]
                if body[1] != '=>' and not re.match(r'\s*;\s*\}', mask[_compose_vm_close(mask, opening) + 1:]):
                    continue
                factories.append((target, opening))
    return factories


def _flutter_router_library(sources, path):
    parts = _dart_directives(sources[path], 'part')
    return [path, *(part for uri in parts if (part := Path(posixpath.normpath(path.parent / uri))) in sources)]


def _flutter_app_package(files):
    pubspec = next((item['content'] for item in files if item['path'] == 'pubspec.yaml'), '')
    match = re.search(r'(?m)^name\s*:\s*[\'"]?([a-z][a-z0-9_]*)\b', pubspec)
    return match[1] if match else None


def validate_flutter_prototype_navigation(files, navigation):
    """Verify typed destinations and the debug index on the MaterialApp's router."""
    sources, host_path, opening, router, path, router_opening = _flutter_application_router(files)
    host_args = _named_arguments(sources[host_path], opening)
    router_args = _named_arguments(sources[path], router_opening)
    if router_args.get('routes') != '$appRoutes':
        raise ValueError('Flutter application GoRouter must use the typed route library')
    resolve_path = _dart_route_literal_resolver(sources, path, _flutter_app_package(files))
    routes = {}
    for part in _flutter_router_library(sources, path):
        source = sources[part]
        mask = _compose_vm_mask(source)
        for declaration in re.finditer(r'@TypedGoRoute\s*<\s*(\w+)\s*>\s*\(', mask):
            symbol = declaration[1]
            args = _named_arguments(source, declaration.end() - 1)
            end = _compose_vm_close(mask, declaration.end() - 1)
            # Ignore annotations which do not own the following route class.
            definition = re.match(r'\s*(?:(?:base|final|sealed)\s+)?class\s+' + re.escape(symbol) + r'\s+extends\s+GoRouteData\b[^{};]*\{',
                                  mask[end + 1:])
            if not definition:
                continue
            if symbol in routes:
                raise ValueError('Duplicate Flutter typed route: ' + symbol)
            opening = end + definition.end()
            body = mask[opening + 1:_compose_vm_close(mask, opening)]
            page_name = normalize_screen_id(symbol).removesuffix('route')
            renders = {name for name in re.findall(r'(?:=>|\breturn)\s+(?:const\s+)?(\w+)\s*\(', body)
                       if normalize_screen_id(name) in {page_name + 'page', page_name + 'screen'}}
            if renders:
                routes[symbol] = args.get('path', '')
    index = host_args.get('builder', '')
    registry = sources.get(Path(FLUTTER_PROTOTYPE_ROUTES))
    if registry is not None:
        expected = {normalize_screen_id(page) + 'route': page for page in navigation['pages']}
        pages = {expected[normalize_screen_id(symbol)]: symbol for symbol in routes if normalize_screen_id(symbol) in expected}
        paths = _verified_flutter_route_paths(navigation, pages, routes, resolve_path, router_args)
        if (len(routes) != len(paths)
                or _flutter_registry_tokens(registry) != _flutter_registry_tokens(_render_flutter_page_registry(paths))
                or _flutter_registry_builder_args(index).get('router') != router
                or not any(target == Path(FLUTTER_PROTOTYPE_ROUTES) and alias == _FLUTTER_REGISTRY_ALIAS
                           for target, alias, _ in _dart_library_imports(sources, host_path, 'import', _flutter_app_package(files)))):
            raise ValueError('Flutter debug index must use the generated page registry on the active router')
        return
    if (navigation.get('guardedPrototypeWiring')
            and Path(FLUTTER_PROTOTYPE_INDEX) not in _dart_import_closure(sources, host_path)):
        raise ValueError('Flutter MaterialApp.router must import the builder-owned prototype page index')
    wrapper = re.fullmatch(r'\(\s*\w+\s*,\s*(\w+)\s*\)\s*=>\s*kDebugMode\s*\?\s*'
                           r'Builder2PrototypeNavigation\s*\(.*\)\s*:\s*\1!?', index, re.S)
    if not wrapper:
        raise ValueError('Flutter MaterialApp.router must expose the prototype index only in kDebugMode')
    index_args = _named_arguments(index, index.index('(', index.index('Builder2PrototypeNavigation')))
    if index_args.get('child') not in {wrapper[1], wrapper[1] + '!'}:
        raise ValueError('Flutter prototype index must render the router child')
    entries = index_args.get('pages', '')
    if not entries.startswith('{') or not entries.endswith('}'):
        raise ValueError('Flutter prototype index needs an explicit page callback map')
    pages = {}
    for entry in _compose_vm_arguments(entries, 0, len(entries) - 1):
        callback = re.fullmatch(r'''\s*(['"])([^'"]+)\1\s*:\s*\(\s*\)\s*=>\s*'''
                                + re.escape(router) + r'\.push(?:<\w+>)?\(\s*(?:const\s+)?'
                                r'(\w+)\(\s*\)\.location\s*\)', entry, re.S)
        if not callback or callback[2] in pages:
            raise ValueError('Flutter prototype entries must push distinct typed destinations on the active router')
        pages[callback[2]] = callback[3]
    _verified_flutter_route_paths(navigation, pages, routes, resolve_path, router_args)


def _verified_flutter_route_paths(navigation, pages, routes, resolve_path, router_args):
    missing = [page for page in navigation['pages'] if page not in pages
               or normalize_screen_id(pages[page]) != normalize_screen_id(page) + 'route'
               or pages[page] not in routes]
    if missing or set(pages) != set(navigation['pages']):
        raise ValueError('Flutter prototype index must register all standalone pages: ' + ', '.join(missing))
    paths = {page: resolve_path(routes[pages[page]]) for page in navigation['pages']}
    invalid = [page for page, resolved in paths.items() if not resolved.startswith('/') or ':' in resolved]
    if invalid:
        raise ValueError('Flutter prototype route needs a constant absolute path without parameters: '
                         + ', '.join(f'{page} ({routes[pages[page]]})' for page in invalid))
    if len(set(paths.values())) != len(pages):
        raise ValueError('Flutter standalone pages need distinct typed route paths')
    if resolve_path(router_args.get('initialLocation', '')) != paths[navigation['start_screen']]:
        raise ValueError('Flutter initialLocation must open the declared start page: ' + navigation['start_screen'])
    return paths


def _render_flutter_page_registry(paths):
    entries = '\n'.join(f'      {json.dumps(page)}: () => router.push<void>({json.dumps(path)}),'
                        for page, path in paths.items())
    return f'''// Generated by app_framework_2 from the standalone Flutter route registry.
import 'package:flutter/foundation.dart';
import 'package:flutter/widgets.dart';
import 'package:go_router/go_router.dart';

import 'builder2_prototype_navigation.dart';

TransitionBuilder buildIndex({{
  required GoRouter router,
  TransitionBuilder? appBuilder,
}}) {{
  return (context, child) {{
    final current = appBuilder == null ? child : appBuilder(context, child);
    final content = current ?? const SizedBox.shrink();
    if (!kDebugMode) return content;
    return Builder2PrototypeNavigation(pages: {{
{entries}
    }}, child: content);
  }};
}}
'''


def _flutter_registry_tokens(code):
    """Compare the generated registry while allowing normal Dart formatting."""
    tokens = re.findall(r'''//[^\n]*|/\*[\s\S]*?\*/|"(?:\\.|[^"\\])*"|'(?:\\.|[^'\\])*'|\w+|\S''', code)
    tokens = [token for token in tokens if not token.startswith(('//', '/*'))]
    return [token for index, token in enumerate(tokens)
            if token != ',' or index + 1 == len(tokens) or tokens[index + 1] not in {')', ']', '}'}]


def _flutter_registry_builder_args(builder):
    wrapper = re.match(_FLUTTER_REGISTRY_ALIAS + r'\.buildIndex\s*\(', builder)
    if not wrapper:
        return {}
    opening = wrapper.end() - 1
    closing = _compose_vm_close(_compose_vm_mask(builder), opening)
    if builder[closing + 1:].strip():
        return {}
    return _named_arguments(builder, opening)


def _flutter_product_builder(builder):
    if not builder:
        return ''
    generated = _flutter_registry_builder_args(builder)
    if generated:
        product = generated.get('appBuilder', '')
        if product.startswith('(') and _compose_vm_close(_compose_vm_mask(product), 0) == len(product) - 1:
            return product[1:-1]
        return product
    legacy = re.fullmatch(r'\(\s*\w+\s*,\s*(\w+)\s*\)\s*=>\s*kDebugMode\s*\?\s*'
                          r'Builder2PrototypeNavigation\s*\(.*\)\s*:\s*\1!?', builder, re.S)
    if legacy:
        args = _named_arguments(builder, builder.index('(', builder.index('Builder2PrototypeNavigation')))
        if args.get('child') in {legacy[1], legacy[1] + '!'}:
            return ''
    if 'Builder2PrototypeNavigation' in _compose_vm_mask(builder):
        raise ValueError('Flutter MaterialApp builder must keep product transforms separate from the debug index')
    return builder


def _flutter_edit_call(code, opening, replacements):
    closing = _compose_vm_close(_compose_vm_mask(code), opening)
    arguments = _compose_vm_arguments(code, opening, closing)
    updates = dict(replacements)
    edited = []
    for argument in arguments:
        name = re.match(r'\s*(\w+)\s*:', _compose_vm_mask(argument))
        if name and name[1] in updates:
            edited.append(f'{argument[:name.start(1)]}{name[1]}: {updates.pop(name[1])}')
        else:
            edited.append(argument)
    if opening and code[opening - 1] == '>':
        # GoRoute annotations are short; retain their inline form on every replay.
        return opening + 1, closing, ', '.join([*edited, *(f'{k}: {v}' for k, v in updates.items())])
    line_start = code.rfind('\n', 0, opening) + 1
    indent = re.match(r'[ \t]*', code[line_start:])[0]
    values = [*edited, *(f'{k}: {v}' for k, v in updates.items())]
    return opening + 1, closing, '\n' + '\n'.join(indent + '  ' + arg + ',' for arg in values) + '\n' + indent


def _insert_flutter_directive(code, directive, after):
    mask = _compose_vm_mask(code)
    statements = re.finditer(r'(?m)^[ \t]*(?:' + after + r')\b[^;]*;', mask)
    end = max((statement.end() for statement in statements), default=0)
    if end == 0:
        return directive + '\n\n' + code
    line_end = code.find('\n', end)
    if line_end != -1 and not _compose_vm_mask(code[end:line_end]).strip():
        return code[:line_end] + '\n' + directive + code[line_end:]
    return code[:end] + '\n' + directive + '\n' + code[end:]


def _strip_legacy_flutter_index_import(code):
    if re.search(r'\bBuilder2PrototypeNavigation\b', _compose_vm_mask(code)):
        return code
    return re.sub(
        r'''(?m)^[ \t]*import[ \t]+(['"])(?:[^'"\n]*/)?builder2_prototype_navigation\.dart\1[ \t]*;[ \t]*\n''',
        '',
        code,
    )


def _collect_flutter_route_entries(sources, router_path, navigation, resolve):
    """Find model-owned GoRouteData behavior and give each page one actual path."""
    page_ids = navigation['pages']
    expected = {normalize_screen_id(page) + 'route': page for page in page_ids}
    if (len(expected) != len(page_ids) or navigation['start_screen'] not in page_ids
            or any(not re.fullmatch(r'[A-Za-z0-9][A-Za-z0-9_-]*', page) for page in page_ids)):
        raise ValueError('Flutter needs unique standalone page IDs and a declared startup page')
    by_page = {}
    for path in _flutter_router_library(sources, router_path):
        code = sources[path]
        mask = _compose_vm_mask(code)
        annotations = {}
        for annotation in re.finditer(r'@TypedGoRoute\s*<\s*(\w+)\s*>\s*\(', mask):
            if annotation[1] in annotations:
                raise ValueError('Duplicate Flutter route annotation: ' + annotation[1])
            annotations[annotation[1]] = annotation.end() - 1
        for declaration in re.finditer(r'\b(?:(?:base|final|sealed)\s+)?class\s+(\w+)\s+extends\s+GoRouteData\b[^{};]*\{', mask):
            symbol = declaration[1]
            page = expected.get(normalize_screen_id(symbol))
            prefix = mask[:declaration.start()]
            if page is None or prefix.count('{') != prefix.count('}'):
                continue
            if page in by_page:
                raise ValueError('Duplicate Flutter GoRouteData for standalone page: ' + page)
            annotation = annotations.pop(symbol, None)
            location = '/' + page
            if annotation is not None:
                end = _compose_vm_close(mask, annotation)
                if end >= declaration.start() or mask[end + 1:declaration.start()].strip():
                    raise ValueError('Flutter route annotation is detached from its class: ' + symbol)
                location = resolve(_named_arguments(code, annotation).get('path', ''))
            if not location.startswith('/') or ':' in location:
                raise ValueError('Flutter prototype route needs a constant absolute path without parameters: ' + page)
            by_page[page] = (path, declaration.start(), symbol, annotation, location)
        if annotations:
            raise ValueError('Flutter route annotations require a matching standalone page: ' + ', '.join(annotations))
    missing = [page for page in page_ids if page not in by_page]
    if missing:
        raise ValueError('Flutter needs one GoRouteData class per standalone page: ' + ', '.join(missing))
    return {page: by_page[page] for page in page_ids}


def materialize_flutter_prototype_navigation(files, navigation):
    """Generate registration, startup and debug entries together from the page inventory."""
    sources, host_path, host_opening, router, router_path, router_opening = _flutter_application_router(files)
    resolve = _dart_route_literal_resolver(sources, router_path, _flutter_app_package(files))
    entries = _collect_flutter_route_entries(sources, router_path, navigation, resolve)
    paths = {page: entry[-1] for page, entry in entries.items()}
    if len(set(paths.values())) != len(paths):
        raise ValueError('Flutter standalone pages need distinct typed route paths')
    edits = {}
    for part, declaration, symbol, annotation, location in entries.values():
        part_edits = edits.setdefault(part, [])
        if annotation is None:
            part_edits.append((declaration, declaration, f'@TypedGoRoute<{symbol}>(path: {json.dumps(location)})\n'))
        else:
            part_edits.append(_flutter_edit_call(sources[part], annotation, {'path': json.dumps(location)}))
    edits.setdefault(router_path, []).append(_flutter_edit_call(sources[router_path], router_opening, {
        'initialLocation': json.dumps(paths[navigation['start_screen']]),
        'routes': '$appRoutes',
    }))
    existing = _named_arguments(sources[host_path], host_opening).get('builder', '')
    product = _flutter_product_builder(existing)
    app_builder = f', appBuilder: ({product})' if product else ''
    builder = f'{_FLUTTER_REGISTRY_ALIAS}.buildIndex(router: {router}{app_builder})'
    edits.setdefault(host_path, []).append(_flutter_edit_call(sources[host_path], host_opening, {'builder': builder}))
    for path, changes in edits.items():
        source = sources[path]
        for start, end, replacement in sorted(changes, reverse=True):
            source = source[:start] + replacement + source[end:]
        sources[path] = source
    part_name = router_path.with_suffix('.g.dart').name
    if part_name not in _dart_directives(sources[router_path], 'part'):
        sources[router_path] = _insert_flutter_directive(
            sources[router_path], f"part '{part_name}';", 'library|import|export|part')
    registry_path = Path(FLUTTER_PROTOTYPE_ROUTES)
    sources[registry_path] = _render_flutter_page_registry(paths)
    sources[host_path] = _strip_legacy_flutter_index_import(sources[host_path])
    if not any(target == registry_path and alias == _FLUTTER_REGISTRY_ALIAS
               for target, alias, _ in _dart_library_imports(sources, host_path, 'import', _flutter_app_package(files))):
        relative = posixpath.relpath(registry_path, host_path.parent)
        sources[host_path] = _insert_flutter_directive(
            sources[host_path], f"import '{relative}' as {_FLUTTER_REGISTRY_ALIAS};", 'library|import|export')
    result = [dict(item, content=sources.get(Path(item['path']), item['content']))
              for item in files if item['path'] != FLUTTER_PROTOTYPE_ROUTES]
    return result + [{'path': FLUTTER_PROTOTYPE_ROUTES, 'content': sources[registry_path]}]


def _named_arguments(code, opening):
    mask = _compose_vm_mask(code)
    return dict(match.groups() for arg in _compose_vm_arguments(code, opening, _compose_vm_close(mask, opening))
                if (match := re.fullmatch(r'(\w+)\s*:\s*(.+)', arg, re.S)))


def _dart_directives(code, directive):
    mask = _compose_vm_mask(code)
    for match in re.finditer(r'(?m)^[ \t]*(?:' + directive + r')\b', mask):
        if value := re.match(r'''\s*['"]([^'"]+)['"]''', code[match.end():]):
            yield value[1]


def _dart_import_closure(sources, entry):
    reached, pending = {}, [entry]
    while pending:
        path = pending.pop()
        if path in reached or path not in sources:
            continue
        source = reached[path] = sources[path]
        for uri in _dart_directives(source, 'import|export'):
            if uri.startswith('package:') and '/' in uri:
                pending.append(Path('lib') / uri.split('/', 1)[1])
            elif ':' not in uri:
                pending.append(Path(posixpath.normpath(path.parent / uri)))
    return reached


def _dart_literal(value):
    match = re.fullmatch(r'''(['"])([^'"$\\]*)\1''', value)
    return match[2] if match else ''


def _dart_string_constants(code, *, static=False):
    """Index simple const declarations at the current Dart scope."""
    mask = _compose_vm_mask(code)
    prefix = r'static\s+const' if static else r'const'
    pattern = re.compile(r'(?<![\w.])' + prefix + r'\s+(?:String\s+)?([A-Za-z_]\w*)\s*=')
    for match in pattern.finditer(mask):
        before = mask[:match.start()]
        if any(before.count(opening) != before.count(closing) for opening, closing in ('{}', '()', '[]')):
            continue
        if not static and re.search(r'\bstatic\s*$', before):
            continue
        end = mask.find(';', match.end())
        if end != -1:
            yield match[1], code[match.end():end].strip()


def _dart_library_imports(sources, path, directive, app_package):
    code = sources.get(path, '')
    mask = _compose_vm_mask(code)
    for match in re.finditer(r'(?m)^[ \t]*' + directive + r'\b', mask):
        literal = re.match(r'''\s*(['"])([^'"]+)\1''', code[match.end():])
        if not literal:
            continue
        uri = literal[2]
        if uri.startswith('package:') and '/' in uri:
            package, relative = uri.removeprefix('package:').split('/', 1)
            if package != app_package:
                continue
            target = Path(posixpath.normpath(Path('lib') / relative))
        elif ':' not in uri:
            target = Path(posixpath.normpath(path.parent / uri))
        else:
            continue
        start = match.end() + literal.end()
        end = mask.find(';', start)
        if end == -1 or target not in sources:
            continue
        clauses = mask[start:end]
        prefix = re.search(r'\bas\s+(\w+)', clauses)
        filters = [(kind, set(names.replace(',', ' ').split())) for kind, names in
                   re.findall(r'\b(show|hide)\s+(.*?)(?=\b(?:show|hide)\b|$)', clauses, re.S)]
        yield target, prefix[1] if prefix else None, filters


def _dart_route_literal_resolver(sources, entry, app_package=None):
    """Resolve literal strings and const references visible to a Dart router library."""
    @lru_cache(maxsize=None)
    def constants(path):
        code = sources[path]
        parts = [Path(posixpath.normpath(path.parent / uri)) for uri in _dart_directives(code, 'part')]
        values = {}
        for library_source in [code] + [sources.get(part, '') for part in parts]:
            for name, expression in _dart_string_constants(library_source):
                values.setdefault(name, []).append(expression)
            mask = _compose_vm_mask(library_source)
            for declaration in re.finditer(r'\bclass\s+(\w+)\b[^{};]*\{', mask):
                opening = declaration.end() - 1
                body = library_source[opening + 1:_compose_vm_close(mask, opening)]
                for name, expression in _dart_string_constants(body, static=True):
                    values.setdefault(declaration[1] + '.' + name, []).append(expression)
        return values

    def exposed(path, name, seen):
        if path in seen or any(part.startswith('_') for part in name.split('.')):
            return set()
        own = constants(path).get(name, [])
        if own:
            return {(path, expression) for expression in own}
        return {match for target, _, filters in _dart_library_imports(sources, path, 'export', app_package)
                if permitted(name, filters) for match in exposed(target, name, seen | {path})}

    def permitted(name, filters):
        symbol = name.split('.', 1)[0]
        return all((symbol in names) == (kind == 'show') for kind, names in filters)

    def resolve(value, path=entry, seen=frozenset(), owner=''):
        literal = _dart_literal(value)
        if literal:
            return literal
        if not re.fullmatch(r'[A-Za-z_]\w*(?:\.[A-Za-z_]\w*){0,2}', value):
            return ''
        if '.' not in value and owner:
            local_member = f'{owner}.{value}'
            if local_member in constants(path):
                value = local_member
        marker = (path, value)
        if marker in seen:
            return ''
        own = constants(path).get(value, [])
        candidates = {(path, expression, value) for expression in own}
        if not candidates:
            for target, prefix, filters in _dart_library_imports(sources, path, 'import', app_package):
                name = value
                if prefix:
                    if not value.startswith(prefix + '.'):
                        continue
                    name = value[len(prefix) + 1:]
                if permitted(name, filters):
                    candidates.update((origin, expression, name)
                                      for origin, expression in exposed(target, name, set()))
        if len(candidates) != 1:
            return ''
        origin, expression, name = next(iter(candidates))
        return resolve(expression, origin, seen | {marker}, name.rpartition('.')[0])

    return resolve


def validate_native_prototype_navigation(platform, files, navigation):
    if platform == 'android':
        android_page_activities(files, navigation)
    elif platform == 'flutter':
        validate_flutter_prototype_navigation(files, navigation)


def validate_written_native_navigation(config, navigation):
    if config.platform == 'android':
        validate_written_android_navigation(config, navigation)
    elif config.platform == 'flutter':
        root = Path(config.project_dir)
        validate_flutter_prototype_navigation(
            [{'path': path.relative_to(root).as_posix(), 'content': path.read_text(encoding='utf-8')}
             for path in [*(root / 'lib').rglob('*.dart'), root / 'pubspec.yaml'] if path.is_file()], navigation)
