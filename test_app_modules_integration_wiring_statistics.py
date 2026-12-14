import io
import json
from zipfile import ZipFile

import pytest

from app_modules_integration_1.common_utils import validate_app_framework_input as validate_framework_1
from app_modules_integration_2 import app_binding_code_generator as generator
from app_modules_integration_2.app_binding_assistant import merge_framework2_requirements, run as analyze_bindings
from app_modules_integration_2.common_utils import validate_app_framework_input as validate_framework_2
from app_modules_integration_2.integration_contracts import (
    build_integration_wiring_statistics,
    apply_contract_bindings,
    audit_contract_bindings,
    load_prototype_wiring,
    mark_framework2_placeholders,
    permission_notice_continuation_ids,
    prepare_framework2_bindings,
    startup_interaction_id,
    wire_prototype_validations,
    resolve_shared_business_bindings,
)


def test_publish_archives_sources_and_reports_under_appid(tmp_path, monkeypatch):
    from app_modules_integration_2 import git_utils

    output = tmp_path / "demo"
    included = {"project/app/src/main/Main.kt", "project/gradle/wrapper/gradle-wrapper.jar",
                "project/app/libs/sdk.aar", "app_artifact_manifest.json", "integration_wiring_statistics.json"}
    excluded = {"project/app/build/classes/Main.class", "project/.gradle/cache", "project/.kotlin/cache",
                "project/app-debug.apk", "project/local.properties", "project/.dart_tool/state"}
    for name in included | excluded:
        path = output / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(b"sample")

    def mock_upload(**kwargs):
        assert kwargs["repo_file_path"] == "demo/demo_1.0.0_app_v1_api_v1_v1.zip"
        with ZipFile(io.BytesIO(kwargs["file"])) as archive:
            assert set(archive.namelist()) == {"demo/" + name for name in included}
        return True, None, None

    monkeypatch.setattr(git_utils, "upload_file_to_gitlab", mock_upload)
    result = generator.upload_integration_to_gitlab(output, "demo", "1.0.0", "1", "1", "1")
    assert result["success"]
    assert all((output / name).exists() for name in excluded)


@pytest.mark.parametrize("framework_2_manifest", [
    {"interactionNavigation": {"pages": ["form"]}},
    {"screens": [{"inputType": "interaction_document"}]},
    {"screens": [{"inputType": "html", "designItemId": "form"}]},
    {"prototypeWiringManifest": "prototype_wiring_manifest.json"},
])
def test_integration_packages_accept_only_their_framework(framework_2_manifest):
    framework_1_manifest = {"screens": [{"name": "form"}]}
    validate_framework_1(framework_1_manifest)
    validate_framework_2(framework_2_manifest)
    with pytest.raises(ValueError, match="requires an app_framework_2"):
        validate_framework_2(framework_1_manifest)
    with pytest.raises(ValueError, match="requires an app_framework_1"):
        validate_framework_1(framework_2_manifest)


def test_wiring_statistics_keep_pending_cases_and_count_verified_validations(tmp_path):
    source = tmp_path / "Form.kt"
    source.write_text("// @builder2-wiring submit validation prototypeValidatePhone\n"
                      "fun prototypeValidatePhone(phone: String): Boolean { return true }")
    point = {"interactionId": "submit", "kind": "validation",
             "source": {"path": source.name, "symbol": "prototypeValidatePhone"}}
    rules = [{"interactionId": "submit", "symbol": "prototypeValidatePhone", "parameter": "phone",
              "minLength": 11, "maxLength": 11, "asciiDigitsOnly": True}]
    artifact = {"schemaVersion": 1, "kind": "prototype_wiring_manifest", "points": [point]}
    (tmp_path / "prototype_wiring_manifest.json").write_text(json.dumps(artifact))
    points, issues = load_prototype_wiring(tmp_path, {})

    wired, rule_issues, files = wire_prototype_validations(tmp_path, points, rules)
    assert not issues and not rule_issues and files == {str(source)}
    assert "phone.length >= 11 && phone.length <= 11 && phone.all" in source.read_text()
    assert wire_prototype_validations(tmp_path, points, rules, apply=False)[0] == wired

    plan = {"validation": {"errors": [{"bindingId": "missing", "reason": "mapping unspecified"}]}}
    report = build_integration_wiring_statistics(
        tmp_path, plan, [{"id": "missing", "screen": "form"}], points, [],
        {"pendingConfirmation": [{"interactionId": "review", "detail": "未确认拒绝分支"}]}, wired,
    )
    assert report["status"] == "review_required"
    assert report["totals"] == {"total": 3, "wired": 1, "review": 2}
    assert report["items"][0]["reason"] == "mapping unspecified"


def test_startup_guard_preserves_local_navigation_and_limits_optional_check(tmp_path):
    source = tmp_path / "Splash.kt"
    source.write_text("""
fun onStartup() {
    if (!prototypeBusinessStartup()) {
        showUnavailable()
        return
    }
    val check = hostCheck
    if (check == null) {
        continueStartup()
        return
    }
    viewModelScope.launch {
        try {
            onStartupResult(check(startupTrigger))
        } finally {
            clearLoading()
        }
    }
}
private fun continueStartup() { finishStartup(localLanding) }
// @builder2-wiring startup business prototypeBusinessStartup
private fun prototypeBusinessStartup(): Boolean { return false }
""")
    actions = [{"id": "startup", "screen": "entry", "eventType": "launch",
                "targets": [{"type": "page", "screen": "next"}]}]
    assert startup_interaction_id({"start_screen": "entry", "actions": actions}) == "startup"
    assert startup_interaction_id({"start_screen": "entry", "actions": actions,
                                   "entryActionId": "unmatched"}) is None
    assert startup_interaction_id({"start_screen": "entry", "actions": actions + [
        dict(actions[0], id="other")]}) is None
    points = [{"interactionId": "startup", "kind": "business", "guardedContinuation": True,
               "source": {"path": source.name, "symbol": "prototypeBusinessStartup"}}]
    args = (tmp_path, "kotlin", "demo.app", points, actions, [])
    options = {"guarded_wiring": True, "startup_id": "startup"}
    entries, _, changed = mark_framework2_placeholders(*args, **options)
    assert entries == {("startup", source.name, "prototypeBusinessStartup"): "startup_fallback"}
    assert changed == {str(source)}
    code = source.read_text()
    assert "return true" in code
    assert "withTimeoutOrNull(2000L) { check(startupTrigger) }" in code
    assert "if (checkedStartup == null) continueStartup() else onStartupResult(checkedStartup)" in code
    assert mark_framework2_placeholders(*args, apply=False, **options) == (entries, {}, set())
    assert mark_framework2_placeholders(*args, **options) == (entries, {}, set())


def test_notice_permission_guard_keeps_local_continuation_across_integration(tmp_path):
    source = tmp_path / "Screen.kt"
    source.write_text("""
fun submit() {
    if (!prototypeRequestPermissionGeneric()) {
        showUnavailable()
        return
    }
    continueLocally()
}
// @integration2-pending accept permission prototypeRequestPermissionGeneric
// @builder2-wiring accept permission prototypeRequestPermissionGeneric
private fun prototypeRequestPermissionGeneric(): Boolean { return false }
""")
    actions = [
        {"id": "load", "screen": "entry", "contentRole": "permission_notice"},
        {"id": "accept", "screen": "entry", "execution": "host_callback", "actionKind": "navigate",
         "targets": [{"type": "page", "screen": "form"}], "requiresBusinessWiring": True},
    ]
    contract = {"pages": [{"events": [{"interactionId": "accept", "trigger": {"kind": "callback"},
                "success": {"actions": [{"arguments": [{"source": "permissionDecision"}]}]}}]}]}
    ids = permission_notice_continuation_ids(actions, contract)
    assert ids == {"accept"}
    assert not permission_notice_continuation_ids(actions[1:], contract)
    configured = dict(actions[1], platformPermission="android.permission.READ_SMS")
    assert not permission_notice_continuation_ids([actions[0], configured], contract)
    point = {"interactionId": "accept", "kind": "permission", "guardedContinuation": True,
             "source": {"path": source.name, "symbol": "prototypeRequestPermissionGeneric"}}
    args = (tmp_path, "kotlin", "sample", [point], actions, [])
    options = {"guarded_wiring": True, "permission_notice_continuations": ids}
    evidence, _, changed = mark_framework2_placeholders(*args, **options)
    assert changed == {str(source)}
    assert "return true" in source.read_text() and "@integration2-pending" not in source.read_text()
    assert mark_framework2_placeholders(*args, apply=False, **options) == (evidence, {}, set())
    report = build_integration_wiring_statistics(
        tmp_path, {"unresolvedEvents": [{"interactionId": "accept"}]}, [], [point], [],
        {"actions": actions}, placeholders=evidence,
    )
    entry, = report["items"]
    assert entry["status"] == "wired" and entry["implementation"] == "local_permission_continuation"


