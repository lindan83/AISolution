"""Regression tests for runtime metadata leaks and wire compatibility."""
import json
from pathlib import Path
import tempfile
import unittest
import zipfile
from unittest.mock import patch

from api_sdk import api_sdk_generator as g
from api_sdk.sdk_security import artifact_leaks, source_leaks, without_comments


DOC = {'protocol': 'JSON', 'apis': [{
    'originUri': '/security/initDeviceSeed', 'uri': '/opaque/route',
    'showReqKeys': [{'originalKey': 'deviceId', 'key': 'wire_device', 'keyDesc': 'String'}],
    'showRespKeys': [{'originalKey': 'seedValue', 'key': 'wire_seed', 'keyDesc': 'String'}],
}]}


class SdkSecurityTests(unittest.TestCase):
    def config(self, language):
        return g.SdkGenerateConfig(language, 'http' if language == 'dart' else 'okhttp',
                                   'json' if language == 'dart' else 'gson', 'demo', '1',
                                   'com.example.api', '1', verify_build=False)

    def test_comments_allowed_but_inline_code_is_checked(self):
        self.assertEqual([], source_leaks(DOC, [{'path': 'lib/a.dart', 'content':
            '/* originUri: /security/initDeviceSeed */\n// originalKey: deviceId\nclass Safe {}'}]))
        self.assertTrue(source_leaks(DOC, [{'path': 'lib/a.dart', 'content':
            '/* docs */ final value = "/security/initDeviceSeed"; // comment'}]))

    def test_urls_are_not_stripped_as_comments(self):
        code = 'final url = "https://host/security/initDeviceSeed";'
        self.assertEqual(code, without_comments(code))
        self.assertTrue(source_leaks(DOC, [{'path': 'lib/a.dart', 'content': code}]))

    def test_no_logging_metadata_exception(self):
        for path in ('lib/generated/sdk_api_logging_metadata.dart',
                     'src/main/java/example/generated/SdkApiLoggingMetadata.kt',
                     'src/main/java/example/generated/SdkApiLoggingMetadata.java'):
            with self.subTest(path=path):
                self.assertTrue(source_leaks(DOC, [{'path': path, 'content':
                    'const originalKey = "deviceId"; const originUri = "/security/initDeviceSeed";'}]))

    def test_resources_cannot_hide_developer_docs(self):
        content = 'originUri: /security/initDeviceSeed'
        self.assertEqual([], source_leaks(DOC, [{'path': 'USAGE.md', 'content': content}]))
        for path in ('assets/USAGE.md', 'src/main/res/raw/api.json'):
            self.assertTrue(source_leaks(DOC, [{'path': path, 'content': content}]))

    def test_registry_names_are_opaque_and_stable(self):
        name = g.api_class_name(DOC['apis'][0]['originUri'])
        self.assertEqual(name, g.api_class_name(DOC['apis'][0]['originUri']))
        self.assertNotIn('seed', name.lower())
        self.assertNotEqual(name, g.api_class_name('/user/updateContactList'))
        for language in ('kotlin', 'java', 'dart'):
            layer = g.ApiSdkGeneratorClient(None)._generate_layer(DOC, self.config(language))
            self.assertEqual([], source_leaks(DOC, layer['files']))
            self.assertFalse(any('logging_metadata' in f['path'] or 'LoggingMetadata' in f['path'] for f in layer['files']))

    def test_loggers_never_contain_original_name_helpers(self):
        for content in (g.kt_api_logger(self.config('kotlin')),
                        g.java_api_logger(self.config('java')), g.dart_api_logger('DemoSdk')):
            for name in ('originUri', 'originKey', 'originalKey', 'SdkApiLoggingMetadata'):
                self.assertNotIn(name, content)
            self.assertIn('response.body.protobuf', content)
            self.assertIn('[REDACTED]', content)

    def test_dart_json_helpers_use_wire_keys(self):
        tree = g.build_request_tree(DOC['apis'][0])
        analyzer = g.EntityAnalyzer()
        analyzer.analyze(tree, 'DemoRequest')
        entity = analyzer.entities['DemoRequest']
        source = g.dart_entity(entity)
        self.assertNotIn('deviceId', source)
        self.assertIn("'wire_device'", source)
        self.assertIn(g.sdk_field_name('deviceId'), source)
        adapter = g.dart_encode_object('request', tree, '')
        self.assertIn("'wire_device'", adapter)
        self.assertIn('request.' + g.sdk_field_name('deviceId'), adapter)

    def test_nested_fields_and_manifest_use_same_symbols(self):
        api = dict(DOC['apis'][0], showReqKeys=[
            {'originalKey': 'profile.deviceId', 'key': 'wire_parent.wire_child', 'keyDesc': 'String'}])
        tree = g.build_request_tree(api)
        parent = next(iter(tree.children.values()))
        child = next(iter(parent.children.values()))
        self.assertEqual(g.sdk_field_name('profile'), parent.name)
        self.assertEqual(g.sdk_field_name('deviceId'), child.name)
        fields = g._manifest_fields(api['showReqKeys'])
        self.assertEqual(parent.name + '.' + child.name, fields[0]['sdkPath'])
        self.assertEqual('profile.deviceId', fields[0]['path'])

    def test_special_type_overrides_happen_before_renaming(self):
        api = {'originUri': '/credit/getResult', 'showRespKeys': [
            {'originalKey': 'extraInfo', 'key': 'wire_extra', 'keyDesc': 'Object'},
            {'originalKey': 'extraInfo.detail', 'key': 'wire_extra.wire_detail', 'keyDesc': 'String'}]}
        child = next(iter(g.build_response_tree(api).children.values()))
        self.assertEqual('String', child.raw_type)
        self.assertEqual({}, child.children)

    def test_missing_wire_keys_use_original_transport_names_in_all_languages(self):
        api = dict(DOC['apis'][0], showReqKeys=[{'originalKey': 'deviceId', 'keyDesc': 'String'}],
                   showRespKeys=[{'originalKey': 'seedValue', 'key': '', 'keyDesc': 'String'}])
        doc = {'protocol': 'JSON', 'apis': [api]}
        normalized = g.resolve_field_wire_keys(doc)
        self.assertNotIn('key', api['showReqKeys'][0])
        self.assertEqual('deviceId', normalized['apis'][0]['showReqKeys'][0]['key'])
        for language in ('java', 'kotlin', 'dart'):
            with self.subTest(language=language):
                files = g.ApiSdkGeneratorClient(None)._generate_layer(doc, self.config(language))['files']
                self.assertEqual([], source_leaks(doc, files))
                entity = next(f['content'] for f in files if 'entity/' in f['path'] and 'request' in f['path'].lower())
                self.assertIn(g.sdk_field_name('deviceId'), entity)
                adapter = next(f['content'] for f in files if 'adapters' in f['path'].lower())
                self.assertIn('deviceId', adapter)
                self.assertIn('seedValue', adapter)
                self.assertEqual('deviceId', g._manifest_fields(api['showReqKeys'])[0]['obfuscatedPath'])

    def test_multipart_properties_are_opaque_but_wire_keys_unchanged(self):
        api = {'showReqKeys': [
            {'originalKey': 'idCardVideo', 'key': 'wire_file', 'keyDesc': 'File'},
            {'originalKey': 'videoType', 'key': 'wire_type', 'keyDesc': 'String'}]}
        name, wire, fields = g.multipart_field_keys(api)
        self.assertEqual(g.sdk_field_name('idCardVideo'), name)
        self.assertEqual('wire_file', wire)
        self.assertEqual([(g.sdk_field_name('videoType'), 'wire_type')], fields)

    def test_missing_empty_null_keys_and_explicit_keys_share_one_resolution(self):
        fields = [{'originalKey': 'missing'}, {'originalKey': 'empty', 'key': ''},
                  {'originalKey': 'nullable', 'key': None},
                  {'originalKey': 'whitespace', 'key': '  '},
                  {'originalKey': 'keep', 'key': 'wire_keep'}]
        self.assertEqual(['missing', 'empty', 'nullable', 'whitespace', 'wire_keep'],
                         [g.wire_key(f) for f in fields])
        nodes = g.parse_fields(fields)
        self.assertEqual(['missing', 'empty', 'nullable', 'whitespace', 'wire_keep'], [n.key for n in nodes])

    def test_full_runtime_generation_with_fallbacks_in_three_languages(self):
        api = dict(DOC['apis'][0], showReqKeys=[{'originalKey': 'deviceId', 'keyDesc': 'String'}])
        doc = {'protocol': 'JSON', 'apis': [api],
               'headersMapping': {'wire_custom': 'pxgw_customization_extra_headers'}}
        for language in ('java', 'kotlin', 'dart'):
            with self.subTest(language=language):
                config = self.config(language)
                if language == 'kotlin':
                    config.http_library = 'retrofit'
                result = g.ApiSdkGeneratorClient(None).generate_sdk(doc, config, write_to_disk=False)
                self.assertEqual([], source_leaks(doc, result['files']))
                self.assertFalse(any('LoggingMetadata' in f['path'] or 'logging_metadata' in f['path']
                                     for f in result['files']))

    def test_archive_scan_covers_dex_native_and_bundled_metadata(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / 'app.aab'
            with zipfile.ZipFile(path, 'w', compression=zipfile.ZIP_DEFLATED) as archive:
                archive.writestr('base/dex/classes.dex', b'dex\0originUri\0')
                archive.writestr('base/lib/arm64-v8a/libapp.so', b'ELF\0initDeviceSeed\0')
                archive.writestr('base/assets/api.json', json.dumps(DOC))
                archive.writestr('base/resources.pb', 'originalKey'.encode('utf-16-le'))
            entries = {hit['entry'] for hit in artifact_leaks(path, DOC)}
            self.assertEqual({'base/dex/classes.dex', 'base/lib/arm64-v8a/libapp.so',
                              'base/assets/api.json', 'base/resources.pb'}, entries)
            with zipfile.ZipFile(path, 'w') as archive:
                archive.writestr('classes.dex', b'dex\0/opaque/route\0wire_device\0')
            self.assertEqual([], artifact_leaks(path, DOC))

    def test_escaped_literals_and_source_filenames_are_checked(self):
        self.assertTrue(source_leaks(DOC, [{'path': 'lib/a.dart', 'content':
            r'const label = "origin\u0055ri";'}]))
        self.assertTrue(source_leaks(DOC, [{'path': 'proto/security_init_device_seed.proto',
                                            'content': 'syntax = "proto3";'}]))

    def test_generic_library_name_hits_stay_visible_and_strict_mode_can_fail(self):
        from api_sdk.sdk_security import artifact_findings
        doc = {'apis': [{'originUri': '/credit/getResult'}, {'originUri': '/security/register'}]}
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / 'app.apk'
            with zipfile.ZipFile(path, 'w') as archive:
                archive.writestr('classes.dex', b'kotlinx.coroutines.SelectBuilderImpl$getResult$1\0register\0')
            self.assertEqual([], artifact_leaks(path, doc))
            self.assertEqual({'getResult', 'register'},
                             {h['term'] for h in artifact_findings(path, doc)['ambiguousNameHits']})
            self.assertEqual(2, len(artifact_leaks(path, doc, strict_names=True)))
            with zipfile.ZipFile(path, 'w') as archive:
                archive.writestr('classes.dex', b'/credit/getResult\0SecurityRegisterApi\0')
            self.assertEqual({'/credit/getResult', 'SecurityRegister'},
                             {h['term'] for h in artifact_leaks(path, doc)})

    def test_versioned_proto_comment_matching_survives_opaque_api_names(self):
        api = {'originUri': '/loan/generateLoanSettlementCertificateV3',
               'reqProtoMainType': 'LoanGenerateLoanSettlementCertificateV3ReqMain',
               'respProtoMainType': '', 'protoSource':
               '// LoanGenerateLoanSettlementCertificateReqMain\nmessage OpaqueRequest {}'}
        self.assertEqual(('OpaqueRequest', 'ByteArray'),
                         g.protobuf_req_resp_types(api, g.api_class_name(api['originUri'])))

    def test_compiler_generated_files_are_validated_before_success(self):
        from api_sdk import sdk_build
        config = self.config('dart')
        config.repair_rounds = 0
        def compiled(root, *_):
            path = root / 'source/lib/gen/proto/wire.pbjson.dart'
            path.parent.mkdir(parents=True)
            path.write_text('const originalKey = "deviceId";')
            return {'status': 'passed'}
        files = [{'path': 'proto/wire.proto', 'content': 'syntax = "proto3";'}]
        with patch.object(sdk_build, '_compile', side_effect=compiled):
            with self.assertRaisesRegex(g.ApiSdkGeneratorError, 'originalKey'):
                sdk_build.verify_sdk(files, config, {},
                    lambda r: g.ApiSdkGeneratorClient._validate_security(DOC, r))

    def test_kotlin_no_source_success_cannot_pass_output_verification(self):
        from api_sdk.sdk_build import _kotlin_output_evidence
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            source = root / 'source/src/main/kotlin/Probe.kt'
            source.parent.mkdir(parents=True)
            source.write_text('package demo\nclass SdkProbe\nobject Registry\n')
            classes = root / 'sdk/build/classes'
            classes.mkdir(parents=True)
            (classes / 'Unrelated.class').write_bytes(b'\xca\xfe\xba\xbe')
            self.assertEqual(['Registry', 'SdkProbe'], _kotlin_output_evidence(root)['missingTypes'])
            for name in ('Registry', 'SdkProbe'):
                (classes / (name + '.class')).write_bytes(b'\xca\xfe\xba\xbe')
            self.assertEqual([], _kotlin_output_evidence(root)['missingTypes'])

    def test_legacy_kotlin_callback_optin_and_empty_list_are_compile_safe(self):
        config = self.config('kotlin')
        source = 'package sample\nclass OkHttpTransport { fun callback() { continuation.tryResume(value) } }'
        fix = g.ApiSdkGeneratorClient._fix_kotlin_okhttp_4_12_transport
        fixed = fix(source, 'OkHttpTransport.kt', config)
        self.assertEqual(fixed, fix(fixed, 'OkHttpTransport.kt', config))
        self.assertIn('@OptIn(kotlinx.coroutines.InternalCoroutinesApi::class)', fixed)
        self.assertIn('continuation.tryResume(value)', fixed)
        self.assertEqual('emptyList<String>()', g.kt_list_literal([]))


if __name__ == '__main__':
    unittest.main()
