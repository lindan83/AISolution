import copy
import json

import pytest

from app_framework_2.builder2_utils import PhaseValidationError, merge_phase_file_patch, validate_builder2_ui_contract
from app_framework_2.operation_members import materialize_operation_members, validate_unit_completion


def completion_event():
    return {'eventId': 'load-event', 'interactionId': 'home-load',
            'trigger': {'kind': 'onLoad', 'method': 'enter', 'operationMember': 'loadProfile'},
            'sources': {},
            'success': {'actions': [{'kind': 'call', 'method': 'loaded', 'writes': ['loading', 'error'],
                                    'arguments': [{'source': 'completed', 'type': 'Unit'}]}]},
            'failure': {'actions': [{'kind': 'call', 'method': 'failed', 'writes': ['loading', 'error'],
                                    'arguments': [{'source': 'errorMessage', 'type': 'String'}]}]}}


@pytest.mark.parametrize('arguments', [
    [], None, [{'source': 'response', 'type': 'Unit'}],
    [{'source': 'completed', 'type': 'Unit', 'nullable': True}],
    [{'source': 'completed', 'type': 'Unit', 'field': 'data'}],
    [{'source': 'completed', 'type': 'Unit', 'field': ''}],
    [{'source': 'completed', 'type': 'Unit?' }],
    [{'source': 'completed', 'type': 'kotlin.Unit'}],
    [{'source': 'completed', 'type': 'String'}],
    [{'source': 'completed', 'type': 'Unit'}, {'source': 'completed', 'type': 'Unit'}],
])
def test_unit_completion_has_one_fixed_argument(arguments):
    event = completion_event()
    event['success']['actions'][0]['arguments'] = arguments
    with pytest.raises(ValueError, match='load-event.*loadProfile.*Unit completion'):
        validate_unit_completion(event)


def test_completion_rejects_missing_multiple_or_screen_receivers():
    for mutation in ('missing', 'multiple', 'screen'):
        event = completion_event()
        if mutation == 'missing':
            event['success']['actions'] = []
        elif mutation == 'multiple':
            event['success']['actions'] *= 2
        else:
            event['success']['actions'][0]['owner'] = 'screen'
        with pytest.raises(ValueError, match='Unit completion'):
            validate_unit_completion(event)


def test_alternate_completion_metadata_does_not_replace_typed_argument():
    event = completion_event()
    event['success']['actions'][0]['arguments'] = []
    event['success'].update(completionSource='completed', completionType='Unit', hostCallback='openHome')
    with pytest.raises(ValueError, match=r'arguments: \[\] is invalid'):
        validate_unit_completion(event)


@pytest.mark.parametrize('name', ['loadProfile', 'submitForm', 'sendOtp', 'switchChannel'])
def test_missing_operation_type_is_rejected_without_name_based_inference(name):
    event = completion_event()
    event['trigger']['operationMember'] = name
    event['success']['actions'][0]['arguments'] = []
    with pytest.raises(ValueError, match='Repair metadata and model together') as caught:
        materialize_operation_members('class Model {}', 'Model', [event])
    assert name in str(caught.value)
    assert 'load-event' in str(caught.value)
    assert '{"source":"completed","type":"Unit"}' in str(caught.value)


@pytest.mark.parametrize('argument', [
    {'source': 'response', 'type': 'Unit'},
    {'source': 'response', 'type': 'Unit?'},
    {'source': 'completed', 'type': 'String'},
])
def test_operation_materialization_uses_same_completion_protocol(argument):
    event = completion_event()
    event['success']['actions'][0]['arguments'] = [argument]
    with pytest.raises(ValueError):
        materialize_operation_members('class Model {}', 'Model', [event])


PORT = '''package sample
interface HomePort {
    var loadProfile: (suspend () -> Unit)?
    fun loaded()
}
'''
MODEL = '''package sample
class Model : HomePort {
    override var loadProfile: (suspend () -> Unit)? = null
    var loading by mutableStateOf(false)
    var error by mutableStateOf("")
    fun enter() {
        if (loading) return
        val operation = loadProfile ?: return
        loading = true
        scope.launch {
            try { operation.invoke(); loaded(Unit) }
            catch (failure: Exception) { failed(failure.message.orEmpty()) }
        }
    }
    override fun loaded() { loaded(Unit) }
    fun loaded(completed: Unit) { loading = false; error = "" }
    fun failed(message: String) { loading = false; error = message }
}
'''
SCREEN = '''package sample
@Composable
fun Home(model: Model) {
    val load = model::enter
    LaunchedEffect(model) { load() }
    Text(model.error)
}
'''
BASE = 'app/src/main/java/sample/'