@pytest.mark.parametrize("structured", [True, False])
def test_unknown_mapping_still_publishes_integration_report(tmp_path, monkeypatch, structured):
    app = tmp_path / "app"
    project = app / "project"
    project.mkdir(parents=True)
    screens = app / "screens_manifest.json"
    api = tmp_path / "api_manifest.json"
    bindings = tmp_path / "app_api_bindings.json"
    screens.write_text(json.dumps({
        "appid": "example", "localConfig": {"countryDialCode": "254"},
        "namespace": "sample.app", "platform": "compose",
        "architecture": "MVVM", "language": "kotlin", "screens": [{"name": "form", "bindingHints": "confirmed"}],
        "interactionNavigation": {"pages": ["form"], "actions": [{"id": "submit", "screen": "form"}]},
    }))
    api.write_text(json.dumps({"language": "kotlin", "apis": [], "packageName": "sample.app.api"}))
    binding = {"id": "form.submit", "screen": "form", "steps": [{"originUri": "/missing"}]}
    if structured:
        binding["interactionId"] = "submit"
    bindings.write_text(json.dumps({"bindings": [binding]}))
    (app / "ui_binding_manifest.json").write_text(json.dumps({
        "schemaVersion": 1, "kind": "ui_binding_manifest", "pages": [],
        "requiredEvents": [{"pageId": "form", "eventId": "missing-wiring"}],
    }))
    upload = []
    monkeypatch.setattr(generator, "upload_integration_to_gitlab", lambda **kwargs: upload.append(kwargs) or {"status": "passed"})
    result = generator.generate_binding_code(str(screens), str(api), str(bindings), str(app),
                                             integration_output_dir=str(tmp_path / "out"), verify_build=False)
    assert upload
    assert result["integrationWiringStatistics"]["status"] == "review_required"
    report = json.loads((upload[0]["integration_output"] / "integration_wiring_statistics.json").read_text())
    assert report["items"][0]["bindingId"] == "form.submit"
    assert report["items"][0]["reason"] == (
        "Structured interaction has no unique typed UI event" if structured
        else "No explicit interactionId for this binding"
    )
    assert any(item["reason"] == "Required API event has no effective binding" for item in report["items"])


def test_binding_analysis_uses_structured_rules_without_default_requirements(tmp_path):
    app = tmp_path / "apps" / "demo"
    sdk = tmp_path / "sdks" / "demo"
    app.mkdir(parents=True)
    sdk.mkdir(parents=True)
    (app / "screens_manifest.json").write_text(json.dumps({
        "appid": "demo", "localConfig": {"countryDialCode": "254"}, "platform": "compose",
        "screens": [{"name": "renamed_splash", "inputType": "html", "designItemId": "entry"}],
        "interactionNavigation": {"start_screen": "renamed_splash", "entryActionId": "startup", "actions": [
            {"id": "startup", "screen": "renamed_splash", "actionKey": " unrelated product label ",
             "response": "启动时检查更新，有新版本则显示更新弹窗。",
             "targets": [{"type": "page", "screen": "next"}, {"type": "component", "screen": "notice"}]},
            {"id": "unrelated", "screen": "renamed_splash", "actionKey": "app.version.check"},
        ]},
        "uiBindingContract": {"pages": [{"pageId": "entry", "events": [
            {"eventId": "entry-load", "interactionId": "startup", "trigger": {"kind": "onLoad"}},
        ]}]},
    }))
    (app / "html.json").write_text("unused legacy hints metadata")
    (sdk / "api_manifest.json").write_text(json.dumps({"apis": [{"originUri": "/util/getVersion"}]}))
    args = {"appid": "demo", "app_input": str(app.parent), "api_input": str(sdk.parent),
            "output": str(tmp_path / "out")}
    result = analyze_bindings(**args)
    assert not result["unresolvedEvents"]
    binding, = result["bindings"]
    assert (binding["interactionId"], binding["eventId"], binding["selectedApi"]) == (
        "startup", "entry-load", "/util/getVersion",
    )
    rules = tmp_path / "rules.json"
    rules.write_text(json.dumps({"bindings": [
        {"interactionId": "startup", "id": "explicit", "selectedApi": "/custom/version"},
    ]}))
    assert [binding["id"] for binding in analyze_bindings(**args, requirements=str(rules))["bindings"]] == ["explicit"]
    markdown = tmp_path / "rules.md"
    markdown.touch()
    with pytest.raises(ValueError, match="structured JSON"):
        analyze_bindings(**args, requirements=str(markdown))


@pytest.mark.parametrize("read_during_render", [False, True])
def test_local_dependent_choices_flow_from_field_source_through_integration(tmp_path, monkeypatch, read_during_render):
    from app_framework_2.interaction_inputs import read_dependent_option_catalogs
    from app_modules_integration_2.integration_contracts import wire_dependent_option_catalogs

    data_source = "inputs/app-specific-catalog.json"
    fields = [
        {"screenId": "new-layout", "field": "area", "elementId": "a", "dataSource": data_source,
         "optionsSource": "areas[].{id, name}"},
        {"screenId": "new-layout", "field": "town", "elementId": "b", "dataSource": data_source,
         "optionsSource": "areas[matching confirmed parent].towns[].{id,name}"},
    ]
    source = tmp_path / data_source
    source.parent.mkdir()
    with pytest.raises(ValueError, match="Interaction source missing"):
        read_dependent_option_catalogs({"fields": fields}, tmp_path)
    source.write_text(json.dumps({"areas": [{"id": "007", "name": "District", "towns": [
        {"id": 90, "name": "choices for $10"}, {"id": 91, "name": "choices for $10"},
    ]}]}))
    catalogs = read_dependent_option_catalogs({"fields": fields}, tmp_path)
    assert catalogs == [{
        "screenId": "new-layout", "field": "town", "elementId": "b", "parentField": "area",
        "dataSource": data_source, "options": [{"id": "007", "name": "District", "children": [
            {"id": "90", "name": "choices for $10"}, {"id": "91", "name": "choices for $10"},
        ]}],
    }]
    missing_catalog = read_dependent_option_catalogs(
        {"fields": [fields[0], dict(fields[1], dataSource=None)]}, tmp_path)
    assert missing_catalog[0]["dataSource"] is None
    assert not missing_catalog[0]["options"]

    app = tmp_path / "app"
    project = app / "project"
    relative = "app/src/main/java/sample/Entry.kt"
    path = project / relative
    path.parent.mkdir(parents=True)
    path.write_text("""
package sample
data class Choice(val id: String, val label: String)
interface ChoiceCatalog {
    var arbitraryCatalog: Map<Choice, List<Choice>>?
}
class EntryModel : ViewModel(), ChoiceCatalog {
    override var arbitraryCatalog: Map<Choice, List<Choice>>? by mutableStateOf(null)
    val byParent get() = arbitraryCatalog.orEmpty()
    fun reveal() {
        show(byParent)
    }
}
@Composable
fun Entry(model: EntryModel) {
    val chosen = model::reveal
}
""")
    if read_during_render:
        code = path.read_text().replace("    fun reveal() {\n        show(byParent)\n    }", """    var pickerOpen = false
    fun reveal() {
        pickerOpen = true
    }
    fun optionsForPicker(): List<Choice> = byParent.values.flatten()""")
        path.write_text(code.replace("    val chosen = model::reveal",
                                     "    val chosen = model::reveal\n    if (model.pickerOpen) Picker(model.optionsForPicker())"))
    nav = {"actions": [{"id": "arbitrary-click", "screen": "new-layout", "execution": "local",
                        "triggerElementIds": ["b"], "affectedElementIds": ["b"]}]}
    screens = {"appid": "demo-kenya", "namespace": "sample", "platform": "compose",
               "architecture": "MVVM", "language": "kotlin", "screens": [], "interactionNavigation": nav,
               "dependentOptionCatalogs": catalogs}
    manifest = app / "screens_manifest.json"
    manifest.write_text(json.dumps(screens))
    contract = {"schemaVersion": 1, "kind": "ui_binding_manifest", "pages": [{
        "pageId": "entry", "name": "New names", "aliases": ["new-layout"],
        "source": {"path": relative, "symbol": "Entry", "modelParameter": "model",
                   "modelType": "EntryModel", "modelPath": relative},
        "events": [{"eventId": "unrelated-event-name", "interactionId": "arbitrary-click",
                    "trigger": {"kind": "callback", "method": "reveal"},
                    "dependentOptions": {"field": "town", "catalogMember": "arbitraryCatalog", "optionType": "sample.Choice"}}],
    }]}
    (app / "ui_binding_manifest.json").write_text(json.dumps(contract))
    if read_during_render:
        from app_framework_2.builder2_utils import validate_page_source
        from app_framework_2.local_option_catalogs import wire_dependent_option_catalogs as wire_framework_catalogs

        upstream, _ = wire_framework_catalogs(project, screens, contract, validate_page_source=validate_page_source)
        assert upstream[0]["status"] == "wired"
        assert wire_dependent_option_catalogs(project, screens, contract, apply=False) == (upstream, set())
    monkeypatch.setattr(generator, "upload_integration_to_gitlab", lambda **kwargs: {"status": "skipped"})
    report = generator.generate_binding_code(str(manifest), None, None, str(app), str(tmp_path / "out"),
                                             verify_build=False)
    record, = report["localOptionWiring"]
    integrated = tmp_path / "out/demo-kenya/project"
    assert record["status"] == "wired" and record["optionCount"] == 2
    assert 'model.arbitraryCatalog = dependentOptions_' in (integrated / relative).read_text()
    assert 'Choice("90", "choices for \\$10")' in (integrated / record["source"]).read_text()
    assert wire_dependent_option_catalogs(integrated, screens, contract) == ([record], set())
    absent, changes = wire_dependent_option_catalogs(project, dict(screens, dependentOptionCatalogs=missing_catalog), contract)
    assert absent[0]["status"] == "review" and "no declared option data source" in absent[0]["reason"]
    assert not changes


