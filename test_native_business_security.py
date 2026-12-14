import re
import shutil
import subprocess
from pathlib import Path

import pytest

from app_modules_integration_2.protocol_literals import (
    protect_protocol_literals, verify_protocol_literals,
)


def _decoded_values(source):
    pattern = r'px\((\d+), (?:new int\[\] \{([^}]*)\}|intArrayOf\(([^)]*)\))\)'
    values = []
    for match in re.finditer(pattern, source):
        salt = int(match[1])
        numbers = match[2] if match[2] is not None else match[3]
        values.append(bytes(int(n) ^ ((salt + i * 31) & 255)
                            for i, n in enumerate(numbers.split(',') if numbers.strip() else [])).decode())
    return values


@pytest.mark.parametrize('language', ['java', 'kotlin'])
def test_business_templates_hide_literals_without_changing_protocol(language):
    suffix = 'java' if language == 'java' else 'kt'
    template = Path(f'app_modules_integration_2/resources/android_business_port.{suffix}.txt').read_text()
    replacements = {'PACKAGE': 'sample', 'SDK_PACKAGE': 'sdk', 'SDK_NAME': 'Client', 'CLIENT': 'sdk.client',
                    'COUNTRY': '"234"', 'REGISTER_API': '"A003"', 'PROFILE_API': '"A004"'}
    for key, value in {'ACTIONS': ('case "otp": return operation(context, values, "auth.otp.send", "A001", "A002", strings());',
                                  '"otp" -> operation(context, values, "auth.otp.send", "A001", "A002", mapOf())'),
                       'SDK_CASES': ('case "A001": return null;', '"A001" -> error("unavailable")'),
                       'SCHEMA': ('case "OpaqueMessage": return strings("w01", "anonymousToken");',
                                  '"OpaqueMessage" -> mapOf("w01" to "anonymousToken")')}.items():
        replacements[key] = value[0 if language == 'java' else 1]
    source = re.sub(r'__(\w+)__', lambda m: replacements[m[1]], template)
    protected = protect_protocol_literals(source, language)
    verify_protocol_literals(protected)
    for field in ('anonymousToken', 'deviceId', 'smsHashCode', 'registerFlag', 'notPasswordReq'):
        assert field not in protected
        assert field in _decoded_values(protected)
    assert '/security/' not in protected and '/user/' not in protected
    assert {'A001', 'A002', 'A003', 'A004', 'w01'} <= set(_decoded_values(protected))
    if language == 'java':
        assert 'switch (role)' not in protected
        assert 'switch (field.getJavaType())' in protected
    else:
        assert 'val mobile' not in protected and 'val seed' not in protected


def test_guard_rejects_plaintext_reintroduced_by_repair():
    for source in ('class X { String value = "/security/getSmsCode"; }',
                   'class X { String value = "anonymousToken"; }',
                   '@Suppress("getSmsCode") class X {}'):
        with pytest.raises(ValueError):
            verify_protocol_literals(source)
    verify_protocol_literals('// "getSmsCode"\n @Suppress("DEPRECATION") class X {}')


def test_java_decoding_and_grouped_switch_branches_execute(tmp_path):
    if not shutil.which('javac') or not shutil.which('java'):
        pytest.skip('Java toolchain unavailable')
    source = '''public class Protected {
        static String dispatch(String id) {
            switch (id) { case "seed": return "/security/initDeviceSeed"; default: return "未知😀"; }
        }
        static String operation(String role) {
            switch (role) { case "sms": case "voice": { return "anonymousToken"; } default: return ""; }
        }
        static String schema(String name) { switch (name) { default: return "\\\\.\\n\\t\\\""; } }
        static String call(String origin) { switch (origin) { case "A001": return "mobile"; default: return ""; } }
    }'''
    protected = protect_protocol_literals(source, 'java')
    file = tmp_path / 'Protected.java'
    file.write_text(protected)
    harness = tmp_path / 'Harness.java'
    harness.write_text('''public class Harness {
        public static void main(String[] args) {
            System.out.println(Protected.dispatch("seed"));
            System.out.println(Protected.dispatch("other"));
            System.out.println(Protected.operation("sms"));
            System.out.println(Protected.operation("voice"));
            System.out.println(Protected.call("A001"));
            if (!Protected.schema("any").equals("\\\\.\\n\\t\\\"")) throw new AssertionError();
        }
    }''')
    subprocess.run(['javac', str(file), str(harness)], check=True, capture_output=True)
    result = subprocess.run(['java', '-cp', str(tmp_path), 'Harness'], check=True, capture_output=True, text=True)
    assert result.stdout.splitlines() == ['/security/initDeviceSeed', '未知😀', 'anonymousToken', 'anonymousToken', 'mobile']
    bytecode = (tmp_path / 'Protected.class').read_bytes()
    assert b'initDeviceSeed' not in bytecode and b'anonymousToken' not in bytecode


@pytest.mark.parametrize('language', ['java', 'kotlin'])
def test_native_generator_routes_through_sdk_ids(tmp_path, monkeypatch, language):
    from app_modules_integration_2 import native_business_ports as native
    from app_modules_integration_2 import app_binding_code_generator as generator

    path = tmp_path / ('Builder2Business.java' if language == 'java' else 'Builder2Business.kt')
    monkeypatch.setattr(native, '_read_input', lambda *args: (path, 'sample'))
    monkeypatch.setattr(generator, 'infer_network_utils_client_expression', lambda *args: 'Client.create().apiClient')
    actions = [{'id': 'send', 'authenticationRole': 'otpDelivery', 'execution': 'host_callback', 'triggerKind': 'callback'},
               {'id': 'verify', 'authenticationRole': 'otpVerification', 'execution': 'host_callback', 'triggerKind': 'callback'}]
    monkeypatch.setattr(native, 'framework2_actions', lambda *args: actions)
    endpoints = {origin: {'id': f'A{index:03d}', 'originUri': origin,
                         '_protobufRequest': {'class': 'sdk.OpaqueRequest'},
                         '_protobufResponse': {'class': 'sdk.OpaqueResponse'}}
                 for index, origin in enumerate(dict.fromkeys(sum((list(origins) for origins in native._AUTH.values()), [])))}
    monkeypatch.setattr(native, '_operation', lambda key, *args: ([endpoints[origin] for origin in native._AUTH[key]], {}))
    monkeypatch.setattr(native, 'protobuf_contracts', lambda *args: {
        'OpaqueRequest': {'class': 'sdk.OpaqueRequest', 'fields': {'anonymousToken': {'wire': 'w01', 'type': 'string'}}},
        'OpaqueResponse': {'class': 'sdk.OpaqueResponse', 'fields': {'code': {'wire': 'w02', 'type': 'string'}}},
    })
    manifest = {'namespace': 'sample', native.KEY: {'calls': {'send': 'Page', 'verify': 'Page'}}}
    report = native.wire_native_business(tmp_path, manifest, {'packageName': 'sdk', 'sdkName': 'Client', 'apis': []}, language)
    assert len(report['wired']) == 2 and not report['unresolved']
    source = path.read_text()
    decoded = _decoded_values(source)
    assert set(api['id'] for api in endpoints.values()) <= set(decoded)
    assert not any(origin in decoded for origin in endpoints)
    native.verify_native_protocol_protection(tmp_path, report)
    path.write_text(source + '\n// repair\nString broken = "getSmsCode";')
    with pytest.raises(ValueError, match='unprotected'):
        native.verify_native_protocol_protection(tmp_path, report)
