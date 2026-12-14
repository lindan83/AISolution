"""Deterministic logging-template tests without provider initialization."""
import ast
from pathlib import Path
import re
from typing import Any, Dict
import unittest


def load_logging_templates():
    source = Path(__file__).with_name("api_sdk_generator.py")
    tree = ast.parse(source.read_text(encoding="utf-8"))
    names = {
        "kt_api_logging_config", "java_api_logging_config", "dart_api_logging_config",
        "api_class_name", "upper", "to_snake", "dart_file", "kt_api_logger",
        "kt_root_path",
    }
    nodes = []
    for node in tree.body:
        if isinstance(node, ast.FunctionDef) and node.name in names:
            nodes.append(node)
        elif isinstance(node, ast.ClassDef) and node.name == "SdkGenerateConfig":
            nodes.append(node)
        elif isinstance(node, ast.ClassDef) and node.name == "ApiSdkGeneratorClient":
            nodes.append(ast.ClassDef(
                name=node.name, bases=[], keywords=[], decorator_list=[],
                body=[method for method in node.body
                      if isinstance(method, ast.FunctionDef) and (
                          method.name == "_usage" or method.name.startswith("_patch_kotlin_")
                          or method.name in {"_normalize_kotlin_logging_files", "_kotlin_balanced_end", "_kotlin_crypto_pipeline_content"}
                      )],
            ))
    namespace = {"re": re, "Any": Any, "Dict": Dict}
    module = ast.fix_missing_locations(ast.Module(body=nodes, type_ignores=[]))
    exec(compile(module, str(source), "exec"), namespace)
    return namespace


class SdkLoggingTemplateTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.templates = load_logging_templates()

    def config(self, language):
        return self.templates["SdkGenerateConfig"](
            language, "http", "json", "demo", "1", "com.example.api", "1",
        )

    def test_lambda_constructor_and_positional_request_use_defined_logging_values(self):
        source = '''class SdkApiClient(
    loggingConfig: SdkApiLoggingConfig = SdkApiLoggingConfig(),
    requestHeadersProvider: () -> Map<String, String> = { emptyMap() }
) {
    fun execute(api: ApiDefinition, originalRequestBody: ByteArray) {
        val finalBody = encrypt(originalRequestBody)
        val url = resolveUrl(api.obfuscatedUri)
        apiLogger.logNetworkRequest(api, url, headers, outgoingBody)
        val response = transport.execute(HttpRequest(url, headers.toMap(), finalBody))
    }
}'''
        fix = self.templates['ApiSdkGeneratorClient']._patch_kotlin_sdk_api_client_logging
        fixed = fix(source)
        self.assertIn('private val apiLogger = SdkApiLogger(loggingConfig)', fixed)
        self.assertNotIn('outgoingBody', fixed)
        self.assertIn('apiLogger.logNetworkRequest(api, url, headers, finalBody)', fixed)
        self.assertEqual(fixed, fix(fixed))

    def test_sdk_logging_imports_and_decoded_body_call_are_normalized(self):
        source = '''package com.example.api
import com.example.api.generated.SdkApiLogger
import com.example.api.generated.SdkApiLoggingLevel
import com.example.api.generated.SdkApiLoggingConfig
class SdkApiClient(loggingConfig: SdkApiLoggingConfig) {
    fun decode(api: ApiDefinition, response: HttpResponse): ByteArray {
        val decrypted = cryptoPipeline.decrypt(response.body, response.headers)
        logResponseBody(api, decrypted)
        return decrypted
    }
}'''
        fix = self.templates['ApiSdkGeneratorClient']._patch_kotlin_sdk_api_client_logging
        fixed = fix(source)
        self.assertNotIn('generated.SdkApiLogger', fixed)
        self.assertNotIn('generated.SdkApiLoggingConfig', fixed)
        self.assertNotIn('generated.SdkApiLoggingLevel', fixed)
        self.assertIn('apiLogger.logDecodedResponseBody(api, decrypted)', fixed)
        self.assertEqual(fixed, fix(fixed))

    def test_agent_decoded_logging_migration_is_not_business_loss(self):
        import app_binding_code_generator as generator
        name = 'app/src/main/java/sample/api/SdkApiClient.kt'
        before = b'''package sample.api
class SdkApiClient {
    fun decode(api: ApiDefinition, response: HttpResponse): ByteArray {
        val decrypted = cryptoPipeline.decrypt(response.body, response.headers)
        logResponseBody(api, decrypted)
        return decrypted
    }
}'''
        after = before.replace(b'logResponseBody(api, decrypted)', b'apiLogger.logDecodedResponseBody(api, decrypted)')
        self.assertEqual([], generator.build_repair_patch_rejections({name: before}, {name: after}))
        removed = before.replace(b'logResponseBody(api, decrypted)', b'')
        self.assertTrue(generator.build_repair_patch_rejections({name: before}, {name: removed}))

    def test_prepared_request_logging_migration_preserves_data_and_guard(self):
        from common_utils import normalize_kotlin_sdk_logging_references as normalize
        import app_binding_code_generator as generator
        name = 'app/src/main/java/sample/api/SdkApiClient.kt'
        source = '''package sample.api
class SdkApiClient {
    fun send() {
        apiLogger.logRequestData(api, encodedValue)
        val prepared = prepareRequest(api, encodedValue)
        logRequest(api, prepared.headers, encodedValue, prepared.body)
    }
}'''
        expected = source.replace('logRequest(api, prepared.headers, encodedValue, prepared.body)',
                                  'apiLogger.logNetworkRequest(api, resolveUrl(api.obfuscatedUri), prepared.headers, prepared.body)')
        self.assertEqual(expected, normalize(source))
        self.assertEqual(expected, normalize(expected))
        self.assertEqual([], generator.build_repair_patch_rejections({name: source.encode()}, {name: expected.encode()}))
        multiline = expected.replace('apiLogger.logNetworkRequest(api, resolveUrl(api.obfuscatedUri), prepared.headers, prepared.body)',
                                    'apiLogger.logNetworkRequest(\n            api,\n            resolveUrl(api.obfuscatedUri),\n            prepared.headers,\n            prepared.body\n        )')
        self.assertEqual([], generator.build_repair_patch_rejections({name: source.encode()}, {name: multiline.encode()}))
        for unsafe in (expected.replace('resolveUrl(api.obfuscatedUri)', 'resolveUrl(other.obfuscatedUri)'),
                       expected.replace('prepared.headers', 'other.headers'),
                       expected.replace('logRequestData(api, encodedValue)', 'logRequestData(api, other)'),
                       expected.replace('prepared.body)', 'other.body)'),
                       expected.replace('        apiLogger.logRequestData(api, encodedValue)\n', ''),
                       expected.replace('apiLogger.logNetworkRequest(api, resolveUrl(api.obfuscatedUri), prepared.headers, prepared.body)', '')):
            self.assertTrue(generator.build_repair_patch_rejections({name: source.encode()}, {name: unsafe.encode()}))
        unproven = source.replace('logRequestData(api, encodedValue)', 'logRequestData(api, other)')
        self.assertEqual(unproven, normalize(unproven))

    def test_header_merge_normalization_preserves_linked_hash_map_contract(self):
        import runpy
        helpers = runpy.run_path(str(Path(__file__).parent / 'tests/test_sdk_session_headers.py'))
        load_generator, config = helpers['load_generator'], helpers['config']
        from common_utils import normalize_kotlin_sdk_request_headers_contract
        g = load_generator()
        fix = g['ApiSdkGeneratorClient']._fix_request_headers_provider
        source = '''package com.example.api
class SdkApiClient(val baseUrl: String = "") {
    private fun buildBaseHeaders(api: ApiDefinition): LinkedHashMap<String, String> {
        val headers = linkedMapOf<String, String>()
        headers.putAll(api.defaultHeaders)
        return headers
    }
}'''
        fixed = fix(source, 'SdkApiClient.kt', config(g, 'kotlin'))
        self.assertIn('mergeRequestHeaders(defaults: Map<String, String>): LinkedHashMap<String, String>', fixed)
        legacy = fixed.replace('mergeRequestHeaders(defaults: Map<String, String>): LinkedHashMap',
                               'mergeRequestHeaders(defaults: Map<String, String>): MutableMap')
        self.assertEqual(fixed, normalize_kotlin_sdk_request_headers_contract(legacy))
        self.assertEqual(fixed, fix(legacy, 'SdkApiClient.kt', config(g, 'kotlin')))
        self.assertEqual(fixed, fix(fixed, 'SdkApiClient.kt', config(g, 'kotlin')))
        import app_binding_code_generator as generator
        import os
        import tempfile
        scratch = Path(os.environ.get('TMPDIR') or tempfile.gettempdir()) / 'ai-gen-code' / 'scratch'
        scratch.mkdir(parents=True, exist_ok=True)
        with tempfile.TemporaryDirectory(dir=scratch) as folder:
            project = Path(folder)
            path = project / 'app/src/main/java/com/example/api/SdkApiClient.kt'
            path.parent.mkdir(parents=True)
            path.write_text(legacy)
            generator.apply_level1_build_fixes(project, 'com.example')
            self.assertIn('mergeRequestHeaders(defaults: Map<String, String>): LinkedHashMap<String, String>', path.read_text())

    def test_three_argument_logging_and_early_return_preserve_behavior(self):
        from common_utils import normalize_kotlin_sdk_logging_references
        source = '''package sample.api
class SdkApiClient {
    fun execute(api: ApiDefinition, logBody: Any?) {
        logRequest(api, headers, logBody)
        apiLogger.logNetworkRequest(api, url, headers, finalBody)
    }
    fun decode() {
        val dataValue = envelopeMap[api.responseDataKey]
        return responseDecoder(dataValue)
        val baseResponse = BaseResponse(code, msg, dataValue)
        if (baseResponse.code != "0000") { throw SdkBusinessException(baseResponse.code, baseResponse.msg) }
        return responseDecoder(baseResponse.data)
    }
}'''
        result = normalize_kotlin_sdk_logging_references(source)
        self.assertIn('apiLogger.logRequestData(api, logBody)', result)
        self.assertNotIn('return responseDecoder(dataValue)', result)
        self.assertIn('throw SdkBusinessException', result)
        self.assertEqual(result, normalize_kotlin_sdk_logging_references(result))

    def test_android_default_loggers_use_logcat(self):
        for language, name in (("kotlin", "kt_api_logging_config"),
                               ("java", "java_api_logging_config")):
            with self.subTest(language=language):
                content = self.templates[name](self.config(language))
                self.assertIn("android.util.Log", content)
                self.assertIn('Log.d("ApiSdk", message)', content)
                self.assertNotIn("println", content)

    def test_usage_examples_match_android_logger_defaults(self):
        for language in ("kotlin", "java"):
            with self.subTest(language=language):
                content = self.templates["ApiSdkGeneratorClient"]._usage(
                    {}, self.config(language),
                )["files"][0]["content"]
                self.assertIn('Log.d("ApiSdk", message)', content)
                self.assertIn("android.util.Log.d", content)
                self.assertNotIn("message -> println(message)", content)
                self.assertNotIn("System.out::println", content)

    def test_kotlin_entry_uses_caller_logging_config(self):
        source = '''class NetworkUtils private constructor(val apiClient: SdkApiClient) {
    companion object {
        fun create(
            baseUrl: String = "https://example.com",
            okHttpClient: OkHttpClient = OkHttpClient(),
            loggingConfig: SdkApiLoggingConfig = SdkApiLoggingConfig(),
            loggingEnabled: Boolean = true,
            logLevel: SdkApiLogLevel = SdkApiLogLevel.BODY,
            logger: SdkApiLogger = SdkApiLogger { message -> println(message) }
        ): NetworkUtils {
            val loggingConfig = SdkApiLoggingConfig(enabled = loggingEnabled, level = logLevel, logger = logger)
            return NetworkUtils(SdkApiClient(baseUrl, OkHttpTransport(okHttpClient), GsonJsonCodec()))
        }
    }
}'''
        fix = self.templates["ApiSdkGeneratorClient"]._patch_kotlin_network_utils_logging
        fixed = fix(source)
        self.assertNotIn("val loggingConfig", fixed)
        self.assertNotIn("loggingEnabled", fixed)
        self.assertIn("loggingConfig = loggingConfig", fixed)
        self.assertEqual(fixed, fix(fixed))

    def test_kotlin_object_factory_returns_client_without_class_declaration(self):
        source = '''object NetworkUtils {
    fun create(baseUrl: String = "https://example.com"): SdkApiClient {
        return SdkApiClient(baseUrl, OkHttpTransport(OkHttpClient()), GsonJsonCodec())
    }
}'''
        fix = self.templates["ApiSdkGeneratorClient"]._patch_kotlin_network_utils_logging
        fixed = fix(source)
        self.assertIn(
            "loggingConfig: SdkApiLoggingConfig = SdkApiLoggingConfig()", fixed,
        )
        self.assertIn("loggingConfig = loggingConfig", fixed)
        self.assertIn("): SdkApiClient", fixed)
        self.assertNotIn("return NetworkUtils(", fixed)
        self.assertEqual(fixed, fix(fixed))

    def test_kotlin_factory_without_explicit_return_type_is_not_rewritten(self):
        source = '''fun create() {
    consume(SdkApiClient())
}'''
        fix = self.templates["ApiSdkGeneratorClient"]._patch_kotlin_network_utils_logging
        self.assertEqual(source, fix(source))

    def test_kotlin_client_migrates_legacy_logging_without_undefined_bytes(self):
        source = '''class SdkApiClient(
    loggingConfig: SdkApiLoggingConfig = SdkApiLoggingConfig()
) {
    private val logger = SdkApiLogDispatcher(loggingConfig)
    fun call(api: ApiDefinition, request: Any) {
        val encodedValue = requestEncoder(request)
        val originalBody = jsonValueEncoder.encode(encodedValue)
        val envelopeMap = jsonCodec.fromJson(response.body.toString(Charsets.UTF_8))
    }
    fun execute(api: ApiDefinition, originalBody: ByteArray) {
        headers.putAll(api.defaultHeaders)
        logger.request(api.obfuscatedUri, headers, outgoingBody)
        logger.response(api.obfuscatedUri, httpResponse.statusCode, httpResponse.headers, httpResponse.body)
        responseBody = cryptoPipeline.decrypt(responseBody, httpResponse.headers)
    }
}'''
        fix = self.templates["ApiSdkGeneratorClient"]._patch_kotlin_sdk_api_client_logging
        fixed = fix(source)
        self.assertNotIn("SdkApiLogDispatcher", fixed)
        self.assertNotIn("rawRequestBody", fixed)
        for call in ("logCallStart", "logRequestData", "logNetworkRequest", "logNetworkResponse", "logResponseEnvelope", "logDecodedResponseBody"):
            self.assertIn("apiLogger." + call, fixed)
        self.assertEqual(fixed, fix(fixed))

    def test_integration_runtime_uses_only_defined_logging_methods(self):
        source = '''class SdkApiClient(loggingConfig: SdkApiLoggingConfig) {
    private val logger = SdkApiLogger(loggingConfig)
    fun execute(api: ApiDefinition, rawBody: ByteArray) {
        headers.putAll(api.defaultHeaders)
        logger.log(SdkApiLoggingLevel.BASIC, "request")
        logRequest(api, headers, requestLogValue)
        val response = transport.execute(HttpRequest())
        logger.log(SdkApiLoggingLevel.HEADERS, "response")
        logResponseBody(api, envelopeMap)
    }
    private fun logRequest(api: ApiDefinition, headers: Map<String, String>, requestValue: Any?) {
        logger.log(SdkApiLoggingLevel.BODY, SdkApiLoggingMetadata.mapRequestBody(api.obfuscatedUri, requestValue))
    }
    private fun logResponseBody(api: ApiDefinition, envelopeMap: Map<String, Any?>) {
        logger.log(SdkApiLoggingLevel.BODY, SdkApiLoggingMetadata.mapResponseBody(api.obfuscatedUri, envelopeMap))
    }
}'''
        fix = self.templates["ApiSdkGeneratorClient"]._patch_kotlin_sdk_api_client_logging
        fixed = fix(source)
        for unsupported in ("logger.log(", "mapRequestBody", "mapResponseBody", "rawRequestBody"):
            self.assertNotIn(unsupported, fixed)
        self.assertIn("apiLogger.logNetworkRequest", fixed)
        self.assertIn("apiLogger.logNetworkResponse(api, response.headers, response.body)", fixed)
        self.assertEqual(fixed, fix(fixed))

    def test_kotlin_logging_types_have_one_deterministic_owner(self):
        config = self.config("kotlin")
        files = [
            {"path": "src/main/java/com/example/api/Mixed.kt", "content": '''package com.example.api
fun interface SdkApiLogger { fun log(message: String) }
class SdkApiLoggingConfig(val enabled: Boolean = true)
class UnrelatedType
'''},
            {"path": "src/main/java/com/example/api/SdkApiLoggingConfig.kt", "content": "class SdkApiLoggingConfig"},
        ]
        normalize = getattr(self.templates["ApiSdkGeneratorClient"], "_normalize_kotlin_logging_files", None)
        self.assertIsNotNone(normalize, "Missing deterministic logging ownership normalization")
        normalize(files, config)
        content = "\n".join(item["content"] for item in files)
        self.assertEqual(len(re.findall(r"\bclass SdkApiLogger\b", content)), 1)
        self.assertEqual(len(re.findall(r"\bclass SdkApiLoggingConfig\b", content)), 1)
        self.assertNotIn("fun interface SdkApiLogger", content)
        self.assertIn("class UnrelatedType", content)
        original = [dict(item) for item in files]
        normalize(files, config)
        self.assertEqual(original, files)

    def test_regenerated_plain_body_client_matches_logging_contract(self):
        source = (Path(__file__).parent / "tests/fixtures/kotlin_plain_body_client.kt").read_text()
        fix = self.templates["ApiSdkGeneratorClient"]._patch_kotlin_sdk_api_client_logging
        fixed = fix(source)
        for obsolete in ("rawRequestBody", "headers, requestBody)", "originUriByObfuscatedUri", "showReqKeysByUri", "logRequestBody(api,", "mapLoggingKeys"):
            self.assertNotIn(obsolete, fixed)
        self.assertIn('logRawRequestBody(api, "beforeCrypto", plainBody)', fixed)
        self.assertIn("logNetworkRequest(api, requestUrl, headers, finalBody)", fixed)
        self.assertIn("logDecodedResponseBody", fixed)
        self.assertEqual(fixed.count("apiLogger.logResponseEnvelope(api, envelopeMap)"), 2)
        self.assertEqual(fixed, fix(fixed))

    def test_legacy_logger_method_variants_are_removed(self):
        source = (Path(__file__).parent / "tests/fixtures/kotlin_legacy_logger_client.kt").read_text()
        fix = self.templates["ApiSdkGeneratorClient"]._patch_kotlin_sdk_api_client_logging
        fixed = fix(source)
        self.assertNotRegex(fixed, r"(?<!\w)logger\.")
        self.assertEqual(fixed.count("apiLogger.logNetworkRequest("), 1)
        self.assertEqual(fixed.count("apiLogger.logNetworkResponse("), 1)
        self.assertEqual(fixed, fix(fixed))

    def test_dart_logger_keeps_print(self):
        content = self.templates["dart_api_logging_config"]()
        self.assertIn("(logger ?? print)(message)", content)
        self.assertNotIn("android.util.Log", content)
        usage = self.templates["ApiSdkGeneratorClient"]._usage(
            {}, self.config("dart"),
        )["files"][0]["content"]
        self.assertIn("logger: (message) => print(message)", usage)


if __name__ == "__main__":
    unittest.main()