def test_request_source_reads_delegated_property_with_private_setter():
    from app_modules_integration_2.kotlin_source import model_property_type

    source = """
package sample
class EntryModel : InputContract {
    override var text: String by mutableStateOf("")
        private set
    private val hidden: String = ""
}
"""
    model_property_type(source, 'EntryModel', 'text', 'String', require_type=True)
    with pytest.raises(ValueError, match='type differs'):
        model_property_type(source, 'EntryModel', 'text', 'Int')
    with pytest.raises(ValueError, match='readable getter'):
        model_property_type(source, 'EntryModel', 'hidden', 'String')


def test_integration_resolves_country_before_binding_analysis_and_project_copy(tmp_path, monkeypatch):
    appid = "brand-with-hyphens-congo-kinshasa"
    app = tmp_path / "apps" / appid
    sdk = tmp_path / "sdks" / appid
    (app / "project").mkdir(parents=True)
    sdk.mkdir(parents=True)
    screens = app / "screens_manifest.json"
    manifest = {
        "appid": appid, "namespace": "sample.app", "platform": "compose",
        "architecture": "MVVM", "language": "kotlin", "screens": [],
        "interactionNavigation": {"actions": [{
            "id": "next", "screen": "entry", "execution": "host_callback", "eventType": "tap",
            "authenticationRole": "registrationCheck",
            "response": "Confirm the phone number and continue to OTP.",
            "targets": [{"screen": "other", "type": "page"}],
        }]},
        "uiBindingContract": {"pages": [{"pageId": "entry", "events": [{
            "interactionId": "next", "eventId": "go", "trigger": {"kind": "callback"},
            "sources": {"state.value": {"kind": "member", "member": "value", "type": "String"}},
        }]}]},
    }
    screens.write_text(json.dumps(manifest))
    (sdk / "api_manifest.json").write_text(json.dumps({"apis": [{"originUri": "/security/checkMobileRegister"}]}))
    args = {"appid": appid, "app_input": str(app.parent), "api_input": str(sdk.parent), "output": str(tmp_path / "analysis")}
    result = analyze_bindings(**args)
    assert not result["unresolvedEvents"]
    assert [binding["selectedApi"] for binding in result["bindings"]] == ["/security/checkMobileRegister"]

    monkeypatch.setattr(generator, "upload_integration_to_gitlab", lambda **kwargs: {"status": "skipped"})
    output = tmp_path / "integration"
    def generate():
        return generator.generate_binding_code(str(screens), None, None, str(app), str(output), verify_build=False)

    generate()
    published = output / appid / "screens_manifest.json"
    assert json.loads(published.read_text())["localConfig"]["countryDialCode"] == "243"
    assert "localConfig" not in json.loads(screens.read_text())

    screens.write_text(json.dumps(dict(manifest, appid="brand-unknown")))
    with pytest.raises(ValueError, match="no country suffix.*brand-unknown"):
        analyze_bindings(**args)
    with pytest.raises(ValueError, match="no country suffix.*brand-unknown"):
        generate()
    assert not (output / "brand-unknown").exists()
    assert published.exists()


@pytest.mark.parametrize("build_status", ["passed", "failed", "skipped"])
def test_sdk_dependency_metadata_moves_only_after_successful_build(tmp_path, monkeypatch, build_status):
    app = tmp_path / "app"
    module = app / "project/app"
    module.mkdir(parents=True)
    (module / "build.gradle.kts").write_text("dependencies {\n}\n")
    screens = app / "screens_manifest.json"
    screens.write_text(json.dumps({
        "appid": "demo", "localConfig": {"countryDialCode": "254"},
        "namespace": "sample.app", "platform": "compose",
        "architecture": "MVVM", "language": "kotlin", "screens": [],
        "interactionNavigation": {"pages": []},
    }))
    sdk = tmp_path / "sdk"
    source = sdk / "source/src/main/java/sample/app/api"
    source.mkdir(parents=True)
    (source / "SdkApiClient.kt").write_text("package sample.app.api\nclass SdkApiClient\n")
    api = sdk / "api_manifest.json"
    dependencies = [{"coordinate": "com.squareup.okhttp3:okhttp:4.12.0", "configuration": "implementation"}]
    api.write_text(json.dumps({"language": "kotlin", "packageName": "sample.app.api",
                               "apis": [], "dependencies": dependencies}))
    filename = "api_sdk_dependencies.json"
    verified = []
    archived = []

    def verify_build(project_dir, **kwargs):
        assert json.loads((project_dir / filename).read_text()) == dependencies
        assert not (project_dir.parent / filename).exists()
        verified.append(True)
        return {"status": build_status}

    def upload(integration_output, **kwargs):
        with ZipFile(io.BytesIO(generator.zip_dir_to_bytes(integration_output))) as archive:
            suffix = filename if build_status == "passed" else "project/" + filename
            path = integration_output.name + "/" + suffix
            assert json.loads(archive.read(path)) == dependencies
            archived.append(path)
        return {"status": "passed"}

    monkeypatch.setattr(generator, "verify_and_fix_build", verify_build)
    monkeypatch.setattr(generator, "upload_integration_to_gitlab", upload)
    output = tmp_path / "integration"
    result = generator.generate_binding_code(str(screens), str(api), None, str(app), str(output),
                                             verify_build=build_status != "skipped")
    assert bool(verified) == (build_status != "skipped")
    assert archived
    root = output / "demo"
    assert (root / filename).exists() == (build_status == "passed")
    assert (root / "project" / filename).exists() == (build_status != "passed")
    assert (str(root / filename) in result["generatedFiles"]) == (build_status == "passed")
    assert not (app / "project" / filename).exists()


