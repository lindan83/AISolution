import json
from types import SimpleNamespace

import pytest

from app_framework_2.builder2_utils import (
    create_builder2_compose_extra_components, validate_builder2_compose_navigation_inputs,
    validate_written_builder2_compose_navigation,
)
from app_framework_2.technical_baselines import technical_baseline, validate_baseline_files


GRAPH = '''
package sample.app
import androidx.compose.runtime.Composable
import androidx.navigation3.runtime.NavKey
import androidx.navigation3.runtime.rememberNavBackStack
import androidx.navigation3.runtime.entryProvider
import androidx.navigation3.ui.NavDisplay
import kotlinx.serialization.Serializable
@Serializable data object HomeRoute : NavKey
@Serializable data object DetailsRoute : NavKey
@Composable
fun AppNavHost() {
    val backStack = rememberNavBackStack(HomeRoute)
    Builder2PrototypeNavigation(pages = mapOf(
        "home" to { backStack.add(HomeRoute) },
        "details" to { backStack.add(DetailsRoute) }
    )) {
        NavDisplay(backStack = backStack, entryProvider = entryProvider {
            entry<HomeRoute> { HomeScreen() }
            entry<DetailsRoute> { DetailsScreen() }
        })
    }
}
'''


def fixture(tmp_path, graph=GRAPH):
    config = SimpleNamespace(namespace='sample.app', project_dir=tmp_path, app_output_dir=tmp_path,
                             technical_baseline=technical_baseline('compose'))
    nav = {'pages': ['home', 'details'], 'start_screen': 'home', 'routes': [], 'prototypePageIndex': True}
    manifest = {'pages': [{'pageId': name, 'aliases': [name], 'source': {'path': 'Screens.kt', 'symbol': symbol}}
                          for name, symbol in [('home', 'HomeScreen'), ('details', 'DetailsScreen')]]}
    files = [{'path': 'ui_binding_manifest.json', 'content': json.dumps(manifest)},
             {'path': 'Screens.kt', 'content': '''package sample.app
import androidx.compose.runtime.Composable
@Composable fun HomeScreen() {}
@Composable fun DetailsScreen() {}
'''}, {'path': 'AppNavHost.kt', 'content': graph}]
    return config, nav, files


def test_nav3_baseline_registers_all_pages_and_debug_index(tmp_path):
    config, nav, files = fixture(tmp_path)
    validate_baseline_files('compose', files)
    assert config.technical_baseline['id'] == 'compose-mvvm-nav3-v1'
    assert validate_builder2_compose_navigation_inputs(config, nav, files) == 'sample.app.AppNavHost()'


@pytest.mark.parametrize('before,after,message', [
    ('"details" to { backStack.add(DetailsRoute) }', '"details" to { otherStack.add(DetailsRoute) }', 'actual display backStack'),
    ('"details" to { backStack.add(DetailsRoute) }', '"details" to { backStack.add(HomeRoute) }', 'cannot open'),
    ('entry<DetailsRoute> { DetailsScreen() }', '', 'no distinct destination'),
    ('entry<DetailsRoute> { DetailsScreen() }', 'entry<HomeRoute> { DetailsScreen() }', 'Duplicate destination'),
    ('rememberNavBackStack(HomeRoute)', 'rememberNavBackStack(DetailsRoute)', 'initial destination'),
    ('rememberNavBackStack(HomeRoute)', 'rememberNavBackStack(HomeRoute, DetailsRoute)', 'one explicit initial'),
    ('"details" to { backStack.add(DetailsRoute) }', '"details" to { if (loggedIn) backStack.add(DetailsRoute) }', 'actual display backStack'),
])
def test_nav3_preview_rejects_unreachable_or_wrong_destinations(tmp_path, before, after, message):
    config, nav, files = fixture(tmp_path, GRAPH.replace(before, after))
    with pytest.raises(ValueError, match=message):
        validate_builder2_compose_navigation_inputs(config, nav, files)


def test_nav3_preview_can_clear_stack_for_independent_review(tmp_path):
    config, nav, files = fixture(tmp_path, GRAPH.replace('backStack.add(DetailsRoute)',
                                                        'backStack.clear(); backStack.add(DetailsRoute)'))
    validate_builder2_compose_navigation_inputs(config, nav, files)


def test_nav3_assembly_and_written_checks_preserve_graph_without_nav2_fallback(tmp_path):
    config, nav, files = fixture(tmp_path)
    base = tmp_path / 'app/src/main/java/sample/app'
    base.mkdir(parents=True)
    for item in files:
        target = tmp_path / item['path'] if item['path'].endswith('.json') else base / item['path']
        target.write_text(item['content'])
    manifest = json.loads((tmp_path / 'ui_binding_manifest.json').read_text())
    for page in manifest['pages']:
        page['source']['path'] = 'app/src/main/java/sample/app/Screens.kt'
    (tmp_path / 'ui_binding_manifest.json').write_text(json.dumps(manifest))
    create_builder2_compose_extra_components(config, nav, files)
    assert (base / 'AppNavHost.kt').read_text() == GRAPH
    assert (base / 'Builder2PrototypeNavigation.kt').is_file()
    assert 'NavHost(' not in (base / 'MainActivity.kt').read_text().replace('AppNavHost(', '')
    validate_written_builder2_compose_navigation(config, nav)
