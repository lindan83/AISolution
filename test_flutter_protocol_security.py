import re
import subprocess
from pathlib import Path

import pytest

from app_modules_integration_2.flutter_protocol_literals import (
    protect_dart_protocol, protect_kotlin_bridge, verify_dart_protocol, strip_flutter_sdk_comments, verify_flutter_sdk_paths,
)
from app_modules_integration_2.flutter_root_bindings import _protobuf_call, _secure_dart_adapter
from app_modules_integration_2.protocol_literals import verify_protocol_literals


def _decoded(source):
    values = []
    for salt, numbers in re.findall(r'_px\((\d+), \[([^]]*)\]\)', source):
        values.append(bytes(int(n) ^ ((int(salt) + i * 31) & 255)
                            for i, n in enumerate(numbers.split(',') if numbers.strip() else [])).decode())
    return values


def test_dart_decoder_preserves_values_and_opaque_switch_labels(tmp_path):
    routes = {'/security/initDeviceSeed': 'A001', '/security/getSmsCode': 'A002'}
    fields = {'deviceId', 'anonymousToken', 'country'}
    source = '''String route(String origin) => switch (origin) {
      '/security/initDeviceSeed' => 'deviceId',
      '/security/getSmsCode' => 'anonymousToken',
      _ => 'country',
    };
    String unicode() => '国家😀';
    '''
    fields.add('国家😀')
    fixed = protect_dart_protocol(source, routes, fields)
    verify_dart_protocol(fixed, routes, fields)
    assert set(_decoded(fixed)) == fields
    assert '/security/' not in fixed and 'anonymousToken' not in fixed
    dart = Path('/Users/lindan/dev/flutter_sdk/bin/dart')
    if not dart.is_file():
        pytest.skip('Dart toolchain unavailable')
    file = tmp_path / 'main.dart'
    file.write_text(fixed + '''void main() {
      print(route('A001')); print(route('A002')); print(route('other')); print(unicode());
    }''')
    result = subprocess.run([str(dart), str(file)], capture_output=True, text=True, check=True)
    assert result.stdout.splitlines() == ['deviceId', 'anonymousToken', 'country', '国家😀']


@pytest.mark.parametrize('template', ['flutter_business_provider.dart.txt', 'flutter_root_api_bindings.dart'])
def test_both_flutter_adapter_generations_protect_protocol(template):
    source = Path('app_modules_integration_2/resources', template).read_text()
    source = re.sub(r'__(\w+)__', lambda m: 'sdk' if m[1] == 'SDK' else '', source)
    manifest = {'apis': [{'originUri': '/security/initDeviceSeed', 'id': 'A001'},
                         {'originUri': '/security/getSmsCode', 'id': 'A002'}]}
    fixed, routes, fields = _secure_dart_adapter(source, manifest, {'A001': {'w01': 'anonymousToken'}})
    assert 'SdkApiLoggingMetadata' not in fixed
    assert 'responseOriginKeyMap' not in fixed
    assert '/security/' not in fixed and '/user/' not in fixed
    assert 'anonymousToken' not in fixed and 'deviceId' not in fixed
    assert {'anonymousToken', 'deviceId', 'seed', 'time', 'smsCode'} <= set(_decoded(fixed))
    verify_dart_protocol(fixed, routes, fields)
    with pytest.raises(ValueError, match='unprotected'):
        verify_dart_protocol(fixed + "\nfinal leak = 'anonymousToken';", routes, fields)


def test_sdk_response_aliases_come_from_protobuf_schema(tmp_path):
    lib = tmp_path / 'lib'
    (lib / 'generated').mkdir(parents=True)
    (lib / 'generated/a001_api.dart').write_text("import '../opaque.pb.dart';\n"
                                               'class A001Api { Future<OpaqueResponse> execute(OpaqueRequest request) {} }')
    (lib / 'opaque.pb.dart').write_text('''class OpaqueRequest {
    /// deviceId
    @$pb.TagNumber(1) $core.String get w01 => '';
}
class OpaqueResponse {
    /// code
    @$pb.TagNumber(1) $core.String get w02 => '';
    /// seed
    @$pb.TagNumber(2) $core.String get w03 => '';
}
''')
    api = {'id': 'A001', 'originUri': '/security/initDeviceSeed', 'protocol': 'PROTOBUF'}
    schemas = {}
    imports, case, fields = _protobuf_call(lib, 'sdk', api, response_keys=schemas)
    assert fields == {'deviceId': 'w01'}
    assert schemas['A001']['w03'] == 'seed'
    assert '"A001"' in case and 'obfuscatedUri' not in case
    fixed, routes, fields = _secure_dart_adapter(case, {'apis': [api]}, schemas)
    assert 'initDeviceSeed' not in fixed and 'deviceId' not in fixed
    assert '"w03"' in fixed and 'seed' in _decoded(fixed)


