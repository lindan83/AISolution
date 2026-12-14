import json
import xml.etree.ElementTree as ET
from types import SimpleNamespace

import pytest

from app_framework_2.builder2_utils import (
    _write_compose_prototype_navigation,
    validate_builder2_compose_navigation_inputs,
)
from app_framework_2.compose_utils import ComposeNavigationContractError
from app_framework_2.android_utils import create_android_extra_components
from app_framework_2.native_navigation import (
    FLUTTER_PROTOTYPE_ROUTES,
    include_flutter_prototype_index,
    install_android_prototype_index,
    materialize_flutter_prototype_navigation,
    validate_flutter_prototype_navigation,
    validate_written_android_navigation,
)


@pytest.fixture
def project():
    config = SimpleNamespace(namespace="sample.app")
    navigation = {"pages": ["home", "details"], "start_screen": "home", "routes": []}
    manifest = {
        "pages": [
            {"pageId": page, "aliases": [page], "source": {"path": "Screens.kt", "symbol": symbol}}
            for page, symbol in [("home", "HomeScreen"), ("details", "DetailsScreen")]
        ]
    }
    files = [
        {"path": "ui_binding_manifest.json", "content": json.dumps(manifest)},
        {"path": "Screens.kt", "content": """
package sample.app
@Composable
fun HomeScreen() {}
@Composable
fun DetailsScreen() {}
"""},
    ]
    return config, navigation, files


@pytest.mark.parametrize("registration", [
    "",
    '// composable("details") { DetailsScreen() }',
    'composable("home") { DetailsScreen() }',
])
def test_requires_distinct_registered_page_even_with_no_incoming_edge(project, registration):
    config, navigation, files = project
    files.append({"path": "AppNavHost.kt", "content": f"""
package sample.app
import androidx.navigation.compose.NavHost
import androidx.navigation.compose.composable

@Composable
fun AppNavHost() {{
    DetailsScreen()
    NavHost(navController, startDestination = "home") {{
        composable("home") {{ HomeScreen() }}
        {registration}
    }}
}}

@Composable
fun UnusedGraph() {{
    NavHost(navController, startDestination = "details") {{
        composable("details") {{ DetailsScreen() }}
    }}
}}
"""})
    with pytest.raises(ComposeNavigationContractError, match="details|Duplicate destination"):
        validate_builder2_compose_navigation_inputs(config, navigation, files)


def test_accepts_all_pages_in_actual_graph_with_app_wrapper(project):
    config, navigation, files = project
    files.append({"path": "AppNavHost.kt", "content": """
package sample.app
import androidx.navigation.compose.NavHost
import androidx.navigation.compose.composable

@Composable
fun AppNavHost() { AppGraph() }

@Composable
private fun AppGraph() {
    NavHost(navController, startDestination = "home") {
        composable("home") { HomeScreen() }
        composable("details") { DetailsScreen() }
    }
}
"""})
    assert validate_builder2_compose_navigation_inputs(config, navigation, files) == "sample.app.AppNavHost()"


@pytest.mark.parametrize("entry", [
    '"details" to { nav.navigate("details") }',
    '"details" to { nav.navigate("home") }',
    '"details" to { other.navigate("details") }',
    "",
])
def test_page_index_must_navigate_to_its_own_destination(project, tmp_path, entry):
    config, navigation, files = project
    config.project_dir = tmp_path
    navigation["prototypePageIndex"] = True
    _write_compose_prototype_navigation(config)
    helper = tmp_path / "app/src/main/java/sample/app/Builder2PrototypeNavigation.kt"
    files.append({"path": helper.name, "content": helper.read_text()})
    files.append({"path": "AppNavHost.kt", "content": f"""
package sample.app
import androidx.navigation.compose.NavHost
import androidx.navigation.compose.composable

@Composable
fun AppNavHost() {{
    val nav = rememberNavController()
    Builder2PrototypeNavigation(pages = mapOf(
        "home" to {{ nav.navigate("home") }},
        {entry}
    )) {{
        NavHost(navController = nav, startDestination = "home") {{
            composable("home") {{ HomeScreen() }}
            composable("details") {{ DetailsScreen() }}
        }}
    }}
}}
"""})
    if entry == '"details" to { nav.navigate("details") }':
        assert validate_builder2_compose_navigation_inputs(config, navigation, files) == "sample.app.AppNavHost()"
    else:
        with pytest.raises(ComposeNavigationContractError, match="Prototype (page )?index"):
            validate_builder2_compose_navigation_inputs(config, navigation, files)


