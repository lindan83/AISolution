import json
from types import SimpleNamespace

import pytest

from api_sdk.api_sdk_generator import (
    ApiSdkGeneratorClient,
    ApiSdkGeneratorError,
    MULTIPART_PROTOCOL,
    SdkGenerateConfig,
    default_accept_language,
    protobuf_req_resp_types,
)


def test_kotlin_multipart_normalization_preserves_field_references():
    source = '''
class SdkApiClient {
    suspend fun <Resp> callMultipart(
        api: ApiDefinition,
        file: File,
        fileFieldName: String,
        fields: Map<String, Any?>,
        responseDecoder: (Any?) -> Resp
    ): Resp {
        require(fileFieldName !in fields)
        for ((name, value) in fields) {
            addPart(name, value)
        }
        return responseDecoder(null)
    }
    fun unrelated(fields: Map<String, String>) = fields
}
'''
    config = SimpleNamespace(_protocols=[MULTIPART_PROTOCOL])
    normalize = ApiSdkGeneratorClient._fix_multipart_runtime_support
    patched = normalize(source, 'SdkApiClient.kt', config)
    assert 'formFields: Map<String, Any?>' in patched
    assert patched.index('val fields = formFields') < patched.index('require(fileFieldName !in fields)')
    assert 'for ((name, value) in fields)' in patched
    assert 'fun unrelated(fields: Map<String, String>)' in patched
    assert normalize(patched, 'SdkApiClient.kt', config) == patched


BASE = "LoanGenerateLoanSettlementCertificateV3"
API = {
    "originUri": "/loan/generateLoanSettlementCertificateV3",
    "uri": "/settlement",
    "protoName": "settlement",
    "reqProtoMainType": BASE + "ReqMain",
    "respProtoMainType": BASE + "RespRespCommon",
    "protoSource": """syntax = "proto2";
// LoanGenerateLoanSettlementCertificateReqMain
message SettlementRequest {}
// LoanGenerateLoanSettlementCertificateRespRespCommon
message SettlementResponse {}
""",
}


def test_verified_dart_protobuf_sources_are_installed_with_sdk(tmp_path, monkeypatch):
    from api_sdk import sdk_build
    from app_modules_integration_2.flutter_utils import install_flutter_api_sdk

    config = SdkGenerateConfig("dart", "dio", "dart_json", "demo", "1", "com.example.api", "1",
                               proto_dart_output="models/wire")
    model = "models/wire/proto/sample"
    files = [
        {"path": "lib/demo.dart", "content": f"export '{model}.pb.dart';"},
        {"path": "lib/sdk_api_client.dart", "content": ""},
        {"path": "proto/sample.proto", "content": 'syntax = "proto3";'},
    ]
    sdk = tmp_path / "sdk"
    manifest_path = sdk / "api_manifest.json"
    host = tmp_path / "host"
    host.mkdir()
    (host / "pubspec.yaml").write_text("name: host\nenvironment:\n  sdk: \">=3.7.0 <4.0.0\"\ndependencies:\n  crypto: any\n")
    ApiSdkGeneratorClient.write_files({"files": files}, sdk / "source")
    manifest_path.write_text(json.dumps({"language": "dart", "sdkName": "Demo"}))
    with pytest.raises(ValueError, match=r"missing 1 generated Protobuf reference"):
        install_flutter_api_sdk(manifest_path, host)
    assert not (host / "packages").exists()

    def compile_sdk(root, _config, _manifest):
        output = root / "source/lib" / model
        output.parent.mkdir(parents=True)
        output.with_suffix(".pb.dart").write_text("export 'sample.pbenum.dart';")
        output.with_suffix(".pbenum.dart").write_text("enum Sample { first }")
        (root / "source/pubspec.yaml").write_text("name: scratch")
        return {"status": "passed"}

    monkeypatch.setattr(sdk_build, "_compile", compile_sdk)
    verified_files, report = sdk_build.verify_sdk(files, config, {}, lambda _: None)
    assert report["status"] == "passed"
    assert {item["path"] for item in verified_files[len(files):]} == {
        f"lib/{model}.pb.dart", f"lib/{model}.pbenum.dart",
    }
    ApiSdkGeneratorClient.write_files({"files": verified_files}, sdk / "source")
    installed = install_flutter_api_sdk(manifest_path, host)
    assert (host / installed["packagePath"] / "lib" / f"{model}.pbenum.dart").is_file()


def test_kotlin_generates_api_for_versioned_endpoint_reusing_proto_messages():
    config = SdkGenerateConfig("kotlin", "okhttp", "gson", "demo", "1", "com.example.api", "1")
    generated = ApiSdkGeneratorClient(None)._generate_layer({"protocol": "PROTOBUF", "apis": [API]}, config)
    files = {file["path"]: file["content"] for file in generated["files"]}
    kotlin_api = next(content for path, content in files.items() if path.endswith(f"/{BASE}Api.kt"))

    assert "Settlement.SettlementRequest" in kotlin_api
    assert "Settlement.SettlementResponse" in kotlin_api
    assert API["protoSource"] in files["src/main/proto/settlement.proto"]