def test_explicit_framework2_binding_uses_typed_event_without_legacy_hints(tmp_path):
    relative = "app/src/main/java/demo/FormScreen.kt"
    source = tmp_path / relative
    source.parent.mkdir(parents=True)
    source.write_text("""
package demo
class FormViewModel : ViewModel() {
    var status: String = ""
    fun submit() { status = "pending" }
    fun receiveSuccess() { status = "done" }
    fun receiveFailure(message: String) { status = message }
}
@Composable
fun FormScreen(model: FormViewModel) {
    Button(onClick = model::submit) { Text(model.status) }
}
""")
    event = {"eventId": "submit-event", "trigger": {"kind": "callback", "method": "submit"},
             "sources": {},
             "success": {"actions": [{"kind": "call", "method": "receiveSuccess", "writes": ["status"]}]},
             "failure": {"actions": [{"kind": "call", "method": "receiveFailure", "writes": ["status"],
                                     "arguments": [{"source": "errorMessage", "type": "String"}]}]}}
    published = {"pages": [{"pageId": "form-uuid", "name": "form", "events": [],
                            "source": {"path": relative, "symbol": "FormScreen", "modelParameter": "model",
                                       "modelType": "FormViewModel", "modelPath": relative}}]}
    screens = {"screens": [{"name": "form"}],
               "interactionNavigation": {"actions": [{"id": "submit", "screen": "form"}]}}
    rules = tmp_path / "requirements.json"
    rules.write_text(json.dumps({"bindings": [{"interactionId": "submit", "pageId": "form-uuid",
                                             "uiEvent": event, "steps": [{"originUri": "/submit"}]}]}))
    draft = merge_framework2_requirements({"bindings": []}, screens, rules)
    contract, bindings = prepare_framework2_bindings(screens, published, draft["bindings"])
    assert bindings[0]["eventId"] == "submit-event"
    assert not published["pages"][0]["events"]
    sdk = {"apis": [{"id": "Submit", "originUri": "/submit", "requestFields": []}]}
    assert not generator.validate_binding_manifest(bindings, sdk)["errors"]
    result = apply_contract_bindings(tmp_path, "demo", contract, bindings, sdk)
    assert result[0]["status"] == "wired", result
    audit = audit_contract_bindings(tmp_path, contract, bindings, sdk)
    assert audit[0]["status"] == "wired", audit


def test_no_external_modules_still_preserves_and_marks_empty_wiring(tmp_path, monkeypatch):
    app = tmp_path / "app"
    relative = "app/src/main/java/demo/Form.kt"
    path = app / "project" / relative
    path.parent.mkdir(parents=True)
    path.write_text("""
package demo
fun next() { prototypeBusinessNext() }
// @builder2-wiring next business prototypeBusinessNext
private fun prototypeBusinessNext() {}
""")
    manifest = app / "screens_manifest.json"
    manifest.write_text(json.dumps({
        "appid": "demo", "localConfig": {"countryDialCode": "254"},
        "namespace": "demo", "platform": "compose", "architecture": "MVVM",
        "language": "kotlin", "screens": [],
        "interactionNavigation": {"actions": [{"id": "next", "screen": "form"},
                                              {"id": "later", "screen": "form",
                                               "definitionStatus": "needs_business_definition"}]},
    }))
    (app / "prototype_wiring_manifest.json").write_text(json.dumps({
        "schemaVersion": 1, "kind": "prototype_wiring_manifest",
        "points": [{"interactionId": "next", "kind": "business",
                    "source": {"path": relative, "symbol": "prototypeBusinessNext"}}],
    }))
    monkeypatch.setattr(generator, "upload_integration_to_gitlab", lambda **kwargs: {"status": "skipped"})
    output = tmp_path / "out"
    result = generator.generate_binding_code(str(manifest), None, None, str(app), str(output), verify_build=False)
    base = output / "demo"
    assert result["selectedModules"] == []
    assert "@integration2-pending" not in path.read_text()
    assert "@integration2-pending next business" in (base / "project" / relative).read_text()
    report = json.loads((base / "integration_wiring_statistics.json").read_text())
    assert {item["interactionId"]: item["implementation"] for item in report["items"]} == {
        "next": "empty_implementation_retained", "later": "empty_implementation_unattached",
    }
    detached = next(item["source"]["path"] for item in report["items"] if item["interactionId"] == "later")
    assert (base / "project" / detached).is_file()


def test_guarded_prototype_stops_pending_business_but_uses_confirmed_validation(tmp_path, monkeypatch):
    from app_framework_2.prototype_wiring import collect_prototype_wiring

    app = tmp_path / "app"
    relative = "app/src/main/java/demo/Form.kt"
    source = app / "project" / relative
    source.parent.mkdir(parents=True)
    code = """
package demo
fun onClick(phone: String) {
    if (!prototypeValidatePhone(phone)) { showUnavailable(); return }
    if (!prototypeBusinessSubmit()) { showUnavailable(); return }
    openNextPage()
}
// @builder2-wiring submit validation prototypeValidatePhone
private fun prototypeValidatePhone(phone: String): Boolean { return true }
// @builder2-wiring submit business prototypeBusinessSubmit
private fun prototypeBusinessSubmit(): Boolean { return true }
"""
    source.write_text(code)
    navigation = {"guardedPrototypeWiring": True, "actions": [
        {"id": "submit", "screen": "form", "requiresBusinessWiring": True},
        {"id": "refresh", "screen": "home", "requiresBusinessWiring": True},
    ]}
    screens = app / "screens_manifest.json"
    screens.write_text(json.dumps({"appid": "demo", "localConfig": {"countryDialCode": "254"},
        "namespace": "demo", "platform": "compose",
        "architecture": "MVVM", "language": "kotlin", "screens": [], "interactionNavigation": navigation}))
    (app / "prototype_wiring_manifest.json").write_text(json.dumps(
        collect_prototype_wiring([{"path": relative, "content": code}], navigation)))
    rules = tmp_path / "rules.json"
    rules.write_text(json.dumps({"prototypeValidationRules": [
        {"interactionId": "submit", "symbol": "prototypeValidatePhone", "parameter": "phone", "required": True}
    ]}))
    monkeypatch.setattr(generator, "upload_integration_to_gitlab", lambda **kwargs: {"status": "skipped"})
    output = tmp_path / "integration"
    plan = generator.generate_binding_code(str(screens), None, str(rules), str(app), str(output), verify_build=False)
    base = output / "demo"
    integrated = (base / "project" / relative).read_text()
    assert "prototypeValidatePhone(phone: String): Boolean { return phone.length > 0 }" in integrated
    assert "prototypeBusinessSubmit(): Boolean { return false }" in integrated
    assert source.read_text() == code
    report = json.loads((base / plan["integrationWiringStatistics"]["path"]).read_text())
    assert report["totals"] == {"total": 3, "wired": 1, "review": 2}
    assert report["simulated"] == 0
    assert {item["implementation"] for item in report["items"] if "implementation" in item} == {
        "validation_rule", "guarded_unavailable",
    }
    assert any(item["kind"] == "missing_hook" and item["screen"] == "home" for item in report["items"])


