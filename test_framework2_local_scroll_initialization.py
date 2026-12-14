import copy

import pytest

from app_framework_2.builder2_utils import validate_builder2_ui_contract
from app_framework_2.compose_lifecycle_contracts import validate_entry
from test_framework2_compose_content_lifecycle import notice_sources


MODEL = '''package sample
import androidx.compose.foundation.ScrollState
import androidx.lifecycle.ViewModel
import androidx.lifecycle.viewModelScope
import kotlinx.coroutines.launch
class NoticeModel : ViewModel() {
    val scrollState = ScrollState(0)
    fun enter() {
        loading = true
        viewModelScope.launch { scrollState.scrollTo(0) }
    }
}
'''
ENTRY = 'val entry = model::enter; LaunchedEffect(model) { entry() }'


@pytest.mark.parametrize('role', ['permission_notice', 'personal_profile'])
@pytest.mark.parametrize('launch', ['viewModelScope.launch', 'viewModelScope.launch()'])
@pytest.mark.parametrize('state', ['val scrollState = ScrollState(0)',
                                 'val scrollState: ScrollState = ScrollState(0)',
                                 'val scrollState = androidx.compose.foundation.ScrollState(0)'])
def test_fixed_native_scroll_initialization(role, launch, state):
    source = MODEL.replace('viewModelScope.launch', launch).replace('val scrollState = ScrollState(0)', state)
    validate_entry(ENTRY, 'model', 'enter', source, role)


def test_native_import_alias_uses_real_type_evidence():
    source = MODEL.replace('import androidx.compose.foundation.ScrollState',
                           'import androidx.compose.foundation.ScrollState as NativeState')
    source = source.replace('val scrollState = ScrollState(0)', 'val scrollState = NativeState(0)')
    validate_entry(ENTRY, 'model', 'enter', source, 'permission_notice')


@pytest.mark.parametrize('before,after', [
    ('scrollState.scrollTo(0)', 'scrollState.scrollTo(10)'),
    ('scrollState.scrollTo(0)', 'scrollState.scrollTo(target)'),
    ('scrollState.scrollTo(0)', 'scrollState.animateScrollTo(0)'),
    ('scrollState.scrollTo(0)', 'scrollState.scrollTo(0); fetchNotice()'),
    ('scrollState.scrollTo(0)', 'scrollState.scrollTo(0); completed("fake")'),
    ('scrollState.scrollTo(0)', 'delay(3000); scrollState.scrollTo(0)'),
    ('scrollState.scrollTo(0)', 'if (ready) scrollState.scrollTo(0)'),
    ('scrollState.scrollTo(0)', 'for (i in 1..2) scrollState.scrollTo(0)'),
    ('scrollState.scrollTo(0)', 'val scrollState = service; scrollState.scrollTo(0)'),
    ('scrollState.scrollTo(0)', 'resetScroll()'),
    ('scrollState.scrollTo(0)', 'loadNotice()'),
    ('scrollState.scrollTo(0)', 'loading = true'),
    ('viewModelScope.launch {', 'viewModelScope.launch(Dispatchers.IO) {'),
    ('viewModelScope.launch {', 'otherScope.launch {'),
    ('val scrollState', 'var scrollState'),
    ('ScrollState(0)', 'OtherState(0)'),
    ('ScrollState(0)', 'service'),
    ('ScrollState(0)', 'ScrollState(1)'),
    ('import androidx.compose.foundation.ScrollState', 'import custom.ScrollState'),
    ('import androidx.lifecycle.ViewModel', 'import custom.ViewModel'),
    ('import androidx.lifecycle.viewModelScope', 'import custom.viewModelScope'),
    ('import kotlinx.coroutines.launch', 'import custom.launch'),
    ('loading = true', 'val scrollState = service; loading = true'),
    ('loading = true', 'val viewModelScope = service; loading = true'),
    ('fun enter()', 'val viewModelScope = service\n    fun enter()'),
    ('fun enter()', 'fun launch() {}\n    fun enter()'),
    ('class NoticeModel : ViewModel()', 'class NoticeModel'),
])
def test_arbitrary_async_work_cannot_masquerade_as_scroll_reset(before, after):
    with pytest.raises(ValueError, match='launch is outside'):
        validate_entry(ENTRY, 'model', 'enter', MODEL.replace(before, after), 'permission_notice')


def test_helper_scroll_reset_is_validated_from_its_source():
    source = MODEL.replace('viewModelScope.launch { scrollState.scrollTo(0) }', 'resetPosition()')
    source = source.replace('fun enter()', 'fun resetPosition() { viewModelScope.launch { scrollState.scrollTo(0) } }\n    fun enter()')
    validate_entry(ENTRY, 'model', 'enter', source, 'permission_notice')
    with pytest.raises(ValueError, match='launch is outside'):
        validate_entry(ENTRY, 'model', 'enter', source.replace('scrollState.scrollTo(0)', 'fetchNotice()'), 'permission_notice')


def test_full_contract_accepts_local_scroll_and_preserves_receivers():
    files, registry = notice_sources()
    files[0]['content'] = files[0]['content'].replace('package sample',
        'package sample\nimport androidx.compose.foundation.ScrollState\nimport androidx.lifecycle.ViewModel\n'
        'import androidx.lifecycle.viewModelScope\nimport kotlinx.coroutines.launch')
    files[0]['content'] = files[0]['content'].replace('class NoticeModel {',
        'class NoticeModel : ViewModel() {\n    val nativeScroll = ScrollState(0)')
    files[0]['content'] = files[0]['content'].replace('loading = true; scrollPosition = 0',
        'loading = true; viewModelScope.launch { nativeScroll.scrollTo(0) }')
    original = copy.deepcopy(files)
    checked = validate_builder2_ui_contract(files, registry)
    assert files == original
    assert checked[0]['content'] == original[0]['content']
    assert 'nativeScroll.scrollTo(0)' in checked[0]['content']
    assert checked[1]['content'].count('BUILDER2_PERMISSION_AGREE_TIMER') == 1
