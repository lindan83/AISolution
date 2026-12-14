import json
import pytest

from app_framework_2.flutter_business_ports import (
    business_manifest, business_port_files, require_business_port_ownership, validate_business_host,
)
from app_framework_2.native_business_ports import (
    native_business_evidence, native_business_file, native_business_manifest, native_business_roles,
)
from app_modules_integration_2.flutter_root_bindings import verify_flutter_business_input
from app_modules_integration_2.flutter_utils import audit_flutter_binding_paths
from app_modules_integration_2.integration_contracts import api_wiring_summary
from app_modules_integration_2.native_business_ports import _read_input


def _write(project, files):
    for file in files:
        path = project / file['path']
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(file['content'], encoding='utf-8')


def test_flutter_requires_the_forwarded_root_port(tmp_path):
    namespace = 'org.example.loan'
    nav = {'actions': [{'id': 'confirmInput', 'authenticationRole': 'registrationCheck'},
                       {'id': 'enterCode', 'authenticationRole': 'otpVerification'}]}
    delivery = {'namespace': namespace, 'localConfig': {'countryDialCode': '254'}}
    owned = business_port_files(namespace, delivery, nav)
    host = {'path': 'lib/app/app_host.dart', 'content': '''
Future<void> runBuilder2App(RootUiBindings root) async {
  runApp(DifferentApp(startup: root.startup, phone: root.phone, otp: root.otp));
}
'''}
    android = {'path': 'android/app/src/main/kotlin/Entry.kt',
               'content': 'fun configure() { Builder2BusinessHost.attach(this, flutterEngine) }'}
    files = [*owned, host, android]
    validate_business_host(files, nav)
    missing = dict(host, content=host['content'].replace('otp: root.otp', 'otp: const OtpBindings()'))
    with pytest.raises(ValueError, match='forward root business ports: otp'):
        validate_business_host([*owned, missing, android], nav)
    with pytest.raises(ValueError, match='redeclares'):
        require_business_port_ownership([{'path': 'lib/random.dart', 'content': 'class RootUiBindings {}'}])
    _write(tmp_path, files)
    delivery['flutterBusinessContract'] = business_manifest(namespace, delivery, nav)
    delivery['interactionNavigation'] = nav
    assert verify_flutter_business_input(tmp_path, delivery)['otp']['status'] == 'verified'
    _write(tmp_path, [missing])
    with pytest.raises(ValueError, match='forward root business ports: otp'):
        verify_flutter_business_input(tmp_path, delivery)
    _write(tmp_path, [host])
    (tmp_path / 'lib/main.dart').write_text('void main() {}', encoding='utf-8')
    with pytest.raises(ValueError, match='missing or changed'):
        verify_flutter_business_input(tmp_path, delivery)


@pytest.mark.parametrize(('language', 'suffix'), [('kotlin', 'kt'), ('java', 'java')])
def test_android_business_evidence_uses_interaction_identity(tmp_path, language, suffix):
    namespace = 'org.example.loan'
    action = 'stable-action-47'
    nav = {'actions': [{'id': action, 'authenticationRole': 'registrationCheck'}]}
    owned = native_business_file(namespace, language)
    path = f'app/src/main/{("java" if language == "java" else "kotlin")}/somewhere/Renamed.{suffix}'
    call = f'Builder2Business.invoke(resolveContext(other, defaultContext()), {json.dumps(action)}, values, result);'
    _write(tmp_path, [owned, {'path': path, 'content': call}])
    metadata = native_business_manifest(tmp_path, namespace, language, nav)
    assert metadata['calls'] == {action: path}
    assert _read_input(tmp_path, {'namespace': namespace, 'nativeBusinessContract': metadata}, language)[0] == (
        tmp_path / owned['path']
    )
    (tmp_path / path).write_text('// ' + call, encoding='utf-8')
    assert native_business_manifest(tmp_path, namespace, language, nav)['calls'] == {}


