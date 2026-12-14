import json

import pytest

from app_framework_2.builder2_utils import (
    attach_builder2_request_sources,
    install_permission_agree_timer,
    kotlin_functions,
    validate_builder2_ui_contract,
    validate_page_source,
)
from app_modules_integration_2.integration_contracts import validate_page_source as validate_integration_page_source


SCREEN = "app/src/main/java/sample/ui/PermissionScreen.kt"
MODEL = "app/src/main/kotlin/sample/model/PermissionModels.kt"
LEGACY_MODEL = "app/src/main/java/sample/ui/PermissionViewModel.kt"
VIEW_MODEL = "class PermissionViewModel : ViewModel() {}"
UI = "@Composable\nfun PermissionScreen(model: PermissionViewModel) {}"


def page(model_path=None):
    source = {"path": SCREEN, "symbol": "PermissionScreen", "modelParameter": "model",
              "modelType": "PermissionViewModel"}
    if model_path is not None:
        source["modelPath"] = model_path
    return {"pageId": "permission", "source": source, "events": []}


@pytest.fixture(params=[validate_page_source, validate_integration_page_source])
def reader(request):
    return request.param


def write_sources(project, sources):
    for relative, code in sources.items():
        path = project / relative
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(code, encoding="utf-8")


@pytest.mark.parametrize("model_path", [SCREEN, None])
def test_viewmodel_in_same_file_as_screen(reader, tmp_path, model_path):
    write_sources(tmp_path, {SCREEN: f"package sample.ui\n{VIEW_MODEL}\n{UI}"})
    assert VIEW_MODEL in reader(tmp_path, page(model_path))[3]


def test_explicit_model_path_uses_actual_package_and_type(reader, tmp_path):
    write_sources(tmp_path, {
        SCREEN: f"package sample.ui\nimport sample.model.PermissionViewModel\n{UI}",
        MODEL: f"package sample.model\n{VIEW_MODEL}",
    })
    assert VIEW_MODEL in reader(tmp_path, page(MODEL))[3]

    (tmp_path / MODEL).write_text(f"package unrelated\n{VIEW_MODEL}", encoding="utf-8")
    with pytest.raises(ValueError, match="does not declare sample.model.PermissionViewModel"):
        reader(tmp_path, page(MODEL))


def test_legacy_named_file_and_ambiguity(reader, tmp_path):
    write_sources(tmp_path, {
        SCREEN: f"package sample.ui\n{UI}",
        LEGACY_MODEL: f"package sample.ui\n{VIEW_MODEL}",
    })
    assert VIEW_MODEL in reader(tmp_path, page())[3]

    write_sources(tmp_path, {SCREEN: f"package sample.ui\n{VIEW_MODEL}\n{UI}"})
    with pytest.raises(ValueError, match="missing or ambiguous"):
        reader(tmp_path, page())


def test_batch_validates_same_file_model_metadata():
    manifest = {"schemaVersion": 1, "kind": "ui_binding_manifest", "pages": [page(SCREEN)]}
    files = [{"path": SCREEN, "content": f"package sample.ui\n{VIEW_MODEL}\n{UI}"},
             {"path": "ui_binding_manifest.json", "content": json.dumps(manifest)}]
    assert json.loads(validate_builder2_ui_contract(files)[1]["content"]) == manifest
def test_tagged_component_interaction_keeps_stable_event_on_owning_page():
    registry = {"pages": [{"pageId": "page-1", "aliases": ["form"]}]}
    screens = [{"pageId": "page-1", "name": "form"}]
    navigation = {
        "components": [{"id": "confirm-exit", "owners": [{"pageId": "form"}]}],
        "actions": [{"id": "exit-kyc", "screen": "confirm-exit", "requiresBusinessWiring": True},
                    {"id": "preview", "screen": "form", "requiresBusinessWiring": True, "mode": "ui-walkthrough"}],
    }
    current = attach_builder2_request_sources(registry, screens, navigation)
    assert current == attach_builder2_request_sources(registry, screens, navigation)
    assert list(current["pages"][0]["businessEvents"].values()) == [
        {"interactionId": "exit-kyc"},
    ]
