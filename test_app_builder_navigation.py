from types import SimpleNamespace

import pytest

from app_framework_1.app_builder_utils import validate_compose_codegen_artifacts, validate_written_page_references
from app_framework_1.page_references import validate_android_page_references, validate_flutter_page_references
from app_framework_1.ui_codegen_contracts import validate_compose_page_references


def source(path, code):
    return {"path": path, "content": code}


def test_codegen_rejects_unreferenced_screen_even_if_named_in_imports_and_unused_graph():
    config = SimpleNamespace(platform="compose", namespace="sample.app", packagename="sample.app")
    files = [
        source("app/build.gradle.kts", 'namespace = "sample.app"\napplicationId = "sample.app"'),
        source("MainActivity.kt", """
package sample.app
class MainActivity {
    fun onCreate() {
        setContent { AppNavHost() }
    }
}
"""),
        source("AppNavHost.kt", """
package sample.app
import sample.feature.DetailsScreen

@Composable
fun AppNavHost() {
    // DetailsScreen()
    val title = "DetailsScreen()"
    HomeScreen()
}

@Composable
fun HomeScreen() {}

@Composable
private fun UnusedGraph() {
    DetailsScreen()
}
"""),
        source("DetailsScreen.kt", """
package sample.feature
@Composable
fun DetailsScreen() {}
"""),
    ]

    with pytest.raises(ValueError, match=r"sample\.feature\.DetailsScreen \(DetailsScreen\.kt\)"):
        validate_compose_codegen_artifacts(config, files)


def test_codegen_accepts_nested_graph_and_page_rendered_by_its_parent():
    files = [
        source("AppNavHost.kt", """
package sample.app
import sample.navigation.addFeatureGraph as featureGraph

@Composable
fun AppNavHost() = NavHost(startDestination = "feature") {
    this.featureGraph()
}
"""),
        source("FeatureGraph.kt", """
package sample.navigation
import sample.feature.DetailsScreen as Details

fun NavGraphBuilder.addFeatureGraph() {
    navigation(startDestination = "details", route = "feature") {
        composable("details") { Details() }
    }
}
"""),
        source("DetailsScreen.kt", """
package sample.feature

@Composable
fun DetailsScreen() = ContentScreen()

@Composable
private fun ContentScreen() {}

@Preview
@Composable
fun PreviewScreen() { DetailsScreen() }
"""),
    ]

    validate_compose_page_references(files, "sample.app")


def test_flutter_follows_package_imports_route_tables_and_push_builders(tmp_path):
    from app_framework_1.app_builder import validate_generated_project_files

    config = SimpleNamespace(platform="flutter", architecture="MVVM", appname="sample", design_dir=tmp_path)
    files = [
        source("lib/main.dart", """
import 'package:sample/navigation/routes.dart' as nav;
void main() => runApp(MaterialApp.router(routerConfig: nav.router));
"""),
        source("lib/navigation/routes.dart", """
import '../pages.dart';
final router = GoRouter(routes: [GoRoute(path: '/', builder: (_, __) => const HomeScreen())]);
final unusedRouter = GoRouter(routes: [GoRoute(path: '/unused', builder: (_, __) => UnusedPage())]);
"""),
        source("lib/pages.dart", """
export 'home.dart';
export 'details.dart';
export 'unused.dart';
"""),
        source("lib/home.dart", """
import 'details.dart';
class HomeScreen extends StatelessWidget {
    Widget build(BuildContext context) => Button(onPressed: () =>
        Navigator.push(context, MaterialPageRoute(builder: (_) => DetailsPage())));
}
"""),
        source("lib/details.dart", "class DetailsPage extends StatelessWidget {}"),
        source("lib/unused.dart", "class UnusedPage extends StatelessWidget {}"),
    ]

    with pytest.raises(ValueError, match=r"UnusedPage \(lib/unused.dart\)$"):
        validate_generated_project_files(config, [], files)
    validate_flutter_page_references(files[:-1], "sample")