@pytest.mark.parametrize(('language', 'suffix'), [('kotlin', 'kt'), ('java', 'java')])
def test_android_records_documented_callbacks_without_an_sdk_role(tmp_path, language, suffix):
    namespace = 'org.example.loan'
    action = 'prd-action-with-arbitrary-name'
    nav = {'actions': [{
        'id': action, 'execution': 'host_callback', 'requiresBusinessWiring': True,
        'definitionStatus': 'needs_business_definition',
    }]}
    assert native_business_roles(nav) == {}
    owned = native_business_file(namespace, language)
    path = f'app/src/main/java/org/example/loan/Renamed.{suffix}'
    file = {'path': path, 'content': f'Builder2Business.invoke(context, "{action}", values, result);'}
    _write(tmp_path, [owned, file])
    metadata = native_business_manifest(tmp_path, namespace, language, nav)
    assert metadata['calls'] == {action: path}
    assert _read_input(tmp_path, {'namespace': namespace, 'nativeBusinessContract': metadata}, language)[0] == (
        tmp_path / owned['path']
    )
    with pytest.raises(ValueError, match='Unknown Android business interaction'):
        native_business_evidence([dict(file, content=file['content'].replace(action, 'undeclared-action'))],
                                 owned, nav)


@pytest.mark.parametrize(('suffix', 'base', 'page'), [
    ('kt', 'abstract class SharedHost : AppCompatActivity() {}',
     'import example.base.SharedHost as Parent\nclass EntryActivity(value: String) : Parent() {}'),
    ('java', 'public abstract class SharedHost extends AppCompatActivity {}',
     'import example.base.SharedHost;\npublic class EntryActivity extends SharedHost {}'),
])
def test_android_page_registry_resolves_imported_activity_ancestors(suffix, base, page):
    from app_framework_2.native_navigation import android_page_activities

    files = [
        {'path': f'base.{suffix}', 'content': 'package example.base\n' + base},
        {'path': f'page.{suffix}', 'content': 'package example.pages\n' + page},
    ]
    assert android_page_activities(files, {'pages': ['entry']}) == {'entry': 'example.pages.EntryActivity'}
    files[0]['content'] = files[0]['content'].replace('AppCompatActivity', 'Unrelated')
    with pytest.raises(ValueError, match='distinct Android Activity destinations'):
        android_page_activities(files, {'pages': ['entry']})


def test_business_audit_distinguishes_zero_connections_from_no_required_work(tmp_path):
    api_actions = {'unresolvedEvents': [{'interactionId': 'a', 'reason': 'No adapter'}], 'bindings': []}
    audit = audit_flutter_binding_paths(tmp_path, api_actions, {'wired': [], 'unresolved': []})
    assert (audit['status'], audit['total'], audit['wired']) == ('unresolved', 1, 0)

    empty = {'items': []}
    pending = [{'id': 'a', 'requiresBusinessWiring': True, 'execution': 'host_callback'}]
    assert api_wiring_summary(empty, pending) == {
        'status': 'unresolved', 'total': 1, 'wired': 0, 'unresolved': ['a'], 'unidentifiedIssues': 0,
    }
    assert api_wiring_summary(empty, [])['status'] == 'not_applicable'


def test_compose_optional_on_load_allows_a_real_suspend_call_guarded_by_return():
    from app_framework_2 import kotlin_source as framework
    from app_modules_integration_2 import kotlin_source as integration

    source = '''
class AnyHomeModel {
    var operation: (suspend () -> Unit)? = null
    fun load() {
        val lookup = operation ?: return
        viewModelScope.launch { lookup(); receive(Unit) }
    }
}
'''
    for checker in (framework, integration):
        assert not checker.await_evidence(source, 'load', 'operation', 'Unit')[0]
        assert checker.await_evidence(source, 'load', 'operation', 'Unit', allow_unbound_return=True)[0]
        assert not checker.await_evidence(source.replace('lookup();', ''), 'load', 'operation', 'Unit',
                                          allow_unbound_return=True)[0]
