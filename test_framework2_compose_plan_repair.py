import copy

import pytest

from app_framework_2.builder2_utils import merge_phase_repair
from app_framework_2.main_container import validate_main_container_sources


CUSTOM = '''package sample
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.selection.selectable
import androidx.compose.foundation.selection.selectableGroup
@Composable
fun Builder2MainBottomTabs(activeTab: MainTab, onSelectTab: (MainTab) -> Unit) {
 Row(modifier = Modifier.selectableGroup()) {
   tabs.forEach { tab ->
     val selected = activeTab == tab
     Surface(modifier = Modifier.selectable(selected = selected, role = Role.Tab,
       onClick = { if (tab != activeTab) onSelectTab(tab) })) { Text(tab.label) }
   }
 }
}'''
NAV = {'mainContainer': {'tabs': []}}


def test_custom_native_compose_tabs_preserve_state_and_click_contract():
    validate_main_container_sources([{'path': 'Tabs.kt', 'content': CUSTOM}], NAV, 'compose', phase='plan')


@pytest.mark.parametrize('before,after', [
    ('selected = selected', 'selected = false'),
    ('activeTab == tab', 'true == false'),
    ('activeTab == tab', 'activeTab == activeTab'),
    ('onSelectTab(tab)', 'noop(tab)'),
    ('Role.Tab', 'Role.Button'),
    ('Modifier.selectableGroup()', 'Modifier'),
])
def test_custom_bar_without_real_selection_semantics_is_rejected(before, after):
    with pytest.raises(ValueError, match='native bottom navigation widget'):
        validate_main_container_sources([{'path': 'Tabs.kt', 'content': CUSTOM.replace(before, after)}],
                                        NAV, 'compose', phase='plan')


def test_parameterized_material_navigation_bar_is_counted_once():
    code = '''@Composable fun Builder2MainBottomTabs() {
 NavigationBar(modifier = Modifier.fillMaxWidth()) { NavigationBarItem(selected = true, onClick = {}) }
}'''
    validate_main_container_sources([{'path': 'Tabs.kt', 'content': code}], NAV, 'compose', phase='plan')
    with pytest.raises(ValueError, match='native bottom navigation widget'):
        validate_main_container_sources([{'path': 'Tabs.kt', 'content': code.replace(
            ' NavigationBar(modifier', ' NavigationBar() {}\n NavigationBar(modifier')}], NAV, 'compose', phase='plan')


def test_plan_source_patch_preserves_metadata_and_other_shared_files():
    plan = {'sharedFiles': [{'path': 'Tabs.kt', 'content': 'bad'}, {'path': 'Theme.kt', 'content': 'keep'}],
            'batches': [{'id': 'batch-1', 'files': ['Home.kt']}], 'assemblyFiles': ['App.kt']}
    original = copy.deepcopy(plan)
    patch = {'files': [{'path': 'Tabs.kt', 'content': CUSTOM}]}
    merged = merge_phase_repair(plan, patch, ['Tabs.kt'])
    assert plan == original
    assert merged['batches'] == original['batches']
    assert merged['assemblyFiles'] == original['assemblyFiles']
    assert merged['sharedFiles'][1] == original['sharedFiles'][1]
    assert merged['sharedFiles'][0]['content'] == CUSTOM


def test_plan_patch_cannot_change_metadata_or_unrequested_files():
    plan = {'sharedFiles': [{'path': 'Tabs.kt', 'content': 'bad'}], 'batches': [], 'assemblyFiles': []}
    with pytest.raises(ValueError):
        merge_phase_repair(plan, {'sharedFiles': [{'path': 'Tabs.kt', 'content': CUSTOM}], 'batches': []}, ['Tabs.kt'])
    with pytest.raises(ValueError, match='rule=enum'):
        merge_phase_repair(plan, {'files': [{'path': 'Other.kt', 'content': CUSTOM}]}, ['Tabs.kt'])
    with pytest.raises(ValueError, match='protocol v1/files'):
        merge_phase_repair(plan, {'sharedFiles': [{'path': 'Tabs.kt', 'content': CUSTOM}]}, ['Tabs.kt'])