@pytest.mark.parametrize(("language", "http", "json_lib", "decoder"), [
    ("kotlin", "okhttp", "gson", "parseFrom(bytes)"),
    ("java", "okhttp", "gson", "parseFrom(bytes)"),
    ("dart", "dio", "dart_json", "fromBuffer(bytes)"),
])
def test_protobuf_logging_uses_decoded_result_and_schema_names(language, http, json_lib, decoder):
    from api_sdk.api_sdk_generator import api_logging_maps

    response = API["protoSource"].replace("message SettlementResponse {}", """message SettlementResponse {
  // data
  optional Payload wire_payload = 3;
}
message Payload {
  // registerFlag
  optional bool wire_flag = 1;
}
""")
    api = dict(API, protoSource=response)
    raw = dict(api, uri="/raw", originUri="/captcha/raw", respProtoMainType="",
               reqProtoMainType="CaptchaRawReqMain",
               protoSource="// CaptchaRawReqMain\nmessage RawRequest {}\n", protoName="raw")
    doc = {"protocol": "PROTOBUF", "apis": [api, raw]}
    _, _, response_maps = api_logging_maps(doc)
    names = response_maps["/settlement"]
    assert names["wire_payload"] == names["wirePayload"] == "data"
    assert names["wire_flag"] == "registerFlag"

    config = SdkGenerateConfig(language, http, json_lib, "demo", "1", "com.example.api", "1")
    files = ApiSdkGeneratorClient(None)._generate_layer(doc, config)["files"]
    wrapper, = [file["content"] for file in files if decoder in file["content"] and "SettlementResponse" in file["content"]]
    assert wrapper.index(decoder) < wrapper.index("client.logProtobufResponse")
    raw_wrapper, = [file["content"] for file in files
                    if "class CaptchaRawApi" in file["content"]]
    assert "logProtobufResponse" not in raw_wrapper


@pytest.mark.parametrize(("appid", "language"), [
    ("anchorfin-kenya", "en"),
    ("brand-with-hyphens-congo-kinshasa", "fr"),
    ("brand-angola", "pt"),
    ("brand-unknown", "en"),
    ("brand", "en"),
])
def test_default_header_language_uses_country_suffix(appid, language):
    assert default_accept_language(appid) == language


@pytest.mark.parametrize(("language", "http", "json_lib", "filename", "entry"), [
    ("kotlin", "retrofit", "gson", "SdkDefaultHeaders.kt", '"Accept-Language" to "es"'),
    ("java", "okhttp", "gson", "SdkDefaultHeaders.java", 'put("Accept-Language", "es")'),
    ("dart", "dio", "dart_json", "sdk_default_headers.dart", "'Accept-Language': 'es'"),
])
def test_sdk_emits_real_accept_language_with_other_default_headers(language, http, json_lib, filename, entry):
    config = SdkGenerateConfig(language, http, json_lib, "brand-mexico", "1", "com.example.api", "1")
    doc = {"headersMapping": {"appHeader": "appName", "accept-language": "Accept-Language"}, "apis": []}
    generated = ApiSdkGeneratorClient(None)._generate_layer(doc, config)
    (content,) = (file["content"] for file in generated["files"] if file["path"].endswith("/" + filename))
    assert entry in content
    assert content.lower().count("accept-language") == 1
    assert "appHeader" in content and "<TODO_HEADER_VALUE>" not in content


@pytest.mark.parametrize(("language", "http", "json_lib", "filename", "device_info"), [
    ("kotlin", "retrofit", "gson", "SdkDefaultHeaders.kt", "SdkAppInfoProvider.getAppInfo()"),
    ("java", "okhttp", "gson", "SdkDefaultHeaders.java", "SdkAppInfoProvider.getAppInfo()"),
    ("dart", "dio", "dart_json", "sdk_default_headers.dart", "configureAppInfo"),
])
def test_known_app_headers_keep_vendor_keys_and_read_runtime_identity(language, http, json_lib, filename, device_info):
    config = SdkGenerateConfig(language, http, json_lib, "some-brand-nigeria", "1", "com.example.api", "1")
    doc = {"headersMapping": {
        "wireAppId": "App_id", "wireUnique": "unique_id", "wireName": "App_name",
        "wireVersion": "App_version", "wireMix": "pxgw_header_value_mix_mark",
        "wireUnknown": "appsflyer_id", "wireAuth": "Authorization",
    }, "apis": []}
    files = ApiSdkGeneratorClient(None)._generate_layer(doc, config)["files"]
    content, = (file["content"] for file in files if file["path"].endswith("/" + filename))
    assert device_info in content and "_ng" in content
    assert "wireUnique" in content and "wireVersion" in content and "wireUnknown" in content
    assert any(entry in content for entry in ('"wireMix" to "1"', 'put("wireMix", "1")', "'wireMix': '1'"))
    assert "<TODO_HEADER_VALUE>" not in content and "1.0.0" not in content
    if language != "dart":
        extension = {"kotlin": "kt", "java": "java"}[language]
        provider, = (file["path"] for file in files if "/SdkAppInfoProvider." in file["path"])
        assert provider.endswith(f"/SdkAppInfoProvider.{extension}")
        manifest, = (file["content"] for file in files if file["path"] == "src/main/AndroidManifest.xml")
        assert "com.example.api.SdkAppInfoProvider" in manifest and 'android:exported="false"' in manifest