@pytest.mark.parametrize("response,expected", [
    ("请求SMS权限，然后进入下一步", "android.permission.READ_SMS"),
    ("申请 SMS 权限组", "android.permission.READ_SMS"),
    ("Request the SMS permission group", "android.permission.READ_SMS"),
    ("Request android.permission.RECEIVE_SMS", "android.permission.RECEIVE_SMS"),
    ("不请求 SMS 权限，进入下一页", None),
    ("Do not request SMS permission", None),
    ("自动填充 SMS 验证码", None),
])
def test_android_permission_resolves_product_action(response, expected):
    from app_framework_2.platform_permissions import requested_android_permission

    assert requested_android_permission({"id": "renamed", "response": response}) == expected


@pytest.mark.parametrize("platform,host", [("compose", "app"), ("android", "app"), ("flutter", "android/app")])
def test_android_permission_contract_declares_read_sms_for_each_host(tmp_path, platform, host):
    import xml.etree.ElementTree as ET
    from app_framework_2.platform_permissions import READ_SMS, ensure_android_platform_permissions

    manifest = tmp_path / host / "src/main/AndroidManifest.xml"
    manifest.parent.mkdir(parents=True)
    manifest.write_text('<manifest xmlns:android="http://schemas.android.com/apk/res/android">'
                        '<application android:label="Test"/></manifest>', encoding="utf-8")
    navigation = {"actions": [{"platformPermission": READ_SMS}]}
    assert ensure_android_platform_permissions(tmp_path, platform, navigation)
    permissions = ET.parse(manifest).findall("uses-permission")
    assert [node.get("{http://schemas.android.com/apk/res/android}name") for node in permissions] == [READ_SMS]
    assert not ensure_android_platform_permissions(tmp_path, platform, navigation)


def test_android_activity_registration_retains_explicit_runtime_permission(tmp_path):
    config = SimpleNamespace(project_dir=tmp_path, namespace="sample.app", appname="Sample")
    main = tmp_path / "app/src/main"
    source = main / "java/sample/app"
    source.mkdir(parents=True)
    for activity in ("MainActivity", "DetailsActivity"):
        (source / (activity + ".kt")).write_text(f"package sample.app\nclass {activity} : ComponentActivity()")
    manifest = main / "AndroidManifest.xml"
    manifest.write_text("""
<manifest xmlns:android="http://schemas.android.com/apk/res/android">
    <uses-permission android:name="android.permission.CAMERA" />
</manifest>
""")
    create_android_extra_components(config, {"start_screen": "Main"}, preserve_runtime_permissions=True)
    root = ET.parse(manifest).getroot()
    name = "{http://schemas.android.com/apk/res/android}name"
    assert {node.attrib[name] for node in root.findall("uses-permission")} == {
        "android.permission.INTERNET", "android.permission.CAMERA",
    }
    assert {node.attrib[name] for node in root.findall("./application/activity")} == {
        "sample.app.MainActivity", "sample.app.DetailsActivity",
    }


@pytest.mark.parametrize("language,extension,reference", [("java", ".java", ".class"), ("kotlin", ".kt", "::class.java")])
def test_android_debug_index_opens_all_registered_activities(tmp_path, language, extension, reference):
    config = SimpleNamespace(project_dir=tmp_path, namespace="sample.app", appname="Sample", language=language)
    navigation = {"pages": ["home", "details"], "start_screen": "home"}
    source = tmp_path / "app/src/main/java/sample/app"
    source.mkdir(parents=True)
    files = []
    for activity in ("HomeActivity", "DetailsActivity"):
        code = (f"package sample.app;\npublic class {activity} extends Activity {{}}"
                if language == "java" else f"package sample.app\nclass {activity} : Activity()")
        path = source / (activity + extension)
        path.write_text(code)
        files.append({"path": path.name, "content": code})
    create_android_extra_components(config, navigation)
    install_android_prototype_index(config, navigation, files)
    validate_written_android_navigation(config, navigation)
    index = next((tmp_path / "app/src/debug/java").rglob("*" + extension))
    index.write_text(index.read_text().replace("DetailsActivity" + reference, "HomeActivity" + reference))
    with pytest.raises(ValueError, match="cannot open: details"):
        validate_written_android_navigation(config, navigation)