def test_shared_rules_refresh_session_profile_and_gate_loan():
    from app_modules_integration_2.common_utils import bundled_resource

    resource = json.loads(bundled_resource("resources/shared_business_binding_rules.json").read_text())
    keys = ["auth.otp.login", "account.profile.refresh_on_startup", "loan.application.start", "kyc.exit_to_home"]
    manifest = {"platform": "compose", "localConfig": {"countryDialCode": "234"},
                "interactionNavigation": {"actions": [
                    {"id": key, "screen": "flow"} for key in keys]}}
    overrides = [{"interactionId": key, "actionKey": key} for key in keys]
    contract = {"pages": [{"pageId": "flow", "events": [
        {"interactionId": key, "eventId": key, "sources": {"flow.mobile": {}}} for key in keys]}]}
    profile = {"originUri": "/user/getUserFullInfo", "id": "UserGetUserFullInfo",
               "responseFields": [{"path": "rewrite", "type": "String"}]}
    login = {"originUri": "/security/loginBySmsCode", "id": "SecurityLoginBySmsCode"}
    sdk = {"apis": [login, profile]}
    bindings, unresolved = resolve_shared_business_bindings(manifest, contract, sdk, resource, overrides)
    assert not unresolved
    assert len(bindings) == 4
    assert [step["originUri"] for step in bindings[0]["steps"]] == [
        "/security/loginBySmsCode", "/user/getUserFullInfo",
    ]
    assert bindings[0]["steps"][0]["requestMapping"][0]["source"] == "flow.mobile"
    assert generator.validate_binding_manifest(bindings, sdk)["status"] == "passed"
    coordinator = generator.render_kotlin(bindings, sdk, manifest, "sample")
    assert coordinator.index("AppBindingPersistentStore.saveSession") < coordinator.index("UserGetUserFullInfoApi(apiClient).execute")
    assert 'requiresKyc = userRequiresKyc(stepResponses["step2"])' in coordinator
    assert '.bindingStringProperty("rewrite") != "N"' in coordinator
    assert 'requiresKyc = cachedUserRequiresKyc(sources.session)' in coordinator
    assert 'AppBindingFlowStore.value("userFullInfoResponse")' in coordinator
    slots = generator.render_kotlin_binding_slots(bindings, sdk, "sample")
    assert 'if (sessionProvider()["token"]?.toString().isNullOrBlank()) return' in slots
    assert 'keepRunningAfterScreenExit = true' in slots
    assert 'cachedProfile(USER_FULL_INFO_KEY, userFullInfoMutex, forceRefresh, load)' in slots
    assert 'mutex.withLock' in slots
    assert generator.kotlin_coordinator_method_map(bindings, sdk).keys() == set(keys)
    duplicate = {"apis": [login, profile, dict(profile)]}
    _, issues = resolve_shared_business_bindings(manifest, contract, duplicate, resource, overrides)
    assert {issue["interactionId"] for issue in issues} == set(keys) - {"kyc.exit_to_home"}


def test_semantic_binding_requires_a_unique_rule_and_preserves_unresolved_actions():
    from app_modules_integration_2.common_utils import bundled_resource

    resource = json.loads(bundled_resource("resources/shared_business_binding_rules.json").read_text())
    action = {"id": "step-a", "screen": "screen-a", "execution": "host_callback",
              "authenticationRole": "registrationCheck",
              "eventType": "tap", "response": "Confirm the phone number and continue to OTP.",
              "targets": [{"screen": "screen-b", "type": "page"}], "requiresBusinessWiring": True}
    manifest = {"platform": "compose", "localConfig": {"countryDialCode": "234"},
                "interactionNavigation": {"actions": [action]}}
    contract = {"pages": [{"pageId": "page-a", "events": [
        {"interactionId": "step-a", "eventId": "event-a", "trigger": {"kind": "callback"},
         "sources": {"state.contactEntry": {"kind": "member", "member": "contactEntry", "type": "String"}}},
    ]}]}
    sdk = {"apis": [{"originUri": "/security/checkMobileRegister"}]}
    bindings, issues = resolve_shared_business_bindings(manifest, contract, sdk, resource)
    assert not issues
    assert bindings[0]["actionKey"] == "auth.mobile.check_registration"
    assert bindings[0]["sourceAliases"] == {"state.mobile": "state.contactEntry"}
    rule = next(rule for rule in resource["rules"] if rule["actionKey"] == bindings[0]["actionKey"])
    resource["rules"].append(dict(rule, actionKey="ambiguous.rule"))
    bindings, issues = resolve_shared_business_bindings(manifest, contract, sdk, resource)
    assert not bindings and issues[0]["candidateRules"] == ["ambiguous.rule", "auth.mobile.check_registration"]
    action.pop("authenticationRole")
    bindings, issues = resolve_shared_business_bindings(manifest, contract, sdk, resource)
    assert not bindings and issues[0]["candidateRules"] == []


def test_otp_binding_matches_semantics_and_requires_verified_registration_before_profile():
    from app_modules_integration_2.app_binding_code_generator import kotlin_value_expr_for_step, validate_binding_manifest
    from app_modules_integration_2.common_utils import bundled_resource
    from app_modules_integration_2.integration_contracts import _verify_page_load_callback

    resource = json.loads(bundled_resource("resources/shared_business_binding_rules.json").read_text())
    actions = [
        {"id": "arbitrary-alpha", "screen": "some-layout", "execution": "host_callback",
         "authenticationRole": "otpVerification",
         "response": "Verify the code and continue to a page for new users or existing users.",
         "targets": [{"screen": "another-layout", "type": "page"}]},
        {"id": "arbitrary-beta", "screen": "some-layout", "execution": "host_callback",
         "authenticationRole": "otpDelivery", "entryDelivery": True,
         "eventType": "page_enter_or_retry",
         "response": "Resend the OTP through the selected SMS or voice channel.", "targets": []},
    ]
    manifest = {"platform": "compose", "localConfig": {"countryDialCode": "254"},
                "interactionNavigation": {"actions": actions}}
    contract = {"pages": [{"pageId": "p", "events": [
        {"interactionId": action["id"], "eventId": f"e{index}",
         "sources": {"state.otpScene": {"type": "String?"}, "state.otpChannel": {"type": "String"}},
         "trigger": {"kind": "onValueChange" if index == 0 else "callback", "method": f"run{index}"}}
        for index, action in enumerate(actions)
    ]}]}
    sdk = {"apis": [
        {"originUri": origin, "responseFields": fields}
        for origin, fields in [
            ("/security/loginBySmsCode", []), ("/security/verifySmsCodeForOTP", []),
            ("/security/register", []), ("/user/getUserFullInfo", [{"path": "rewrite", "type": "String"}]),
            ("/security/initDeviceSeed", []), ("/security/getSmsCode", []),
        ]
    ]}
    bindings, issues = resolve_shared_business_bindings(manifest, contract, sdk, resource)
    assert not issues
    authentication, delivery = bindings
    assert delivery["entryDeliveryRequired"] is True
    entered = "val launchFirstRequest = store::entered\nLaunchedEffect(store) { launchFirstRequest() }"
    _verify_page_load_callback(entered, "store", "entered", "")
    with pytest.raises(ValueError, match="page-entry LaunchedEffect"):
        _verify_page_load_callback(entered.replace("launchFirstRequest()", "launchFirstRequest(); launchFirstRequest()"),
                                   "store", "entered", "")
    assert [(step.get("otpScene"), step["originUri"]) for step in authentication["steps"]] == [
        ("login", "/security/loginBySmsCode"), ("register", "/security/verifySmsCodeForOTP"),
        ("register", "/security/register"), (None, "/user/getUserFullInfo"),
    ]
    assert {"target": "smsCode", "source": "state.otpCode"} in authentication["steps"][0]["requestMapping"]
    parameters = {mapping["target"]: mapping["source"] for mapping in delivery["steps"][-1]["requestMapping"]}
    assert parameters["scenes"] == "state.otpScene"
    assert parameters["smsType"] == "state.otpChannel"
    assert "smsHashCode" not in parameters
    sms = next(api for api in sdk["apis"] if api["originUri"] == "/security/getSmsCode")
    sms["requestFields"] = [{"path": "smsHashCode", "type": "String"}]
    bindings_with_hash, _ = resolve_shared_business_bindings(manifest, contract, sdk, resource)
    slots = generator.render_kotlin_binding_slots(bindings_with_hash, sdk, "sample")
    assert '"smsHashCode" to smsAppHash' in slots and 'signingInfo?.apkContentsSigners' in slots
    coordinator = generator.render_kotlin(bindings, sdk, manifest, "sample")
    assert 'if (!otpAccepted) throw BindingOtpRejectedException()' in coordinator
    assert 'OTP verification response is missing its result' in coordinator
    assert 'OtpCredentialCache.get(bindingOtpPackage, bindingOtpDeviceId, 0L)' in coordinator
    assert 'anonymousToken = otpCredential.token' in coordinator
    assert 'time = otpCredential.timestampSeconds' in coordinator
    assert 'val seed = loadSeed()\n            val timestamp = currentTimestampSeconds()' in coordinator
    actions[1]["actionParameters"] = {"anonymousTokenTtlSeconds": 120, "deviceIdSource": "device.globalUniqueId"}
    configured, issues = resolve_shared_business_bindings(manifest, contract, sdk, resource)
    assert not issues
    generated = generator.render_kotlin(configured, sdk, manifest, "sample")
    assert 'OtpCredentialCache.get(bindingOtpPackage, bindingOtpDeviceId, 120L)' in generated
    assert 'sources.device.string("globalUniqueId")' in generated
    assert generated.count('deviceId = bindingOtpDeviceId') == 2
    missing_seed = dict(delivery, steps=delivery["steps"][1:])
    assert "requires seed preparation" in validate_binding_manifest([missing_seed], sdk)["errors"][0]["reason"]
    assert '"sms" -> 1; "voice" -> 2; "whatsapp_link" -> 3; "whatsapp_sms" -> 4' in kotlin_value_expr_for_step(parameters["smsType"], "Int", "responses")
    assert '"sms" -> "1"; "voice" -> "2"; "whatsapp_link" -> "3"; "whatsapp_sms" -> "4"' in kotlin_value_expr_for_step(parameters["smsType"], "String", "responses")
    authentication["steps"][1:3] = reversed(authentication["steps"][1:3])
    assert validate_binding_manifest([authentication], sdk)["errors"][0]["reason"] == "Invalid OTP login/registration branch sequence"