@pytest.mark.parametrize(("language", "filename", "literal"), [
    ("kotlin", "SdkDefaultHeaders.kt", '"wireUnique" to "<TODO_HEADER_VALUE>"'),
    ("java", "SdkDefaultHeaders.java", 'put("wireUnique", "<TODO_HEADER_VALUE>")'),
    ("dart", "sdk_default_headers.dart", "'wireUnique': '<TODO_HEADER_VALUE>'"),
])
@pytest.mark.parametrize("country", [{}, {"language": "en"}, {"country_code": "NGA"}])
def test_unknown_country_code_preserves_only_unique_id_placeholder(monkeypatch, language, filename, literal, country):
    from api_sdk import api_sdk_generator

    monkeypatch.setattr(api_sdk_generator, "sdk_country_config", lambda _: country)
    config = SdkGenerateConfig(language, "okhttp", "gson", "brand-unknown", "1", "com.example.api", "1")
    doc = {"headersMapping": {
        "wireAppId": "App_id", "wireUnique": "unique_id", "wireUnknown": "appsflyer_id",
    }, "apis": []}
    files = ApiSdkGeneratorClient(None)._generate_layer(doc, config)["files"]
    content, = (file["content"] for file in files if file["path"].endswith("/" + filename))
    assert literal in content
    assert content.count("wireUnique") == 1  # Host metadata must not replace the placeholder.
    assert content.count("<TODO_HEADER_VALUE>") == 1
    assert content.count("wireAppId") == 2


@pytest.mark.parametrize("extension", ["kt", "java"])
def test_integration_registers_either_sdk_provider_once(tmp_path, monkeypatch, extension):
    from app_modules_integration_2 import android_utils, protobuf_bindings
    from app_modules_integration_2.app_binding_code_generator import copy_api_sdk_source_into_android_project

    artifact = tmp_path / "sdk"
    provider = artifact / f"source/src/main/java/com/example/sdk/SdkAppInfoProvider.{extension}"
    provider.parent.mkdir(parents=True)
    provider.write_text("provider source")
    sdk_manifest = artifact / "api_manifest.json"
    sdk_manifest.write_text(json.dumps({"packageName": "com.example.sdk"}))
    app = tmp_path / "app"
    manifest = app / "app/src/main/AndroidManifest.xml"
    manifest.parent.mkdir(parents=True)
    manifest.write_text('<manifest xmlns:android="http://schemas.android.com/apk/res/android">\n'
                        '<application>\n</application>\n</manifest>')
    monkeypatch.setattr(android_utils, "read_android_sdk_dependencies", lambda _: {})
    monkeypatch.setattr(android_utils, "merge_android_sdk_dependencies", lambda *_: None)
    monkeypatch.setattr(protobuf_bindings, "install_protobuf_sources", lambda *_: None)

    for _ in range(2):
        copied = copy_api_sdk_source_into_android_project(sdk_manifest, app)
        assert (copied / "com/example/sdk" / provider.name).read_text() == "provider source"
    assert manifest.read_text().count('android:name="com.example.sdk.SdkAppInfoProvider"') == 1


def test_exact_comment_takes_precedence_and_raw_binary_response_is_preserved():
    api = {
        **API,
        "respProtoMainType": "",
        "protoSource": API["protoSource"] + f"// {BASE}ReqMain\nmessage VersionedRequest {{}}\n",
    }

    assert protobuf_req_resp_types(api, BASE) == ("VersionedRequest", "ByteArray")


@pytest.mark.parametrize("base", [BASE, "AnotherEndpointV3"])
def test_ambiguous_or_unrelated_alias_keeps_resolution_error(base):
    api = {
        **API,
        "reqProtoMainType": base + "ReqMain",
        "protoSource": API["protoSource"]
        + "// LoanGenerateLoanSettlementCertificateReqMain\nmessage OtherRequest {}\n",
    }

    with pytest.raises(ApiSdkGeneratorError, match="Failed to resolve protobuf request message"):
        protobuf_req_resp_types(api, base)