def test_permission_agree_timer_uses_the_declared_latch_once():
    source = '''
package sample
@Composable
fun Disclosure(view: DisclosureModel) {
    Button(enabled = view.canContinue, onClick = {}) {}
}
'''
    model = '''
class DisclosureModel {
    var canContinue by mutableStateOf(false)
        private set
    fun unlock() { canContinue = true }
}
'''
    gate = {"unlockedProperty": "canContinue", "unlockMethod": "unlock"}
    [page] = kotlin_functions(source)
    generated = install_permission_agree_timer(source, page, model, "view", gate)
    assert "androidx.compose.runtime.LaunchedEffect(view)" in generated
    assert "kotlinx.coroutines.delay(3000L)" in generated
    assert "view.unlock()" in generated
    [page] = kotlin_functions(generated)
    assert install_permission_agree_timer(generated, page, model, "view", gate) == generated
    resettable_model = model.replace("fun unlock()", "fun reset() { canContinue = false }\n    fun unlock()")
    with pytest.raises(ValueError, match="observable Boolean latch"):
        install_permission_agree_timer(generated, page, resettable_model, "view", gate)
def test_registration_check_rejects_placeholder_and_incomplete_result_mapping():
    from app_framework_2.builder2_utils import attach_builder2_request_sources, validate_auth_operation_contract
    from app_framework_2.interaction_inputs import attach_authentication_roles

    fields = [
        {"screenId": "renamed-layout", "rulesByMode": {"all": {
            "countryCode": "+234", "requiredForStepAdvance": True}}},
        {"screenId": "another-layout", "elementId": "masked-field",
         "rulesByMode": {"all": {"autoVerifyAfterDigits": 4}}},
    ]
    actions = [
        {"id": "unrelated-event-name", "screen": "renamed-layout", "execution": "host_callback",
         "response": "確認に成功したらSMS Code画面に進み、すぐに送信します。",
         "triggerElementIds": ["go"], "targets": [{"type": "page", "screen": "another-layout"}]},
        {"id": "load-action", "screen": "another-layout", "execution": "host_callback",
         "affectedElementIds": ["repeat"], "targets": [{"type": "page", "screen": "another-layout"}]},
        {"id": "verification-action", "screen": "another-layout", "execution": "host_callback",
         "triggerElementIds": ["masked-field"], "targets": [{"type": "page", "screen": "success"}]},
        {"id": "back-action", "screen": "another-layout", "execution": "host_callback",
         "triggerElementIds": ["back"], "targets": [{"type": "page", "screen": "renamed-layout"}]},
    ]
    attach_authentication_roles(actions, fields)
    assert [action.get("authenticationRole") for action in actions] == [
        "registrationCheck", "otpDelivery", "otpVerification", None,
    ]
    assert actions[1]["entryDelivery"] and "entryDelivery" not in actions[0]
    registry = attach_builder2_request_sources(
        {"pages": [{"pageId": "page-identity", "aliases": ["renamed-layout"]}]},
        [{"name": "renamed-layout"}],
        {"actions": actions},
    )
    page, = registry["pages"]
    identity, = page["requiredApiEvents"]
    assert page["businessEvents"][identity]["awaitedRegistrationCheck"]
    event = {
        "trigger": {"method": "submitDraft", "operationMember": "confirmation"},
        "success": {"actions": [{"method": "accept", "arguments": [
            {"source": "response", "type": "Boolean", "field": "registerFlag"},
        ]}]},
        "failure": {"actions": [{"method": "reject"}]},
    }
    vm = """
class Entry {
    var confirmation: (suspend () -> Boolean)? = null
    fun submitDraft() {
        scope.launch {
            try {
                accept((confirmation ?: throw AdapterNotConfiguredException()).invoke())
            } catch (error: Exception) {
                reject(error.message.orEmpty())
            }
        }
    }
}
"""
    validate_auth_operation_contract(vm, event, True)
    override = vm.replace("var confirmation", "override var confirmation").replace(
        "(confirmation ?: throw AdapterNotConfiguredException()).invoke()",
        "confirmation?.invoke() ?: throw AdapterNotConfiguredException()",
    )
    validate_auth_operation_contract(override, event, True)
    with pytest.raises(ValueError, match="without a prototype branch"):
        validate_auth_operation_contract(override.replace("?: throw AdapterNotConfiguredException()", "?: false"), event, True)
    with pytest.raises(ValueError, match="without a prototype branch"):
        validate_auth_operation_contract(vm.replace("scope.launch {", "if (!prototypeBusinessOld()) return\n        scope.launch {"), event, True)
    event["success"]["actions"][0]["arguments"][0]["field"] = None
    with pytest.raises(ValueError, match="registerFlag"):
        validate_auth_operation_contract(vm, event, True)


