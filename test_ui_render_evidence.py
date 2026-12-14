from pathlib import Path

import pytest

from app_framework_2 import ui_render_evidence as framework
from app_framework_2.native_business_ports import native_business_file
from app_modules_integration_2 import ui_render_evidence as integration
from verify_kyc_profile_ui import _android_case, _compose_case


def test_packages_use_identical_render_evidence():
    assert Path(framework.__file__).read_bytes() == Path(integration.__file__).read_bytes()


def test_compose_resolves_named_helpers_local_renderer_and_model_getter():
    model = '''
class Draft {
    var payload = emptyMap<String, String>()
    var waiting = false
    fun display(key: String): String { return payload[key].orEmpty() }
}
'''
    sources = {
        'Entry.kt': '''
package example
import example.parts.fields as renderForm
fun Entry(state: Draft) { renderForm(form = state) }
''',
        'Fields.kt': '''
package example.parts
import androidx.compose.material3.OutlinedTextField as Input
fun fields(form: Draft) {
    val field = { key: String -> Input(value = form.display(key), onValueChange = {}) }
    Column { field("firstName") }
}
''',
    }
    source = dict(path='Entry.kt', symbol='Entry', modelParameter='state', modelType='Draft')
    page = {'events': [{'sources': {'form.kycDraft': {'kind': 'member', 'member': 'payload'}}}]}
    fields = framework.render_payload_fields(page, ['payload', 'waiting'], kyc_profile=True)
    assert fields == ['payload']
    assert framework.compose_result_evidence(sources, source, model, fields,
                                             form_values=True)['status'] == framework.VERIFIED
    sources['Fields.kt'] = sources['Fields.kt'].replace(
        'Column { field("firstName") }', 'if (false) { field("firstName") }; Text("Empty")')
    assert framework.compose_result_evidence(sources, source, model, fields,
                                             form_values=True)['status'] == framework.DISCONNECTED
    sources['Entry.kt'] = sources['Entry.kt'].replace('renderForm(form = state)', 'opaqueRender(state)')
    assert framework.compose_result_evidence(sources, source, model, fields,
                                             form_values=True)['status'] == framework.REVIEW


def test_flutter_tracks_root_constructor_alias_and_distinguishes_unknown_launch():
    host = '''
Future<void> runBuilder2App(RootUiBindings root) async {
  final application = RenamedPage(formBindings: root.kyc);
  runApp(application);
}
'''
    assert framework.flutter_root_forwarding(host, ['kyc'])['kyc']['status'] == framework.VERIFIED
    delegated = host.replace('runApp(application)', 'launch(application)') + '\nvoid unrelated() { runApp(Other()); }'
    assert framework.flutter_root_forwarding(delegated, ['kyc'])['kyc']['status'] == framework.REVIEW
    empty = host.replace('formBindings: root.kyc', 'kycBindings: const KycBindings()')
    assert framework.flutter_root_forwarding(empty, ['kyc'])['kyc']['status'] == framework.DISCONNECTED
    conditional = empty.replace('runApp(application);', 'if (debug) { runApp(application); } else { launch(); }')
    assert framework.flutter_root_forwarding(conditional, ['kyc'])['kyc']['status'] == framework.REVIEW


@pytest.fixture
def profile_manifest():
    return {
        'namespace': 'example.app',
        'interactionNavigation': {'actions': [{
            'id': 'load-27', 'screen': 'entry', 'contentRole': 'kyc_profile',
            'contentEvidence': ['given', 'choice'],
        }]},
        'screens': [{'name': 'entry', 'components': [{'id': 'given', 'type': 'input'}]}],
        'kycFormData': {'choiceFields': [{
            'screenId': 'entry', 'field': 'choice', 'elementId': 'choiceControl',
            'options': [{'label': 'Displayed', 'value': 'backend-code'}],
        }]},
    }


@pytest.mark.parametrize('platform', ['compose', 'flutter', 'android'])
def test_kyc_profile_report_keeps_runtime_status_separate(profile_manifest, platform):
    profile_manifest['platform'] = platform
    check, = framework.kyc_profile_render_report(profile_manifest)['checks']
    assert check['status'] == framework.REVIEW
    assert check['runtimeStatus'] == 'not_run'
    assert check['enumFixture'] == {'field': 'choice', 'elementId': 'choiceControl',
                                    'label': 'Displayed', 'value': 'backend-code'}
    assert check['textFixture']['field'] == 'given'


@pytest.mark.parametrize(('language', 'suffix', 'inheritance', 'injection'), [
    ('kotlin', 'kt', ': Activity()', '"choice" to "backend-code"'),
    ('java', 'java', 'extends Activity', 'profile.put("choice", "backend-code")'),
])
def test_android_probe_injects_the_profile_for_the_recorded_interaction(
        tmp_path, profile_manifest, language, suffix, inheritance, injection):
    profile_manifest.update(platform='android', language=language,
                            nativeBusinessContract={'calls': {'load-27': 'owner'}})
    port = native_business_file(profile_manifest['namespace'], language)
    activity = tmp_path / f'app/src/main/java/example/app/EntryActivity.{suffix}'
    activity.parent.mkdir(parents=True)
    activity.write_text(f'package example.app\nclass EntryActivity {inheritance} {{}}', encoding='utf-8')
    bridge = tmp_path / port['path']
    bridge.parent.mkdir(parents=True)
    bridge.write_text(port['content'], encoding='utf-8')
    check, = framework.kyc_profile_render_report(profile_manifest)['checks']
    probe = _android_case(tmp_path, profile_manifest, check)
    assert 'ActivityScenario.launch(EntryActivity.class)' in probe
    assert 'withText("Displayed")' in probe
    assert injection in bridge.read_text(encoding='utf-8')


def test_compose_probe_invokes_declared_receiver_and_asserts_label(tmp_path, profile_manifest):
    profile_manifest['platform'] = 'compose'
    source = dict(path='Entry.kt', symbol='Entry', modelParameter='draft', modelType='Draft')
    (tmp_path / source['path']).write_text('package example.app\nfun Entry(draft: Draft) {}', encoding='utf-8')
    profile_manifest['uiBindingContract'] = {'pages': [{'source': source, 'events': [{
        'interactionId': 'load-27', 'success': {'actions': [{
            'method': 'hydrate', 'arguments': [{'source': 'response'}],
        }]},
    }]}]}
    check, = framework.kyc_profile_render_report(profile_manifest)['checks']
    probe = _compose_case(tmp_path, profile_manifest, check)
    assert 'model.hydrate(mapOf("given" to "KycRenderProbe", "choice" to "backend-code"))' in probe
    assert 'Entry(draft = model)' in probe
    assert 'onNodeWithText("Displayed")' in probe