def test_flutter_native_bridge_does_not_reexpose_field_keys():
    source = '''object Bridge {
      fun sign(app: Context, seed: String, time: Long) =
        ("${app.packageName}$seed$time").toByteArray()
      fun fields() = mapOf("deviceId" to "unknown", "smsHashCode" to "value")
    }'''
    fixed = protect_kotlin_bridge(source)
    verify_protocol_literals(fixed)
    assert 'deviceId' not in fixed and 'smsHashCode' not in fixed
    assert '(app.packageName).toString()' in fixed


def test_old_sdk_import_names_fail_closed():
    with pytest.raises(ValueError, match='regenerate the SDK'):
        protect_dart_protocol("import 'generated/security_get_sms_code_api.dart';",
                              {'/security/getSmsCode': 'A001'}, set())


def test_generic_flutter_coordinator_uses_sdk_field_names_and_api_ids():
    from app_modules_integration_2.app_binding_code_generator import render_dart

    first, second = '/security/verifySmsCodeForOTP', '/security/register'
    apis = [{'originUri': origin, 'id': ident, 'requestFields': [
        {'path': 'mobile', 'obfuscatedPath': 'wMobile', 'depth': 1, 'type': 'String'}],
        'responseFields': [{'path': 'flag', 'sdkPath': 'f0123'}]}
        for origin, ident in [(first, 'A001'), (second, 'A002')]]
    sdk = {'packageName': 'sdk', 'entryFile': 'client.dart', 'sdkName': 'Client', 'contracts': {
        api['originUri']: {'apiClass': api['id'] + 'Api', 'apiFile': api['id'].lower() + '_api.dart',
                          'requestClass': api['id'] + 'Request', 'requestFile': api['id'].lower() + '_request.dart'}
        for api in apis}}
    binding = {'id': 'verify', 'action': 'confirm', 'selectedApi': first, 'executionMode': 'sequential', 'steps': [
        {'originUri': origin, 'requestMapping': [{'target': 'mobile', 'source': 'state.mobile'}]}
        for origin in (first, second)]}
    fixed = render_dart([binding], {'apis': apis}, {'localConfig': {}}, sdk=sdk)
    assert first not in fixed and second not in fixed
    assert '.f0123 != true' in fixed and '.flag' not in fixed
    assert "results['A001']" in fixed and "results['A002']" in fixed
    assert 'mobile' in _decoded(fixed)
    assert "'wMobile'" in fixed


def test_debug_kernel_sources_do_not_include_sdk_metadata_comments(tmp_path):
    path = tmp_path / 'packages/sdk/lib/api.dart'
    path.parent.mkdir(parents=True)
    path.write_text("// originUri: /security/getSmsCode\n"
                    "/* original request field: anonymousToken */\n"
                    "final url = 'https://example.test';\nfinal regex = r'//';\n")
    sdk = {'packagePath': 'packages/sdk'}
    assert strip_flutter_sdk_comments(tmp_path, sdk) == [path]
    assert 'getSmsCode' not in path.read_text() and 'anonymousToken' not in path.read_text()
    assert "'https://example.test'" in path.read_text() and "r'//'" in path.read_text()
    assert sdk['compatibilityMigrations'][0]['reason'] == 'remove_metadata_from_debug_kernel_sources'
    manifest = {'apis': [{'originUri': '/security/getSmsCode'}]}
    verify_flutter_sdk_paths(tmp_path, sdk, manifest)
    path.write_text(path.read_text() + '// repair restored /security/getSmsCode\n')
    with pytest.raises(ValueError, match='original API paths'):
        verify_flutter_sdk_paths(tmp_path, sdk, manifest)