def test_operation_properties_are_generated_from_type_and_keep_custom_setter():
    from app_framework_2.kotlin_source import await_evidence
    from app_framework_2.operation_members import materialize_operation_members

    port = '''
package sample.contract
interface DeliveryPort {
    var send: (suspend () -> Unit)?
}
'''
    def operation(name, result):
        return {'trigger': {'operationMember': name}, 'success': {'actions': [
            {'arguments': [{'source': 'completed' if result == 'Unit' else 'response', 'type': result}]},
        ]}}

    source = '''
package sample.model
import sample.contract.DeliveryPort
class EntryModel : DeliveryPort {
    private var stored: (suspend () -> Map<String, String>)? = null
    private var rows: (suspend () -> Map<String, String>)?
        get() = stored
        private set(value) { stored = value; scheduleIfReady() }
    var busy = false
        private set

    suspend fun start() { (send ?: throw AdapterNotConfiguredException()).invoke() }
    suspend fun reload() { (rows ?: throw AdapterNotConfiguredException()).invoke() }
}
'''
    events = [operation('send', 'Unit'), operation('rows', 'Map<String, String>')]
    generated = materialize_operation_members(source, 'EntryModel', events, [port])
    assert 'override var send: (suspend () -> Unit)?' in generated
    assert 'set(value) { stored = value; scheduleIfReady() }' in generated
    assert 'var busy = false\n        private set' in generated
    assert await_evidence(generated, 'start', 'send', 'Unit')[0]
    assert await_evidence(generated, 'reload', 'rows', 'Map<String, String>')[0]
    assert materialize_operation_members(generated, 'EntryModel', events, [port]) == generated


def test_operation_property_exposes_delegated_slot_and_derives_plain_slot_type():
    from app_framework_2.kotlin_source import await_evidence
    from app_framework_2.operation_members import materialize_operation_members

    source = '''
class EntryModel {
    var send: (suspend () -> Unit)? by mutableStateOf(null)
        private set
    private var verify: Any? = null

    suspend fun sendCode() { (send ?: throw AdapterNotConfiguredException()).invoke() }
    suspend fun verifyCode() { (verify ?: throw AdapterNotConfiguredException()).invoke() }
}
'''
    def event(name, result):
        return {'trigger': {'operationMember': name}, 'success': {'actions': [
            {'arguments': [{'source': 'completed' if result == 'Unit' else 'response', 'type': result}]},
        ]}}
    generated = materialize_operation_members(source, 'EntryModel', [event('send', 'Unit'), event('verify', 'Boolean')])
    assert 'by mutableStateOf(null)' in generated
    assert 'private set' not in generated
    assert 'var verify: (suspend () -> Boolean)? = null' in generated
    assert await_evidence(generated, 'sendCode', 'send', 'Unit')[0]
    assert await_evidence(generated, 'verifyCode', 'verify', 'Boolean')[0]


def test_operation_slot_diagnostic_distinguishes_private_setter_from_missing_await():
    from app_framework_2 import kotlin_source as framework
    from app_modules_integration_2 import kotlin_source as integration

    source = '''
class EntryModel {
    private var adapter by mutableStateOf<(suspend () -> Unit)?>(null)
    var action: (suspend () -> Unit)?
        get() = adapter
        set(value) { adapter = value }

    suspend fun start() {
        (action ?: throw AdapterNotConfiguredException()).invoke()
    }
}
'''
    for checker in (framework, integration):
        checker.require_writable_operation_member(source, 'start', 'action', 'Unit')
        assert checker.await_evidence(source, 'start', 'action', 'Unit')[0]
        private_setter = source.replace('set(value)', 'private set(value)')
        with pytest.raises(ValueError, match='externally writable var'):
            checker.require_writable_operation_member(private_setter, 'start', 'action', 'Unit')
        without_call = source.replace('(action ?: throw AdapterNotConfiguredException()).invoke()', 'showLoading()')
        checker.require_writable_operation_member(without_call, 'start', 'action', 'Unit')
        assert not checker.await_evidence(without_call, 'start', 'action', 'Unit')[0]


def test_kyc_submit_contract_checks_meaning_of_completion_argument():
    from app_framework_2.kotlin_source import validate_kyc_submit_receivers as validate_framework
    from app_modules_integration_2.kotlin_source import validate_kyc_submit_receivers as validate_integration

    success = {'kind': 'call', 'method': 'acceptSavedDraft', 'effect': 'navigation',
               'arguments': [{'source': 'completed', 'type': 'Unit', 'field': None, 'nullable': False}]}
    failure = {'kind': 'call', 'method': 'keepEditing',
               'arguments': [{'source': 'errorMessage', 'type': 'String'}]}
    for validate in (validate_framework, validate_integration):
        event = {'success': {'actions': [success]}, 'failure': {'actions': [failure]}}
        assert validate(event) == ([success], [failure])
        with pytest.raises(ValueError, match='separate screen action'):
            validate({**event, 'success': {'actions': [success, {'kind': 'call', 'owner': 'screen'}]}})
        with pytest.raises(ValueError, match='completed Unit'):
            validate({**event, 'success': {'actions': [
                {**success, 'arguments': [{'source': 'completed', 'type': 'Unit', 'field': 'unexpected'}]},
            ]}})


