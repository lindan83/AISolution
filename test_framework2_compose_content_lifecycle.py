import copy
import json

import pytest

from app_framework_2.builder2_utils import (
    PhaseValidationError, merge_phase_file_patch, validate_builder2_ui_contract,
)
from app_framework_2.compose_lifecycle_contracts import validate_entry, validate_metadata


MODEL = '''package sample
class NoticeModel {
    var loading by mutableStateOf(false)
    var html by mutableStateOf("")
    var error by mutableStateOf("")
    var scrollPosition by mutableStateOf(0)
    var unlocked by mutableStateOf(false)
        private set
    var loadNotice: (suspend () -> String)? = null
    fun enter() { loading = true; scrollPosition = 0 }
    fun completed(data: String) { html = data; loading = false }
    fun failed(message: String) { error = message; loading = false }
    fun unlock() { unlocked = true }
}
'''
SCREEN = '''package sample
@Composable
fun Notice(model: NoticeModel) {
    val enter = model::enter
    LaunchedEffect(model) { enter() }
    Text(AnnotatedString.fromHtml(model.html))
    Button(enabled = model.unlocked, onClick = {}) {}
}
'''
BASE = 'app/src/main/java/sample/'


def notice_sources():
    event = {'eventId': 'notice-load', 'interactionId': 'load-content',
             'trigger': {'kind': 'onLoad', 'method': 'enter'}, 'sources': {},
             'permissionAgreeGate': {'unlockedProperty': 'unlocked', 'unlockMethod': 'unlock'},
             'success': {'actions': [{'kind': 'call', 'method': 'completed', 'writes': ['html', 'loading'],
                                     'arguments': [{'source': 'response', 'field': 'data', 'type': 'String'}]}]},
             'failure': {'actions': [{'kind': 'call', 'method': 'failed', 'writes': ['error', 'loading'],
                                     'arguments': [{'source': 'errorMessage', 'type': 'String'}]}]}}
    page = {'pageId': 'notice-page', 'name': 'Notice', 'source': {
        'path': BASE + 'Notice.kt', 'symbol': 'Notice', 'modelParameter': 'model',
        'modelType': 'NoticeModel', 'modelPath': BASE + 'NoticeModel.kt'}, 'events': [event]}
    files = [{'path': BASE + 'NoticeModel.kt', 'content': MODEL},
             {'path': BASE + 'Notice.kt', 'content': SCREEN},
             {'path': 'ui_binding_manifest.json', 'content': json.dumps({
                 'schemaVersion': 1, 'kind': 'ui_binding_manifest', 'pages': [page]})}]
    registry = {'pages': [{'pageId': page['pageId'], 'requiredApiEvents': [event['eventId']],
                          'businessEvents': {event['eventId']: {
                              'interactionId': event['interactionId'], 'contentRole': 'permission_notice'}}}]}
    return files, registry


def test_host_entry_passes_full_gate_and_timer_is_idempotent():
    files, registry = notice_sources()
    original = copy.deepcopy(files)
    checked = validate_builder2_ui_contract(files, registry)
    assert files == original
    assert checked[1]['content'].count('// BUILDER2_PERMISSION_AGREE_TIMER') == 1
    rechecked = validate_builder2_ui_contract(checked, registry)
    assert rechecked[:2] == checked[:2]
    # Render evidence refreshes source offsets after the timer is first inserted.
    assert validate_builder2_ui_contract(rechecked, registry) == rechecked
    # A previously supplied operation property may stay unbound without changing
    # another phase's interface. The local entry and manifest remain host-owned.
    assert 'var loadNotice:' in checked[0]['content']


@pytest.mark.parametrize('role', ['permission_notice', 'personal_profile', 'kyc_profile', 'home_profile'])
@pytest.mark.parametrize('alias', ['entry', 'enter'])
def test_all_content_roles_require_actual_model_keyed_entry(role, alias):
    body = f'val {alias} = model::enter; LaunchedEffect(model) {{ {alias}() }}'
    event = {'trigger': {'kind': 'onLoad', 'method': 'enter'}}
    if role == 'home_profile':
        event['trigger']['operationMember'] = 'loadProfile'
        event['success'] = {'actions': [{'arguments': [{'source': 'completed', 'type': 'Unit'}]}]}
    validate_metadata(event, role)
    validate_entry(body, 'model', 'enter', MODEL, role)