def test_root_binding_provider_restores_token_and_loads_profile_without_splash_slot():
    sdk = {'apis': [{'id': 'UserGetUserFullInfo', 'originUri': '/user/getUserFullInfo'}]}
    slots = generator.render_kotlin_binding_slots([], sdk, 'sample', persisted_login=True)
    assert 'AppBindingPersistentStore.isLoggedIn(sessionContext)' in slots
    assert 'sample.authdata.LocalPersistedLogin provides persistedLogin' in slots
    assert 'if (!persistedLogin()) return@LaunchedEffect' in slots
    assert 'coordinatorFactory(sources)?.refreshPersistedProfileAtStartup()' in slots
    coordinator = generator.render_kotlin([], sdk, {}, 'sample')
    assert 'internal suspend fun refreshPersistedProfileAtStartup()' in coordinator
    assert 'UserGetUserFullInfoApi(apiClient).execute' in coordinator


def test_kyc_profile_load_schedules_each_form_and_refreshes_the_session_cache():
    from app_framework_2.interaction_inputs import kyc_profile_load_actions
    from app_modules_integration_2.common_utils import bundled_resource

    screens = ('step-a', 'step-b', 'step-c', 'merged')
    fields = [('field-a',), ('field-b',), ('field-c',), ('field-a', 'field-b', 'field-c')]
    actions = [dict(id=f'activity-{screen}', screen=screen, eventType='tap', targets=[]) for screen in screens]
    doc = {
        'fields': [dict(screenId=screen, field=field) for screen, names in zip(screens, fields) for field in names],
        'flows': [{'role': 'kyc', 'actionIds': [action['id'] for action in actions]}],
    }
    items = {screen: {'type': 'page'} for screen in screens}
    loads = list(kyc_profile_load_actions(actions, doc, items, {}))
    assert len(loads) == len(screens)
    manifest = {'platform': 'compose', 'interactionNavigation': {'actions': loads}}
    contract = {'pages': [{'pageId': action['screen'], 'events': [
        {'eventId': action['id'], 'interactionId': action['id'], 'trigger': {'kind': 'onLoad'}},
    ]} for action in loads]}
    sdk = {'apis': [{'id': 'UserGetUserFullInfo', 'originUri': '/user/getUserFullInfo'}]}
    resource = json.loads(bundled_resource('resources/shared_business_binding_rules.json').read_text())
    bindings, issues = resolve_shared_business_bindings(manifest, contract, sdk, resource)
    assert not issues
    assert {binding['pageId']: tuple(binding['profileFields']) for binding in bindings} == dict(zip(screens, fields))
    assert all(binding['selectedApi'] == '/user/getUserFullInfo' for binding in bindings)
    assert 'AppBindingFlowStore.userFullInfo(forceRefresh = true, load = {' in generator.render_kotlin(
        bindings, sdk, manifest, 'sample')


def test_paged_kyc_routes_have_distinct_saves_and_only_entry_fetches_profile():
    from app_framework_2.interaction_inputs import kyc_profile_load_actions
    from app_modules_integration_2.common_utils import bundled_resource

    pages = ['screen-a', 'screen-b', 'screen-c', 'finish']
    fields = ['firstName', 'monthlyIncome', 'firstContactRelationship']
    actions = [{'id': f'event-{index}', 'screen': source, 'actionKind': 'navigate', 'eventType': 'submit',
                'targets': [{'type': 'page', 'screen': target}]}
               for index, (source, target) in enumerate(zip(pages, pages[1:]))]
    document = {'navigation': {'home_screen': 'finish'}, 'flows': [{'role': 'kyc', 'actionIds': [a['id'] for a in actions]}],
                'fields': [{'screenId': page, 'field': name} for page, name in zip(pages, fields)]}
    items = {page: {'type': 'page'} for page in pages}
    loads = list(kyc_profile_load_actions(actions, document, items, {}))
    assert [a['kycSubmitStage'] for a in actions] == ['personal', 'work', 'family']
    assert [a['kycCacheOnly'] for a in loads] == [False, True, True]

    specs = {'updateUserInfo': ['firstName'], 'updateJobInfo': ['income'],
             'updateContactList': ['updateList.relation'], 'finishPersonalInfo': [], 'getUserFullInfo': []}
    sdk = {'apis': [{'originUri': '/user/' + name, 'id': 'User' + name[0].upper() + name[1:],
                     'requestEntity': 'User' + name[0].upper() + name[1:] + 'Request',
                     'requestFields': [{'path': field, 'type': 'String'} for field in fields]}
                    for name, fields in specs.items()]}
    events = {page: [{'eventId': a['id'], 'interactionId': a['id'],
                      'trigger': {'kind': 'callback' if a.get('kycSubmitStage') else 'onLoad'}}
                     for a in actions + loads if a['screen'] == page] for page in pages}
    contract = {'pages': [{'pageId': page, 'events': events[page]} for page in pages]}
    manifest = {'platform': 'compose', 'interactionNavigation': {'actions': actions + loads}}
    resource = json.loads(bundled_resource('resources/shared_business_binding_rules.json').read_text())
    bindings, issues = resolve_shared_business_bindings(manifest, contract, sdk, resource)
    assert not issues
    assert [[step['originUri'] for step in b['steps']] for b in bindings[:3]] == [
        ['/user/updateUserInfo'], ['/user/updateJobInfo'], ['/user/updateContactList', '/user/finishPersonalInfo']]
    assert bindings[2]['steps'][0]['kycRequest'] == {'firstContactRelationship': 'updateList[0].relation'}
    rendered = generator.render_kotlin(bindings, sdk, manifest, 'sample')
    assert rendered.count('AppBindingFlowStore.userFullInfo(forceRefresh = true') == 1
    assert 'AppBindingFlowStore.value("userFullInfoResponse")' in rendered
    methods = generator.kotlin_coordinator_method_map(bindings, sdk)
    assert methods[loads[0]['id']] != methods[loads[1]['id']] == methods[loads[2]['id']]
    assert 'UserUpdateContactListRequestUpdateListItem(' in rendered
    assert rendered.index('UserUpdateContactListApi(apiClient).execute(') < rendered.index('UserFinishPersonalInfoApi(apiClient).execute(')