def test_kyc_profile_lifecycle_accepts_real_awaited_operation():
    from app_framework_2.builder2_utils import PhaseValidationError, validate_builder2_ui_contract

    model = """package sample
class ProfileModel {
    var load: (suspend () -> Map<String, String>)? = null
    var data: Map<String, String> = emptyMap()
    var error: String = ""
    fun enter() {
        scope.launch {
            try { completed((load ?: throw AdapterNotConfiguredException()).invoke()) }
            catch (failure: Exception) { failed(failure.message.orEmpty()) }
        }
    }
    fun completed(snapshot: Map<String, String>) { data = snapshot }
    fun failed(message: String) { error = message }
}
"""
    screen = """package sample
@Composable
fun Form(model: ProfileModel) {
    val entry = model::enter
    LaunchedEffect(model) { entry() }
    FormFields(state = model)
}
@Composable
private fun FormFields(state: ProfileModel) {
    Text(state.data["name"].orEmpty())
}
"""
    base = "app/src/main/java/sample/"
    event = {"eventId": "load", "interactionId": "profile", "trigger": {
        "kind": "onLoad", "method": "enter", "operationMember": "load",
    }, "success": {"actions": [{"kind": "call", "method": "completed", "writes": ["data"],
                                "arguments": [{"source": "response", "type": "Map<String, String>"}]}]},
        "failure": {"actions": [{"kind": "call", "method": "failed", "writes": ["error"],
                                 "arguments": [{"source": "errorMessage", "type": "String"}]}]}}
    page = {"pageId": "profile-page", "name": "Form", "source": {
        "path": base + "Form.kt", "symbol": "Form", "modelType": "ProfileModel",
        "modelParameter": "model", "modelPath": base + "ProfileModel.kt",
    }, "events": [event]}
    files = [{"path": base + "ProfileModel.kt", "content": model},
             {"path": base + "Form.kt", "content": screen},
             {"path": "ui_binding_manifest.json", "content": json.dumps({
                 "kind": "ui_binding_manifest", "schemaVersion": 1, "pages": [page],
             })}]
    registry = {"pages": [{"pageId": "profile-page", "businessEvents": {
        "load": {"interactionId": "profile", "contentRole": "kyc_profile"},
    }}]}
    validate_builder2_ui_contract(files, registry)
    files[1]["content"] = screen.replace("FormFields(state = model)", 'Text("empty")')
    with pytest.raises(PhaseValidationError, match="UI result state is not referenced"):
        validate_builder2_ui_contract(files, registry)
    files[1]["content"] = screen
    files[0]["content"] = model.replace("completed((load ?: throw AdapterNotConfiguredException()).invoke())",
                                         "completed(emptyMap())")
    with pytest.raises(PhaseValidationError, match="must call its nullable suspend adapter"):
        validate_builder2_ui_contract(files, registry)


def test_source_contract_selects_typed_overload_and_traces_rendered_getter():
    from app_framework_2 import builder2_utils, ui_render_evidence as framework
    from app_modules_integration_2 import integration_contracts, ui_render_evidence as integration

    vm = """
class Entry {
    var loading by mutableStateOf(true)
    val canSubmit: Boolean
        get() = !loading
    fun complete(value: String) { loading = false }
    fun complete(value: HostResult) { show(value) }
}
"""
    source = {"path": "Entry.kt", "symbol": "EntryScreen", "modelType": "Entry", "modelParameter": "model"}
    for contracts, evidence in ((builder2_utils, framework), (integration_contracts, integration)):
        methods = contracts.builder2_kotlin_functions(vm)
        matches, declared = contracts.typed_receiver_overloads(methods, "complete", ["String"])
        assert len(declared) == 2
        target, = matches
        assert "loading = false" in contracts.builder2_reachable_model_methods(vm, "complete", receiver=target)
        assert not contracts.typed_receiver_overloads(methods, "complete", ["Boolean"])[0]
        screen = "fun EntryScreen(model: Entry) { %s }"
        for body, expected in [
            ("Button(enabled = model.canSubmit)", evidence.VERIFIED),
            ("val unused = model.canSubmit; Button(enabled = false)", evidence.DISCONNECTED),
        ]:
            result = evidence.compose_result_evidence({"Entry.kt": screen % body}, source, vm, ["loading"])
            assert result["status"] == expected, result