def test_flutter_index_requires_active_router_and_distinct_typed_destinations():
    navigation = {"pages": ["home", "details"], "start_screen": "home", "guardedPrototypeWiring": True}
    host = """
import 'router.dart';
import 'core/router/builder2_prototype_navigation.dart';
Widget build(BuildContext context) => MaterialApp.router(
  routerConfig: AppRouter.instance,
  builder: (context, child) => kDebugMode
    ? Builder2PrototypeNavigation(pages: {
        'home': () => AppRouter.instance.push(const HomeRoute().location),
        'details': () => AppRouter.instance.push(const DetailsRoute().location),
      }, child: child!)
    : child!,
);
"""
    router = """
part 'details.dart';
class AppRouter {
  static final GoRouter instance = GoRouter(routes: $appRoutes, initialLocation: '/');
}
@TypedGoRoute<HomeRoute>(path: '/')
class HomeRoute extends GoRouteData {
  Widget build(BuildContext context, GoRouterState state) => const HomePage();
}
"""
    details = """
@TypedGoRoute<DetailsRoute>(path: '/details')
class DetailsRoute extends GoRouteData {
  Widget build(BuildContext context, GoRouterState state) => const DetailsPage();
}
"""
    files = include_flutter_prototype_index([
        {"path": "lib/main.dart", "content": host}, {"path": "lib/router.dart", "content": router},
        {"path": "lib/details.dart", "content": details},
    ])
    validate_flutter_prototype_navigation(files, navigation)
    files[1]["content"] = router.replace("initialLocation: '/'", "initialLocation: '/details'")
    with pytest.raises(ValueError, match="initialLocation"):
        validate_flutter_prototype_navigation(files, navigation)
    files[1]["content"] = router.replace("part 'details.dart';", "")
    with pytest.raises(ValueError, match="details"):
        validate_flutter_prototype_navigation(files, navigation)

    constants = {
        'path': 'lib/route_paths.dart',
        'content': """abstract final class RoutePaths {
  static const String home = '/';
  static const String details = '/details';
}
""",
    }
    files += [{'path': 'pubspec.yaml', 'content': 'name: sample\n'}, constants]
    files[1]["content"] = ("import 'package:sample/route_paths.dart' as paths show RoutePaths;\n"
                           + router.replace("initialLocation: '/'", "initialLocation: paths.RoutePaths.home")
                           .replace("path: '/'", "path: paths.RoutePaths.home"))
    files[2]["content"] = "part of 'router.dart';\n" + details.replace("path: '/details'", "path: paths.RoutePaths.details")
    validate_flutter_prototype_navigation(files, navigation)

    original = constants['content']
    constants['content'] = original.replace("'/details'", 'home')
    with pytest.raises(ValueError, match="distinct typed route paths"):
        validate_flutter_prototype_navigation(files, navigation)
    constants['content'] = original.replace("'/details'", "'/details/:id'")
    with pytest.raises(ValueError, match=r"constant absolute path.*details"):
        validate_flutter_prototype_navigation(files, navigation)
    constants['content'] = original.replace('static const String details', 'static String details')
    with pytest.raises(ValueError, match=r"constant absolute path.*details"):
        validate_flutter_prototype_navigation(files, navigation)
    constants['content'] = original
    files[1]["content"] = files[1]["content"].replace('package:sample/', 'package:unrelated/')
    with pytest.raises(ValueError, match="constant absolute path"):
        validate_flutter_prototype_navigation(files, navigation)