def test_android_androidx_graph_from_launcher_connects_fragments_and_intents():
    files = [
        source("app/src/main/AndroidManifest.xml", """
<manifest xmlns:android="http://schemas.android.com/apk/res/android">
    <application>
        <activity android:name=".HostActivity" android:exported="true">
            <intent-filter>
                <action android:name="android.intent.action.MAIN"/>
                <category android:name="android.intent.category.LAUNCHER"/>
            </intent-filter>
        </activity>
        <activity android:name=".DetailsActivity"/>
        <activity android:name=".UnusedActivity"/>
    </application>
</manifest>
"""),
        source("HostActivity.kt", """
package sample.app
class HostActivity : AppCompatActivity() {
    fun onCreate() { setContentView(ActivityHostBinding.inflate(layoutInflater).root) }
}
"""),
        source("res/layout/activity_host.xml", """
<androidx.fragment.app.FragmentContainerView xmlns:app="http://schemas.android.com/apk/res-auto"
    app:navGraph="@navigation/main"/>
"""),
        source("res/navigation/main.xml", """
<navigation xmlns:app="http://schemas.android.com/apk/res-auto">
    <include app:graph="@navigation/feature"/>
</navigation>
"""),
        source("res/navigation/feature.xml", """
<navigation xmlns:android="http://schemas.android.com/apk/res/android">
    <fragment android:name="sample.app.HomeFragment"/>
</navigation>
"""),
        source("HomeFragment.java", """
package sample.app;
class HomeFragment extends Fragment {
    void open() { startActivity(new Intent(requireContext(), DetailsActivity.class)); }
}
"""),
        source("DetailsActivity.kt", """
package sample.app
class DetailsActivity : ComponentActivity()
"""),
        source("UnusedActivity.kt", """
package sample.app
class UnusedActivity : ComponentActivity()
"""),
    ]

    for navigation in (None, {"start_screen": "host"}):
        with pytest.raises(ValueError, match=r"sample\.app\.UnusedActivity \(UnusedActivity\.kt\)$"):
            validate_android_page_references(files, "sample.app", navigation=navigation)
        validate_android_page_references(files[:-1], "sample.app", navigation=navigation)


def test_written_flutter_sources_use_actual_pubspec_package(tmp_path):
    config = SimpleNamespace(project_dir=tmp_path, platform="flutter", appname="different")
    (tmp_path / "lib").mkdir()
    (tmp_path / "pubspec.yaml").write_text("name: sample\n", encoding="utf-8")
    (tmp_path / "lib/main.dart").write_text(
        "import 'package:sample/home.dart';\nvoid main() => runApp(HomeScreen());", encoding="utf-8")
    (tmp_path / "lib/home.dart").write_text("class HomeScreen extends StatelessWidget {}", encoding="utf-8")
    validate_written_page_references(config)


def test_flutter_typed_router_connects_generated_route_table():
    files = [
        source("lib/main.dart", """
import 'router.dart' as routes;
void main() => runApp(MaterialApp.router(routerConfig: GoRouter(routes: routes.$appRoutes)));
"""),
        source("lib/router.dart", """
import 'home.dart';
part 'router.g.dart';
@TypedGoRoute<HomeRoute>(path: '/')
class HomeRoute extends GoRouteData {
    Widget build(BuildContext context, GoRouterState state) => HomeScreen();
}
"""),
        source("lib/home.dart", "class HomeScreen extends StatelessWidget {}"),
    ]
    validate_flutter_page_references(files, "sample")
    generated_part = source("lib/router.g.dart", "part of 'router.dart';\nList<RouteBase> get $appRoutes => [$homeRoute];")
    validate_flutter_page_references(files + [generated_part], "sample")


def test_generated_android_checks_kotlin_fragment_transaction(tmp_path):
    from app_framework_1.app_builder import validate_generated_project_files

    config = SimpleNamespace(platform="android", architecture="MVVM", namespace="sample.app", design_dir=tmp_path)
    files = [
        source("HostActivity.kt", """
package sample.app
class HostActivity : FragmentActivity() {
    fun onCreate() {
        supportFragmentManager.commit { replace<Summary>(R.id.host) }
    }
}
"""),
        source("Summary.kt", "package sample.app\nclass Summary : Fragment()"),
        source("Disconnected.kt", "package sample.app\nclass Disconnected : Fragment()"),
    ]
    with pytest.raises(ValueError, match=r"sample\.app\.Disconnected \(Disconnected\.kt\)$"):
        validate_generated_project_files(config, [], files, navigation={"start_screen": "host"})
    validate_generated_project_files(config, [], files[:-1], navigation={"start_screen": "host"})