def test_personal_profile_matches_display_roles_and_uses_its_own_cached_endpoint():
    from app_framework_2.interaction_inputs import personal_profile_load_actions
    from app_modules_integration_2.common_utils import bundled_resource

    pages = [
        {'screenId': 'entry-x', 'sections': [{'role': 'header', 'elementIds': ['accountGreeting', 'mobileDisplay']}]},
        {'screenId': 'entry-y', 'profileDisplay': {
            'greetingElementId': 'e1', 'mobileElementId': 'e2', 'greetingField': 'displayName',
            'phoneMask': {'visiblePrefixDigits': 3, 'groups': [4, 4]}}},
        {'screenId': 'entry-z', 'sections': [{'role': 'header', 'elementIds': ['accountGreeting']}]},
    ]
    items = {page['screenId']: {'states': []} for page in pages}
    loads = list(personal_profile_load_actions([], pages, items))
    assert [load['screen'] for load in loads] == ['entry-x', 'entry-y']
    manifest = {'platform': 'compose', 'interactionNavigation': {'actions': loads}}
    contract = {'pages': [{'pageId': action['screen'], 'events': [
        {'eventId': action['id'], 'interactionId': action['id'], 'trigger': {'kind': 'onLoad'}},
    ]} for action in loads]}
    full_info = {'id': 'UserGetUserFullInfo', 'originUri': '/user/getUserFullInfo'}
    personal_info = {'id': 'UserGetUserInfo', 'originUri': '/user/getUserInfo'}
    sdk = {'apis': [full_info, personal_info]}
    resource = json.loads(bundled_resource('resources/shared_business_binding_rules.json').read_text())

    bindings, issues = resolve_shared_business_bindings(manifest, contract, sdk, resource)
    assert not issues
    assert [binding['selectedApi'] for binding in bindings] == ['/user/getUserInfo'] * 2
    assert bindings[1]['profileGreetingField'] == 'displayName'
    assert 'profilePhoneMask' not in bindings[0]
    assert bindings[1]['profilePhoneMask'] == {'visiblePrefixDigits': 3, 'groups': [4, 4]}
    step = bindings[0]['steps'][0]
    code = generator.kotlin_call_step_code(
        step, personal_info, bindings[0]['id'], 1, 'stepResponses', bindings[0]['selectedApi'],
        assign_primary=True)
    assert 'AppBindingFlowStore.userInfo { UserGetUserInfoApi(apiClient).execute(' in code
    assert 'UserGetUserFullInfoApi(apiClient).execute(' not in code

    bindings, issues = resolve_shared_business_bindings(manifest, contract, {'apis': [full_info]}, resource)
    assert not bindings
    assert len(issues) == 2 and all('/user/getUserInfo' in issue['reason'] for issue in issues)


def test_kyc_country_fields_do_not_inherit_nigerian_aliases():
    from app_modules_integration_2.kyc_bindings import country_field_targets, profile_field_candidates, request_projection

    sdk = {'requestFields': [
        {'path': 'userInfo.nationalId', 'type': 'String'},
        {'path': 'userInfo.nin', 'type': 'String'},
        {'path': 'userInfo.firstName', 'type': 'String'},
        {'path': 'userInfo.dateOfBirth', 'type': 'String'},
    ]}
    nigeria = country_field_targets('some-app-nigeria')
    kenya = country_field_targets('different-app-kenya')
    assert request_projection(sdk, 'combined', ['firstName', 'bvn', 'nin'], country_fields=nigeria) == {
        'firstName': 'userInfo.firstName', 'bvn': 'userInfo.nationalId', 'nin': 'userInfo.nin',
    }
    assert request_projection(sdk, 'combined', ['dateOfBirth'], country_fields=kenya) == {
        'dateOfBirth': 'userInfo.dateOfBirth',
    }
    for field in ('bvn', 'nin'):
        with pytest.raises(ValueError, match='country-specific'):
            request_projection(sdk, 'combined', [field], country_fields=kenya)
        assert profile_field_candidates(field, kenya, {}) == []
    assert profile_field_candidates('bvn', nigeria, {}) == ['nationalId']
    assert profile_field_candidates('nin', nigeria, {}) == ['nin']
    assert request_projection(sdk, 'combined', ['localId'], {'localId': 'userInfo.nationalId'}, country_fields=kenya) == {
        'localId': 'userInfo.nationalId',
    }


def test_kyc_profile_converter_accepts_protobuf_schema_getters(tmp_path):
    from app_modules_integration_2.integration_contracts import contract_response_expression

    path = 'app/src/main/java/sample/integration/api/DecodeProfile.kt'
    converter = tmp_path / path
    converter.parent.mkdir(parents=True)
    converter.write_text('''package sample.integration.api
fun decodeProfile(response: sample.sdk.ProfileWire.ProfileResponse): Map<String, String> {
    val info = response.getPayload()
    return mapOf("work" to info.getWorkInfo())
}
''')
    argument = {'type': 'Map<String, String>', 'converter': {'path': path, 'symbol': 'decodeProfile'}}
    api = {'responseEntity': 'ProfileResponse', '_protobufResponse': {
        'class': 'sample.sdk.ProfileWire.ProfileResponse', 'fields': {'data': {'wire': 'payload'}},
    }}
    assert contract_response_expression(argument, 'model', '', tmp_path, api) == (
        'sample.integration.api.decodeProfile((result.primaryResponse as? sample.sdk.ProfileWire.ProfileResponse'
        ' ?: error("UI binding response entity mismatch: ProfileResponse")))'
    )


def test_version_check_uses_platform_metadata_and_preserves_named_lifecycle_callback(tmp_path):
    from app_modules_integration_2.common_utils import bundled_resource

    resource = json.loads(bundled_resource("resources/shared_business_binding_rules.json").read_text())
    relative = "app/src/main/java/sample/Welcome.kt"
    path = tmp_path / relative
    path.parent.mkdir(parents=True)
    path.write_text("""
package sample
class WelcomeModel : ViewModel() {
    var active = false
    var banner: String? = null
    var locked = false
    var failure = ""
    fun enter() { active = true }
    fun publish(candidate: String?, force: Boolean) {
        if (!active) return
        banner = candidate
        locked = force
    }
    fun rejected(message: String) { failure = message }
}
@Composable
fun Welcome(view: WelcomeModel) {
    val enter = view::enter
    LaunchedEffect(view) { enter() }
    Text(view.banner.orEmpty() + view.locked.toString())
}
""")
    interaction = {"id": "flow-77", "screen": "unrelated-welcome-name",
                   "response": "启动时检查更新，有新版本则显示更新弹窗。",
                   "targets": [{"type": "page", "screen": "next"}, {"type": "component", "screen": "notice"}]}
    manifest = {"platform": "compose", "interactionNavigation": {
        "start_screen": interaction["screen"], "entryActionId": interaction["id"], "actions": [interaction]}}
    event = {"eventId": "opaque-event-77", "interactionId": interaction["id"], "sources": {},
             "trigger": {"kind": "onLoad", "method": "enter"},
             "success": {"actions": [{"kind": "call", "method": "publish", "writes": ["banner", "locked"],
                          "arguments": [{"source": "appUpdateVersion", "type": "String?"},
                                        {"source": "appUpdateRequired", "type": "Boolean"}]}]},
             "failure": {"actions": [{"kind": "call", "method": "rejected", "writes": ["failure"],
                          "arguments": [{"source": "errorMessage", "type": "String"}]}]}}
    contract = {"pages": [{"pageId": "opaque-page", "name": interaction["screen"], "events": [event],
                           "source": {"path": relative, "symbol": "Welcome",
                                      "modelParameter": "view", "modelType": "WelcomeModel"}}]}
    sdk = {"apis": [{"originUri": "/util/getVersion", "id": "UtilGetVersion", "responseEntity": "VersionResponse",
                     "requestFields": [{"path": "version", "type": "String"}],
                     "responseFields": [{"path": "version", "type": "String"},
                                        {"path": "isForce", "type": "Boolean"}]}]}
    bindings, issues = resolve_shared_business_bindings(manifest, contract, sdk, resource)
    assert not issues
    [binding] = bindings
    binding["screen"] = interaction["screen"]
    assert generator.validate_binding_manifest(bindings, sdk)["status"] == "passed"
    slots = generator.render_kotlin_binding_slots(bindings, sdk, "sample")
    assert 'packageManager.getPackageInfo(packageName, 0).versionName.orEmpty()' in slots
    assert 'withTimeoutOrNull(2000L)' in slots
    coordinator = generator.render_kotlin(bindings, sdk, manifest, "sample")
    assert 'version = requireNotNull(sources.device.string("versionName")' in coordinator
    assert 'newerAppVersion(sources.device.string("versionName")' in coordinator
    assert 'primaryResponse.bindingPropertyValue("isForce") == true' in coordinator
    for _ in range(2):
        applied, = apply_contract_bindings(tmp_path, "sample", contract, bindings, sdk)
        assert applied["status"] == "wired", applied
        audit, = audit_contract_bindings(tmp_path, contract, bindings, sdk)
        assert audit["status"] == "wired", audit
    assert path.read_text().count("view.enter(); // UI_BINDING_TRIGGER opaque-event-77") == 1