def test_flutter_framework_builds_registration_and_index_from_the_same_pages():
    navigation = {'pages': ['review', 'entry'], 'start_screen': 'entry', 'guardedPrototypeWiring': True}
    host = """import 'router.dart';
Widget build(BuildContext context) => MaterialApp.router(
  routerConfig: AppRouter.instance,
  builder: (context, child) => ProductTheme(child: child!),
);
"""
    router = """import 'package:go_router/go_router.dart';
part 'review.dart';
class AppRouter {
  static final GoRouter instance = GoRouter(observers: [history]);
}
class EntryRoute extends GoRouteData {
  Widget build(BuildContext context, GoRouterState state) => EntryPage(binding: bindings);
}
"""
    review = """part of 'router.dart';
final class ReviewRoute extends GoRouteData {
  const ReviewRoute({this.$extra});
  final ReviewDraft? $extra;
  Widget build(BuildContext context, GoRouterState state) => ReviewPage(draft: $extra);
}
"""
    original = include_flutter_prototype_index([
        {'path': 'lib/main.dart', 'content': host},
        {'path': 'lib/router.dart', 'content': router},
        {'path': 'lib/review.dart', 'content': review},
    ])
    generated = materialize_flutter_prototype_navigation(original, navigation)
    files = {file['path']: file['content'] for file in generated}
    assert '@TypedGoRoute<EntryRoute>(path: "/entry")' in files['lib/router.dart']
    assert "part 'router.g.dart';" in files['lib/router.dart']
    assert 'initialLocation: "/entry"' in files['lib/router.dart']
    assert 'routes: $appRoutes' in files['lib/router.dart']
    assert 'observers: [history]' in files['lib/router.dart']
    assert 'EntryPage(binding: bindings)' in files['lib/router.dart']
    assert '@TypedGoRoute<ReviewRoute>(path: "/review")' in files['lib/review.dart']
    assert 'const ReviewRoute({this.$extra});' in files['lib/review.dart']
    assert 'ReviewPage(draft: $extra)' in files['lib/review.dart']
    assert 'appBuilder: ((context, child) => ProductTheme(child: child!))' in files['lib/main.dart']
    registry = files[FLUTTER_PROTOTYPE_ROUTES]
    assert '"review": () => router.push<void>("/review")' in registry
    assert '"entry": () => router.push<void>("/entry")' in registry
    assert 'if (!kDebugMode) return content;' in registry
    validate_flutter_prototype_navigation(generated, navigation)
    assert materialize_flutter_prototype_navigation(generated, navigation) == generated
    formatted = [dict(file, content=file['content'].replace('}, child: content);', '},\n      child: content,\n    );'))
                 if file['path'] == FLUTTER_PROTOTYPE_ROUTES else file for file in generated]
    validate_flutter_prototype_navigation(formatted, navigation)

    missing = [file for file in original if file['path'] != 'lib/review.dart']
    with pytest.raises(ValueError, match=r'GoRouteData.*review'):
        materialize_flutter_prototype_navigation(missing, navigation)
    bad_index = [dict(file, content=file['content'].replace('"/review"', '"/wrong"'))
                 if file['path'] == FLUTTER_PROTOTYPE_ROUTES else file for file in generated]
    with pytest.raises(ValueError, match='generated page registry'):
        validate_flutter_prototype_navigation(bad_index, navigation)


@pytest.mark.parametrize(('router_field', 'factory_body'), [
    ('late final router = buildRouter(observer);', '=> GoRouter(observers: [observer]);'),
    ('''late final GoRouter router;
        void initState() {
          super.initState();
          router = buildRouter(observer);
        }''', '{ return GoRouter(observers: [observer]); }'),
])
def test_flutter_resolves_active_router_through_factory(router_field, factory_body):
    navigation = {'pages': ['entry'], 'start_screen': 'entry'}
    host = f"""import 'package:example/navigation.dart' show buildRouter;
import 'decoy.dart';
class AppState extends State<App> {{
  {router_field}
  Widget build(BuildContext context) => MaterialApp.router(
    routerConfig: router,
    builder: (context, child) => ProductTheme(child: child!),
  );
}}
"""
    files = include_flutter_prototype_index([
        {'path': 'pubspec.yaml', 'content': 'name: example\n'},
        {'path': 'lib/main.dart', 'content': host},
        {'path': 'lib/navigation.dart', 'content': "export 'routes.dart' show buildRouter;"},
        {'path': 'lib/decoy.dart', 'content': 'class Decoy { final router = GoRouter(routes: []); }'},
        {'path': 'lib/routes.dart', 'content': f"""
GoRouter buildRouter(NavigatorObserver observer) {factory_body}
class EntryRoute extends GoRouteData {{
  Widget build(BuildContext context, GoRouterState state) => EntryPage();
}}
"""},
    ])
    generated = materialize_flutter_prototype_navigation(files, navigation)
    sources = {item['path']: item['content'] for item in generated}
    assert 'observers: [observer]' in sources['lib/routes.dart']
    assert 'routes: $appRoutes' in sources['lib/routes.dart']
    assert 'initialLocation: "/entry"' in sources['lib/routes.dart']
    assert 'buildIndex(router: router, appBuilder:' in sources['lib/main.dart']
    assert sources['lib/decoy.dart'] == files[3]['content']
    validate_flutter_prototype_navigation(generated, navigation)
    assert materialize_flutter_prototype_navigation(generated, navigation) == generated

    # An unrelated router must not mask an unresolved factory.
    unresolved = [dict(item, content=host.replace('= buildRouter(', '= missingRouter('))
                  if item['path'] == 'lib/main.dart' else item for item in files]
    with pytest.raises(ValueError, match=r'missing or ambiguous: lib/main.dart routerConfig: router'):
        materialize_flutter_prototype_navigation(unresolved, navigation)