@pytest.mark.parametrize('body', [
    'val entry = model::enter; LaunchedEffect(model) {}',
    'val entry = model::enter; entry()',
    'val entry = model::enter; Button(onClick = { entry() }) {}',
    'val entry = model::enter; LaunchedEffect(Unit) { entry() }',
    'val entry = model::enter; LaunchedEffect(model, Unit) { entry() }',
    'val entry = model::enter; LaunchedEffect(model) { if (ready) entry() }',
    'val entry = model::enter; LaunchedEffect(model) { for (i in 1..2) entry() }',
    'val entry = model::enter; LaunchedEffect(model) { entry(); entry() }',
    'val entry = model::enter; LaunchedEffect(model) { entry() }; model.enter()',
    'val entry = model::enter; val other = entry; LaunchedEffect(model) { other() }',
    'val entry = model::enter; if (ready) { LaunchedEffect(model) { entry() } }',
    'val entry = model::enter; SideEffect { entry() }',
    'LaunchedEffect(model) { val entry = model::enter; entry() }',
    '// val entry = model::enter\nLaunchedEffect(model) { entry() }',
])
def test_unused_or_wrongly_scheduled_source_reference_is_rejected(body):
    with pytest.raises(ValueError):
        validate_entry(body, 'model', 'enter', MODEL, 'permission_notice')


@pytest.mark.parametrize('role', ['permission_notice', 'personal_profile'])
@pytest.mark.parametrize('member', ['loadNotice', None, ''])
def test_host_dispatch_metadata_cannot_declare_adapter_slot(role, member):
    with pytest.raises(ValueError, match='remove trigger.operationMember'):
        validate_metadata({'trigger': {'kind': 'onLoad', 'method': 'enter', 'operationMember': member}}, role)


@pytest.mark.parametrize('body', [
    'val op = loadNotice ?: return; completed(op.invoke())',
    'viewModelScope.launch { completed(loadNotice!!.invoke()) }',
    'runBlocking { loading = true }',
    'completed("fake HTML")',
    'loadThroughHelper()',
])
def test_metadata_removal_cannot_hide_adapter_or_fake_success(body):
    files, registry = notice_sources()
    files[0]['content'] = MODEL.replace('loading = true; scrollPosition = 0', body)
    files[0]['content'] = files[0]['content'].replace(
        'fun unlock()', 'fun loadThroughHelper() { val op = loadNotice ?: return; completed(op.invoke()) }\n    fun unlock()')
    with pytest.raises(PhaseValidationError, match='only initialize state'):
        validate_builder2_ui_contract(files, registry)


def test_repair_scope_includes_model_metadata_and_screen_and_preserves_retained_files():
    files, registry = notice_sources()
    contract = json.loads(files[2]['content'])
    contract['pages'][0]['events'][0]['trigger']['operationMember'] = 'loadNotice'
    files[2]['content'] = json.dumps(contract)
    files[0]['content'] = MODEL.replace('loading = true; scrollPosition = 0',
                                        'val op = loadNotice ?: return; completed(op.invoke())')
    original = copy.deepcopy(files)
    with pytest.raises(PhaseValidationError, match='uses host dispatch') as caught:
        validate_builder2_ui_contract(files, registry)
    assert set(caught.value.repair_paths) == {f['path'] for f in files}
    retained = {'files': files}
    correct_files, _ = notice_sources()
    metadata_only = merge_phase_file_patch(retained, {'files': [correct_files[2]]}, caught.value.repair_paths)
    with pytest.raises(PhaseValidationError, match='only initialize state'):
        validate_builder2_ui_contract(metadata_only['files'], registry)
    repaired = merge_phase_file_patch(retained, {'files': [correct_files[0], correct_files[2]]}, caught.value.repair_paths)
    validate_builder2_ui_contract(repaired['files'], registry)
    assert files == original


def test_lifecycle_diagnostic_distinguishes_missing_method_from_wrong_metadata():
    files, registry = notice_sources()
    files[0]['content'] = MODEL.replace('fun enter()', 'fun other()')
    with pytest.raises(PhaseValidationError, match='zero-argument model page-entry method'):
        validate_builder2_ui_contract(files, registry)
