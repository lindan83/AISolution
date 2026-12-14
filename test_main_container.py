import copy
from pathlib import Path
from types import SimpleNamespace

import pytest

from app_framework_2.main_container import (
    attach_main_container_actions, main_container_prompt, read_main_container,
    split_navigation_html, validate_main_container_sources, prepare_navigation_reference,
)
from app_framework_2.interaction_inputs import load_interaction_design, navigation_from_document
from app_framework_2.builder2_utils import Builder2BuildRepairPolicy


ROOT = Path(__file__).parent / 'design/xtingocredit-nigeria'


@pytest.fixture(scope='module')
def design():
    return load_interaction_design(ROOT, appid='xtingocredit-nigeria')


def test_real_document_projects_content_only_and_keeps_tab_events(design):
    container = design['mainContainer']
    pages = {tab['screenId'] for tab in container['tabs']}
    original = (ROOT / 'approved/stage2_screens/h007-home-all-states/screen.html').read_text()
    assert 'data-section-id="bottomTabs"' in original
    assert len(container['visualReferences']) == 3
    for item in design['manifest']['items']:
        if item['id'] in pages:
            for state in item['states']:
                assert 'data-section-id="bottomTabs"' not in state['htmlContent']
                assert 'data-element-id="tabApply"' not in state['htmlContent']
    navigation = navigation_from_document(design)
    events = [action for action in navigation['actions'] if action.get('navigationOwner') == 'main']
    assert len(events) == 9
    assert all(action['execution'] == 'local' and action['actionKind'] == 'select_tab' for action in events)
    assert {action['id'] for action in events} == {
        action['id'] for action in design['document']['interactions']
        if '-primary-tab' in action['id']}
    for platform in ('android', 'compose', 'flutter'):
        rules = main_container_prompt(navigation, platform)
        assert 'SHARED MAIN CONTAINER CONTRACT' in rules
        assert 'bottomTabs' in rules and 'h043-personal-center-default' in rules


@pytest.mark.parametrize('key,value', [
    ('defaultTab', 'unknown'), ('navigationOwner', 'page'),
    ('pageContentIncludesNavigation', True), ('tabs', []),
])
def test_reject_incomplete_or_conflicting_container(design, key, value):
    document = copy.deepcopy(design['document'])
    document['architecture']['mainContainer'][key] = value
    with pytest.raises(ValueError):
        read_main_container(document)


def test_reject_missing_controls_and_conflicting_actions(design):
    container = design['mainContainer']
    with pytest.raises(ValueError, match='section'):
        split_navigation_html('<html><body><main/></body></html>', container)
    actions = copy.deepcopy(navigation_from_document(design)['actions'])
    tab = next(action for action in actions if action.get('navigationOwner'))
    tab['targets'] = []
    with pytest.raises(ValueError, match='Conflicting'):
        attach_main_container_actions(container, actions)


def sources(platform):
    if platform == 'compose':
        return [
            {'path': 'Tabs.kt', 'content': '''
@Composable fun Builder2MainBottomTabs() { NavigationBar { NavigationBarItem(selected = true) } }
'''},
            {'path': 'Host.kt', 'content': '''
@Composable fun Builder2MainContainer() { Scaffold(bottomBar = { Builder2MainBottomTabs() }) { HomeScreen() } }
@Composable fun HomeScreen() { Text("Home") }
@Composable fun AppNavHost() { Builder2MainContainer() }
'''},
        ]
    if platform == 'flutter':
        return [
            {'path': 'lib/tabs.dart', 'content': '''
class Builder2MainBottomTabs extends StatelessWidget {
  const Builder2MainBottomTabs({super.key});
  Widget build(BuildContext context) { return NavigationBar(destinations: []); }
}
'''},
            {'path': 'lib/host.dart', 'content': '''
class Builder2MainContainer extends StatelessWidget {
  Widget build(BuildContext context) { return Scaffold(bottomNavigationBar: Builder2MainBottomTabs(), body: HomeScreen()); }
}
class HomeScreen extends StatelessWidget { Widget build(BuildContext context) { return Text('Home'); } }
Widget app() { return MaterialApp.router(routerConfig: router,
 builder: (context, child) => Builder2MainContainer()); }
'''},
        ]
    return [
        {'path': 'app/src/main/res/layout/builder2_main_bottom_tabs.xml', 'content': '''
<LinearLayout xmlns:android="http://schemas.android.com/apk/res/android">
<View android:id="@+id/tabApply"/><View android:id="@+id/tabRepay"/><View android:id="@+id/tabPersonal"/>
</LinearLayout>'''},
        {'path': 'app/src/main/res/layout/builder2_main_container.xml', 'content': '''
<LinearLayout><FrameLayout/><include layout="@layout/builder2_main_bottom_tabs"/></LinearLayout>'''},
        {'path': 'app/src/main/java/Host.kt', 'content': '''
class Builder2MainContainerActivity : Activity() {
 override fun onCreate(state: Bundle?) { setContentView(R.layout.builder2_main_container) }
}'''},
    ]