def test_flutter_back_dispatch_rejects_protected_api_with_a_scoped_repair():
    from app_framework_2.builder2_utils import PhaseValidationError
    from app_framework_2.native_navigation import validate_flutter_back_dispatch

    path = 'lib/arbitrary/navigation.dart'
    source = """
// WidgetsBinding.instance.handlePopRoute() is an SDK entry point.
const documentation = 'WidgetsBinding.instance.handlePopRoute()';
Future<bool> goBack(GoRouter router) => router.routerDelegate.popRoute();
"""
    validate_flutter_back_dispatch([{'path': path, 'content': source}])
    invalid = source.replace('router.routerDelegate.popRoute()', 'WidgetsBinding . instance\n  . handlePopRoute()')
    with pytest.raises(PhaseValidationError, match=r'lib/arbitrary/navigation.dart:4') as error:
        validate_flutter_back_dispatch([{'path': path, 'content': invalid}])
    assert error.value.repair_paths == [path]


def test_flutter_analyzer_keeps_back_dispatch_violation_when_warnings_are_nonfatal():
    from app_framework_2.build_repair_utils import default_build_command, parse_build_errors

    diagnostics = """
warning • Unused import: 'foo.dart' • lib/screen.dart:1:1 • unused_import
warning • The member 'handlePopRoute' can only be used within instance members of subclasses of 'WidgetsBinding' • lib/screen.dart:9:3 • invalid_use_of_protected_member
error • Undefined name 'controller' • lib/screen.dart:11:2 • undefined_identifier
"""
    assert '--no-fatal-warnings' in default_build_command('flutter')
    assert [error['line'] for error in parse_build_errors(diagnostics)] == [9, 11]


def test_primary_refresh_keeps_documented_gesture_and_supplies_missing_one(tmp_path):
    from app_framework_2.builder2_utils import ensure_android_refresh_dependency, pull_refresh_callback_connected
    from app_framework_2.interaction_inputs import add_primary_refresh_actions

    document = {'pages': [
        {'screenId': 'start-here', 'type': 'page', 'role': 'loan_home'},
        {'screenId': 'lista', 'type': 'page', 'role': 'repayment_list'},
        {'screenId': 'details', 'type': 'page', 'name': 'Repayment detail'},
    ]}
    items = {page['screenId']: {'type': 'page', 'states': [{'name': 'default'}]} for page in document['pages']}
    actions = [{'id': 'existing', 'screen': 'start-here', 'eventType': 'pull_down', 'response': 'Floating indicator'}]
    pages = add_primary_refresh_actions(document, items, actions)
    assert pages == {'start-here': 'loan_home', 'lista': 'repayment_list'}
    assert [(a['id'], a['refreshRole']) for a in actions] == [
        ('existing', 'loan_home'), ('primary-refresh:lista', 'repayment_list')]
    assert actions[0]['response'] == 'Floating indicator'
    assert add_primary_refresh_actions(document, items, actions) == pages and len(actions) == 2

    body = 'val reload = vm::request; PullToRefreshBox(onRefresh = { reload() }) { ListContent() }'
    assert pull_refresh_callback_connected(body, 'vm', 'request')
    assert not pull_refresh_callback_connected(body.replace('reload()', 'cosmeticAnimation()'), 'vm', 'request')

    build = tmp_path / 'app/build.gradle.kts'
    build.parent.mkdir()
    build.write_text('dependencies {}\n')
    config = SimpleNamespace(project_dir=tmp_path, platform='android')
    for _ in range(2):
        ensure_android_refresh_dependency(config, {'refreshPages': pages})
    assert build.read_text().count('androidx.swiperefreshlayout:swiperefreshlayout:1.1.0') == 1


def test_home_back_policy_uses_feedback_role_without_english_copy():
    from app_framework_2.interaction_inputs import home_back_policy, render_compose_home_back

    document = {'pages': [{'screenId': 'page-a', 'type': 'page', 'role': 'home'}]}
    views = {'view-b': {'screenId': 'page-a', 'stateId': 'state-b', 'feedbackRole': 'exit_confirmation_toast'}}
    action = {'id': 'interaction-a', 'screen': 'page-a', 'eventType': 'device_back', 'actionKind': 'ui_event',
              'targets': [{'screen': 'page-a', 'state': 'state-b'}],
              'response': 'Pulsa atrás de nuevo para salir', 'execution': 'host_callback',
              'definitionStatus': 'needs_business_definition', 'requiresBusinessWiring': True}
    policy = home_back_policy(document, views, [action], ['page-a'])
    assert policy == {'screenId': 'page-a', 'mode': 'confirm_exit', 'confirmationMs': 2000}
    assert action['execution'] == 'local' and 'requiresBusinessWiring' not in action
    assert '0L..2000L' in render_compose_home_back('sample', {'homeBack': policy})['content']
    assert home_back_policy(document, views, [], ['page-a'])['mode'] == 'exit'