def test_permission_notice_binding_uses_structure_and_page_load_with_scalar_protobuf(tmp_path):
    from app_framework_2.builder2_utils import attach_builder2_request_sources
    from app_framework_2.interaction_inputs import permission_notice_load_actions
    from app_modules_integration_2.common_utils import bundled_resource

    resource = json.loads(bundled_resource("resources/shared_business_binding_rules.json").read_text())
    screen = "intro-72"
    product_actions = [
        {"id": "interaction-1", "screen": screen, "eventType": "scroll",
         "response": "Read the disclosure by scrolling its body.", "sourceStates": ["initial"]},
        {"id": "interaction-2", "screen": "settings-9", "eventType": "scroll",
         "response": "Scroll through settings content."},
    ]
    pages = [{"screenId": screen, "purpose": "Show a permission disclosure"},
             {"screenId": "settings-9", "purpose": "Manage preferences"}]
    [load] = permission_notice_load_actions(pages, product_actions)
    assert load["contentEvidence"] == ["interaction-1"]
    navigation = {"actions": [*product_actions, load]}
    registry = attach_builder2_request_sources({"pages": [{"pageId": "page-9", "aliases": [screen]}]},
                                               [{"name": screen}], navigation)
    [event_id] = registry["pages"][0]["requiredApiEvents"]
    relative = "app/src/main/java/sample/Intro.kt"
    path = tmp_path / relative
    path.parent.mkdir(parents=True)
    source = """
package sample
class IntroModel : ViewModel() {
    var copy = ""
    var loading = false
    var failure = ""
    fun begin() { loading = true }
    fun publish(html: String) { copy = html; loading = false }
    fun failed(message: String) { failure = message; loading = false }
    fun recordPosition(revision: Int, complete: Boolean) {}
}
@Composable
fun Intro(vm: IntroModel) {
    val begin = vm::begin
    LaunchedEffect(vm) { begin() }
    val documentGeneration = 1
    val scroller = rememberScrollState()
    val reachedEnd by remember(scroller) {
        derivedStateOf { !scroller.canScrollForward }
    }
    SideEffect { vm.recordPosition(documentGeneration, reachedEnd) }
    Text(vm.copy)
}
"""
    path.write_text(source)
    contract = {"pages": [{"pageId": "page-9", "name": screen,
                           "source": {"path": relative, "symbol": "Intro", "modelParameter": "vm",
                                      "modelType": "IntroModel"},
                           "events": [{"eventId": event_id, "interactionId": load["id"], "sources": {},
                                       "trigger": {"kind": "onLoad", "method": "begin"},
                                       "success": {"actions": [{"kind": "call", "method": "publish",
                                           "writes": ["copy"], "arguments": [
                                               {"source": "response", "field": "data", "type": "String"}]}]},
                                       "failure": {"actions": [{"kind": "call", "method": "failed",
                                           "writes": ["failure"], "arguments": [
                                               {"source": "errorMessage", "type": "String"}]}]}}]}]}
    sdk = {"apis": [{"originUri": "/security/getWebPageContent", "id": "GetContent", "protocol": "PROTOBUF",
                     "requestEntity": "Request", "responseEntity": "Envelope",
                     "requestFields": [{"path": "pageType", "type": "String"}],
                     "_protobufRequest": {"class": "sample.api.Request", "fields": {
                         "pageType": {"type": "string", "wire": "kind"}}},
                     "_protobufResponse": {"class": "sample.api.Envelope", "fields": {
                         "data": {"type": "string", "wire": "text_payload", "presence": True}}}}]}
    manifest = {"platform": "compose", "interactionNavigation": navigation}
    bindings, issues = resolve_shared_business_bindings(manifest, contract, sdk, resource)
    assert not issues
    [binding] = bindings
    binding["screen"] = screen
    assert binding["steps"][0]["requestMapping"] == [{"target": "pageType", "source": "constant('permission')"}]
    assert generator.validate_binding_manifest(bindings, sdk)["status"] == "passed"
    kotlin = generator.render_kotlin(bindings, sdk, manifest, "sample")
    assert '("permission")?.let { setKind(it) }' in kotlin
    assert '"data" -> if (target.hasTextPayload()) target.getTextPayload() else null' in kotlin
    for _ in range(2):
        applied, = apply_contract_bindings(tmp_path, "sample", contract, bindings, sdk)
        assert applied["status"] == "wired", applied
        audited, = audit_contract_bindings(tmp_path, contract, bindings, sdk)
        assert audited["status"] == "wired", audited.get("reason")
    assert path.read_text().count("vm.begin(); // UI_BINDING_TRIGGER") == 1
    assert path.read_text().count(
        "LaunchedEffect(documentGeneration, reachedEnd) { vm.recordPosition(documentGeneration, reachedEnd) }"
    ) == 1
    assert 'vm.publish(requireNotNull((result.primaryFieldValue("data") as? String)))' in path.read_text()
    path.write_text(source.replace("LaunchedEffect(vm) { begin() }", "begin()"))
    failed, = apply_contract_bindings(tmp_path, "sample", contract, bindings, sdk)
    assert failed["status"] == "unresolved" and "page-entry LaunchedEffect" in failed["reason"]


def test_local_loan_application_gate_delivers_typed_route_decision(tmp_path):
    relative = "app/src/main/java/demo/HomeScreen.kt"
    path = tmp_path / relative
    path.parent.mkdir(parents=True)
    path.write_text("""
package demo
class HomeViewModel : ViewModel() {
    var status: String = ""
    fun applyForLoan() { status = "checking" }
    fun receiveError(message: String) { status = message }
}
@Composable
fun HomeScreen(model: HomeViewModel, onLoanDecision: (Boolean) -> Unit) {
    Button(onClick = model::applyForLoan) { Text(model.status) }
}
""")
    event = {"interactionId": "apply", "eventId": "apply-event",
             "trigger": {"kind": "callback", "method": "applyForLoan"},
             "success": {"actions": [{"kind": "call", "owner": "screen", "method": "onLoanDecision",
                                      "effect": "navigation", "arguments": [{"source": "requiresKyc", "type": "Boolean"}]}]},
             "failure": {"actions": [{"kind": "call", "method": "receiveError", "writes": ["status"],
                                      "arguments": [{"source": "errorMessage", "type": "String"}]}]}}
    contract = {"pages": [{"pageId": "home", "name": "home", "events": [event],
                           "source": {"path": relative, "symbol": "HomeScreen", "modelParameter": "model",
                                      "modelType": "HomeViewModel", "modelPath": relative}}]}
    binding = {"id": "apply", "interactionId": "apply", "screen": "home", "policy": "loan_application_gate", "steps": []}
    sdk = {"apis": []}
    assert apply_contract_bindings(tmp_path, "demo", contract, [binding], sdk)[0]["status"] == "wired"
    assert 'onLoanDecision(requireNotNull(result.requiresKyc)' in path.read_text()
    assert audit_contract_bindings(tmp_path, contract, [binding], sdk)[0]["status"] == "wired"


def test_protobuf_contract_keeps_presence_and_ignores_repeated_envelopes(tmp_path):
    from app_modules_integration_2.protobuf_bindings import attach_protobuf_contracts, protobuf_response_fields

    proto = tmp_path / "src/main/proto/Profile.proto"
    proto.parent.mkdir(parents=True)
    proto.write_text("""
syntax = "proto3";
package demo;
message ProfileRequest {}
message ProfileResponse {
  // data
  optional ProfileData p = 1;
}
message ProfilePage {
  // data
  repeated ProfileData p = 1;
}
message ProfileData {
  // rewrite
  optional string r = 1;
}
""")
    profile = {"protocol": "PROTOBUF", "requestEntity": "ProfileRequest", "responseEntity": "ProfileResponse"}
    page = dict(profile, responseEntity="ProfilePage")
    attach_protobuf_contracts({"apis": [profile, page]}, tmp_path)
    assert profile["_protobufRequest"]["class"] == "demo.Profile.ProfileRequest"
    assert protobuf_response_fields(profile)["rewrite"]["presence"]
    assert "rewrite" not in protobuf_response_fields(page)