@pytest.mark.parametrize('platform', ['android', 'compose', 'flutter'])
def test_one_container_accepted_and_duplicate_bar_rejected(design, platform):
    navigation = {'mainContainer': design['mainContainer']}
    files = sources(platform)
    validate_main_container_sources(files, navigation, platform)
    if platform == 'android':
        extra = {'path': 'app/src/main/res/layout/home.xml', 'content': '''
<LinearLayout><include layout="@layout/builder2_main_bottom_tabs"/></LinearLayout>'''}
    elif platform == 'compose':
        extra = {'path': 'Other.kt', 'content': '@Composable fun OtherPage() { Builder2MainBottomTabs() }'}
    else:
        extra = {'path': 'lib/other.dart', 'content': 'class OtherPage { Widget build(context) { return Builder2MainBottomTabs(); } }'}
    with pytest.raises(ValueError, match='Shared main container'):
        validate_main_container_sources([*files, extra], navigation, platform)
    with pytest.raises(ValueError, match='Shared main container'):
        validate_main_container_sources([*files, extra], navigation, platform, phase='batch')


@pytest.mark.parametrize('platform', ['android', 'compose', 'flutter'])
def test_compile_repair_cannot_reintroduce_page_tabs(design, platform):
    config = SimpleNamespace(platform=platform, interaction_design=design)
    policy = Builder2BuildRepairPolicy(config)
    before = {file['path']: file['content'].encode() for file in sources(platform)}
    assert not policy.patch_rejections(before, before)
    after = dict(before)
    after.pop(next(iter(after)))
    assert any('shared main container' in issue for issue in policy.patch_rejections(before, after))
    assert 'SHARED MAIN CONTAINER CONTRACT' in policy.extra_instructions()


def test_android_java_host_uses_same_contract(design):
    files = sources('android')
    files[-1] = {'path': 'app/src/main/java/Host.java', 'content': '''
class Builder2MainContainerActivity extends Activity {
 public void onCreate(Bundle state) { setContentView(R.layout.builder2_main_container); }
}'''}
    validate_main_container_sources(files, {'mainContainer': design['mainContainer']}, 'android')


@pytest.mark.parametrize('platform', ['compose', 'flutter'])
def test_unused_container_is_rejected(design, platform):
    files = sources(platform)
    files[1] = dict(files[1], content=files[1]['content'].replace(
        'fun AppNavHost() { Builder2MainContainer() }' if platform == 'compose' else
        'builder: (context, child) => Builder2MainContainer()',
        'fun AppNavHost() { HomeScreen() }' if platform == 'compose' else
        'builder: (context, child) => HomeScreen()'))
    with pytest.raises(ValueError, match='actually render'):
        validate_main_container_sources(files, {'mainContainer': design['mainContainer']}, platform)


@pytest.mark.parametrize('platform', ['compose', 'flutter'])
def test_multiple_main_container_instances_are_rejected(design, platform):
    files = sources(platform)
    files[1] = dict(files[1], content=files[1]['content'] + (
        '\n@Composable fun DuplicateHost() { Builder2MainContainer() }' if platform == 'compose' else
        '\nWidget duplicateHost() { return Builder2MainContainer(); }'))
    with pytest.raises(ValueError, match='exactly once'):
        validate_main_container_sources(files, {'mainContainer': design['mainContainer']}, platform)


@pytest.mark.parametrize('platform', ['compose', 'flutter'])
def test_comments_do_not_count_as_shared_navigation(design, platform):
    suffix = '.kt' if platform == 'compose' else '.dart'
    with pytest.raises(ValueError, match='implementation'):
        validate_main_container_sources([{'path': 'Fake' + suffix, 'content':
            '// Builder2MainBottomTabs() NavigationBar() Builder2MainContainer()'}],
            {'mainContainer': design['mainContainer']}, platform)


@pytest.mark.parametrize('platform', ['android', 'compose', 'flutter'])
def test_manifest_only_public_entry_preserves_container(tmp_path, monkeypatch, platform):
    from app_framework_2.app_builder2 import create
    monkeypatch.chdir(tmp_path)
    result = create(str(ROOT), platform, 'xtingocredit-nigeria', '1.0', 'XtingoCredit',
                    'sample.app', 'MVVM', manifest_only=True)
    assert result['navigation']['mainContainer']['navigationOwner'] == 'container'
    assert len(result['navigation']['mainContainer']['tabs']) == 3
    assert len([action for action in result['navigation']['actions'] if action.get('tabId')]) == 9


def test_visual_reference_keeps_navigation_styles_and_removes_other_page_styles():
    html = '''<html><head><style>
:root { --color: blue; } body { font-family: sans-serif; }
body > section.other { background: red; }
.tabs { color: var(--color); } .other { background: red; }
@media (max-width: 400px) { .tabs { padding: 4px; } .other { width: 200px; } }
</style></head><body><nav data-section-id="bottomTabs" class="tabs"><a>Apply</a></nav></body></html>'''
    reference, resources = prepare_navigation_reference(html, [])
    assert '.tabs' in reference and '--color' in reference and '@media' in reference
    assert '.other' not in reference and 'background: red' not in reference