def test_typed_receiver_resolves_nested_types_in_its_declaring_model():
    from app_framework_2 import builder2_utils
    from app_modules_integration_2 import integration_contracts

    vm = """
package test.ui
import test.sdk.Response as NetworkResponse

class Entry(private val state: State) : ViewModel() {
    data class Presentation(val value: String)
    fun complete(value: List<Presentation?>) { display(value) }
    fun complete(value: NetworkResponse) { display(value) }
}

class Unrelated {
    data class Presentation(val value: String)
    fun complete(value: List<Presentation?>) { display(value) }
}
"""
    for contracts in (builder2_utils, integration_contracts):
        methods = contracts.builder2_kotlin_functions(vm)
        for type_name in ("List<Entry.Presentation?>", "List<test.ui.Entry.Presentation?>"):
            matches, _ = contracts.typed_receiver_overloads(methods, "complete", [type_name], vm, "Entry")
            target, = matches
            assert target["parameters"] == ["value: List<Presentation?>"]
        matches, _ = contracts.typed_receiver_overloads(methods, "complete", ["test.sdk.Response"], vm, "Entry")
        assert len(matches) == 1
        matches, _ = contracts.typed_receiver_overloads(methods, "complete", ["List<Unrelated.Presentation?>"], vm, "Entry")
        assert matches == []


def test_source_contract_uses_the_model_type_for_nullable_otp_scene():
    from app_framework_2.kotlin_source import otp_scene_source_type

    spec = {'kind': 'member', 'member': 'scene', 'type': 'String'}
    source = 'class Model {\nvar scene: String? by mutableStateOf<String?>(null)\n}'
    assert otp_scene_source_type(source, 'Model', spec) == 'String?'
    with pytest.raises(ValueError, match='type differs'):
        otp_scene_source_type(source.replace('String?', 'Int?'), 'Model', spec)


def test_source_contract_follows_actual_model_writes_through_backing_state():
    from app_framework_2.kotlin_source import functions, model_receiver_writes

    source = '''
class Model {
    private var backing by mutableStateOf(false)
    val exposed: Boolean get() { return this.backing }
    private val backingFlow = MutableStateFlow(false)
    val exposedFlow = backingFlow.asStateFlow()
    var unrelated = false
    fun receive(value: Boolean) {
        applyResult(value)
        var unrelated = false
        unrelated = value
    }
    private fun applyResult(value: Boolean) {
        this.backing = value
        backingFlow.value = value
    }
}
'''
    receiver, = (fn for fn in functions(source) if fn['name'] == 'receive')
    assert model_receiver_writes(source, 'receive', receiver) == {
        'backing', 'exposed', 'backingFlow', 'exposedFlow',
    }


def test_kotlin_contract_parser_reads_unicode_spans_and_guarded_local_calls():
    from app_framework_2 import kotlin_source
    from app_modules_integration_2 import kotlin_source as integration_source
    from pathlib import Path

    assert Path(kotlin_source.__file__).read_bytes() == Path(integration_source.__file__).read_bytes()
    source = """
class Entry {
    var verification: (suspend () -> Boolean)? = null
    fun start() {
        val adapter = this.verification ?: throw AdapterNotConfiguredException()
        adapter()
        complete("已完成")
    }
    fun render() {
        val title = "确认"
        // model::start
        Button(onClick = (model)::start)
    }
}
"""
    start, render = kotlin_source.functions(source)
    body = source[render["open"] + 1:render["end"]]
    (first, last), = kotlin_source.callback_references(body, "model", "start")
    assert body[first:last] == "(model)::start"
    assert kotlin_source.await_evidence(source, start["name"], "verification", "Boolean") == (
        True, {"AdapterNotConfiguredException", "adapter", "complete"},
    )
    wrong_scope = source.replace("fun start() {", "fun start() {\n        run {").replace(
        "        adapter()", "        }\n        adapter()",
    )
    assert not kotlin_source.await_evidence(wrong_scope, "start", "verification", "Boolean")[0]

    captured = source.replace("        adapter()", """        scope.launch {
            val completed = adapter.invoke()
            complete(completed)
        }""")
    assert kotlin_source.await_evidence(captured, "start", "verification", "Boolean")[0]
    shadowed = captured.replace("scope.launch {", "scope.launch { adapter ->")
    assert not kotlin_source.await_evidence(shadowed, "start", "verification", "Boolean")[0]