def home_sources():
    page = {'pageId': 'home-page', 'name': 'home', 'source': {
        'path': BASE + 'Home.kt', 'symbol': 'Home', 'modelType': 'Model', 'modelParameter': 'model'},
        'events': [completion_event()]}
    files = [{'path': BASE + 'HomePort.kt', 'content': PORT},
             {'path': BASE + 'Model.kt', 'content': MODEL},
             {'path': BASE + 'Home.kt', 'content': SCREEN},
             {'path': 'ui_binding_manifest.json', 'content': json.dumps({
                 'schemaVersion': 1, 'kind': 'ui_binding_manifest', 'pages': [page]})}]
    registry = {'pages': [{'pageId': page['pageId'], 'requiredApiEvents': ['load-event'],
                          'businessEvents': {'load-event': {'interactionId': 'home-load', 'contentRole': 'home_profile'}}}]}
    return files, registry


def test_typed_completion_preserves_inherited_callback_and_passes_full_gate():
    files, registry = home_sources()
    original = copy.deepcopy(files)
    checked = validate_builder2_ui_contract(files, registry)
    assert files == original
    assert checked[0]['content'] == PORT
    assert 'override fun loaded()' in checked[1]['content']
    assert 'fun loaded(completed: Unit)' in checked[1]['content']
    assert validate_builder2_ui_contract(checked, registry) == checked


def test_zero_argument_receiver_does_not_satisfy_typed_event():
    files, registry = home_sources()
    files[1]['content'] = MODEL.replace('fun loaded(completed: Unit) { loading = false; error = "" }', '')
    with pytest.raises(PhaseValidationError, match='UI result receiver missing or ambiguous'):
        validate_builder2_ui_contract(files, registry)


def test_metadata_only_patch_cannot_complete_source_repair():
    files, registry = home_sources()
    original = copy.deepcopy(files)
    manifest = json.loads(files[-1]['content'])
    manifest['pages'][0]['events'][0]['success']['actions'][0]['arguments'] = []
    files[-1]['content'] = json.dumps(manifest)
    files[1]['content'] = MODEL.replace('fun loaded(completed: Unit) { loading = false; error = "" }', '')
    retained = {'files': files}
    snapshot = copy.deepcopy(retained)
    with pytest.raises(PhaseValidationError, match='Unit completion needs') as caught:
        validate_builder2_ui_contract(files, registry)
    scope = caught.value.repair_paths
    assert BASE + 'Model.kt' in scope and 'ui_binding_manifest.json' in scope
    assert BASE + 'HomePort.kt' not in scope
    patched = merge_phase_file_patch(retained, {'files': [original[-1]]}, scope)
    with pytest.raises(PhaseValidationError, match='UI result receiver missing'):
        validate_builder2_ui_contract(patched['files'], registry)
    patched = merge_phase_file_patch(retained, {'files': [original[1], original[-1]]}, scope)
    checked = validate_builder2_ui_contract(patched['files'], registry)
    assert checked[0]['content'] == PORT
    assert retained == snapshot


def test_completion_cannot_be_fabricated_without_adapter_invocation():
    files, registry = home_sources()
    files[1]['content'] = MODEL.replace('operation.invoke(); loaded(Unit)', 'loaded(Unit)')
    with pytest.raises(PhaseValidationError, match='must await its cache operation'):
        validate_builder2_ui_contract(files, registry)


def test_non_unit_operations_keep_their_real_result_type():
    event = completion_event()
    event['success']['actions'][0]['arguments'] = [{'source': 'response', 'type': 'Map<String, String>'}]
    output = materialize_operation_members('class Model {}', 'Model', [event])
    assert 'suspend () -> Map<String, String>' in output
    assert 'suspend () -> Unit' not in output
