import io
import json
import zipfile
from pathlib import Path

import pytest

from app_framework_2.builder2_utils import package_builder2_source_artifact
from app_framework_2.common_utils import begin_app_artifact, finalize_app_artifact
from app_framework_2.prototype_wiring import (
    PROTOTYPE_WIRING_MANIFEST,
    collect_prototype_wiring,
    written_prototype_wiring,
)
from app_modules_integration_2.common_utils import verified_copy_app_artifact
from app_modules_integration_2.integration_contracts import mark_framework2_placeholders


NAVIGATION = {"actions": [{"id": "submit", "screen": "form", "triggerElementIds": ["next"]}]}
VALIDATION = """
fun onNext() { if (prototypeValidateInput(value)) openNextPage() }
// @builder2-wiring submit validation prototypeValidateInput
private fun prototypeValidateInput(value: String): Boolean { return true }
"""


@pytest.mark.parametrize("extension,declaration", [("kt", "fun"), ("java", "boolean"), ("dart", "bool")])
def test_declared_android_permission_cannot_be_delivered_as_a_prototype(extension, declaration):
    navigation = {"actions": [dict(NAVIGATION["actions"][0], platformPermission="android.permission.READ_SMS")]}
    source = "// @builder2-wiring submit permission prototypeRequestPermissionDemo\n"
    source += f"{declaration} prototypeRequestPermissionDemo() {{ return true; }}"
    with pytest.raises(ValueError, match="needs a real runtime request"):
        collect_prototype_wiring([{"path": f"Screen.{extension}", "content": source}], navigation)


def test_publish_rebuilds_manifest_from_actual_source(tmp_path):
    artifact = tmp_path / "prototype"
    publication = begin_app_artifact(artifact)
    project = artifact / "project"
    path = Path("app/src/main/java/sample/Form.kt")
    target = project / path
    target.parent.mkdir(parents=True)
    target.write_text(VALIDATION, encoding="utf-8")

    manifest = written_prototype_wiring(project, "compose", NAVIGATION)
    assert manifest["points"] == [{
        "interactionId": "submit", "kind": "validation", "status": "pending",
        "source": {
            "path": path.as_posix(), "symbol": "prototypeValidateInput", "line": 4, "callLines": [2],
            "signature": "private fun prototypeValidateInput(value: String): Boolean",
        },
        "sourceScreens": ["form"], "triggerElementIds": ["next"],
        "defaultBehavior": "allow_prototype_validation",
    }]
    (artifact / PROTOTYPE_WIRING_MANIFEST).write_text(json.dumps(manifest), encoding="utf-8")
    finalize_app_artifact(artifact, build_status="not_requested", publication_id=publication)
    archive, _ = package_builder2_source_artifact(artifact)
    with zipfile.ZipFile(io.BytesIO(archive)) as packaged:
        assert json.loads(packaged.read(f"{artifact.name}/{PROTOTYPE_WIRING_MANIFEST}")) == manifest
    integrated = tmp_path / "integration"
    verified_copy_app_artifact(artifact, integrated)
    assert json.loads((integrated / PROTOTYPE_WIRING_MANIFEST).read_text()) == manifest


@pytest.mark.parametrize(("path", "code", "kind"), [
    ("Form.java", """
void onNext() { prototypeRequestPermissionForForm(); openNextPage(); }
// @builder2-wiring submit permission prototypeRequestPermissionForForm
private void prototypeRequestPermissionForForm() {}
""", "permission"),
    ("lib/form.dart", """
void onNext() { prototypeBusinessSubmit(); openNextPage(); }
// @builder2-wiring submit business prototypeBusinessSubmit
void prototypeBusinessSubmit() {}
""", "business"),
])
def test_indexes_noop_stubs_on_java_and_flutter(path, code, kind):
    points = collect_prototype_wiring([{"path": path, "content": code}], NAVIGATION)["points"]
    assert points[0]["kind"] == kind
    assert points[0]["defaultBehavior"] == "no_operation"


@pytest.mark.parametrize(("old", "new", "error"), [
    ("return true", "return false", "invalid validation placeholder"),
    ("submit validation", "unknown validation", "unknown wiring interaction"),
    ("// @builder2-wiring submit validation prototypeValidateInput", "", "needs its matching"),
    ("if (prototypeValidateInput(value)) openNextPage()", 'log("prototypeValidateInput(value)")', "must be called"),
])
def test_rejects_invalid_wiring_source(old, new, error):
    files = [{"path": "Form.kt", "content": VALIDATION.replace(old, new)}]
    with pytest.raises(ValueError, match=error):
        collect_prototype_wiring(files, NAVIGATION)


def test_guarded_business_wiring_requires_an_unavailable_return():
    navigation = dict(NAVIGATION, guardedPrototypeWiring=True)
    guarded = """
fun onNext() {
    if (!prototypeBusinessSubmit()) { showUnavailable(); return }
    openNextPage()
}
// @builder2-wiring submit business prototypeBusinessSubmit
private fun prototypeBusinessSubmit(): Boolean { return true }
"""
    files = [{"path": "Form.kt", "content": guarded}]
    assert collect_prototype_wiring(files, navigation)["points"][0]["guardedContinuation"]
    files[0]["content"] = guarded.replace("showUnavailable(); return", "showUnavailable()")
    with pytest.raises(ValueError, match="unavailable branch"):
        collect_prototype_wiring(files, navigation)


def test_nullable_navigation_handler_stops_when_integration_disables_its_stub(tmp_path):
    navigation = dict(NAVIGATION, guardedPrototypeWiring=True)
    code = """
fun onNext(): UiNavigationIntent? {
    if (!prototypeBusinessSubmit()) {
        showUnavailable()
        return null
    }
    return UiNavigationIntent.Pop("submit")
}
// @builder2-wiring submit business prototypeBusinessSubmit
private fun prototypeBusinessSubmit(): Boolean { return true }
"""
    path = tmp_path / "Form.kt"
    path.write_text(code)
    files = [{"path": path.name, "content": code}]
    points = collect_prototype_wiring(files, navigation)["points"]
    assert points[0]["guardedContinuation"]

    entries, _, changed = mark_framework2_placeholders(
        tmp_path, "kotlin", "sample", points, navigation["actions"], [], guarded_wiring=True
    )
    assert set(entries.values()) == {"guarded_unavailable"}
    assert changed == {str(path)}
    assert "return null" in path.read_text()
    assert "Boolean { return false }" in path.read_text()

    files[0]["content"] = code.replace("return null", 'return UiNavigationIntent.Pop("submit")')
    with pytest.raises(ValueError, match="unavailable branch"):
        collect_prototype_wiring(files, navigation)
