
# Support direct execution while keeping every project import package-local.
if __package__ in (None, ''):
    import sys as _package_sys
    from pathlib import Path as _PackagePath
    _package_sys.path.insert(0, str(_PackagePath(__file__).resolve().parent.parent))
    __package__ = 'api_sdk'
    _package_sys.modules.setdefault(__package__ + '.' + _PackagePath(__file__).stem,
                                    _package_sys.modules[__name__])

#!/usr/bin/env python3
# -*- coding: utf-8 -*-

import argparse
import copy
import json
import logging
import os
import re
import shutil
from pathlib import Path
from typing import Any, Optional, Dict, List, Set, Tuple
from urllib.parse import unquote, urlsplit, urlunsplit

import requests

from .common_utils import is_valid_java_package_name
from .litellm_provider import LiteLLMProvider
from .llm_provider import LLMProvider
from .llm_request import LLMRequest
from .log_utils import log

SCRIPT_VERSION = "v7"
ACCEPT_LANGUAGE_HEADER = "Accept-Language"
UNRESOLVED_HEADER_VALUE = "<TODO_HEADER_VALUE>"

class SdkGenerateConfig:
    def __init__(
            self,
            language,
            http_library,
            json_library,
            appid,
            app_version,
            package_name,
            version,
            sdk_name="GeneratedNetworkSdk",
            base_url_placeholder="https://api.example.com",
            output_dir="./generated-sdk",
            test_mode: bool = False,
            proto_dart_output="gen",
            request_gzip_enabled=True,
            response_gzip_enabled=True,
            request_predefine_key_enabled=True,
            dependency_declarations=None,
            verify_build=True,
            build_offline=False,
            repair_backend="openhands",
            repair_rounds=2,
            build_timeout_seconds=300,

    ):
        self.language = language
        self.http_library = http_library
        self.json_library = json_library
        self.dependency_declarations = dependency_declarations
        self.verify_build = verify_build
        self.build_offline = build_offline
        self.repair_backend = repair_backend
        self.repair_rounds = repair_rounds
        self.build_timeout_seconds = build_timeout_seconds
        self.appid = appid
        self.app_version = app_version
        self.package_name = package_name
        self.version = version
        self.sdk_name = sdk_name
        self.base_url_placeholder = base_url_placeholder
        self.output_dir = output_dir
        # Dart protobuf generated output directory relative to lib/.
        # Example: protoc --dart_out=lib/gen ./proto/*.proto -> lib/gen/proto/*.pb.dart
        self.proto_dart_output = proto_dart_output
        self.request_gzip_enabled = request_gzip_enabled
        self.response_gzip_enabled = response_gzip_enabled
        self.request_predefine_key_enabled = request_predefine_key_enabled
        self.test_mode = test_mode


def api_output_dir(c: SdkGenerateConfig) -> Path:
    """API 生成产物根目录：<output_dir>/<appid>。"""
    return Path(c.output_dir) / c.appid


def api_source_output_dir(c: SdkGenerateConfig) -> Path:
    """API SDK 源码目录：<output_dir>/<appid>/source。"""
    return api_output_dir(c) / "source"


def wire_key(field: Dict[str, Any]) -> str:
    """Missing server rewrite keys use the original transport key by contract."""
    key = field.get('key')
    return str(key) if key is not None and str(key).strip() else str(field.get('originalKey') or '')


def resolve_field_wire_keys(api_doc: Dict[str, Any]) -> Dict[str, Any]:
    result = copy.deepcopy(api_doc)
    for api in result.get('apis', []):
        for group in ('showReqKeys', 'showRespKeys'):
            for field in api.get(group, []) or []:
                if isinstance(field, dict) and field.get('originalKey'):
                    field['key'] = wire_key(field)
    return result


_FILES_RESPONSE_FORMAT = {
    "type": "json_schema",
    "json_schema": {
        "name": "secure_sdk_runtime_files",
        "strict": True,
        "schema": {
            "type": "object",
            "additionalProperties": False,
            "required": ["files"],
            "properties": {
                "files": {
                    "type": "array",
                    "minItems": 1,
                    "items": {
                        "type": "object",
                        "additionalProperties": False,
                        "required": ["path", "content"],
                        "properties": {
                            "path": {"type": "string"},
                            "content": {"type": "string"},
                        },
                    },
                }
            },
        },
    },
}


class ApiSdkGeneratorError(RuntimeError):
    pass


class FieldMeta:
    def __init__(self, original_key, key, key_desc=""):
        self.original_key = original_key
        self.key = key
        self.key_desc = key_desc


class FieldNode:
    def __init__(self, name, obfuscated_name="", raw_type="Any", children=None):
        self.name = name
        self.obfuscated_name = obfuscated_name
        self.raw_type = raw_type
        self.children = children if children is not None else {}


class EntityField:
    def __init__(self, name, type_name, obfuscated_name, node):
        self.name = name
        self.type_name = type_name
        self.obfuscated_name = obfuscated_name
        self.node = node


class EntityDef:
    def __init__(self, name, fields=None):
        self.name = name
        self.fields = fields if fields is not None else []


PRIMITIVE_TYPES = {
    "String", "Integer", "Int", "Long", "BigDecimal", "Double", "Float",
    "Boolean", "Bool", "Any", "ByteArray", "byte[]", "Bytes", "Uint8List", "Map", "File"
}

UPLOAD_AND_VERIFY_VIDEO_ORIGIN_URI = "/user/uploadAndVerifyVideo"
MULTIPART_PROTOCOL = "MULTIPART"
CREDIT_GET_RESULT_ORIGIN_URI = "/credit/getResult"
LOAN_LIST_ALL_UNPAID_OFF_LOAN_ORIGIN_URI = "/loan/listAllUnpaidOffLoan"
USER_GET_USER_INFO_ORIGIN_URI = "/user/getUserInfo"
USER_UPDATE_JOB_INFO_ORIGIN_URI = "/user/updateJobInfo"
SECURITY_GET_WEB_PAGE_CONTENT_ORIGIN_URI = "/security/getWebPageContent"
CAPTCHA_GET_CAPTCHA_ORIGIN_URI = "/captcha/getCaptcha"
JSON_RESPONSE_BODY_PROTOCOLS = {"JSON", "FORM_WITH_JSON", "FLATTEN_FORM"}
SPECIAL_RESPONSE_FIELD_TYPE_OVERRIDES = {
    CREDIT_GET_RESULT_ORIGIN_URI: {
        "extraInfo": "String",
    },
    LOAN_LIST_ALL_UNPAID_OFF_LOAN_ORIGIN_URI: {
        "fieldsMap": "Map",
        "fieldsMapNew": "Map",
        "fieldsMapSeq": "Map",
        "reduceInterestMap": "Map",
    },
}
SPECIAL_RESPONSE_FIELD_REMOVALS = {
    USER_GET_USER_INFO_ORIGIN_URI: {"CompanyContact"},
}
SPECIAL_REQUEST_FIELD_REMOVALS = {
    USER_UPDATE_JOB_INFO_ORIGIN_URI: {"CompanyContact"},
}


def normalized_origin_uri(value: Any) -> str:
    uri = str(value or "").strip()
    if uri.startswith("/tifi-slice/"):
        return uri[len("/tifi-slice"):]
    return uri


def origin_uri_matches(api: Dict[str, Any], expected_origin_uri: str) -> bool:
    return normalized_origin_uri(api.get("originUri")).strip("/") == expected_origin_uri.strip("/")


def is_upload_and_verify_video_api(api: Dict[str, Any]) -> bool:
    return origin_uri_matches(api, UPLOAD_AND_VERIFY_VIDEO_ORIGIN_URI)


def is_captcha_get_captcha_raw_binary_api(api: Dict[str, Any]) -> bool:
    """图形验证码接口返回原始图片二进制，不生成空响应实体。"""
    return origin_uri_matches(api, CAPTCHA_GET_CAPTCHA_ORIGIN_URI)


def is_util_submit_info_api(api: Dict[str, Any]) -> bool:
    """submitInfo 字段极多，JSON/Form SDK 额外支持混淆 key Map 入参。"""
    return origin_uri_matches(api, "/util/submitInfo")


def raw_binary_response_type(language: str) -> str:
    """返回各目标语言用于图片渲染的原生字节数组类型。"""
    return {
        "kotlin": "ByteArray",
        "java": "byte[]",
        "dart": "Uint8List",
    }[language]


def response_field_type_overrides(api: Dict[str, Any]) -> Dict[str, str]:
    for origin_uri, overrides in SPECIAL_RESPONSE_FIELD_TYPE_OVERRIDES.items():
        if origin_uri_matches(api, origin_uri):
            return overrides
    return {}


def response_field_removals(api: Dict[str, Any]) -> Set[str]:
    for origin_uri, removals in SPECIAL_RESPONSE_FIELD_REMOVALS.items():
        if origin_uri_matches(api, origin_uri):
            return removals
    return set()


def request_field_removals(api: Dict[str, Any]) -> Set[str]:
    for origin_uri, removals in SPECIAL_REQUEST_FIELD_REMOVALS.items():
        if origin_uri_matches(api, origin_uri):
            return removals
    return set()


def add_import_after_package(content: str, import_line: str) -> str:
    """在 package 声明后添加 import，保持幂等。"""
    if import_line in content:
        return content
    lines = content.splitlines()
    insert_index = 0
    for index, line in enumerate(lines):
        if line.startswith("package "):
            insert_index = index + 1
            break
    while insert_index < len(lines) and lines[insert_index].strip() == "":
        insert_index += 1
    lines.insert(insert_index, import_line)
    return "\n".join(lines) + ("\n" if content.endswith("\n") else "")


def app_security_generation_summary(api_doc: Dict[str, Any]) -> str:
    encryption = request_encryption(api_doc)
    algorithms = crypto_algorithms(encryption)
    integrity = encryption.get("dataIntegrity") if isinstance(encryption, dict) else None
    header_mix = encryption.get("headerValueMix") if isinstance(encryption, dict) else None

    data = {
        "requestEncryptionPresent": bool(encryption),
        "algorithms": algorithms,
        "singleAlgorithm": len(algorithms) == 1,
        "dataIntegrityPresent": isinstance(integrity, dict),
        "dataIntegrityAlgorithm": (integrity or {}).get("algorithm") if isinstance(integrity, dict) else None,
        "dataIntegrityBeforeEncrypt": (integrity or {}).get("beforeEncrypt") if isinstance(integrity, dict) else None,
        "headerValueMixPresent": isinstance(header_mix, dict),
        "headerValueMixHeaderCount": len((header_mix or {}).get("headerKeys", [])) if isinstance(header_mix,
                                                                                                 dict) else 0,
    }
    return json.dumps(data, ensure_ascii=False, indent=2)


def app_protocol_generation_summary(api_doc):
    default_protocol = normalize_protocol_value(api_doc.get("protocol", "JSON"))
    protocols = set()
    for api in api_doc.get("apis", []):
        if is_upload_and_verify_video_api(api):
            protocols.add(MULTIPART_PROTOCOL)
        elif should_predefined_key_flatten_api(api_doc, api, default_protocol):
            protocols.add("JSON")
        elif is_protobuf_api(api, default_protocol):
            protocols.add("PROTOBUF")
        else:
            protocols.add(normalize_protocol_value(api.get("protocol") or default_protocol or "JSON"))
    if not protocols:
        protocols.add(default_protocol)

    return json.dumps({
        "protocols": sorted(protocols),
        "singleProtocol": len(protocols) == 1,
        "protocol": sorted(protocols)[0] if len(protocols) == 1 else None,
        "hasProtobuf": "PROTOBUF" in protocols,
    }, ensure_ascii=False, indent=2)


def app_customization_generation_summary(api_doc: Dict[str, Any], c: SdkGenerateConfig) -> str:
    customization = build_request_customization_config(api_doc, c)
    return json.dumps({
        "requestGzipEnabled": bool(c.request_gzip_enabled),
        "responseGzipEnabled": bool(c.response_gzip_enabled),
        "requestPredefineKeyEnabled": bool(c.request_predefine_key_enabled),
        "customizationHeaderName": customization.get("headerName", ""),
        "beforeCryptoContentTypeHeaderName": customization.get("beforeCryptoContentTypeHeaderName", ""),
        "requestGzipUris": customization.get("requestGzipUris", []),
        "responseGzipUris": customization.get("responseGzipUris", []),
        "requestPredefinedKeyUris": customization.get("requestPredefinedKeyUris", []),
        "customizationHeaderValueByUri": customization.get("customizationHeaderValueByUri", {}),
    }, ensure_ascii=False, indent=2)


class ApiSdkGeneratorClient:
    def __init__(self, provider: Optional[LLMProvider], provider_factory=LiteLLMProvider):
        self.provider = provider
        self._provider_factory = provider_factory

    def generate_sdk(
            self,
            api_doc: Dict[str, Any],
            config: SdkGenerateConfig,
            write_to_disk: bool = True,
            upload_to_gitlab: bool = False
    ) -> Dict[str, Any]:
        from .kotlin_runtime_templates import kotlin_runtime_sources, supports_kotlin_runtime
        from .sdk_build import dependency_manifest, verify_sdk

        api_doc = resolve_field_wire_keys(api_doc)
        api_doc = resolve_request_encryption_values(api_doc)
        try:
            protocol_summary = json.loads(app_protocol_generation_summary(api_doc))
            protocols = protocol_summary.get("protocols") or []
            config._protocols = protocols
            config._single_protocol = protocols[0] if len(protocols) == 1 else None
            config._has_raw_binary_api = any(
                is_captcha_get_captcha_raw_binary_api(api)
                for api in api_doc.get("apis", [])
                if isinstance(api, dict)
            )
            config._has_non_protobuf_raw_binary_api = any(
                is_captcha_get_captcha_raw_binary_api(api)
                and not is_protobuf_api(api, api_doc.get("protocol", "JSON"))
                for api in api_doc.get("apis", [])
                if isinstance(api, dict)
            )
            encryption = request_encryption(api_doc)
            config._has_header_value_mix = isinstance(encryption.get("headerValueMix"), dict) if isinstance(encryption,
                                                                                                            dict) else False
            integrity = encryption.get("dataIntegrity") if isinstance(encryption, dict) else None
            config._has_integrity = isinstance(integrity, dict)
            config._integrity_algorithm = str(integrity.get("algorithm") or "") if isinstance(integrity, dict) else ""
            config._integrity_before_encrypt = bool(integrity.get("beforeEncrypt")) if isinstance(integrity,
                                                                                                  dict) else None
            config._crypto_algorithms = crypto_algorithms(encryption)
        except Exception:
            config._protocols = []
            config._single_protocol = None
            config._has_raw_binary_api = False
            config._has_non_protobuf_raw_binary_api = False
            config._has_header_value_mix = False
            config._has_integrity = False
            config._integrity_algorithm = ""
            config._integrity_before_encrypt = None
            config._crypto_algorithms = []

        if config.language not in {"kotlin", "java", "dart"}:
            raise ApiSdkGeneratorError("Only supports java/kotlin/dart")
        if config.repair_backend not in {"none", "openhands"} or config.repair_rounds < 0:
            raise ApiSdkGeneratorError("Invalid SDK build repair configuration")

        files = []
        seen = set()

        if supports_kotlin_runtime(config):
            log("[1/3] Python generating Kotlin Retrofit/Gson runtime...")
            self._append(files, seen, {"files": [
                {"path": kt_root_path(config, name), "content": source}
                for name, source in kotlin_runtime_sources(config, kt_esc(config.base_url_placeholder))
            ]}, config)
        elif config.language in {"java", "dart"}:
            log("[1/3] Python generating secure runtime...")
            self._append(files, seen, self._generate_runtime(api_doc, config), config)
        else:
            log("[1/3] AI generating secure runtime...")
            self._append(files, seen, self._call_ai(self._system_prompt(), self._runtime_prompt(api_doc, config)), config)
            self._complete_ai_runtime(files, seen, api_doc, config)

        log("[2/3] Python generating secure API layer...")
        self._append(files, seen, self._generate_layer(api_doc, config), config)

        log("[3/3] Python generating usage example...")
        self._append(files, seen, self._usage(api_doc, config), config)

        self._ensure_dart_crypto_runtime_files(files, seen, config)

        if config.language == "kotlin":
            self._ensure_kotlin_crypto_runtime_files(files, config)
        self._normalize_kotlin_logging_files(files, config)
        result = {"files": files}
        self._validate_result(api_doc, result, config)

        if write_to_disk:
            output_path = api_output_dir(config)
            source_output_path = api_source_output_dir(config)
            dependencies = dependency_manifest(config, files)
            build_report = {"status": "skipped"}
            if config.verify_build:
                files, build_report = verify_sdk(files, config, dependencies,
                                                 lambda candidate: self._validate_result(api_doc, candidate, config))
                if build_report["status"] != "passed":
                    failure_path = output_path.with_name(output_path.name + ".build_verification_report.json")
                    failure_path.parent.mkdir(parents=True, exist_ok=True)
                    failure_path.write_text(json.dumps(build_report, ensure_ascii=False, indent=2), encoding="utf-8")
                    raise ApiSdkGeneratorError(f"SDK compile verification failed. See {failure_path}")
                result = {"files": files}

            self._publish_output(output_path, source_output_path.name, api_doc, config, result, dependencies, build_report)
            output_path.with_name(output_path.name + ".build_verification_report.json").unlink(missing_ok=True)

            if upload_to_gitlab:
                from .git_utils import upload_file_to_gitlab
                from .common_utils import zip_dir_to_bytes
                success, error, download_url = upload_file_to_gitlab(
                    project_id="1468",
                    file=zip_dir_to_bytes(dir_path=output_path),
                    repo_file_path=f"{config.appid}/{config.appid}_{config.app_version}_v{config.version}.zip"
                )
                if success:
                    log("Upload success! Download from %s" % download_url)
                else:
                    raise ApiSdkGeneratorError(f"SDK upload failed: {error or 'Unknown reason'}")

        if self.provider is not None:
            log(f"Statistics: {self.provider.get_usage()}")
        return result

    @staticmethod
    def _publish_output(output_path, source_name, api_doc, config, result, dependencies, build_report):
        from tempfile import TemporaryDirectory

        output_path.parent.mkdir(parents=True, exist_ok=True)
        with TemporaryDirectory(prefix=f".{output_path.name}-", dir=output_path.parent) as directory:
            staging = Path(directory)
            payload = staging / "payload"
            ApiSdkGeneratorClient.write_files(result, payload / source_name)
            write_api_manifest_file(result, payload)
            write_api_metadata_files(api_doc, config, payload, dependencies=dependencies)
            (payload / "build_verification_report.json").write_text(
                json.dumps(build_report, ensure_ascii=False, indent=2), encoding="utf-8")

            previous = staging / "previous"
            if output_path.exists() or output_path.is_symlink():
                output_path.replace(previous)
            try:
                payload.replace(output_path)
            except OSError:
                if previous.exists() or previous.is_symlink():
                    previous.replace(output_path)
                raise

    def _validate_result(self, api_doc, result, config):
        self.validate_files_json(result)
        self._validate_security(api_doc, result)
        self._validate_protocol_contract(api_doc, result)
        self._validate_protobuf_contract(api_doc, result)
        self._validate_raw_binary_contract(api_doc, result, config)
        self._validate_runtime_unwrap_contract(result)
        self._validate_generated_config_contract(result)
        self._validate_compile_time_security_pruning(api_doc, result)
        self._validate_compile_time_protocol_pruning(api_doc, result)
        self._validate_api_definition_no_header_mix_contract(result)
        self._validate_no_constructor_config_contract(result)
        self._validate_request_customization_contract(api_doc, result, config)
        self._validate_customization_flow_contract(result)
        self._validate_header_map_type_contract(result)
        self._validate_request_headers_provider_contract(result, config)
        self._validate_response_decrypt_key_source_contract(result)
        self._validate_runtime_field_contract(result)
        self._validate_dart_runtime_contract(result)
        self._validate_kotlin_entity_contract(result, config)
        self._validate_kotlin_runtime_no_data_classes(result, config)
        self._validate_kotlin_crypto_processor_locals(result, config)

    def _complete_ai_runtime(self, files, seen, api_doc, config):
        declaration = re.compile(
            r"^[ \t]*(?:(?:public|internal|private|protected|open|abstract|sealed|data|enum|value|fun)\s+)*"
            r"(?:class|object|interface|typealias)\s+(\w+)", re.MULTILINE,
        )
        required = {"ApiProtocol", "ApiDefinition", "BaseResponse", "JsonCodec", "SdkApiClient",
                    "HttpTransport", "HttpRequest", "HttpResponse", "SdkException", "SdkDecodeException",
                    "SdkHttpException", "SdkBusinessException", config.sdk_name}
        runtime_references = (
            "RequestCustomizationProcessor", "RequestBodyGzipProcessor", "ResponseBodyGzipProcessor",
            "OkHttpTransport", "RetrofitHttpTransport", "KtorHttpTransport", "GsonJsonCodec", "MoshiJsonCodec",
        )
        for attempt in range(3):
            declared = set()
            for item in files:
                if item["path"].endswith(".kt"):
                    # Kotlin permits multiple declarations in a single runtime file.
                    content = item["content"]
                    declared.update(declaration.findall(content))
                    required.update(name for name in runtime_references if re.search(rf"\b{name}\s*\(", content))
            missing = required - declared
            if not missing:
                return
            if attempt == 2:
                break
            log("Kotlin runtime missing: " + ", ".join(sorted(missing)))
            allowed = {kt_root_path(config, f"{symbol}.kt") for symbol in missing} - seen
            if not allowed:
                break
            prompt = (self._runtime_prompt(api_doc, config) + "\n\n只补齐以下缺失的 Kotlin 类型。"
                      "每个类型单独返回一个文件，不要重复已有声明。\n缺失类型："
                      + ", ".join(sorted(missing)) + "\n允许路径：" + ", ".join(sorted(allowed))
                      + "\n现有接口及调用方源码：\n" + json.dumps(files, ensure_ascii=False))
            generated = self._call_ai(self._system_prompt(), prompt)
            additions = []
            for item in generated["files"]:
                path = self._normalize_output_path_for_language(item["path"], config)
                if path in allowed:
                    symbol = Path(path).stem
                    definitions = set(declaration.findall(item["content"]))
                    if definitions & required == {symbol} and not definitions & declared:
                        additions.append(item)
                        declared.update(definitions)
            self._append(files, seen, {"files": additions}, config)
        raise ApiSdkGeneratorError("Kotlin runtime missing required types: " + ", ".join(sorted(missing)))

    def _call_ai(self, system: str, prompt: str) -> Dict[str, Any]:
        if self.provider is None:
            self.provider = self._provider_factory()
        req = LLMRequest(
            system=system,
            prompt=prompt,
            response_format=_FILES_RESPONSE_FORMAT,
        )
        text = self.provider.generate(req)
        if not text:
            raise ApiSdkGeneratorError("AI returned empty result")
        return self.parse_ai_response(text)

    @staticmethod
    def _system_prompt() -> str:
        return '''
你是 Android Network SDK 架构师。只返回 JSON，不要 Markdown，不要解释。

返回格式：
{"files":[{"path":"相对路径","content":"完整源码"}]}

安全硬规则：
1. 不允许 Entity 反射序列化。
2. 不允许要求 keep generated.entity。
3. Runtime 中不能保存 originalKey。
4. 不能生成 originalKey -> key 运行时映射。
5. ApiDefinition 不能包含 originUri。
6. originUri、originalKey 元数据及原始路径只能作为源码注释或开发文档出现，禁止运行时日志反向映射。缺少 key 的字段按 originalKey 值作为传输 key，代码属性名称仍然不透明。
7. ApiProtocol 是当前 APP 唯一数据协议的编译期常量/枚举；只允许包含当前 api_doc 实际 protocol，不能包含无关协议，也不能是 GET/POST。
8. Java/Kotlin 源码统一输出 src/main/java。
9. Core Runtime 位于 package_name 根包，不要 .core 或 .runtime。
'''

    @staticmethod
    def _runtime_prompt(api_doc: Dict[str, Any], c: SdkGenerateConfig) -> str:
        raw_binary_requirement = (
            "- api_doc 包含非 PROTOBUF 的 /captcha/getCaptcha，SdkApiClient 必须提供 callRawBinary。"
            "该方法必须复用普通 call 的请求协议编码、请求定制、签名、加密和 gzip 流程，只跳过 JSON "
            "BaseResponse 解包，并在 HTTP 校验、响应 ungzip 和解密后直接返回原始字节。Kotlin 返回 "
            "ByteArray，Java 返回 byte[]，Dart 返回 Uint8List。禁止调用未定义的辅助函数或变量。"
            if getattr(c, "_has_non_protobuf_raw_binary_api", False)
            else "- 当前 api_doc 不需要非 PROTOBUF 的原始二进制调用，不要生成 callRawBinary。"
        )
        return f'''
只生成 Core Runtime，不要生成业务 API / Entity。

language={c.language}
http_library={c.http_library}
json_library={c.json_library}
package_name={c.package_name}
sdk_name={c.sdk_name}
base_url_placeholder={c.base_url_placeholder}
api_count={len(api_doc.get("apis", []))}
request_encryption_compile_time_summary=
{app_security_generation_summary(api_doc)}

protocol_compile_time_summary=
{app_protocol_generation_summary(api_doc)}

request_customization_compile_time_summary=
{app_customization_generation_summary(api_doc, c)}

必须生成：
- ApiProtocol: 只生成 protocol_compile_time_summary.protocols 中列出的实际有效协议；例如 protocol=FLATTEN_FORM 且无压平特例时，只生成 FLATTEN_FORM，不生成 JSON/FORM_WITH_JSON/PROTOBUF/MULTIPART
- ApiDefinition: 必须固定包含且仅使用以下构造参数顺序：
  obfuscatedUri, protocol, defaultHeaders, responseCodeKey, responseMsgKey, responseDataKey
  不允许包含 headerValueMixObfuscatedKeys 参数/字段；如果 Runtime 需要 headerValueMixObfuscatedKeys，必须直接引用全局 SdkRequestEncryptionConfig.headerValueMixObfuscatedKeys / HEADER_VALUE_MIX_OBFUSCATED_KEYS。
  不要给 ApiDefinition 增加 contentType 参数。
- BaseResponse：只表示响应包裹结构，不能依赖反射，可被混淆；必须设计为泛型 BaseResponse<T>，data 支持任意 JSON 可表示类型，不能固定为 Map/Object
- Kotlin Runtime 中 ApiDefinition / HttpRequest / HttpResponse / BaseResponse 禁止使用 data class；使用普通 class + val 构造参数保持不可变。
- SdkBusinessException：业务异常，包含 code 和 msg
- JsonCodec: 只负责 Map <-> JSON
- HttpTransport
- SdkApiClient
{raw_binary_requirement}
- SdkApiLoggingConfig / SdkApiLogger 或等价日志模块：SDK 入口 create 方法必须暴露日志开关和日志级别配置，默认开启 BODY 级别；Kotlin/Java 默认日志接收函数必须使用 android.util.Log.d("ApiSdk", message)，不要使用 println/System.out.println；Dart 保持 print。日志级别必须能控制是否输出 request header、request body、response header、response body。日志只输出混淆 uri 和 wire key 数据。禁止生成原始路径、原始参数名、日志反向映射或原始接口名称常量；原始信息仅可出现在源码注释和不参与打包的开发文档中。
- Kotlin 日志类型由 Python 唯一生成：SdkApiLoggingConfig、SdkApiLoggingLevel、SdkApiLogger。AI 不要声明这些类型，不要生成 SdkApiLogging.kt、SdkApiLogLevel、SdkApiLogDispatcher 或另一套日志接口。直接引用 Python 类型：SdkApiClient 构造参数 loggingConfig: SdkApiLoggingConfig = SdkApiLoggingConfig()，内部持有 SdkApiLogger(loggingConfig)；SDK create 只接收 loggingConfig 并原样传入 SdkApiClient，禁止再接收 loggingEnabled/logLevel/logger 或声明局部 loggingConfig。
- SdkException / SdkHttpException / SdkDecodeException
- 具体 Transport 和 JsonCodec
- SDK 入口类 {c.sdk_name}
- HeaderValueMixer：实现 header value 的 srcChars -> mapChars 映射，找不到字符时保留原字符
- CryptoProcessor / CryptoPipeline 或等价结构：只处理当前 api_doc 实际算法；禁止引用 SdkRequestEncryptionConfig.cryptoAlgorithms，字段名只能是 cryptoCombination；单算法时直接展开，不要循环/when/switch
- IntegritySigner：统一处理 MD5 / SHA-1 / SHA-256 / HmacSHA1 / HmacSHA256
- IntegritySigner：签名/摘要最终输出必须是 Base64 字符串，不允许输出 Hex 字符串。Kotlin/Java 使用 android.util.Base64.encodeToString(bytes, Base64.NO_WRAP)，Dart 使用 dart:convert 的 base64Encode，并使用 package:crypto/crypto.dart 提供 Hmac/sha1/sha256/md5。
- Kotlin 运行时可直接引用 Python 提供的接口：CryptoPipeline().writeRequestKeyHeaders(headers)、IntegritySigner().sign(data)、HeaderValueMixer().applyHeaderValueMix(headers)。在配置了加密算法时，先把算法参数写入可变请求头，再对所选请求头执行映射。只在启用对应功能时引用这些类型。
- Kotlin/Java/Dart 的 XorCryptoProcessor / CaesarCryptoProcessor / VigenereCryptoProcessor 统一使用普通可实例化 class，不使用 object/单例；CryptoPipeline 通过构造参数或字段持有实例，调用处必须先持有 CryptoPipeline 实例，不能把 class 当 object 调用。
- Kotlin XorCryptoProcessor 和 VigenereCryptoProcessor 的 key 参数统一为 String，在处理器内部转换为 UTF-8 bytes；CaesarCryptoProcessor 的 shift 参数统一为 Int。不要生成 ByteArray key 参数后传 String。
- Kotlin/Java/Dart CryptoPipeline.decrypt 的第二个参数必须是响应头 Map，不是响应对象本身：Kotlin 传 httpResponse.headers / response.headers；Java 传 response.getHeaders() / httpResponse.getHeaders()；Dart 传 httpResponse.headers / response.headers。禁止传 HttpResponse/httpResponse/response 对象本身。
- Dart 的 XorCryptoProcessor / CaesarCryptoProcessor / VigenereCryptoProcessor 输出缓冲区必须使用 Uint8List.fromList(input)，禁止使用 List<int>.filled(input.length, 0) 作为输出缓冲区；如果使用 Uint8List.fromList(input)，必须 import dart:typed_data
- RequestCustomizationProcessor / RequestBodyGzipProcessor / ResponseBodyGzipProcessor 或等价独立模块：只处理请求 gzip、响应 gzip 和按接口添加 customization header，不要和签名/加密/默认公共请求头模块耦合。predefined key 压平由 Python 生成的业务 RequestAdapter 确定性展开，不在 Runtime 中读取 schema 解释执行。
- MULTIPART：/user/uploadAndVerifyVideo 是固定 multipart/form-data 文件上传接口，不受 api_doc 全局 protocol 影响；请求体必须按 multipart/form-data 组装，不走 JSON/FORM_WITH_JSON/FLATTEN_FORM/PROTOBUF 编码，也不能把 idCardVideo 当普通 JSON 字段序列化。
- Runtime 如包含 MULTIPART，SdkApiClient 必须提供 callMultipart；callMultipart 接收 fileFieldName、java.io.File/File/Uint8List 或等价文件参数、普通表单字段 Map、responseDecoder，按 multipart/form-data 发送并按 JSON BaseResponse 解包响应。
- Dart Runtime 的二进制 body 类型统一使用 Uint8List，不使用可变推断的 List<int> 作为中间变量类型。


编译期裁剪规则，必须严格遵守：
- api_doc 是当前 APP 的最终配置，不是全量全集。生成 Runtime 时必须把 requestEncryption 当作编译期常量。
- 不要生成“支持所有可能配置”的通用 SDK；只生成当前 api_doc 实际需要的逻辑、常量、占位符、参数和分支。
- 如果 requestEncryption 不存在或为空：
  - 不生成 CryptoProcessor / CryptoPipeline / IntegritySigner / HeaderValueMixer。
  - SdkApiClient 不生成加密、解密、签名、headerValueMix 相关调用。
  - Content-Type 只根据 ApiProtocol 动态设置。
  - 不生成 requestEncryptionEnabled 判断。
- 如果 requestEncryption 存在：
  - SdkApiClient 不需要 if (requestEncryptionEnabled) 判断；直接执行当前 APP 固定的加密链路。
  - Content-Type 固定为 application/octet-stream。
  - 先按协议编码原始 request bytes，再按当前配置签名/加密。
  - 响应也必须按当前配置解密；如果是 protobuf 原始二进制响应，也要先解密再返回 bytes。
- cryptoCombination:
  - 如果 api_doc.requestEncryption.cryptoCombination 存在，严格按它的顺序生成。
  - 如果 cryptoCombination 不存在，表示只存在一种加密算法；只根据 requestEncryption 中实际存在的 xor / caesar / vigenere 生成算法列表。
  - 例如只有 xor 时，只生成 XOR 处理器和 XOR 配置；不要生成 CAESAR / VIGENERE 的处理器、常量、占位符、header、分支；CryptoPipeline 中直接执行 XOR，不要 for/when/switch 遍历算法列表。
- headerValueMix:
  - 只有 api_doc.requestEncryption.headerValueMix 存在时才生成 HeaderValueMixer、applyHeaderValueMix、headerValueMixSrcChars、headerValueMixMapChars、headerValueMixObfuscatedKeys。
  - 如果 headerValueMix 不存在，不生成任何 header value mix 相关代码。
  - 如果 headerValueMix 存在，srcChars/mapChars 只能由 Python 生成到 SdkRequestEncryptionConfig.headerValueMixSrcChars/headerValueMixMapChars；Runtime、HeaderValueMixer、SdkApiClient、SDK 入口类都必须引用 SdkRequestEncryptionConfig 的字段，禁止自己硬编码任何 srcChars/mapChars 字符串。
- dataIntegrity:
  - 只有 api_doc.requestEncryption.dataIntegrity 存在时才生成签名逻辑、signHeader、integrityKey、integrityBeforeEncrypt。
  - 如果 dataIntegrity 不存在，不生成 IntegritySigner、applyIntegrity、signHeader、algorithm/key 占位符或判断。
  - 如果 dataIntegrity.algorithm 是固定值，例如 MD5，则生成专用 sign(data) 实现，不要生成 algorithm 参数、when/switch 多算法分支、未使用的 HMAC 函数。
  - 如果 algorithm 是 HmacSHA1/HmacSHA256，才生成 HMAC secret/key 相关逻辑；MD5/SHA-1/SHA-256 不需要 secret 参数。
  - 不管是摘要算法还是 HMAC 算法，sign 返回值都必须是原始 digest/HMAC bytes 的 Base64 字符串；禁止生成 toHex、Locale、%02x、hexEncode。
- 不允许生成与当前 APP 配置无关的 TODO 占位符。
  - 例如没有 caesar 时，不允许出现 TODO_CAESAR_SHIFT。
  - 没有 vigenere 时，不允许出现 TODO_VIGENERE_KEY。
  - 没有 headerValueMix 时，不允许出现 TODO_HEADER_MIX_SRC_CHARS / TODO_HEADER_MIX_MAP_CHARS。
  - 没有 dataIntegrity 时，不允许出现 TODO_INTEGRITY_SIGN_HEADER / TODO_INTEGRITY_ALGORITHM。
- 本项目通常一个 api_doc 只会有一种 protocol；但 predefinedKeyJsonSchemaMap 命中的 JSON/FORM_WITH_JSON/FLATTEN_FORM 压平接口必须按 JSON 作为额外有效协议处理。必须按 protocol_compile_time_summary.protocols 做编译期裁剪。
- 不允许保留当前 APP 有效协议集合之外的协议实现、编码函数、call 函数、when/switch 分支或 ApiProtocol 枚举值。
- ApiProtocol 只能包含当前 APP 实际有效协议：
  - protocol=JSON：只生成 JSON。
  - protocol=FLATTEN_FORM 且无压平特例：只生成 FLATTEN_FORM。
  - protocol=FORM_WITH_JSON 且无压平特例：只生成 FORM_WITH_JSON。
  - protocol=PROTOBUF 且无压平特例：只生成 PROTOBUF。
  - predefinedKeyJsonSchemaMap 命中的 JSON/FORM_WITH_JSON/FLATTEN_FORM 接口：该接口的 ApiDefinition.protocol 固定为 JSON，不受 api_doc protocol 字段影响。
  - /user/uploadAndVerifyVideo：该接口的 ApiDefinition.protocol 固定为 MULTIPART，不受 api_doc protocol 字段影响。
- 如果 protocol_compile_time_summary 只有一个有效协议，SdkApiClient 中 encodeRequestBody 不允许按 protocol 做 when/switch/if 多分支判断。
  - JSON：直接 JSON 编码。
  - FLATTEN_FORM：直接 flatten form 编码。
  - FORM_WITH_JSON：直接 form-with-json 编码。
  - PROTOBUF：不生成 Map call，只生成 callProtobuf。
  - MULTIPART：不生成 Map request call，只生成 callMultipart。
- 如果 predefinedKeyJsonSchemaMap 让有效协议同时包含 JSON 和 FORM_WITH_JSON/FLATTEN_FORM，SdkApiClient 允许按 ApiDefinition.protocol 在有效协议集合内选择编码，但禁止包含无效协议分支。
- 如果当前有效协议集合不包含 PROTOBUF：
  - 不生成 callProtobuf。
  - 不生成 protobuf encode/decode 扩展点。
  - 不生成 “Use callProtobuf for PROTOBUF api” 这种无关错误分支。
- 如果当前有效协议集合只有 PROTOBUF：
  - 不生成 Map<String, Any?> requestEncoder / responseDecoder 的 call。
  - 不生成 JSON/form request body encoder。
- 如果当前 protocol 是 FLATTEN_FORM：
  - 不生成 JSON encodeRequestBody 分支。
  - 不生成 FORM_WITH_JSON 分支。
  - 不生成 PROTOBUF 分支。
- 如果当前 protocol 是 FORM_WITH_JSON：
  - 不生成 JSON encodeRequestBody 分支。
  - 不生成 FLATTEN_FORM 分支。
  - 不生成 PROTOBUF 分支。
- 如果当前 protocol 是 JSON：
  - 不生成 FLATTEN_FORM / FORM_WITH_JSON / PROTOBUF 分支。


- 需要检查所有安全相关 if / when / switch / enum / processor / helper：
  - 不允许生成“未来可能用到”的安全算法分支。
  - 不允许生成当前配置不存在的算法处理器类。
  - 不允许生成当前配置不存在的算法枚举值。
  - 不允许生成当前配置不存在的 header 常量。
  - 不允许生成当前配置不存在的占位值。
  - 不允许生成当前配置不存在的 helper 函数。
- 如果当前 APP 只有 xor：
  - CryptoAlgorithm 只能包含 XOR / xor。
  - CryptoPipeline 只能执行 XOR。
  - 不允许出现 CAESAR、VIGENERE、CaesarCryptoProcessor、VigenereCryptoProcessor、caesarShift、vigenereKey、parseShift。
- 如果当前 APP 没有 headerValueMix：
  - 不允许出现 HeaderValueMixer、applyHeaderValueMix、headerValueMix、mixChars、srcChars/mapChars 相关运行时代码。
- 如果当前 APP 没有 dataIntegrity：
  - 不允许出现 IntegritySigner、applyIntegrity、integrityAlgorithm、integritySignHeader、integrityBeforeEncrypt、Hmac、MessageDigest 签名相关代码。
- 如果当前 APP dataIntegrity.algorithm 是 MD5：
  - sign 函数不允许接收 algorithm 参数。
  - 不允许出现 when/switch 判断 SHA-1 / SHA-256 / HmacSHA1 / HmacSHA256。
  - 不允许出现 secret 参数和 hmac 函数。
- 如果当前 APP dataIntegrity.algorithm 是 HmacSHA256：
  - 只生成 HmacSHA256 分支，不生成 MD5/SHA-1/SHA-256/HmacSHA1 分支。
- 如果 dataIntegrity.beforeEncrypt=true：
  - 只生成加密前签名逻辑。
  - 不生成 applyIntegrityAfterEncrypt 函数。
  - 不生成 integrityBeforeEncrypt 运行时 if 判断。
  - 不生成 !integrityBeforeEncrypt 分支。
- 如果 dataIntegrity.beforeEncrypt=false：
  - 只生成加密后签名逻辑。
  - 不生成 applyIntegrityBeforeEncrypt 函数。
  - 不生成 integrityBeforeEncrypt 运行时 if 判断。
  - 不生成 integrityBeforeEncrypt=true 分支。
- 如果 requestEncryption 存在：
  - 不允许出现 requestEncryptionEnabled 运行时 if 判断。
  - 允许保留常量 requestEncryptionEnabled=true 仅用于 Definition/配置兼容，但 SdkApiClient 不应根据它分支。
- 如果 requestEncryption 不存在：
  - 不允许出现 requestEncryptionEnabled、CryptoPipeline、CryptoProcessor、IntegritySigner、HeaderValueMixer、application/octet-stream 加密分支。


重要字段契约，必须严格按 language 使用对应命名，不能混用：

Kotlin 字段名：
- SdkDefaultHeaders.headers
- SdkRequestEncryptionConfig.requestEncryptionEnabled
- SdkRequestEncryptionConfig.xorKey
- SdkRequestEncryptionConfig.caesarShift
- SdkRequestEncryptionConfig.vigenereKey
- SdkRequestEncryptionConfig.headerValueMixObfuscatedKeys
- SdkRequestEncryptionConfig.integrityEnabled
- SdkRequestEncryptionConfig.integrityAlgorithm
- SdkRequestEncryptionConfig.integrityKey
- SdkRequestEncryptionConfig.integritySignHeader
- SdkRequestEncryptionConfig.integrityBeforeEncrypt

Java Caesar 处理器要求：
- CaesarCryptoProcessor 不能实现为 encrypt(byte[] input, Object keyOrShift) 后内部 parse。
- 推荐实现为：
  public byte[] encrypt(byte[] input, int shift)
  public byte[] decrypt(byte[] input, int shift)
- CryptoPipeline 根据 CryptoAlgorithm.CAESAR 分支调用，并传入 SdkRequestEncryptionConfig.CAESAR_SHIFT；响应解密时从响应头读取 shift 字符串后可在 Pipeline 层 Integer.parseInt，再传 int 给 CaesarCryptoProcessor。
- SdkRequestEncryptionConfig.CAESAR_SHIFT 是 Integer，调用前需要判空；为空则不启用 CAESAR。

Java 字段名：
- SdkDefaultHeaders.HEADERS
- SdkRequestEncryptionConfig.REQUEST_ENCRYPTION_ENABLED
- SdkRequestEncryptionConfig.XOR_KEY
- SdkRequestEncryptionConfig.CAESAR_SHIFT
- SdkRequestEncryptionConfig.VIGENERE_KEY
- SdkRequestEncryptionConfig.HEADER_VALUE_MIX_OBFUSCATED_KEYS
- SdkRequestEncryptionConfig.INTEGRITY_ENABLED
- SdkRequestEncryptionConfig.INTEGRITY_ALGORITHM
- SdkRequestEncryptionConfig.INTEGRITY_KEY
- SdkRequestEncryptionConfig.INTEGRITY_SIGN_HEADER
- SdkRequestEncryptionConfig.INTEGRITY_BEFORE_ENCRYPT

Dart 字段名：
- SdkDefaultHeaders.headers
- SdkRequestEncryptionConfig.requestEncryptionEnabled
- SdkRequestEncryptionConfig.xorKey
- SdkRequestEncryptionConfig.caesarShift
- SdkRequestEncryptionConfig.vigenereKey
- SdkRequestEncryptionConfig.headerValueMixObfuscatedKeys
- SdkRequestEncryptionConfig.integrityEnabled
- SdkRequestEncryptionConfig.integrityAlgorithm
- SdkRequestEncryptionConfig.integrityKey
- SdkRequestEncryptionConfig.integritySignHeader
- SdkRequestEncryptionConfig.integrityBeforeEncrypt

通用禁止项：
- 禁止引用 SdkDefaultHeaders.values。
- 禁止引用 SdkRequestEncryptionConfig.enabled。
- 禁止引用 xorEnabled / caesarEnabled / vigenereEnabled / headerValueMixEnabled。
- 禁止引用 integritySecret。
- Kotlin/Dart 不能引用 Java 风格大写常量，例如 INTEGRITY_ENABLED / HEADERS / VIGENERE_KEY。
- Java 不能引用 Kotlin/Dart 风格小写字段，例如 integrityEnabled / headers / vigenereKey。
- xor 是否启用：判断对应语言的 xorKey 是否非空。
- caesar 是否启用：判断对应语言的 caesarShift 是否非 null。
- vigenere 是否启用：判断对应语言的 vigenereKey 是否非空。
- headerValueMix 是否启用：判断对应语言的 headerValueMixObfuscatedKeys 是否非空。
- integrity 签名 secret：
  - 如果 integrityAlgorithm 是 HmacSHA1 / HmacSHA256，使用对应语言的 integrityKey。
  - 如果 integrityAlgorithm 是 MD5 / SHA-1 / SHA-256，secret 传 null，不要把 integrityKey 当 secret 使用。
- integrity 是否启用：使用对应语言的 integrityEnabled / INTEGRITY_ENABLED。

重要约束：
- Kotlin/Dart: CryptoAlgorithm 由 Python 生成在 SdkRequestEncryptionConfig 文件中。
- Java: CryptoAlgorithm 必须由 Python 生成在独立文件 CryptoAlgorithm.java 中，并声明为 public enum。
- Runtime 不能再额外生成 CryptoAlgorithm.kt / CryptoAlgorithm.java / crypto_algorithm.dart。
- Runtime 如果需要引用算法枚举，必须 import/use generated 包中的 CryptoAlgorithm。
- CaesarCryptoProcessor 的 shift 参数必须是 Int/int 类型，不允许用 String/Object 再 parse。
- CaesarCryptoProcessor.encrypt(input, shift) 和 decrypt(input, shift) 的第二个参数必须是 Int/int。
- Java CaesarCryptoProcessor 必须直接接收 int shift，例如：
  byte[] encrypt(byte[] input, int shift)
  byte[] decrypt(byte[] input, int shift)
- Java CryptoPipeline 在遇到 CryptoAlgorithm.CAESAR 时，必须传 SdkRequestEncryptionConfig.CAESAR_SHIFT 的 int 值。
- Java CaesarCryptoProcessor 内部不允许生成 parseShift()、Integer.parseInt(...)、String keyOrShift、Object keyOrShift；但 CryptoPipeline 从响应头读取 caesar shift 时允许 Integer.parseInt(responseHeaderValue)。
- 如果为了统一接口必须使用 Object 参数，也必须在 Pipeline 层转换后调用 CaesarCryptoProcessor.encrypt(input, intShift)，不能让 CaesarCryptoProcessor 内部解析 String。

新增响应解包规则，必须严格遵守：
后端实际返回的是混淆后的包裹结构，例如：
{{"yetpqk":"0000","kpchtr":"success","whnwhv":{{}}}}
其中 responseCodeKey / responseMsgKey / responseDataKey 来自 ApiDefinition。

必须区分 HTTP 状态码和业务 code：
1. HTTP 状态码不在 200..299：抛 SdkHttpException，不能抛 SdkBusinessException。
2. HTTP 状态码在 200..299：继续解析响应 body。
3. 响应 body 先解析为 envelopeMap，即完整响应 Map。
4. 使用 envelopeMap[api.responseCodeKey] 读取业务 code。
5. 使用 envelopeMap[api.responseMsgKey] 读取业务 msg。
6. 如果业务 code != "0000"，抛 SdkBusinessException(code, msg)。
7. 如果业务 code == "0000"，使用 envelopeMap[api.responseDataKey] 读取 data。
8. data 必须设计为任意类型，允许 Map/Object、List、String、int、double、bool、null 等任意 JSON 可表示类型。
9. BaseResponse.data 不能声明为 Map/Object 固定类型，必须使用泛型：
   - Kotlin: class BaseResponse<T>(val code: String, val msg: String, val data: T?)
   - Java: final class BaseResponse<T> {{ private T data; ... }}
   - Dart: class BaseResponse<T> {{ final T? data; ... }}
10. Runtime 解包后不应该因为 data 类型不是 Map 而抛异常。
11. Runtime 只负责 BaseResponse/envelope 解包，不负责把 data 转为具体业务类型。
12. code == "0000" 后必须把 dataValue 原样传入 responseDecoder，由各 API adapter 处理 Map/List/String/int/double/bool/null。
13. 禁止在 Runtime 中对非 Map dataValue 直接强转为 Resp；List<dynamic>/List<Map> 不能安全强转为 List<Model>。
14. 禁止把完整 envelopeMap 传入 responseDecoder。
15. Adapter::fromObfuscatedMap 的入参语义永远是 data 部分，不是完整响应包裹结构。
16. Adapter 必须额外提供 fromObfuscatedData / listFromObfuscatedData 这类入口，用于处理顶层 data 是 Map、List 或 null 的情况。

伪代码必须等价于：
val envelopeMap = jsonCodec.fromJson(responseBody)
val code = envelopeMap[api.responseCodeKey]?.toString()
val msg = envelopeMap[api.responseMsgKey]?.toString()
if (code != "0000") throw SdkBusinessException(code ?: "", msg ?: "")
val dataValue = envelopeMap[api.responseDataKey]
return responseDecoder(dataValue)

新增请求头规则：
api_doc.headersMapping 是 Map，格式为 {{混淆后的header名称: 真实header名称}}。
生成代码时必须遍历 headersMapping 的每一对键值对。
默认请求头必须生成到全局单例/全局对象中，所有 ApiDefinition.defaultHeaders 都引用这个全局对象，不能在每个接口 Definition 中重复内联 header map。
ApiDefinition.defaultHeaders 引用 Python 生成的默认头，使用混淆 key。APP 身份字段在统一发请求时从宿主安装信息合并。
pxgw_before_crypto_content_type 不允许进入 SdkDefaultHeaders；Runtime 必须使用 SdkRequestCustomizationConfig.beforeCryptoContentTypeHeaderName / BEFORE_CRYPTO_CONTENT_TYPE_HEADER_NAME 按接口动态设置。
requestEncryption 中 xor/caesar/vigenere 所需的 keyHeader/shiftHeader 也必须加入默认请求头，值使用占位符。
dataIntegrity.signHeader 的值必须由 Runtime 动态计算，不能写固定占位符。
发起请求时必须把 defaultHeaders 加入请求头。
不要在 Runtime 中保存真实 header 名称，也不要把真实 header 名称写入源码。

新增 Content-Type 规则，必须严格遵守：
- 如果 api_doc 中存在 requestEncryption 且不为空，表示请求体最终会被加密为 bytes。
- 此时请求头 Content-Type 必须固定设置为 application/octet-stream。
- 加密请求不能再使用 application/json / application/x-www-form-urlencoded / application/x-protobuf。
- pxgw_before_crypto_content_type 的真实含义是加密前原始请求 Content-Type；如果 headersMapping 中存在该真实 header，对 requestPredefinedKeyUris 命中的压平接口必须设置为 application/json，其他接口按各自 ApiProtocol 设置原始 content-type。
- 如果 api_doc 中不存在 requestEncryption 或为空，才根据 ApiProtocol 动态设置：
  - JSON -> application/json
  - FLATTEN_FORM / FORM_WITH_JSON -> application/x-www-form-urlencoded
  - PROTOBUF -> application/x-protobuf
  - FORM_WITH_JSON -> application/x-www-form-urlencoded
  - PROTOBUF -> application/x-protobuf
- Content-Type 的设置必须发生在请求发送前，并且加密场景优先级最高。

新增请求体编码规则，不能影响已经稳定的 JSON：
- JSON：保持现有稳定实现不变，请求 Map 直接编码为 JSON bytes。
- FLATTEN_FORM：响应仍然是 JSON；请求 Map 需要压平成 application/x-www-form-urlencoded 字符串。
  - 对象字段使用点号连接：c.d=1
  - List 使用下标：b[0]=1
  - List<Object> 组合使用：e[0].f=1、e[0].g[0]=1
  - 示例：{{"a":"1","b":["1"],"c":{{"d":"1"}},"e":[{{"f":"1","g":["1"]}}]}}
    -> a=1&b[0]=1&c.d=1&e[0].f=1&e[0].g[0]=1
  - key/value 必须做 URL encode，分隔符使用 &。
- FORM_WITH_JSON：响应仍然是 JSON；请求 Map 不压平顶层字段。
  - 顶层简单值直接 key=value。
  - 顶层 Object/List 转成紧凑 JSON 字符串后作为 value。
  - 示例：{{"a":"1","b":{{"c":"2"}},"d":[{{"e":1}}]}}
    -> a=1&b={{"c":"2"}}&d=[{{"e":1}}]
  - key/value 必须做 URL encode，分隔符使用 &。
- PROTOBUF：使用 application/x-protobuf。
  - 只有单个 API 自身 protocol 明确为 PROTOBUF/PB，或者该 API 包含 protoSource/protoName 时，该 API 才走 protobuf 链路。
  - proto 文件由 Python 脚本根据 api.protoSource 确定性生成，AI 不需要生成 proto 文件。
  - Python 会把 protoSource 中的 ${{packageName}} 替换为 config.package_name。
  - Python 会从 reqProtoMainType/respProtoMainType 对应注释后的 message 声明解析真实请求/响应 message 类型。
  - Kotlin/Java PROTOBUF Api 必须 import protoName 对应的外层类，并用 Outer.Message 引用真实 message 类型，例如 Suepbmdkqswni.Bhiofhilgezbqlsbhddbbzfk，而不是直接 import message 名称，也不是 reqProtoMainType 注释名。
  - protobuf message 类由客户端项目的 protobuf 插件根据脚本生成的 .proto 文件生成，脚本不能生成 protobuf entity。
  - PROTOBUF 不走 JSON/form 的 entity adapter，不生成 RequestAdapter/ResponseAdapter。
  - PROTOBUF 请求体由已有 proto Request 对象序列化为 bytes。
  - PROTOBUF 响应体通常由已有 proto Response 类从 bytes 解析。
  - 只有 respProtoMainType 为空时，才表示服务端直接返回原始二进制数据，例如图片验证码；此时 Api 响应类型应为 ByteArray / byte[] / Uint8List，不解析 protobuf message。
  - 如果 respProtoMainType 不为空，即使 Api 源码中出现 byte[]/ByteArray，也不能把它误判为原始二进制响应，因为 protobuf parseFrom 本身也会使用 bytes。
  - 原始二进制响应也必须完整执行响应流程：HTTP 2xx 校验 -> 如启用加密则先解密 response bytes -> 返回解密后的 bytes。
  - PROTOBUF 响应不做 JSON BaseResponse 解包，不读取 responseMapping.renameBodyKeys。
  - HTTP 非 2xx 仍抛 SdkHttpException。
  - 如果启用 requestEncryption，仍然遵守签名/加密/解密流程：先把 protobuf request 编码为 bytes，再签名/加密；响应先解密，再交给 protobuf Response 解析。
- 加密场景：先按 ApiProtocol 生成原始请求 bytes，再进行签名/加密，最终 Content-Type 固定 application/octet-stream。

新增 requestEncryption 规则：
Python 会在 generated 包/目录下生成唯一的 SdkRequestEncryptionConfig，Runtime 必须引用它。
Runtime 不允许再生成另一个 SdkRequestEncryptionConfig，不允许在 network/root/runtime 包下生成同名类。
Runtime 不允许生成 SdkGlobalHeaders；默认请求头只允许使用 Python 生成的 SdkDefaultHeaders。
SDK create 和 SdkApiClient 必须接收 requestHeadersProvider（Kotlin: () -> Map<String, String>，默认 {{ emptyMap() }}）。
Kotlin SdkApiClient 必须提供 setRequestHeadersProvider(provider: () -> Map<String, String>)，供已有 client 配置。
只在一个共享 mergeRequestHeaders(defaults) helper 内调用 provider 一次，每次请求重新获取，禁止缓存会话或修改静态 map。
所有普通/protobuf/raw/multipart transport 路径先合并 defaults 和 provider，再执行 headerValueMix；动态 header 大小写不敏感覆盖默认值。
Authorization 默认头必须排除；名称引用 SdkDefaultHeaders.authorizationHeaderName（Java AUTHORIZATION_HEADER_NAME）。
空 token 不发认证占位值，不自动增加 Bearer 前缀。request header 日志必须隐藏 Authorization 和映射 header 值，不扩大业务响应脱敏范围。
Kotlin header 初始化统一使用 val headers = mergeRequestHeaders(api.defaultHeaders)，或通过 buildBaseHeaders(api) 调用此 helper。
避免自己重复定义 helper/provider 字段；Python 会规范化并验证这些约定。
SdkRequestEncryptionConfig 必须是静态配置容器/单例对象，不允许要求调用方 new SdkRequestEncryptionConfig(...)。
SDK 入口类 create()/constructor 不允许接收 SdkRequestEncryptionConfig 参数。
SdkRequestEncryptionConfig 中 headerValueMixSrcChars/headerValueMixMapChars/integritySignHeader 必须来自 api_doc，不允许生成 <TODO_HEADER_MIX_SRC_CHARS> / <TODO_HEADER_MIX_MAP_CHARS> / <TODO_INTEGRITY_SIGN_HEADER>。

请求加密 key 来源：
- xorKey / caesarShift / vigenereKey 由 Python 在生成开始时解析：保留明确配置的值；缺失或 TODO 时随机生成一次，输出为 SdkRequestEncryptionConfig 静态常量。
- Runtime 必须引用这些常量进行请求加密，禁止另行随机生成或硬编码 key。
- SdkDefaultHeaders 已引用对应常量；Runtime 写入同名头时仍必须使用同一常量，并只执行一次 headerValueMix。
  - xor.keyHeader 对应 xorKey
  - caesar.shiftHeader 对应 caesarShift
  - vigenere.keyHeader 对应 vigenereKey

响应解密 key 来源，必须严格遵守：
- 响应解密算法和请求加密算法相同，顺序相反。
- 但是响应解密使用的 key/shift 不能复用请求侧静态常量。
- 响应解密必须从 HTTP 响应头中读取同名 header 的值。
- 例如 xor.keyHeader = "hrfasr4"，请求头会带 hrfasr4=<request xor key>；
  响应头也会带 hrfasr4=<response xor key>，响应解密时必须从响应头 hrfasr4 读取 key。
- caesar.shiftHeader 和 vigenere.keyHeader 同理。
- 如果解密所需响应头缺失，应抛 SdkDecodeException 或等价解密异常，不能静默使用请求侧 key。

新增请求 gzip / 响应 gzip / predefined key 压平规则，必须严格遵守：
- 这三项由 SdkGenerateConfig 编译期配置控制；Python 已生成 SdkRequestCustomizationConfig，Runtime 只能从该配置读取 URI 列表和 predefined key schema 名称用于 customization header，不要硬编码 originUri，也不要读取/保存 schema 内容。
- requestGzipUris / responseGzipUris / requestPredefinedKeyUris 中的值都是混淆后的 api.uri，禁止在 Runtime 中使用 originUri。
- 请求 gzip 与响应 gzip 对 JSON / FORM_WITH_JSON / FLATTEN_FORM / PROTOBUF 都有效；predefined key 压平对 JSON / FORM_WITH_JSON / FLATTEN_FORM 有效，不对 PROTOBUF 有效。
- 只有当前 ApiDefinition.obfuscatedUri 存在于对应列表时，才执行对应特殊处理；未命中的接口必须保持原有流程完全不变。
- 请求 gzip：必须作为请求体发送前的最后一步执行；先完成 JSON/form/protobuf 编码、predefined key 压平、请求签名/加密等业务处理，再对最终待发送 bytes 执行 gzip 压缩。签名必须针对加密后的未 gzip bytes 计算，gzip 不能发生在 cryptoPipeline.encrypt 之前。
- 响应 gzip：必须作为响应体处理第一步，直接针对原始 httpResponse.body/response.body 执行 gzip 解压；如果响应还有解密流程，必须先 ungzip 原始响应 body，再把 ungzip 后的 bytes 传给 cryptoPipeline.decrypt，最后才进入 JSON/protobuf decoder。
- Dart 中请求/响应 bytes 全链路统一为 Uint8List：HttpRequest.body、HttpResponse.body、CryptoPipeline.encrypt/decrypt、IntegritySigner.sign、RequestBodyGzipProcessor.gzip、ResponseBodyGzipProcessor.ungzip 都必须接收并返回 Uint8List。convert.utf8.encode(...) 后必须用 Uint8List.fromList(...) 包装；gzip/ungzip 如使用 dart:io GZipCodec 也必须用 Uint8List.fromList(...) 包装返回值。
- predefined key 压平：仅对 requestPredefinedKeyUris 命中的接口执行；这些接口的 ApiDefinition.protocol 必须固定为 JSON，且业务 API 必须使用 Python 生成的 RequestAdapter.toFlattenArray（或等价确定性方法）作为 requestEncoder，直接返回压平后的 List/Array 数据；Runtime 不允许读取 predefined schema 配置做解释执行。
- SdkRequestCustomizationConfig 不允许包含 predefined key schema 内容；schema 已在生成期展开成确定性代码，避免 APP 运行时保留完整 schema 配置。
- 需要 predefined key 压平的接口，必须真实改变请求体：requestEncoder 必须直接返回压平数组结构，再由 Runtime 按 JSON Array 编码；不能只设置 requestPredefinedKeyJsonSchema 请求头而保持请求体仍是 object JSON；不能按 FORM_WITH_JSON/FLATTEN_FORM/form-urlencoded 编码。
- nested object 压平为 List；nested list<object> 压平为 List<List<...>>；不存在的 key 按 null 放入数组；schema.list=true 的根对象按顶层数组逐个压平。重要：如果某个带 properties 的嵌套 object/list 字段自身不存在或值为 null，则该字段整体压平结果必须是 null，不能展开成一个元素全为 null 的数组；只有字段值真实存在为 object 或 list 时才递归展开。字段值真实存在且是空 list 时，结果才是 []。
- predefined key 压平后，JSON request body 不再编码为 Object JSON，而是编码为压平后的 Array JSON。
- pxgw_before_crypto_content_type 表示加密前的原始请求 Content-Type；该 header 不属于全局默认请求头，必须用 SdkRequestCustomizationConfig.beforeCryptoContentTypeHeaderName / BEFORE_CRYPTO_CONTENT_TYPE_HEADER_NAME 按接口动态设置；requestPredefinedKeyUris 命中的压平接口必须固定为 application/json，即使 api_doc protocol 是 FORM_WITH_JSON 或 FLATTEN_FORM。未命中压平的接口仍按各自 ApiProtocol 保持原有 content-type。
- pxgw_customization_extra_headers 不属于全局默认请求头，不允许放入 SdkDefaultHeaders，也不允许和其他公共 header 一起生成。
- 需要请求 gzip / 响应 gzip / predefined key 压平中的任一能力时，按接口动态设置 customization header；header 名必须使用 SdkRequestCustomizationConfig.customizationHeaderName（Python 已处理 headersMapping 名称混淆）。
- customization header value 由 Python 在 SdkRequestCustomizationConfig.customizationHeaderValueByUri / CUSTOMIZATION_HEADER_VALUE_BY_URI 中按 URI 直接生成，且已经按 headerValueMix 的 srcChars->mapChars 预混淆；Runtime 只能读取该 map 的混淆后 value 写入 customization header，禁止在源码中出现或拼接 contentEncoding=gzip、acceptEncoding=gzip、requestPredefinedKeyJsonSchema、schemaName 等真实 token，也禁止 URL encode 或再次 headerValueMix。
- 如果 requestEncryption.headerValueMix 存在，customization header 的值同样需要按 headerValueMix srcChars -> mapChars 做值混淆；但它只在具体接口命中特殊能力时按需处理，不进入全局默认请求头集合。

请求发出前的最后一环必须执行：
1. 根据 ApiProtocol 将请求 Map 编码为原始请求 bytes：JSON 编码 JSON bytes，FLATTEN_FORM / FORM_WITH_JSON 编码 form-urlencoded bytes，PROTOBUF 编码 protobuf bytes。
2. 合并 ApiDefinition.defaultHeaders 到请求头。
3. 如果 headerValueMix 存在，对 headerValueMixObfuscatedKeys 中的 header 值按 srcChars -> mapChars 做字符替换混淆；但 SdkRequestCustomizationConfig.customizationHeaderValueByUri 中的值已经由 Python 预混淆，禁止再次 headerValueMix。
   - headerValueMix.headerKeys 在 api_doc 中是明文真实 header 名称。
   - Python 已经把它转换为混淆后的 headerValueMixObfuscatedKeys，Runtime 只能使用混淆 header 名。
   - 处理 header value 时，需要逐字符遍历。
   - 对每个字符 ch，查找它在 srcChars 中的索引 index。
   - 如果 index >= 0 且 index < mapChars.length，则替换为 mapChars[index]。
   - 如果在 srcChars 中找不到该字符，必须保留原字符不变。
   - 如果 mapChars 长度不足，也必须保留原字符不变。
   - 不能丢字符，不能抛异常。
4. 如果 dataIntegrity 存在且 beforeEncrypt=true，先对当前请求体 bytes 签名，将签名写入 integritySignHeader。
5. 按 cryptoCombination 顺序对请求体 bytes 加密。支持 xor、vigenere、caesar。
   - 如果 api_doc.requestEncryption.cryptoCombination 存在，则严格按该数组生成。
   - 如果 cryptoCombination 不存在，则只生成 api_doc 中实际存在的算法。
   - 例如 api_doc 只有 xor 时，只能生成 [XOR]，不能补充 VIGENERE / CAESAR。
   - caesar 的偏移量类型必须是 Int/int，来自 SdkRequestEncryptionConfig.caesarShift / CAESAR_SHIFT / caesarShift。
   - CaesarCryptoProcessor 不允许把偏移量设计成 String/Object，也不需要 parseShift。
   - Java 中 CaesarCryptoProcessor 的方法签名应为 encrypt(byte[] input, int shift) / decrypt(byte[] input, int shift) 或等价形式。
   - Java 中如果 CryptoProcessor 接口需要统一参数，也不要让 CaesarCryptoProcessor 实现 String/Object keyOrShift；应在 CryptoPipeline 中按算法分发，CAESAR 分支直接传 int。
   - Dart XorCryptoProcessor / CaesarCryptoProcessor / VigenereCryptoProcessor 必须使用 Uint8List.fromList(input) 创建输出缓冲区，再逐位覆盖。
   - Dart XorCryptoProcessor / CaesarCryptoProcessor / VigenereCryptoProcessor 禁止使用 List<int>.filled(input.length, 0) 创建输出缓冲区。
6. 如果 dataIntegrity 存在且 beforeEncrypt=false，对加密后的请求体 bytes 签名，将签名写入 integritySignHeader。
7. 发送最终 headers + encrypted body bytes。

响应处理顺序必须执行（以下 1–2 为 Kotlin/Java 的 HTTP 门禁；Dart 非 2xx 诊断路径见下方 Dart/Flutter 要求）：
1. Kotlin/Java：HTTP 非 2xx 抛 SdkHttpException。
2. HTTP 2xx 后拿到响应 body bytes 和响应 headers。Dart 非 2xx 也执行诊断性解压、解密，但最终仍抛 SdkHttpException。
3. 按 cryptoCombination 的反向顺序解密响应 body bytes。
4. 每个解密算法所需的 key/shift 必须从响应 headers 中读取对应 header：
   - xor 使用 SdkRequestEncryptionConfig.xorKeyHeader 对应的响应头值
   - caesar 使用 SdkRequestEncryptionConfig.caesarShiftHeader 对应的响应头值
   - vigenere 使用 SdkRequestEncryptionConfig.vigenereKeyHeader 对应的响应头值
5. 禁止响应解密复用请求侧 SdkRequestEncryptionConfig.xorKey / caesarShift / vigenereKey。
6. 将解密后的 bytes 按 JSON 解析为 envelopeMap。
7. 按 responseCodeKey / responseMsgKey / responseDataKey 做业务解包。
8. code != "0000" 抛 SdkBusinessException。
9. code == "0000" 时不要在 Runtime 中分支强转 dataValue；必须把 dataValue 原样传给 responseDecoder，由具体 API adapter 处理 Map/List/基础类型/null。

Kotlin SdkApiClient.call:
suspend fun <Req: Any, Resp: Any> call(
  api: ApiDefinition,
  request: Req,
  requestEncoder: (Req) -> Any?,
  responseDecoder: (Any?) -> Resp
): Resp

注意：Kotlin Runtime 中不要直接 return dataValue as Resp；必须 return responseDecoder(dataValue)。
Kotlin BaseResponse 必须是泛型 BaseResponse<T>，data: T?，不能固定为 Map<String, Any?>。

Java SdkApiClient.call:
<Req, Resp> Resp call(
  ApiDefinition api,
  Req request,
  RequestEncoder<Req> requestEncoder, // returns JSON-serializable Object: Map for normal JSON or List/Array for deterministic flatten APIs
  ResponseDecoder<Resp> responseDecoder
) throws Exception

注意：Java Runtime 中 ResponseDecoder<Resp> 必须接收 Object data；Runtime 不要直接 return (Resp) dataValue，必须 return responseDecoder.decode(dataValue) 或等价写法。
Java BaseResponse 必须是泛型 BaseResponse<T>，data: T，不能固定为 Map<String, Object>。

Dart/Flutter 要求：
- Dart 的 HTTP 非 2xx 路径不得在响应诊断前立即抛错：先按现有配置解压并用响应头密钥解密，输出 decoded 明文；可解析 JSON 时输出 wire key envelope，并将服务端 msg/code 保存在 SdkHttpException 中。始终保留原始 HTTP statusCode 和网络 body；解压、解密或 JSON 解析失败不得掩盖原 HTTP 异常。非 2xx 即使业务 code 为 0000 也不得返回成功或调用 responseDecoder。此规则优先于上文的通用响应处理顺序。
- Dart 网络响应日志包含 statusCode；关闭日志不改变响应处理与异常内容。
- 所有 Dart 文件必须输出到 lib/ 下，禁止输出 src/main/java，禁止输出 lib/src，禁止输出 lib/<java包路径>/generated
- 不依赖 json_serializable / freezed / build_runner 等任何序列化生成插件
- 使用 dart:convert 实现 JSON
- 必须生成 lib/{to_snake(c.sdk_name)}.dart 作为 SDK 入口/barrel 文件
- 该入口文件必须直接定义或 export 以下类型：ApiDefinition、ApiProtocol、SdkApiClient；ApiProtocol 只能包含当前 api_doc 实际有效协议值
- Dart 文件路径统一在 lib/ 下，不存在 lib/src/；因此 barrel 文件中的 export 禁止带 src/ 前缀，例如应写 export 'api_definition.dart'; 而不是 export 'src/api_definition.dart';
- 生成的业务 Definition/Api/Registry 会从 '../{to_snake(c.sdk_name)}.dart' import 这些类型
- ApiDefinition 构造函数必须使用 required 命名参数形式：
const ApiDefinition({{
  required this.obfuscatedUri,
  required this.protocol,
  required this.defaultHeaders,
  required this.responseCodeKey,
  required this.responseMsgKey,
  required this.responseDataKey,
  required this.headerValueMixObfuscatedKeys,
}});
- SdkApiClient.call 负责 JSON / FLATTEN_FORM / FORM_WITH_JSON，保持现有稳定逻辑不变。
- SdkApiClient 必须额外提供 callProtobuf / callProto 或等价方法，专门处理 PROTOBUF：
  - Kotlin:
    suspend fun <Req: Any, Resp: Any> callProtobuf(
      api: ApiDefinition,
      request: Req,
      requestEncoder: (Req) -> ByteArray,
      responseDecoder: (ByteArray) -> Resp
    ): Resp
  - Java:
    <Req, Resp> Resp callProtobuf(
      ApiDefinition api,
      Req request,
      ProtobufRequestEncoder<Req> requestEncoder,
      ProtobufResponseDecoder<Resp> responseDecoder
    ) throws Exception
  - Dart:
    Future<Resp> callProtobuf<Req, Resp>({{
      required ApiDefinition api,
      required Req request,
      required Uint8List Function(Req) requestEncoder,
      required Resp Function(Uint8List) responseDecoder,
    }})
- callProtobuf 不能调用 Map requestEncoder/responseDecoder，不能依赖 generated entity/adapters。
- callProtobuf 的响应流程：HTTP 2xx 校验 -> 如启用加密则按反序解密 response bytes -> responseDecoder(responseBytes)。如果是原始二进制响应，也必须先解密再返回 bytes。
- callProtobuf 不做 JSON BaseResponse 解包。
- SdkApiClient.call 需要兼容：
Future<Resp> call<Req, Resp>({{
  required ApiDefinition api,
  required Req request,
  required dynamic Function(Req) requestEncoder,
  required Resp Function(dynamic) responseDecoder,
}})
- Dart JSON/form 响应解包后必须把 dataValue 原样传给 responseDecoder(dataValue)，由具体 API adapter 处理 Map/List/String/int/bool/null。
- Dart Runtime 禁止对非 Map 的 dataValue 直接 `return dataValue as Resp`，因为 List<dynamic> 不能安全强转为 List<Model>。
'''

    def _generate_runtime(self, api_doc: Dict[str, Any], c: SdkGenerateConfig) -> Dict[str, Any]:
        """Generate SDK runtime deterministically for languages that no longer rely on AI runtime output."""
        if c.language == "java":
            return {"files": java_runtime_files(api_doc, c)}
        if c.language == "dart":
            return {"files": dart_runtime_files(api_doc, c)}
        raise ApiSdkGeneratorError(f"Unsupported deterministic runtime language: {c.language}")

    def _generate_layer(self, api_doc: Dict[str, Any], c: SdkGenerateConfig) -> Dict[str, Any]:
        api_doc = resolve_request_encryption_values(resolve_field_wire_keys(api_doc))
        if c.language == "kotlin":
            return self._gen_kotlin(api_doc, c)
        if c.language == "java":
            return self._gen_java(api_doc, c)
        if c.language == "dart":
            return self._gen_dart(api_doc, c)
        raise ApiSdkGeneratorError(f"Unsupported language: {c.language}")

    @staticmethod
    def _gen_kotlin(api_doc: Dict[str, Any], c: SdkGenerateConfig) -> Dict[str, Any]:
        files = []
        entries = []
        default_protocol = api_doc.get("protocol", "JSON")
        resp_code_key, resp_msg_key, resp_data_key = api_doc_response_body_keys(api_doc)
        encryption = request_encryption(api_doc)
        headers = merged_default_headers(api_doc, c.appid)
        files.append({"path": kt_gen_path(c, "SdkDefaultHeaders.kt"), "content": kt_default_headers(c, headers, obfuscated_header_name(api_doc, "Authorization"))})
        files.extend(android_app_info_files(c))
        files.append({"path": kt_gen_path(c, "SdkRequestEncryptionConfig.kt"),
                      "content": kt_request_encryption_config(c, api_doc, encryption)})
        files.append({"path": kt_gen_path(c, "SdkRequestCustomizationConfig.kt"),
                      "content": kt_request_customization_config(c, api_doc)})
        files.append({"path": kt_root_path(c, "SdkApiLoggingConfig.kt"), "content": kt_api_logging_config(c)})
        files.append({"path": kt_root_path(c, "SdkApiLogger.kt"), "content": kt_api_logger(c)})
        if any(is_protobuf_api(api, default_protocol) and api.get("respProtoMainType")
               for api in api_doc.get("apis", [])):
            files.append({"path": kt_gen_path(c, "SdkProtobufLogData.kt"), "content": kt_protobuf_log_data(c)})

        for api in api_doc.get("apis", []):
            base = api_class_name(api.get("originUri", ""))

            files.append({"path": kt_gen_path(c, base + "Definition.kt"),
                          "content": kt_definition(c, api_doc, api, base, default_protocol, resp_code_key, resp_msg_key,
                                                   resp_data_key, headers)})

            if is_upload_and_verify_video_api(api):
                req, resp = base + "Request", base + "Response"
                req_root = build_request_tree(api)
                resp_root = build_response_tree(api)

                analyzer = EntityAnalyzer()
                analyzer.analyze(req_root, req)
                analyzer.analyze(resp_root, resp)

                for e in analyzer.entities.values():
                    if e.name not in PRIMITIVE_TYPES:
                        files.append({"path": kt_entity_path(c, e.name), "content": kt_entity(c, e, config=c)})

                files.append({"path": kt_gen_path(c, base + "Adapters.kt"),
                              "content": kt_adapters(c, base, req, resp, req_root, resp_root)})
                files.append({"path": kt_gen_path(c, base + "Api.kt"),
                              "content": kt_multipart_api(c, api, base, req, resp, api_returns_top_level_list(api))})
            elif is_protobuf_api(api, default_protocol):
                req, resp = protobuf_req_resp_types(api, base)
                files.append({"path": proto_output_path(c, api, base), "content": proto_source_content(api, c)})
                files.append(
                    {"path": kt_gen_path(c, base + "Api.kt"), "content": kt_protobuf_api(c, api, base, req, resp)})
            else:
                string_response = is_security_get_web_page_content_string_response_api(api_doc, api, default_protocol)
                raw_binary_response = is_captcha_get_captcha_raw_binary_api(api)
                req, resp = base + "Request", raw_binary_response_type(c.language) if raw_binary_response else "String" if string_response else base + "Response"
                req_root = build_request_tree(api)
                resp_root = build_response_tree(api)

                analyzer = EntityAnalyzer()
                analyzer.analyze(req_root, req)
                if not string_response and not raw_binary_response:
                    analyzer.analyze(resp_root, resp)

                for e in analyzer.entities.values():
                    if e.name not in PRIMITIVE_TYPES:
                        files.append({"path": kt_entity_path(c, e.name), "content": kt_entity(c, e, config=c)})

                flatten_schema = deterministic_flatten_schema_for_api(api_doc, api)
                map_request_input = is_util_submit_info_api(api)
                files.append({"path": kt_gen_path(c, base + "Adapters.kt"),
                              "content": kt_adapters(c, base, req, resp, req_root, resp_root, flatten_schema,
                                                     string_response, raw_binary_response, map_request_input)})
                files.append({"path": kt_gen_path(c, base + "Api.kt"),
                              "content": kt_api(c, base, req, resp, api_returns_top_level_list(api),
                                                bool(flatten_schema), raw_binary_response, map_request_input)})
            entries.append(f'    "{base}" to {base}Definition.definition')

        files.append({"path": kt_gen_path(c, "ApiRegistry.kt"), "content": kt_registry(c, entries)})
        return {"files": files}

    @staticmethod
    def _gen_java(api_doc: Dict[str, Any], c: SdkGenerateConfig) -> Dict[str, Any]:
        files = []
        entries = []
        default_protocol = api_doc.get("protocol", "JSON")
        resp_code_key, resp_msg_key, resp_data_key = api_doc_response_body_keys(api_doc)
        encryption = request_encryption(api_doc)
        headers = merged_default_headers(api_doc, c.appid)
        files.append({"path": java_gen_path(c, "SdkDefaultHeaders.java"), "content": java_default_headers(c, headers, obfuscated_header_name(api_doc, "Authorization"))})
        files.extend(android_app_info_files(c))
        files.append(
            {"path": java_gen_path(c, "CryptoAlgorithm.java"), "content": java_crypto_algorithm(c, encryption)})
        files.append({"path": java_gen_path(c, "SdkRequestEncryptionConfig.java"),
                      "content": java_request_encryption_config(c, api_doc, encryption)})
        files.append({"path": java_gen_path(c, "SdkRequestCustomizationConfig.java"),
                      "content": java_request_customization_config(c, api_doc)})
        files.append({"path": java_root_path(c, "SdkApiLoggingLevel.java"), "content": java_api_logging_level(c)})
        files.append({"path": java_root_path(c, "SdkApiLoggingConfig.java"), "content": java_api_logging_config(c)})
        files.append({"path": java_root_path(c, "SdkApiLogger.java"), "content": java_api_logger(c)})
        if any(is_protobuf_api(api, default_protocol) and api.get("respProtoMainType")
               for api in api_doc.get("apis", [])):
            files.append({"path": java_gen_path(c, "SdkProtobufLogData.java"), "content": java_protobuf_log_data(c)})

        for api in api_doc.get("apis", []):
            base = api_class_name(api.get("originUri", ""))

            files.append({"path": java_gen_path(c, base + "Definition.java"),
                          "content": java_definition(c, api_doc, api, base, default_protocol, resp_code_key,
                                                     resp_msg_key,
                                                     resp_data_key, headers)})

            if is_upload_and_verify_video_api(api):
                req, resp = base + "Request", base + "Response"
                req_root = build_request_tree(api)
                resp_root = build_response_tree(api)

                analyzer = EntityAnalyzer()
                analyzer.analyze(req_root, req)
                analyzer.analyze(resp_root, resp)

                for e in analyzer.entities.values():
                    if e.name not in PRIMITIVE_TYPES:
                        files.append({"path": java_entity_path(c, e.name), "content": java_entity(c, e)})

                files.append({"path": java_gen_path(c, base + "Adapters.java"),
                              "content": java_adapters(c, base, req, resp, req_root, resp_root)})
                files.append({"path": java_gen_path(c, base + "Api.java"),
                              "content": java_multipart_api(c, api, base, req, resp, api_returns_top_level_list(api))})
            elif is_protobuf_api(api, default_protocol):
                req, resp = protobuf_req_resp_types(api, base)
                files.append({"path": proto_output_path(c, api, base), "content": proto_source_content(api, c)})
                files.append({"path": java_gen_path(c, base + "Api.java"),
                              "content": java_protobuf_api(c, api, base, req, resp)})
            else:
                string_response = is_security_get_web_page_content_string_response_api(api_doc, api, default_protocol)
                raw_binary_response = is_captcha_get_captcha_raw_binary_api(api)
                req, resp = base + "Request", raw_binary_response_type(c.language) if raw_binary_response else "String" if string_response else base + "Response"
                req_root = build_request_tree(api)
                resp_root = build_response_tree(api)

                analyzer = EntityAnalyzer()
                analyzer.analyze(req_root, req)
                if not string_response and not raw_binary_response:
                    analyzer.analyze(resp_root, resp)

                for e in analyzer.entities.values():
                    if e.name not in PRIMITIVE_TYPES:
                        files.append({"path": java_entity_path(c, e.name), "content": java_entity(c, e)})

                flatten_schema = deterministic_flatten_schema_for_api(api_doc, api)
                map_request_input = is_util_submit_info_api(api)
                files.append({"path": java_gen_path(c, base + "Adapters.java"),
                              "content": java_adapters(c, base, req, resp, req_root, resp_root, flatten_schema,
                                                       string_response, raw_binary_response, map_request_input)})
                files.append({"path": java_gen_path(c, base + "Api.java"),
                              "content": java_api(c, base, req, resp, api_returns_top_level_list(api),
                                                  bool(flatten_schema), raw_binary_response, map_request_input)})
            entries.append(f'        map.put("{base}", {base}Definition.DEFINITION);')

        files.append({"path": java_gen_path(c, "ApiRegistry.java"), "content": java_registry(c, entries)})
        return {"files": files}

    @staticmethod
    def _gen_dart(api_doc: Dict[str, Any], c: SdkGenerateConfig) -> Dict[str, Any]:
        files = []
        entries = []
        default_protocol = api_doc.get("protocol", "JSON")
        sdk_name = c.sdk_name
        resp_code_key, resp_msg_key, resp_data_key = api_doc_response_body_keys(api_doc)
        encryption = request_encryption(api_doc)
        headers = merged_default_headers(api_doc, c.appid)
        files.append({"path": dart_gen_path("sdk_default_headers.dart"), "content": dart_default_headers(headers, obfuscated_header_name(api_doc, "Authorization"), appid=c.appid)})
        files.append({"path": dart_gen_path("sdk_request_encryption_config.dart"),
                      "content": dart_request_encryption_config(api_doc, encryption)})
        files.append({"path": dart_gen_path("sdk_request_customization_config.dart"),
                      "content": dart_request_customization_config(api_doc, c)})
        files.append({"path": "lib/sdk_api_logging_config.dart", "content": dart_api_logging_config()})
        files.append({"path": "lib/sdk_api_logger.dart", "content": dart_api_logger(sdk_name)})

        for api in api_doc.get("apis", []):
            base = api_class_name(api.get("originUri", ""))

            files.append({
                "path": dart_gen_path(to_snake(base) + "_definition.dart"),
                "content": dart_definition(api_doc, api, base, default_protocol, sdk_name, resp_code_key, resp_msg_key,
                                           resp_data_key, headers),
            })

            if is_upload_and_verify_video_api(api):
                req, resp = base + "Request", base + "Response"
                req_root = build_request_tree(api)
                resp_root = build_response_tree(api)

                analyzer = EntityAnalyzer()
                analyzer.analyze(req_root, req)
                analyzer.analyze(resp_root, resp)

                entity_names = {e.name for e in analyzer.entities.values() if e.name not in PRIMITIVE_TYPES}

                for e in analyzer.entities.values():
                    if e.name not in PRIMITIVE_TYPES:
                        files.append({"path": dart_entity_path(e.name), "content": dart_entity(e, entity_names)})

                files.append({
                    "path": dart_gen_path(to_snake(base) + "_adapters.dart"),
                    "content": dart_adapters(base, req, resp, req_root, resp_root, entity_names),
                })
                files.append({
                    "path": dart_gen_path(to_snake(base) + "_api.dart"),
                    "content": dart_multipart_api(c, api, base, req, resp, sdk_name, api_returns_top_level_list(api)),
                })
            elif is_protobuf_api(api, default_protocol):
                req, resp = protobuf_req_resp_types(api, base)
                files.append({"path": proto_output_path(c, api, base), "content": proto_source_content(api, c)})
                files.append({
                    "path": dart_gen_path(to_snake(base) + "_api.dart"),
                    "content": dart_protobuf_api(c, api, base, req, resp, sdk_name),
                })
            else:
                string_response = is_security_get_web_page_content_string_response_api(api_doc, api, default_protocol)
                raw_binary_response = is_captcha_get_captcha_raw_binary_api(api)
                req, resp = base + "Request", raw_binary_response_type(c.language) if raw_binary_response else "String" if string_response else base + "Response"
                req_root = build_request_tree(api)
                resp_root = build_response_tree(api)

                analyzer = EntityAnalyzer()
                analyzer.analyze(req_root, req)
                if not string_response and not raw_binary_response:
                    analyzer.analyze(resp_root, resp)

                entity_names = {e.name for e in analyzer.entities.values() if e.name not in PRIMITIVE_TYPES}

                for e in analyzer.entities.values():
                    if e.name not in PRIMITIVE_TYPES:
                        files.append({"path": dart_entity_path(e.name), "content": dart_entity(e, entity_names)})

                flatten_schema = deterministic_flatten_schema_for_api(api_doc, api)
                map_request_input = is_util_submit_info_api(api)
                files.append({
                    "path": dart_gen_path(to_snake(base) + "_adapters.dart"),
                    "content": dart_adapters(base, req, resp, req_root, resp_root, entity_names, flatten_schema,
                                             string_response, raw_binary_response, map_request_input),
                })
                files.append({
                    "path": dart_gen_path(to_snake(base) + "_api.dart"),
                    "content": dart_api(base, req, resp, sdk_name, api_returns_top_level_list(api),
                                        bool(flatten_schema), raw_binary_response, map_request_input),
                })
            entries.append(f"    '{base}': {base}Definition.definition,")

        definition_bases = [api_class_name(api.get("originUri", "")) for api in api_doc.get("apis", [])]
        files.append({
            "path": dart_gen_path("api_registry.dart"),
            "content": dart_registry(entries, sdk_name, definition_bases),
        })
        return {"files": files}

    @staticmethod
    def _usage(api_doc: Dict[str, Any], c: SdkGenerateConfig) -> Dict[str, Any]:
        api = api_doc.get("apis", [{}])[0] if api_doc.get("apis") else {}
        base = api_class_name(api.get("originUri", "/demo/demo"))
        req = base + "Request"
        resp = base + "Response"

        if c.language == "kotlin":
            code = f"""import {c.package_name}.{c.sdk_name}
import {c.package_name}.generated.{base}Api
import {c.package_name}.generated.entity.{req}

suspend fun demo() {{
    val sdk = {c.sdk_name}.create()
    val api = {base}Api(sdk.apiClient)

    val request = {req}(
        // TODO: fill request fields here
    )

    val response = api.execute(request)
    println(response)
}}
"""
            lang = "kotlin"
        elif c.language == "java":
            code = f"""import {c.package_name}.{c.sdk_name};
import {c.package_name}.generated.{base}Api;
import {c.package_name}.generated.entity.{req};
import {c.package_name}.generated.entity.{resp};

public class Demo {{
    public void demo() throws Exception {{
        {c.sdk_name} sdk = {c.sdk_name}.create();
        {base}Api api = new {base}Api(sdk.getApiClient());

        {req} request = new {req}();
        // TODO: fill request fields here

        {resp} response = api.execute(request);
        System.out.println(response);
    }}
}}
"""
            lang = "java"
        else:
            code = f"""import 'lib/{to_snake(c.sdk_name)}.dart';
import 'lib/generated/{to_snake(base)}_api.dart';
import 'lib/generated/entity/{dart_file(req)}';

Future<void> demo() async {{
  final sdk = {c.sdk_name}.create();
  final api = {base}Api(sdk.apiClient);

  const request = {req}(
    // TODO: fill request fields here
  );

  final response = await api.execute(request);
  print(response);
}}
"""
            lang = "dart"

        if c.language == "kotlin":
            logging_code = f"""import {c.package_name}.{c.sdk_name}
import {c.package_name}.SdkApiLoggingConfig
import {c.package_name}.SdkApiLoggingLevel

// 关闭日志（推荐用于生产环境）
val quietSdk = {c.sdk_name}.create(loggingConfig = SdkApiLoggingConfig.disabled())

// 只输出基本调用信息，不输出 header/body
val basicSdk = {c.sdk_name}.create(loggingConfig = SdkApiLoggingConfig.basic())

// 自定义输出内容及日志接收函数
val loggingConfig = SdkApiLoggingConfig(
    enabled = true,
    level = SdkApiLoggingLevel.BODY,
    logRequestHeaders = false,
    logRequestBody = true,
    logResponseHeaders = false,
    logResponseBody = true,
    logger = {{ message -> android.util.Log.d("ApiSdk", message) }} // 可替换为项目日志组件
)
val sdk = {c.sdk_name}.create(loggingConfig = loggingConfig)
"""
        elif c.language == "java":
            logging_code = f"""import {c.package_name}.{c.sdk_name};
import {c.package_name}.SdkApiLoggingConfig;
import {c.package_name}.SdkApiLoggingLevel;

// 以下代码放在方法内；关闭日志（推荐用于生产环境）
{c.sdk_name} quietSdk = {c.sdk_name}.create(SdkApiLoggingConfig.disabled());

// 只输出基本调用信息，不输出 header/body
{c.sdk_name} basicSdk = {c.sdk_name}.create(SdkApiLoggingConfig.basic());

// 完整构造参数顺序：enabled, level, logRequestHeaders, logRequestBody,
// logResponseHeaders, logResponseBody, logger
SdkApiLoggingConfig loggingConfig = new SdkApiLoggingConfig(
        true, SdkApiLoggingLevel.BODY,
        false, true, false, true,
        (message -> android.util.Log.d("ApiSdk", message)) // 可替换为项目日志组件的 Consumer<String>
);
{c.sdk_name} sdk = {c.sdk_name}.create(loggingConfig);
"""
        else:
            logging_code = f"""import 'lib/{to_snake(c.sdk_name)}.dart';

// 以下代码放在函数内；关闭日志（推荐用于生产环境）
final quietSdk = {c.sdk_name}.create(loggingConfig: SdkApiLoggingConfig.disabled);

// 只输出基本调用信息，不输出 header/body
final basicSdk = {c.sdk_name}.create(
  loggingConfig: const SdkApiLoggingConfig(level: SdkApiLoggingLevel.basic),
);

// 自定义输出内容及日志接收函数
final loggingConfig = SdkApiLoggingConfig(
  enabled: true,
  level: SdkApiLoggingLevel.body,
  logRequestHeaders: false,
  logRequestBody: true,
  logResponseHeaders: false,
  logResponseBody: true,
  logger: (message) => print(message), // 可替换为项目日志组件
);
final sdk = {c.sdk_name}.create(loggingConfig: loggingConfig);
"""

        if c.language == "kotlin":
            headers_code = f'''import {c.package_name}.generated.SdkDefaultHeaders

// Read current session state inside the callback, not at SDK creation.
val sdk = {c.sdk_name}.create(requestHeadersProvider = {{
    val token = sessionStore.currentToken()
    if (token.isNullOrBlank()) emptyMap() else
        mapOf(SdkDefaultHeaders.authorizationHeaderName to "Bearer $token")
}})
// Existing clients can be configured without recreating API wrappers.
sdk.apiClient.setRequestHeadersProvider {{ sessionStore.requestHeaders() }}
'''
        elif c.language == "java":
            headers_code = f'''import {c.package_name}.generated.SdkDefaultHeaders;

{c.sdk_name} sdk = {c.sdk_name}.create(() -> {{
    String token = sessionStore.currentToken();
    return token == null || token.trim().isEmpty() ? java.util.Collections.emptyMap() :
        java.util.Collections.singletonMap(SdkDefaultHeaders.AUTHORIZATION_HEADER_NAME, "Bearer " + token);
}});
sdk.getApiClient().setRequestHeadersProvider(() -> sessionStore.requestHeaders());
'''
        else:
            headers_code = f'''import 'lib/generated/sdk_default_headers.dart';

final sdk = {c.sdk_name}.create(requestHeadersProvider: () {{
  final token = sessionStore.currentToken();
  return token == null || token.trim().isEmpty ? <String, String>{{}} :
      {{SdkDefaultHeaders.authorizationHeaderName: 'Bearer $token'}};
}});
sdk.apiClient.requestHeadersProvider = () => sessionStore.requestHeaders();
'''

        content = f"""# SDK 使用示例

> 本文件是生成器自动输出的说明文档，位于项目根目录，不参与 App/SDK 编译。

## 1. 基本说明

当前 SDK 使用 **明文字段实体类** 供业务开发人员调用，但实际网络传输会自动转换为：

- 混淆后的请求路径 `uri`
- 混淆后的请求/响应字段
- 混淆后的请求头
- 可选的请求体加密
- 可选的数据完整性签名
- 自动 BaseResponse 解包

业务侧只需要关注生成的 `Api` 类和明文字段 `Request / Response` 实体。

示例代码会展示如何创建 SDK 实例：

```text
Kotlin/Java/Dart: XxxNetworkSdk.create()
```

## 2. 示例接口

```text
originUri: {api.get("originUri", "")}
obfuscatedUri: {api.get("uri", "")}
apiClass: {base}Api
requestEntity: {req}
responseEntity: {resp}
```

## 3. 调用示例

```{lang}
{code}
```

## 4. 默认请求头

默认请求头统一生成在全局对象中：

```text
Kotlin: SdkDefaultHeaders.headers
Java:   SdkDefaultHeaders.HEADERS
Dart:   SdkDefaultHeaders.headers
```

静态默认头不保存 Authorization，也不发送认证占位值。不要全局修改静态 map 来存放会话状态。
安装包标识、显示名称和版本名称通过系统 API 获取；已配置国家时用安装包标识与小写 ISO 国家码组成
`unique_id`。查不到有效国家码时，`unique_id` 保留 `<TODO_HEADER_VALUE>`。
Android SDK 的清单会注册应用信息初始化组件。如果只复制源码，须同时保留该清单声明。
Dart 的 Flutter 宿主通过原生桥读取应用信息，在第一次请求前调用生成的
`SdkDefaultHeaders.configureAppInfo`（接口文档声明应用身份头时提供）。
使用 `requestHeadersProvider` 返回当前会话请求头；默认返回空 map。每个请求只调用一次，
动态值按大小写不敏感的 header 名覆盖默认值，然后才执行 headerValueMix。
普通、protobuf、原始二进制和 multipart 请求共用此流程。token 为空时返回空 map；
SDK 不添加 Bearer 等前缀，provider 应返回服务端要求的完整值。
请求 header 日志会隐藏 Authorization 及其映射名称的值，不改变业务响应日志。
以下 `sessionStore` 是业务侧会话存储示意，并非 SDK 提供的对象：

```{lang}
{headers_code}
```

## 5. 响应处理规则

SDK Runtime 会自动处理完整响应包裹结构：

```json
{{
  "code": "0000",
  "msg": "success",
  "data": {{}}
}}
```

实际响应字段可能已被混淆，SDK 会根据 `responseMapping.renameBodyKeys` 自动读取：

- code
- msg
- data

处理逻辑：

```text
HTTP 非 2xx -> 抛 SdkHttpException
HTTP 2xx 且业务 code != "0000" -> 抛 SdkBusinessException
HTTP 2xx 且业务 code == "0000" -> 解包 data 并转为 Response Entity
```

{('Dart/Flutter：非 2xx 响应也尝试按配置解压、使用响应头密钥解密，并在启用 body 日志时输出明文和字段映射。SdkHttpException 保留 statusCode、原始 responseBody、可用的 decodedResponseBody 与业务 code；message 使用可解析的服务端 msg，toString 包含 HTTP 状态码。诊断失败仍抛原 HTTP 异常类型并保留 cause；非 2xx 不会进入成功解包。' if c.language == 'dart' else '')}

## 6. 加密与签名

如果 api_doc 中配置了 `requestEncryption`，Runtime 会在请求发出前最后一步处理。

启用请求加密时，请求体最终是二进制 bytes，SDK 会强制使用：

```text
Content-Type: application/octet-stream
```

未启用请求加密时，才根据 JSON / FORM_WITH_JSON / PB 设置 Content-Type。

加密相关参数统一在全局 `SdkRequestEncryptionConfig` 中维护，例如：

```text
xorKey / caesarShift / vigenereKey
```

生成开始时保留 requestEncryption 中明确提供的 xor.key、vigenere.key、caesar.shift。
缺失、空值或对应 TODO 占位值会由 Python 随机生成，随后输出为唯一 SdkRequestEncryptionConfig 的固定常量。
xor/vigenere 使用随机字符串，caesar 使用非零字节范围整数；SdkDefaultHeaders 自动引用这些常量（shift 转为字符串）。
随机值在同一次生成中保持一致；重新生成时若输入仍为空/TODO，会产生新值。需要跨生成复用时，请在输入配置中明确提供值。
不需要在 SDK create() 时传入配置对象，不要新增 network/root/runtime 包下的同名配置。

注意：这些常量只用于“请求加密”。响应解密时，SDK Runtime 必须从 HTTP 响应头中读取对应的 key/shift，例如 xor.keyHeader 对应的响应头值。

```text
headerValueMix -> dataIntegrity(beforeEncrypt=true) -> encrypt -> dataIntegrity(beforeEncrypt=false)
```

响应会在业务解包前按反向顺序解密。

## 7. 请求定制

请求 gzip、响应 gzip、JSON predefined key 压平统一由 `SdkRequestCustomizationConfig` 控制。

默认预置规则：

```text
requestGzipUris: /util/submitInfo 对应的混淆 uri
responseGzipUris: /security/getWebPageContent 对应的混淆 uri
requestPredefinedKeyUris: predefinedKeyJsonSchemaMap 中接口对应的混淆 uri
```

`pxgw_customization_extra_headers` 是按接口动态添加的特殊请求头，不会进入 `SdkDefaultHeaders`。

## 8. 日志配置

日志通过 SDK 入口 `create` 的 `loggingConfig` 参数配置，配置类型为 `SdkApiLoggingConfig`，日志级别类型为 `SdkApiLoggingLevel`。
不传配置时**默认开启日志**（`enabled=true`），级别为 `BODY`（Dart 为 `body`），请求/响应 header 和 body 的独立开关均为 `true`。

### 8.1 日志级别与独立开关

| Kotlin / Java | Dart | 输出内容 |
| --- | --- | --- |
| `NONE` | `none` | 不输出日志 |
| `BASIC` | `basic` | 基本调用信息、请求 URL、混淆 uri，不输出 header/body |
| `HEADERS` | `headers` | 基本信息及请求/响应 header，不输出 body |
| `BODY` | `body` | 基本信息、请求/响应 header 和 body |

`enabled=false` 或 `level=NONE/none` 均会关闭全部 SDK 接口日志。
以下开关只能在对应级别允许输出时进一步关闭某一类日志，不能越过级别限制：

- `logRequestHeaders`：请求头，要求 `HEADERS/BODY`（Dart 为 `headers/body`）。
- `logResponseHeaders`：响应头，要求 `HEADERS/BODY`（Dart 为 `headers/body`）。
- `logRequestBody`：请求体，要求 `BODY/body`。
- `logResponseBody`：响应体，要求 `BODY/body`。

### 8.2 配置示例

以下示例分别展示关闭日志、仅输出基本信息，以及自定义 header/body 开关和日志接收函数：

```{lang}
{logging_code}
```

配置在创建 SDK 实例时传入；配置字段不可变，需要改变配置时重新创建 SDK 实例。
Kotlin / Java 默认使用 `android.util.Log.d("ApiSdk", message)` 输出到 Logcat，tag 为 `ApiSdk`，Android 日志优先级为 DEBUG；Dart 仍使用 `print`。SDK 的 BASIC / HEADERS / BODY 级别控制输出内容，不对应 Android 日志优先级。
可通过 `logger` 接入项目日志组件；该回调接收日志字符串，不会自动提供脱敏处理。

### 8.3 日志内容与安全注意事项

- 日志只包含混淆 `uri`、wire key 和网络数据，不保存任何原始路径或参数名称映射。
- 网络 body 和解密后的响应 bytes 以字节长度和文本预览输出；Protobuf 结构日志使用 wire schema 字段名称。
- 生产环境建议显式关闭日志；请求头和 body 可能含敏感数据，应在自定义 logger 中脱敏。
- 关闭日志不会影响防泄露规则：开启或关闭日志的产物都不包含原始名称映射。

## 9. 注意事项

- 不要直接修改生成的业务 Adapter，除非后端字段文档发生变化。
- 不要 keep 生成的实体类，实体类允许被混淆。
- 原始路径和参数名只供开发文档/注释查阅。api_clean.json、api_manifest.json、ai_generation_manifest.json 不得作为 APP 资源打包。
- SDK 使用稳定的不透明接口/属性名称；接入方需按 api_manifest.json 的 id、sdkName、sdkPath 生成调用代码。
- 如果修改默认请求头，只修改全局默认请求头文件。
"""

        return {"files": [{"path": "USAGE.md", "content": content}]}

    def parse_ai_response(self, text: str) -> Dict[str, Any]:
        raw = text.strip()
        if raw.startswith("```"):
            raw = re.sub(r"^```(?:json)?", "", raw, flags=re.I).strip()
            raw = re.sub(r"```$", "", raw).strip()
        data = json.loads(raw)
        self.validate_files_json(data)
        return data

    @staticmethod
    def validate_files_json(data: Dict[str, Any]) -> None:
        if not isinstance(data, dict) or not isinstance(data.get("files"), list):
            raise ApiSdkGeneratorError("invalid files json")
        for item in data["files"]:
            path = item["path"].replace("\\", "/").replace("src/main/kotlin/", "src/main/java/")
            p = Path(path)
            if p.is_absolute() or ".." in p.parts:
                raise ApiSdkGeneratorError(f"unsafe path: {item['path']}")
            item["path"] = path
            if not isinstance(item.get("content"), str):
                raise ApiSdkGeneratorError("content must be string")

    @staticmethod
    def _normalize_output_path_for_language(path: str, c: SdkGenerateConfig) -> str:
        if '/' not in path and path.endswith('.md'):
            return path
        path = path.replace("\\", "/").replace("src/main/kotlin/", "src/main/java/")

        if c.language != "dart":
            return path

        # Dart: .proto 和 .dart 必须分离。
        # .proto 输出到项目根目录 proto/，不能被归一化到 lib/。
        if path.endswith(".proto"):
            return "proto/" + path.split("/")[-1]

        # Dart/Flutter 统一输出到 lib/，且不使用 lib/src。
        path = path.replace("lib/src/", "lib/")

        if path.startswith("src/main/java/"):
            package_path = c.package_name.replace(".", "/")
            prefix = f"src/main/java/{package_path}/"
            if path.startswith(prefix):
                rest = path[len(prefix):]
            else:
                rest = path.split("/")[-1]

            rest = rest.replace("generated/", "generated/")
            rest = rest.replace("example/", "example/")

            if "/" not in rest:
                rest = to_snake(Path(rest).stem) + ".dart"

            path = "lib/" + rest

        # 如果 AI 给了 package 路径但不是 src/main/java，比如 com/foo/Bar.dart，兜底压到 lib。
        if not path.startswith("lib/"):
            path = "lib/" + path.split("/")[-1]

        # Dart 不允许 Java 包路径式输出。把 lib/<package>/generated/*.dart 归一化为 lib/generated/*.dart。
        generated_marker = "/generated/"
        if path.startswith("lib/") and generated_marker in path and not path.startswith("lib/generated/"):
            path = "lib/generated/" + path.split(generated_marker, 1)[1]

        # 对确定性全局配置文件做强制归一化，防止 AI Runtime 输出重复路径。
        filename = path.split("/")[-1]
        if filename in {
            "sdk_request_encryption_config.dart",
            "sdk_request_customization_config.dart",
            "sdk_default_headers.dart",
            "api_registry.dart",
        }:
            path = "lib/generated/" + filename

        path = path.replace("lib/src/", "lib/")
        return path

    @staticmethod
    def _fix_generated_config_placeholders(content: str) -> str:
        # If dataIntegrity is absent, deterministic config should contain empty values, not TODOs.
        content = content.replace("<TODO_INTEGRITY_SIGN_HEADER>", "")
        content = content.replace("<TODO_INTEGRITY_ALGORITHM>", "")
        return content

    @staticmethod
    def _ensure_kotlin_import(content, import_line):
        if import_line in content:
            return content
        m = re.search(r"^package\s+[A-Za-z0-9_.]+\s*$", content, flags=re.MULTILINE)
        if not m:
            return content
        insert_at = m.end()
        return content[:insert_at] + "\n\n" + import_line + content[insert_at:]

    @staticmethod
    def _ensure_java_import(content, import_line):
        if import_line in content:
            return content
        m = re.search(r"^package\s+[A-Za-z0-9_.]+;\s*$", content, flags=re.MULTILINE)
        if not m:
            return content
        insert_at = m.end()
        return content[:insert_at] + "\n\n" + import_line + content[insert_at:]

    @staticmethod
    def _ensure_dart_import(content, import_line):
        if import_line in content:
            return content
        return import_line + "\n" + content

    @staticmethod
    def _fix_header_value_mix_config_refs(content, path, c):
        if not getattr(c, "_has_header_value_mix", False):
            return content

        if path.endswith(".kt") and (
                "HeaderValueMixer" in content or "headerValueMix" in content or "srcChars" in content or "mapChars" in content):
            content = re.sub(
                r'''private\s+const\s+val\s+srcChars\s*:\s*String\s*=\s*"[^"]*"''',
                "private val srcChars: String = SdkRequestEncryptionConfig.headerValueMixSrcChars",
                content,
            )
            content = re.sub(
                r'''private\s+const\s+val\s+srcChars\s*=\s*"[^"]*"''',
                "private val srcChars: String = SdkRequestEncryptionConfig.headerValueMixSrcChars",
                content,
            )
            content = re.sub(
                r'''private\s+const\s+val\s+mapChars\s*:\s*String\s*=\s*"[^"]*"''',
                "private val mapChars: String = SdkRequestEncryptionConfig.headerValueMixMapChars",
                content,
            )
            content = re.sub(
                r'''private\s+const\s+val\s+mapChars\s*=\s*"[^"]*"''',
                "private val mapChars: String = SdkRequestEncryptionConfig.headerValueMixMapChars",
                content,
            )
            content = re.sub(
                r'''srcChars\s*=\s*"[^"]*"''',
                "srcChars = SdkRequestEncryptionConfig.headerValueMixSrcChars",
                content,
            )
            content = re.sub(
                r'''mapChars\s*=\s*"[^"]*"''',
                "mapChars = SdkRequestEncryptionConfig.headerValueMixMapChars",
                content,
            )
            if "SdkRequestEncryptionConfig.headerValueMix" in content:
                content = ApiSdkGeneratorClient._ensure_kotlin_import(
                    content,
                    "import " + c.package_name + ".generated.SdkRequestEncryptionConfig",
                )

        if path.endswith(".java") and (
                "HeaderValueMixer" in content or "headerValueMix" in content or "srcChars" in content or "mapChars" in content):
            content = re.sub(
                r'''private\s+static\s+final\s+String\s+SRC_CHARS\s*=\s*"[^"]*";''',
                "private static final String SRC_CHARS = SdkRequestEncryptionConfig.HEADER_VALUE_MIX_SRC_CHARS;",
                content,
            )
            content = re.sub(
                r'''private\s+static\s+final\s+String\s+MAP_CHARS\s*=\s*"[^"]*";''',
                "private static final String MAP_CHARS = SdkRequestEncryptionConfig.HEADER_VALUE_MIX_MAP_CHARS;",
                content,
            )
            content = re.sub(
                r'''srcChars\s*=\s*"[^"]*"''',
                "srcChars = SdkRequestEncryptionConfig.HEADER_VALUE_MIX_SRC_CHARS",
                content,
            )
            content = re.sub(
                r'''mapChars\s*=\s*"[^"]*"''',
                "mapChars = SdkRequestEncryptionConfig.HEADER_VALUE_MIX_MAP_CHARS",
                content,
            )
            if "SdkRequestEncryptionConfig.HEADER_VALUE_MIX" in content:
                content = ApiSdkGeneratorClient._ensure_java_import(
                    content,
                    "import " + c.package_name + ".generated.SdkRequestEncryptionConfig;",
                )

        if path.endswith(".dart") and (
                "HeaderValueMixer" in content or "headerValueMix" in content or "srcChars" in content or "mapChars" in content):
            content = re.sub(
                r'''srcChars\s*:\s*'[^']*'(?=\s*,)''',
                "srcChars: SdkRequestEncryptionConfig.headerValueMixSrcChars",
                content,
            )
            content = re.sub(
                r'''srcChars\s*:\s*"[^"]*"(?=\s*,)''',
                "srcChars: SdkRequestEncryptionConfig.headerValueMixSrcChars",
                content,
            )
            content = re.sub(
                r'''mapChars\s*:\s*'[^']*'(?=\s*,)''',
                "mapChars: SdkRequestEncryptionConfig.headerValueMixMapChars",
                content,
            )
            content = re.sub(
                r'''mapChars\s*:\s*"[^"]*"(?=\s*,)''',
                "mapChars: SdkRequestEncryptionConfig.headerValueMixMapChars",
                content,
            )
            content = re.sub(
                r'''static\s+const\s+String\s+srcChars\s*=\s*'[^']*';''',
                "static const String srcChars = SdkRequestEncryptionConfig.headerValueMixSrcChars;",
                content,
            )
            content = re.sub(
                r'''static\s+const\s+String\s+mapChars\s*=\s*'[^']*';''',
                "static const String mapChars = SdkRequestEncryptionConfig.headerValueMixMapChars;",
                content,
            )
            if "SdkRequestEncryptionConfig.headerValueMix" in content and "sdk_request_encryption_config.dart" not in content:
                content = ApiSdkGeneratorClient._ensure_dart_import(
                    content,
                    "import 'generated/sdk_request_encryption_config.dart';",
                )

        return content

    @staticmethod
    def _fix_dart_integrity_compile_time_branches(content, path, c):
        if not path.endswith("sdk_api_client.dart") and "class SdkApiClient" not in content:
            return content
        if not getattr(c, "_has_integrity", False):
            return content

        before = getattr(c, "_integrity_before_encrypt", None)

        def keep_body(match):
            return match.group("body").strip() + "\n"

        def remove_block(match):
            return ""

        before_pattern = re.compile(
            r'''[ \t]*if\s*\(\s*SdkRequestEncryptionConfig\.integrityEnabled\s*&&\s*SdkRequestEncryptionConfig\.integrityBeforeEncrypt\s*\)\s*\{\s*(?P<body>.*?)\s*}\s*''',
            re.DOTALL,
        )
        after_pattern = re.compile(
            r'''[ \t]*if\s*\(\s*SdkRequestEncryptionConfig\.integrityEnabled\s*&&\s*!\s*SdkRequestEncryptionConfig\.integrityBeforeEncrypt\s*\)\s*\{\s*(?P<body>.*?)\s*}\s*''',
            re.DOTALL,
        )

        if before is True:
            content = before_pattern.sub(keep_body, content)
            content = after_pattern.sub(remove_block, content)
        elif before is False:
            content = before_pattern.sub(remove_block, content)
            content = after_pattern.sub(keep_body, content)

        enabled_pattern = re.compile(
            r'''[ \t]*if\s*\(\s*SdkRequestEncryptionConfig\.integrityEnabled\s*\)\s*\{\s*(?P<body>.*?)\s*}\s*''',
            re.DOTALL,
        )
        content = enabled_pattern.sub(keep_body, content)

        simple_before_pattern = re.compile(
            r'''[ \t]*if\s*\(\s*SdkRequestEncryptionConfig\.integrityBeforeEncrypt\s*\)\s*\{\s*(?P<body>.*?)\s*}\s*''',
            re.DOTALL,
        )
        simple_after_pattern = re.compile(
            r'''[ \t]*if\s*\(\s*!\s*SdkRequestEncryptionConfig\.integrityBeforeEncrypt\s*\)\s*\{\s*(?P<body>.*?)\s*}\s*''',
            re.DOTALL,
        )
        if before:
            content = simple_before_pattern.sub(keep_body, content)
            content = simple_after_pattern.sub(remove_block, content)
        elif before is False:
            content = simple_before_pattern.sub(remove_block, content)
            content = simple_after_pattern.sub(keep_body, content)

        return content

    @staticmethod
    def _ensure_kotlin_crypto_runtime_files(files: List[Dict[str, str]], c: SdkGenerateConfig) -> None:
        required = {}
        if getattr(c, "_crypto_algorithms", None):
            required["CryptoPipeline"] = ApiSdkGeneratorClient._kotlin_crypto_pipeline_content(c)
        if getattr(c, "_has_integrity", False):
            required["IntegritySigner"] = ApiSdkGeneratorClient._kotlin_integrity_signer_content(c)
        if getattr(c, "_has_header_value_mix", False):
            required["HeaderValueMixer"] = ApiSdkGeneratorClient._kotlin_header_value_mixer_content(c)

        for name, content in required.items():
            path = kt_root_path(c, f"{name}.kt")
            existing = next((item for item in files if item["path"] == path), None)
            if name != "CryptoPipeline" and any(
                    item["path"].endswith(".kt") and re.search(rf"\bclass\s+{name}\b", item["content"])
                    for item in files
            ):
                continue
            if existing is None:
                files.append({"path": path, "content": content})
            else:
                existing["content"] = content

    @staticmethod
    def _kotlin_header_value_mixer_content(c: SdkGenerateConfig) -> str:
        return f'''package {c.package_name}

import {c.package_name}.generated.SdkRequestCustomizationConfig
import {c.package_name}.generated.SdkRequestEncryptionConfig

class HeaderValueMixer {{
    fun applyHeaderValueMix(headers: MutableMap<String, String>) {{
        val names = SdkRequestEncryptionConfig.headerValueMixObfuscatedKeys
        val customizationName = SdkRequestCustomizationConfig.customizationHeaderName
        for (entry in headers.entries) {{
            if (entry.value == "{UNRESOLVED_HEADER_VALUE}") continue
            if (!entry.key.equals(customizationName, ignoreCase = true) &&
                names.any {{ it.equals(entry.key, ignoreCase = true) }}) {{
                entry.setValue(mix(entry.value))
            }}
        }}
    }}

    fun mix(value: String): String {{
        val source = SdkRequestEncryptionConfig.headerValueMixSrcChars
        val target = SdkRequestEncryptionConfig.headerValueMixMapChars
        return buildString(value.length) {{
            for (character in value) {{
                val index = source.indexOf(character)
                append(if (index in target.indices) target[index] else character)
            }}
        }}
    }}
}}
'''

    @staticmethod
    def _kotlin_crypto_pipeline_content(c):
        algorithms = list(getattr(c, "_crypto_algorithms", []) or [])
        pkg = c.package_name
        imports = [
            f"package {pkg}",
            "",
            f"import {pkg}.generated.SdkRequestEncryptionConfig",
            "",
        ]
        props = []
        if "xor" in algorithms:
            props.append("    private val xorCryptoProcessor: XorCryptoProcessor = XorCryptoProcessor()")
        if "caesar" in algorithms:
            props.append("    private val caesarCryptoProcessor: CaesarCryptoProcessor = CaesarCryptoProcessor()")
        if "vigenere" in algorithms:
            props.append("    private val vigenereCryptoProcessor: VigenereCryptoProcessor = VigenereCryptoProcessor()")

        ctor = "class CryptoPipeline(\n" + ",\n".join(props) + "\n)" if props else "class CryptoPipeline"

        header_fields = {
            "xor": ("xorKeyHeader", "xorKey"),
            "caesar": ("caesarShiftHeader", "caesarShift.toString()"),
            "vigenere": ("vigenereKeyHeader", "vigenereKey"),
        }
        header_lines = []
        for algorithm in dict.fromkeys(algorithms):
            name, value = header_fields[algorithm]
            header_lines.append(
                f"        setRequestKeyHeader(headers, SdkRequestEncryptionConfig.{name}, "
                f"SdkRequestEncryptionConfig.{value})"
            )
        request_header_body = "\n".join(header_lines)

        def enc_step(alg, indent):
            if alg == "xor":
                return indent + "current = xorCryptoProcessor.encrypt(current, SdkRequestEncryptionConfig.xorKey)\n"
            if alg == "caesar":
                return indent + "current = caesarCryptoProcessor.encrypt(current, SdkRequestEncryptionConfig.caesarShift)\n"
            if alg == "vigenere":
                return indent + "current = vigenereCryptoProcessor.encrypt(current, SdkRequestEncryptionConfig.vigenereKey)\n"
            return ""

        def dec_step(alg, indent):
            if alg == "xor":
                return (
                        indent + "current = xorCryptoProcessor.decrypt(\n"
                        + indent + "    current,\n"
                        + indent + "    responseHeaders.firstHeaderValue(SdkRequestEncryptionConfig.xorKeyHeader)\n"
                        + indent + "        ?: throw SdkDecodeException(\"Missing response xor key header: ${SdkRequestEncryptionConfig.xorKeyHeader}\")\n"
                        + indent + ")\n"
                )
            if alg == "caesar":
                return (
                        indent + "current = caesarCryptoProcessor.decrypt(\n"
                        + indent + "    current,\n"
                        + indent + "    responseHeaders.firstHeaderValue(SdkRequestEncryptionConfig.caesarShiftHeader)?.toIntOrNull()\n"
                        + indent + "        ?: throw SdkDecodeException(\"Missing or invalid response caesar shift header: ${SdkRequestEncryptionConfig.caesarShiftHeader}\")\n"
                        + indent + ")\n"
                )
            if alg == "vigenere":
                return (
                        indent + "current = vigenereCryptoProcessor.decrypt(\n"
                        + indent + "    current,\n"
                        + indent + "    responseHeaders.firstHeaderValue(SdkRequestEncryptionConfig.vigenereKeyHeader)\n"
                        + indent + "        ?: throw SdkDecodeException(\"Missing response vigenere key header: ${SdkRequestEncryptionConfig.vigenereKeyHeader}\")\n"
                        + indent + ")\n"
                )
            return ""

        encrypt_body = "".join(enc_step(a, "        ") for a in algorithms) or "        return input\n"
        if algorithms:
            encrypt_body += "        return current\n"

        decrypt_body = "".join(dec_step(a, "        ") for a in reversed(algorithms)) or "        return input\n"
        if algorithms:
            decrypt_body += "        return current\n"

        processor_classes = []
        if "xor" in algorithms:
            processor_classes.append('''
class XorCryptoProcessor {
    fun encrypt(input: ByteArray, key: String): ByteArray {
        if (key.isEmpty()) return input
        val keyBytes = key.toByteArray(Charsets.UTF_8)
        return ByteArray(input.size) { index ->
            (input[index].toInt() xor keyBytes[index % keyBytes.size].toInt()).toByte()
        }
    }

    fun decrypt(input: ByteArray, key: String): ByteArray = encrypt(input, key)
}
''')
        if "caesar" in algorithms:
            processor_classes.append('''
class CaesarCryptoProcessor {
    fun encrypt(input: ByteArray, shift: Int?): ByteArray {
        val amount = shift ?: 0
        return ByteArray(input.size) { index ->
            ((input[index].toInt() + amount) and 0xFF).toByte()
        }
    }

    fun decrypt(input: ByteArray, shift: Int): ByteArray {
        return ByteArray(input.size) { index ->
            ((input[index].toInt() - shift) and 0xFF).toByte()
        }
    }
}
''')
        if "vigenere" in algorithms:
            processor_classes.append('''
class VigenereCryptoProcessor {
    fun encrypt(input: ByteArray, key: String): ByteArray {
        if (key.isEmpty()) return input
        val keyBytes = key.toByteArray(Charsets.UTF_8)
        return ByteArray(input.size) { index ->
            ((input[index].toInt() + keyBytes[index % keyBytes.size].toInt()) and 0xFF).toByte()
        }
    }

    fun decrypt(input: ByteArray, key: String): ByteArray {
        if (key.isEmpty()) return input
        val keyBytes = key.toByteArray(Charsets.UTF_8)
        return ByteArray(input.size) { index ->
            ((input[index].toInt() - keyBytes[index % keyBytes.size].toInt()) and 0xFF).toByte()
        }
    }
}
''')

        return "\n".join(imports) + ctor + " {\n" + f"""    fun writeRequestKeyHeaders(headers: MutableMap<String, String>) {{
{request_header_body}
    }}

    private fun setRequestKeyHeader(headers: MutableMap<String, String>, name: String, value: String) {{
        if (name.isEmpty()) return
        headers.keys.removeAll {{ it.equals(name, ignoreCase = true) }}
        headers[name] = value
    }}

    fun encrypt(input: ByteArray): ByteArray {{
        var current = input
{encrypt_body}    }}

    fun decrypt(input: ByteArray, responseHeaders: Map<String, String>): ByteArray {{
        var current = input
{decrypt_body}    }}
}}

private fun Map<String, String>.firstHeaderValue(name: String): String? {{
    for ((key, value) in this) {{
        if (key.equals(name, ignoreCase = true) && value.isNotEmpty()) {{
            return value
        }}
    }}
    return null
}}
""" + "\n".join(processor_classes)

    @staticmethod
    def _java_crypto_pipeline_content(c):
        algorithms = list(getattr(c, "_crypto_algorithms", []) or [])
        pkg = c.package_name
        imports = [
            f"package {pkg};",
            "",
            f"import {pkg}.generated.SdkRequestEncryptionConfig;",
            "import java.util.*;",
            "",
        ]
        fields = []
        if "xor" in algorithms:
            fields.append("    private final XorCryptoProcessor xorCryptoProcessor = new XorCryptoProcessor();")
        if "caesar" in algorithms:
            fields.append(
                "    private final CaesarCryptoProcessor caesarCryptoProcessor = new CaesarCryptoProcessor();")
        if "vigenere" in algorithms:
            fields.append(
                "    private final VigenereCryptoProcessor vigenereCryptoProcessor = new VigenereCryptoProcessor();")

        def enc_step(alg):
            if alg == "xor":
                return "        current = xorCryptoProcessor.encrypt(current, SdkRequestEncryptionConfig.XOR_KEY);\n"
            if alg == "caesar":
                return "        current = caesarCryptoProcessor.encrypt(current, SdkRequestEncryptionConfig.CAESAR_SHIFT);\n"
            if alg == "vigenere":
                return "        current = vigenereCryptoProcessor.encrypt(current, SdkRequestEncryptionConfig.VIGENERE_KEY);\n"
            return ""

        def dec_step(alg):
            if alg == "xor":
                return (
                    "        current = xorCryptoProcessor.decrypt(current, requireHeader(responseHeaders, SdkRequestEncryptionConfig.XOR_KEY_HEADER, \"xor key\"));\n"
                )
            if alg == "caesar":
                return (
                    "        current = caesarCryptoProcessor.decrypt(current, parseIntHeader(responseHeaders, SdkRequestEncryptionConfig.CAESAR_SHIFT_HEADER, \"caesar shift\"));\n"
                )
            if alg == "vigenere":
                return (
                    "        current = vigenereCryptoProcessor.decrypt(current, requireHeader(responseHeaders, SdkRequestEncryptionConfig.VIGENERE_KEY_HEADER, \"vigenere key\"));\n"
                )
            return ""

        encrypt_body = "".join(enc_step(a) for a in algorithms) or "        return input;\n"
        if algorithms:
            encrypt_body += "        return current;\n"
        decrypt_body = "".join(dec_step(a) for a in reversed(algorithms)) or "        return input;\n"
        if algorithms:
            decrypt_body += "        return current;\n"

        processor_classes = []
        if "xor" in algorithms:
            processor_classes.append('''
final class XorCryptoProcessor {
    byte[] encrypt(byte[] input, String key) {
        if (key == null || key.isEmpty()) return input;
        byte[] keyBytes = key.getBytes(java.nio.charset.StandardCharsets.UTF_8);
        byte[] output = new byte[input.length];
        for (int index = 0; index < input.length; index++) {
            output[index] = (byte) (input[index] ^ keyBytes[index % keyBytes.length]);
        }
        return output;
    }

    byte[] decrypt(byte[] input, String key) {
        return encrypt(input, key);
    }
}
''')
        if "caesar" in algorithms:
            processor_classes.append('''
final class CaesarCryptoProcessor {
    byte[] encrypt(byte[] input, int shift) {
        byte[] output = new byte[input.length];
        for (int index = 0; index < input.length; index++) {
            output[index] = (byte) ((input[index] + shift) & 0xFF);
        }
        return output;
    }

    byte[] decrypt(byte[] input, int shift) {
        byte[] output = new byte[input.length];
        for (int index = 0; index < input.length; index++) {
            output[index] = (byte) ((input[index] - shift) & 0xFF);
        }
        return output;
    }
}
''')
        if "vigenere" in algorithms:
            processor_classes.append('''
final class VigenereCryptoProcessor {
    byte[] encrypt(byte[] input, String key) {
        if (key == null || key.isEmpty()) return input;
        byte[] keyBytes = key.getBytes(java.nio.charset.StandardCharsets.UTF_8);
        byte[] output = new byte[input.length];
        for (int index = 0; index < input.length; index++) {
            output[index] = (byte) ((input[index] + keyBytes[index % keyBytes.length]) & 0xFF);
        }
        return output;
    }

    byte[] decrypt(byte[] input, String key) {
        if (key == null || key.isEmpty()) return input;
        byte[] keyBytes = key.getBytes(java.nio.charset.StandardCharsets.UTF_8);
        byte[] output = new byte[input.length];
        for (int index = 0; index < input.length; index++) {
            output[index] = (byte) ((input[index] - keyBytes[index % keyBytes.length]) & 0xFF);
        }
        return output;
    }
}
''')

        return "\n".join(imports) + "public final class CryptoPipeline {\n" + "\n".join(fields) + (
            "\n\n" if fields else "") + f"""    public byte[] encrypt(byte[] input) throws SdkDecodeException {{
        byte[] current = input;
{encrypt_body}    }}

    public byte[] decrypt(byte[] input, Map<String, String> responseHeaders) throws SdkDecodeException {{
        byte[] current = input;
{decrypt_body}    }}

    private static String requireHeader(Map<String, String> headers, String name, String desc) throws SdkDecodeException {{
        for (Map.Entry<String, String> entry : headers.entrySet()) {{
            if (entry.getKey().equalsIgnoreCase(name) && entry.getValue() != null && !entry.getValue().isEmpty()) {{
                return entry.getValue();
            }}
        }}
        throw new SdkDecodeException("Missing response " + desc + " header: " + name);
    }}

    private static int parseIntHeader(Map<String, String> headers, String name, String desc) throws SdkDecodeException {{
        String value = requireHeader(headers, name, desc);
        try {{
            return Integer.parseInt(value);
        }} catch (NumberFormatException e) {{
            throw new SdkDecodeException("Invalid response " + desc + " header: " + name);
        }}
    }}
}}
""" + "\n".join(processor_classes)

    @staticmethod
    def _dart_crypto_pipeline_content(c):
        algorithms = list(getattr(c, "_crypto_algorithms", []) or [])
        imports = [
            "import 'dart:typed_data';",
            "",
            "import 'crypto_processor.dart';",
            "import 'generated/sdk_request_encryption_config.dart';",
            "import 'sdk_exceptions.dart';",
            "",
        ]
        fields = []
        if "xor" in algorithms:
            fields.append("  final XorCryptoProcessor xorCryptoProcessor;")
        if "caesar" in algorithms:
            fields.append("  final CaesarCryptoProcessor caesarCryptoProcessor;")
        if "vigenere" in algorithms:
            fields.append("  final VigenereCryptoProcessor vigenereCryptoProcessor;")

        ctor_params = []
        if "xor" in algorithms:
            ctor_params.append("    this.xorCryptoProcessor = const XorCryptoProcessor(),")
        if "caesar" in algorithms:
            ctor_params.append("    this.caesarCryptoProcessor = const CaesarCryptoProcessor(),")
        if "vigenere" in algorithms:
            ctor_params.append("    this.vigenereCryptoProcessor = const VigenereCryptoProcessor(),")

        def enc_step(alg):
            if alg == "xor":
                return "    current = Uint8List.fromList(xorCryptoProcessor.encrypt(current, SdkRequestEncryptionConfig.xorKey));\n"
            if alg == "caesar":
                return "    current = Uint8List.fromList(caesarCryptoProcessor.encrypt(current, SdkRequestEncryptionConfig.caesarShift));\n"
            if alg == "vigenere":
                return "    current = Uint8List.fromList(vigenereCryptoProcessor.encrypt(current, SdkRequestEncryptionConfig.vigenereKey));\n"
            return ""

        def dec_step(alg):
            if alg == "xor":
                return (
                    "    current = Uint8List.fromList(xorCryptoProcessor.decrypt(\n"
                    "      current,\n"
                    "      _firstHeaderValue(responseHeaders, SdkRequestEncryptionConfig.xorKeyHeader) ??\n"
                    "          (throw const SdkDecodeException('Missing response xor key header')),\n"
                    "    ));\n"
                )
            if alg == "caesar":
                return (
                    "    current = Uint8List.fromList(caesarCryptoProcessor.decrypt(\n"
                    "      current,\n"
                    "      int.tryParse(_firstHeaderValue(responseHeaders, SdkRequestEncryptionConfig.caesarShiftHeader) ?? '') ??\n"
                    "          (throw const SdkDecodeException('Missing or invalid response caesar shift header')),\n"
                    "    ));\n"
                )
            if alg == "vigenere":
                return (
                    "    current = Uint8List.fromList(vigenereCryptoProcessor.decrypt(\n"
                    "      current,\n"
                    "      _firstHeaderValue(responseHeaders, SdkRequestEncryptionConfig.vigenereKeyHeader) ??\n"
                    "          (throw const SdkDecodeException('Missing response vigenere key header')),\n"
                    "    ));\n"
                )
            return ""

        encrypt_body = "".join(enc_step(a) for a in algorithms) or "    return input;\n"
        if algorithms:
            encrypt_body += "    return current;\n"
        decrypt_body = "".join(dec_step(a) for a in reversed(algorithms)) or "    return input;\n"
        if algorithms:
            decrypt_body += "    return current;\n"

        ctor = "  const CryptoPipeline({\n" + "\n".join(
            ctor_params) + "\n  });\n" if ctor_params else "  const CryptoPipeline();\n"
        return "\n".join(imports) + "class CryptoPipeline {\n" + "\n".join(fields) + (
            "\n\n" if fields else "") + ctor + f"""
  Uint8List encrypt(Uint8List input) {{
    var current = input;
{encrypt_body}  }}

  Uint8List decrypt(Uint8List input, Map<String, List<String>> responseHeaders) {{
    var current = input;
{decrypt_body}  }}

  String? _firstHeaderValue(Map<String, List<String>> headers, String name) {{
    for (final entry in headers.entries) {{
      if (entry.key.toLowerCase() == name.toLowerCase() && entry.value.isNotEmpty) {{
        return entry.value.first;
      }}
    }}
    return null;
  }}
}}
"""

    @staticmethod
    def _dart_crypto_processor_content(c) -> str:
        algorithms = set(getattr(c, "_crypto_algorithms", []) or [])
        parts = ["import 'dart:typed_data';", ""]
        if "xor" in algorithms:
            parts.append('''class XorCryptoProcessor {
  const XorCryptoProcessor();

  Uint8List encrypt(Uint8List input, String key) {
    if (key.isEmpty) return input;
    final keyBytes = Uint8List.fromList(key.codeUnits);
    final output = Uint8List.fromList(input);
    for (var index = 0; index < input.length; index++) {
      output[index] = (input[index] ^ keyBytes[index % keyBytes.length]) & 0xFF;
    }
    return output;
  }

  Uint8List decrypt(Uint8List input, String key) => encrypt(input, key);
}
''')
        if "caesar" in algorithms:
            parts.append('''class CaesarCryptoProcessor {
  const CaesarCryptoProcessor();

  Uint8List encrypt(Uint8List input, int shift) {
    final output = Uint8List.fromList(input);
    for (var index = 0; index < input.length; index++) {
      output[index] = (input[index] + shift) & 0xFF;
    }
    return output;
  }

  Uint8List decrypt(Uint8List input, int shift) {
    final output = Uint8List.fromList(input);
    for (var index = 0; index < input.length; index++) {
      output[index] = (input[index] - shift) & 0xFF;
    }
    return output;
  }
}
''')
        if "vigenere" in algorithms:
            parts.append('''class VigenereCryptoProcessor {
  const VigenereCryptoProcessor();

  Uint8List encrypt(Uint8List input, String key) {
    if (key.isEmpty) return input;
    final keyBytes = Uint8List.fromList(key.codeUnits);
    final output = Uint8List.fromList(input);
    for (var index = 0; index < input.length; index++) {
      output[index] = (input[index] + keyBytes[index % keyBytes.length]) & 0xFF;
    }
    return output;
  }

  Uint8List decrypt(Uint8List input, String key) {
    if (key.isEmpty) return input;
    final keyBytes = Uint8List.fromList(key.codeUnits);
    final output = Uint8List.fromList(input);
    for (var index = 0; index < input.length; index++) {
      output[index] = (input[index] - keyBytes[index % keyBytes.length]) & 0xFF;
    }
    return output;
  }
}
''')
        return "\n".join(parts).rstrip() + "\n"

    @staticmethod
    def _ensure_dart_crypto_runtime_files(files: List[Dict[str, str]], seen: Set[str], c: SdkGenerateConfig) -> None:
        if c.language != "dart" or not list(getattr(c, "_crypto_algorithms", []) or []):
            return
        required = {
            "lib/crypto_processor.dart": ApiSdkGeneratorClient._dart_crypto_processor_content(c),
            "lib/crypto_pipeline.dart": ApiSdkGeneratorClient._dart_crypto_pipeline_content(c),
        }
        for path, content in required.items():
            content = ApiSdkGeneratorClient._fix_header_map_type_consistency(content, path)
            if path in seen:
                for item in files:
                    if item.get("path") == path:
                        item["content"] = content
                        break
                continue
            files.append({"path": path, "content": content})
            seen.add(path)

    @staticmethod
    def _deterministic_crypto_pipeline_content(content, path, c):
        if "CryptoPipeline" not in content:
            return content
        if not (path.endswith("CryptoPipeline.kt") or path.endswith("CryptoPipeline.java") or path.endswith(
                "crypto_pipeline.dart")):
            return content
        if c.language == "kotlin":
            return ApiSdkGeneratorClient._kotlin_crypto_pipeline_content(c)
        if c.language == "java":
            return ApiSdkGeneratorClient._java_crypto_pipeline_content(c)
        if c.language == "dart":
            return ApiSdkGeneratorClient._dart_crypto_pipeline_content(c)
        return content

    @staticmethod
    def _integrity_algorithm(c) -> str:
        return str(getattr(c, "_integrity_algorithm", "") or "HmacSHA1").strip()

    @staticmethod
    def _kotlin_integrity_signer_content(c) -> str:
        algorithm = ApiSdkGeneratorClient._integrity_algorithm(c)
        if algorithm in {"HmacSHA1", "HmacSHA256"}:
            return f'''package {c.package_name}

import android.util.Base64
import {c.package_name}.generated.SdkRequestEncryptionConfig
import javax.crypto.Mac
import javax.crypto.spec.SecretKeySpec

class IntegritySigner(
    private val defaultSecret: String? = null
) {{

    fun sign(data: ByteArray): String {{
        return sign(data, defaultSecret ?: SdkRequestEncryptionConfig.integrityKey)
    }}

    fun sign(data: ByteArray, secret: String): String {{
        if (secret.isEmpty()) {{
            throw SdkException("Integrity key is empty")
        }}
        val mac = Mac.getInstance("{algorithm}")
        mac.init(SecretKeySpec(secret.toByteArray(Charsets.UTF_8), "{algorithm}"))
        return toBase64(mac.doFinal(data))
    }}

    private fun toBase64(bytes: ByteArray): String {{
        return Base64.encodeToString(bytes, Base64.NO_WRAP)
    }}
}}
'''
        digest_algorithm = {"SHA1": "SHA-1", "SHA-1": "SHA-1", "SHA256": "SHA-256", "SHA-256": "SHA-256"}.get(algorithm, algorithm)
        return f'''package {c.package_name}

import android.util.Base64
import java.security.MessageDigest

class IntegritySigner(
    @Suppress("UNUSED_PARAMETER") private val defaultSecret: String? = null
) {{
    fun sign(data: ByteArray): String {{
        val digest = MessageDigest.getInstance("{digest_algorithm}").digest(data)
        return toBase64(digest)
    }}

    private fun toBase64(bytes: ByteArray): String {{
        return Base64.encodeToString(bytes, Base64.NO_WRAP)
    }}
}}
'''

    @staticmethod
    def _java_integrity_signer_content(c) -> str:
        algorithm = ApiSdkGeneratorClient._integrity_algorithm(c)
        if algorithm in {"HmacSHA1", "HmacSHA256"}:
            return f'''package {c.package_name};

import android.util.Base64;
import {c.package_name}.generated.SdkRequestEncryptionConfig;
import javax.crypto.Mac;
import javax.crypto.spec.SecretKeySpec;

public class IntegritySigner {{
    private String defaultSecret;

    public IntegritySigner() {{
    }}

    public IntegritySigner(String secret) {{
        this.defaultSecret = secret;
    }}

    public String sign(byte[] data) {{
        return sign(data, defaultSecret != null ? defaultSecret : SdkRequestEncryptionConfig.integrityKey);
    }}

    public String sign(byte[] data, String secret) {{
        if (secret == null || secret.isEmpty()) {{
            throw new SdkException("Integrity key is empty");
        }}
        try {{
            Mac mac = Mac.getInstance("{algorithm}");
            mac.init(new SecretKeySpec(secret.getBytes(java.nio.charset.StandardCharsets.UTF_8), "{algorithm}"));
            return toBase64(mac.doFinal(data));
        }} catch (Exception e) {{
            throw new SdkException("Integrity sign failed: " + e.getMessage());
        }}
    }}

    private String toBase64(byte[] bytes) {{
        return Base64.encodeToString(bytes, Base64.NO_WRAP);
    }}
}}
'''
        digest_algorithm = {"SHA1": "SHA-1", "SHA-1": "SHA-1", "SHA256": "SHA-256", "SHA-256": "SHA-256"}.get(algorithm, algorithm)
        return f'''package {c.package_name};

import android.util.Base64;
import java.security.MessageDigest;

public class IntegritySigner {{
    public IntegritySigner() {{
    }}

    public IntegritySigner(String secret) {{
    }}

    public String sign(byte[] data) {{
        try {{
            byte[] digest = MessageDigest.getInstance("{digest_algorithm}").digest(data);
            return toBase64(digest);
        }} catch (Exception e) {{
            throw new SdkException("Integrity sign failed: " + e.getMessage());
        }}
    }}

    private String toBase64(byte[] bytes) {{
        return Base64.encodeToString(bytes, Base64.NO_WRAP);
    }}
}}
'''

    @staticmethod
    def _dart_integrity_signer_content(c) -> str:
        algorithm = ApiSdkGeneratorClient._integrity_algorithm(c)
        if algorithm in {"HmacSHA1", "HmacSHA256"}:
            digest_name = "sha1" if algorithm == "HmacSHA1" else "sha256"
            return f'''import 'dart:convert' as convert;
import 'dart:typed_data';
import 'package:crypto/crypto.dart';

import 'generated/sdk_request_encryption_config.dart';
import 'sdk_exceptions.dart';

class IntegritySigner {{
  const IntegritySigner([this._defaultSecret]);

  final String? _defaultSecret;

  String sign(Uint8List data, [String? secret]) {{
    final effectiveSecret = secret ?? _defaultSecret ?? SdkRequestEncryptionConfig.integrityKey;
    if (effectiveSecret.isEmpty) {{
      throw const SdkException('Integrity key is empty');
    }}
    final key = convert.utf8.encode(effectiveSecret);
    final hmac = Hmac({digest_name}, key);
    return convert.base64Encode(hmac.convert(data).bytes);
  }}
}}
'''
        digest_name = {"MD5": "md5", "SHA1": "sha1", "SHA-1": "sha1", "SHA256": "sha256", "SHA-256": "sha256"}.get(algorithm, "sha1")
        return f'''import 'dart:convert' as convert;
import 'dart:typed_data';
import 'package:crypto/crypto.dart';

class IntegritySigner {{
  const IntegritySigner();

  String sign(Uint8List data, [String? secret]) {{
    return convert.base64Encode({digest_name}.convert(data).bytes);
  }}
}}
'''

    @staticmethod
    def _deterministic_integrity_signer_content(content, path, c):
        if not getattr(c, "_has_integrity", False):
            return content
        lower_path = path.replace("\\", "/").lower()
        if c.language == "kotlin" and (path.endswith("IntegritySigner.kt") or "class IntegritySigner" in content):
            return ApiSdkGeneratorClient._kotlin_integrity_signer_content(c)
        if c.language == "java" and (path.endswith("IntegritySigner.java") or "class IntegritySigner" in content):
            return ApiSdkGeneratorClient._java_integrity_signer_content(c)
        if c.language == "dart" and (lower_path.endswith("integrity_signer.dart") or "class IntegritySigner" in content):
            return ApiSdkGeneratorClient._dart_integrity_signer_content(c)
        return content

    @staticmethod
    def _fix_java_config_field_names(content, path, c):
        if not path.endswith(".java"):
            return content

        # Config class itself declares Java constants already. This fixer is for
        # AI-generated Java runtime/API files that accidentally use Kotlin/Dart
        # lower-camel field names.
        replacements = {
            "SdkDefaultHeaders.headers": "SdkDefaultHeaders.HEADERS",
            "SdkRequestEncryptionConfig.requestEncryptionEnabled": "SdkRequestEncryptionConfig.REQUEST_ENCRYPTION_ENABLED",
            "SdkRequestEncryptionConfig.xorKeyHeader": "SdkRequestEncryptionConfig.XOR_KEY_HEADER",
            "SdkRequestEncryptionConfig.xorKey": "SdkRequestEncryptionConfig.XOR_KEY",
            "SdkRequestEncryptionConfig.caesarShiftHeader": "SdkRequestEncryptionConfig.CAESAR_SHIFT_HEADER",
            "SdkRequestEncryptionConfig.caesarShift": "SdkRequestEncryptionConfig.CAESAR_SHIFT",
            "SdkRequestEncryptionConfig.vigenereKeyHeader": "SdkRequestEncryptionConfig.VIGENERE_KEY_HEADER",
            "SdkRequestEncryptionConfig.vigenereKey": "SdkRequestEncryptionConfig.VIGENERE_KEY",
            "SdkRequestEncryptionConfig.cryptoCombination": "SdkRequestEncryptionConfig.CRYPTO_COMBINATION",
            "SdkRequestEncryptionConfig.headerValueMixObfuscatedKeys": "SdkRequestEncryptionConfig.HEADER_VALUE_MIX_OBFUSCATED_KEYS",
            "SdkRequestEncryptionConfig.headerValueMixSrcChars": "SdkRequestEncryptionConfig.HEADER_VALUE_MIX_SRC_CHARS",
            "SdkRequestEncryptionConfig.headerValueMixMapChars": "SdkRequestEncryptionConfig.HEADER_VALUE_MIX_MAP_CHARS",
            "SdkRequestEncryptionConfig.integrityEnabled": "SdkRequestEncryptionConfig.INTEGRITY_ENABLED",
            "SdkRequestEncryptionConfig.integrityAlgorithm": "SdkRequestEncryptionConfig.INTEGRITY_ALGORITHM",
            "SdkRequestEncryptionConfig.integrityKey": "SdkRequestEncryptionConfig.INTEGRITY_KEY",
            "SdkRequestEncryptionConfig.integritySignHeader": "SdkRequestEncryptionConfig.INTEGRITY_SIGN_HEADER",
            "SdkRequestEncryptionConfig.integrityBeforeEncrypt": "SdkRequestEncryptionConfig.INTEGRITY_BEFORE_ENCRYPT",
        }
        for old, new in replacements.items():
            content = content.replace(old, new)

        is_generated_file = "/generated/" in path.replace("\\", "/")
        if not is_generated_file:
            if "SdkRequestEncryptionConfig." in content and f"import {c.package_name}.generated.SdkRequestEncryptionConfig;" not in content:
                content = ApiSdkGeneratorClient._ensure_java_import(
                    content,
                    f"import {c.package_name}.generated.SdkRequestEncryptionConfig;",
                )
            if "SdkDefaultHeaders." in content and f"import {c.package_name}.generated.SdkDefaultHeaders;" not in content:
                content = ApiSdkGeneratorClient._ensure_java_import(
                    content,
                    f"import {c.package_name}.generated.SdkDefaultHeaders;",
                )
            if "CryptoAlgorithm." in content and f"import {c.package_name}.generated.CryptoAlgorithm;" not in content:
                content = ApiSdkGeneratorClient._ensure_java_import(
                    content,
                    f"import {c.package_name}.generated.CryptoAlgorithm;",
                )
        return content

    @staticmethod
    def _fix_java_crypto_decrypt_headers(content: str, path: str) -> str:
        if not path.endswith(".java"):
            return content
        if "cryptoPipeline.decrypt" not in content and "CryptoPipeline.decrypt" not in content:
            return content
        content = re.sub(
            r'''(cryptoPipeline|CryptoPipeline)\.decrypt\(([^;\n,]+),\s*httpResponse\)''',
            r'''\1.decrypt(\2, httpResponse.getHeaders())''',
            content,
        )
        content = re.sub(
            r'''(cryptoPipeline|CryptoPipeline)\.decrypt\(([^;\n,]+),\s*response\)''',
            r'''\1.decrypt(\2, response.getHeaders())''',
            content,
        )
        return content

    @staticmethod
    def _fix_java_crypto_pipeline_construction(content: str, path: str) -> str:
        if not path.endswith(".java") or "new CryptoPipeline(" not in content:
            return content
        processor_arg = r'''new\s+(?:XorCryptoProcessor|CaesarCryptoProcessor|VigenereCryptoProcessor)\s*\(\s*\)'''
        pattern = re.compile(
            r'''new\s+CryptoPipeline\s*\(\s*'''
            + processor_arg
            + r'''(?:\s*,\s*'''
            + processor_arg
            + r''')*\s*\)''',
            re.DOTALL,
        )
        return pattern.sub("new CryptoPipeline()", content)

    @staticmethod
    def _fix_java_predefined_key_schema_access(content: str, path: str) -> str:
        return content

    @staticmethod
    def _fix_java_transport_and_checked_exceptions(content: str, path: str) -> str:
        if not path.endswith(".java"):
            return content

        if "client.newCall(builder.post(requestBody)).execute()" in content:
            content = content.replace(
                "client.newCall(builder.post(requestBody)).execute()",
                "client.newCall(builder.post(requestBody).build()).execute()",
            )

        if path.endswith("CryptoPipeline.java") or "class CryptoPipeline" in content:
            content = content.replace(
                "public byte[] encrypt(byte[] input) {",
                "public byte[] encrypt(byte[] input) throws SdkDecodeException {",
            )
            content = content.replace(
                "public byte[] decrypt(byte[] input, Map<String, String> responseHeaders) {",
                "public byte[] decrypt(byte[] input, Map<String, String> responseHeaders) throws SdkDecodeException {",
            )
            content = content.replace(
                "private static String requireHeader(Map<String, String> headers, String name, String desc) {",
                "private static String requireHeader(Map<String, String> headers, String name, String desc) throws SdkDecodeException {",
            )
            content = content.replace(
                "private static int parseIntHeader(Map<String, String> headers, String name, String desc) {",
                "private static int parseIntHeader(Map<String, String> headers, String name, String desc) throws SdkDecodeException {",
            )
        return content

    @staticmethod
    def _fix_header_map_type_consistency(content, path):
        # SDK internal header model is Map<String, String> for both request and response.
        # CryptoPipeline only needs single header value lookup by name.
        if (path.endswith(".kt") or path.endswith(".java")) and (
                "CryptoPipeline" in content or path.endswith("SdkApiClient.kt") or path.endswith("SdkApiClient.java")
        ):
            content = content.replace("Map<String, List<String>>", "Map<String, String>")
            # Kotlin extension old body
            content = content.replace("&& value.isNotEmpty()) {\n            return value.first()",
                                      ") {\n            return value")
            # Java old body
            content = content.replace(
                "&& entry.getValue() != null && !entry.getValue().isEmpty()) {\n                return entry.getValue().get(0);",
                ") {\n                return entry.getValue();")
        if path.endswith(".kt"):
            content = content.replace(
                "obfuscatedKeys = SdkRequestEncryptionConfig.headerValueMixObfuscatedKeys,",
                "obfuscatedKeys = SdkRequestEncryptionConfig.headerValueMixObfuscatedKeys.toSet(),",
            )
        if path.endswith(".dart") and (
                "CryptoPipeline" in content or "HttpResponse" in content or path.endswith("sdk_api_client.dart")
        ):
            content = content.replace("Map<String, List<String>>", "Map<String, String>")
            content = content.replace("entry.value.isNotEmpty", "entry.value.isNotEmpty")
            content = content.replace("return entry.value.first;", "return entry.value;")
        return content

    @staticmethod
    def _fix_kotlin_runtime_no_data_classes(content: str, path: str) -> str:
        if not path.endswith(".kt"):
            return content
        runtime_class_names = "ApiDefinition|HttpRequest|HttpResponse|BaseResponse"
        return re.sub(
            rf'''\bdata\s+class\s+({runtime_class_names})(?=\s*(?:<|\(|\s|\{{))''',
            r"class \1",
            content,
        )

    @staticmethod
    def _fix_kotlin_public_runtime_types(content: str, path: str) -> str:
        if not path.endswith(".kt"):
            return content
        content = re.sub(r"\binternal\s+class\s+GsonJsonValueEncoder\b", "class GsonJsonValueEncoder", content)
        content = re.sub(
            r"cryptoPipeline\s*=\s*CryptoPipeline\s*\(\s*xorProcessor\s*=\s*XorCryptoProcessor\s*\(\s*\)\s*,\s*caesarProcessor\s*=\s*CaesarCryptoProcessor\s*\(\s*\)\s*\)",
            "cryptoPipeline = CryptoPipeline()",
            content,
            flags=re.DOTALL,
        )
        if "SdkRequestCustomizationConfig." in content and ".generated.SdkRequestCustomizationConfig" not in content:
            package_match = re.search(r"^package\s+([\w.]+)", content, flags=re.MULTILINE)
            if package_match:
                content = add_import_after_package(
                    content,
                    f"import {package_match.group(1)}.generated.SdkRequestCustomizationConfig",
                )
        return content

    @staticmethod
    def _fix_kotlin_api_logging_runtime(content: str, path: str) -> str:
        """给 Kotlin Runtime 确定性接入 API 日志能力。"""
        normalized_path = path.replace("\\", "/")
        if normalized_path.endswith("/SdkApiClient.kt") or normalized_path.endswith("SdkApiClient.kt") or "class SdkApiClient" in content:
            content = ApiSdkGeneratorClient._patch_kotlin_sdk_api_client_logging(content)
        if normalized_path.endswith("/NetworkUtils.kt") or normalized_path.endswith("NetworkUtils.kt"):
            content = ApiSdkGeneratorClient._patch_kotlin_network_utils_logging(content)
        return content

    @staticmethod
    def _patch_kotlin_sdk_api_client_logging(content: str) -> str:
        from .common_utils import normalize_kotlin_sdk_logging_references
        content = normalize_kotlin_sdk_logging_references(content)
        if "class SdkApiClient" not in content:
            return content

        if not re.search(r"\bloggingConfig\s*:\s*SdkApiLoggingConfig", content):
            content = re.sub(
                r'''(private\s+val\s+customizationProcessor\s*:\s*RequestCustomizationProcessor\s*=\s*RequestCustomizationProcessor\(\))\s*\)\s*\{''',
                r'''\1,
    private val loggingConfig: SdkApiLoggingConfig = SdkApiLoggingConfig()
) {''',
                content,
                count=1,
            )

        if "private val apiLogger = SdkApiLogger(loggingConfig)" not in content:
            declaration = re.search(r"class\s+SdkApiClient\s*\(", content)
            if declaration:
                params_end = ApiSdkGeneratorClient._kotlin_balanced_end(content, declaration.end() - 1)
                brace = content.find("{", params_end)
                if brace >= 0:
                    content = content[:brace + 1] + "\n    private val apiLogger = SdkApiLogger(loggingConfig)\n" + content[brace + 1:]

        logger_field = "private val apiLogger = SdkApiLogger(loggingConfig)"
        if "callProtobuf" in content and "fun logProtobufResponse(" not in content and logger_field in content:
            content = content.replace(logger_field, logger_field + """

    internal fun logProtobufResponse(api: ApiDefinition, decoded: () -> Map<String, Any?>) {
        apiLogger.logProtobufResponse(api, decoded)
    }""", 1)

        encoded_pattern = "val encodedValue = requestEncoder(request)\n        val rawRequestBody = jsonValueEncoder.encode(encodedValue)"
        encoded_replacement = "val encodedValue = requestEncoder(request)\n        apiLogger.logCallStart(api)\n        apiLogger.logRequestData(api, encodedValue)\n        val rawRequestBody = jsonValueEncoder.encode(encodedValue)"
        while encoded_pattern in content:
            content = content.replace(encoded_pattern, encoded_replacement, 1)

        if "apiLogger.logRequestData(api, formFields)" not in content:
            content = content.replace(
                "val multipartBuilder = MultipartBody.Builder().setType(MultipartBody.FORM)",
                "apiLogger.logCallStart(api)\n        apiLogger.logRequestData(api, formFields)\n        val multipartBuilder = MultipartBody.Builder().setType(MultipartBody.FORM)",
            )

        if 'apiLogger.logRawRequestBody(api, "beforeCrypto",' not in content:
            content = content.replace(
                "headers.putAll(api.defaultHeaders)",
                "headers.putAll(api.defaultHeaders)\n        apiLogger.logRawRequestBody(api, \"beforeCrypto\", rawRequestBody)",
                1,
            )

        if "apiLogger.logNetworkRequest(api, requestUrl, headers, requestBody)" not in content:
            content = content.replace(
                "val httpResponse = transport.execute(\n            HttpRequest(\n                url = buildUrl(api.obfuscatedUri),",
                "val requestUrl = buildUrl(api.obfuscatedUri)\n        apiLogger.logNetworkRequest(api, requestUrl, headers, requestBody)\n\n        val httpResponse = transport.execute(\n            HttpRequest(\n                url = requestUrl,",
                1,
            )

        if "apiLogger.logNetworkResponse(api, httpResponse.headers, httpResponse.body)" not in content:
            content = content.replace(
                "if (httpResponse.statusCode !in 200..299) {",
                "apiLogger.logNetworkResponse(api, httpResponse.headers, httpResponse.body)\n\n        if (httpResponse.statusCode !in 200..299) {",
                1,
            )

        if "apiLogger.logDecodedResponseBody(api, decodedResponseBody)" not in content:
            content = re.sub(
                r'''return\s+try\s*\{\s*cryptoPipeline\.decrypt\(responseBody,\s*httpResponse\.headers\)\s*\}\s*catch\s*\(exception:\s*SdkDecodeException\)\s*\{\s*throw\s+exception\s*\}\s*catch\s*\(exception:\s*Exception\)\s*\{\s*throw\s+SdkDecodeException\("Unable to decrypt response body",\s*exception\)\s*\}''',
                '''val decodedResponseBody = try {
            cryptoPipeline.decrypt(responseBody, httpResponse.headers)
        } catch (exception: SdkDecodeException) {
            throw exception
        } catch (exception: Exception) {
            throw SdkDecodeException("Unable to decrypt response body", exception)
        }
        apiLogger.logDecodedResponseBody(api, decodedResponseBody)
        return decodedResponseBody''',
                content,
                count=1,
                flags=re.DOTALL,
            )

        if "apiLogger.logResponseEnvelope(api, envelopeMap)" not in content:
            content = content.replace(
                "val envelopeMap = jsonCodec.fromJson(responseBody)",
                "val envelopeMap = jsonCodec.fromJson(responseBody)\n        apiLogger.logResponseEnvelope(api, envelopeMap)",
                1,
            )

        # Migrate the AI dispatcher to the single deterministic logger.
        content = re.sub(r"^[ \t]*private val logger = SdkApiLogDispatcher\(loggingConfig\)\s*\n", "", content, flags=re.MULTILINE)
        content = content.replace(
            "logger.request(api.obfuscatedUri, headers, outgoingBody)",
            "apiLogger.logNetworkRequest(api, baseUrl.trimEnd('/') + \"/\" + api.obfuscatedUri.trimStart('/'), headers, outgoingBody)",
        )
        content = content.replace(
            "logger.response(api.obfuscatedUri, httpResponse.statusCode, httpResponse.headers, httpResponse.body)",
            "apiLogger.logNetworkResponse(api, httpResponse.headers, httpResponse.body)",
        )
        # Older patches may already have inserted this response log below the legacy one.
        response_log = "apiLogger.logNetworkResponse(api, httpResponse.headers, httpResponse.body)"
        if content.count(response_log) > 1:
            first = content.find(response_log) + len(response_log)
            content = content[:first] + content[first:].replace(response_log, "")
        content = re.sub(
            r"(val encodedValue = requestEncoder\(request\)\n)(?![ \t]*apiLogger.logCallStart)",
            r"\1        apiLogger.logCallStart(api)\n        apiLogger.logRequestData(api, encodedValue)\n",
            content,
        )
        content = re.sub(
            r"(val envelopeMap = jsonCodec.fromJson\([^\n]+\)\n)(?![ \t]*apiLogger.logResponseEnvelope)",
            r"\1        apiLogger.logResponseEnvelope(api, envelopeMap)\n",
            content,
        )
        if "originalBody: ByteArray" in content:
            content = content.replace('apiLogger.logRawRequestBody(api, "beforeCrypto", rawRequestBody)',
                                      'apiLogger.logRawRequestBody(api, "beforeCrypto", originalBody)')
        content = content.replace(
            "responseBody = cryptoPipeline.decrypt(responseBody, httpResponse.headers)\n",
            "responseBody = cryptoPipeline.decrypt(responseBody, httpResponse.headers)\n        apiLogger.logDecodedResponseBody(api, responseBody)\n",
        ) if "apiLogger.logDecodedResponseBody(api, responseBody)" not in content else content
        if "apiLogger.logRequestData(api, formFields)" not in content:
            content = content.replace("val multipart = buildMultipart(fileFieldName, file, formFields)",
                                      "apiLogger.logCallStart(api)\n        apiLogger.logRequestData(api, formFields)\n        val multipart = buildMultipart(fileFieldName, file, formFields)")
        # Remove AI-only logging helpers whose API is incompatible with Python's logger.
        content = re.sub(r"^[ \t]*private val logger = SdkApiLogger\(loggingConfig\)\s*\n", "", content, flags=re.MULTILINE)
        for helper in ("logRequest", "logResponseBody"):
            match = re.search(rf"^[ \t]*private fun {helper}\(", content, flags=re.MULTILINE)
            if match:
                params_end = ApiSdkGeneratorClient._kotlin_balanced_end(content, match.end() - 1)
                body_start = content.find("{", params_end)
                body_end = ApiSdkGeneratorClient._kotlin_balanced_end(content, body_start, "{", "}")
                content = content[:match.start()] + content[body_end:]
        while match := re.search(r"^[ \t]*logger\.(?:log|logRequest|logResponse|request|response)\(", content, flags=re.MULTILINE):
            end = ApiSdkGeneratorClient._kotlin_balanced_end(content, match.end() - 1)
            content = content[:match.start()] + content[end:]
        content = content.replace("logResponseBody(api, envelopeMap)", "apiLogger.logResponseEnvelope(api, envelopeMap)")
        from .common_utils import normalize_kotlin_sdk_logging_references
        content = normalize_kotlin_sdk_logging_references(content)
        content = re.sub(
            r"(val response = transport.execute\()",
            "apiLogger.logNetworkRequest(api, baseUrl.trimEnd('/') + \"/\" + api.obfuscatedUri.trimStart('/'), headers, outgoingBody)\n        " + r"\1",
            content,
        ) if "val response = transport.execute(" in content and "apiLogger.logNetworkRequest" not in content else content
        match = re.search(r"val response = transport.execute\(", content)
        if match and "apiLogger.logNetworkResponse(api, response.headers, response.body)" not in content:
            end = ApiSdkGeneratorClient._kotlin_balanced_end(content, match.end() - 1)
            content = content[:end] + "\n        apiLogger.logNetworkResponse(api, response.headers, response.body)" + content[end:]
        if "rawBody: ByteArray" in content:
            content = content.replace('apiLogger.logRawRequestBody(api, "beforeCrypto", rawRequestBody)',
                                      'apiLogger.logRawRequestBody(api, "beforeCrypto", rawBody)')
        # Normalize each method using its own parameters and actual HttpRequest body.
        # AI variable names vary; never infer byte variables from another method.
        helper_names = ("originUri", "mapLoggingKeys", "logRequestBody", "logRequestHeaders",
                        "logResponseHeaders", "logBinaryResponseBody")
        for helper in helper_names:
            declaration = re.search(rf"^[ \t]*private fun {helper}\(", content, flags=re.MULTILINE)
            if declaration:
                end = ApiSdkGeneratorClient._kotlin_balanced_end(content, declaration.end() - 1)
                brace = content.find("{", end)
                end = ApiSdkGeneratorClient._kotlin_balanced_end(content, brace, "{", "}")
                content = content[:declaration.start()] + content[end:]
            while call := re.search(rf"^[ \t]*{helper}\(", content, flags=re.MULTILINE):
                end = ApiSdkGeneratorClient._kotlin_balanced_end(content, call.end() - 1)
                content = content[:call.start()] + content[end:]
        methods = list(re.finditer(r"\bfun\s+(?:<[^\n]+?>\s*)?\w+\(", content))
        for method in reversed(methods):
            params_end = ApiSdkGeneratorClient._kotlin_balanced_end(content, method.end() - 1)
            brace = content.find("{", params_end)
            if brace < 0:
                continue
            end = ApiSdkGeneratorClient._kotlin_balanced_end(content, brace, "{", "}")
            body = content[brace:end]
            params = content[method.end():params_end - 1]
            byte_param = re.search(r"\b(\w+)\s*:\s*ByteArray\b", params)
            if byte_param:
                body = re.sub(r'(apiLogger\.logRawRequestBody\(api, "beforeCrypto", )\w+(\))',
                              rf'\g<1>{byte_param.group(1)}\2', body)
            request_body = re.search(r"HttpRequest\([\s\S]*?\bbody\s*=\s*(\w+)", body)
            request_body_name = request_body.group(1) if request_body else None
            if request_body_name is None:
                request_call = re.search(r"\bHttpRequest\(", body)
                if request_call:
                    call_end = ApiSdkGeneratorClient._kotlin_balanced_end(body, request_call.end() - 1)
                    args = body[request_call.end():call_end - 1]
                    # Positional HttpRequest(url, headers.toMap(), body), split only at top level.
                    parts, start, depth = [], 0, 0
                    for index, char in enumerate(args):
                        if char in "([{":
                            depth += 1
                        elif char in ")]}":
                            depth -= 1
                        elif char == "," and depth == 0:
                            parts.append(args[start:index].strip())
                            start = index + 1
                    parts.append(args[start:].strip())
                    if len(parts) == 3 and re.fullmatch(r"\w+", parts[2]):
                        request_body_name = parts[2]
            if request_body_name:
                body = re.sub(r'(apiLogger\.logNetworkRequest\(api, [^\n]+, headers, )\w+(\))',
                              rf'\g<1>{request_body_name}\2', body)
            body = re.sub(
                r"(apiLogger\.logResponseEnvelope\(api, envelopeMap\)\n)(?:[ \t]*apiLogger\.logResponseEnvelope\(api, envelopeMap\)\n)+",
                r"\1", body,
            )
            if "apiLogger.logDecodedResponseBody" not in body:
                body = re.sub(r"return cryptoPipeline.decrypt\(([^\n]+)\)",
                              r"val decodedResponseBody = cryptoPipeline.decrypt(\1)\n        apiLogger.logDecodedResponseBody(api, decodedResponseBody)\n        return decodedResponseBody", body)
            body = re.sub(r"(?m)^[ \t]+$", "", body)
            body = re.sub(r"\n{3,}", "\n\n", body)
            content = content[:brace] + body + content[end:]
        return re.sub(r"\n{3,}", "\n\n", content)

    @staticmethod
    def _normalize_kotlin_logging_files(files, c):
        """Python owns logging types; remove AI declarations even in mixed files."""
        if c.language != "kotlin":
            return
        canonical = {
            kt_root_path(c, "SdkApiLoggingConfig.kt"): kt_api_logging_config(c),
            kt_root_path(c, "SdkApiLogger.kt"): kt_api_logger(c),
        }
        reserved = "SdkApiLogger|SdkApiLoggingConfig|SdkApiLoggingLevel|SdkApiLogLevel|SdkApiLogDispatcher"
        declaration = re.compile(
            rf"^[ \t]*(?:(?:internal|private|public|fun|data|enum)\s+)*(?:class|interface|object)\s+(?:{reserved})\b",
            re.MULTILINE,
        )
        for item in files:
            if not item["path"].endswith(".kt"):
                continue
            if item["path"] in canonical:
                item["content"] = canonical.pop(item["path"])
                continue
            content = item["content"]
            while match := declaration.search(content):
                cursor = match.end()
                # Skip the constructor before looking for a declaration body.
                while cursor < len(content) and content[cursor] in " \t":
                    cursor += 1
                if cursor < len(content) and content[cursor] == "(":
                    cursor = ApiSdkGeneratorClient._kotlin_balanced_end(content, cursor)
                tail = re.match(r"[ \t\r\n]*\{", content[cursor:])
                if tail:
                    start = cursor + tail.end() - 1
                    cursor = ApiSdkGeneratorClient._kotlin_balanced_end(content, start, "{", "}")
                content = content[:match.start()] + content[cursor:]
            if not re.search(r"\b(?:class|interface|object|fun|val|var|typealias)\s+", content):
                package = re.search(r"^package[^\n]+", content, flags=re.MULTILINE)
                content = (package.group() + "\n\n" if package else "") + "// Logging types are generated in SdkApiLoggingConfig.kt and SdkApiLogger.kt.\n"
            if "class SdkApiClient" in content:
                content = ApiSdkGeneratorClient._patch_kotlin_sdk_api_client_logging(content)
            if "fun create(" in content and "SdkApiClient(" in content:
                content = ApiSdkGeneratorClient._patch_kotlin_network_utils_logging(content)
            item["content"] = content
        files.extend({"path": path, "content": content} for path, content in canonical.items())
        combined = "\n".join(item["content"] for item in files if item["path"].endswith(".kt"))
        for name in ("SdkApiLogger", "SdkApiLoggingConfig", "SdkApiLoggingLevel"):
            count = len(re.findall(rf"\b(?:class|interface|object)\s+{name}\b", combined))
            if count != 1:
                raise ApiSdkGeneratorError(f"Kotlin logging type {name} has {count} declarations")
        if re.search(r"\b(?:SdkApiLogDispatcher|SdkApiLogLevel)\b", combined):
            raise ApiSdkGeneratorError("Unsupported AI logging references remain in Kotlin runtime")

    @staticmethod
    def _kotlin_balanced_end(content: str, start: int, opening: str = "(", closing: str = ")") -> int:
        """Locate balanced Kotlin delimiters, ignoring strings and comments."""
        tokens = re.compile(r'"""[\s\S]*?"""|"(?:\\.|[^"\\])*"|\'(?:\\.|[^\'\\])*\'|//[^\n]*|/\*[\s\S]*?\*/|[(){}]')
        depth = 0
        for token in tokens.finditer(content, start):
            value = token.group()
            if value == opening:
                depth += 1
            elif value == closing:
                depth -= 1
                if depth == 0:
                    return token.end()
        raise ApiSdkGeneratorError("Unbalanced Kotlin logging declaration")

    @staticmethod
    def _patch_kotlin_network_utils_logging(content: str) -> str:
        from .common_utils import normalize_kotlin_sdk_logging_references
        content = normalize_kotlin_sdk_logging_references(content)
        if "fun create(" not in content or "SdkApiClient(" not in content:
            return content
        match = re.search(r"fun create\(", content)
        params_end = ApiSdkGeneratorClient._kotlin_balanced_end(content, match.end() - 1)
        # An entry may be an object or a top-level factory, not a class.
        # Use this factory's declared return type rather than an unrelated class.
        return_match = re.match(r"\s*:\s*([A-Za-z_]\w*(?:\.[A-Za-z_]\w*)*)\s*\{", content[params_end:])
        if not return_match:
            return content
        sdk_name = return_match.group(1)
        body_start = params_end + return_match.end() - 1
        body_end = ApiSdkGeneratorClient._kotlin_balanced_end(content, body_start, "{", "}")
        # The Android SDK entry has a fixed contract; keep its base URL default.
        params = content[match.end():params_end - 1]
        base_default = re.search(r"baseUrl\s*:\s*String\s*=\s*(\"[^\"]*\"|[\w.]+)", params)
        default = base_default.group(1) if base_default else '"https://api.example.com"'
        client = '''SdkApiClient(
                    baseUrl = baseUrl,
                    transport = OkHttpTransport(okHttpClient),
                    jsonCodec = GsonJsonCodec(),
                    loggingConfig = loggingConfig
                )'''
        if "requestHeadersProvider" in params:
            client = client.replace("loggingConfig = loggingConfig", "loggingConfig = loggingConfig,\n                    requestHeadersProvider = requestHeadersProvider")
        result = client if sdk_name.split(".")[-1] == "SdkApiClient" else f"{sdk_name}(\n                {client}\n            )"
        provider_param = ",\n            requestHeadersProvider: () -> Map<String, String> = { emptyMap() }" if "requestHeadersProvider" in params else ""
        replacement = f'''fun create(
            baseUrl: String = {default},
            okHttpClient: OkHttpClient = OkHttpClient(),
            loggingConfig: SdkApiLoggingConfig = SdkApiLoggingConfig(){provider_param}
        ): {sdk_name} {{
            return {result}
        }}'''
        rewritten = content[:match.start()] + replacement + content[body_end:]
        if "import okhttp3.OkHttpClient" not in rewritten:
            package = re.search(r"^package[^\n]+", rewritten, flags=re.MULTILINE)
            position = package.end() if package else 0
            rewritten = rewritten[:position] + "\n\nimport okhttp3.OkHttpClient\n" + rewritten[position:]
        return rewritten

    @staticmethod
    def _fix_java_api_logging_runtime(content: str, path: str) -> str:
        normalized_path = path.replace("\\", "/")
        if normalized_path.endswith("/SdkApiClient.java") or normalized_path.endswith("SdkApiClient.java") or "class SdkApiClient" in content:
            content = ApiSdkGeneratorClient._patch_java_sdk_api_client_logging(content)
        if normalized_path.endswith(".java") and "static" in content and " create(" in content and "new SdkApiClient(" in content:
            content = ApiSdkGeneratorClient._patch_java_sdk_entry_logging(content)
        return content

    @staticmethod
    def _patch_java_sdk_api_client_logging(content: str) -> str:
        if "class SdkApiClient" not in content:
            return content
        content = ApiSdkGeneratorClient._ensure_java_import(content, "import java.util.Collections;")
        if "private final SdkApiLogger apiLogger;" not in content:
            content = re.sub(
                r'''(public\s+class\s+SdkApiClient\s*\{)''',
                r'''\1
    private final SdkApiLogger apiLogger;
''',
                content,
                count=1,
            )
        if "SdkApiLoggingConfig loggingConfig" not in content:
            content = re.sub(
                r'''(RequestCustomizationProcessor\s+customizationProcessor)\s*\)\s*\{''',
                r'''\1,
            SdkApiLoggingConfig loggingConfig
    ) {''',
                content,
                count=1,
            )
        if "this.apiLogger = new SdkApiLogger" not in content:
            content = re.sub(
                r'''(public\s+SdkApiClient\s*\([^\{]+\)\s*\{)''',
                r'''\1
        this.apiLogger = new SdkApiLogger(loggingConfig == null ? new SdkApiLoggingConfig() : loggingConfig);
''',
                content,
                count=1,
                flags=re.DOTALL,
            )
        # If the constructor has fewer params and the regex above did not add loggingConfig,
        # keep generated code compilable by initializing with the default config.
        content = content.replace(
            "this.apiLogger = new SdkApiLogger(loggingConfig == null ? new SdkApiLoggingConfig() : loggingConfig);",
            "this.apiLogger = new SdkApiLogger(new SdkApiLoggingConfig());" if "SdkApiLoggingConfig loggingConfig" not in content else "this.apiLogger = new SdkApiLogger(loggingConfig == null ? new SdkApiLoggingConfig() : loggingConfig);",
            1,
        )

        for pattern in [
            "Object encodedValue = requestEncoder.encode(request);",
            "Object encodedValue = requestEncoder.apply(request);",
        ]:
            if pattern in content and "apiLogger.logRequestData(api, encodedValue);" not in content:
                content = content.replace(pattern, pattern + "\n        apiLogger.logCallStart(api);\n        apiLogger.logRequestData(api, encodedValue);", 1)
        if "apiLogger.logRequestData(api, formFields);" not in content:
            content = content.replace(
                "String boundary = \"----SdkMultipartBoundary\"",
                "apiLogger.logCallStart(api);\n        apiLogger.logRequestData(api, formFields);\n        String boundary = \"----SdkMultipartBoundary\"",
            )
            content = content.replace(
                "String boundary = \"----SdkMultipartBoundary\"",
                "apiLogger.logCallStart(api);\n        apiLogger.logRequestData(api, fields);\n        String boundary = \"----SdkMultipartBoundary\"",
                1,
            ) if "apiLogger.logRequestData(api, formFields);" not in content and "Map<String, Object> fields" in content else content
        if "apiLogger.logRawRequestBody(api, \"beforeCrypto\", rawRequestBody);" not in content:
            content = content.replace(
                "Map<String, String> headers = new LinkedHashMap<>();",
                "apiLogger.logRawRequestBody(api, \"beforeCrypto\", rawRequestBody);\n        Map<String, String> headers = new LinkedHashMap<>();",
                1,
            )
        if "apiLogger.logNetworkRequest(api," not in content:
            content = re.sub(
                r'''HttpRequest\s+(\w+)\s*=\s*new\s+HttpRequest\(\s*buildUrl\((?:api\.getObfuscatedUri\(\)|api\.obfuscatedUri)\)\s*,\s*headers\s*,\s*requestBody\s*\)\s*;''',
                r'''String requestUrl = buildUrl(api.getObfuscatedUri());
        apiLogger.logNetworkRequest(api, requestUrl, headers, requestBody);
        HttpRequest \1 = new HttpRequest(requestUrl, headers, requestBody);''',
                content,
                count=1,
                flags=re.DOTALL,
            )
        if "apiLogger.logNetworkResponse(api," not in content:
            content = re.sub(
                r'''(HttpResponse\s+\w+\s*=\s*transport\.execute\([^;]+;)(\s*)''',
                r'''\1\2apiLogger.logNetworkResponse(api, httpResponse.getHeaders(), httpResponse.getBody());\2''',
                content,
                count=1,
                flags=re.DOTALL,
            )
        if "apiLogger.logDecodedResponseBody(api," not in content:
            content = content.replace(
                "return responseBytes;",
                "apiLogger.logDecodedResponseBody(api, responseBytes);\n        return responseBytes;",
                1,
            )
        if "apiLogger.logResponseEnvelope(api," not in content:
            content = re.sub(
                r'''(Map\s*<\s*String\s*,\s*Object\s*>\s+envelopeMap\s*=\s*jsonCodec\.fromJson\([^;]+;)
''',
                r'''\1
        apiLogger.logResponseEnvelope(api, envelopeMap);
''',
                content,
                count=1,
            )
        return content

    @staticmethod
    def _patch_java_sdk_entry_logging(content: str) -> str:
        if "loggingConfig" not in content:
            content = re.sub(
                r'''(OkHttpClient\s+\w+\s*)\)\s*\{''',
                r'''\1,
            SdkApiLoggingConfig loggingConfig
    ) {''',
                content,
                count=1,
            )
        if "loggingConfig == null ? new SdkApiLoggingConfig() : loggingConfig" not in content:
            content = content.replace(
                "new SdkApiClient(",
                "new SdkApiClient(",
                1,
            )
            content = re.sub(
                r'''(jsonCodec\s*=\s*new\s+\w+JsonCodec\(\)|new\s+\w+JsonCodec\(\))\s*\)''',
                r'''\1,
                    loggingConfig == null ? new SdkApiLoggingConfig() : loggingConfig)''',
                content,
                count=1,
            )
        return content

    @staticmethod
    def _fix_dart_api_logging_runtime(content: str, path: str, c: SdkGenerateConfig) -> str:
        normalized_path = path.replace("\\", "/")
        if normalized_path.endswith("/sdk_api_client.dart") or normalized_path.endswith("sdk_api_client.dart") or "class SdkApiClient" in content:
            content = ApiSdkGeneratorClient._patch_dart_sdk_api_client_logging(content)
        sdk_file = f"{to_snake(c.sdk_name)}.dart"
        if normalized_path.endswith("/" + sdk_file) or normalized_path.endswith(sdk_file):
            content = ApiSdkGeneratorClient._patch_dart_sdk_entry_logging(content)
        return content

    @staticmethod
    def _patch_dart_sdk_api_client_logging(content: str) -> str:
        if "class SdkApiClient" not in content:
            return content
        content = ApiSdkGeneratorClient._ensure_dart_import(content, "import 'sdk_api_logging_config.dart';")
        content = ApiSdkGeneratorClient._ensure_dart_import(content, "import 'sdk_api_logger.dart';")
        if "final SdkApiLoggingConfig loggingConfig;" not in content:
            content = re.sub(r'''(class\s+SdkApiClient\s*\{)''', r'''\1
  final SdkApiLoggingConfig loggingConfig;
  late final SdkApiLogger apiLogger = SdkApiLogger(loggingConfig);
''', content, count=1)
        if "this.loggingConfig = const SdkApiLoggingConfig()" not in content:
            content = re.sub(r'''(this\.[A-Za-z0-9_]+\s*,\s*\n\s*\})''', r'''\1,
    this.loggingConfig = const SdkApiLoggingConfig(),''', content, count=1)
            content = content.replace("},,", "},")
        if "apiLogger.logRequestData(api, encodedValue);" not in content:
            content = content.replace(
                "final encodedValue = requestEncoder(request);",
                "final encodedValue = requestEncoder(request);\n    apiLogger.logCallStart(api);\n    apiLogger.logRequestData(api, encodedValue);",
            )
        if "apiLogger.logRequestData(api, formFields);" not in content:
            content = content.replace(
                "final boundary = '----SdkMultipartBoundary",
                "apiLogger.logCallStart(api);\n    apiLogger.logRequestData(api, formFields);\n    final boundary = '----SdkMultipartBoundary",
            )
        if "apiLogger.logRawRequestBody(api, 'beforeCrypto'," not in content:
            content = content.replace(
                "final headers = <String, String>{...api.defaultHeaders};",
                "apiLogger.logRawRequestBody(api, 'beforeCrypto', rawRequestBody);\n    final headers = <String, String>{...api.defaultHeaders};",
                1,
            )
        if "apiLogger.logNetworkRequest(api," not in content:
            content = content.replace(
                "url: buildUrl(api.obfuscatedUri),",
                "url: requestUrl,",
                1,
            )
            content = content.replace(
                "final httpResponse = await transport.execute(",
                "final requestUrl = buildUrl(api.obfuscatedUri);\n    apiLogger.logNetworkRequest(api, requestUrl, headers, requestBody);\n    final httpResponse = await transport.execute(",
                1,
            )
        if "apiLogger.logNetworkResponse(api," not in content:
            content = content.replace(
                "if (httpResponse.statusCode < 200 || httpResponse.statusCode > 299)",
                "apiLogger.logNetworkResponse(api, httpResponse.headers, httpResponse.body);\n\n    if (httpResponse.statusCode < 200 || httpResponse.statusCode > 299)",
                1,
            )
        if "apiLogger.logDecodedResponseBody(api," not in content:
            content = content.replace(
                "return responseBytes;",
                "apiLogger.logDecodedResponseBody(api, responseBytes);\n    return responseBytes;",
                1,
            )
        if "apiLogger.logResponseEnvelope(api," not in content:
            content = content.replace(
                "final envelopeMap = jsonCodec.fromJson(responseBody);",
                "final envelopeMap = jsonCodec.fromJson(responseBody);\n    apiLogger.logResponseEnvelope(api, envelopeMap);",
                1,
            )
        return content

    @staticmethod
    def _patch_dart_sdk_entry_logging(content: str) -> str:
        if "SdkApiLoggingConfig" not in content:
            content = ApiSdkGeneratorClient._ensure_dart_import(content, "import 'sdk_api_logging_config.dart';")
        if "loggingConfig = const SdkApiLoggingConfig()" not in content:
            content = re.sub(r'''(OkHttpClient\s+\w+\s*,?\s*)''', r'''\1''', content, count=1)
            content = re.sub(r'''(\{\s*String\s+baseUrl\s*=\s*[^,}]+)''', r'''\1,
    SdkApiLoggingConfig loggingConfig = const SdkApiLoggingConfig()''', content, count=1)
        if "loggingConfig: loggingConfig" not in content:
            content = re.sub(r'''(jsonCodec\s*:\s*\w+JsonCodec\(\))''', r'''\1,
      loggingConfig: loggingConfig''', content, count=1)
        return content

    @staticmethod
    def _fix_kotlin_crypto_processor_contract(content: str, path: str) -> str:
        if not path.endswith(".kt"):
            return content
        if not any(name in content for name in (
                "XorCryptoProcessor",
                "CaesarCryptoProcessor",
                "VigenereCryptoProcessor",
                "CryptoPipeline",
        )):
            return content

        for name in ("XorCryptoProcessor", "CaesarCryptoProcessor", "VigenereCryptoProcessor"):
            content = re.sub(r"\bobject\s+" + name + r"\b", "class " + name, content)

        if "class SdkApiClient" in content or path.endswith("SdkApiClient.kt"):
            used_static_crypto_pipeline = "CryptoPipeline.encrypt(" in content or "CryptoPipeline.decrypt(" in content
            content = content.replace("CryptoPipeline.encrypt(", "cryptoPipeline.encrypt(")
            content = content.replace("CryptoPipeline.decrypt(", "cryptoPipeline.decrypt(")
            content = re.sub(
                r'''cryptoPipeline\.decrypt\(([^\n,]+),\s*httpResponse\)''',
                r'''cryptoPipeline.decrypt(\1, httpResponse.headers)''',
                content,
            )
            content = re.sub(
                r'''cryptoPipeline\.decrypt\(([^\n,]+),\s*response\)''',
                r'''cryptoPipeline.decrypt(\1, response.headers)''',
                content,
            )
            content = re.sub(
                r'''cryptoPipeline\.encrypt\(([^\n,]+),\s*headers\)''',
                r'''cryptoPipeline.encrypt(\1)''',
                content,
            )
            has_instance_crypto_pipeline = re.search(
                r'''(?:private\s+)?val\s+cryptoPipeline\s*(?::\s*CryptoPipeline\s*)?(?:=|,)''',
                content,
            )
            if "cryptoPipeline" in content and not has_instance_crypto_pipeline and (used_static_crypto_pipeline or "CryptoPipeline" in content):
                primary_ctor = re.search(r'''class\s+SdkApiClient\s*\((?P<body>[\s\S]*?)\)\s*\{''', content)
                if primary_ctor and "CryptoPipeline" not in primary_ctor.group("body"):
                    body = primary_ctor.group("body").rstrip()
                    if body.strip():
                        new_body = body + ",\n    private val cryptoPipeline: CryptoPipeline = CryptoPipeline()\n"
                    else:
                        new_body = "\n    private val cryptoPipeline: CryptoPipeline = CryptoPipeline()\n"
                    content = content[:primary_ctor.start("body")] + new_body + content[primary_ctor.end("body"):]

        if "class XorCryptoProcessor" in content or "class VigenereCryptoProcessor" in content:
            content = re.sub(
                r'''fun\s+(encrypt|decrypt)\s*\(\s*input\s*:\s*ByteArray\s*,\s*key\s*:\s*ByteArray\s*\)''',
                r'''fun \1(input: ByteArray, key: String)''',
                content,
            )
            content = content.replace("key[i % key.size].toInt()", "keyBytes[i % keyBytes.size].toInt()")
            content = content.replace("key[i % key.size]", "keyBytes[i % keyBytes.size]")

        if any(f"class {name}" in content for name in (
                "XorCryptoProcessor", "CaesarCryptoProcessor", "VigenereCryptoProcessor")):
            content = ApiSdkGeneratorClient._fix_kotlin_crypto_processor_locals(content)

        return content

    @staticmethod
    def _fix_kotlin_crypto_processor_locals(content: str) -> str:
        """修复 Kotlin 加密处理函数中常见局部变量的重复声明。"""
        function_pattern = re.compile(
            r'''fun\s+\w+\s*\((?P<parameters>[^)]*)\)\s*:\s*ByteArray\s*\{'''
        )
        function_ranges = []
        for match in function_pattern.finditer(content):
            brace_start = content.find("{", match.start(), match.end())
            depth = 0
            index = brace_start
            while index < len(content):
                if content[index] == "{":
                    depth += 1
                elif content[index] == "}":
                    depth -= 1
                    if depth == 0:
                        function_ranges.append((brace_start + 1, index, "key: String" in match.group("parameters")))
                        break
                index += 1

        for body_start, body_end, has_string_key in reversed(function_ranges):
            body = content[body_start:body_end]
            declarations_by_name: Dict[str, List[Any]] = {}
            for declaration in re.finditer(
                    r'''(?m)^[ \t]*(?:val|var)\s+(?P<name>keyBytes|normalizedShift|output)\s*=.*(?:\n|$)''',
                    body,
            ):
                declarations_by_name.setdefault(declaration.group("name"), []).append(declaration)
            duplicate_declarations = [
                declaration
                for declarations in declarations_by_name.values()
                for declaration in declarations[1:]
            ]
            for declaration in sorted(duplicate_declarations, key=lambda item: item.start(), reverse=True):
                body = body[:declaration.start()] + body[declaration.end():]

            if has_string_key and "keyBytes[" in body and not re.search(
                    r'''\b(?:val|var)\s+keyBytes\s*=''', body):
                output_match = re.search(r'''(?m)^(?P<indent>[ \t]*)val\s+output\s*=''', body)
                if output_match:
                    declaration = f"{output_match.group('indent')}val keyBytes = key.encodeToByteArray()\n"
                    body = body[:output_match.start()] + declaration + body[output_match.start():]
            content = content[:body_start] + body + content[body_end:]
        return content

    @staticmethod
    def _fix_customization_flow_contract(content: str, path: str) -> str:
        if path.endswith(".md"):
            return content

        if "Customization" in content or "customization" in content:
            content = content.replace("URLEncoder.encode(parts.joinToString(\"&\"), \"UTF-8\")",
                                      "parts.joinToString(\"&\")")
            content = content.replace("URLEncoder.encode(parts.joinToString(\"&\"), StandardCharsets.UTF_8.name())",
                                      "parts.joinToString(\"&\")")
            content = content.replace("Uri.encodeComponent(parts.join('&'))", "parts.join('&')")
            content = content.replace("Uri.encodeComponent(parts.joinToString('&'))", "parts.joinToString('&')")
            content = content.replace("encodeURIComponent(parts.join('&'))", "parts.join('&')")

        if path.endswith("SdkApiClient.kt") or "class SdkApiClient" in content:
            early_kotlin_request_gzip = re.compile(
                r'''\n\s*requestBody\s*=\s*requestCustomizationProcessor\.processRequestBody\(api,\s*requestBody\)\s*\n(?P<middle>[\s\S]*?requestBody\s*=\s*cryptoPipeline\.encrypt\(requestBody\)\s*\n\s*headers\[SdkRequestEncryptionConfig\.integritySignHeader\]\s*=\s*integritySigner\.sign\(requestBody\)\s*)''',
                re.DOTALL,
            )
            content = early_kotlin_request_gzip.sub(
                "\n\\g<middle>\n        requestBody = requestCustomizationProcessor.processRequestBody(api, requestBody)\n",
                content,
            )
            early_kotlin_request_gzip_if = re.compile(
                r'''\n\s*if\s*\(customizationProcessor\.shouldGzipRequest\(api\)\)\s*\{\s*\n\s*requestBytes\s*=\s*requestBodyGzipProcessor\.gzip\(requestBytes\)\s*\n\s*\}\s*\n(?P<middle>[\s\S]*?val\s+encryptedRequestBytes\s*=\s*cryptoPipeline\.encrypt\(requestBytes\)\s*\n\s*headers\[SdkRequestEncryptionConfig\.integritySignHeader\]\s*=\s*integritySigner\.sign\(encryptedRequestBytes\)\s*)''',
                re.DOTALL,
            )
            content = early_kotlin_request_gzip_if.sub(
                "\n\\g<middle>\n        val finalRequestBytes = if (customizationProcessor.shouldGzipRequest(api)) {\n            requestBodyGzipProcessor.gzip(encryptedRequestBytes)\n        } else {\n            encryptedRequestBytes\n        }\n",
                content,
            )
            content = content.replace("body = encryptedRequestBytes", "body = finalRequestBytes")

            old_kotlin_response_flow = re.compile(
                r'''var\s+responseBytes\s*=\s*cryptoPipeline\.decrypt\(httpResponse\.body,\s*httpResponse\.headers\)\s*\n\s*if\s*\(customizationProcessor\.shouldUngzipResponse\(api\)\)\s*\{\s*\n\s*responseBytes\s*=\s*responseBodyGzipProcessor\.ungzip\(responseBytes\)\s*\n\s*\}''',
                re.DOTALL,
            )
            content = old_kotlin_response_flow.sub(
                "var responseBytes: ByteArray = httpResponse.body\n\n"
                "        if (customizationProcessor.shouldUngzipResponse(api)) {\n"
                "            responseBytes = responseBodyGzipProcessor.ungzip(responseBytes)\n"
                "        }\n\n"
                "        responseBytes = cryptoPipeline.decrypt(responseBytes, httpResponse.headers)",
                content,
            )

        if path.endswith("sdk_api_client.dart") or "class SdkApiClient" in content:
            early_dart_request_gzip = re.compile(
                r'''\n\s*if\s*\(customizationState\.requestGzip\)\s*\{\s*\n\s*requestBytes\s*=\s*requestBodyGzipProcessor\.gzip\(requestBytes\);\s*\n\s*\}\s*\n(?P<middle>[\s\S]*?requestBytes\s*=\s*cryptoPipeline\.encrypt\(requestBytes\);\s*\n\s*headers\[SdkRequestEncryptionConfig\.integritySignHeader\]\s*=\s*integritySigner\.sign\(requestBytes\);\s*)''',
                re.DOTALL,
            )
            content = early_dart_request_gzip.sub(
                "\n\\g<middle>\n    if (customizationState.requestGzip) {\n      requestBytes = requestBodyGzipProcessor.gzip(requestBytes);\n    }\n",
                content,
            )

            def dart_response_flow_replacement(match):
                response_var = match.group("response")
                condition = match.group("condition")
                return (
                    f"Uint8List responseBytes = {response_var}.body;\n"
                    f"    if ({condition}) {{\n"
                    "      responseBytes = responseBodyGzipProcessor.ungzip(responseBytes);\n"
                    "    }\n\n"
                    f"    responseBytes = cryptoPipeline.decrypt(responseBytes, {response_var}.headers);"
                )

            old_dart_response_flow = re.compile(
                r'''Uint8List\s+responseBytes\s*=\s*cryptoPipeline\.decrypt\((?P<response>httpResponse|response)\.body,\s*(?P=response)\.headers\);\s*\n\s*if\s*\((?P<condition>[^\n]*(?:responseGzip|shouldUngzipResponse\([^\n]+)[^\n]*)\)\s*\{\s*\n\s*responseBytes\s*=\s*responseBodyGzipProcessor\.ungzip\(responseBytes\);\s*\n\s*\}''',
                re.DOTALL,
            )
            content = old_dart_response_flow.sub(dart_response_flow_replacement, content)

        if path.endswith("SdkApiClient.java") or "class SdkApiClient" in content:
            early_java_request_gzip = re.compile(
                r'''\n\s*if\s*\([^\n]*shouldGzipRequest\(api\)[^\n]*\)\s*\{\s*\n\s*requestBytes\s*=\s*requestBodyGzipProcessor\.gzip\(requestBytes\);\s*\n\s*\}\s*\n(?P<middle>[\s\S]*?requestBytes\s*=\s*cryptoPipeline\.encrypt\(requestBytes\);\s*\n\s*headers\.put\(SdkRequestEncryptionConfig\.INTEGRITY_SIGN_HEADER,\s*integritySigner\.sign\(requestBytes\)\);\s*)''',
                re.DOTALL,
            )
            content = early_java_request_gzip.sub(
                "\n\\g<middle>\n        if (customizationProcessor.shouldGzipRequest(api)) {\n            requestBytes = requestBodyGzipProcessor.gzip(requestBytes);\n        }\n",
                content,
            )

            def java_response_flow_replacement(match):
                response_var = match.group("response")
                condition = match.group("condition")
                return (
                    f"byte[] responseBytes = {response_var}.getBody();\n"
                    f"        if ({condition}) {{\n"
                    "            responseBytes = responseBodyGzipProcessor.ungzip(responseBytes);\n"
                    "        }\n"
                    f"        responseBytes = cryptoPipeline.decrypt(responseBytes, {response_var}.getHeaders());"
                )

            old_java_response_flow = re.compile(
                r'''byte\[\]\s+responseBytes\s*=\s*cryptoPipeline\.decrypt\((?P<response>httpResponse|response)\.getBody\(\),\s*(?P=response)\.getHeaders\(\)\);\s*\n\s*if\s*\((?P<condition>[^\n]*(?:responseGzip|shouldUngzipResponse\([^\n]+)[^\n]*)\)\s*\{\s*\n\s*responseBytes\s*=\s*responseBodyGzipProcessor\.ungzip\(responseBytes\);\s*\n\s*\}''',
                re.DOTALL,
            )
            content = old_java_response_flow.sub(java_response_flow_replacement, content)

        return content

    @staticmethod
    def _fix_multipart_runtime_support(content: str, path: str, c: SdkGenerateConfig) -> str:
        protocols = set(getattr(c, "_protocols", None) or [])
        if MULTIPART_PROTOCOL not in protocols:
            return content
        normalized_path = path.replace("\\", "/")
        if normalized_path.endswith("/OkHttpTransport.kt") or normalized_path.endswith("OkHttpTransport.kt"):
            content = content.replace(
                'val requestBody = request.body.toRequestBody("application/octet-stream".toMediaType())',
                'val contentType = request.headers["Content-Type"] ?: "application/octet-stream"\n        val requestBody = request.body.toRequestBody(contentType.toMediaType())',
            )

        if normalized_path.endswith("/sdk_api_client.dart") or normalized_path.endswith("sdk_api_client.dart"):
            if "callMultipart" in content:
                return content
            for import_line in ["import 'dart:convert';", "import 'dart:typed_data';"]:
                content = add_import_after_package(content, import_line)
            method = r'''

  Future<Resp> callMultipart<Resp>({
    required ApiDefinition api,
    required String fileFieldName,
    required Uint8List fileBytes,
    required String fileName,
    required Map<String, dynamic> formFields,
    required Resp Function(dynamic) responseDecoder,
  }) async {
    final boundary = '----SdkMultipartBoundary${DateTime.now().millisecondsSinceEpoch.toRadixString(16)}';
    final requestBody = _encodeMultipartBody(boundary, fileBytes, fileFieldName, formFields, fileName);
    final headers = <String, String>{...api.defaultHeaders};
    headers['Content-Type'] = 'multipart/form-data; boundary=$boundary';

    final httpResponse = await transport.execute(HttpRequest(
      url: buildUrl(api.obfuscatedUri),
      headers: headers,
      body: requestBody,
    ));

    if (httpResponse.statusCode < 200 || httpResponse.statusCode > 299) {
      throw SdkHttpException(httpResponse.statusCode, httpResponse.body);
    }

    final envelopeValue = jsonDecode(utf8.decode(httpResponse.body));
    final envelopeMap = envelopeValue is Map<String, dynamic>
        ? envelopeValue
        : Map<String, dynamic>.from(envelopeValue as Map);
    final code = envelopeMap[api.responseCodeKey]?.toString();
    final msg = envelopeMap[api.responseMsgKey]?.toString();
    if (code != '0000') {
      throw SdkBusinessException(code ?? '', msg ?? '');
    }
    return responseDecoder(envelopeMap[api.responseDataKey]);
  }

  Uint8List _encodeMultipartBody(
    String boundary,
    Uint8List fileBytes,
    String fileFieldName,
    Map<String, dynamic> formFields,
    String fileName,
  ) {
    final builder = BytesBuilder(copy: false);
    void writeText(String value) {
      builder.add(utf8.encode(value));
    }

    formFields.forEach((name, value) {
      if (value == null) {
        return;
      }
      writeText('--$boundary\r\n');
      writeText('Content-Disposition: form-data; name="$name"\r\n\r\n');
      writeText(value.toString());
      writeText('\r\n');
    });

    writeText('--$boundary\r\n');
    writeText('Content-Disposition: form-data; name="$fileFieldName"; filename="$fileName"\r\n');
    writeText('Content-Type: application/octet-stream\r\n\r\n');
    builder.add(fileBytes);
    writeText('\r\n--$boundary--\r\n');
    return builder.takeBytes();
  }
'''
            marker = "\n  Uint8List encodeRequestBody"
            index = content.find(marker)
            if index < 0:
                marker = "\n  List<int> encodeRequestBody"
                index = content.find(marker)
            if index >= 0:
                return content[:index] + method + content[index:]
            index = content.rfind("\n}")
            if index >= 0:
                return content[:index] + method + content[index:]
            return content

        if normalized_path.endswith("/SdkApiClient.kt") or normalized_path.endswith("SdkApiClient.kt"):
            if "callMultipart" in content:
                # Rename the legacy parameter at its declaration and keep its old
                # binding in the body, including loops or helpers using it.
                def normalize_multipart_signature(match):
                    header = match["header"].replace(
                        "api: ApiDefinition,\n        file: File,\n        fileFieldName: String,",
                        "api: ApiDefinition,\n        fileFieldName: String,\n        file: File,",
                    )
                    return header + "formFields" + match["tail"] + "\n        val fields = formFields\n"

                return re.sub(
                    r"(?P<header>\bfun\s*(?:<[^>]+>\s*)?callMultipart\s*\([^{}]*?)"
                    r"\bfields(?P<tail>\s*:\s*Map\s*<[^>]+>[^{}]*?\{)",
                    normalize_multipart_signature,
                    content,
                    count=1,
                )

            for import_line in ["import java.io.ByteArrayOutputStream", "import java.io.File"]:
                content = add_import_after_package(content, import_line)

            method = r'''

    suspend fun <Resp : Any> callMultipart(
        api: ApiDefinition,
        fileFieldName: String,
        file: File,
        formFields: Map<String, String>,
        responseDecoder: (Any?) -> Resp
    ): Resp {
        val boundary = "----SdkMultipartBoundary" + System.currentTimeMillis().toString(16)
        val requestBody = encodeMultipartBody(boundary, file, fileFieldName, formFields)
        val headers = LinkedHashMap<String, String>()
        headers.putAll(api.defaultHeaders)
        headers["Content-Type"] = "multipart/form-data; boundary=$boundary"

        val httpResponse = transport.execute(
            HttpRequest(
                url = buildUrl(api.obfuscatedUri),
                headers = headers,
                body = requestBody
            )
        )

        if (httpResponse.statusCode !in 200..299) {
            throw SdkHttpException(httpResponse.statusCode, httpResponse.body)
        }

        val envelopeMap = jsonCodec.fromJson(httpResponse.body.toString(StandardCharsets.UTF_8))
        val code = envelopeMap[api.responseCodeKey]?.toString()
        val msg = envelopeMap[api.responseMsgKey]?.toString()
        if (code != "0000") {
            throw SdkBusinessException(code ?: "", msg ?: "")
        }
        return responseDecoder(envelopeMap[api.responseDataKey])
    }

    private fun encodeMultipartBody(
        boundary: String,
        file: File,
        fileFieldName: String,
        formFields: Map<String, String>
    ): ByteArray {
        val output = ByteArrayOutputStream()
        fun writeText(value: String) {
            output.write(value.toByteArray(StandardCharsets.UTF_8))
        }
        formFields.forEach { (name, value) ->
            writeText("--$boundary\r\n")
            writeText("Content-Disposition: form-data; name=\"$name\"\r\n\r\n")
            writeText(value)
            writeText("\r\n")
        }
        writeText("--$boundary\r\n")
        writeText("Content-Disposition: form-data; name=\"$fileFieldName\"; filename=\"${file.name}\"\r\n")
        writeText("Content-Type: application/octet-stream\r\n\r\n")
        output.write(file.readBytes())
        writeText("\r\n--$boundary--\r\n")
        return output.toByteArray()
    }
'''
            marker = "\n    private fun encodeRequestBody"
            index = content.find(marker)
            if index >= 0:
                return content[:index] + method + content[index:]
            index = content.rfind("\n}")
            if index >= 0:
                return content[:index] + method + content[index:]
            return content

        if normalized_path.endswith("/SdkApiClient.java") or normalized_path.endswith("SdkApiClient.java"):
            if "callMultipart" in content:
                return content
            for import_line in [
                "import java.io.ByteArrayOutputStream;",
                "import java.io.File;",
                "import java.nio.charset.StandardCharsets;",
                "import java.util.LinkedHashMap;",
                "import java.util.Map;",
            ]:
                content = add_import_after_package(content, import_line)

            method = r'''

    public <Resp> Resp callMultipart(
            ApiDefinition api,
            File file,
            String fileFieldName,
            Map<String, Object> fields,
            ResponseDecoder<Resp> responseDecoder
    ) throws Exception {
        String boundary = "----SdkMultipartBoundary" + Long.toHexString(System.currentTimeMillis());
        byte[] requestBody = encodeMultipartBody(boundary, file, fileFieldName, fields);
        Map<String, String> headers = new LinkedHashMap<>();
        headers.putAll(api.getDefaultHeaders());
        headers.put("Content-Type", "multipart/form-data; boundary=" + boundary);

        HttpResponse httpResponse = transport.execute(new HttpRequest(
                buildUrl(api.getObfuscatedUri()),
                headers,
                requestBody
        ));

        if (httpResponse.getStatusCode() < 200 || httpResponse.getStatusCode() > 299) {
            throw new SdkHttpException(httpResponse.getStatusCode(), httpResponse.getBody());
        }

        Map<String, Object> envelopeMap = jsonCodec.fromJson(new String(httpResponse.getBody(), StandardCharsets.UTF_8));
        Object codeValue = envelopeMap.get(api.getResponseCodeKey());
        Object msgValue = envelopeMap.get(api.getResponseMsgKey());
        String code = codeValue == null ? null : String.valueOf(codeValue);
        String msg = msgValue == null ? null : String.valueOf(msgValue);
        if (!"0000".equals(code)) {
            throw new SdkBusinessException(code == null ? "" : code, msg == null ? "" : msg);
        }
        return responseDecoder.decode(envelopeMap.get(api.getResponseDataKey()));
    }

    private byte[] encodeMultipartBody(
            String boundary,
            File file,
            String fileFieldName,
            Map<String, Object> fields
    ) throws Exception {
        ByteArrayOutputStream output = new ByteArrayOutputStream();
        for (Map.Entry<String, Object> entry : fields.entrySet()) {
            Object value = entry.getValue();
            if (value == null) {
                continue;
            }
            writeMultipartText(output, "--" + boundary + "\r\n");
            writeMultipartText(output, "Content-Disposition: form-data; name=\"" + entry.getKey() + "\"\r\n\r\n");
            writeMultipartText(output, String.valueOf(value));
            writeMultipartText(output, "\r\n");
        }
        writeMultipartText(output, "--" + boundary + "\r\n");
        writeMultipartText(output, "Content-Disposition: form-data; name=\"" + fileFieldName + "\"; filename=\"" + file.getName() + "\"\r\n");
        writeMultipartText(output, "Content-Type: application/octet-stream\r\n\r\n");
        output.write(java.nio.file.Files.readAllBytes(file.toPath()));
        writeMultipartText(output, "\r\n--" + boundary + "--\r\n");
        return output.toByteArray();
    }

    private void writeMultipartText(ByteArrayOutputStream output, String value) throws Exception {
        output.write(value.getBytes(StandardCharsets.UTF_8));
    }
'''
            marker = "\n    private byte[] encodeRequestBody"
            index = content.find(marker)
            if index >= 0:
                return content[:index] + method + content[index:]
            index = content.rfind("\n}")
            if index >= 0:
                return content[:index] + method + content[index:]
            return content

        return content

    @staticmethod
    def _fix_raw_binary_runtime_support(content: str, path: str, c: SdkGenerateConfig) -> str:
        """为按既定协议请求、原始二进制响应的接口补齐 runtime 支持。"""
        if not getattr(c, "_has_non_protobuf_raw_binary_api", False):
            return content
        normalized_path = path.replace("\\", "/")
        if c.language == "kotlin" and (normalized_path.endswith("/SdkApiClient.kt") or normalized_path.endswith("SdkApiClient.kt")):
            if all(token in content for token in (
                    "jsonCodec", "private suspend fun execute(", "decodeResponseBody(", "originalContentType(")):
                method = '\n\n    suspend fun <Req : Any> callRawBinary(\n        api: ApiDefinition,\n        request: Req,\n        requestEncoder: (Req) -> Any?\n    ): ByteArray {\n        val requestValue = requestEncoder(request)\n        val rawBody = jsonCodec.toJson(requestValue).toByteArray(Charsets.UTF_8)\n        val httpResponse = execute(api, rawBody, originalContentType(api))\n        return decodeResponseBody(api, httpResponse)\n    }\n'
            elif all(token in content for token in (
                    "encodeJsonBody(", "buildBaseHeaders(", "applyCryptoKeyHeaders(",
                    "requestCustomizationProcessor", "headerValueMixer", "cryptoPipeline",
                    "addIntegritySignature(", "requestBodyGzipProcessor", "responseBodyGzipProcessor",
                    "transport.execute(", "buildUrl(")):
                method = '\n\n    suspend fun <Req : Any> callRawBinary(\n        api: ApiDefinition,\n        request: Req,\n        requestEncoder: (Req) -> Any?\n    ): ByteArray {\n        val encodedValue = requestEncoder(request)\n        var requestBody = encodeJsonBody(encodedValue)\n        val headers = buildBaseHeaders(api)\n        applyCryptoKeyHeaders(headers)\n        headers[CONTENT_TYPE] = APPLICATION_OCTET_STREAM\n        requestCustomizationProcessor.apply(api, headers, APPLICATION_JSON)\n        headerValueMixer.apply(headers)\n\n        requestBody = cryptoPipeline.encrypt(requestBody)\n        addIntegritySignature(headers, requestBody)\n        if (requestBodyGzipProcessor.shouldGzip(api)) {\n            requestBody = requestBodyGzipProcessor.gzip(requestBody)\n        }\n\n        val httpResponse = transport.execute(\n            HttpRequest(\n                url = buildUrl(api.obfuscatedUri),\n                method = POST,\n                headers = headers,\n                body = requestBody,\n                contentType = APPLICATION_OCTET_STREAM\n            )\n        )\n        if (httpResponse.statusCode !in 200..299) {\n            throw SdkHttpException(httpResponse.statusCode, httpResponse.body)\n        }\n        var responseBody = httpResponse.body\n        if (responseBodyGzipProcessor.shouldUngzip(api)) {\n            responseBody = responseBodyGzipProcessor.ungzip(responseBody)\n        }\n        return cryptoPipeline.decrypt(responseBody, httpResponse.headers)\n    }\n'
            elif all(token in content for token in (
                    "buildSecuredRequest(", "prepareResponseBody(", "encodeJsonValue(", "transport.execute(")):
                method = '\n\n    suspend fun <Req : Any> callRawBinary(\n        api: ApiDefinition,\n        request: Req,\n        requestEncoder: (Req) -> Any?\n    ): ByteArray {\n        val encodedValue = requestEncoder(request)\n        val rawRequestBody = encodeJsonValue(encodedValue)\n        val securedRequest = buildSecuredRequest(api, rawRequestBody, "application/json")\n        val httpResponse = transport.execute(securedRequest)\n        return prepareResponseBody(api, httpResponse)\n    }\n'
            elif all(token in content for token in (
                    "encodeJsonRequest(", "executePrepared(", "decodeResponseBytes(")):
                method = '\n\n    suspend fun <Req : Any> callRawBinary(\n        api: ApiDefinition,\n        request: Req,\n        requestEncoder: (Req) -> Any?\n    ): ByteArray {\n        if (api.protocol == ApiProtocol.MULTIPART) {\n            throw SdkException("Multipart APIs must use callMultipart")\n        }\n        val encodedValue = requestEncoder(request)\n        val rawBody = encodeJsonRequest(api, encodedValue)\n        val httpResponse = executePrepared(api, rawBody, "application/json")\n        return decodeResponseBytes(api, httpResponse)\n    }\n'
            else:
                return content
            if re.search(
                    r'''\n\s*(?:private\s+)?(?:suspend\s+)?fun\s+(?:<[^>]+>\s*)?callRawBinary\s*\(''',
                    content,
            ):
                return ApiSdkGeneratorClient._replace_kotlin_function(content, "callRawBinary", method)
            marker = "\n    private fun buildBaseHeaders"
            index = content.find(marker)
            if index < 0:
                marker = "\n    private fun prepareEncryptedRequest"
                index = content.find(marker)
            if index < 0:
                marker = "\n    private fun encodeJsonRequest"
                index = content.find(marker)
            if index < 0:
                index = content.rfind("\n}")
            if index >= 0:
                return content[:index] + method + content[index:]
            return content

        if c.language == "java" and (normalized_path.endswith("/SdkApiClient.java") or normalized_path.endswith("SdkApiClient.java")):
            for import_line in ["import java.nio.charset.StandardCharsets;", "import java.util.Map;"]:
                content = add_import_after_package(content, import_line)
            if all(token in content for token in (
                    "buildSecuredRequest(", "prepareResponseBody(", "encodeJsonValue(", "transport.execute(")):
                method = '\n\n    public <Req> byte[] callRawBinary(\n            ApiDefinition api,\n            Req request,\n            RequestEncoder<Req> requestEncoder\n    ) throws Exception {\n        Object encodedValue = requestEncoder.encode(request);\n        byte[] rawRequestBody = encodeJsonValue(encodedValue);\n        HttpRequest securedRequest = buildSecuredRequest(api, rawRequestBody, "application/json");\n        HttpResponse httpResponse = transport.execute(securedRequest);\n        return prepareResponseBody(api, httpResponse);\n    }\n'
            else:
                return content
            declaration_pattern = r'''\n\s*public\s+<Req>\s+byte\[\]\s+callRawBinary\s*\('''
            if re.search(declaration_pattern, content):
                return ApiSdkGeneratorClient._replace_c_style_function(content, declaration_pattern, method)
            marker = "\n    private Map<String, String> buildBaseHeaders"
            index = content.find(marker)
            if index < 0:
                marker = "\n    private byte[] encodeRequestBody"
                index = content.find(marker)
            if index < 0:
                index = content.rfind("\n}")
            if index >= 0:
                return content[:index] + method + content[index:]
            return content

        if c.language == "dart" and (normalized_path.endswith("/sdk_api_client.dart") or normalized_path.endswith("sdk_api_client.dart")):
            for import_line in ["import 'dart:convert' as convert;", "import 'dart:typed_data';"]:
                content = add_import_after_package(content, import_line)
            if all(token in content for token in (
                    "buildSecuredRequest(", "prepareResponseBody(", "encodeJsonValue(", "transport.execute(")):
                method = """\n\n  Future<Uint8List> callRawBinary<Req>({\n    required ApiDefinition api,\n    required Req request,\n    required dynamic Function(Req) requestEncoder,\n  }) async {\n    final encodedValue = requestEncoder(request);\n    final rawRequestBody = encodeJsonValue(encodedValue);\n    final securedRequest = buildSecuredRequest(api, rawRequestBody, 'application/json');\n    final httpResponse = await transport.execute(securedRequest);\n    return prepareResponseBody(api, httpResponse);\n  }\n"""
            else:
                return content
            declaration_pattern = r'''\n\s*Future\s*<\s*Uint8List\s*>\s+callRawBinary\s*<Req>\s*\([\s\S]*?\)\s*async\s*'''
            if re.search(declaration_pattern, content):
                return ApiSdkGeneratorClient._replace_c_style_function(content, declaration_pattern, method)
            marker = "\n  Map<String, String> buildBaseHeaders"
            index = content.find(marker)
            if index < 0:
                marker = "\n  Uint8List encodeRequestBody"
                index = content.find(marker)
            if index < 0:
                marker = "\n  List<int> encodeRequestBody"
                index = content.find(marker)
            if index < 0:
                index = content.rfind("\n}")
            if index >= 0:
                return content[:index] + method + content[index:]
            return content

        return content

    @staticmethod
    def _replace_kotlin_function(content: str, function_name: str, replacement: str) -> str:
        """按 Kotlin 花括号范围替换一个顶层/类内函数，避免旧错误实现残留。"""
        match = re.search(r'''\n\s*(?:private\s+)?(?:suspend\s+)?fun\s+(?:<[^>]+>\s*)?''' + re.escape(function_name) + r'''\s*\(''', content)
        return ApiSdkGeneratorClient._replace_braced_match(content, match, replacement)

    @staticmethod
    def _replace_c_style_function(content: str, declaration_pattern: str, replacement: str) -> str:
        """按 Java/Dart 花括号范围替换函数，避免已有错误实现残留。"""
        match = re.search(declaration_pattern, content)
        return ApiSdkGeneratorClient._replace_braced_match(content, match, replacement)

    @staticmethod
    def _replace_braced_match(content: str, match, replacement: str) -> str:
        """从函数声明 match 开始按花括号配平替换函数体。"""
        if not match:
            return content
        brace_start = content.find("{", match.end())
        if brace_start < 0:
            return content
        depth = 0
        index = brace_start
        while index < len(content):
            char = content[index]
            if char == "{":
                depth += 1
            elif char == "}":
                depth -= 1
                if depth == 0:
                    return content[:match.start()] + replacement.rstrip("\n") + content[index + 1:]
            index += 1
        return content

    @staticmethod
    def _fix_kotlin_okhttp_4_12_transport(content: str, path: str, c: SdkGenerateConfig) -> str:
        """修复 Kotlin + OkHttp 4.x 生成代码误用旧 Java API 的问题。"""
        if c.language != "kotlin" or str(c.http_library).lower() != "okhttp":
            return content
        normalized_path = path.replace("\\", "/")
        if not (normalized_path.endswith("/OkHttpTransport.kt") or normalized_path.endswith("OkHttpTransport.kt")):
            return content

        if "RequestBody.create(" in content:
            content = add_import_after_package(content, "import okhttp3.RequestBody.Companion.toRequestBody")
            content = add_import_after_package(content, "import okhttp3.MediaType.Companion.toMediaTypeOrNull")
        content = re.sub(
            r'''RequestBody\.create\(\s*MediaType\.parse\((?P<content_type>[^)]+)\)\s*,\s*(?P<body>request\.body)\s*\)''',
            r'''\g<body>.toRequestBody(\g<content_type>.toMediaTypeOrNull(), 0, \g<body>.size)''',
            content,
        )

        content = content.replace("response.body()?.bytes()", "response.body?.bytes()")
        content = content.replace("response.headers().names()", "response.headers.names()")
        content = content.replace("response.code()", "response.code")

        content = re.sub(r'''^import\s+okhttp3\.RequestBody\s*$\n?''', "", content, flags=re.MULTILINE)
        content = re.sub(r'''^import\s+okhttp3\.MediaType\s*$\n?''', "", content, flags=re.MULTILINE)
        if '.tryResume' in content and '@OptIn(kotlinx.coroutines.InternalCoroutinesApi::class)' not in content:
            # Preserve the existing cancellation-safe callback protocol with its pinned coroutine API.
            content = re.sub(r'(?m)^((?:(?:public|internal|private|open|final)\s+)*class\s+OkHttpTransport\b)',
                             r'@OptIn(kotlinx.coroutines.InternalCoroutinesApi::class)\n\1', content, count=1)
        return content

    @staticmethod
    def _fix_crypto_pipeline_compile_time(content, path, c):
        # Backward compatibility: AI sometimes invents cryptoAlgorithms. The deterministic
        # config exposes cryptoCombination.
        content = content.replace("SdkRequestEncryptionConfig.cryptoAlgorithms",
                                  "SdkRequestEncryptionConfig.cryptoCombination")
        content = content.replace("SdkRequestEncryptionConfig.CRYPTO_ALGORITHMS",
                                  "SdkRequestEncryptionConfig.CRYPTO_COMBINATION")
        content = content.replace("SdkRequestEncryptionConfig.crypto_algorithms",
                                  "SdkRequestEncryptionConfig.cryptoCombination")

        # Do not attempt risky structural rewrites for all possible generated styles.
        # Validation below prevents wrong field names and obvious generic dispatch artifacts.
        return content

    @staticmethod
    def _fix_api_definition_no_header_mix_param(content, path, c):
        # ApiDefinition must not store or receive headerValueMixObfuscatedKeys.
        # Runtime should read SdkRequestEncryptionConfig directly when it needs it.

        if path.endswith(".dart"):
            is_definition_path = path.endswith("api_definition.dart") or path.endswith("_definition.dart")
            if is_definition_path:
                content = re.sub(r",\s*(?:required\s+)?this\.headerValueMixObfuscatedKeys", "", content)
                content = re.sub(r"(?:required\s+)?this\.headerValueMixObfuscatedKeys\s*,\s*", "", content)
                content = re.sub(r",\s*headerValueMixObfuscatedKeys\s*:\s*[^,)\n]+", "", content)
                content = re.sub(r"headerValueMixObfuscatedKeys\s*:\s*[^,)\n]+,\s*", "", content)
                content = re.sub(r"^.*\b(?:final|late final)\b.*headerValueMixObfuscatedKeys.*;\s*\n", "", content,
                                 flags=re.MULTILINE)
            # Remove field line.
            content = re.sub(r"^\s*final\s+List<String>\s+headerValueMixObfuscatedKeys;\n", "", content,
                             flags=re.MULTILINE)
            content = re.sub(r"^\s*final\s+List<\s*String\s*>\s+headerValueMixObfuscatedKeys;\n", "", content,
                             flags=re.MULTILINE)
            # Remove named constructor parameter.
            content = re.sub(r"^\s*required\s+this\.headerValueMixObfuscatedKeys,\n", "", content, flags=re.MULTILINE)
            content = re.sub(r"^\s*this\.headerValueMixObfuscatedKeys\s*=\s*const\s*<String>\[],\n", "", content,
                             flags=re.MULTILINE)
            # Remove named argument in Definition files.
            content = re.sub(
                r"^\s*headerValueMixObfuscatedKeys:\s*SdkRequestEncryptionConfig\.headerValueMixObfuscatedKeys,\n", "",
                content, flags=re.MULTILINE)
            # Runtime callers should not read api.headerValueMixObfuscatedKeys.
            content = content.replace("api.headerValueMixObfuscatedKeys",
                                      "SdkRequestEncryptionConfig.headerValueMixObfuscatedKeys")

        elif path.endswith(".kt"):
            is_definition_path = path.endswith("ApiDefinition.kt") or path.endswith("Definition.kt")
            if is_definition_path:
                content = re.sub(r",\s*headerValueMixObfuscatedKeys\s*:\s*List\s*<\s*String\s*>", "", content)
                content = re.sub(r"headerValueMixObfuscatedKeys\s*:\s*List\s*<\s*String\s*>\s*,\s*", "", content)
                content = re.sub(r",\s*headerValueMixObfuscatedKeys\s*=\s*[^,)\n]+", "", content)
                content = re.sub(r"headerValueMixObfuscatedKeys\s*=\s*[^,)\n]+,\s*", "", content)
                content = re.sub(r"^.*\bval\b.*headerValueMixObfuscatedKeys.*\n", "", content, flags=re.MULTILINE)
            content = re.sub(r"^\s*val\s+headerValueMixObfuscatedKeys\s*:\s*List<String>\s*,?\n", "", content,
                             flags=re.MULTILINE)
            content = re.sub(r"^\s*headerValueMixObfuscatedKeys\s*:\s*List<String>\s*,?\n", "", content,
                             flags=re.MULTILINE)
            content = re.sub(
                r"^\s*headerValueMixObfuscatedKeys\s*=\s*SdkRequestEncryptionConfig\.headerValueMixObfuscatedKeys\s*,?\n",
                "", content, flags=re.MULTILINE)
            content = content.replace("api.headerValueMixObfuscatedKeys",
                                      "SdkRequestEncryptionConfig.headerValueMixObfuscatedKeys")

        elif path.endswith(".java"):
            is_definition_path = path.endswith("ApiDefinition.java") or path.endswith("Definition.java")
            if is_definition_path:
                content = re.sub(r",\s*List\s*<\s*String\s*>\s+headerValueMixObfuscatedKeys", "", content)
                content = re.sub(r"List\s*<\s*String\s*>\s+headerValueMixObfuscatedKeys\s*,\s*", "", content)
                content = re.sub(r",\s*SdkRequestEncryptionConfig\.HEADER_VALUE_MIX_OBFUSCATED_KEYS", "", content)
                content = re.sub(r"SdkRequestEncryptionConfig\.HEADER_VALUE_MIX_OBFUSCATED_KEYS\s*,\s*", "", content)
                content = re.sub(r"^.*\b(?:private|public)\b.*headerValueMixObfuscatedKeys.*;\s*\n", "", content,
                                 flags=re.MULTILINE)
            content = re.sub(r"^\s*private\s+final\s+List<String>\s+headerValueMixObfuscatedKeys;\n", "", content,
                             flags=re.MULTILINE)
            content = re.sub(r"^\s*public\s+final\s+List<String>\s+headerValueMixObfuscatedKeys;\n", "", content,
                             flags=re.MULTILINE)
            content = re.sub(r",\s*List<String>\s+headerValueMixObfuscatedKeys", "", content)
            content = re.sub(r"^\s*this\.headerValueMixObfuscatedKeys\s*=\s*headerValueMixObfuscatedKeys;\n", "",
                             content, flags=re.MULTILINE)
            content = re.sub(r"^\s*SdkRequestEncryptionConfig\.HEADER_VALUE_MIX_OBFUSCATED_KEYS\s*,?\n", "", content,
                             flags=re.MULTILINE)
            content = content.replace("api.headerValueMixObfuscatedKeys",
                                      "SdkRequestEncryptionConfig.HEADER_VALUE_MIX_OBFUSCATED_KEYS")
            content = content.replace("api.getHeaderValueMixObfuscatedKeys()",
                                      "SdkRequestEncryptionConfig.HEADER_VALUE_MIX_OBFUSCATED_KEYS")

        return content

    @staticmethod
    def _fix_dart_remove_header_value_mix(content: str, path: str, has_mix: bool) -> str:
        if has_mix or not path.endswith(".dart"):
            return content

        # Remove import.
        content = re.sub(r"^import ['\"]header_value_mixer\.dart['\"];\n", "", content, flags=re.MULTILINE)

        # Remove fields.
        content = re.sub(r"^\s*(?:final\s+)?HeaderValueMixer\s+headerValueMixer;\n", "", content, flags=re.MULTILINE)
        content = re.sub(r"^\s*(?:final\s+)?HeaderValueMixer\s+\w+;\n", "", content, flags=re.MULTILINE)

        # Remove constructor parameters, nullable/non-null, required/optional.
        content = re.sub(r"^\s*HeaderValueMixer\??\s+headerValueMixer,\n", "", content, flags=re.MULTILINE)
        content = re.sub(r"^\s*required\s+HeaderValueMixer\s+headerValueMixer,\n", "", content, flags=re.MULTILINE)
        content = re.sub(r"^\s*required\s+this\.headerValueMixer,\n", "", content, flags=re.MULTILINE)
        content = re.sub(r"^\s*this\.headerValueMixer\s*,?\n", "", content, flags=re.MULTILINE)
        content = re.sub(r"^\s*this\.headerValueMixer\s*=\s*const\s+HeaderValueMixer\([^;]+,\n", "", content,
                         flags=re.MULTILINE | re.DOTALL)

        # Remove initializer list entries.
        content = re.sub(
            r'''\s*,?\s*headerValueMixer\s*=\s*headerValueMixer\s*\?\?\s*const\s+HeaderValueMixer\([^)]*\)''',
            "",
            content,
            flags=re.DOTALL,
        )
        content = re.sub(
            r'''\s*,?\s*headerValueMixer\s*=\s*const\s+HeaderValueMixer\([^)]*\)''',
            "",
            content,
            flags=re.DOTALL,
        )

        # Remove constructor argument in SDK entry when creating SdkApiClient.
        content = re.sub(
            r'''\s*headerValueMixer\s*:\s*const\s+HeaderValueMixer\([^)]*\),?\n''',
            "",
            content,
            flags=re.DOTALL,
        )
        content = re.sub(
            r'''\s*headerValueMixer\s*:\s*HeaderValueMixer\([^)]*\),?\n''',
            "",
            content,
            flags=re.DOTALL,
        )

        # Remove helper methods containing headerValueMix in name.
        for method_name in [
            "_applyHeaderValueMix",
            "applyHeaderValueMix",
            "_applyHeaderValueMixer",
            "applyHeaderValueMixer",
        ]:
            while True:
                pos = content.find(method_name)
                if pos < 0:
                    break
                line_start = content.rfind("\n", 0, pos)
                line_start = 0 if line_start < 0 else line_start + 1
                brace = content.find("{", pos)
                if brace < 0:
                    break
                depth = 0
                method_end = None
                for i in range(brace, len(content)):
                    if content[i] == "{":
                        depth += 1
                    elif content[i] == "}":
                        depth -= 1
                        if depth == 0:
                            method_end = i + 1
                            break
                if method_end is None:
                    break
                while method_end < len(content) and content[method_end] in " \t\r\n":
                    method_end += 1
                content = content[:line_start] + content[method_end:]

        # Remove direct calls/assignments to headerValueMixer.
        content = re.sub(
            r'''\s*headers\s*=\s*headerValueMixer\.applyToHeaders\([^;]*\);\n''',
            "\n",
            content,
            flags=re.DOTALL,
        )
        content = re.sub(
            r'''\s*headerValueMixer\.applyToHeaders\([^;]*\);\n''',
            "\n",
            content,
            flags=re.DOTALL,
        )
        content = re.sub(r"^\s*.*headerValueMixer\..*\n", "", content, flags=re.MULTILINE)

        # Remove remaining headerValueMix config references from runtime callers.
        content = re.sub(r"^\s*.*SdkRequestEncryptionConfig\.headerValueMixSrcChars.*\n", "", content,
                         flags=re.MULTILINE)
        content = re.sub(r"^\s*.*SdkRequestEncryptionConfig\.headerValueMixMapChars.*\n", "", content,
                         flags=re.MULTILINE)
        content = re.sub(r"^\s*.*SdkRequestEncryptionConfig\.headerValueMixObfuscatedKeys.*\n", "", content,
                         flags=re.MULTILINE)
        content = re.sub(r"^\s*.*api\.headerValueMixObfuscatedKeys.*\n", "", content, flags=re.MULTILINE)

        # Last-resort cleanup for empty initializer-list punctuation caused by removed entries.
        content = content.replace(")  :", "):")
        content = content.replace(",\n  ;", "\n  ;")

        return content

    @staticmethod
    def _fix_dart_common_syntax(content: str, path: str) -> str:
        # Deterministic fixes for common LLM Dart typos.
        content = content.replace("mixed[key);", "mixed[key];")
        content = content.replace("headers[key);", "headers[key];")

        # If a file references IntegritySigner, ensure its import is present.
        if path.endswith(".dart") and "IntegritySigner" in content and "integrity_signer.dart" not in content:
            content = "import 'integrity_signer.dart';\n" + content

        return content

    @staticmethod
    def _fix_dart_imports(content: str) -> str:
        lines = content.splitlines()
        imports = []
        rest = []
        seen = set()

        for line in lines:
            stripped = line.strip()
            if stripped.startswith("import ") and stripped.endswith(";"):
                if stripped not in seen:
                    imports.append(stripped)
                    seen.add(stripped)
            else:
                rest.append(line)

        if not imports:
            return content

        # Remove leading blank lines in rest.
        while rest and not rest[0].strip():
            rest.pop(0)

        return "\n".join(imports) + "\n\n" + "\n".join(rest).rstrip() + "\n"

    @staticmethod
    def _fix_dart_crypto_runtime_imports(content: str, path: str) -> str:
        if not path.endswith(".dart"):
            return content
        if "CryptoPipeline" in content and "crypto_pipeline.dart" not in content and not path.endswith("crypto_pipeline.dart"):
            content = ApiSdkGeneratorClient._ensure_dart_import(content, "import 'crypto_pipeline.dart';")
        return content

    @staticmethod
    def _fix_dart_runtime_constructor_and_call_issues(content: str, path: str) -> str:
        if not path.endswith(".dart"):
            return content
        content = content.replace("import 'sdk_exception.dart';", "import 'sdk_exceptions.dart';")
        content = content.replace('import "sdk_exception.dart";', 'import "sdk_exceptions.dart";')
        normalized_path = path.replace("\\", "/")
        if not normalized_path.startswith("lib/generated/"):
            content = content.replace("import 'sdk_request_encryption_config.dart';", "import 'generated/sdk_request_encryption_config.dart';")
            content = content.replace('import "sdk_request_encryption_config.dart";', 'import "generated/sdk_request_encryption_config.dart";')
            content = content.replace("import 'sdk_request_customization_config.dart';", "import 'generated/sdk_request_customization_config.dart';")
            content = content.replace('import "sdk_request_customization_config.dart";', 'import "generated/sdk_request_customization_config.dart";')
            content = content.replace("import 'sdk_default_headers.dart';", "import 'generated/sdk_default_headers.dart';")
            content = content.replace('import "sdk_default_headers.dart";', 'import "generated/sdk_default_headers.dart";')
        content = content.replace("import 'crypto_processors.dart';", "import 'crypto_processor.dart';")
        content = content.replace('import "crypto_processors.dart";', 'import "crypto_processor.dart";')
        content = content.replace("const GZipCodec()", "GZipCodec()")
        content = content.replace("GzipCodec()", "GZipCodec()")
        content = content.replace("required Uint8List file,", "required Uint8List fileBytes,")
        content = content.replace("String fileName = 'upload.bin',", "required String fileName,")
        content = content.replace("String fileName = 'upload.bin'", "required String fileName")
        content = content.replace("required Map<String, String> fields,", "required Map<String, dynamic> formFields,")
        content = content.replace("required Map<String, dynamic> fields,", "required Map<String, dynamic> formFields,")
        content = content.replace("required Map<String, Object?> fields,", "required Map<String, dynamic> formFields,")
        content = content.replace("_encodeMultipartBody(boundary, file, fileFieldName, formFields, fileName)", "_encodeMultipartBody(boundary, fileBytes, fileFieldName, formFields, fileName)")
        content = content.replace("_encodeMultipartBody(boundary, file, fileFieldName, fields, fileName)", "_encodeMultipartBody(boundary, fileBytes, fileFieldName, formFields, fileName)")
        content = content.replace("builder.add(file);", "builder.add(fileBytes);")
        content = re.sub(
            r'''(EncodedMultipartBody\s+encode\s*\(\s*\{[\s\S]*?)required\s+Map<String,\s*(?:String|dynamic|Object\?)>\s+formFields\s*,''',
            r'''\1required Map<String, dynamic> fields,''',
            content,
        )
        content = ApiSdkGeneratorClient._fix_dart_multipart_encoder_calls(content)
        content = re.sub(r'''(callMultipart<[^>]+>\([\s\S]*?)\bfields\s*:''', r'''\1formFields:''', content)
        content = re.sub(r'''(callMultipart<[^>]+>\([\s\S]*?)\bfile\s*:''', r'''\1fileBytes:''', content)
        content = re.sub(
            r'''(callMultipart<[^>]+>\([\s\S]*?fileBytes\s*:\s*[^,]+,\n)(?!\s*fileName\s*:)''',
            r'''\1      fileName: 'upload.bin',\n''',
            content,
        )
        content = ApiSdkGeneratorClient._fix_dart_multipart_encoder_calls(content)
        content = re.sub(
            r'''CryptoPipeline\(\s*xorProcessor\s*:\s*(?:const\s+)?XorCryptoProcessor\(\)\s*,\s*caesarProcessor\s*:\s*(?:const\s+)?CaesarCryptoProcessor\(\)\s*,?\s*\)''',
            "CryptoPipeline()",
            content,
            flags=re.DOTALL,
        )
        content = re.sub(
            r'''CryptoPipeline\(\s*xorCryptoProcessor\s*:\s*XorCryptoProcessor\(\)\s*,\s*caesarCryptoProcessor\s*:\s*CaesarCryptoProcessor\(\)\s*,?\s*\)''',
            "CryptoPipeline()",
            content,
            flags=re.DOTALL,
        )
        content = re.sub(
            r'''(?<![\w.])responseDecoder\s*\.\s*(?:decode|fromObfuscatedData)\s*\(\s*dataValue\s*\)''',
            "responseDecoder(dataValue)",
            content,
        )
        if "BaseResponse<dynamic> _decodeEnvelope" in content:
            def clean_decode_envelope(match):
                body = re.sub(
                    r'''\n\s*return\s+responseDecoder\s*\(\s*dataValue\s*\)\s*;\s*\n''',
                    "\n",
                    match.group(0),
                )
                return body

            content = re.sub(
                r'''BaseResponse<dynamic>\s+_decodeEnvelope\s*\([\s\S]*?\n\s*}\n''',
                clean_decode_envelope,
                content,
                count=1,
            )
        return content

    @staticmethod
    def _fix_dart_multipart_encoder_calls(content: str) -> str:
        marker = "multipartBodyEncoder.encode("
        search_start = 0
        while True:
            start = content.find(marker, search_start)
            if start < 0:
                return content
            open_paren = content.find("(", start)
            if open_paren < 0:
                return content
            depth = 0
            end = None
            for index in range(open_paren, len(content)):
                char = content[index]
                if char == "(":
                    depth += 1
                elif char == ")":
                    depth -= 1
                    if depth == 0:
                        end = index + 1
                        break
            if end is None:
                return content
            block = content[start:end]
            fixed_block = re.sub(r'''
\s*fileName\s*:\s*['"]upload\.bin['"]\s*,''', "", block)
            fixed_block = re.sub(r'''\bformFields\s*:\s*(?:fields|formFields)\s*,''', "fields: formFields,", fixed_block)
            content = content[:start] + fixed_block + content[end:]
            search_start = start + len(fixed_block)

    @staticmethod
    def _remove_dart_method_by_name(content, method_name):
        pos = content.find(method_name)
        if pos < 0:
            return content

        # Walk to declaration line.
        line_start = content.rfind("\n", 0, pos)
        line_start = 0 if line_start < 0 else line_start + 1

        # If method has generic name, line_start is enough for Dart class method.
        brace = content.find("{", pos)
        if brace < 0:
            return content

        # Skip named-parameter braces before real body.
        paren_depth = 0
        body_start = None
        i = line_start
        while i < len(content):
            ch = content[i]
            if ch == "(":
                paren_depth += 1
            elif ch == ")":
                if paren_depth > 0:
                    paren_depth -= 1
            elif ch == "{" and paren_depth == 0:
                body_start = i
                break
            elif ch == ";" and paren_depth == 0:
                return content
            i += 1

        if body_start is None:
            return content

        depth = 0
        end = None
        for j in range(body_start, len(content)):
            ch = content[j]
            if ch == "{":
                depth += 1
            elif ch == "}":
                depth -= 1
                if depth == 0:
                    end = j + 1
                    break
        if end is None:
            return content

        while end < len(content) and content[end] in " \t\r\n":
            end += 1
        return content[:line_start] + content[end:]

    @staticmethod
    def _fix_dart_protobuf_only_client(content, path, c):
        if not path.endswith("sdk_api_client.dart") and "class SdkApiClient" not in content:
            return content
        if getattr(c, "_single_protocol", None) != "PROTOBUF":
            return content

        # PROTOBUF runtime should only expose callProtobuf; remove Map/JSON call if generated.
        # Remove call<Req, Resp> method while keeping callProtobuf.
        if "call<Req, Resp>" in content:
            content = ApiSdkGeneratorClient._remove_dart_method_by_name(content, "call<Req, Resp>")
        if "call<Req,Resp>" in content:
            content = ApiSdkGeneratorClient._remove_dart_method_by_name(content, "call<Req,Resp>")

        # Remove JSON/form request encoders if present.
        for method_name in [
            "_encodeRequestBody",
            "_encodeJson",
            "encodeJson",
            "_encodeFlattenForm",
            "encodeFlattenForm",
            "_encodeFormWithJson",
            "encodeFormWithJson",
        ]:
            while method_name in content:
                updated = ApiSdkGeneratorClient._remove_dart_method_by_name(content, method_name)
                if updated == content:
                    break
                content = updated

        return content

    @staticmethod
    def _fix_dart_remove_unused_call_protobuf(content: str, protocols: List[str]) -> str:
        if "PROTOBUF" in set(protocols or []):
            return content
        if "callProtobuf" not in content:
            return content

        name_pos = content.find("callProtobuf<")
        if name_pos < 0:
            name_pos = content.find("callProtobuf(")
        if name_pos < 0:
            return content

        # Find the beginning of the method declaration line.
        line_start = content.rfind("\n", 0, name_pos)
        if line_start < 0:
            line_start = 0
        else:
            line_start += 1
        while line_start > 0 and content[line_start:line_start + 2] not in ("  ", "\t"):
            prev = content.rfind("\n", 0, line_start - 1)
            if prev < 0:
                break
            line_start = prev + 1

        # Find the real method body "{". Dart named parameters also use "{",
        # so skip braces while we are still inside the parameter parentheses.
        paren_depth = 0
        body_start = None
        i = line_start
        while i < len(content):
            ch = content[i]
            if ch == "(":
                paren_depth += 1
            elif ch == ")":
                if paren_depth > 0:
                    paren_depth -= 1
            elif ch == "{" and paren_depth == 0:
                body_start = i
                break
            elif ch == ";" and paren_depth == 0:
                return content
            i += 1

        if body_start is None:
            return content

        depth = 0
        body_end = None
        for j in range(body_start, len(content)):
            ch = content[j]
            if ch == "{":
                depth += 1
            elif ch == "}":
                depth -= 1
                if depth == 0:
                    body_end = j + 1
                    break

        if body_end is None:
            return content

        while body_end < len(content) and content[body_end] in " \t\r\n":
            body_end += 1

        return content[:line_start] + content[body_end:]

    @staticmethod
    def _fix_api_protocol_values(content: str, path: str, c: SdkGenerateConfig) -> str:
        protocols = getattr(c, "_protocols", None) or (
            [] if not getattr(c, "_single_protocol", None) else [getattr(c, "_single_protocol")])
        if not protocols or "ApiProtocol" not in content:
            return content

        normalized_path = path.replace("\\", "/")

        if c.language == "dart":
            token = ", ".join(_dart_protocol_token(protocol) for protocol in protocols)
            updated = re.sub(
                r'''enum\s+ApiProtocol\s*\{[^}]*}''',
                f"enum ApiProtocol {{ {token} }}",
                content,
                flags=re.DOTALL,
            )
            for protocol in ["JSON", "FLATTEN_FORM", "FORM_WITH_JSON", "PROTOBUF", "MULTIPART"]:
                updated = updated.replace(f"ApiProtocol.{protocol}", f"ApiProtocol.{_dart_protocol_token(protocol)}")
            if updated != content:
                return updated
            if normalized_path.endswith("api_protocol.dart"):
                return f"enum ApiProtocol {{ {token} }}\n"
            return content

        if c.language == "kotlin":
            token = ", ".join(protocols)
            updated = re.sub(
                r'''enum\s+class\s+ApiProtocol\s*\{[^}]*}''',
                f"enum class ApiProtocol {{ {token} }}",
                content,
                flags=re.DOTALL,
            )
            if updated != content:
                return updated
            if normalized_path.endswith("ApiProtocol.kt"):
                package_match = re.search(r'''^\s*package\s+[A-Za-z0-9_.]+''', content, flags=re.MULTILINE)
                package_line = package_match.group(0).strip() + "\n\n" if package_match else ""
                return f"{package_line}enum class ApiProtocol {{ {token} }}\n"
            return content

        if c.language == "java":
            token = ", ".join(protocols)

            def replace_java_enum(match):
                prefix = match.group(1) or ""
                return f"{prefix}enum ApiProtocol {{ {token} }}"

            updated = re.sub(
                r'''(public\s+)?enum\s+ApiProtocol\s*\{[^}]*}''',
                replace_java_enum,
                content,
                flags=re.DOTALL,
            )
            if updated != content:
                return updated
            if normalized_path.endswith("ApiProtocol.java"):
                package_match = re.search(r'''^\s*package\s+[^;]+;''', content, flags=re.MULTILINE)
                package_line = package_match.group(0).strip() + "\n\n" if package_match else ""
                return f"{package_line}public enum ApiProtocol {{ {token} }}\n"
            return content

        return content

    @staticmethod
    def _fix_kotlin_sdk_api_client_unwrap(content, path):
        if not path.endswith("SdkApiClient.kt") and "class SdkApiClient" not in content:
            return content
        if "responseDataKey" not in content or "responseDecoder" not in content:
            return content

        content = re.sub(
            r'''\(\s*Map\s*<\s*String\s*,\s*Any\??\s*>\s*\)\s*->\s*Resp''',
            "(Any?) -> Resp",
            content,
        )
        content = re.sub(
            r'''[ \t]*val\s+baseResponse\s*=\s*BaseResponse\s*<[^>]+>\s*\([\s\S]*?data\s*=\s*dataValue[\s\S]*?\)\s*\n[ \t]*val\s+_\s*=\s*baseResponse\s*\n''',
            "",
            content,
            flags=re.DOTALL,
        )
        content = re.sub(
            r'''[ \t]*val\s+_\s*=\s*BaseResponse\s*<[^>]+>\s*\([\s\S]*?data\s*=\s*dataValue[\s\S]*?\)\s*\n''',
            "",
            content,
            flags=re.DOTALL,
        )
        content = re.sub(
            r'''[ \t]*val\s+baseResponse\s*=\s*BaseResponse\s*<[^>]+>\s*\([\s\S]*?data\s*=\s*dataValue[\s\S]*?\)\s*\n''',
            "",
            content,
            flags=re.DOTALL,
        )

        if re.search(r"return\s+responseDecoder\(baseResponse\.data\)", content):
            return content  # Existing decoder return follows business-envelope validation.
        if "return responseDecoder(dataValue)" in content and "return dataValue as Resp" not in content:
            return content

        canonical_pattern = re.compile(
            r'''(?P<indent>[ \t]*)(?P<stmt>val\s+dataValue\s*=\s*[^;\n]*responseDataKey[^\n]*)\s*
(?P<body>.*?)
(?P=indent)(?:@Suppress\("UNCHECKED_CAST"\)\s*)?return\s+dataValue\s+as\s+Resp''',
            re.DOTALL,
        )
        m = canonical_pattern.search(content)
        if m:
            indent = m.group("indent")
            stmt = m.group("stmt")
            branch = stmt + "\n" + indent + "return responseDecoder(dataValue)"
            return content[:m.start()] + branch + content[m.end():]

        pattern = re.compile(
            r'''(?P<indent>[ \t]*)(?P<stmt>val\s+dataValue\s*=\s*[^;\n]*responseDataKey[^\n]*)''',
            re.MULTILINE,
        )
        m = pattern.search(content)
        if not m:
            return content

        indent = m.group("indent")
        stmt = m.group("stmt")
        branch = (
                stmt
                + "\n"
                + indent + "return responseDecoder(dataValue)"
        )
        content = content[:m.start("stmt")] + branch + content[m.end("stmt"):]

        content = re.sub(
            r'''\s*else\s*\{\s*throw\s+SdkDecodeException\([^}]+?\)\s*}''',
            "",
            content,
            count=1,
            flags=re.DOTALL,
        )
        return content

    @staticmethod
    def _fix_java_sdk_api_client_unwrap(content, path):
        if not path.endswith("SdkApiClient.java") and "class SdkApiClient" not in content:
            return content
        if "responseDataKey" not in content or "responseDecoder" not in content:
            return content

        content = re.sub(
            r'''Resp\s+decode\s*\(\s*Map\s*<\s*String\s*,\s*Object\s*>\s+\w+\s*\)''',
            "Resp decode(Object data)",
            content,
        )
        content = re.sub(
            r'''Resp\s+decode\s*\(\s*Map\s*<\s*String\s*,\s*\?\s*>\s+\w+\s*\)''',
            "Resp decode(Object data)",
            content,
        )
        content = re.sub(
            r'''Resp\s+decode\s*\(\s*Map\s*<\s*String\s*,\s*[^>]+>\s+\w+\s*\)''',
            "Resp decode(Object data)",
            content,
        )
        content = re.sub(
            r'''[ \t]*(?:final\s+)?BaseResponse\s*<[^>]+>\s+baseResponse\s*=\s*new\s+BaseResponse\s*<[^>]*>\s*\([\s\S]*?dataValue[\s\S]*?\);\s*\n[ \t]*(?:final\s+)?BaseResponse\s*<[^>]+>\s+_\s*=\s*baseResponse\s*;\s*\n''',
            "",
            content,
            flags=re.DOTALL,
        )
        content = re.sub(
            r'''[ \t]*(?:final\s+)?BaseResponse\s*<[^>]+>\s+baseResponse\s*=\s*new\s+BaseResponse\s*<[^>]*>\s*\([\s\S]*?dataValue[\s\S]*?\);\s*\n''',
            "",
            content,
            flags=re.DOTALL,
        )
        content = re.sub(
            r'''[ \t]*(?:final\s+)?BaseResponse\s*<[^>]+>\s+_\s*=\s*new\s+BaseResponse\s*<[^>]*>\s*\([\s\S]*?dataValue[\s\S]*?\);\s*\n''',
            "",
            content,
            flags=re.DOTALL,
        )

        decoder_method = "decode"
        method_match = re.search(r'''responseDecoder\.(\w+)\s*\(''', content)
        if method_match:
            decoder_method = method_match.group(1)
        decoder_call = f"responseDecoder.{decoder_method}(dataValue)"

        if f"return {decoder_call};" in content and "return (Resp) dataValue" not in content:
            return content

        canonical_pattern = re.compile(
            r'''(?P<indent>[ \t]*)(?P<stmt>(?:Object|final\s+Object|var)\s+dataValue\s*=\s*[^;\n]*responseDataKey[^\n]*;)\s*
(?P<body>.*?)
(?P=indent)(?:@SuppressWarnings\("[^"]+"\)\s*)?return\s+\(Resp\)\s*dataValue\s*;''',
            re.DOTALL,
        )
        m = canonical_pattern.search(content)
        if m:
            indent = m.group("indent")
            stmt = m.group("stmt")
            branch = stmt + "\n" + indent + f"return {decoder_call};"
            return content[:m.start()] + branch + content[m.end():]

        pattern = re.compile(
            r'''(?P<indent>[ \t]*)(?P<stmt>(?:Object|final\s+Object|var)\s+dataValue\s*=\s*[^;\n]*responseDataKey[^\n]*;)''',
            re.MULTILINE,
        )
        m = pattern.search(content)
        if not m:
            return content
        indent = m.group("indent")
        stmt = m.group("stmt")
        branch = stmt + "\n" + indent + f"return {decoder_call};"
        return content[:m.start("stmt")] + branch + content[m.end("stmt"):]

    @staticmethod
    def _fix_dart_sdk_api_client_unwrap(content: str) -> str:
        if "envelopeMap[api.responseDataKey]" not in content:
            return content

        content = re.sub(
            r'''required\s+Resp\s+Function\(\s*Map\s*<\s*String\s*,\s*dynamic\s*>\s*\)\s+responseDecoder''',
            "required Resp Function(dynamic) responseDecoder",
            content,
        )
        content = re.sub(
            r'''Resp\s+Function\(\s*Map\s*<\s*String\s*,\s*dynamic\s*>\s*\)\s+responseDecoder''',
            "Resp Function(dynamic) responseDecoder",
            content,
        )
        content = re.sub(
            r'''[ \t]*final\s+(?:BaseResponse\s*<\s*dynamic\s*>\s+)?baseResponse\s*=\s*BaseResponse\s*<\s*dynamic\s*>\s*\(\s*code:\s*code,\s*msg:\s*msg,\s*data:\s*dataValue,\s*\);\s*\n[ \t]*final\s+_\s*=\s*baseResponse;\s*\n''',
            "",
            content,
            flags=re.DOTALL,
        )
        content = re.sub(
            r'''[ \t]*final\s+BaseResponse\s*<\s*dynamic\s*>\s+_\s*=\s*BaseResponse\s*<\s*dynamic\s*>\s*\(\s*code:\s*code,\s*msg:\s*msg,\s*data:\s*dataValue,\s*\);\s*\n''',
            "",
            content,
            flags=re.DOTALL,
        )

        if (
                "return responseDecoder(dataValue);" in content
                and "return dataValue as Resp" not in content
                and "dataValue is! Map" not in content
        ):
            return content

        canonical_pattern = re.compile(
            r'''(?P<indent>[ \t]*)(?P<stmt>(?:final\s+dynamic|final\s+Object\?|final\s+Object|final|var|dynamic|Object\?)\s+dataValue\s*=\s*envelopeMap\[api\.responseDataKey];)\s*
(?P<body>.*?)
(?P=indent)return\s+dataValue\s+as\s+Resp;''',
            re.DOTALL,
        )
        m = canonical_pattern.search(content)
        if m:
            indent = m.group("indent")
            stmt = m.group("stmt")
            branch = (
                    stmt
                    + "\n"
                    + indent + "return responseDecoder(dataValue);"
            )
            return content[:m.start()] + branch + content[m.end():]

        assignment_pattern = re.compile(
            r'''(?P<indent>[ \t]*)(?P<stmt>(?:final\s+dynamic|final\s+Object\?|final\s+Object|final|var|dynamic|Object\?)\s+dataValue\s*=\s*envelopeMap\[api\.responseDataKey];)'''
        )
        m = assignment_pattern.search(content)
        if not m:
            return content

        indent = m.group("indent")
        stmt = m.group("stmt")
        branch = (
                stmt
                + "\n"
                + indent + "return responseDecoder(dataValue);"
        )
        content = content[:m.start("stmt")] + branch + content[m.end("stmt"):]

        content = re.sub(
            r'''\s*else\s*\{\s*throw\s+const\s+SdkDecodeException\([^;]+;\s*}''',
            "",
            content,
            count=1,
            flags=re.DOTALL,
        )
        content = re.sub(
            r'''\s*else\s*\{\s*throw\s+SdkDecodeException\([^;]+;\s*}''',
            "",
            content,
            count=1,
            flags=re.DOTALL,
        )
        return content

    @staticmethod
    def _fix_dart_binary_body_types(content: str, path: str) -> str:
        if not path.endswith(".dart"):
            return content

        binary_markers = [
            "Uint8List",
            "HttpRequest",
            "HttpResponse",
            "CryptoPipeline",
            "RequestBodyGzipProcessor",
            "ResponseBodyGzipProcessor",
            "IntegritySigner",
            "requestBytes",
            "responseBytes",
        ]
        if not any(marker in content for marker in binary_markers):
            return content

        replacements = {
            "var requestBytes = convert.utf8.encode(rawJsonValue);":
                "Uint8List requestBytes = Uint8List.fromList(convert.utf8.encode(rawJsonValue));",
            "final requestBytes = convert.utf8.encode(rawJsonValue);":
                "final Uint8List requestBytes = Uint8List.fromList(convert.utf8.encode(rawJsonValue));",
            "var requestBytes = convert.utf8.encode(jsonCodec.toJson(requestMap));":
                "Uint8List requestBytes = Uint8List.fromList(convert.utf8.encode(jsonCodec.toJson(requestMap)));",
            "final requestBytes = convert.utf8.encode(jsonCodec.toJson(requestMap));":
                "final Uint8List requestBytes = Uint8List.fromList(convert.utf8.encode(jsonCodec.toJson(requestMap)));",
        }
        for old, new in replacements.items():
            content = content.replace(old, new)

        content = re.sub(
            r'''var\s+requestBytes\s*=\s*convert\.utf8\.encode\(([^;]+)\);''',
            r'''Uint8List requestBytes = Uint8List.fromList(convert.utf8.encode(\1));''',
            content,
        )
        content = re.sub(
            r'''var\s+responseBytes\s*=\s*cryptoPipeline\.decrypt\(''',
            "Uint8List responseBytes = cryptoPipeline.decrypt(",
            content,
        )
        content = re.sub(
            r'''var\s+responseBytes\s*=\s*responseBodyGzipProcessor\.ungzip\(''',
            "Uint8List responseBytes = responseBodyGzipProcessor.ungzip(",
            content,
        )
        content = re.sub(
            r'''cryptoPipeline\.decrypt\(([^\n,]+),\s*httpResponse\)''',
            r'''cryptoPipeline.decrypt(\1, httpResponse.headers)''',
            content,
        )
        content = re.sub(
            r'''cryptoPipeline\.decrypt\(([^\n,]+),\s*response\)''',
            r'''cryptoPipeline.decrypt(\1, response.headers)''',
            content,
        )

        content = re.sub(r'''\bList<int>\s+requestBytes\b''', "Uint8List requestBytes", content)
        content = re.sub(r'''\bList<int>\s+responseBytes\b''', "Uint8List responseBytes", content)
        content = re.sub(r'''\bfinal\s+List<int>\s+requestBytes\b''', "final Uint8List requestBytes", content)
        content = re.sub(r'''\bfinal\s+List<int>\s+responseBytes\b''', "final Uint8List responseBytes", content)

        gzip_return_patterns = [
            (r'''return\s+GZipCodec\(\)\.encode\(([^;]+)\);''',
             r'''return Uint8List.fromList(GZipCodec().encode(\1));'''),
            (r'''return\s+GZipCodec\(\)\.decode\(([^;]+)\);''',
             r'''return Uint8List.fromList(GZipCodec().decode(\1));'''),
            (r'''return\s+gzip\.encode\(([^;]+)\);''', r'''return Uint8List.fromList(gzip.encode(\1));'''),
            (r'''return\s+gzip\.decode\(([^;]+)\);''', r'''return Uint8List.fromList(gzip.decode(\1));'''),
        ]
        for pattern, replacement in gzip_return_patterns:
            content = re.sub(pattern, replacement, content)

        if "Uint8List" in content and "dart:typed_data" not in content:
            content = "import 'dart:typed_data';\n" + content
        return content

    @staticmethod
    def _validate_request_headers_provider_contract(result: Dict[str, Any], c: SdkGenerateConfig) -> None:
        clients = [f["content"] for f in result["files"] if "class SdkApiClient" in f["content"]]
        if len(clients) != 1:
            raise ApiSdkGeneratorError("requestHeadersProvider requires exactly one SdkApiClient")
        content = clients[0]
        invoke = {"kotlin": "sessionRequestHeadersProvider()", "java": "requestHeadersProvider.get()", "dart": "requestHeadersProvider()"}[c.language]
        if "requestHeadersProvider" not in content or content.count(invoke) != 1:
            raise ApiSdkGeneratorError("requestHeadersProvider must be evaluated once in the shared merge helper")
        if c.language == "kotlin":
            balanced = ApiSdkGeneratorClient._kotlin_balanced_end
            methods = {}
            for match in re.finditer(r"\bfun\s+(?:<[^\n]+?>\s*)?(\w+)\s*\(", content):
                end = balanced(content, match.end() - 1)
                brace = content.find("{", end)
                if brace < 0:
                    continue
                body_end = balanced(content, brace, "{", "}")
                methods[match.group(1)] = content[brace:body_end]
            def reaches_merge(name: str, visited: Set[str]) -> bool:
                if name == "mergeRequestHeaders":
                    return True
                if name in visited:
                    return False
                visited = visited | {name}
                body = methods.get(name, "")
                return any(reaches_merge(call, visited) for call in re.findall(r"\b(\w+)\s*\(", body) if call in methods)
            for name, body in methods.items():
                if "transport.execute(" in body and not reaches_merge(name, set()):
                    raise ApiSdkGeneratorError(f"requestHeadersProvider missing from send path {name}")
                if "api.defaultHeaders" in body and "mergeRequestHeaders(api.defaultHeaders)" not in body:
                    raise ApiSdkGeneratorError(f"requestHeadersProvider bypassed by default headers in {name}")
        elif not re.search(r"_?mergeRequestHeaders\(api\.(?:getDefaultHeaders\(\)|defaultHeaders)\)", content):
            raise ApiSdkGeneratorError("requestHeadersProvider missing from shared send path")

    @staticmethod
    def _fix_request_headers_provider(content: str, path: str, c: SdkGenerateConfig) -> str:
        """Own the session-header seam even when Kotlin runtime is regenerated by AI."""
        if c.language != "kotlin":
            return content
        balanced = ApiSdkGeneratorClient._kotlin_balanced_end
        if "class SdkApiClient" in content:
            declaration = re.search(r"class\s+SdkApiClient\s*\(", content)
            if not declaration:
                raise ApiSdkGeneratorError("SdkApiClient requires a primary constructor for requestHeadersProvider")
            end = balanced(content, declaration.end() - 1)
            params = content[declaration.end():end - 1]
            params = re.sub(r"\b(?:(?:private|public|internal)\s+)?(?:val|var)\s+(?=requestHeadersProvider\s*:)", "", params)
            content = content[:declaration.end()] + params + content[end - 1:]
            if "sessionRequestHeadersProvider" not in content:
                # AI may implement the requested seam itself, but Python owns its
                # merge semantics. Replace AI helpers rather than layering a second
                # provider evaluation or incompatible setter on top.
                for name in ("mergeRequestHeaders", "setRequestHeadersProvider"):
                    match = re.search(rf"(?m)^[ \t]*(?:(?:private|public|internal)\s+)?fun\s+{name}\s*\(", content)
                    if match:
                        method_end = balanced(content, match.end() - 1)
                        brace = content.find("{", method_end)
                        body_end = balanced(content, brace, "{", "}")
                        content = content[:match.start()] + content[body_end:]
            if not re.search(r"\brequestHeadersProvider\s*:", params):
                params = params.rstrip().rstrip(",")
                params += ("," if params.strip() else "") + "\n    requestHeadersProvider: () -> Map<String, String> = { emptyMap() }\n"
                content = content[:declaration.end()] + params + content[end - 1:]
            if "private fun mergeRequestHeaders(" not in content:
                end = balanced(content, declaration.end() - 1)
                brace = content.find("{", end)
                helper = '''
    @Volatile private var sessionRequestHeadersProvider: () -> Map<String, String> = requestHeadersProvider

    fun setRequestHeadersProvider(provider: () -> Map<String, String>) {
        sessionRequestHeadersProvider = provider
    }

    private fun mergeRequestHeaders(defaults: Map<String, String>): LinkedHashMap<String, String> {
        val headers = linkedMapOf<String, String>()
        fun merge(values: Map<String, String>, dynamic: Boolean) {
            for ((key, value) in values) {
                val auth = key.equals("Authorization", ignoreCase = true) ||
                    key.equals(SdkDefaultHeaders.authorizationHeaderName, ignoreCase = true)
                if (auth && (!dynamic || value.isBlank())) continue
                headers.keys.removeAll { existing -> existing.equals(key, ignoreCase = true) }
                headers[key] = value
            }
        }
        merge(defaults, false)
        val dynamicHeaders = sessionRequestHeadersProvider()
        merge(dynamicHeaders, true)
        return headers
    }
'''
                content = content[:brace + 1] + helper + content[brace + 1:]
            # Collapse legacy map construction plus putAll into one copy/merge.
            content = re.sub(
                r"(?m)^(?P<indent>[ \t]*)(?:val|var)\s+(?P<name>\w+)\s*(?::\s*MutableMap<String,\s*String>)?\s*=\s*(?:mutableMapOf|linkedMapOf|hashMapOf|(?:java\.util\.)?LinkedHashMap|(?:java\.util\.)?HashMap)<String,\s*String>\(\)\s*\n(?:[ \t]*(?P=name)\.putAll\(SdkDefaultHeaders\.headers\)\s*\n)?[ \t]*(?P=name)\.putAll\(api\.defaultHeaders\)",
                r"\g<indent>val \g<name> = mergeRequestHeaders(api.defaultHeaders)", content,
            )
            content = content.replace("api.defaultHeaders.toMutableMap()", "mergeRequestHeaders(api.defaultHeaders)")
            # buildBaseHeaders is the shared path in some AI runtimes: normalize its
            # implementation, not each caller, or the provider would run twice.
            import_line = f"import {c.package_name}.generated.SdkDefaultHeaders"
            if import_line not in content:
                content = re.sub(r"(?m)^(package [^\n]+)\n", r"\1\n\n" + import_line + "\n", content, count=1)
        elif "SdkApiClient(" in content:
            for factory in reversed(list(re.finditer(r"\bfun\s+create\s*\(", content))):
                end = balanced(content, factory.end() - 1)
                params = content[factory.end():end - 1]
                if "requestHeadersProvider" not in params:
                    params = params.rstrip().rstrip(",")
                    params += ("," if params.strip() else "") + "\n    requestHeadersProvider: () -> Map<String, String> = { emptyMap() }\n"
                    content = content[:factory.end()] + params + content[end - 1:]
                end = balanced(content, factory.end() - 1)
                brace = content.find("{", end)
                if brace < 0:
                    continue
                body_end = balanced(content, brace, "{", "}")
                body = content[brace:body_end]
                for call in reversed(list(re.finditer(r"\bSdkApiClient\(", body))):
                    call_end = balanced(body, call.end() - 1)
                    args = body[call.end():call_end - 1]
                    if "requestHeadersProvider =" not in args:
                        args = args.rstrip().rstrip(",")
                        args += ("," if args.strip() else "") + " requestHeadersProvider = requestHeadersProvider"
                        body = body[:call.end()] + args + body[call_end - 1:]
                content = content[:brace] + body + content[body_end:]
        if "class SdkApiClient" in content and "SdkDefaultHeaders.appHeaders()" not in content:
            content = content.replace("        merge(defaults, false)",
                                      "        merge(defaults, false)\n        merge(SdkDefaultHeaders.appHeaders(), false)", 1)
        from .common_utils import normalize_kotlin_sdk_request_headers_contract
        return normalize_kotlin_sdk_request_headers_contract(content)

    @staticmethod
    def _append(out: List[Dict[str, str]], seen: Set[str], data: Dict[str, Any], c: SdkGenerateConfig) -> None:
        ApiSdkGeneratorClient.validate_files_json(data)
        for item in data["files"]:
            path = ApiSdkGeneratorClient._normalize_output_path_for_language(item["path"], c)
            content = item["content"]

            if c.language == "dart" and not getattr(c, "_has_header_value_mix", False) and path.endswith(
                    "header_value_mixer.dart"):
                continue

            # Java/Kotlin/Dart config files must only be generated by Python under generated/.
            # Drop AI-runtime copies in the root package to avoid duplicate classes.
            if c.language in {"java", "kotlin"}:
                root_runtime_dir = "src/main/java/" + c.package_name.replace(".", "/") + "/"
                generated_runtime_dir = root_runtime_dir + "generated/"
                if path.startswith(root_runtime_dir) and not path.startswith(generated_runtime_dir):
                    if path.endswith("/SdkRequestEncryptionConfig.java") or path.endswith(
                            "/SdkRequestEncryptionConfig.kt"):
                        continue
                    if path.endswith("/SdkDefaultHeaders.java") or path.endswith("/SdkDefaultHeaders.kt"):
                        continue
                    if path.endswith("/CryptoAlgorithm.java") or path.endswith("/CryptoAlgorithm.kt"):
                        continue

                    # CryptoPipeline is rewritten deterministically and contains the concrete
                    # processor classes required by the active crypto combination. Drop any
                    # AI-generated standalone processor file to avoid duplicate top-level class
                    # definitions such as CryptoProcessors.kt + CryptoPipeline.kt both defining
                    # XorCryptoProcessor/CaesarCryptoProcessor.
                    is_crypto_pipeline = path.endswith("/CryptoPipeline.kt") or path.endswith("/CryptoPipeline.java")
                    has_standalone_crypto_processor = any(token in content for token in (
                        "class XorCryptoProcessor",
                        "class CaesarCryptoProcessor",
                        "class VigenereCryptoProcessor",
                        "final class XorCryptoProcessor",
                        "final class CaesarCryptoProcessor",
                        "final class VigenereCryptoProcessor",
                    ))
                    if has_standalone_crypto_processor and not is_crypto_pipeline:
                        continue

            if c.language == "dart":
                # Dart deterministic config files must only live under lib/generated/.
                # Drop AI-runtime copies in lib/ root.
                if path in {
                    "lib/sdk_request_encryption_config.dart",
                    "lib/sdk_request_customization_config.dart",
                    "lib/sdk_default_headers.dart",
                    "lib/crypto_algorithm.dart",
                }:
                    continue

            # Python-generated config files are deterministic and must override any AI-runtime
            # duplicates. Otherwise an AI-generated sdk_request_encryption_config.dart may keep
            # forbidden placeholders such as <TODO_INTEGRITY_SIGN_HEADER>.
            deterministic_config_paths = {
                "lib/generated/sdk_request_encryption_config.dart",
                "lib/generated/sdk_request_customization_config.dart",
                "lib/generated/sdk_default_headers.dart",
                "src/main/java/" + c.package_name.replace(".", "/") + "/generated/SdkRequestEncryptionConfig.kt",
                "src/main/java/" + c.package_name.replace(".", "/") + "/generated/SdkRequestCustomizationConfig.kt",
                "src/main/java/" + c.package_name.replace(".", "/") + "/generated/SdkDefaultHeaders.kt",
                "src/main/java/" + c.package_name.replace(".", "/") + "/generated/SdkRequestEncryptionConfig.java",
                "src/main/java/" + c.package_name.replace(".", "/") + "/generated/SdkRequestCustomizationConfig.java",
                "src/main/java/" + c.package_name.replace(".", "/") + "/generated/SdkDefaultHeaders.java",
            }
            if path in seen:
                if path in deterministic_config_paths:
                    for existing in out:
                        if existing["path"] == path:
                            existing["content"] = content
                            break
                continue
            content = content.replace(f"package {c.package_name}.core", f"package {c.package_name}")
            content = content.replace(f"package {c.package_name}.runtime", f"package {c.package_name}")
            content = content.replace(f"import {c.package_name}.core.", f"import {c.package_name}.")
            content = content.replace(f"import {c.package_name}.runtime.", f"import {c.package_name}.")

            content = ApiSdkGeneratorClient._fix_api_protocol_values(content, path, c)
            content = ApiSdkGeneratorClient._fix_api_definition_no_header_mix_param(content, path, c)
            content = ApiSdkGeneratorClient._deterministic_crypto_pipeline_content(content, path, c)
            content = ApiSdkGeneratorClient._deterministic_integrity_signer_content(content, path, c)
            content = ApiSdkGeneratorClient._fix_crypto_pipeline_compile_time(content, path, c)
            content = ApiSdkGeneratorClient._fix_header_map_type_consistency(content, path)
            content = ApiSdkGeneratorClient._fix_java_config_field_names(content, path, c)
            content = ApiSdkGeneratorClient._fix_header_value_mix_config_refs(content, path, c)
            content = ApiSdkGeneratorClient._fix_multipart_runtime_support(content, path, c)
            content = ApiSdkGeneratorClient._fix_raw_binary_runtime_support(content, path, c)
            content = ApiSdkGeneratorClient._fix_kotlin_okhttp_4_12_transport(content, path, c)
            if c.language == "kotlin":
                content = ApiSdkGeneratorClient._fix_kotlin_runtime_no_data_classes(content, path)
                content = ApiSdkGeneratorClient._fix_kotlin_public_runtime_types(content, path)
                content = ApiSdkGeneratorClient._fix_kotlin_api_logging_runtime(content, path)
                content = ApiSdkGeneratorClient._fix_kotlin_crypto_processor_contract(content, path)
                content = ApiSdkGeneratorClient._fix_kotlin_sdk_api_client_unwrap(content, path)
            if c.language == "java":
                content = ApiSdkGeneratorClient._fix_java_api_logging_runtime(content, path)
                content = ApiSdkGeneratorClient._fix_java_sdk_api_client_unwrap(content, path)
                content = ApiSdkGeneratorClient._fix_java_crypto_decrypt_headers(content, path)
                content = ApiSdkGeneratorClient._fix_java_crypto_pipeline_construction(content, path)
                content = ApiSdkGeneratorClient._fix_java_predefined_key_schema_access(content, path)
                content = ApiSdkGeneratorClient._fix_java_transport_and_checked_exceptions(content, path)

            if c.language == "dart":
                # Dart runtime files are normalized out of lib/src, so barrel imports/exports must not reference src/.
                content = content.replace("export 'src/", "export '")
                content = content.replace('export "src/', 'export "')
                content = content.replace("import 'src/", "import '")
                content = content.replace('import "src/', 'import "')

                # Deterministic fix for Dart binary crypto buffers.
                # For Xor/Caesar/Vigenere processors, force Uint8List.fromList(input).
                if (
                        path.endswith("crypto_processor.dart")
                        or "class XorCryptoProcessor" in content
                        or "class CaesarCryptoProcessor" in content
                        or "class VigenereCryptoProcessor" in content
                ):
                    content = content.replace("List<int>.filled(input.length, 0)", "Uint8List.fromList(input)")
                    if "Uint8List.fromList(input)" in content and "dart:typed_data" not in content:
                        content = "import 'dart:typed_data';\n" + content

                if path.endswith("sdk_api_client.dart") or "class SdkApiClient" in content:
                    content = ApiSdkGeneratorClient._fix_dart_protobuf_only_client(content, path, c)
                    content = ApiSdkGeneratorClient._fix_dart_sdk_api_client_unwrap(content)
                    content = ApiSdkGeneratorClient._fix_dart_remove_unused_call_protobuf(
                        content,
                        getattr(c, "_protocols", None) or [],
                    )
                    content = ApiSdkGeneratorClient._fix_dart_integrity_compile_time_branches(content, path, c)

                if path.endswith(".dart"):
                    content = ApiSdkGeneratorClient._fix_dart_api_logging_runtime(content, path, c)
                    content = ApiSdkGeneratorClient._fix_dart_binary_body_types(content, path)
                    content = ApiSdkGeneratorClient._fix_dart_crypto_runtime_imports(content, path)
                    content = ApiSdkGeneratorClient._fix_dart_runtime_constructor_and_call_issues(content, path)
                    content = ApiSdkGeneratorClient._fix_dart_remove_header_value_mix(
                        content,
                        path,
                        getattr(c, "_has_header_value_mix", False),
                    )
                    content = ApiSdkGeneratorClient._fix_dart_common_syntax(content, path)
                    content = ApiSdkGeneratorClient._fix_dart_imports(content)

            content = ApiSdkGeneratorClient._fix_customization_flow_contract(content, path)
            content = ApiSdkGeneratorClient._fix_request_headers_provider(content, path, c)

            if path.endswith("sdk_request_encryption_config.dart") or path.endswith(
                    "SdkRequestEncryptionConfig.kt") or path.endswith("SdkRequestEncryptionConfig.java"):
                content = ApiSdkGeneratorClient._fix_generated_config_placeholders(content)

            out.append({"path": path, "content": content})
            seen.add(path)

    @staticmethod
    def write_files(data: Dict[str, Any], output: Path) -> None:
        output.mkdir(parents=True, exist_ok=True)
        for f in data["files"]:
            p = output / f["path"]
            p.parent.mkdir(parents=True, exist_ok=True)
            p.write_text(f["content"], encoding="utf-8")

    @staticmethod
    def _validate_protobuf_contract(api_doc: Dict[str, Any], data: Dict[str, Any]) -> None:
        proto_bases = {
            api_class_name(api.get("originUri", ""))
            for api in api_doc.get("apis", [])
            if is_protobuf_api(api, api_doc.get("protocol", "JSON"))
        }
        if not proto_bases:
            return

        bad = []
        for api in api_doc.get("apis", []):
            if not is_protobuf_api(api, api_doc.get("protocol", "JSON")):
                continue
            base = api_class_name(api.get("originUri", ""))
            has_proto = False
            expected_file = proto_file_name(api, base)
            for f in data.get("files", []):
                path = f.get("path", "").replace("\\", "/")
                content = f.get("content", "")
                if path.endswith("/" + expected_file) or path.endswith(expected_file):
                    has_proto = True
                    if "${packageName}" in content:
                        bad.append(f"{path}: protoSource packageName placeholder was not replaced")
                    if str(api.get("protoSource") or "") and "syntax" not in content:
                        bad.append(f"{path}: generated proto file seems invalid")
            if not has_proto:
                bad.append(f"{base}: missing generated proto file {expected_file}")

        for f in data.get("files", []):
            path = f.get("path", "").replace("\\", "/")
            content = f.get("content", "")
            for base in proto_bases:
                if f"/entity/{base}Request" in path or f"/entity/{base}Response" in path:
                    bad.append(f"{path}: PROTOBUF entity must not be generated")
                if path.endswith(f"{base}Adapters.kt") or path.endswith(f"{base}Adapters.java") or path.endswith(
                        f"{to_snake(base)}_adapters.dart"):
                    bad.append(f"{path}: PROTOBUF adapters must not be generated")
                if path.endswith(f"{base}Api.kt") or path.endswith(f"{base}Api.java") or path.endswith(
                        f"{to_snake(base)}_api.dart"):
                    if "callProtobuf" not in content:
                        bad.append(f"{path}: PROTOBUF Api must call SdkApiClient.callProtobuf")
                    if path.endswith(".dart") and ".pb.dart" not in content:
                        bad.append(f"{path}: Dart PROTOBUF Api must import protoc-generated .pb.dart file")
                    if "RequestAdapter" in content or "ResponseAdapter" in content or "toObfuscatedMap" in content or "fromObfuscatedMap" in content:
                        bad.append(f"{path}: PROTOBUF Api must not reference JSON adapters")
                    # Exact protobuf message type validation is intentionally lightweight here.
                    # Some api docs may contain duplicated base names or language-specific generated imports.
                    # The deterministic generator above already resolves req/resp from proto comments.
                    # Validation focuses on ensuring protobuf APIs use callProtobuf and do not use JSON adapters.
                    try:
                        api_for_base = next(
                            api for api in api_doc.get("apis", [])
                            if api_class_name(api.get("originUri", "")) == base
                        )
                        _, resp_type = protobuf_req_resp_types(api_for_base, base)
                        if resp_type == "ByteArray":
                            if ("ByteArray" not in content and "byte[]" not in content and "Uint8List" not in content):
                                bad.append(f"{path}: PROTOBUF raw binary response must use ByteArray/byte[]/Uint8List")
                            if "callProtobuf" not in content:
                                bad.append(
                                    f"{path}: PROTOBUF raw binary response must still pass through callProtobuf so response bytes can be decrypted first")
                    except Exception as e:
                        bad.append(f"{path}: failed to validate protobuf raw binary response: {e}")

        runtime_has_call = any("callProtobuf" in f.get("content", "") for f in data.get("files", []))
        if not runtime_has_call:
            bad.append("Runtime missing SdkApiClient.callProtobuf for PROTOBUF APIs")

        if bad:
            raise ApiSdkGeneratorError("protobuf validation failed:\n" + "\n".join(bad[:50]))

    @staticmethod
    def _validate_raw_binary_contract(
            api_doc: Dict[str, Any],
            data: Dict[str, Any],
            c: SdkGenerateConfig,
    ) -> None:
        raw_apis = [
            api for api in api_doc.get("apis", [])
            if isinstance(api, dict) and is_captcha_get_captcha_raw_binary_api(api)
        ]
        if not raw_apis:
            return

        files = data.get("files", [])
        bad = []
        expected_type = raw_binary_response_type(c.language)
        runtime_methods = {
            "callProtobuf" if is_protobuf_api(api, api_doc.get("protocol", "JSON")) else "callRawBinary"
            for api in raw_apis
        }

        for api in raw_apis:
            base = api_class_name(api.get("originUri", ""))
            api_suffix = f"{base}Api.kt" if c.language == "kotlin" else (
                f"{base}Api.java" if c.language == "java" else f"{to_snake(base)}_api.dart"
            )
            api_content = next(
                (str(file.get("content") or "") for file in files
                 if str(file.get("path") or "").replace("\\", "/").endswith(api_suffix)),
                "",
            )
            if not api_content:
                bad.append(f"{base}: missing generated raw binary Api")
                continue

            expected_call = "callProtobuf" if is_protobuf_api(api, api_doc.get("protocol", "JSON")) else "callRawBinary"
            if expected_type not in api_content:
                bad.append(f"{api_suffix}: response must use {expected_type}")
            if expected_call not in api_content:
                bad.append(f"{api_suffix}: raw binary response must call {expected_call}")
            if f"{base}Response" in api_content or f"{base}ResponseAdapter" in api_content:
                bad.append(f"{api_suffix}: raw binary response must not reference a response entity or adapter")

            response_entity_suffixes = (
                f"/entity/{base}Response.kt",
                f"/entity/{base}Response.java",
                f"/entity/{dart_file(base + 'Response')}",
            )
            for file in files:
                path = str(file.get("path") or "").replace("\\", "/")
                if path.endswith(response_entity_suffixes):
                    bad.append(f"{path}: raw binary response must not generate a response entity")

        runtime_contents = [
            str(file.get("content") or "")
            for file in files
            if str(file.get("path") or "").replace("\\", "/").endswith(
                ("SdkApiClient.kt", "SdkApiClient.java", "sdk_api_client.dart")
            )
        ]
        for runtime_method in sorted(runtime_methods):
            if not any(runtime_method in content for content in runtime_contents):
                bad.append(f"Runtime missing SdkApiClient.{runtime_method} for raw binary response")
        if any("Raw binary runtime is not supported" in content for content in runtime_contents):
            bad.append("Runtime contains unsupported raw binary fallback")

        if bad:
            raise ApiSdkGeneratorError("raw binary validation failed:\n" + "\n".join(bad[:50]))

    @staticmethod
    def _validate_protocol_contract(api_doc: Dict[str, Any], data: Dict[str, Any]) -> None:
        summary = json.loads(app_protocol_generation_summary(api_doc))
        protocols = summary.get("protocols") or []
        expected = protocols[0] if len(protocols) == 1 else None
        expected_protocol_by_base = {
            api_class_name(api.get("originUri", "")): effective_api_protocol(api_doc, api,
                                                                             api_doc.get("protocol", "JSON"))
            for api in api_doc.get("apis", [])
            if isinstance(api, dict)
        }

        bad = []
        for f in data.get("files", []):
            path = f.get("path", "").replace("\\", "/")
            if path.endswith(".md"):
                continue
            content = f.get("content", "")

            if "ApiProtocol" in content and ("enum class ApiProtocol" in content or "enum ApiProtocol" in content):
                for protocol in protocols:
                    expected_token = _dart_protocol_token(protocol) if path.endswith(".dart") else protocol
                    if expected_token not in content:
                        bad.append(f"{path}: ApiProtocol missing current protocol {expected_token}")

                # Unused protocol values are checked more strictly by _validate_compile_time_protocol_pruning.
                if not path.endswith(".dart") and "PB" in content:
                    bad.append(f"{path}: ApiProtocol must use PROTOBUF, not PB")

            for base, protocol in expected_protocol_by_base.items():
                filename = path.split("/")[-1].lower()
                matches_definition_file = (
                        base
                        and (base.lower() in filename or to_snake(base) in filename)
                        and "definition" in filename
                )
                if matches_definition_file:
                    expected_ref = f"ApiProtocol.{_dart_protocol_token(protocol) if path.endswith('.dart') else protocol}"
                    if expected_ref not in content:
                        bad.append(f"{path}: ApiDefinition must use effective protocol {expected_ref}")

            # Runtime form encoder should be checked only in runtime/body-encoding files.
            # Business API files such as XxxApi.kt do not contain encoder implementation and
            # must not be validated here.
            filename = path.split("/")[-1].lower()
            is_runtime_encoder_file = (
                    filename in {
                "sdkapiclient.kt", "sdkapiclient.java", "sdk_api_client.dart",
                "requestbodyencoder.kt", "requestbodyencoder.java", "request_body_encoder.dart",
            }
                    or "requestbodyencoder" in filename
                    or "request_body_encoder" in filename
            )
            if is_runtime_encoder_file:
                content_lower = content.lower()
                if expected == "FLATTEN_FORM" and ("flatten" not in content_lower or "url" not in content_lower):
                    bad.append(f"{path}: FLATTEN_FORM requires flatten form-urlencoded encoder")
                if expected == "FORM_WITH_JSON" and ("json" not in content_lower or "url" not in content_lower):
                    bad.append(
                        f"{path}: FORM_WITH_JSON requires top-level form-urlencoded encoder with nested JSON values")

        if bad:
            raise ApiSdkGeneratorError("protocol validation failed:\n" + "\n".join(bad[:50]))

    @staticmethod
    def _validate_dart_runtime_contract(data: Dict[str, Any]) -> None:
        bad = []
        for f in data.get("files", []):
            path = f.get("path", "").replace("\\", "/")
            if path.endswith(".proto"):
                # This validator is about Dart runtime source files, but the generator invokes it for
                # all languages. Java/Kotlin correctly output proto files to src/main/proto.
                # Dart path normalization itself forces proto files to root proto/.
                continue
            if path.endswith(".md") or not path.endswith(".dart"):
                continue
            content = f.get("content", "")

            if path.endswith(".dart"):
                if "cAESAR" in content or "CryptoAlgorithm.cAESAR" in content:
                    bad.append(f"{path}: Dart CryptoAlgorithm value must be caesar, not cAESAR")
                if "mixed[key)" in content or "headers[key)" in content:
                    bad.append(f"{path}: Dart map access syntax error, expected [key]")
                if "IntegritySigner" in content and "integrity_signer.dart" not in content:
                    bad.append(f"{path}: missing import 'integrity_signer.dart'")
                if "static const int? caesarShift" in content:
                    bad.append(f"{path}: caesarShift is compile-time non-null; use int, not int?")
                if "\n) async {" in content:
                    bad.append(f"{path}: dangling Dart method fragment `) async {{` remains")
                if "class SdkApiClient" in content and "responseDataKey" in content:
                    if "Resp Function(Map<String, dynamic>) responseDecoder" in content:
                        bad.append(f"{path}: SdkApiClient.call responseDecoder must accept dynamic data")
                    if "return dataValue as Resp" in content:
                        bad.append(
                            f"{path}: SdkApiClient.call must not cast dataValue directly; delegate to responseDecoder(dynamic)")
                # Import statements must not appear after class/enum declarations.
                first_decl_positions = [
                    pos for pos in
                    [content.find("\nclass "), content.find("\nenum "), content.find("\nabstract class ")]
                    if pos >= 0
                ]
                first_import_after_decl = content.find("\nimport ",
                                                       min(first_decl_positions) if first_decl_positions else len(
                                                           content) + 1)
                if first_import_after_decl >= 0:
                    bad.append(f"{path}: Dart import appears after declaration")

            if "export 'src/" in content or 'export "src/' in content:
                bad.append(f"{path}: Dart barrel export must not use src/ prefix")
            if "import 'src/" in content or 'import "src/' in content:
                bad.append(f"{path}: Dart import must not use src/ prefix after path normalization")

            if "class ApiDefinition" in content:
                if "const ApiDefinition({" not in content and "ApiDefinition({" not in content:
                    bad.append(f"{path}: ApiDefinition constructor must use required named parameters")
                required_fields = [
                    "required this.obfuscatedUri",
                    "required this.protocol",
                    "required this.defaultHeaders",
                    "required this.responseCodeKey",
                    "required this.responseMsgKey",
                    "required this.responseDataKey",
                ]
                for field in required_fields:
                    if field not in content:
                        bad.append(f"{path}: ApiDefinition missing named constructor field: {field}")
                if "headerValueMixObfuscatedKeys" in content:
                    bad.append(f"{path}: ApiDefinition must not contain headerValueMixObfuscatedKeys")

            dart_crypto_processors = [
                "XorCryptoProcessor",
                "CaesarCryptoProcessor",
                "VigenereCryptoProcessor",
            ]
            for processor in dart_crypto_processors:
                if f"class {processor}" in content:
                    if "List<int>.filled(input.length, 0)" in content:
                        bad.append(
                            f"{path}: Dart {processor} must use Uint8List.fromList(input), not List<int>.filled(input.length, 0)")
                    if "Uint8List.fromList(input)" not in content:
                        bad.append(
                            f"{path}: Dart {processor} should create output buffer with Uint8List.fromList(input)")

            if path.endswith("sdk_api_client.dart") or "class SdkApiClient" in content:
                if "var requestBytes = convert.utf8.encode" in content:
                    bad.append(
                        f"{path}: Dart requestBytes must be explicitly typed as Uint8List and wrap utf8 bytes with Uint8List.fromList")
                if "var responseBytes = cryptoPipeline.decrypt" in content:
                    bad.append(f"{path}: Dart responseBytes must be explicitly typed as Uint8List")
                if "Uint8List" in content and "dart:typed_data" not in content:
                    bad.append(f"{path}: Dart Uint8List usage requires import 'dart:typed_data'")
                if "List<int> requestBytes" in content or "List<int> responseBytes" in content:
                    bad.append(f"{path}: Dart SDK client body variables must use Uint8List, not List<int>")

            if (
                    "class RequestBodyGzipProcessor" in content
                    or "class ResponseBodyGzipProcessor" in content
            ):
                if "Uint8List" not in content:
                    bad.append(f"{path}: Dart gzip processors must accept and return Uint8List")
                if re.search(r'''return\s+(?:GZipCodec\(\)\.)?(?:gzip\.)?(?:encode|decode)\(''', content):
                    bad.append(f"{path}: Dart gzip processors must wrap GZipCodec/gzip results with Uint8List.fromList")
                if "dart:typed_data" not in content:
                    bad.append(f"{path}: Dart gzip processors using Uint8List require import 'dart:typed_data'")

        if bad:
            raise ApiSdkGeneratorError("dart runtime validation failed:\n" + "\n".join(bad[:50]))

    @staticmethod
    def _validate_runtime_field_contract(data: Dict[str, Any]) -> None:
        common_forbidden_patterns = [
            "SdkDefaultHeaders.values",
            "SdkRequestEncryptionConfig.enabled",
            "SdkRequestEncryptionConfig.xorEnabled",
            "SdkRequestEncryptionConfig.caesarEnabled",
            "SdkRequestEncryptionConfig.vigenereEnabled",
            "SdkRequestEncryptionConfig.headerValueMixEnabled",
            "SdkRequestEncryptionConfig.integritySecret",
            "SdkRequestEncryptionConfig.XOR_ENABLED",
            "SdkRequestEncryptionConfig.CAESAR_ENABLED",
            "SdkRequestEncryptionConfig.VIGENERE_ENABLED",
            "SdkRequestEncryptionConfig.HEADER_VALUE_MIX_ENABLED",
            "SdkRequestEncryptionConfig.INTEGRITY_SECRET",
        ]

        kotlin_or_dart_forbidden = [
            "SdkDefaultHeaders.HEADERS",
            "SdkRequestEncryptionConfig.REQUEST_ENCRYPTION_ENABLED",
            "SdkRequestEncryptionConfig.XOR_KEY",
            "SdkRequestEncryptionConfig.CAESAR_SHIFT",
            "SdkRequestEncryptionConfig.VIGENERE_KEY",
            "SdkRequestEncryptionConfig.HEADER_VALUE_MIX_OBFUSCATED_KEYS",
            "SdkRequestEncryptionConfig.INTEGRITY_ENABLED",
            "SdkRequestEncryptionConfig.INTEGRITY_ALGORITHM",
            "SdkRequestEncryptionConfig.INTEGRITY_KEY",
            "SdkRequestEncryptionConfig.INTEGRITY_SIGN_HEADER",
            "SdkRequestEncryptionConfig.INTEGRITY_BEFORE_ENCRYPT",
        ]

        java_forbidden = [
            "SdkDefaultHeaders.headers",
            "SdkRequestEncryptionConfig.requestEncryptionEnabled",
            "SdkRequestEncryptionConfig.xorKey",
            "SdkRequestEncryptionConfig.caesarShift",
            "SdkRequestEncryptionConfig.vigenereKey",
            "SdkRequestEncryptionConfig.headerValueMixObfuscatedKeys",
            "SdkRequestEncryptionConfig.integrityEnabled",
            "SdkRequestEncryptionConfig.integrityAlgorithm",
            "SdkRequestEncryptionConfig.integrityKey",
            "SdkRequestEncryptionConfig.integritySignHeader",
            "SdkRequestEncryptionConfig.integrityBeforeEncrypt",
        ]

        bad = []
        for f in data.get("files", []):
            path = f.get("path", "").replace("\\", "/")
            if path.endswith(".md"):
                continue
            content = f.get("content", "")

            forbidden_patterns = list(common_forbidden_patterns)

            if path.endswith(".kt") or path.endswith(".dart"):
                forbidden_patterns.extend(kotlin_or_dart_forbidden)
            elif path.endswith(".java"):
                forbidden_patterns.extend(java_forbidden)

            # 但是配置类自身可以声明自己的字段，不按引用错误处理。
            is_config_file = path.endswith("SdkRequestEncryptionConfig.kt") or path.endswith(
                "SdkRequestEncryptionConfig.java") or path.endswith("sdk_request_encryption_config.dart")
            is_default_headers_file = path.endswith("SdkDefaultHeaders.kt") or path.endswith(
                "SdkDefaultHeaders.java") or path.endswith("sdk_default_headers.dart")

            for pattern in forbidden_patterns:
                if pattern in content:
                    if is_config_file and pattern.startswith("SdkRequestEncryptionConfig."):
                        continue
                    if is_default_headers_file and pattern.startswith("SdkDefaultHeaders."):
                        continue
                    bad.append(f"{path}: forbidden runtime config reference {pattern}")

        if bad:
            raise ApiSdkGeneratorError("runtime field contract validation failed:\n" + "\n".join(bad[:50]))

    @staticmethod
    def _extract_class_body(content: str, class_name: str) -> str:
        class_pos = content.find(class_name)
        if class_pos < 0:
            return ""
        brace_pos = content.find("{", class_pos)
        if brace_pos < 0:
            return content[class_pos:]

        depth = 0
        for i in range(brace_pos, len(content)):
            ch = content[i]
            if ch == "{":
                depth += 1
            elif ch == "}":
                depth -= 1
                if depth == 0:
                    return content[class_pos:i + 1]
        return content[class_pos:]

    def _validate_crypto_runtime_contract(self, data: Dict[str, Any]) -> None:
        bad = []
        for f in data.get("files", []):
            path = f.get("path", "").replace("\\", "/")
            content = f.get("content", "")
            if path.endswith(".md"):
                continue

            has_crypto_enum = (
                    "enum class CryptoAlgorithm" in content
                    or "enum CryptoAlgorithm" in content
                    or "public enum CryptoAlgorithm" in content
            )

            if has_crypto_enum:
                if path.endswith(".java"):
                    if not path.endswith("/CryptoAlgorithm.java") and not path.endswith("CryptoAlgorithm.java"):
                        bad.append(f"{path}: Java CryptoAlgorithm must be in its own public CryptoAlgorithm.java file")
                    if "public enum CryptoAlgorithm" not in content:
                        bad.append(f"{path}: Java CryptoAlgorithm must be declared as public enum")
                elif path.endswith(".kt") or path.endswith(".dart"):
                    if "SdkRequestEncryptionConfig" not in path and "sdk_request_encryption_config" not in path:
                        bad.append(
                            f"{path}: Kotlin/Dart CryptoAlgorithm enum must stay in generated SdkRequestEncryptionConfig file")

            # Caesar 的 shift 必须是 Int/int。只检查 CaesarCryptoProcessor 自身；
            # CryptoPipeline 从响应头读取 shift 字符串时允许 Integer.parseInt(responseHeaderValue)。
            if path.endswith(".kt"):
                for processor in ("XorCryptoProcessor", "CaesarCryptoProcessor", "VigenereCryptoProcessor"):
                    if f"object {processor}" in content:
                        bad.append(
                            f"{path}: Kotlin {processor} must be a class, not object, to match CryptoPipeline construction")
                if "object CryptoPipeline" in content:
                    bad.append(f"{path}: Kotlin CryptoPipeline must be a class with instance calls, not object")
                if "CryptoPipeline.encrypt(" in content or "CryptoPipeline.decrypt(" in content:
                    bad.append(
                        f"{path}: Kotlin CryptoPipeline is a class; call through an instance, not CryptoPipeline.*")
                if re.search(r'''cryptoPipeline\.decrypt\([^\n)]*,\s*(?:httpResponse|response)\s*\)''', content):
                    bad.append(
                        f"{path}: Kotlin CryptoPipeline.decrypt second argument must be response headers map, not HttpResponse object")
                if re.search(r'''fun\s+(?:encrypt|decrypt)\s*\(\s*input\s*:\s*ByteArray\s*,\s*key\s*:\s*ByteArray''',
                             content):
                    bad.append(f"{path}: Kotlin XOR/Vigenere key parameter must be String, not ByteArray")
            if path.endswith(".java"):
                if re.search(
                        r'''(?:cryptoPipeline|CryptoPipeline)\.decrypt\([^;\n)]*,\s*(?:httpResponse|response)\s*\)''',
                        content):
                    bad.append(
                        f"{path}: Java CryptoPipeline.decrypt second argument must be response headers map, not HttpResponse object")
                if re.search(
                        r'''new\s+CryptoPipeline\s*\(\s*new\s+(?:XorCryptoProcessor|CaesarCryptoProcessor|VigenereCryptoProcessor)''',
                        content):
                    bad.append(
                        f"{path}: Java CryptoPipeline has no processor-argument constructor; use new CryptoPipeline()")
                if path.endswith("CryptoPipeline.java") or "class CryptoPipeline" in content:
                    if "throw new SdkDecodeException" in content:
                        required_throws = [
                            "encrypt(byte[] input) throws SdkDecodeException",
                            "decrypt(byte[] input, Map<String, String> responseHeaders) throws SdkDecodeException",
                            "requireHeader(Map<String, String> headers, String name, String desc) throws SdkDecodeException",
                            "parseIntHeader(Map<String, String> headers, String name, String desc) throws SdkDecodeException",
                        ]
                        for marker in required_throws:
                            if marker not in content:
                                bad.append(
                                    f"{path}: Java checked SdkDecodeException requires throws declaration: {marker}")
            if path.endswith(".dart"):
                if re.search(r'''cryptoPipeline\.decrypt\([^\n)]*,\s*(?:httpResponse|response)\s*\)''', content):
                    bad.append(
                        f"{path}: Dart CryptoPipeline.decrypt second argument must be response headers map, not HttpResponse object")

            if "CaesarCryptoProcessor" in content:
                caesar_body = self._extract_class_body(content, "CaesarCryptoProcessor")
                suspicious = [
                    "keyOrShift: String",
                    "String keyOrShift",
                    "Object keyOrShift",
                    "Object key",
                    "parseShift(",
                    "value.toIntOrNull()",
                    "Integer.parseInt(keyOrShift)",
                    "Integer.parseInt(",
                    ".toString())",
                    "String.valueOf(keyOrShift)",
                ]
                for pattern in suspicious:
                    if pattern in caesar_body:
                        bad.append(
                            f"{path}: CaesarCryptoProcessor must use Int/int shift directly, forbidden pattern: {pattern}")

        if bad:
            raise ApiSdkGeneratorError("crypto runtime validation failed:\n" + "\n".join(bad[:50]))

    @staticmethod
    def _validate_header_map_type_contract(data):
        bad = []
        for f in data.get("files", []):
            path = f.get("path", "")
            content = f.get("content", "")
            if path.endswith(".md"):
                continue
            if path.endswith(".kt") or path.endswith(".java"):
                if "CryptoPipeline" in content or path.endswith("SdkApiClient.kt") or path.endswith(
                        "SdkApiClient.java"):
                    if "Map<String, List<String>>" in content:
                        bad.append(f"{path}: JVM headers must use Map<String, String>, not Map<String, List<String>>")
            if "PredefinedKeyJsonFlattener" in content:
                bad.append(
                    f"{path}: PredefinedKeyJsonFlattener must not be generated; flattening is deterministic in RequestAdapter")
            if "predefinedKeySchemaByUri" in content or "PREDEFINED_KEY_SCHEMA_BY_URI_JSON" in content:
                bad.append(f"{path}: predefined key schema runtime config must not be generated")
            if path.endswith("crypto_pipeline.dart") and "Map<String, List<String>>" in content:
                bad.append(f"{path}: Dart response headers must use Map<String, String>")
        if bad:
            raise ApiSdkGeneratorError("header map type validation failed:\n" + "\n".join(bad[:50]))

    @staticmethod
    def _validate_response_decrypt_key_source_contract(data: Dict[str, Any]) -> None:
        suspicious_patterns = [
            "decryptResponse(responseBody, SdkRequestEncryptionConfig.XOR_KEY",
            "decryptResponse(responseBody, SdkRequestEncryptionConfig.xorKey",
            "decrypt(responseBody, SdkRequestEncryptionConfig.XOR_KEY",
            "decrypt(responseBody, SdkRequestEncryptionConfig.xorKey",
            "decryptResponse(bodyBytes, SdkRequestEncryptionConfig.XOR_KEY",
            "decryptResponse(bodyBytes, SdkRequestEncryptionConfig.xorKey",
        ]
        for f in data.get("files", []):
            path = f.get("path", "")
            if path.endswith(".md"):
                continue
            content = f.get("content", "")
            for pattern in suspicious_patterns:
                if pattern in content:
                    raise ApiSdkGeneratorError(
                        f"Response decrypt key contract failed in {path}: {pattern}. "
                        "Response decrypt keys must be read from response headers, not request static constants."
                    )

    @staticmethod
    def _validate_generated_config_contract(data: Dict[str, Any]) -> None:
        """
        SdkRequestEncryptionConfig / SdkDefaultHeaders 由 Python 确定性生成。
        AI Runtime 只能引用，不能重复生成同名类或生成错误占位符。
        """
        config_files = []
        bad = []

        forbidden_todos = [
            "<TODO_HEADER_MIX_SRC_CHARS>",
            "<TODO_HEADER_MIX_MAP_CHARS>",
            "<TODO_INTEGRITY_SIGN_HEADER>",
            "<TODO_INTEGRITY_ALGORITHM>",
        ]

        for f in data.get("files", []):
            raw_path = f.get("path", "").replace("\\", "/")
            path = raw_path
            if path.startswith("lib/") and "/generated/" in path and not path.startswith("lib/generated/"):
                path = "lib/generated/" + path.split("/generated/", 1)[1]
            filename = path.split("/")[-1]
            if filename in {"sdk_request_encryption_config.dart", "sdk_request_customization_config.dart",
                            "sdk_default_headers.dart", "api_registry.dart"}:
                path = "lib/generated/" + filename
            content = f.get("content", "")

            if path.endswith(".md"):
                continue

            if "class SdkGlobalHeaders" in content or "object SdkGlobalHeaders" in content:
                bad.append(f"{path}: SdkGlobalHeaders is forbidden; use generated SdkDefaultHeaders only")

            if (
                    "class SdkRequestEncryptionConfig" in content
                    or "object SdkRequestEncryptionConfig" in content
                    or "public final class SdkRequestEncryptionConfig" in content
            ):
                config_files.append(path)

            for todo in forbidden_todos:
                if todo in content:
                    bad.append(f"{path}: forbidden placeholder {todo}; value must come from api_doc")

        config_files = sorted(set(config_files))
        if len(config_files) > 1:
            bad.append(
                "duplicate SdkRequestEncryptionConfig files: "
                + ", ".join(config_files)
                + ". Only the Python-generated generated/SdkRequestEncryptionConfig file is allowed."
            )

        # 确保唯一配置文件位于 generated 目录。
        for path in config_files:
            if "/generated/" not in path and "lib/generated/" not in path:
                bad.append(f"{path}: SdkRequestEncryptionConfig must be generated under generated package/directory")

        if bad:
            raise ApiSdkGeneratorError("generated config validation failed:\n" + "\n".join(bad[:50]))

    @staticmethod
    def _validate_kotlin_entity_contract(data: Dict[str, Any], config: SdkGenerateConfig) -> None:
        if config.language != "kotlin":
            return
        bad = []
        for f in data.get("files", []):
            path = f.get("path", "").replace("\\", "/")
            if not path.endswith(".kt") or "/generated/entity/" not in path:
                continue
            content = f.get("content", "")
            if "data class " in content:
                bad.append(f"{path}: Kotlin entity must be normal immutable final class, not data class")
            if "open class " in content:
                bad.append(f"{path}: Kotlin entity must not be inheritable")
            # Entity fields should be immutable constructor vals.
            if "var " in content:
                bad.append(f"{path}: Kotlin entity must be immutable; use val, not var")
        for f in data.get("files", []):
            path = f.get("path", "").replace("\\", "/")
            if not path.endswith(".kt"):
                continue
            content = f.get("content", "")
            if "const val caesarShift: Int?" in content:
                bad.append(f"{path}: caesarShift is compile-time non-null; use Int, not Int?")
        if bad:
            raise ApiSdkGeneratorError("kotlin entity validation failed:\n" + "\n".join(bad[:50]))

    @staticmethod
    def _validate_kotlin_runtime_no_data_classes(data: Dict[str, Any], config: SdkGenerateConfig) -> None:
        if config.language != "kotlin":
            return
        bad = []
        runtime_class_names = ("ApiDefinition", "HttpRequest", "HttpResponse", "BaseResponse")
        for f in data.get("files", []):
            path = f.get("path", "").replace("\\", "/")
            if not path.endswith(".kt"):
                continue
            content = f.get("content", "")
            for class_name in runtime_class_names:
                if re.search(rf'''\bdata\s+class\s+{class_name}\b''', content):
                    bad.append(f"{path}: Kotlin runtime {class_name} must be immutable normal class, not data class")
                class_match = re.search(
                    rf'''\bclass\s+{class_name}\b\s*(?:<[^>]+>)?\s*\((?P<params>[\s\S]*?)\)\s*(?:\{{|$)''',
                    content,
                )
                if class_match and re.search(r'''\bvar\s+''', class_match.group("params")):
                    bad.append(f"{path}: Kotlin runtime {class_name} must be immutable; use val constructor properties")
        if bad:
            raise ApiSdkGeneratorError("kotlin runtime class validation failed:\n" + "\n".join(bad[:50]))

    @staticmethod
    def _validate_kotlin_crypto_processor_locals(data: Dict[str, Any], config: SdkGenerateConfig) -> None:
        if config.language != "kotlin":
            return
        processor_names = {
            "XorCryptoProcessor.kt",
            "CaesarCryptoProcessor.kt",
            "VigenereCryptoProcessor.kt",
        }
        function_pattern = re.compile(
            r'''fun\s+(?P<name>\w+)\s*\([^)]*\)\s*:\s*ByteArray\s*\{'''
        )
        bad = []
        for file in data.get("files", []):
            path = str(file.get("path") or "").replace("\\", "/")
            if path.rsplit("/", 1)[-1] not in processor_names:
                continue
            content = str(file.get("content") or "")
            for match in function_pattern.finditer(content):
                brace_start = content.find("{", match.start(), match.end())
                depth = 0
                index = brace_start
                while index < len(content):
                    if content[index] == "{":
                        depth += 1
                    elif content[index] == "}":
                        depth -= 1
                        if depth == 0:
                            break
                    index += 1
                body = content[brace_start + 1:index]
                local_names = re.findall(r'''(?m)^[ \t]*(?:val|var)\s+(\w+)\s*=''', body)
                duplicates = sorted({name for name in local_names if local_names.count(name) > 1})
                for name in duplicates:
                    bad.append(f"{path}: {match.group('name')} declares local variable {name} more than once")
        if bad:
            raise ApiSdkGeneratorError("kotlin crypto processor validation failed:\n" + "\n".join(bad[:50]))

    @staticmethod
    def _validate_compile_time_protocol_pruning(api_doc, data):
        summary = json.loads(app_protocol_generation_summary(api_doc))
        protocols = summary.get("protocols") or []
        active_protocols = set(protocols)
        single_protocol = protocols[0] if len(protocols) == 1 else None
        all_protocols = {"JSON", "FLATTEN_FORM", "FORM_WITH_JSON", "PROTOBUF", "MULTIPART"}
        unused_protocols = sorted(all_protocols - active_protocols)

        bad = []
        for f in data.get("files", []):
            path = f.get("path", "").replace("\\", "/")
            if path.endswith(".md") or path.endswith(".proto"):
                continue
            content = f.get("content", "")
            lower_path = path.lower()

            is_runtime_or_protocol_file = any(name in lower_path for name in [
                "sdk_api_client", "api_protocol", "requestbodyencoder", "request_body_encoder",
                "http_transport", "json_codec"
            ])

            if is_runtime_or_protocol_file:
                # ApiProtocol enum/class should not contain unused protocol names.
                if "ApiProtocol" in content:
                    for p in unused_protocols:
                        dart_token = _dart_protocol_token(p)
                        enum_values = re.findall(r"^\s*([A-Za-z][A-Za-z0-9_]*)\s*,", content, flags=re.MULTILINE)
                        protocol_refs = [
                            f"ApiProtocol.{p}",
                            f"ApiProtocol.{dart_token}",
                            f"case ApiProtocol.{p}",
                            f"case ApiProtocol.{dart_token}",
                        ]
                        enum_has_unused = False
                        if "enum class ApiProtocol" in content and p in enum_values:
                            enum_has_unused = True
                        if "enum ApiProtocol" in content and dart_token in enum_values:
                            enum_has_unused = True
                        if enum_has_unused or any(ref in content for ref in protocol_refs):
                            bad.append(f"{path}: unused protocol {p} remains in ApiProtocol/runtime")

                if "PROTOBUF" not in active_protocols:
                    if "callProtobuf" in content or "callProto" in content:
                        bad.append(
                            f"{path}: current protocols are {','.join(protocols)}; callProtobuf must not be generated")
                    if "Use callProtobuf for PROTOBUF api" in content:
                        bad.append(
                            f"{path}: current protocols are {','.join(protocols)}; protobuf error branch must not be generated")
                elif active_protocols == {"PROTOBUF"}:
                    # PROTOBUF should not keep Map request call or JSON/form encoders.
                    if "Map<String, Any?>" in content and "responseDecoder" in content:
                        bad.append(f"{path}: current protocol is PROTOBUF; Map request call must not be generated")
                    if "encodeFlattenForm" in content or "encodeFormWithJson" in content:
                        bad.append(f"{path}: current protocol is PROTOBUF; form encoders must not be generated")

                if single_protocol:
                    # No multi-protocol encoder branching when the effective protocol set has one value.
                    branch_patterns = [
                        "when (protocol)",
                        "switch (protocol)",
                        "case ApiProtocol.",
                        "if (protocol ==",
                        "if protocol ==",
                        "switch (api.protocol)",
                        "when (api.protocol)",
                    ]
                    for pattern in branch_patterns:
                        if pattern in content:
                            bad.append(
                                f"{path}: protocol is compile-time constant; remove runtime protocol branch: {pattern}")

                # Unused protocol-specific encoders should not exist in SdkApiClient.
                if "FLATTEN_FORM" not in active_protocols and "encodeFlattenForm" in content:
                    bad.append(f"{path}: unused FLATTEN_FORM encoder remains")
                if "FORM_WITH_JSON" not in active_protocols and "encodeFormWithJson" in content:
                    bad.append(f"{path}: unused FORM_WITH_JSON encoder remains")
                if "JSON" not in active_protocols and (
                        "jsonCodec.toJson(requestMap)" in content
                        or "jsonEncode(requestMap)" in content
                        or "json.encode(requestMap)" in content
                ):
                    bad.append(f"{path}: unused JSON request encoder remains")

        if bad:
            raise ApiSdkGeneratorError("compile-time protocol pruning validation failed:\n" + "\n".join(bad[:80]))

    @staticmethod
    def _validate_compile_time_security_pruning(api_doc: Dict[str, Any], data: Dict[str, Any]) -> None:
        encryption = request_encryption(api_doc)
        algorithms = set(crypto_algorithms(encryption))
        has_integrity = isinstance(encryption.get("dataIntegrity"), dict) if isinstance(encryption, dict) else False
        has_mix = isinstance(encryption.get("headerValueMix"), dict) if isinstance(encryption, dict) else False

        forbidden = []
        if "xor" not in algorithms:
            forbidden.extend(["<TODO_XOR_KEY>", "TODO_XOR_KEY"])
        if "caesar" not in algorithms:
            forbidden.extend(["<TODO_CAESAR_SHIFT>", "TODO_CAESAR_SHIFT"])
        if "vigenere" not in algorithms:
            forbidden.extend(["<TODO_VIGENERE_KEY>", "TODO_VIGENERE_KEY"])
        if not has_integrity:
            forbidden.extend([
                "<TODO_INTEGRITY_SIGN_HEADER>",
                "<TODO_INTEGRITY_ALGORITHM>",
                "TODO_INTEGRITY_SIGN_HEADER",
                "TODO_INTEGRITY_ALGORITHM",
            ])
        if not has_mix:
            forbidden.extend([
                "<TODO_HEADER_MIX_SRC_CHARS>",
                "<TODO_HEADER_MIX_MAP_CHARS>",
                "TODO_HEADER_MIX_SRC_CHARS",
                "TODO_HEADER_MIX_MAP_CHARS",
            ])

        algorithm_artifacts = {
            "xor": [
                "XorCryptoProcessor", "XOR", ".xor", "xorKey", "XOR_KEY", "xorKeyHeader", "XOR_KEY_HEADER",
            ],
            "caesar": [
                "CaesarCryptoProcessor", "CAESAR", ".caesar", "caesarShift", "CAESAR_SHIFT",
                "caesarShiftHeader", "CAESAR_SHIFT_HEADER", "parseShift",
            ],
            "vigenere": [
                "VigenereCryptoProcessor", "VIGENERE", ".vigenere", "vigenereKey", "VIGENERE_KEY",
                "vigenereKeyHeader", "VIGENERE_KEY_HEADER",
            ],
        }

        integrity = encryption.get("dataIntegrity") if isinstance(encryption, dict) else None
        integrity_algorithm = ""
        if isinstance(integrity, dict):
            integrity_algorithm = str(integrity.get("algorithm") or "").replace("-", "").upper()

        bad = []
        for f in data.get("files", []):
            path = f.get("path", "")
            if path.endswith(".md") or path.endswith(".proto"):
                continue
            content = f.get("content", "")

            # Existing placeholder/config checks.
            for item in forbidden:
                if item and item in content:
                    bad.append(f"{path}: forbidden unrelated security placeholder/config {item}")

            # Check security runtime/config files more strictly. Avoid false positives in generated
            # protobuf obfuscated names by targeting known runtime/config/api-client files.
            lower_path = path.lower()
            is_runtime_security_file = any(
                name in lower_path
                for name in [
                    "crypto", "integrity", "header_value_mixer", "sdk_api_client",
                    "sdk_request_encryption_config", "sdkdefaultheaders", "sdk_default_headers",
                ]
            )

            if is_runtime_security_file:
                for alg, artifacts in algorithm_artifacts.items():
                    if alg not in algorithms:
                        for artifact in artifacts:
                            if artifact in content:
                                bad.append(f"{path}: algorithm {alg} is absent but artifact remains: {artifact}")

                if has_mix:
                    is_config_file = (
                            path.endswith("sdk_request_encryption_config.dart")
                            or path.endswith("SdkRequestEncryptionConfig.kt")
                            or path.endswith("SdkRequestEncryptionConfig.java")
                    )
                    if not is_config_file:
                        hardcoded_patterns = [
                            r'''srcChars\s*[:=]\s*['"][^'"]{8,}['"]''',
                            r'''mapChars\s*[:=]\s*['"][^'"]{8,}['"]''',
                            r'''private\s+const\s+val\s+srcChars\s*[:=]''',
                            r'''private\s+const\s+val\s+mapChars\s*[:=]''',
                            r'''SRC_CHARS\s*=\s*"[^"]{8,}"''',
                            r'''MAP_CHARS\s*=\s*"[^"]{8,}"''',
                        ]
                        for pattern in hardcoded_patterns:
                            if re.search(pattern, content):
                                bad.append(
                                    f"{path}: headerValueMix src/map chars must reference SdkRequestEncryptionConfig, not hardcoded literal")
                        # HeaderValueMixer itself is a pure utility and may accept srcChars/mapChars
                        # as parameters. Only callers such as SdkApiClient / SDK entry must reference
                        # SdkRequestEncryptionConfig when constructing or invoking it.
                        is_mixer_utility = (
                                path.endswith("header_value_mixer.dart")
                                or path.endswith("HeaderValueMixer.kt")
                                or path.endswith("HeaderValueMixer.java")
                        )
                        is_header_mix_caller = (
                                not is_mixer_utility
                                and (
                                        "HeaderValueMixer(" in content or "headerValueMixer:" in content or "HeaderValueMixer()" in content)
                        )
                        if is_header_mix_caller and "SdkRequestEncryptionConfig" not in content:
                            bad.append(
                                f"{path}: headerValueMix caller must reference SdkRequestEncryptionConfig fields")

                if not has_mix:
                    mix_artifacts = [
                        "HeaderValueMixer", "applyHeaderValueMix",
                        "HEADER_VALUE_MIX", "headerValueMixer", "mixChars",
                        "headerValueMixSrcChars", "headerValueMixMapChars",
                        "HEADER_VALUE_MIX_SRC_CHARS", "HEADER_VALUE_MIX_MAP_CHARS",
                    ]
                    for artifact in mix_artifacts:
                        if artifact in content:
                            bad.append(f"{path}: headerValueMix absent but artifact remains: {artifact}")

                    if "headerValueMix" in content:
                        allowed_empty = (
                                "headerValueMixObfuscatedKeys" in content
                                and "HeaderValueMixer" not in content
                                and "headerValueMixer" not in content
                                and "headerValueMixSrcChars" not in content
                                and "headerValueMixMapChars" not in content
                        )
                        if not allowed_empty:
                            bad.append(f"{path}: headerValueMix absent but artifact remains: headerValueMix")

                if not has_integrity:
                    integrity_artifacts = [
                        "IntegritySigner", "applyIntegrity", "integrityAlgorithm",
                        "integritySignHeader", "integrityBeforeEncrypt", "INTEGRITY_ALGORITHM",
                        "INTEGRITY_SIGN_HEADER", "INTEGRITY_BEFORE_ENCRYPT",
                    ]
                    for artifact in integrity_artifacts:
                        if artifact in content:
                            bad.append(f"{path}: dataIntegrity absent but artifact remains: {artifact}")
                if has_integrity:
                    before_encrypt = bool(integrity.get("beforeEncrypt")) if isinstance(integrity, dict) else False
                    is_runtime_client = "sdk_api_client" in lower_path or "sdkapiclient" in lower_path
                    if is_runtime_client:
                        if before_encrypt:
                            if "applyIntegrityAfterEncrypt" in content:
                                bad.append(f"{path}: integrity beforeEncrypt=true; remove applyIntegrityAfterEncrypt")
                            if "!SdkRequestEncryptionConfig.integrityBeforeEncrypt" in content or "!SdkRequestEncryptionConfig.INTEGRITY_BEFORE_ENCRYPT" in content:
                                bad.append(f"{path}: integrity beforeEncrypt=true; remove after-encrypt branch")
                        else:
                            if "applyIntegrityBeforeEncrypt" in content:
                                bad.append(f"{path}: integrity beforeEncrypt=false; remove applyIntegrityBeforeEncrypt")
                            if "if (SdkRequestEncryptionConfig.integrityBeforeEncrypt" in content or "if (SdkRequestEncryptionConfig.INTEGRITY_BEFORE_ENCRYPT" in content:
                                bad.append(f"{path}: integrity beforeEncrypt=false; remove before-encrypt branch")
                        generic_integrity_checks = [
                            "if (SdkRequestEncryptionConfig.integrityEnabled",
                            "if (SdkRequestEncryptionConfig.INTEGRITY_ENABLED",
                            "if (integrityEnabled",
                            "if (SdkRequestEncryptionConfig.integrityBeforeEncrypt",
                            "if (SdkRequestEncryptionConfig.INTEGRITY_BEFORE_ENCRYPT",
                        ]
                        for pattern in generic_integrity_checks:
                            if pattern in content:
                                bad.append(
                                    f"{path}: dataIntegrity is compile-time constant; remove runtime branch: {pattern}")
                    if "integrity" in lower_path or "signer" in lower_path:
                        forbidden_hex_outputs = [
                            "toHex(", "to_hex(", "bytesToHex", "hexEncode", "String.format(Locale", '"%02x"', "'%02x'",
                        ]
                        for artifact in forbidden_hex_outputs:
                            if artifact in content:
                                bad.append(f"{path}: IntegritySigner must output Base64, not Hex: {artifact}")
                        if path.endswith((".kt", ".java")) and "android.util.Base64" not in content:
                            bad.append(f"{path}: IntegritySigner must import/use android.util.Base64")
                        if path.endswith((".kt", ".java")) and "Base64.NO_WRAP" not in content:
                            bad.append(f"{path}: IntegritySigner Base64 output must use Base64.NO_WRAP")
                        if path.endswith(".dart") and "base64Encode" not in content:
                            bad.append(f"{path}: IntegritySigner must output base64Encode(...) result")

                else:
                    # For fixed integrity algorithm, reject generic multi-algorithm dispatch in
                    # explicitly integrity-related files. SdkApiClient may reference applyIntegrity
                    # but should not contain a multi-algorithm signer.
                    if "integrity" in lower_path or "signer" in lower_path:
                        if ("when (algorithm" in content or "switch (algorithm" in content
                                or "algorithm.uppercase" in content or "algorithm.toUpperCase" in content
                                or "algorithm.trim" in content):
                            bad.append(f"{path}: fixed integrity algorithm must not generate generic algorithm switch")
                        if integrity_algorithm == "MD5":
                            md5_forbidden = [
                                "HmacSHA1", "HmacSHA256", "SHA-1", "SHA1", "SHA-256", "SHA256",
                                "secret", "hmac(", "Mac.getInstance",
                            ]
                            for artifact in md5_forbidden:
                                if artifact in content:
                                    bad.append(
                                        f"{path}: MD5 integrity must not include unused branch/artifact: {artifact}")

                # CryptoPipeline must use the deterministic config field name and avoid
                # invented cryptoAlgorithms.
                if "cryptoAlgorithms" in content or "CRYPTO_ALGORITHMS" in content or "crypto_algorithms" in content:
                    bad.append(f"{path}: use SdkRequestEncryptionConfig.cryptoCombination, not cryptoAlgorithms")

                if len(algorithms) == 1 and ("cryptopipeline" in lower_path or "crypto_pipeline" in lower_path):
                    # In single-algorithm APPs, a generic dispatch loop is unnecessary and often
                    # keeps stale branches. Flag obvious generic dispatch patterns.
                    generic_dispatch_patterns = [
                        "for (algorithm in SdkRequestEncryptionConfig.cryptoCombination",
                        "for (CryptoAlgorithm algorithm : SdkRequestEncryptionConfig.CRYPTO_COMBINATION",
                        "for (final algorithm in SdkRequestEncryptionConfig.cryptoCombination",
                        "when (algorithm)",
                        "switch (algorithm)",
                        "case CryptoAlgorithm.",
                    ]
                    for pattern in generic_dispatch_patterns:
                        if pattern in content:
                            bad.append(
                                f"{path}: single crypto algorithm must be directly expanded, not generic algorithm dispatch: {pattern}")

                # requestEncryption runtime branch pruning.
                if bool(encryption):
                    branch_patterns = [
                        "if (SdkRequestEncryptionConfig.requestEncryptionEnabled",
                        "if (SdkRequestEncryptionConfig.REQUEST_ENCRYPTION_ENABLED",
                        "if (SdkRequestEncryptionConfig.requestEncryptionEnabled)",
                        "if (encryptionEnabled)",
                        "if requestEncryptionEnabled",
                    ]
                    for pattern in branch_patterns:
                        if pattern in content:
                            bad.append(
                                f"{path}: requestEncryption is compile-time true; remove runtime branch: {pattern}")
                else:
                    no_encryption_artifacts = [
                        "requestEncryptionEnabled", "REQUEST_ENCRYPTION_ENABLED",
                        "CryptoPipeline", "CryptoProcessor",
                    ]
                    for artifact in no_encryption_artifacts:
                        if artifact in content:
                            bad.append(f"{path}: requestEncryption absent but artifact remains: {artifact}")
                    if re.search(r'''(?i)headers(?:\.put\(|\[)[^\n]*content-type[^\n]*application/octet-stream''', content):
                        bad.append(f"{path}: plaintext request must use its protocol content type")

        if bad:
            raise ApiSdkGeneratorError("compile-time security pruning validation failed:\n" + "\n".join(bad[:80]))

    @staticmethod
    def _validate_api_definition_no_header_mix_contract(data):
        bad = []
        for f in data.get("files", []):
            path = f.get("path", "")
            if path.endswith(".md"):
                continue
            content = f.get("content", "")
            is_api_definition_file = (
                    path.endswith("api_definition.dart")
                    or path.endswith("ApiDefinition.kt")
                    or path.endswith("ApiDefinition.java")
            )
            is_business_definition = path.endswith("Definition.kt") or path.endswith(
                "Definition.java") or path.endswith("_definition.dart")
            if is_api_definition_file:
                if "headerValueMixObfuscatedKeys" in content or "HEADER_VALUE_MIX_OBFUSCATED_KEYS" in content:
                    bad.append(
                        f"{path}: ApiDefinition must not contain headerValueMixObfuscatedKeys field/constructor parameter")
            if is_business_definition:
                if "headerValueMixObfuscatedKeys:" in content or "headerValueMixObfuscatedKeys =" in content or "HEADER_VALUE_MIX_OBFUSCATED_KEYS" in content:
                    bad.append(f"{path}: Definition must not pass headerValueMixObfuscatedKeys to ApiDefinition")
        if bad:
            raise ApiSdkGeneratorError("ApiDefinition headerValueMix validation failed:\n" + "\n".join(bad[:50]))

    @staticmethod
    def _validate_no_constructor_config_contract(data: Dict[str, Any]) -> None:
        suspicious_patterns = [
            "create(SdkRequestEncryptionConfig",
            "create(SdkRequestEncryptionConfig ",
            "new SdkRequestEncryptionConfig(",
            "SdkRequestEncryptionConfig config",
            "SdkRequestEncryptionConfig encryptionConfig",
        ]
        for f in data.get("files", []):
            path = f.get("path", "")
            if path.endswith(".md"):
                continue
            content = f.get("content", "")
            for pattern in suspicious_patterns:
                if pattern in content:
                    raise ApiSdkGeneratorError(
                        f"Runtime config contract failed in {path}: {pattern}. "
                        "SdkRequestEncryptionConfig must be static/global and must not be passed by SDK user."
                    )

    @staticmethod
    def _validate_request_customization_contract(
            api_doc: Dict[str, Any],
            data: Dict[str, Any],
            config: SdkGenerateConfig,
    ) -> None:
        obfuscated_customization_header = obfuscated_header_name(api_doc, CUSTOMIZATION_REAL_HEADER_NAME)
        customization_present = False
        has_config = False
        for f in data.get("files", []):
            path = f.get("path", "")
            content = f.get("content", "")
            if path.endswith(("SdkRequestCustomizationConfig.kt", "SdkRequestCustomizationConfig.java",
                              "sdk_request_customization_config.dart")):
                has_config = True
            elif (
                    "SdkRequestCustomizationConfig" in content
                    or "sdk_request_customization_config" in content
                    or "RequestCustomizationProcessor" in content
            ):
                customization_present = True
            if path.endswith(("SdkDefaultHeaders.kt", "SdkDefaultHeaders.java", "sdk_default_headers.dart")):
                if CUSTOMIZATION_REAL_HEADER_NAME in content or obfuscated_customization_header in content:
                    raise ApiSdkGeneratorError(
                        f"Request customization validation failed in {path}: "
                        "pxgw_customization_extra_headers must be per-API only, not global default headers"
                    )
                obfuscated_before_content_type_header = obfuscated_header_name(
                    api_doc,
                    BEFORE_CRYPTO_CONTENT_TYPE_REAL_HEADER_NAME,
                )
                if (
                        BEFORE_CRYPTO_CONTENT_TYPE_REAL_HEADER_NAME in content
                        or obfuscated_before_content_type_header in content
                ):
                    raise ApiSdkGeneratorError(
                        f"Request customization validation failed in {path}: "
                        "pxgw_before_crypto_content_type must be set per-API from ApiProtocol, not global default headers"
                    )
        if not has_config:
            raise ApiSdkGeneratorError("Request customization validation failed: missing SdkRequestCustomizationConfig")
        cfg = build_request_customization_config(api_doc, config)
        if (
                cfg.get("requestGzipUris")
                or cfg.get("responseGzipUris")
                or cfg.get("requestPredefinedKeyUris")
        ) and not customization_present:
            raise ApiSdkGeneratorError(
                "Request customization validation failed: runtime must reference SdkRequestCustomizationConfig "
                "when request gzip, response gzip, or predefined-key flattening is configured"
            )

    @staticmethod
    def _validate_customization_flow_contract(data: Dict[str, Any]) -> None:
        def method_bodies(content: str) -> List[str]:
            bodies: List[str] = []
            method_name_pattern = re.compile(
                r'''\b(?:call|callMultipart|execute|finalizeRequestBody|prepareRequestBody|buildRequestBody)\b'''
            )
            for match in method_name_pattern.finditer(content):
                brace = content.find("{", match.end())
                semicolon = content.find(";", match.end())
                if brace < 0 or (semicolon >= 0 and semicolon < brace):
                    continue
                if brace - match.end() > 500:
                    continue
                start = brace
                depth = 0
                for index in range(start, len(content)):
                    char = content[index]
                    if char == "{":
                        depth += 1
                    elif char == "}":
                        depth -= 1
                        if depth == 0:
                            bodies.append(content[start:index + 1])
                            break
            return bodies or [content]

        def has_gzip_before_encrypt_in_same_body(content: str) -> bool:
            for body in method_bodies(content):
                encrypt_match = re.search(r'''\bcryptoPipeline\.encrypt\(''', body)
                if not encrypt_match:
                    continue
                prefix = body[:encrypt_match.start()]
                if re.search(r'''\brequest(?:Body|Bytes)\s*=\s*requestCustomizationProcessor\.processRequestBody\(api,\s*request(?:Body|Bytes)\)''', prefix):
                    return True
                if re.search(r'''\brequest(?:Body|Bytes)\s*=\s*requestBodyGzipProcessor\.gzip\(request(?:Body|Bytes)\)''', prefix):
                    return True
                if re.search(r'''\b(?:body|requestBody|requestBytes)\s*=\s*customizationProcessor\.gzipRequestBody\((?:body|requestBody|requestBytes)\)''', prefix):
                    return True
            return False

        bad = []
        for f in data.get("files", []):
            path = f.get("path", "")
            content = f.get("content", "")
            if path.endswith(".md"):
                continue

            if path.endswith("SdkRequestCustomizationConfig.java"):
                if "PREDEFINED_KEY_SCHEMA_BY_URI_JSON" in content:
                    bad.append(
                        f"{path}: predefined key schema must not be emitted into runtime config; flatten code is deterministic")
                for forbidden in ("originalKey", "originalPath", "keyDesc"):
                    if forbidden in content:
                        bad.append(f"{path}: Java predefined-key runtime schema must not expose {forbidden}")

            if path.endswith("OkHttpTransport.java") or "class OkHttpTransport" in content:
                if "client.newCall(builder.post(requestBody)).execute()" in content:
                    bad.append(f"{path}: OkHttp builder.post(requestBody) must call build() before newCall")

            forbidden_customization_tokens = [
                CUSTOMIZATION_REAL_HEADER_NAME,
                "contentEncoding=gzip",
                "acceptEncoding=gzip",
                "requestPredefinedKeyJsonSchema",
                "util_submit_info_v1",
                "predefinedKeySchemaNameByUri",
                "PREDEFINED_KEY_SCHEMA_NAME_BY_URI",
            ]
            for token in forbidden_customization_tokens:
                if token in content:
                    bad.append(f"{path}: generated code must not contain real customization header token: {token}")

            forbidden_encoders = [
                "URLEncoder.encode(parts.joinToString",
                "URLEncoder.encode(parts.join(",
                "Uri.encodeComponent(parts.join",
                "encodeURIComponent(parts.join",
            ]
            for pattern in forbidden_encoders:
                if pattern in content:
                    bad.append(
                        f"{path}: customization header value is pre-mixed by Python; runtime must not URL encode it")

            if "responseBodyGzipProcessor" in content and "cryptoPipeline.decrypt" in content:
                decrypt_before_ungzip_patterns = [
                    r'''(?:var|val|byte\[\]|Uint8List)\s+responseBytes\s*(?::\s*ByteArray)?\s*=\s*cryptoPipeline\.decrypt\([^\n;]+\)\s*;?\s*\n\s*if\s*\([^\n]*(?:UngzipResponse|responseGzip|shouldUngzipResponse)''',
                    r'''responseBytes\s*=\s*cryptoPipeline\.decrypt\([^\n]+\)\s*\n\s*if\s*\([^\n]*UngzipResponse''',
                    r'''responseBytes\s*=\s*cryptoPipeline\.decrypt\([^\n]+\)\s*;\s*\n\s*if\s*\([^\n]*responseGzip''',
                ]
                for pattern in decrypt_before_ungzip_patterns:
                    if re.search(pattern, content):
                        bad.append(f"{path}: response gzip must ungzip raw response body before cryptoPipeline.decrypt")

            if "cryptoPipeline.encrypt" in content:
                if has_gzip_before_encrypt_in_same_body(content):
                    bad.append(
                        f"{path}: request gzip must be the final body step after cryptoPipeline.encrypt and integrity signing")

            if "PREDEFINED_KEY_SCHEMA_BY_URI_JSON" in content or "predefinedKeySchemaByUri" in content:
                bad.append(f"{path}: predefined key schema must not remain in runtime generated code")

            if "PredefinedKeyJsonFlattener" in content:
                bad.append(
                    f"{path}: PredefinedKeyJsonFlattener must not be generated; adapters must contain deterministic flatten code")

        if bad:
            raise ApiSdkGeneratorError("customization flow validation failed:\n" + "\n".join(bad[:50]))

    @staticmethod
    def _validate_runtime_unwrap_contract(data: Dict[str, Any]) -> None:
        # 轻量校验：如果 AI 生成的 Runtime 明显把完整响应直接传给 responseDecoder，
        # 直接报错，避免生成错误 SDK。
        suspicious_patterns = [
            "responseDecoder(envelopeMap",
            "responseDecoder(responseMap",
            "responseDecoder(bodyMap",
            "responseDecoder(map)",
        ]
        runtime_files = [
            f for f in data.get("files", [])
            if ("SdkApiClient" in f.get("content", "") or f.get("path", "").endswith(
                "_sdk.dart") or "BaseResponse" in f.get("content", ""))
        ]
        for f in runtime_files:
            content = f.get("content", "")
            for pattern in suspicious_patterns:
                if pattern in content and "responseDataKey" not in content:
                    raise ApiSdkGeneratorError(
                        f"Runtime unwrap validation failed in {f.get('path')}: {pattern}"
                    )

            object_only_patterns = [
                "response data is not object",
                "data is not object",
                "data must be object",
                "response data must be object",
                "response data is not map",
                "data must be map",
            ]
            for pattern in object_only_patterns:
                if pattern in content:
                    raise ApiSdkGeneratorError(
                        f"Runtime unwrap validation failed in {f.get('path')}: "
                        f"BaseResponse data can be any JSON type; forbidden object-only check: {pattern}"
                    )

            defines_base_response = (
                    "data class BaseResponse" in content
                    or "class BaseResponse" in content
                    or "final class BaseResponse" in content
                    or "public final class BaseResponse" in content
                    or "public class BaseResponse" in content
            )

            if defines_base_response:
                bad_patterns = [
                    "val data: Map<",
                    "Map<String, Any?> data",
                    "Map<String, Object> data",
                    "final Map<String, dynamic> data",
                    "Map<String, dynamic> data;",
                    "private Map<String, Object> data",
                    "private Map<String, ?> data",
                ]
                for pattern in bad_patterns:
                    if pattern in content:
                        raise ApiSdkGeneratorError(
                            f"Runtime unwrap validation failed in {f.get('path')}: "
                            f"BaseResponse<T>.data must support any JSON type, forbidden declaration: {pattern}"
                        )
                generic_markers = [
                    "BaseResponse<T>",
                    "data class BaseResponse<T>",
                    "class BaseResponse<T>",
                    "final class BaseResponse<T>",
                    "public final class BaseResponse<T>",
                    "public class BaseResponse<T>",
                ]
                if not any(marker in content for marker in generic_markers):
                    raise ApiSdkGeneratorError(
                        f"Runtime unwrap validation failed in {f.get('path')}: "
                        "BaseResponse must be generic: BaseResponse<T>"
                    )

            if "responseDataKey" in content and "responseDecoder" in content:
                normalized_path = f.get("path", "").replace("\\", "/")
                if normalized_path.endswith(".dart"):
                    if "return dataValue as Resp" in content or "dataValue is! Map" in content:
                        raise ApiSdkGeneratorError(
                            f"Runtime unwrap validation failed in {f.get('path')}: "
                            "Dart must delegate dataValue to responseDecoder(dynamic), not cast non-Map data directly."
                        )
                    direct_return_markers = [
                        "Resp Function(dynamic) responseDecoder",
                        "return responseDecoder(dataValue)",
                    ]
                elif normalized_path.endswith(".kt"):
                    if "return dataValue as Resp" in content or "dataValue !is Map" in content:
                        raise ApiSdkGeneratorError(
                            f"Runtime unwrap validation failed in {f.get('path')}: "
                            "Kotlin must delegate dataValue to responseDecoder(Any?), not cast non-Map data directly."
                        )
                    direct_return_markers = [
                        "(Any?) -> Resp",
                        "return responseDecoder(dataValue)",
                    ]
                elif normalized_path.endswith(".java"):
                    if "return (Resp) dataValue" in content:
                        raise ApiSdkGeneratorError(
                            f"Runtime unwrap validation failed in {f.get('path')}: "
                            "Java must delegate dataValue to ResponseDecoder<Object>, not cast non-Map data directly."
                        )
                    direct_return_markers = [
                        "decode(Object data)",
                        "responseDecoder.decode(dataValue)",
                        "responseDecoder.apply(dataValue)",
                    ]
                else:
                    direct_return_markers = [
                        "responseDecoder(dataValue)",
                        "responseDecoder.decode(dataValue)",
                    ]
                if not any(marker in content for marker in direct_return_markers):
                    raise ApiSdkGeneratorError(
                        f"Runtime unwrap validation failed in {f.get('path')}: "
                        "missing valid dataValue handling before responseDecoder"
                    )

    @staticmethod
    def _validate_security(api_doc: Dict[str, Any], data: Dict[str, Any]) -> None:
        from .sdk_security import source_leaks
        bad = source_leaks(api_doc, data["files"])
        if bad:
            raise ApiSdkGeneratorError("security validation failed:\n" + "\n".join(bad[:50]))


# Kotlin templates

def kt_entity_path(c: SdkGenerateConfig, name: str) -> str:
    return f"src/main/java/{c.package_name.replace('.', '/')}/generated/entity/{name}.kt"


def kt_gen_path(c: SdkGenerateConfig, name: str) -> str:
    return f"src/main/java/{c.package_name.replace('.', '/')}/generated/{name}"


def kt_root_path(c: SdkGenerateConfig, name: str) -> str:
    return f"src/main/java/{c.package_name.replace('.', '/')}/{name}"














def kt_api_logging_config(c: SdkGenerateConfig) -> str:
    return f'''package {c.package_name}

enum class SdkApiLoggingLevel {{
    NONE,
    BASIC,
    HEADERS,
    BODY
}}

class SdkApiLoggingConfig @JvmOverloads constructor(
    val enabled: Boolean = true,
    val level: SdkApiLoggingLevel = SdkApiLoggingLevel.BODY,
    val logRequestHeaders: Boolean = true,
    val logRequestBody: Boolean = true,
    val logResponseHeaders: Boolean = true,
    val logResponseBody: Boolean = true,
    val logger: (String) -> Unit = {{ message -> android.util.Log.d("ApiSdk", message) }}
) {{
    fun log(message: String): Unit = logger(message)

    fun basicEnabled(): Boolean = enabled && level != SdkApiLoggingLevel.NONE
    fun requestHeadersEnabled(): Boolean = basicEnabled() && logRequestHeaders && (level == SdkApiLoggingLevel.HEADERS || level == SdkApiLoggingLevel.BODY)
    fun responseHeadersEnabled(): Boolean = basicEnabled() && logResponseHeaders && (level == SdkApiLoggingLevel.HEADERS || level == SdkApiLoggingLevel.BODY)
    fun requestBodyEnabled(): Boolean = basicEnabled() && logRequestBody && level == SdkApiLoggingLevel.BODY
    fun responseBodyEnabled(): Boolean = basicEnabled() && logResponseBody && level == SdkApiLoggingLevel.BODY

    companion object {{
        fun disabled(): SdkApiLoggingConfig = SdkApiLoggingConfig(enabled = false, level = SdkApiLoggingLevel.NONE)
        fun basic(logger: (String) -> Unit = {{ message -> android.util.Log.d("ApiSdk", message) }}): SdkApiLoggingConfig =
            SdkApiLoggingConfig(level = SdkApiLoggingLevel.BASIC, logger = logger)
        fun headers(logger: (String) -> Unit = {{ message -> android.util.Log.d("ApiSdk", message) }}): SdkApiLoggingConfig =
            SdkApiLoggingConfig(level = SdkApiLoggingLevel.HEADERS, logger = logger)
        fun body(logger: (String) -> Unit = {{ message -> android.util.Log.d("ApiSdk", message) }}): SdkApiLoggingConfig =
            SdkApiLoggingConfig(level = SdkApiLoggingLevel.BODY, logger = logger)
    }}
}}
'''


def kt_api_logger(c: SdkGenerateConfig) -> str:
    return f'''package {c.package_name}

import {c.package_name}.generated.SdkDefaultHeaders

class SdkApiLogger(
    private val config: SdkApiLoggingConfig
) {{
    fun logCallStart(api: ApiDefinition) {{
        if (!config.basicEnabled()) return
        config.log("[ApiSdk] --> uri=${{api.obfuscatedUri}} protocol=${{api.protocol}}")
    }}

    fun logRequestData(api: ApiDefinition, data: Any?) {{
        if (!config.requestBodyEnabled()) return
        config.log("[ApiSdk] request.body.obfuscated uri=${{api.obfuscatedUri}} body=${{stringify(data)}}")
    }}

    fun logRawRequestBody(api: ApiDefinition, stage: String, body: ByteArray) {{
        if (!config.requestBodyEnabled()) return
        config.log("[ApiSdk] request.rawBody.$stage uri=${{api.obfuscatedUri}} body=${{stringify(body)}}")
    }}

    fun logNetworkRequest(api: ApiDefinition, url: String, headers: Map<String, String>, body: ByteArray) {{
        if (!config.basicEnabled()) return
        config.log("[ApiSdk] network.request uri=${{api.obfuscatedUri}} url=$url")
        if (config.requestHeadersEnabled()) {{
            config.log("[ApiSdk] request.headers uri=${{api.obfuscatedUri}} headers=${{stringify(redactRequestHeaders(headers))}}")
        }}
        if (config.requestBodyEnabled()) {{
            config.log("[ApiSdk] request.body.network uri=${{api.obfuscatedUri}} body=${{stringify(body)}}")
        }}
    }}

    fun logNetworkResponse(api: ApiDefinition, headers: Map<String, String>, body: ByteArray) {{
        if (!config.basicEnabled()) return
        config.log("[ApiSdk] <-- uri=${{api.obfuscatedUri}}")
        if (config.responseHeadersEnabled()) {{
            config.log("[ApiSdk] response.headers uri=${{api.obfuscatedUri}} headers=${{stringify(headers)}}")
        }}
        if (config.responseBodyEnabled()) {{
            config.log("[ApiSdk] response.body.network uri=${{api.obfuscatedUri}} body=${{stringify(body)}}")
        }}
    }}

    fun logDecodedResponseBody(api: ApiDefinition, body: ByteArray) {{
        if (!config.responseBodyEnabled()) return
        config.log("[ApiSdk] response.body.decoded uri=${{api.obfuscatedUri}} body=${{stringify(body)}}")
    }}

    fun logResponseEnvelope(api: ApiDefinition, envelope: Map<String, Any?>) {{
        if (!config.responseBodyEnabled()) return
        config.log("[ApiSdk] response.body.obfuscated uri=${{api.obfuscatedUri}} body=${{stringify(envelope)}}")
    }}

    fun logProtobufResponse(api: ApiDefinition, decoded: () -> Map<String, Any?>) {{
        if (!config.responseBodyEnabled()) return
        runCatching {{
            val restored = remapKeys(decoded(), emptyMap(), redact = true)
            config.log("[ApiSdk] response.body.protobuf uri=${{api.obfuscatedUri}} body=${{stringify(restored)}}")
        }}
    }}

    private fun redactRequestHeaders(headers: Map<String, String>): Map<String, String> =
        headers.mapValues {{ (key, value) ->
            if (key.equals("Authorization", ignoreCase = true) ||
                key.equals(SdkDefaultHeaders.authorizationHeaderName, ignoreCase = true)) "[REDACTED]" else value
        }}


    private fun remapKeys(value: Any?, keyMap: Map<String, String>, redact: Boolean = false): Any? {{
        return when (value) {{
            is Map<*, *> -> value.entries.associate {{ entry ->
                val key = entry.key?.toString().orEmpty()
                val name = keyMap[key] ?: key
                name to if (redact && sensitiveProtobufKey(name)) "[REDACTED]" else remapKeys(entry.value, keyMap, redact)
            }}
            is List<*> -> value.map {{ item -> remapKeys(item, keyMap, redact) }}
            is Array<*> -> value.map {{ item -> remapKeys(item, keyMap, redact) }}
            else -> value
        }}
    }}

    private fun sensitiveProtobufKey(name: String): Boolean {{
        val key = name.lowercase().replace("_", "")
        return key.endsWith("token") || key.endsWith("password") || key in setOf("authorization", "smscode", "otpcode")
    }}

    private fun stringify(value: Any?): String {{
        return when (value) {{
            null -> "null"
            is ByteArray -> stringifyBytes(value)
            is Map<*, *> -> value.entries.joinToString(prefix = "{{", postfix = "}}") {{ entry ->
                "${{entry.key}}=${{stringify(entry.value)}}"
            }}
            is List<*> -> value.joinToString(prefix = "[", postfix = "]") {{ item -> stringify(item) }}
            is Array<*> -> value.joinToString(prefix = "[", postfix = "]") {{ item -> stringify(item) }}
            else -> value.toString()
        }}
    }}

    private fun stringifyBytes(bytes: ByteArray): String {{
        val utf8 = runCatching {{ bytes.toString(Charsets.UTF_8) }}.getOrDefault("")
            .replace("\\n", "\\\\n")
            .replace("\\r", "\\\\r")
        val preview = if (utf8.length > 4096) utf8.take(4096) + "..." else utf8
        return "ByteArray(size=${{bytes.size}}, utf8=$preview)"
    }}
}}
'''


def kt_entity(c: SdkGenerateConfig, e: EntityDef, config: SdkGenerateConfig) -> str:
    import_lines = []
    if any("BigDecimal" in f.type_name for f in e.fields):
        import_lines.append("import java.math.BigDecimal")
    if any(kt_type(f.type_name) == "LocalDateTime" for f in e.fields):
        import_lines.append("import java.time.LocalDateTime")
    if any(normalize_type(f.type_name) == "File" for f in e.fields):
        import_lines.append("import java.io.File")
    imports = ("\n" + "\n".join(sorted(set(import_lines))) + "\n") if import_lines else ""
    if not e.fields:
        return f"package {c.package_name}.generated.entity\n\nclass {e.name}\n"
    fields = ",\n".join(f"    val {kt_safe(f.name)}: {kt_type(f.type_name)}? = null" for f in e.fields)
    # Kotlin entities must be immutable and non-inheritable but not data classes.
    # Kotlin classes are final by default; constructor properties use val.
    return f"package {c.package_name}.generated.entity\n{imports}\nclass {e.name}(\n{fields}\n)\n"


def response_body_keys(api_doc_or_api: Dict[str, Any]) -> Tuple[str, str, str]:
    mapping = (api_doc_or_api.get("responseMapping") or {}).get("renameBodyKeys") or {}
    return (
        mapping.get("code", "code"),
        mapping.get("msg", "msg"),
        mapping.get("data", "data"),
    )


def is_protobuf_api(api: Dict[str, Any], default_protocol: str) -> bool:
    if is_upload_and_verify_video_api(api):
        return False
    if api.get("protoSource") or api.get("protoName"):
        return True
    protocol = api.get("protocol")
    if protocol is None:
        return False
    return normalize_protocol_value(protocol) == "PROTOBUF"


def proto_dir_name(package_name: str) -> str:
    return f"{package_name}.proto"


def proto_outer_class_name(api: Dict[str, Any], base: str) -> str:
    source = str(api.get("protoSource") or "")
    explicit = re.search(r'\boption\s+java_outer_classname\s*=\s*"([A-Za-z_]\w*)"', source)
    if explicit:
        return explicit[1]
    name = upper(Path(proto_file_name(api, base)).stem)
    if re.search(rf"\b(?:message|enum|service)\s+{re.escape(name)}\b", source):
        return name + "OuterClass"
    return name


def proto_jvm_type_references(api, c, base, req, resp):
    source = proto_source_content(api, c)
    java_package = re.search(r'\boption\s+java_package\s*=\s*"([\w.]+)"', source)
    proto_package = re.search(r"(?m)^\s*package\s+([\w.]+)\s*;", source)
    package = java_package[1] if java_package else proto_package[1] if proto_package else c.package_name
    if re.search(r"\boption\s+java_multiple_files\s*=\s*true\s*;", source):
        imports = [f"{package}.{name}" for name in (req, resp) if name != "ByteArray"]
        return req, resp, list(dict.fromkeys(imports))
    outer = proto_outer_class_name(api, base)
    return f"{outer}.{req}", resp if resp == "ByteArray" else f"{outer}.{resp}", [f"{package}.{outer}"]


def proto_file_name(api: Dict[str, Any], base: str) -> str:
    name = str(api.get("protoName") or base)
    return name if name.endswith(".proto") else name + ".proto"


def proto_dart_import_path(c: SdkGenerateConfig, api: Dict[str, Any], current_file_path: str) -> str:
    proto_name = proto_file_name(api, api_class_name(api.get("originUri", "")))[:-6]
    output = (c.proto_dart_output or "gen").strip().strip("/")
    target = Path("lib") / output / "proto" / f"{proto_name}.pb.dart"
    current_dir = Path(current_file_path).parent
    return Path(os.path.relpath(target, current_dir)).as_posix()


def proto_output_path(c: SdkGenerateConfig, api: Dict[str, Any], base: str) -> str:
    filename = proto_file_name(api, base)
    if c.language in ("kotlin", "java"):
        return f"src/main/proto/{filename}"
    return f"proto/{filename}"


def proto_source_content(api: Dict[str, Any], c: SdkGenerateConfig) -> str:
    source = str(api.get("protoSource") or "").replace("${packageName}", c.package_name)
    if c.language in {"java", "kotlin"} and source.strip() and not re.search(
            r'(?m)^\s*package\s+[\w.]+\s*;|\boption\s+java_package\s*=', source):
        source += f'\noption java_package = "{c.package_name}";\n'
    return source


def proto_message_by_comment(proto_source: str, comment_name: str, *, base: str = "") -> Optional[str]:
    if not comment_name:
        return None

    # Versioned endpoints can reuse a schema whose message comments use the original endpoint name.
    unversioned_base = re.sub(r"V[0-9]+$", "", base)
    alias = None
    if unversioned_base != base and comment_name in (base + "ReqMain", base + "RespRespCommon"):
        alias = unversioned_base + comment_name[len(base):]

    lines = [line.strip() for line in proto_source.splitlines() if line.strip()]
    alias_matches = []
    for line, next_line in zip(lines, lines[1:]):
        if not line.startswith("//"):
            continue
        marker = line[2:].removeprefix(" ")
        if marker != comment_name and marker != alias:
            continue
        message = re.match(r"message\s+([A-Za-z_][A-Za-z0-9_]*)\b", next_line)
        if message:
            if marker == comment_name:
                return message[1]
            alias_matches.append(message[1])
    return alias_matches[0] if len(alias_matches) == 1 else None


def protobuf_req_resp_types(api: Dict[str, Any], base: str) -> Tuple[str, str]:
    source = str(api.get("protoSource") or "")
    req_comment = str(api.get("reqProtoMainType") or "")
    resp_comment = str(api.get("respProtoMainType") or "")

    # Documentation aliases are used only while reading schema comments, never emitted.
    comment_base = ''.join(upper(part) for part in str(api.get('originUri') or '').strip('/').split('/') if part) or base
    req_type = proto_message_by_comment(source, req_comment, base=comment_base)
    if not req_type:
        raise ApiSdkGeneratorError(f"Failed to resolve protobuf request message for {base}: {req_comment}")

    # Some protobuf endpoints return raw binary data, such as image captcha.
    # In that case respProtoMainType is empty and there is no response protobuf message.
    if not resp_comment:
        return req_type, "ByteArray"

    resp_type = proto_message_by_comment(source, resp_comment, base=comment_base)
    if not resp_type:
        raise ApiSdkGeneratorError(f"Failed to resolve protobuf response message for {base}: {resp_comment}")
    return req_type, resp_type


def api_doc_response_body_keys(api_doc: Dict[str, Any]) -> Tuple[str, str, str]:
    return response_body_keys(api_doc)


def crypto_header_config_expression(value: str, language: str) -> Optional[str]:
    fields = {
        "<TODO_XOR_KEY>": ("xorKey", "XOR_KEY"),
        "<TODO_VIGENERE_KEY>": ("vigenereKey", "VIGENERE_KEY"),
        "<TODO_CAESAR_SHIFT>": ("caesarShift", "CAESAR_SHIFT"),
    }
    field = fields.get(value)
    if field is None:
        return None
    expression = "SdkRequestEncryptionConfig." + field[1 if language == "java" else 0]
    if value == "<TODO_CAESAR_SHIFT>":
        if language == "java":
            return "String.valueOf(" + expression + ")"
        if language == "dart":
            return "'${" + expression + "}'"
        return expression + ".toString()"
    return expression


def resolve_request_encryption_values(api_doc: Dict[str, Any]) -> Dict[str, Any]:
    """Resolve missing/TODO request keys once per generation, without mutating input."""
    import copy
    import secrets
    result = copy.deepcopy(api_doc)
    encryption = request_encryption(result)
    for algorithm in crypto_algorithms(encryption):
        section = encryption.get(algorithm)
        if not isinstance(section, dict):
            continue
        field = "shift" if algorithm == "caesar" else "key"
        value = section.get(field)
        placeholder = {"xor": "<TODO_XOR_KEY>", "vigenere": "<TODO_VIGENERE_KEY>",
                       "caesar": "<TODO_CAESAR_SHIFT>"}[algorithm]
        if value is None or value == "" or value == placeholder:
            section[field] = secrets.randbelow(255) + 1 if algorithm == "caesar" else secrets.token_hex(16)
        elif algorithm == "caesar":
            if isinstance(value, bool) or not isinstance(value, int):
                raise ApiSdkGeneratorError("caesar.shift must be an integer or <TODO_CAESAR_SHIFT>")
        elif not isinstance(value, str):
            raise ApiSdkGeneratorError(f"{algorithm}.key must be a string or {placeholder}")
    return result


def _default_header_value(name, value):
    if name == ACCEPT_LANGUAGE_HEADER or value == UNRESOLVED_HEADER_VALUE:
        return value
    return "1" if value.casefold() == "pxgw_header_value_mix_mark" else ""


def kt_header_map_literal(headers: Dict[str, str]) -> str:
    if not headers:
        return "emptyMap()"
    entries = []
    for name, value in headers.items():
        expression = crypto_header_config_expression(value, "kotlin")
        if not expression:
            expression = '"' + kt_esc(_default_header_value(name, value)) + '"'
        entries.append(f'            "{kt_esc(name)}" to {expression}')
    return "mapOf(\n" + ",\n".join(entries) + "\n        )"


def java_header_map_literal(headers: Dict[str, str]) -> str:
    if not headers:
        return "Collections.emptyMap()"
    lines = ["new LinkedHashMap<String, String>() {{"]
    for name, value in headers.items():
        expression = crypto_header_config_expression(value, "java")
        if not expression:
            expression = '"' + esc(_default_header_value(name, value)) + '"'
        lines.append(f'            put("{esc(name)}", {expression});')
    lines.append("        }}")
    return "\n".join(lines)


def dart_header_map_literal(headers: Dict[str, str]) -> str:
    if not headers:
        return "const <String, String>{}"
    lines = ["<String, String>{"]
    for name, value in headers.items():
        expression = crypto_header_config_expression(value, "dart")
        if not expression:
            expression = "'" + dart_escape(_default_header_value(name, value)) + "'"
        lines.append(f"      '{dart_escape(name)}': {expression},")
    lines.append("    }")
    return "\n".join(lines)


def request_encryption(api_doc: Dict[str, Any]) -> Dict[str, Any]:
    config = api_doc.get("requestEncryption") or {}
    return config if isinstance(config, dict) else {}


def crypto_header_placeholders(encryption: Dict[str, Any]) -> Dict[str, str]:
    headers: Dict[str, str] = {}

    xor = encryption.get("xor") or {}
    if isinstance(xor, dict) and xor.get("keyHeader"):
        headers[str(xor["keyHeader"])] = "<TODO_XOR_KEY>"

    caesar = encryption.get("caesar") or {}
    if isinstance(caesar, dict) and caesar.get("shiftHeader"):
        headers[str(caesar["shiftHeader"])] = "<TODO_CAESAR_SHIFT>"

    vigenere = encryption.get("vigenere") or {}
    if isinstance(vigenere, dict) and vigenere.get("keyHeader"):
        headers[str(vigenere["keyHeader"])] = "<TODO_VIGENERE_KEY>"

    # dataIntegrity.signHeader 的值必须由 Runtime 根据请求体动态计算，
    # 不能在默认 header 中生成固定占位符。
    return headers


def header_value_mix_chars(encryption: Dict[str, Any]) -> Tuple[str, str]:
    mix = encryption.get("headerValueMix") if isinstance(encryption, dict) else None
    if not isinstance(mix, dict):
        return "", ""
    src_chars = str(mix.get("srcChars") or "")
    map_chars = str(mix.get("mapChars") or "")
    return src_chars, map_chars


def mix_header_value(value: str, encryption: Dict[str, Any]) -> str:
    src_chars, map_chars = header_value_mix_chars(encryption)
    if not src_chars or not map_chars:
        return value
    mapping = {src: mapped for src, mapped in zip(src_chars, map_chars)}
    return "".join(mapping.get(ch, ch) for ch in str(value))


def header_mapping(api_doc: Dict[str, Any]) -> Dict[str, str]:
    """
    api_doc.headersMapping format:
        {obfuscatedHeaderName: realHeaderName}

    Runtime must only use obfuscated header names. The value here is kept only
    as source metadata; generated default headers use the keys and resolved values.
    """
    mapping = api_doc.get("headersMapping") or {}
    if not isinstance(mapping, dict):
        return {}

    result: Dict[str, str] = {}
    for obfuscated_name, real_name in mapping.items():
        if obfuscated_name is None:
            continue
        result[str(obfuscated_name)] = str(real_name) if real_name is not None else ""
    return result


def sdk_country_config(appid: str) -> Dict[str, str]:
    """Use the longest configured country suffix, including multi-part country keys."""
    path = Path(__file__).resolve().parent / "resources" / "country_config.json"
    try:
        countries = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}
    if not isinstance(countries, dict):
        return {}
    _, separator, country = (appid or "").strip().lower().partition("-")
    while separator:
        if country in countries:
            entry = countries[country]
            return entry if isinstance(entry, dict) else {}
        _, separator, country = country.partition("-")
    return {}


def default_accept_language(appid: str) -> str:
    language = sdk_country_config(appid).get("language")
    return language.strip() if isinstance(language, str) and language.strip() else "en"


def sdk_country_iso_suffix(appid: str) -> str:
    code = str(sdk_country_config(appid).get("country_code") or "").strip().lower()
    return "_" + code if re.fullmatch(r"[a-z]{2}", code) else ""


def default_headers_with_country_fallback(headers: Dict[str, str], suffix: str) -> Dict[str, str]:
    if suffix:
        return headers
    return {name: UNRESOLVED_HEADER_VALUE if value.casefold() == "unique_id" else value
            for name, value in headers.items()}


def sdk_app_header_fields(headers):
    return {
        name: role for name, value in headers.items()
        if (role := value.casefold()) in {"app_id", "unique_id", "app_name", "app_version"}
    }


def merged_default_headers(api_doc: Dict[str, Any], appid: str = "") -> Dict[str, str]:
    headers = {
        obfuscated_name: real_name
        for obfuscated_name, real_name in header_mapping(api_doc).items()
        if real_name.lower() not in {"authorization", CUSTOMIZATION_REAL_HEADER_NAME, BEFORE_CRYPTO_CONTENT_TYPE_REAL_HEADER_NAME}
        and obfuscated_name.lower() != "authorization"
    }
    for k, v in crypto_header_placeholders(request_encryption(api_doc)).items():
        headers[k] = v
    headers = {name: value for name, value in headers.items() if name.lower() != ACCEPT_LANGUAGE_HEADER.lower()}
    headers[ACCEPT_LANGUAGE_HEADER] = default_accept_language(appid)
    return headers


CUSTOMIZATION_REAL_HEADER_NAME = "pxgw_customization_extra_headers"
BEFORE_CRYPTO_CONTENT_TYPE_REAL_HEADER_NAME = "pxgw_before_crypto_content_type"
IGNORED_ORIGIN_URI_PREFIXES = ("/tifi-slice/",)


def obfuscated_header_name(api_doc: Dict[str, Any], real_name: str) -> str:
    for obfuscated_name, mapped_real_name in header_mapping(api_doc).items():
        if mapped_real_name.lower() == real_name.lower():
            return obfuscated_name
    return real_name


def api_by_origin_uri(api_doc: Dict[str, Any]) -> Dict[str, Dict[str, Any]]:
    result: Dict[str, Dict[str, Any]] = {}
    for api in api_doc.get("apis", []) or []:
        if isinstance(api, dict) and api.get("originUri"):
            origin_uri = str(api.get("originUri"))
            result[origin_uri] = api
            result[_strip_ignored_origin_uri_prefix(origin_uri)] = api
    return result


def uri_for_origin(api_doc: Dict[str, Any], origin_uri: str) -> Optional[str]:
    api = api_by_origin_uri(api_doc).get(origin_uri)
    uri = api.get("uri") if isinstance(api, dict) else None
    return str(uri) if uri else None


def _schema_key_parts(schema_key: str) -> Tuple[str, int]:
    match = re.match(r"^(.+)_v(\d+)$", schema_key)
    if not match:
        return schema_key, 0
    return match.group(1), int(match.group(2))


def _origin_uri_from_schema_base(schema_base: str) -> str:
    return "/" + schema_base.replace("_", "/")


def _strip_ignored_origin_uri_prefix(value: str) -> str:
    uri = str(value or "")
    for prefix in IGNORED_ORIGIN_URI_PREFIXES:
        if uri.startswith(prefix):
            return "/" + uri[len(prefix):]
    return uri


def _normalized_uri_key(value: str) -> str:
    return re.sub(r"[^a-z0-9]", "", _strip_ignored_origin_uri_prefix(str(value)).lower())


def api_for_predefined_schema_base(api_doc: Dict[str, Any], schema_base: str) -> Optional[Dict[str, Any]]:
    target = _normalized_uri_key(schema_base)
    for api in api_doc.get("apis", []) or []:
        if not isinstance(api, dict):
            continue
        origin_uri = str(api.get("originUri") or "")
        if _normalized_uri_key(origin_uri) == target:
            return api
    return None


PREDEFINED_KEY_FLATTEN_PROTOCOLS = {"JSON", "FORM_WITH_JSON", "FLATTEN_FORM"}


def predefined_key_flatten_api_uris(api_doc: Dict[str, Any]) -> set:
    uris = set()
    for schema_base in latest_predefined_schema_entries(api_doc).keys():
        origin_uri = _origin_uri_from_schema_base(schema_base)
        api = api_by_origin_uri(api_doc).get(origin_uri) or api_for_predefined_schema_base(api_doc, schema_base)
        uri = str(api.get("uri")) if isinstance(api, dict) and api.get("uri") else None
        if uri:
            uris.add(uri)
    return uris


def is_predefined_key_flatten_api(api_doc: Dict[str, Any], api: Dict[str, Any]) -> bool:
    if not isinstance(api, dict) or not api.get("uri"):
        return False
    return str(api.get("uri")) in predefined_key_flatten_api_uris(api_doc)


def should_predefined_key_flatten_api(
        api_doc: Dict[str, Any],
        api: Dict[str, Any],
        default_protocol: Optional[str] = None,
) -> bool:
    if not is_predefined_key_flatten_api(api_doc, api):
        return False
    protocol = normalize_protocol_value(api.get("protocol") or default_protocol or api_doc.get("protocol") or "JSON")
    return protocol in PREDEFINED_KEY_FLATTEN_PROTOCOLS


def effective_api_protocol(api_doc: Dict[str, Any], api: Dict[str, Any], default_protocol: Optional[str] = None) -> str:
    protocol = normalize_protocol_value(api.get("protocol") or default_protocol or api_doc.get("protocol") or "JSON")
    if is_upload_and_verify_video_api(api):
        return MULTIPART_PROTOCOL
    if should_predefined_key_flatten_api(api_doc, api, default_protocol):
        return "JSON"
    return protocol


def is_security_get_web_page_content_api(api: Dict[str, Any]) -> bool:
    return _normalized_uri_key(str(api.get("originUri") or "")) == _normalized_uri_key(SECURITY_GET_WEB_PAGE_CONTENT_ORIGIN_URI)


def is_security_get_web_page_content_string_response_api(
        api_doc: Dict[str, Any],
        api: Dict[str, Any],
        default_protocol: Optional[str] = None,
) -> bool:
    if not is_security_get_web_page_content_api(api):
        return False
    protocol = normalize_protocol_value(api.get("protocol") or default_protocol or api_doc.get("protocol") or "JSON")
    return protocol in JSON_RESPONSE_BODY_PROTOCOLS


def latest_predefined_schema_entries(api_doc: Dict[str, Any]) -> Dict[str, Tuple[str, Dict[str, Any]]]:
    raw = api_doc.get("predefinedKeyJsonSchemaMap") or {}
    if not isinstance(raw, dict):
        return {}

    latest: Dict[str, Tuple[int, str, Dict[str, Any]]] = {}
    for schema_key, schema in raw.items():
        if not isinstance(schema, dict):
            continue
        base, version = _schema_key_parts(str(schema_key))
        existing = latest.get(base)
        if existing is None or version >= existing[0]:
            latest[base] = (version, str(schema_key), schema)
    return {base: (schema_key, schema) for base, (_, schema_key, schema) in latest.items()}


def _field_meta_by_original_key(api: Dict[str, Any]) -> Dict[str, Dict[str, Any]]:
    result: Dict[str, Dict[str, Any]] = {}
    for item in api.get("showReqKeys", []) or []:
        if isinstance(item, dict) and item.get("originalKey"):
            result[str(item.get("originalKey"))] = item
    return result


def _convert_schema_keys_to_obfuscated(
        schema: Dict[str, Any],
        field_meta: Dict[str, Dict[str, Any]],
        parent_original_path: str = "",
        parent_obfuscated_path: str = "",
) -> Dict[str, Any]:
    converted: Dict[str, Any] = {"list": bool(schema.get("list", False))}
    properties = []
    for prop in schema.get("properties", []) or []:
        if not isinstance(prop, dict) or prop.get("key") is None:
            continue
        local_original_key = str(prop.get("key"))
        original_path = f"{parent_original_path}.{local_original_key}" if parent_original_path else local_original_key
        meta = field_meta.get(original_path) or field_meta.get(local_original_key) or {}
        full_obfuscated_key = str(meta.get("key") or local_original_key)
        if parent_obfuscated_path and full_obfuscated_key.startswith(parent_obfuscated_path + "."):
            local_obfuscated_key = full_obfuscated_key[len(parent_obfuscated_path) + 1:]
        else:
            local_obfuscated_key = full_obfuscated_key.split(".")[-1]
        converted_prop: Dict[str, Any] = {
            "key": local_obfuscated_key,
            "list": bool(prop.get("list", False)),
        }
        if isinstance(prop.get("properties"), list):
            nested = _convert_schema_keys_to_obfuscated(
                prop,
                field_meta,
                parent_original_path=original_path,
                parent_obfuscated_path=full_obfuscated_key,
            )
            converted_prop["properties"] = nested.get("properties", [])
        properties.append(converted_prop)
    converted["properties"] = properties
    return converted


def deterministic_flatten_schema_for_api(api_doc: Dict[str, Any], api: Dict[str, Any]) -> Optional[Dict[str, Any]]:
    if not should_predefined_key_flatten_api(api_doc, api, api_doc.get("protocol", "JSON")):
        return None
    uri = str(api.get("uri") or "")
    if not uri:
        return None
    for schema_base, (_, schema) in latest_predefined_schema_entries(api_doc).items():
        origin_uri = _origin_uri_from_schema_base(schema_base)
        matched_api = api_by_origin_uri(api_doc).get(origin_uri) or api_for_predefined_schema_base(api_doc, schema_base)
        if isinstance(matched_api, dict) and str(matched_api.get("uri") or "") == uri:
            return _convert_schema_keys_to_obfuscated(schema, _field_meta_by_original_key(api))
    return None


def flatten_schema_properties(schema: Optional[Dict[str, Any]]) -> List[Dict[str, Any]]:
    if not isinstance(schema, dict):
        return []
    return [prop for prop in schema.get("properties", []) or [] if isinstance(prop, dict) and prop.get("key")]


def build_request_customization_config(api_doc: Dict[str, Any], c: SdkGenerateConfig) -> Dict[str, Any]:
    by_origin = api_by_origin_uri(api_doc)
    request_gzip_uris: List[str] = []
    response_gzip_uris: List[str] = []
    predefined_key_uris: List[str] = []
    predefined_schema_name_by_uri: Dict[str, str] = {}

    if c.request_gzip_enabled:
        uri = uri_for_origin(api_doc, "/util/submitInfo")
        if uri:
            request_gzip_uris.append(uri)

    if c.response_gzip_enabled:
        uri = uri_for_origin(api_doc, "/security/getWebPageContent")
        if uri:
            response_gzip_uris.append(uri)

    if c.request_predefine_key_enabled:
        for schema_base, (schema_key, schema) in latest_predefined_schema_entries(api_doc).items():
            origin_uri = _origin_uri_from_schema_base(schema_base)
            api = by_origin.get(origin_uri) or api_for_predefined_schema_base(api_doc, schema_base)
            uri = str(api.get("uri")) if isinstance(api, dict) and api.get("uri") else None
            if not uri:
                continue
            normalized_protocol = normalize_protocol_value(api.get("protocol") or api_doc.get("protocol") or "JSON")
            if normalized_protocol not in PREDEFINED_KEY_FLATTEN_PROTOCOLS:
                continue
            predefined_schema_name_by_uri[uri] = schema_key
            predefined_key_uris.append(uri)

    customization_header_value_by_uri = build_customization_header_value_by_uri(
        api_doc,
        request_gzip_uris,
        response_gzip_uris,
        predefined_schema_name_by_uri,
    )

    return {
        "headerName": obfuscated_header_name(api_doc, CUSTOMIZATION_REAL_HEADER_NAME),
        "beforeCryptoContentTypeHeaderName": obfuscated_header_name(api_doc,
                                                                    BEFORE_CRYPTO_CONTENT_TYPE_REAL_HEADER_NAME),
        "requestGzipUris": sorted(set(request_gzip_uris)),
        "responseGzipUris": sorted(set(response_gzip_uris)),
        "requestPredefinedKeyUris": sorted(set(predefined_key_uris)),
        "customizationHeaderValueByUri": customization_header_value_by_uri,
    }


def build_customization_header_value_by_uri(
        api_doc: Dict[str, Any],
        request_gzip_uris: List[str],
        response_gzip_uris: List[str],
        predefined_schema_name_by_uri: Dict[str, str],
) -> Dict[str, str]:
    encryption = request_encryption(api_doc)
    all_uris = sorted(set(request_gzip_uris) | set(response_gzip_uris) | set(predefined_schema_name_by_uri.keys()))
    if all_uris and not is_header_value_mix_enabled_for_real_header(api_doc, CUSTOMIZATION_REAL_HEADER_NAME):
        raise ApiSdkGeneratorError(
            "pxgw_customization_extra_headers header value must be mixed: "
            "requestEncryption.headerValueMix.headerKeys must contain pxgw_customization_extra_headers"
        )
    result: Dict[str, str] = {}
    for uri in all_uris:
        parts = []
        if uri in request_gzip_uris:
            parts.append("contentEncoding=gzip")
        if uri in response_gzip_uris:
            parts.append("acceptEncoding=gzip")
        schema_name = predefined_schema_name_by_uri.get(uri)
        if schema_name:
            parts.append(f"requestPredefinedKeyJsonSchema={schema_name}")
        if parts:
            result[uri] = mix_header_value("&".join(parts), encryption)
    return result


def is_header_value_mix_enabled_for_real_header(api_doc: Dict[str, Any], real_header_name: str) -> bool:
    encryption = request_encryption(api_doc)
    src_chars, map_chars = header_value_mix_chars(encryption)
    if not src_chars or not map_chars:
        return False
    mix = encryption.get("headerValueMix") if isinstance(encryption, dict) else None
    header_keys = mix.get("headerKeys") if isinstance(mix, dict) else []
    return isinstance(header_keys, list) and real_header_name in {str(item) for item in header_keys}


def crypto_algorithms(encryption: Dict[str, Any]) -> List[str]:
    configured = [name for name in ("xor", "vigenere", "caesar") if isinstance(encryption.get(name), dict)]
    combo = encryption.get("cryptoCombination")
    if isinstance(combo, list) and len(combo) >= 2:
        return [str(x) for x in combo if str(x) in configured]
    return configured


def obfuscated_mix_header_keys(api_doc: Dict[str, Any], encryption: Dict[str, Any]) -> List[str]:
    mix = encryption.get("headerValueMix") or {}
    if not isinstance(mix, dict):
        return []

    real_keys = mix.get("headerKeys") or []
    if not isinstance(real_keys, list):
        return []

    headers = header_mapping(api_doc)
    real_to_obfuscated = {real.lower(): obf for obf, real in headers.items()}

    result = []
    for real in real_keys:
        if str(real) == CUSTOMIZATION_REAL_HEADER_NAME:
            continue
        obf = real_to_obfuscated.get(str(real).lower())
        if obf:
            result.append(obf)
    return result


def _dart_protocol_token(protocol):
    mapping = {
        "JSON": "json",
        "FLATTEN_FORM": "flattenForm",
        "FORM_WITH_JSON": "formWithJson",
        "PROTOBUF": "protobuf",
        "MULTIPART": "multipart",
    }
    return mapping.get(protocol, protocol)


def bool_literal(value: Any, lang: str) -> str:
    result = bool(value)
    if lang == "dart":
        return "true" if result else "false"
    return "true" if result else "false"


def kt_crypto_algorithm_list_literal(values: List[str]) -> str:
    mapping = {
        "xor": "CryptoAlgorithm.XOR",
        "vigenere": "CryptoAlgorithm.VIGENERE",
        "caesar": "CryptoAlgorithm.CAESAR",
    }
    selected = [mapping[v] for v in values if v in mapping]
    if not selected:
        return "emptyList()"
    return "listOf(\n        " + ",\n        ".join(selected) + "\n    )"


def java_crypto_algorithm_list_literal(values: List[str]) -> str:
    mapping = {
        "xor": "CryptoAlgorithm.XOR",
        "vigenere": "CryptoAlgorithm.VIGENERE",
        "caesar": "CryptoAlgorithm.CAESAR",
    }
    selected = [mapping[v] for v in values if v in mapping]
    if not selected:
        return "Collections.emptyList()"
    return "Arrays.asList(\n        " + ",\n        ".join(selected) + "\n    )"


def dart_crypto_algorithm_list_literal(values: List[str]) -> str:
    mapping = {
        "xor": "CryptoAlgorithm.xor",
        "vigenere": "CryptoAlgorithm.vigenere",
        "caesar": "CryptoAlgorithm.caesar",
    }
    selected = [mapping[v] for v in values if v in mapping]
    if not selected:
        return "const <CryptoAlgorithm>[]"
    return "<CryptoAlgorithm>[\n    " + ",\n    ".join(selected) + "\n  ]"


def kt_list_literal(values: List[str]) -> str:
    if not values:
        return "emptyList<String>()"
    return "listOf(" + ", ".join(f'"{kt_esc(v)}"' for v in values) + ")"


def kt_string_map_literal(values: Dict[str, str]) -> str:
    if not values:
        return "emptyMap()"
    body = ", ".join(f'"{kt_esc(str(k))}" to "{kt_esc(str(v))}"' for k, v in values.items())
    return f"mapOf({body})"


def java_list_literal(values: List[str]) -> str:
    if not values:
        return "Collections.emptyList()"
    return "Arrays.asList(" + ", ".join(f'"{kt_esc(v)}"' for v in values) + ")"


def dart_list_literal(values: List[str]) -> str:
    if not values:
        return "const <String>[]"
    return "<String>[" + ", ".join(f"'{dart_escape(v)}'" for v in values) + "]"


def dart_string_map_literal(values: Dict[str, str]) -> str:
    if not values:
        return "const <String, String>{}"
    body = ", ".join(f"'{dart_escape(str(k))}': '{dart_escape(str(v))}'" for k, v in values.items())
    return f"const <String, String>{{{body}}}"


def kt_any_literal(value: Any) -> str:
    if isinstance(value, dict):
        if not value:
            return "emptyMap()"
        return "mapOf(" + ", ".join(f'"{kt_esc(str(k))}" to {kt_any_literal(v)}' for k, v in value.items()) + ")"
    if isinstance(value, list):
        if not value:
            return "emptyList()"
        return "listOf(" + ", ".join(kt_any_literal(v) for v in value) + ")"
    if isinstance(value, bool):
        return "true" if value else "false"
    if value is None:
        return "null"
    if isinstance(value, (int, float)):
        return str(value)
    return f'"{kt_esc(str(value))}"'


def java_string_set_literal(values: List[str]) -> str:
    if not values:
        return "Collections.emptySet()"
    return "new LinkedHashSet<String>(Arrays.asList(" + ", ".join(f'"{esc(v)}"' for v in values) + "))"


def java_string_map_literal(values: Dict[str, str]) -> str:
    if not values:
        return "Collections.emptyMap()"
    lines = ["new LinkedHashMap<String, String>() {{"]
    for key, value in values.items():
        lines.append(f'        put("{esc(key)}", "{esc(value)}");')
    lines.append("    }}")
    return "\n    ".join(lines)




def java_runtime_files(api_doc: Dict[str, Any], c: SdkGenerateConfig) -> List[Dict[str, str]]:
    """Deterministic Java runtime files. Business API/entity files are generated separately."""
    files = [
        {"path": java_root_path(c, "ApiProtocol.java"), "content": java_api_protocol(c)},
        {"path": java_root_path(c, "ApiDefinition.java"), "content": java_api_definition_runtime(c)},
        {"path": java_root_path(c, "BaseResponse.java"), "content": java_base_response(c)},
        {"path": java_root_path(c, "SdkExceptions.java"), "content": java_sdk_exceptions(c)},
        {"path": java_root_path(c, "JsonCodec.java"), "content": java_json_codec(c)},
        {"path": java_root_path(c, "HttpRequest.java"), "content": java_http_request(c)},
        {"path": java_root_path(c, "HttpResponse.java"), "content": java_http_response(c)},
        {"path": java_root_path(c, "HttpTransport.java"), "content": java_http_transport(c)},
        {"path": java_root_path(c, "UrlConnectionTransport.java"), "content": java_url_connection_transport(c)},
        {"path": java_root_path(c, "RequestCustomizationProcessor.java"), "content": java_request_customization_processors(c)},
        {"path": java_root_path(c, "RequestBodyGzipProcessor.java"), "content": java_request_body_gzip_processor(c)},
        {"path": java_root_path(c, "ResponseBodyGzipProcessor.java"), "content": java_response_body_gzip_processor(c)},
        {"path": java_root_path(c, "SdkApiClient.java"), "content": java_sdk_api_client_runtime(c)},
        {"path": java_root_path(c, "NetworkUtils.java"), "content": java_network_utils(c)},
        {"path": java_root_path(c, f"{c.sdk_name}.java"), "content": java_sdk_entry_runtime(c)},
    ]
    implementations = (ApiSdkGeneratorClient._java_crypto_pipeline_content, java_integrity_signer_runtime,
                       java_header_value_mixer)
    for (name, _, enabled), implementation in zip(_sdk_crypto_components(c), implementations):
        if enabled:
            files.append({"path": java_root_path(c, f"{name}.java"), "content": implementation(c)})
    return files


def java_api_protocol(c: SdkGenerateConfig) -> str:
    protocols = getattr(c, "_protocols", None) or ["JSON"]
    return f"""package {c.package_name};

public enum ApiProtocol {{ {", ".join(protocols)} }}
"""


def java_api_definition_runtime(c: SdkGenerateConfig) -> str:
    return f"""package {c.package_name};

import java.util.Collections;
import java.util.LinkedHashMap;
import java.util.Map;

public final class ApiDefinition {{
    private final String obfuscatedUri;
    private final ApiProtocol protocol;
    private final Map<String, String> defaultHeaders;
    private final String responseCodeKey;
    private final String responseMsgKey;
    private final String responseDataKey;

    public ApiDefinition(String obfuscatedUri, ApiProtocol protocol, Map<String, String> defaultHeaders,
                         String responseCodeKey, String responseMsgKey, String responseDataKey) {{
        this.obfuscatedUri = obfuscatedUri;
        this.protocol = protocol;
        this.defaultHeaders = Collections.unmodifiableMap(new LinkedHashMap<>(defaultHeaders));
        this.responseCodeKey = responseCodeKey;
        this.responseMsgKey = responseMsgKey;
        this.responseDataKey = responseDataKey;
    }}

    public String getObfuscatedUri() {{ return obfuscatedUri; }}
    public ApiProtocol getProtocol() {{ return protocol; }}
    public Map<String, String> getDefaultHeaders() {{ return defaultHeaders; }}
    public String getResponseCodeKey() {{ return responseCodeKey; }}
    public String getResponseMsgKey() {{ return responseMsgKey; }}
    public String getResponseDataKey() {{ return responseDataKey; }}
}}
"""


def java_base_response(c: SdkGenerateConfig) -> str:
    return f"""package {c.package_name};

public final class BaseResponse<T> {{
    private final String code;
    private final String msg;
    private final T data;

    public BaseResponse(String code, String msg, T data) {{
        this.code = code;
        this.msg = msg;
        this.data = data;
    }}

    public String getCode() {{ return code; }}
    public String getMsg() {{ return msg; }}
    public T getData() {{ return data; }}
}}
"""


def java_sdk_exceptions(c: SdkGenerateConfig) -> str:
    return f"""package {c.package_name};

class SdkException extends RuntimeException {{
    public SdkException(String message) {{ super(message); }}
    public SdkException(String message, Throwable cause) {{ super(message, cause); }}
}}

class SdkDecodeException extends SdkException {{
    public SdkDecodeException(String message) {{ super(message); }}
    public SdkDecodeException(String message, Throwable cause) {{ super(message, cause); }}
}}

class SdkBusinessException extends SdkException {{
    private final String code;
    private final String businessMessage;

    public SdkBusinessException(String code, String message) {{
        super(message);
        this.code = code;
        this.businessMessage = message;
    }}

    public String getCode() {{ return code; }}
    public String getBusinessMessage() {{ return businessMessage; }}
}}

class SdkHttpException extends SdkException {{
    private final int statusCode;
    private final byte[] responseBody;

    public SdkHttpException(int statusCode, byte[] responseBody) {{
        super("HTTP request failed: " + statusCode);
        this.statusCode = statusCode;
        this.responseBody = responseBody == null ? new byte[0] : responseBody;
    }}

    public int getStatusCode() {{ return statusCode; }}
    public byte[] getResponseBody() {{ return responseBody; }}
}}
"""


def java_json_codec(c: SdkGenerateConfig) -> str:
    return f"""package {c.package_name};

import com.google.gson.Gson;
import com.google.gson.reflect.TypeToken;
import java.lang.reflect.Type;
import java.nio.charset.StandardCharsets;
import java.util.Map;

public interface JsonCodec {{
    byte[] toJsonBytes(Object value);
    Map<String, Object> fromJson(String json);
}}

final class GsonJsonCodec implements JsonCodec {{
    private static final Type MAP_TYPE = new TypeToken<Map<String, Object>>() {{}}.getType();
    private final Gson gson = new Gson();

    public byte[] toJsonBytes(Object value) {{
        return gson.toJson(value).getBytes(StandardCharsets.UTF_8);
    }}

    public Map<String, Object> fromJson(String json) {{
        return gson.fromJson(json, MAP_TYPE);
    }}
}}
"""


def java_http_request(c: SdkGenerateConfig) -> str:
    return f"""package {c.package_name};

import java.util.Collections;
import java.util.LinkedHashMap;
import java.util.Map;

public final class HttpRequest {{
    private final String url;
    private final String method;
    private final Map<String, String> headers;
    private final byte[] body;

    public HttpRequest(String url, Map<String, String> headers, byte[] body) {{
        this(url, "POST", headers, body);
    }}

    public HttpRequest(String url, String method, Map<String, String> headers, byte[] body) {{
        this.url = url;
        this.method = method;
        this.headers = Collections.unmodifiableMap(new LinkedHashMap<>(headers));
        this.body = body == null ? new byte[0] : body;
    }}

    public String getUrl() {{ return url; }}
    public String getMethod() {{ return method; }}
    public Map<String, String> getHeaders() {{ return headers; }}
    public byte[] getBody() {{ return body; }}
}}
"""


def java_http_response(c: SdkGenerateConfig) -> str:
    return f"""package {c.package_name};

import java.util.Collections;
import java.util.LinkedHashMap;
import java.util.Map;

public final class HttpResponse {{
    private final int statusCode;
    private final Map<String, String> headers;
    private final byte[] body;

    public HttpResponse(int statusCode, Map<String, String> headers, byte[] body) {{
        this.statusCode = statusCode;
        this.headers = Collections.unmodifiableMap(new LinkedHashMap<>(headers));
        this.body = body == null ? new byte[0] : body;
    }}

    public int getStatusCode() {{ return statusCode; }}
    public Map<String, String> getHeaders() {{ return headers; }}
    public byte[] getBody() {{ return body; }}
}}
"""


def java_http_transport(c: SdkGenerateConfig) -> str:
    return f"""package {c.package_name};

public interface HttpTransport {{
    HttpResponse execute(HttpRequest request) throws Exception;
}}
"""


def java_url_connection_transport(c: SdkGenerateConfig) -> str:
    return f"""package {c.package_name};

import java.io.ByteArrayOutputStream;
import java.io.InputStream;
import java.io.OutputStream;
import java.net.HttpURLConnection;
import java.net.URL;
import java.util.LinkedHashMap;
import java.util.List;
import java.util.Map;

public final class UrlConnectionTransport implements HttpTransport {{
    @Override
    public HttpResponse execute(HttpRequest request) throws Exception {{
        HttpURLConnection connection = (HttpURLConnection) new URL(request.getUrl()).openConnection();
        connection.setRequestMethod(request.getMethod());
        connection.setDoOutput(true);
        for (Map.Entry<String, String> header : request.getHeaders().entrySet()) {{
            connection.setRequestProperty(header.getKey(), header.getValue());
        }}
        try (OutputStream output = connection.getOutputStream()) {{
            output.write(request.getBody());
        }}
        int statusCode = connection.getResponseCode();
        InputStream stream = statusCode >= 400 ? connection.getErrorStream() : connection.getInputStream();
        byte[] body = readAll(stream);
        Map<String, String> headers = new LinkedHashMap<>();
        for (Map.Entry<String, List<String>> entry : connection.getHeaderFields().entrySet()) {{
            if (entry.getKey() != null && entry.getValue() != null && !entry.getValue().isEmpty()) {{
                headers.put(entry.getKey(), entry.getValue().get(0));
            }}
        }}
        return new HttpResponse(statusCode, headers, body);
    }}

    private byte[] readAll(InputStream stream) throws Exception {{
        if (stream == null) return new byte[0];
        ByteArrayOutputStream output = new ByteArrayOutputStream();
        byte[] buffer = new byte[8192];
        int read;
        while ((read = stream.read(buffer)) >= 0) {{
            output.write(buffer, 0, read);
        }}
        return output.toByteArray();
    }}
}}
"""


def java_request_customization_processors(c: SdkGenerateConfig) -> str:
    return f"""package {c.package_name};

import java.util.Map;

public final class RequestCustomizationProcessor {{
    public void applyBeforeCryptoContentType(Map<String, String> headers, String headerName, String contentType) {{
        if (headerName != null && !headerName.isEmpty() && contentType != null && !contentType.isEmpty()) {{
            headers.put(headerName, contentType);
        }}
    }}

    public void applyCustomizationHeader(Map<String, String> headers, String headerName, String uri, Map<String, String> valueByUri) {{
        if (headerName == null || headerName.isEmpty() || valueByUri == null) return;
        String value = valueByUri.get(uri);
        if (value != null && !value.isEmpty()) headers.put(headerName, value);
    }}
}}
"""


def java_header_value_mixer(c: SdkGenerateConfig) -> str:
    return f"""package {c.package_name};

import java.util.Map;
import java.util.Set;

public final class HeaderValueMixer {{
    public void applyHeaderValueMix(Map<String, String> headers, Set<String> headerNames, String srcChars, String mapChars) {{
        if (headers == null || headerNames == null || srcChars == null || mapChars == null || srcChars.isEmpty()) return;
        for (Map.Entry<String, String> entry : headers.entrySet()) {{
            if ("{UNRESOLVED_HEADER_VALUE}".equals(entry.getValue())) continue;
            if (headerNames.stream().anyMatch(name -> name.equalsIgnoreCase(entry.getKey()))) {{
                entry.setValue(mix(entry.getValue(), srcChars, mapChars));
            }}
        }}
    }}

    private String mix(String value, String srcChars, String mapChars) {{
        StringBuilder builder = new StringBuilder(value.length());
        for (int i = 0; i < value.length(); i++) {{
            char ch = value.charAt(i);
            int index = srcChars.indexOf(ch);
            builder.append(index >= 0 && index < mapChars.length() ? mapChars.charAt(index) : ch);
        }}
        return builder.toString();
    }}
}}
"""


def java_request_body_gzip_processor(c: SdkGenerateConfig) -> str:
    return f"""package {c.package_name};

import java.io.ByteArrayOutputStream;
import java.util.zip.GZIPOutputStream;

public final class RequestBodyGzipProcessor {{
    public byte[] gzip(byte[] input) {{
        try {{
            ByteArrayOutputStream output = new ByteArrayOutputStream();
            try (GZIPOutputStream gzip = new GZIPOutputStream(output)) {{ gzip.write(input); }}
            return output.toByteArray();
        }} catch (Exception e) {{
            throw new SdkException("Unable to gzip request body", e);
        }}
    }}
}}
"""


def java_response_body_gzip_processor(c: SdkGenerateConfig) -> str:
    return f"""package {c.package_name};

import java.io.ByteArrayInputStream;
import java.io.ByteArrayOutputStream;
import java.util.zip.GZIPInputStream;

public final class ResponseBodyGzipProcessor {{
    public byte[] ungzip(byte[] input) {{
        try {{
            ByteArrayOutputStream output = new ByteArrayOutputStream();
            try (GZIPInputStream gzip = new GZIPInputStream(new ByteArrayInputStream(input))) {{
                byte[] buffer = new byte[8192];
                int read;
                while ((read = gzip.read(buffer)) >= 0) output.write(buffer, 0, read);
            }}
            return output.toByteArray();
        }} catch (Exception e) {{
            throw new SdkException("Unable to ungzip response body", e);
        }}
    }}
}}
"""


def java_integrity_signer_runtime(c: SdkGenerateConfig) -> str:
    if getattr(c, "_has_integrity", False):
        return ApiSdkGeneratorClient._java_integrity_signer_content(c)
    return f"""package {c.package_name};

public final class IntegritySigner {{
    public String sign(byte[] data) {{ return ""; }}
    public String sign(byte[] data, String secret) {{ return ""; }}
}}
"""


def _java_sdk_algorithm_header_lines(c: SdkGenerateConfig) -> str:
    lines = []
    algorithms = set(getattr(c, "_crypto_algorithms", []) or [])
    if "xor" in algorithms:
        lines.append("        headers.put(SdkRequestEncryptionConfig.XOR_KEY_HEADER, SdkRequestEncryptionConfig.XOR_KEY);")
    if "caesar" in algorithms:
        lines.append("        headers.put(SdkRequestEncryptionConfig.CAESAR_SHIFT_HEADER, String.valueOf(SdkRequestEncryptionConfig.CAESAR_SHIFT));")
    if "vigenere" in algorithms:
        lines.append("        headers.put(SdkRequestEncryptionConfig.VIGENERE_KEY_HEADER, SdkRequestEncryptionConfig.VIGENERE_KEY);")
    return "\n".join(lines)


def _java_sdk_mix_lines(c: SdkGenerateConfig) -> str:
    if not getattr(c, "_has_header_value_mix", False):
        return ""
    return """
        headerValueMixer.applyHeaderValueMix(
                headers,
                new java.util.LinkedHashSet<>(SdkRequestEncryptionConfig.HEADER_VALUE_MIX_OBFUSCATED_KEYS),
                SdkRequestEncryptionConfig.HEADER_VALUE_MIX_SRC_CHARS,
                SdkRequestEncryptionConfig.HEADER_VALUE_MIX_MAP_CHARS
        );
""".rstrip()


def _sdk_crypto_components(c: SdkGenerateConfig):
    return (
        ("CryptoPipeline", "cryptoPipeline", bool(getattr(c, "_crypto_algorithms", None))),
        ("IntegritySigner", "integritySigner", getattr(c, "_has_integrity", False)),
        ("HeaderValueMixer", "headerValueMixer", getattr(c, "_has_header_value_mix", False)),
    )


def _java_sdk_integrity_lines(c: SdkGenerateConfig, body: str) -> str:
    if not getattr(c, "_has_integrity", False):
        return ""
    return ("        headers.put(SdkRequestEncryptionConfig.INTEGRITY_SIGN_HEADER,\n"
            f"                integritySigner.sign({body}));\n")


def java_sdk_api_client_runtime(c: SdkGenerateConfig) -> str:
    optional_blocks = "\n".join(block for block in [_java_sdk_algorithm_header_lines(c), _java_sdk_mix_lines(c)] if block)
    if optional_blocks:
        optional_blocks += "\n"
    crypto = [(name, variable) for name, variable, enabled in _sdk_crypto_components(c) if enabled]
    fields = "".join(f"    private final {name} {variable};\n" for name, variable in crypto)
    parameters = "".join(f"                        {name} {variable},\n" for name, variable in crypto)
    initializers = "".join(f"        this.{variable} = {variable};\n" for _, variable in crypto)
    arguments = "".join(f"{variable}, " for _, variable in crypto)
    before_encrypt = getattr(c, "_integrity_before_encrypt", False)
    signed_plain = _java_sdk_integrity_lines(c, "rawRequestBody") if before_encrypt else ""
    signed_encrypted = _java_sdk_integrity_lines(c, "requestBody") if not before_encrypt else ""
    encrypted = bool(getattr(c, "_crypto_algorithms", None))
    request_body = "cryptoPipeline.encrypt(rawRequestBody)" if encrypted else "rawRequestBody"
    response_body = "cryptoPipeline.decrypt(responseBody, httpResponse.getHeaders())" if encrypted else "responseBody"
    content_type = '"application/octet-stream"' if encrypted else "beforeCryptoContentType"
    return f"""package {c.package_name};

import {c.package_name}.generated.SdkRequestCustomizationConfig;
import {c.package_name}.generated.SdkRequestEncryptionConfig;
import java.io.ByteArrayOutputStream;
import java.io.File;
import java.io.FileInputStream;
import java.nio.charset.StandardCharsets;
import java.util.LinkedHashMap;
import java.util.Map;

public final class SdkApiClient {{
    private final String baseUrl;
    private final HttpTransport transport;
    private final JsonCodec jsonCodec;
{fields}    private final RequestBodyGzipProcessor requestBodyGzipProcessor;
    private final ResponseBodyGzipProcessor responseBodyGzipProcessor;
    private final RequestCustomizationProcessor customizationProcessor;
    private final SdkApiLogger apiLogger;
    private volatile RequestHeadersProvider requestHeadersProvider = java.util.Collections::emptyMap;

    public interface RequestHeadersProvider {{ Map<String, String> get(); }}

    public void setRequestHeadersProvider(RequestHeadersProvider provider) {{
        requestHeadersProvider = provider == null ? java.util.Collections::emptyMap : provider;
    }}

    private Map<String, String> mergeRequestHeaders(Map<String, String> defaults) {{
        Map<String, String> headers = new LinkedHashMap<>();
        mergeHeaderValues(headers, defaults, false);
        mergeHeaderValues(headers, {c.package_name}.generated.SdkDefaultHeaders.appHeaders(), false);
        Map<String, String> dynamicHeaders = requestHeadersProvider.get();
        mergeHeaderValues(headers, dynamicHeaders, true);
        return headers;
    }}

    private void mergeHeaderValues(Map<String, String> headers, Map<String, String> values, boolean dynamic) {{
        if (values == null) return;
        for (Map.Entry<String, String> entry : values.entrySet()) {{
            String key = entry.getKey();
            String value = entry.getValue();
            if (key == null || value == null) continue;
            boolean auth = key.equalsIgnoreCase("Authorization") || key.equalsIgnoreCase(
                    {c.package_name}.generated.SdkDefaultHeaders.AUTHORIZATION_HEADER_NAME);
            if (auth && (!dynamic || value.trim().isEmpty())) continue;
            headers.keySet().removeIf(existing -> existing.equalsIgnoreCase(key));
            headers.put(key, value);
        }}
    }}

    public interface RequestEncoder<Req> {{ Object encode(Req request); }}
    public interface ResponseDecoder<Resp> {{ Resp decode(Object data) throws Exception; }}
    public interface BinaryRequestEncoder<Req> {{ byte[] encode(Req request) throws Exception; }}
    public interface BinaryResponseDecoder<Resp> {{ Resp decode(byte[] data) throws Exception; }}

    public SdkApiClient(String baseUrl, HttpTransport transport, JsonCodec jsonCodec,
{parameters}                        RequestBodyGzipProcessor requestBodyGzipProcessor,
                        ResponseBodyGzipProcessor responseBodyGzipProcessor,
                        RequestCustomizationProcessor customizationProcessor,
                        SdkApiLoggingConfig loggingConfig) {{
        this(baseUrl, transport, jsonCodec, {arguments}requestBodyGzipProcessor,
             responseBodyGzipProcessor, customizationProcessor, loggingConfig, null);
    }}

    public SdkApiClient(String baseUrl, HttpTransport transport, JsonCodec jsonCodec,
{parameters}                        RequestBodyGzipProcessor requestBodyGzipProcessor,
                        ResponseBodyGzipProcessor responseBodyGzipProcessor,
                        RequestCustomizationProcessor customizationProcessor,
                        SdkApiLoggingConfig loggingConfig, RequestHeadersProvider requestHeadersProvider) {{
        setRequestHeadersProvider(requestHeadersProvider);
        this.baseUrl = baseUrl;
        this.transport = transport;
        this.jsonCodec = jsonCodec;
{initializers}        this.requestBodyGzipProcessor = requestBodyGzipProcessor;
        this.responseBodyGzipProcessor = responseBodyGzipProcessor;
        this.customizationProcessor = customizationProcessor;
        this.apiLogger = new SdkApiLogger(loggingConfig == null ? new SdkApiLoggingConfig() : loggingConfig);
    }}

    public <Req, Resp> Resp call(ApiDefinition api, Req request, RequestEncoder<Req> requestEncoder,
                                 ResponseDecoder<Resp> responseDecoder) throws Exception {{
        Object encodedValue = requestEncoder.encode(request);
        apiLogger.logCallStart(api);
        apiLogger.logRequestData(api, encodedValue);
        byte[] rawRequestBody = jsonCodec.toJsonBytes(encodedValue);
        byte[] responseBytes = executeEncoded(api, rawRequestBody, "application/json");
        return decodeEnvelope(api, responseBytes, responseDecoder);
    }}

    public <Req> byte[] callRawBinary(ApiDefinition api, Req request, RequestEncoder<Req> requestEncoder) throws Exception {{
        Object encodedValue = requestEncoder.encode(request);
        apiLogger.logCallStart(api);
        apiLogger.logRequestData(api, encodedValue);
        byte[] rawRequestBody = jsonCodec.toJsonBytes(encodedValue);
        return executeEncoded(api, rawRequestBody, "application/json");
    }}

    public <Req, Resp> Resp callProtobuf(ApiDefinition api, Req request, BinaryRequestEncoder<Req> requestEncoder,
                                         BinaryResponseDecoder<Resp> responseDecoder) throws Exception {{
        apiLogger.logCallStart(api);
        byte[] responseBytes = executeEncoded(api, requestEncoder.encode(request), "application/x-protobuf");
        return responseDecoder.decode(responseBytes);
    }}

    public void logProtobufResponse(ApiDefinition api, java.util.function.Supplier<Map<String, Object>> decoded) {{
        apiLogger.logProtobufResponse(api, decoded);
    }}

    public <Resp> Resp callMultipart(ApiDefinition api, File file, String fileFieldName, Map<String, Object> fields,
                                     ResponseDecoder<Resp> responseDecoder) throws Exception {{
        if (file == null) throw new IllegalArgumentException("multipart file is required");
        return callMultipart(api, fileFieldName, readFile(file), file.getName(), stringifyFields(fields), responseDecoder);
    }}

    public <Resp> Resp callMultipart(ApiDefinition api, String fileFieldName, byte[] fileBytes, String fileName,
                                     Map<String, String> formFields, ResponseDecoder<Resp> responseDecoder) throws Exception {{
        apiLogger.logCallStart(api);
        apiLogger.logRequestData(api, formFields);
        String boundary = "----SdkMultipartBoundary" + Long.toHexString(System.currentTimeMillis());
        byte[] rawRequestBody = encodeMultipartBody(boundary, fileFieldName, fileBytes, fileName, formFields);
        byte[] responseBytes = executeEncoded(api, rawRequestBody, "multipart/form-data; boundary=" + boundary);
        return decodeEnvelope(api, responseBytes, responseDecoder);
    }}

    private byte[] executeEncoded(ApiDefinition api, byte[] rawRequestBody, String beforeCryptoContentType) throws Exception {{
        apiLogger.logRawRequestBody(api, "beforeCrypto", rawRequestBody);
        Map<String, String> headers = mergeRequestHeaders(api.getDefaultHeaders());
        customizationProcessor.applyBeforeCryptoContentType(headers,
                SdkRequestCustomizationConfig.BEFORE_CRYPTO_CONTENT_TYPE_HEADER_NAME,
                beforeCryptoContentType);
{optional_blocks}        customizationProcessor.applyCustomizationHeader(headers,
                SdkRequestCustomizationConfig.CUSTOMIZATION_HEADER_NAME,
                api.getObfuscatedUri(),
                SdkRequestCustomizationConfig.CUSTOMIZATION_HEADER_VALUE_BY_URI);

{signed_plain}        byte[] requestBody = {request_body};
{signed_encrypted}        if (SdkRequestCustomizationConfig.REQUEST_GZIP_URIS.contains(api.getObfuscatedUri())) {{
            requestBody = requestBodyGzipProcessor.gzip(requestBody);
        }}
        headers.put("Content-Type", {content_type});

        String requestUrl = buildUrl(api.getObfuscatedUri());
        apiLogger.logNetworkRequest(api, requestUrl, headers, requestBody);
        HttpResponse httpResponse = transport.execute(new HttpRequest(requestUrl, headers, requestBody));
        apiLogger.logNetworkResponse(api, httpResponse.getHeaders(), httpResponse.getBody());

        if (httpResponse.getStatusCode() < 200 || httpResponse.getStatusCode() > 299) {{
            throw new SdkHttpException(httpResponse.getStatusCode(), httpResponse.getBody());
        }}

        byte[] responseBody = httpResponse.getBody();
        if (SdkRequestCustomizationConfig.RESPONSE_GZIP_URIS.contains(api.getObfuscatedUri())) {{
            responseBody = responseBodyGzipProcessor.ungzip(responseBody);
        }}
        byte[] decoded = {response_body};
        apiLogger.logDecodedResponseBody(api, decoded);
        return decoded;
    }}

    private <Resp> Resp decodeEnvelope(ApiDefinition api, byte[] responseBytes, ResponseDecoder<Resp> responseDecoder) throws Exception {{
        Map<String, Object> envelopeMap = jsonCodec.fromJson(new String(responseBytes, StandardCharsets.UTF_8));
        apiLogger.logResponseEnvelope(api, envelopeMap);
        Object codeValue = envelopeMap.get(api.getResponseCodeKey());
        Object msgValue = envelopeMap.get(api.getResponseMsgKey());
        String code = codeValue == null ? "" : String.valueOf(codeValue);
        String msg = msgValue == null ? "" : String.valueOf(msgValue);
        if (!"0000".equals(code)) throw new SdkBusinessException(code, msg);
        return responseDecoder.decode(envelopeMap.get(api.getResponseDataKey()));
    }}

    private String buildUrl(String obfuscatedUri) {{
        return baseUrl.replaceAll("/+$", "") + "/" + obfuscatedUri.replaceAll("^/+", "");
    }}

    private Map<String, String> stringifyFields(Map<String, Object> fields) {{
        Map<String, String> result = new LinkedHashMap<>();
        if (fields == null) return result;
        for (Map.Entry<String, Object> entry : fields.entrySet()) {{
            if (entry.getValue() != null) result.put(entry.getKey(), String.valueOf(entry.getValue()));
        }}
        return result;
    }}

    private byte[] readFile(File file) throws Exception {{
        ByteArrayOutputStream output = new ByteArrayOutputStream();
        try (FileInputStream input = new FileInputStream(file)) {{
            byte[] buffer = new byte[8192];
            int read;
            while ((read = input.read(buffer)) >= 0) output.write(buffer, 0, read);
        }}
        return output.toByteArray();
    }}

    private byte[] encodeMultipartBody(String boundary, String fileFieldName, byte[] fileBytes, String fileName,
                                       Map<String, String> fields) throws Exception {{
        ByteArrayOutputStream output = new ByteArrayOutputStream();
        for (Map.Entry<String, String> field : fields.entrySet()) {{
            writeAscii(output, "--" + boundary + "\\r\\n");
            writeAscii(output, "Content-Disposition: form-data; name=\\\"" + field.getKey() + "\\\"\\r\\n\\r\\n");
            writeAscii(output, field.getValue() == null ? "" : field.getValue());
            writeAscii(output, "\\r\\n");
        }}
        writeAscii(output, "--" + boundary + "\\r\\n");
        writeAscii(output, "Content-Disposition: form-data; name=\\\"" + fileFieldName + "\\\"; filename=\\\"" + fileName + "\\\"\\r\\n");
        writeAscii(output, "Content-Type: application/octet-stream\\r\\n\\r\\n");
        output.write(fileBytes == null ? new byte[0] : fileBytes);
        writeAscii(output, "\\r\\n--" + boundary + "--\\r\\n");
        return output.toByteArray();
    }}

    private void writeAscii(ByteArrayOutputStream output, String value) throws Exception {{
        output.write(value.getBytes(StandardCharsets.UTF_8));
    }}
}}
"""


def java_network_utils(c: SdkGenerateConfig) -> str:
    return f"""package {c.package_name};

public final class NetworkUtils {{
    private NetworkUtils() {{}}

    public static {c.sdk_name} createDefaultSdk() {{
        return {c.sdk_name}.create();
    }}
}}
"""


def java_sdk_entry_runtime(c: SdkGenerateConfig) -> str:
    instances = "".join(f"                new {name}(),\n" for name, _, enabled in _sdk_crypto_components(c) if enabled)
    return f"""package {c.package_name};

public final class {c.sdk_name} {{
    private final SdkApiClient apiClient;

    public {c.sdk_name}(SdkApiClient apiClient) {{
        this.apiClient = apiClient;
    }}

    public SdkApiClient getApiClient() {{ return apiClient; }}

    public static {c.sdk_name} create() {{
        return create("{esc(c.base_url_placeholder)}", new UrlConnectionTransport(), new SdkApiLoggingConfig());
    }}

    public static {c.sdk_name} create(SdkApiLoggingConfig loggingConfig) {{
        return create("{esc(c.base_url_placeholder)}", new UrlConnectionTransport(), loggingConfig);
    }}

    public static {c.sdk_name} create(String baseUrl, HttpTransport transport, SdkApiLoggingConfig loggingConfig) {{
        return create(baseUrl, transport, loggingConfig, null);
    }}

    public static {c.sdk_name} create(SdkApiClient.RequestHeadersProvider requestHeadersProvider) {{
        return create("{esc(c.base_url_placeholder)}", new UrlConnectionTransport(), new SdkApiLoggingConfig(), requestHeadersProvider);
    }}

    public static {c.sdk_name} create(String baseUrl, HttpTransport transport, SdkApiLoggingConfig loggingConfig,
                                     SdkApiClient.RequestHeadersProvider requestHeadersProvider) {{
        SdkApiClient client = new SdkApiClient(
                baseUrl,
                transport,
                new GsonJsonCodec(),
{instances}                new RequestBodyGzipProcessor(),
                new ResponseBodyGzipProcessor(),
                new RequestCustomizationProcessor(),
                loggingConfig
        );
        client.setRequestHeadersProvider(requestHeadersProvider);
        return new {c.sdk_name}(client);
    }}
}}
"""


def dart_runtime_files(api_doc: Dict[str, Any], c: SdkGenerateConfig) -> List[Dict[str, str]]:
    sdk_file = to_snake(c.sdk_name)
    files = [
        {"path": "lib/api_protocol.dart", "content": dart_api_protocol_runtime(c)},
        {"path": "lib/api_definition.dart", "content": dart_api_definition_runtime()},
        {"path": "lib/base_response.dart", "content": dart_base_response()},
        {"path": "lib/sdk_exceptions.dart", "content": dart_sdk_exceptions()},
        {"path": "lib/json_codec.dart", "content": dart_json_codec()},
        {"path": "lib/http_transport.dart", "content": dart_http_transport()},
        {"path": "lib/dart_io_transport.dart", "content": dart_io_transport()},
        {"path": "lib/request_customization_processors.dart", "content": dart_request_customization_processors()},
        {"path": "lib/body_gzip_processors.dart", "content": dart_body_gzip_processors()},
        {"path": "lib/sdk_api_client.dart", "content": dart_sdk_api_client_runtime(c)},
        {"path": f"lib/{sdk_file}.dart", "content": dart_sdk_entry_runtime(c)},
    ]
    implementations = (ApiSdkGeneratorClient._dart_crypto_pipeline_content, dart_integrity_signer_runtime,
                       lambda _: dart_header_value_mixer())
    for (name, _, enabled), implementation in zip(_sdk_crypto_components(c), implementations):
        if enabled:
            files.append({"path": f"lib/{to_snake(name)}.dart", "content": implementation(c)})
    if getattr(c, "_crypto_algorithms", None):
        files.append({"path": "lib/crypto_processor.dart", "content": ApiSdkGeneratorClient._dart_crypto_processor_content(c)})
    return files


def dart_api_protocol_runtime(c: SdkGenerateConfig) -> str:
    protocols = getattr(c, "_protocols", None) or ["JSON"]
    return "enum ApiProtocol { " + ", ".join(_dart_protocol_token(p) for p in protocols) + " }\n"


def dart_api_definition_runtime() -> str:
    return """import 'api_protocol.dart';

class ApiDefinition {
  const ApiDefinition({
    required this.obfuscatedUri,
    required this.protocol,
    required this.defaultHeaders,
    required this.responseCodeKey,
    required this.responseMsgKey,
    required this.responseDataKey,
  });

  final String obfuscatedUri;
  final ApiProtocol protocol;
  final Map<String, String> defaultHeaders;
  final String responseCodeKey;
  final String responseMsgKey;
  final String responseDataKey;
}
"""


def dart_base_response() -> str:
    return """class BaseResponse<T> {
  const BaseResponse({required this.code, required this.msg, this.data});

  final String code;
  final String msg;
  final T? data;
}
"""


def dart_sdk_exceptions() -> str:
    return """class SdkException implements Exception {
  const SdkException(this.message, [this.cause]);
  final String message;
  final Object? cause;
  @override
  String toString() => cause == null ? 'SdkException: $message' : 'SdkException: $message, cause=$cause';
}

class SdkDecodeException extends SdkException {
  const SdkDecodeException(super.message, [super.cause]);
}

class SdkBusinessException extends SdkException {
  const SdkBusinessException(this.code, String message) : super(message);
  final String code;
}

class SdkHttpException extends SdkException {
  const SdkHttpException(this.statusCode, this.responseBody, {
    String message = 'HTTP request failed',
    this.code,
    this.decodedResponseBody,
    Object? cause,
  }) : super(message, cause);
  final int statusCode;
  final List<int> responseBody;
  final String? code;
  final List<int>? decodedResponseBody;

  @override
  String toString() => 'SdkHttpException: HTTP $statusCode: $message';
}
"""


def dart_json_codec() -> str:
    return """import 'dart:convert' as convert;
import 'dart:typed_data';

import 'sdk_exceptions.dart';

class JsonCodec {
  const JsonCodec();

  Uint8List toJsonBytes(Object? value) => Uint8List.fromList(convert.utf8.encode(convert.jsonEncode(value)));

  Map<String, dynamic> fromJson(String value) {
    final decoded = convert.jsonDecode(value);
    if (decoded is Map<String, dynamic>) return decoded;
    if (decoded is Map) return decoded.map((key, item) => MapEntry(key.toString(), item));
    throw const SdkDecodeException('JSON value is not an object');
  }
}
"""


def dart_http_transport() -> str:
    return """import 'dart:typed_data';

class HttpRequest {
  const HttpRequest({required this.url, required this.headers, required this.body, this.method = 'POST'});

  final String url;
  final String method;
  final Map<String, String> headers;
  final Uint8List body;
}

class HttpResponse {
  const HttpResponse({required this.statusCode, required this.headers, required this.body});

  final int statusCode;
  final Map<String, String> headers;
  final Uint8List body;
}

abstract class HttpTransport {
  Future<HttpResponse> execute(HttpRequest request);
}
"""


def dart_io_transport() -> str:
    return """import 'dart:io';
import 'dart:typed_data';

import 'http_transport.dart';

class DartIoTransport implements HttpTransport {
  const DartIoTransport();

  @override
  Future<HttpResponse> execute(HttpRequest request) async {
    final uri = Uri.parse(request.url);
    final client = HttpClient();
    try {
      final httpRequest = await client.openUrl(request.method, uri);
      request.headers.forEach(httpRequest.headers.set);
      httpRequest.add(request.body);
      final httpResponse = await httpRequest.close();
      final chunks = <int>[];
      await for (final chunk in httpResponse) {
        chunks.addAll(chunk);
      }
      final headers = <String, String>{};
      httpResponse.headers.forEach((name, values) => headers[name] = values.isEmpty ? '' : values.first);
      return HttpResponse(statusCode: httpResponse.statusCode, headers: headers, body: Uint8List.fromList(chunks));
    } finally {
      client.close(force: true);
    }
  }
}
"""


def dart_request_customization_processors() -> str:
    return """class RequestCustomizationProcessor {
  const RequestCustomizationProcessor();

  void applyBeforeCryptoContentType(Map<String, String> headers, String headerName, String contentType) {
    if (headerName.isNotEmpty && contentType.isNotEmpty) headers[headerName] = contentType;
  }

  void applyCustomizationHeader(Map<String, String> headers, String headerName, String uri, Map<String, String> valueByUri) {
    final value = valueByUri[uri];
    if (headerName.isNotEmpty && value != null && value.isNotEmpty) headers[headerName] = value;
  }
}
"""


def dart_header_value_mixer() -> str:
    return f"""class HeaderValueMixer {{
  const HeaderValueMixer();

  void applyHeaderValueMix(Map<String, String> headers, Set<String> headerNames, String srcChars, String mapChars) {{
    if (srcChars.isEmpty) return;
    for (final name in headers.keys.toList()) {{
      final value = headers[name]!;
      if (value == '{UNRESOLVED_HEADER_VALUE}') continue;
      if (headerNames.any((expected) => expected.toLowerCase() == name.toLowerCase())) {{
        headers[name] = _mix(value, srcChars, mapChars);
      }}
    }}
  }}

  String _mix(String value, String srcChars, String mapChars) {{
    final buffer = StringBuffer();
    for (final codePoint in value.runes) {{
      final char = String.fromCharCode(codePoint);
      final index = srcChars.indexOf(char);
      buffer.write(index >= 0 && index < mapChars.length ? mapChars[index] : char);
    }}
    return buffer.toString();
  }}
}}
"""


def dart_body_gzip_processors() -> str:
    return """import 'dart:io';
import 'dart:typed_data';

class RequestBodyGzipProcessor {
  const RequestBodyGzipProcessor();
  Uint8List gzip(Uint8List input) => Uint8List.fromList(GZipCodec().encode(input));
}

class ResponseBodyGzipProcessor {
  const ResponseBodyGzipProcessor();
  Uint8List ungzip(Uint8List input) => Uint8List.fromList(GZipCodec().decode(input));
}
"""


def dart_integrity_signer_runtime(c: SdkGenerateConfig) -> str:
    if getattr(c, "_has_integrity", False):
        return ApiSdkGeneratorClient._dart_integrity_signer_content(c)
    return """import 'dart:typed_data';

class IntegritySigner {
  const IntegritySigner([String? defaultSecret]);
  String sign(Uint8List data, [String? secret]) => '';
}
"""


def _dart_sdk_algorithm_header_lines(c: SdkGenerateConfig) -> str:
    algorithms = set(getattr(c, "_crypto_algorithms", []) or [])
    lines = []
    if "xor" in algorithms:
        lines.append("    headers[SdkRequestEncryptionConfig.xorKeyHeader] = SdkRequestEncryptionConfig.xorKey;")
    if "caesar" in algorithms:
        lines.append("    headers[SdkRequestEncryptionConfig.caesarShiftHeader] = SdkRequestEncryptionConfig.caesarShift.toString();")
    if "vigenere" in algorithms:
        lines.append("    headers[SdkRequestEncryptionConfig.vigenereKeyHeader] = SdkRequestEncryptionConfig.vigenereKey;")
    return "\n".join(lines)


def _dart_sdk_mix_lines(c: SdkGenerateConfig) -> str:
    if not getattr(c, "_has_header_value_mix", False):
        return ""
    return """
    headerValueMixer.applyHeaderValueMix(
      headers,
      SdkRequestEncryptionConfig.headerValueMixObfuscatedKeys.toSet(),
      SdkRequestEncryptionConfig.headerValueMixSrcChars,
      SdkRequestEncryptionConfig.headerValueMixMapChars,
    );
""".rstrip()


def _dart_sdk_integrity_lines(c: SdkGenerateConfig) -> str:
    if not getattr(c, "_has_integrity", False):
        return ""
    sign_body = "rawRequestBody" if getattr(c, "_integrity_before_encrypt", False) else "requestBody"
    return f"""
    headers[SdkRequestEncryptionConfig.integritySignHeader] = integritySigner.sign({sign_body}, SdkRequestEncryptionConfig.integrityKey);
""".rstrip()


def dart_sdk_api_client_runtime(c: SdkGenerateConfig) -> str:
    optional_blocks = "\n".join(block for block in [_dart_sdk_algorithm_header_lines(c), _dart_sdk_mix_lines(c)] if block)
    if optional_blocks:
        optional_blocks += "\n"
    integrity_lines = _dart_sdk_integrity_lines(c)
    if integrity_lines:
        integrity_lines += "\n"
    crypto = [(name, variable) for name, variable, enabled in _sdk_crypto_components(c) if enabled]
    imports = "".join(f"import '{to_snake(name)}.dart';\n" for name, _ in crypto)
    parameters = "".join(f"    this.{variable} = const {name}(),\n" for name, variable in crypto)
    fields = "".join(f"  final {name} {variable};\n" for name, variable in crypto)
    encrypted = bool(getattr(c, "_crypto_algorithms", None))
    request_body = "cryptoPipeline.encrypt(rawRequestBody)" if encrypted else "rawRequestBody"
    response_body = "cryptoPipeline.decrypt(responseBody, httpResponse.headers)" if encrypted else "responseBody"
    content_type = "'application/octet-stream'" if encrypted else "beforeCryptoContentType"
    return f"""import 'dart:convert' as convert;
import 'dart:typed_data';

import 'api_definition.dart';
import 'base_response.dart';
import 'body_gzip_processors.dart';
{imports}import 'generated/sdk_default_headers.dart';
import 'generated/sdk_request_customization_config.dart';
import 'generated/sdk_request_encryption_config.dart';
import 'http_transport.dart';
import 'json_codec.dart';
import 'request_customization_processors.dart';
import 'sdk_api_logger.dart';
import 'sdk_api_logging_config.dart';
import 'sdk_exceptions.dart';

typedef RequestHeadersProvider = Map<String, String> Function();
Map<String, String> emptyRequestHeaders() => const <String, String>{{}};

class SdkApiClient {{
  SdkApiClient({{
    required this.baseUrl,
    required this.transport,
    this.jsonCodec = const JsonCodec(),
{parameters}    this.requestBodyGzipProcessor = const RequestBodyGzipProcessor(),
    this.responseBodyGzipProcessor = const ResponseBodyGzipProcessor(),
    this.customizationProcessor = const RequestCustomizationProcessor(),
    this.loggingConfig = const SdkApiLoggingConfig(),
    this.requestHeadersProvider = emptyRequestHeaders,
  }});

  final String baseUrl;
  final HttpTransport transport;
  final JsonCodec jsonCodec;
{fields}  final RequestBodyGzipProcessor requestBodyGzipProcessor;
  final ResponseBodyGzipProcessor responseBodyGzipProcessor;
  final RequestCustomizationProcessor customizationProcessor;
  final SdkApiLoggingConfig loggingConfig;

  RequestHeadersProvider requestHeadersProvider;

  Map<String, String> _mergeRequestHeaders(Map<String, String> defaults) {{
    final headers = <String, String>{{}};
    void merge(Map<String, String> values, bool dynamic) {{
      for (final entry in values.entries) {{
        final key = entry.key;
        final auth = key.toLowerCase() == 'authorization' || key.toLowerCase() ==
            SdkDefaultHeaders.authorizationHeaderName.toLowerCase();
        if (auth && (!dynamic || entry.value.trim().isEmpty)) continue;
        headers.removeWhere((existing, _) => existing.toLowerCase() == key.toLowerCase());
        headers[key] = entry.value;
      }}
    }}
    merge(defaults, false);
    merge(SdkDefaultHeaders.appHeaders, false);
    final dynamicHeaders = requestHeadersProvider();
    merge(dynamicHeaders, true);
    return headers;
  }}

  SdkApiLogger get apiLogger => SdkApiLogger(loggingConfig);

  Future<Resp> call<Req, Resp>({{
    required ApiDefinition api,
    required Req request,
    required Object? Function(Req) requestEncoder,
    required Resp Function(dynamic) responseDecoder,
  }}) async {{
    final encodedValue = requestEncoder(request);
    apiLogger.logCallStart(api);
    apiLogger.logRequestData(api, encodedValue);
    final rawRequestBody = jsonCodec.toJsonBytes(encodedValue);
    final responseBytes = await _executeEncoded(api, rawRequestBody, 'application/json');
    return _decodeEnvelope(api, responseBytes, responseDecoder);
  }}

  Future<Uint8List> callRawBinary<Req>({{
    required ApiDefinition api,
    required Req request,
    required Object? Function(Req) requestEncoder,
  }}) async {{
    final encodedValue = requestEncoder(request);
    apiLogger.logCallStart(api);
    apiLogger.logRequestData(api, encodedValue);
    final rawRequestBody = jsonCodec.toJsonBytes(encodedValue);
    return _executeEncoded(api, rawRequestBody, 'application/json');
  }}

  Future<Resp> callProtobuf<Req, Resp>({{
    required ApiDefinition api,
    required Req request,
    required Uint8List Function(Req) requestEncoder,
    required Resp Function(Uint8List) responseDecoder,
  }}) async {{
    apiLogger.logCallStart(api);
    final responseBytes = await _executeEncoded(api, requestEncoder(request), 'application/x-protobuf');
    return responseDecoder(responseBytes);
  }}

  void logProtobufResponse(ApiDefinition api, Map<String, dynamic> Function() decoded) {{
    apiLogger.logProtobufResponse(api, decoded);
  }}

  Future<Resp> callMultipart<Resp>({{
    required ApiDefinition api,
    required String fileFieldName,
    required Uint8List fileBytes,
    required String fileName,
    required Map<String, dynamic> formFields,
    required Resp Function(dynamic) responseDecoder,
  }}) async {{
    final stringFields = formFields.map((key, value) => MapEntry(key, value?.toString() ?? ''));
    apiLogger.logCallStart(api);
    apiLogger.logRequestData(api, stringFields);
    final boundary = '----SdkMultipartBoundary${{DateTime.now().microsecondsSinceEpoch.toRadixString(16)}}';
    final rawRequestBody = _encodeMultipartBody(boundary, fileFieldName, fileBytes, fileName, stringFields);
    final responseBytes = await _executeEncoded(api, rawRequestBody, 'multipart/form-data; boundary=$boundary');
    return _decodeEnvelope(api, responseBytes, responseDecoder);
  }}

  Future<Uint8List> _executeEncoded(ApiDefinition api, Uint8List rawRequestBody, String beforeCryptoContentType) async {{
    apiLogger.logRawRequestBody(api, 'beforeCrypto', rawRequestBody);
    final headers = _mergeRequestHeaders(api.defaultHeaders);
    customizationProcessor.applyBeforeCryptoContentType(
      headers,
      SdkRequestCustomizationConfig.beforeCryptoContentTypeHeaderName,
      beforeCryptoContentType,
    );
{optional_blocks}    customizationProcessor.applyCustomizationHeader(
      headers,
      SdkRequestCustomizationConfig.customizationHeaderName,
      api.obfuscatedUri,
      SdkRequestCustomizationConfig.customizationHeaderValueByUri,
    );

    var requestBody = {request_body};
{integrity_lines}    if (SdkRequestCustomizationConfig.requestGzipUris.contains(api.obfuscatedUri)) {{
      requestBody = requestBodyGzipProcessor.gzip(requestBody);
    }}
    headers['Content-Type'] = {content_type};

    final requestUrl = _buildUrl(api.obfuscatedUri);
    apiLogger.logNetworkRequest(api, requestUrl, headers, requestBody);
    final httpResponse = await transport.execute(HttpRequest(url: requestUrl, headers: headers, body: requestBody));
    apiLogger.logNetworkResponse(api, _flattenHeaders(httpResponse.headers), httpResponse.body, statusCode: httpResponse.statusCode);
    final httpFailed = httpResponse.statusCode < 200 || httpResponse.statusCode > 299;
    Uint8List? decoded;
    try {{
      var responseBody = httpResponse.body;
      if (SdkRequestCustomizationConfig.responseGzipUris.contains(api.obfuscatedUri)) {{
        responseBody = responseBodyGzipProcessor.ungzip(responseBody);
      }}
      decoded = {response_body};
      apiLogger.logDecodedResponseBody(api, decoded);
    }} catch (error) {{
      if (!httpFailed) rethrow;
      throw SdkHttpException(httpResponse.statusCode, httpResponse.body,
          decodedResponseBody: decoded, cause: error);
    }}
    if (httpFailed) {{
      String? code;
      String? message;
      Object? decodeError;
      try {{
        final envelope = jsonCodec.fromJson(convert.utf8.decode(decoded));
        apiLogger.logResponseEnvelope(api, envelope);
        code = envelope[api.responseCodeKey]?.toString();
        message = envelope[api.responseMsgKey]?.toString();
      }} catch (error) {{
        decodeError = error;
      }}
      throw SdkHttpException(httpResponse.statusCode, httpResponse.body,
          message: message == null || message.trim().isEmpty ? 'HTTP request failed' : message,
          code: code, decodedResponseBody: decoded, cause: decodeError);
    }}
    return decoded;
  }}

  Resp _decodeEnvelope<Resp>(ApiDefinition api, Uint8List responseBytes, Resp Function(dynamic) responseDecoder) {{
    final responseBody = convert.utf8.decode(responseBytes);
    final envelopeMap = jsonCodec.fromJson(responseBody);
    apiLogger.logResponseEnvelope(api, envelopeMap);
    final code = envelopeMap[api.responseCodeKey]?.toString() ?? '';
    final msg = envelopeMap[api.responseMsgKey]?.toString() ?? '';
    final baseResponse = BaseResponse(code: code, msg: msg, data: envelopeMap[api.responseDataKey]);
    if (baseResponse.code != '0000') throw SdkBusinessException(baseResponse.code, baseResponse.msg);
    return responseDecoder(baseResponse.data);
  }}

  String _buildUrl(String obfuscatedUri) => '${{baseUrl.replaceFirst(RegExp(r'/+$'), '')}}/${{obfuscatedUri.replaceFirst(RegExp(r'^/+'), '')}}';

  Map<String, String> _flattenHeaders(Map<String, String> headers) => headers;

  Uint8List _encodeMultipartBody(String boundary, String fileFieldName, Uint8List fileBytes, String fileName, Map<String, String> fields) {{
    final builder = BytesBuilder();
    void write(String value) => builder.add(convert.utf8.encode(value));
    for (final entry in fields.entries) {{
      write('--$boundary\\r\\n');
      write('Content-Disposition: form-data; name="${{entry.key}}"\\r\\n\\r\\n');
      write(entry.value);
      write('\\r\\n');
    }}
    write('--$boundary\\r\\n');
    write('Content-Disposition: form-data; name="$fileFieldName"; filename="$fileName"\\r\\n');
    write('Content-Type: application/octet-stream\\r\\n\\r\\n');
    builder.add(fileBytes);
    write('\\r\\n--$boundary--\\r\\n');
    return builder.toBytes();
  }}
}}
"""


def dart_sdk_entry_runtime(c: SdkGenerateConfig) -> str:
    crypto = [(name, variable) for name, variable, enabled in _sdk_crypto_components(c) if enabled]
    imports = "".join(f"import '{to_snake(name)}.dart';\n" for name, _ in crypto)
    arguments = "".join(f"        {variable}: const {name}(),\n" for name, variable in crypto)
    return f"""export 'api_definition.dart';
export 'api_protocol.dart';
export 'sdk_api_client.dart';
export 'sdk_api_logging_config.dart';

import 'body_gzip_processors.dart';
{imports}import 'dart_io_transport.dart';
import 'http_transport.dart';
import 'json_codec.dart';
import 'request_customization_processors.dart';
import 'sdk_api_client.dart';
import 'sdk_api_logging_config.dart';

class {c.sdk_name} {{
  const {c.sdk_name}(this.apiClient);

  final SdkApiClient apiClient;

  static {c.sdk_name} create({{
    String baseUrl = '{dart_escape(c.base_url_placeholder)}',
    HttpTransport transport = const DartIoTransport(),
    SdkApiLoggingConfig loggingConfig = const SdkApiLoggingConfig(),
    RequestHeadersProvider requestHeadersProvider = emptyRequestHeaders,
  }}) {{
    return {c.sdk_name}(
      SdkApiClient(
        baseUrl: baseUrl,
        transport: transport,
        jsonCodec: const JsonCodec(),
{arguments}        requestBodyGzipProcessor: const RequestBodyGzipProcessor(),
        responseBodyGzipProcessor: const ResponseBodyGzipProcessor(),
        customizationProcessor: const RequestCustomizationProcessor(),
        loggingConfig: loggingConfig,
        requestHeadersProvider: requestHeadersProvider,
      ),
    );
  }}
}}
"""

def dart_any_literal(value: Any) -> str:
    if isinstance(value, dict):
        body = ", ".join(f"'{dart_escape(str(k))}': {dart_any_literal(v)}" for k, v in value.items())
        return f"<String, dynamic>{{{body}}}"
    if isinstance(value, list):
        body = ", ".join(dart_any_literal(v) for v in value)
        return f"<dynamic>[{body}]"
    if isinstance(value, bool):
        return "true" if value else "false"
    if value is None:
        return "null"
    if isinstance(value, (int, float)):
        return str(value)
    return f"'{dart_escape(str(value))}'"


def crypto_value(encryption: Dict[str, Any], path: List[str], default: str = "") -> str:
    node: Any = encryption
    for key in path:
        if not isinstance(node, dict):
            return default
        node = node.get(key)
    return str(node) if node is not None else default


def crypto_bool(encryption: Dict[str, Any], path: List[str], default: bool = False) -> bool:
    node: Any = encryption
    for key in path:
        if not isinstance(node, dict):
            return default
        node = node.get(key)
    return bool(node) if node is not None else default


def android_app_info_files(c):
    if c.language == "kotlin":
        path = kt_root_path(c, "SdkAppInfoProvider.kt")
        provider = kotlin_app_info_provider(c.package_name)
    else:
        path = java_root_path(c, "SdkAppInfoProvider.java")
        provider = java_app_info_provider(c.package_name)
    return [
        {"path": path, "content": provider},
        {"path": "src/main/AndroidManifest.xml", "content": android_app_info_manifest(c.package_name)},
    ]


def android_app_info_manifest(package):
    return f'''<manifest xmlns:android="http://schemas.android.com/apk/res/android">
    <application>
        <provider android:name="{package}.SdkAppInfoProvider"
            android:authorities="${{applicationId}}.{package}.app-info"
            android:exported="false" />
    </application>
</manifest>
'''


def kotlin_app_info_provider(package):
    return f'''package {package}

import android.content.ContentProvider
import android.content.ContentValues
import android.content.Context
import android.content.pm.PackageManager
import android.database.Cursor
import android.net.Uri
import android.os.Build

class SdkAppInfoProvider : ContentProvider() {{
    data class AppInfo(
        val appId: String,
        val appName: String,
        val versionName: String,
        val versionCode: Long,
    )

    companion object {{
        @Volatile private var currentAppInfo = AppInfo("", "", "", 0)

        @JvmStatic
        fun getAppInfo(): AppInfo = currentAppInfo

        @JvmStatic
        @Suppress("DEPRECATION")
        fun initialize(context: Context) {{
            val appId = context.packageName
            val manager = context.packageManager
            val appName = context.applicationInfo.loadLabel(manager).toString()
            currentAppInfo = try {{
                val info = if (Build.VERSION.SDK_INT >= 33) {{
                    manager.getPackageInfo(appId, PackageManager.PackageInfoFlags.of(0))
                }} else {{
                    manager.getPackageInfo(appId, 0)
                }}
                val versionCode = if (Build.VERSION.SDK_INT >= 28) {{
                    info.longVersionCode
                }} else {{
                    info.versionCode.toLong()
                }}
                AppInfo(appId, appName, info.versionName.orEmpty(), versionCode)
            }} catch (_: PackageManager.NameNotFoundException) {{
                AppInfo(appId, appName, "", 0)
            }}
        }}
    }}

    override fun onCreate(): Boolean {{
        val appContext = context ?: return false
        initialize(appContext)
        return true
    }}

    override fun query(
        uri: Uri,
        projection: Array<out String>?,
        selection: String?,
        selectionArgs: Array<out String>?,
        sortOrder: String?,
    ): Cursor? = throw UnsupportedOperationException()

    override fun getType(uri: Uri): String? = throw UnsupportedOperationException()
    override fun insert(uri: Uri, values: ContentValues?): Uri? = throw UnsupportedOperationException()
    override fun delete(uri: Uri, selection: String?, selectionArgs: Array<out String>?): Int =
        throw UnsupportedOperationException()
    override fun update(uri: Uri, values: ContentValues?, selection: String?, selectionArgs: Array<out String>?): Int =
        throw UnsupportedOperationException()
}}
'''


def java_app_info_provider(package):
    return f'''package {package};

import android.content.ContentProvider;
import android.content.ContentValues;
import android.content.Context;
import android.content.pm.PackageInfo;
import android.content.pm.PackageManager;
import android.database.Cursor;
import android.net.Uri;
import android.os.Build;

public final class SdkAppInfoProvider extends ContentProvider {{
    public static final class AppInfo {{
        public final String appId;
        public final String appName;
        public final String versionName;
        public final long versionCode;

        AppInfo(String appId, String appName, String versionName, long versionCode) {{
            this.appId = appId;
            this.appName = appName;
            this.versionName = versionName;
            this.versionCode = versionCode;
        }}
    }}

    private static volatile AppInfo appInfo = new AppInfo("", "", "", 0);
    public static AppInfo getAppInfo() {{ return appInfo; }}

    @SuppressWarnings("deprecation")
    public static void initialize(Context context) {{
        String appId = context.getPackageName();
        PackageManager manager = context.getPackageManager();
        String appName = context.getApplicationInfo().loadLabel(manager).toString();
        try {{
            PackageInfo info = Build.VERSION.SDK_INT >= 33
                    ? manager.getPackageInfo(appId, PackageManager.PackageInfoFlags.of(0))
                    : manager.getPackageInfo(appId, 0);
            long versionCode = Build.VERSION.SDK_INT >= 28 ? info.getLongVersionCode() : info.versionCode;
            appInfo = new AppInfo(appId, appName, info.versionName == null ? "" : info.versionName, versionCode);
        }} catch (PackageManager.NameNotFoundException ignored) {{
            appInfo = new AppInfo(appId, appName, "", 0);
        }}
    }}

    @Override public boolean onCreate() {{
        Context context = getContext();
        if (context == null) return false;
        initialize(context);
        return true;
    }}

    @Override public Cursor query(Uri uri, String[] projection, String selection, String[] args, String sort) {{ throw unsupported(); }}
    @Override public String getType(Uri uri) {{ throw unsupported(); }}
    @Override public Uri insert(Uri uri, ContentValues values) {{ throw unsupported(); }}
    @Override public int delete(Uri uri, String selection, String[] args) {{ throw unsupported(); }}
    @Override public int update(Uri uri, ContentValues values, String selection, String[] args) {{ throw unsupported(); }}

    private UnsupportedOperationException unsupported() {{ return new UnsupportedOperationException(); }}
}}
'''


def kt_default_headers(c: SdkGenerateConfig, headers: Dict[str, str], authorization_header_name: str = "Authorization") -> str:
    suffix = sdk_country_iso_suffix(c.appid)
    headers = default_headers_with_country_fallback(headers, suffix)
    fields = sdk_app_header_fields(headers)
    values = {'app_id': 'info.appId', 'app_name': 'info.appName', 'app_version': 'info.versionName',
              'unique_id': 'uniqueId'}
    entries = ''.join(f'            "{kt_esc(name)}" to {values[role]},\n' for name, role in fields.items())
    body = 'emptyMap()'
    if fields:
        unique = ''
        if 'unique_id' in fields.values():
            unique = f'''        val suffix = "{suffix}"
        val uniqueId = when {{
            info.appId.isEmpty() -> ""
            info.appId.endsWith(suffix) -> info.appId
            else -> info.appId + suffix
        }}
'''
        body = f'''{{
        val info = {c.package_name}.SdkAppInfoProvider.getAppInfo()
{unique}        return mapOf(
{entries}        )
    }}'''
    else:
        body = '= ' + body
    return f'''package {c.package_name}.generated

object SdkDefaultHeaders {{
    const val authorizationHeaderName: String = "{kt_esc(authorization_header_name)}"
    val headers: Map<String, String> = {kt_header_map_literal(headers)}
    fun appHeaders(): Map<String, String> {body}
}}
'''


def java_default_headers(c: SdkGenerateConfig, headers: Dict[str, str], authorization_header_name: str = "Authorization") -> str:
    suffix = sdk_country_iso_suffix(c.appid)
    headers = default_headers_with_country_fallback(headers, suffix)
    fields = sdk_app_header_fields(headers)
    values = {'app_id': 'info.appId', 'app_name': 'info.appName', 'app_version': 'info.versionName',
              'unique_id': 'uniqueId'}
    entries = ''.join(f'        values.put("{esc(name)}", {values[role]});\n' for name, role in fields.items())
    body = '        return Collections.emptyMap();\n'
    if fields:
        unique = ''
        if 'unique_id' in fields.values():
            unique = f'''        String suffix = "{suffix}";
        String uniqueId = info.appId.isEmpty() ? ""
                : info.appId.endsWith(suffix) ? info.appId : info.appId + suffix;
'''
        body = f'''        {c.package_name}.SdkAppInfoProvider.AppInfo info = {c.package_name}.SdkAppInfoProvider.getAppInfo();
{unique}        Map<String, String> values = new LinkedHashMap<>();
{entries}        return values;
'''
    return f'''package {c.package_name}.generated;

import java.util.*;

public final class SdkDefaultHeaders {{
    public static final String AUTHORIZATION_HEADER_NAME = "{esc(authorization_header_name)}";
    public static final Map<String, String> HEADERS;

    static {{
        HEADERS = Collections.unmodifiableMap({java_header_map_literal(headers)});
    }}

    public static Map<String, String> appHeaders() {{
{body}    }}

    private SdkDefaultHeaders() {{}}
}}
'''


def dart_default_headers(headers: Dict[str, str], authorization_header_name: str = "Authorization", *, appid: str = "") -> str:
    suffix = sdk_country_iso_suffix(appid)
    headers = default_headers_with_country_fallback(headers, suffix)
    fields = sdk_app_header_fields(headers)
    values = {'app_id': 'appId', 'app_name': 'appName', 'app_version': 'versionName', 'unique_id': 'uniqueId'}
    entries = ''.join(f"      '{dart_escape(name)}': {values[role]},\n" for name, role in fields.items())
    if fields:
        unique = ''
        if 'unique_id' in fields.values():
            unique = f'''    const suffix = '{suffix}';
    final uniqueId = appId.isEmpty
        ? ''
        : appId.endsWith(suffix) ? appId : appId + suffix;
'''
        body = f'''  static Map<String, String> _appHeaders = const {{}};

  static Map<String, String> get appHeaders => _appHeaders;

  static void configureAppInfo({{
    required String appId,
    required String appName,
    required String versionName,
  }}) {{
{unique}    _appHeaders = Map<String, String>.unmodifiable({{
{entries}    }});
  }}
'''
    else:
        body = '  static const Map<String, String> appHeaders = {};\n'
    return f'''import 'sdk_request_encryption_config.dart';

class SdkDefaultHeaders {{
  static const String authorizationHeaderName = '{dart_escape(authorization_header_name)}';
  static const Map<String, String> headers = {dart_header_map_literal(headers)};

{body}}}
'''


def kt_request_customization_config(c: SdkGenerateConfig, api_doc: Dict[str, Any]) -> str:
    cfg = build_request_customization_config(api_doc, c)
    return f'''package {c.package_name}.generated

object SdkRequestCustomizationConfig {{
    const val customizationHeaderName: String = "{kt_esc(cfg["headerName"])}"
    const val beforeCryptoContentTypeHeaderName: String = "{kt_esc(cfg["beforeCryptoContentTypeHeaderName"])}"
    val requestGzipUris: Set<String> = {kt_list_literal(cfg["requestGzipUris"])}.toSet()
    val responseGzipUris: Set<String> = {kt_list_literal(cfg["responseGzipUris"])}.toSet()
    val requestPredefinedKeyUris: Set<String> = {kt_list_literal(cfg["requestPredefinedKeyUris"])}.toSet()
    val customizationHeaderValueByUri: Map<String, String> = {kt_any_literal(cfg["customizationHeaderValueByUri"])}
}}
'''


def java_request_customization_config(c: SdkGenerateConfig, api_doc: Dict[str, Any]) -> str:
    cfg = build_request_customization_config(api_doc, c)
    return f'''package {c.package_name}.generated;

import java.util.*;

public final class SdkRequestCustomizationConfig {{
    public static final String CUSTOMIZATION_HEADER_NAME = "{esc(cfg["headerName"])}";
    public static final String BEFORE_CRYPTO_CONTENT_TYPE_HEADER_NAME = "{esc(cfg["beforeCryptoContentTypeHeaderName"])}";
    public static final Set<String> REQUEST_GZIP_URIS = {java_string_set_literal(cfg["requestGzipUris"])};
    public static final Set<String> RESPONSE_GZIP_URIS = {java_string_set_literal(cfg["responseGzipUris"])};
    public static final Set<String> REQUEST_PREDEFINED_KEY_URIS = {java_string_set_literal(cfg["requestPredefinedKeyUris"])};
    public static final Map<String, String> CUSTOMIZATION_HEADER_VALUE_BY_URI = {java_string_map_literal(cfg["customizationHeaderValueByUri"])};

    private SdkRequestCustomizationConfig() {{}}
}}
'''


def dart_request_customization_config(api_doc: Dict[str, Any], c: SdkGenerateConfig) -> str:
    cfg = build_request_customization_config(api_doc, c)
    return f'''class SdkRequestCustomizationConfig {{
  static const String customizationHeaderName = '{dart_escape(cfg["headerName"])}';
  static const String beforeCryptoContentTypeHeaderName = '{dart_escape(cfg["beforeCryptoContentTypeHeaderName"])}';
  static final Set<String> requestGzipUris = {dart_list_literal(cfg["requestGzipUris"])}.toSet();
  static final Set<String> responseGzipUris = {dart_list_literal(cfg["responseGzipUris"])}.toSet();
  static final Set<String> requestPredefinedKeyUris = {dart_list_literal(cfg["requestPredefinedKeyUris"])}.toSet();
  static const Map<String, String> customizationHeaderValueByUri = {dart_string_map_literal(cfg["customizationHeaderValueByUri"])};
}}
'''


def kt_esc(value: Any) -> str:
    # Kotlin 普通字符串中 $ 会触发字符串模板，需要转义。
    return esc(value).replace("$", "\\$")


def kt_request_encryption_config(c: SdkGenerateConfig, api_doc: Dict[str, Any], encryption: Dict[str, Any]) -> str:
    encryption = request_encryption(resolve_request_encryption_values({"requestEncryption": encryption}))
    algorithms = crypto_algorithms(encryption)
    mix_keys = obfuscated_mix_header_keys(api_doc, encryption)
    integrity = encryption.get("dataIntegrity") if isinstance(encryption, dict) else None
    integrity_enabled = isinstance(integrity, dict)
    has_mix = isinstance(encryption.get("headerValueMix"), dict) if isinstance(encryption, dict) else False

    enum_values = "\n".join([f"    {alg.upper()}," for alg in algorithms]) or "    // no encryption algorithms"
    lines = [
        f"package {c.package_name}.generated",
        "",
        "enum class CryptoAlgorithm {",
        enum_values,
        "}",
        "",
        "object SdkRequestEncryptionConfig {",
        f"    const val requestEncryptionEnabled: Boolean = {bool_literal(bool(encryption), 'kotlin')}",
    ]

    if "xor" in algorithms:
        lines += [
            f'    const val xorKeyHeader: String = "{kt_esc(crypto_value(encryption, ["xor", "keyHeader"]))}"',
            f'    const val xorKey: String = "{kt_esc(crypto_value(encryption, ["xor", "key"]))}"',
        ]
    if "caesar" in algorithms:
        lines += [
            f'    const val caesarShiftHeader: String = "{kt_esc(crypto_value(encryption, ["caesar", "shiftHeader"]))}"',
            f"    const val caesarShift: Int = {encryption['caesar']['shift']}",
        ]
    if "vigenere" in algorithms:
        lines += [
            f'    const val vigenereKeyHeader: String = "{kt_esc(crypto_value(encryption, ["vigenere", "keyHeader"]))}"',
            f'    const val vigenereKey: String = "{kt_esc(crypto_value(encryption, ["vigenere", "key"]))}"',
        ]

    lines.append(f"    val cryptoCombination: List<CryptoAlgorithm> = {kt_crypto_algorithm_list_literal(algorithms)}")

    if integrity_enabled:
        lines += [
            "    const val integrityEnabled: Boolean = true",
            f'    const val integrityAlgorithm: String = "{kt_esc(str(integrity.get("algorithm") or ""))}"',
            f'    const val integrityKey: String = "{kt_esc(str(integrity.get("key") or ""))}"',
            f'    const val integritySignHeader: String = "{kt_esc(str(integrity.get("signHeader") or ""))}"',
            f"    const val integrityBeforeEncrypt: Boolean = {bool_literal(bool(integrity.get('beforeEncrypt')), 'kotlin')}",
        ]
    else:
        lines.append("    const val integrityEnabled: Boolean = false")

    if has_mix:
        lines += [
            f'    const val headerValueMixMapChars: String = "{kt_esc(crypto_value(encryption, ["headerValueMix", "mapChars"]))}"',
            f'    const val headerValueMixSrcChars: String = "{kt_esc(crypto_value(encryption, ["headerValueMix", "srcChars"]))}"',
            f"    val headerValueMixObfuscatedKeys: List<String> = {kt_list_literal(mix_keys)}",
        ]
    else:
        lines.append("    val headerValueMixObfuscatedKeys: List<String> = emptyList()")

    lines.append("}")
    return "\n".join(lines) + "\n"


def java_crypto_algorithm(c: SdkGenerateConfig, encryption: Dict[str, Any]) -> str:
    algorithms = crypto_algorithms(encryption)
    values = [alg.upper() for alg in algorithms]
    body = ",\n    ".join(values)
    if not body:
        body = "NONE"
    return f'''package {c.package_name}.generated;

public enum CryptoAlgorithm {{
    {body}
}}
'''


def java_request_encryption_config(c: SdkGenerateConfig, api_doc: Dict[str, Any], encryption: Dict[str, Any]) -> str:
    encryption = request_encryption(resolve_request_encryption_values({"requestEncryption": encryption}))
    algorithms = crypto_algorithms(encryption)
    mix_keys = obfuscated_mix_header_keys(api_doc, encryption)
    integrity = encryption.get("dataIntegrity") if isinstance(encryption, dict) else None
    integrity_enabled = isinstance(integrity, dict)
    has_mix = isinstance(encryption.get("headerValueMix"), dict) if isinstance(encryption, dict) else False

    lines = [
        f"package {c.package_name}.generated;",
        "",
        "import java.util.*;",
        "",
        "public final class SdkRequestEncryptionConfig {",
        f"    public static final boolean REQUEST_ENCRYPTION_ENABLED = {bool_literal(bool(encryption), 'java')};",
    ]

    if "xor" in algorithms:
        lines += [
            f'    public static final String XOR_KEY_HEADER = "{esc(crypto_value(encryption, ["xor", "keyHeader"]))}";',
            f'    public static final String XOR_KEY = "{esc(crypto_value(encryption, ["xor", "key"]))}";',
        ]
    if "caesar" in algorithms:
        lines += [
            f'    public static final String CAESAR_SHIFT_HEADER = "{esc(crypto_value(encryption, ["caesar", "shiftHeader"]))}";',
            f"    public static final Integer CAESAR_SHIFT = {encryption['caesar']['shift']};",
        ]
    if "vigenere" in algorithms:
        lines += [
            f'    public static final String VIGENERE_KEY_HEADER = "{esc(crypto_value(encryption, ["vigenere", "keyHeader"]))}";',
            f'    public static final String VIGENERE_KEY = "{esc(crypto_value(encryption, ["vigenere", "key"]))}";',
        ]

    lines.append(
        f"    public static final List<CryptoAlgorithm> CRYPTO_COMBINATION = {java_crypto_algorithm_list_literal(algorithms)};")

    if integrity_enabled:
        lines += [
            "    public static final boolean INTEGRITY_ENABLED = true;",
            f'    public static final String INTEGRITY_ALGORITHM = "{esc(str(integrity.get("algorithm") or ""))}";',
            f'    public static final String INTEGRITY_KEY = "{esc(str(integrity.get("key") or ""))}";',
            f'    public static final String INTEGRITY_SIGN_HEADER = "{esc(str(integrity.get("signHeader") or ""))}";',
            f"    public static final boolean INTEGRITY_BEFORE_ENCRYPT = {bool_literal(bool(integrity.get('beforeEncrypt')), 'java')};",
        ]
    else:
        lines.append("    public static final boolean INTEGRITY_ENABLED = false;")

    if has_mix:
        lines += [
            f'    public static final String HEADER_VALUE_MIX_MAP_CHARS = "{esc(crypto_value(encryption, ["headerValueMix", "mapChars"]))}";',
            f'    public static final String HEADER_VALUE_MIX_SRC_CHARS = "{esc(crypto_value(encryption, ["headerValueMix", "srcChars"]))}";',
            f"    public static final List<String> HEADER_VALUE_MIX_OBFUSCATED_KEYS = {java_list_literal(mix_keys)};",
        ]
    else:
        lines.append("    public static final List<String> HEADER_VALUE_MIX_OBFUSCATED_KEYS = Collections.emptyList();")

    lines += [
        "    private SdkRequestEncryptionConfig() {}",
        "}",
    ]
    return "\n".join(lines) + "\n"


def dart_request_encryption_config(api_doc: Dict[str, Any], encryption: Dict[str, Any]) -> str:
    encryption = request_encryption(resolve_request_encryption_values({"requestEncryption": encryption}))
    algorithms = crypto_algorithms(encryption)
    mix_keys = obfuscated_mix_header_keys(api_doc, encryption)
    integrity = encryption.get("dataIntegrity") if isinstance(encryption, dict) else None
    integrity_enabled = isinstance(integrity, dict)
    has_mix = isinstance(encryption.get("headerValueMix"), dict) if isinstance(encryption, dict) else False

    enum_values = "\n".join(
        [f"  {dart_crypto_algorithm_value(alg)}," for alg in algorithms]) or "  none, // no encryption algorithms"
    lines = [
        "enum CryptoAlgorithm {",
        enum_values,
        "}",
        "",
        "class SdkRequestEncryptionConfig {",
    ]

    if "xor" in algorithms:
        lines += [
            f"  static const String xorKeyHeader = '{dart_escape(crypto_value(encryption, ['xor', 'keyHeader']))}';",
            f"  static const String xorKey = '{dart_escape(crypto_value(encryption, ['xor', 'key']))}';",
        ]
    if "caesar" in algorithms:
        lines += [
            f"  static const String caesarShiftHeader = '{dart_escape(crypto_value(encryption, ['caesar', 'shiftHeader']))}';",
            f"  static const int caesarShift = {encryption['caesar']['shift']};",
        ]
    if "vigenere" in algorithms:
        lines += [
            f"  static const String vigenereKeyHeader = '{dart_escape(crypto_value(encryption, ['vigenere', 'keyHeader']))}';",
            f"  static const String vigenereKey = '{dart_escape(crypto_value(encryption, ['vigenere', 'key']))}';",
        ]

    lines.append(
        f"  static const List<CryptoAlgorithm> cryptoCombination = {dart_crypto_algorithm_list_literal(algorithms)};")

    if integrity_enabled:
        lines += [
            "  static const bool integrityEnabled = true;",
            f"  static const String integrityAlgorithm = '{dart_escape(str(integrity.get('algorithm') or ''))}';",
            f"  static const String integrityKey = '{dart_escape(str(integrity.get('key') or ''))}';",
            f"  static const String integritySignHeader = '{dart_escape(str(integrity.get('signHeader') or ''))}';",
            f"  static const bool integrityBeforeEncrypt = {bool_literal(bool(integrity.get('beforeEncrypt')), 'dart')};",
        ]
    else:
        lines.append("  static const bool integrityEnabled = false;")

    if has_mix:
        lines += [
            f"  static const String headerValueMixMapChars = '{dart_escape(crypto_value(encryption, ['headerValueMix', 'mapChars']))}';",
            f"  static const String headerValueMixSrcChars = '{dart_escape(crypto_value(encryption, ['headerValueMix', 'srcChars']))}';",
            f"  static const List<String> headerValueMixObfuscatedKeys = {dart_list_literal(mix_keys)};",
        ]
    else:
        lines.append("  static const List<String> headerValueMixObfuscatedKeys = <String>[];")

    lines.append("}")
    return "\n".join(lines) + "\n"


def kt_definition(
        c: SdkGenerateConfig,
        api_doc: Dict[str, Any],
        api: Dict[str, Any],
        base: str,
        default_protocol: str,
        response_code_key: str,
        response_msg_key: str,
        response_data_key: str,
        headers: Dict[str, str],
) -> str:
    protocol = effective_api_protocol(api_doc, api, default_protocol)
    return f'''package {c.package_name}.generated

import {c.package_name}.ApiDefinition
import {c.package_name}.ApiProtocol

// originUri: {api.get("originUri", "")}
object {base}Definition {{
    val definition = ApiDefinition(
        obfuscatedUri = "{esc(api.get("uri", ""))}",
        protocol = ApiProtocol.{protocol},
        defaultHeaders = SdkDefaultHeaders.headers,
        responseCodeKey = "{esc(response_code_key)}",
        responseMsgKey = "{esc(response_msg_key)}",
        responseDataKey = "{esc(response_data_key)}"
    )
}}
'''


def kt_adapters(c: SdkGenerateConfig, base: str, req: str, resp: str, req_root: FieldNode, resp_root: FieldNode,
                flatten_schema: Optional[Dict[str, Any]] = None,
                string_response: bool = False,
                raw_binary_response: bool = False,
                map_request_input: bool = False) -> str:
    imports = [f"import {c.package_name}.generated.entity.*"]
    if tree_contains_type(req_root, "BigDecimal") or tree_contains_type(resp_root, "BigDecimal"):
        imports.append("import java.math.BigDecimal")
    if tree_contains_type(req_root, "LocalDateTime") or tree_contains_type(resp_root, "LocalDateTime"):
        imports.append("import java.time.LocalDateTime")
    import_text = "\n".join(sorted(set(imports)))

    response_adapter = "" if raw_binary_response else f'''object {base}ResponseAdapter {{
    fun fromObfuscatedData(data: Any?): String {{
        return if (data == null) "" else (data as? String).orEmpty()
    }}
}}''' if string_response else f'''object {base}ResponseAdapter {{
    fun fromObfuscatedData(data: Any?): {resp} {{
        val map = when (data) {{
            null -> emptyMap<String, Any?>()
            is Map<*, *> -> data.mapKeys {{ it.key.toString() }}
            else -> return data as {resp}
        }}
        return fromObfuscatedMap(map)
    }}

    fun listFromObfuscatedData(data: Any?): List<{resp}> {{
        if (data == null) return emptyList()
        require(data is List<*>) {{ "Response data is not a list" }}
        return data.map {{ item -> fromObfuscatedData(item) }}
    }}

    fun fromObfuscatedMap(map: Map<String, Any?>): {resp} {{
        return {resp}(
{kt_decode_object(resp, "map", resp_root, "            ")}
        )
    }}
}}'''

    request_from_map_method = f'''

    fun fromObfuscatedMap(map: Map<String, Any?>): {req} {{
        return {req}(
{kt_decode_object(req, "map", req_root, "            ")}
        )
    }}''' if map_request_input else ""

    return f"""package {c.package_name}.generated

{import_text}

object {base}RequestAdapter {{
    fun toObfuscatedMap(value: {req}): Map<String, Any?> {{
        return linkedMapOf<String, Any?>(
{kt_encode_object("value", req_root, "            ")}
        )
    }}
{request_from_map_method}
{kt_flatten_adapter_methods(req, flatten_schema)}
}}

{response_adapter}
"""


def kt_encode_object(accessor: str, node: FieldNode, indent: str) -> str:
    lines = []
    for ch in node.children.values():
        key = esc(ch.obfuscated_name)
        prop = f"{accessor}.{kt_safe(ch.name)}"
        expr = kt_encode_value(prop, ch, indent)
        lines.append(f'{indent}"{key}" to {expr}')
    return ",\n".join(lines)


def kt_encode_value(prop: str, node: FieldNode, indent: str) -> str:
    raw = normalize_type(node.raw_type)
    if raw == "LocalDateTime":
        return f"{prop}?.toString()"
    if not node.children or raw in PRIMITIVE_TYPES:
        return prop

    if raw.lower().startswith("list"):
        nested = kt_encode_object("item", node, indent + "        ")
        return (
            f"{prop}?.map {{ item ->\n"
            f"{indent}    linkedMapOf<String, Any?>(\n"
            f"{nested}\n"
            f"{indent}    )\n"
            f"{indent}}}"
        )

    nested = kt_encode_object("it", node, indent + "        ")
    return (
        f"{prop}?.let {{\n"
        f"{indent}    linkedMapOf<String, Any?>(\n"
        f"{nested}\n"
        f"{indent}    )\n"
        f"{indent}}}"
    )


def kt_flatten_read_expr(source_expr: str, key: str) -> str:
    if source_expr == "json":
        return f'{source_expr}["{esc(key)}"]'
    return f'readValue({source_expr}, "{esc(key)}")'


def kt_flatten_has_expr(source_expr: str, key: str) -> str:
    if source_expr == "json":
        return f'{source_expr}.containsKey("{esc(key)}")'
    return f'hasValue({source_expr}, "{esc(key)}")'


def kt_emit_flatten_object(properties: List[Dict[str, Any]], source_expr: str, target_expr: str,
                           indent: str, counter: List[int]) -> List[str]:
    lines: List[str] = []
    for prop in properties:
        key = str(prop.get("key"))
        nested = flatten_schema_properties(prop)
        if not nested:
            lines.append(f"{indent}{target_expr}.add({kt_flatten_read_expr(source_expr, key)})")
            continue
        value_var = f"value{counter[0]}"
        counter[0] += 1
        lines.append(f"{indent}val {value_var} = {kt_flatten_read_expr(source_expr, key)}")
        lines.append(f"{indent}if (!{kt_flatten_has_expr(source_expr, key)} || {value_var} == null) {{")
        lines.append(f"{indent}    {target_expr}.add(null)")
        lines.append(f"{indent}}} else {{")
        if bool(prop.get("list", False)):
            list_var = f"list{counter[0]}"
            item_var = f"item{counter[0]}"
            array_var = f"array{counter[0]}"
            counter[0] += 1
            lines.append(f"{indent}    val {list_var} = asList({value_var})")
            lines.append(f"{indent}    if ({list_var} == null) {{")
            lines.append(f"{indent}        {target_expr}.add(null)")
            lines.append(f"{indent}    }} else {{")
            lines.append(f"{indent}        val {array_var} = mutableListOf<Any?>()")
            lines.append(f"{indent}        {list_var}.forEach {{ {item_var} ->")
            element_var = f"element{counter[0]}"
            counter[0] += 1
            lines.append(f"{indent}            val {element_var} = mutableListOf<Any?>()")
            lines.extend(kt_emit_flatten_object(nested, item_var, element_var, indent + "            ", counter))
            lines.append(f"{indent}            {array_var}.add({element_var})")
            lines.append(f"{indent}        }}")
            lines.append(f"{indent}        {target_expr}.add({array_var})")
            lines.append(f"{indent}    }}")
        else:
            array_var = f"array{counter[0]}"
            counter[0] += 1
            lines.append(f"{indent}    val {array_var} = mutableListOf<Any?>()")
            lines.extend(kt_emit_flatten_object(nested, value_var, array_var, indent + "    ", counter))
            lines.append(f"{indent}    {target_expr}.add({array_var})")
        lines.append(f"{indent}}}")
    return lines


def kt_flatten_adapter_methods(req: str, flatten_schema: Optional[Dict[str, Any]]) -> str:
    props = flatten_schema_properties(flatten_schema)
    if not props:
        return ""
    body = "\n".join(kt_emit_flatten_object(props, "json", "list", "        ", [0]))
    return f'''

    fun toFlattenArray(value: {req}): List<Any?> {{
        val json = toObfuscatedMap(value)
        val list = mutableListOf<Any?>()
{body}
        return list
    }}

    private fun asList(value: Any?): List<Any?>? {{
        return when (value) {{
            is List<*> -> value
            is Array<*> -> value.toList()
            else -> null
        }}
    }}

    private fun readValue(value: Any?, key: String): Any? {{
        return when (value) {{
            is Map<*, *> -> value[key]
            else -> null
        }}
    }}

    private fun hasValue(value: Any?, key: String): Boolean {{
        return when (value) {{
            is Map<*, *> -> value.containsKey(key)
            else -> false
        }}
    }}'''


def kt_decode_object(owner_name: str, map_name: str, node: FieldNode, indent: str) -> str:
    lines = []
    for ch in node.children.values():
        key = esc(ch.obfuscated_name)
        expr = kt_decode_value(owner_name, f'{map_name}["{key}"]', ch, indent)
        lines.append(f"{indent}{kt_safe(ch.name)} = {expr}")
    return ",\n".join(lines)


def kt_decode_value(owner_name: str, source_expr: str, node: FieldNode, indent: str) -> str:
    raw = normalize_type(node.raw_type)
    is_list = raw.lower().startswith("list")

    if raw in PRIMITIVE_TYPES:
        return kt_cast(source_expr, raw)

    if node.children:
        if is_list:
            item_type = parse_list_generic(raw) or (owner_name + infer_entity_name(node.name, True))
            nested = kt_decode_object(item_type, "itemMap", node, indent + "        ")
            return (
                f"({source_expr} as? List<*>)?.mapNotNull {{ item ->\n"
                f"{indent}    val itemMap = item as? Map<String, Any?> ?: return@mapNotNull null\n"
                f"{indent}    {item_type}(\n"
                f"{nested}\n"
                f"{indent}    )\n"
                f"{indent}}}"
            )

        obj_type = owner_name + infer_entity_name(node.name, False)
        nested = kt_decode_object(obj_type, "nestedMap", node, indent + "        ")
        return (
            f"({source_expr} as? Map<String, Any?>)?.let {{ nestedMap ->\n"
            f"{indent}    {obj_type}(\n"
            f"{nested}\n"
            f"{indent}    )\n"
            f"{indent}}}"
        )

    if is_list:
        explicit_item_type = parse_list_generic(raw)
        if explicit_item_type:
            normalized_item_type = normalize_type(explicit_item_type)
            item_type = normalized_item_type if normalized_item_type in PRIMITIVE_TYPES else explicit_item_type
        else:
            item_type = owner_name + infer_entity_name(node.name, True)
        return kt_list_cast(source_expr, item_type)

    return kt_cast(source_expr, raw)


def kt_list_cast(expr: str, item_type: str) -> str:
    normalized = kt_type(normalize_type(item_type))

    if normalized == "Int":
        return f"({expr} as? List<*>)?.mapNotNull {{ (it as? Number)?.toInt() }}"
    if normalized == "Long":
        return f"({expr} as? List<*>)?.mapNotNull {{ (it as? Number)?.toLong() }}"
    if normalized == "Double":
        return f"({expr} as? List<*>)?.mapNotNull {{ (it as? Number)?.toDouble() }}"
    if normalized == "Float":
        return f"({expr} as? List<*>)?.mapNotNull {{ (it as? Number)?.toFloat() }}"
    if normalized == "String":
        return f"({expr} as? List<*>)?.mapNotNull {{ it as? String }}"
    if normalized == "Boolean":
        return f"({expr} as? List<*>)?.mapNotNull {{ it as? Boolean }}"
    if normalized == "BigDecimal":
        return (
            f"({expr} as? List<*>)?.mapNotNull {{ item -> "
            f"when (item) {{ is BigDecimal -> item; is Number -> BigDecimal(item.toString()); "
            f"is String -> item.toBigDecimalOrNull(); else -> null }} }}"
        )
    if normalized == "ByteArray":
        return f"{expr} as? List<ByteArray>"

    return f"{expr} as? List<{normalized}>"


def kt_api(c: SdkGenerateConfig, base: str, req: str, resp: str, response_is_list: bool = False,
           request_is_flatten_array: bool = False,
           raw_binary_response: bool = False,
           map_request_input: bool = False) -> str:
    if raw_binary_response:
        encoder = f"{base}RequestAdapter::toFlattenArray" if request_is_flatten_array else f"{base}RequestAdapter::toObfuscatedMap"
        return f"""package {c.package_name}.generated

import {c.package_name}.SdkApiClient
import {c.package_name}.generated.entity.{req}

class {base}Api(
    private val client: SdkApiClient
) {{
    suspend fun execute(request: {req}): ByteArray {{
        return client.callRawBinary(
            api = {base}Definition.definition,
            request = request,
            requestEncoder = {encoder}
        )
    }}
}}
"""
    return_type = f"List<{resp}>" if response_is_list else resp
    decoder = f"{base}ResponseAdapter::listFromObfuscatedData" if response_is_list else f"{base}ResponseAdapter::fromObfuscatedData"
    encoder = f"{base}RequestAdapter::toFlattenArray" if request_is_flatten_array else f"{base}RequestAdapter::toObfuscatedMap"
    response_import = "" if resp in PRIMITIVE_TYPES else f"import {c.package_name}.generated.entity.{resp}\n"
    map_execute = f'''

    suspend fun execute(request: Map<String, Any?>): {return_type} {{
        return execute({base}RequestAdapter.fromObfuscatedMap(request))
    }}''' if map_request_input else ""
    return f"""package {c.package_name}.generated

import {c.package_name}.SdkApiClient
import {c.package_name}.generated.entity.{req}
{response_import}
class {base}Api(
    private val client: SdkApiClient
) {{
    suspend fun execute(request: {req}): {return_type} {{
        return client.call(
            api = {base}Definition.definition,
            request = request,
            requestEncoder = {encoder},
            responseDecoder = {decoder}
        )
    }}
{map_execute}
}}
"""


def multipart_field_keys(api: Dict[str, Any]) -> Tuple[str, str, List[Tuple[str, str]]]:
    """返回 multipart 文件字段名、混淆字段名和普通表单字段映射。"""
    file_name = "idCardVideo"
    file_key = "idCardVideo"
    fields: List[Tuple[str, str]] = []
    for item in api.get("showReqKeys", []) or []:
        if not isinstance(item, dict):
            continue
        original = str(item.get("originalKey") or "").strip()
        obfuscated = str(item.get("key") or original).strip()
        field_type = normalize_type(first_type_word(str(item.get("keyDesc") or "")))
        if original == "idCardVideo" or field_type == "File":
            file_name = original or file_name
            file_key = obfuscated or file_key
        elif original:
            fields.append((original, obfuscated or original))
    return sdk_field_name(file_name), file_key, [(sdk_field_name(name), key) for name, key in fields]


def kt_multipart_api(c: SdkGenerateConfig, api: Dict[str, Any], base: str, req: str, resp: str,
                     response_is_list: bool = False) -> str:
    return_type = f"List<{resp}>" if response_is_list else resp
    decoder = f"{base}ResponseAdapter::listFromObfuscatedData" if response_is_list else f"{base}ResponseAdapter::fromObfuscatedData"
    file_name, file_key, fields = multipart_field_keys(api)
    field_lines = []
    for original, obfuscated in fields:
        field_lines.append(f'        request.{kt_safe(original)}?.let {{ formFields["{kt_esc(obfuscated)}"] = it.toString() }}')
    form_fields_code = "\n".join(field_lines) if field_lines else ""
    return f"""package {c.package_name}.generated

import {c.package_name}.SdkApiClient
import {c.package_name}.generated.entity.{req}
import {c.package_name}.generated.entity.{resp}

class {base}Api(
    private val client: SdkApiClient
) {{
    suspend fun execute(request: {req}): {return_type} {{
        val formFields = linkedMapOf<String, String>()
{form_fields_code}
        return client.callMultipart(
            api = {base}Definition.definition,
            fileFieldName = "{kt_esc(file_key)}",
            file = requireNotNull(request.{kt_safe(file_name)}) {{ "{file_name} is required" }},
            formFields = formFields,
            responseDecoder = {decoder}
        )
    }}
}}
"""


def kt_protobuf_log_data(c: SdkGenerateConfig) -> str:
    return f'''package {c.package_name}.generated

import com.google.protobuf.ByteString
import com.google.protobuf.Descriptors
import com.google.protobuf.Message

internal object SdkProtobufLogData {{
    fun fields(message: Message): Map<String, Any?> =
        message.allFields.entries.associate {{ (field, value) -> field.name to printable(value) }}

    private fun printable(value: Any?): Any? = when (value) {{
        is Message -> fields(value)
        is List<*> -> value.map(::printable)
        is ByteString -> "<bytes:${{value.size()}}>"
        is Descriptors.EnumValueDescriptor -> value.name
        else -> value
    }}
}}
'''


def kt_protobuf_api(c: SdkGenerateConfig, api: Dict[str, Any], base: str, req: str, resp: str) -> str:
    req_ref, resp_ref, imports = proto_jvm_type_references(api, c, base, req, resp)
    import_text = "\n".join([
        f"import {c.package_name}.SdkApiClient",
        *(f"import {name}" for name in imports),
    ])

    if resp == "ByteArray":
        return f'''package {c.package_name}.generated

{import_text}

class {base}Api(
    private val client: SdkApiClient
) {{
    suspend fun execute(request: {req_ref}): ByteArray {{
        return client.callProtobuf(
            api = {base}Definition.definition,
            request = request,
            requestEncoder = {{ it.toByteArray() }},
            responseDecoder = {{ bytes -> bytes }}
        )
    }}
}}
'''
    return f'''package {c.package_name}.generated

{import_text}

class {base}Api(
    private val client: SdkApiClient
) {{
    suspend fun execute(request: {req_ref}): {resp_ref} {{
        return client.callProtobuf(
            api = {base}Definition.definition,
            request = request,
            requestEncoder = {{ it.toByteArray() }},
            responseDecoder = {{ bytes ->
                {resp_ref}.parseFrom(bytes).also {{ decoded ->
                    client.logProtobufResponse({base}Definition.definition) {{ SdkProtobufLogData.fields(decoded) }}
                }}
            }}
        )
    }}
}}
'''


def kt_registry(c: SdkGenerateConfig, entries: List[str]) -> str:
    joined_entries = ",\n".join(entries)
    return f"""package {c.package_name}.generated

import {c.package_name}.ApiDefinition

object ApiRegistry {{
    val definitions: Map<String, ApiDefinition> = mapOf(
{joined_entries}
    )
}}
"""


# Java templates

def java_entity_path(c: SdkGenerateConfig, name: str) -> str:
    return f"src/main/java/{c.package_name.replace('.', '/')}/generated/entity/{name}.java"


def java_gen_path(c: SdkGenerateConfig, name: str) -> str:
    return f"src/main/java/{c.package_name.replace('.', '/')}/generated/{name}"


def java_root_path(c: SdkGenerateConfig, name: str) -> str:
    return f"src/main/java/{c.package_name.replace('.', '/')}/{name}"


def java_string_map_builder(name: str, values: Dict[str, str], indent: str = "        ") -> str:
    lines = [f"    private static Map<String, String> {name}() {{",
             f"{indent}Map<String, String> map = new LinkedHashMap<>();"]
    for key, value in sorted(values.items()):
        lines.append(f'{indent}map.put("{esc(key)}", "{esc(value)}");')
    lines.append(f"{indent}return Collections.unmodifiableMap(map);")
    lines.append("    }")
    return "\n".join(lines)


def java_nested_string_map_builder(name: str, values: Dict[str, Dict[str, str]], indent: str = "        ") -> str:
    lines = [f"    private static Map<String, Map<String, String>> {name}() {{",
             f"{indent}Map<String, Map<String, String>> map = new LinkedHashMap<>();"]
    for index, (key, mapping) in enumerate(sorted(values.items())):
        local_name = f"m{index}"
        lines.append(f"{indent}Map<String, String> {local_name} = new LinkedHashMap<>();")
        for inner_key, inner_value in sorted(mapping.items()):
            lines.append(f'{indent}{local_name}.put("{esc(inner_key)}", "{esc(inner_value)}");')
        lines.append(f'{indent}map.put("{esc(key)}", Collections.unmodifiableMap({local_name}));')
    lines.append(f"{indent}return Collections.unmodifiableMap(map);")
    lines.append("    }")
    return "\n".join(lines)




def java_api_logging_level(c: SdkGenerateConfig) -> str:
    return f'''package {c.package_name};

public enum SdkApiLoggingLevel {{
    NONE,
    BASIC,
    HEADERS,
    BODY
}}
'''


def java_api_logging_config(c: SdkGenerateConfig) -> str:
    return f'''package {c.package_name};

import java.util.function.Consumer;

public final class SdkApiLoggingConfig {{
    private final boolean enabled;
    private final SdkApiLoggingLevel level;
    private final boolean logRequestHeaders;
    private final boolean logRequestBody;
    private final boolean logResponseHeaders;
    private final boolean logResponseBody;
    private final Consumer<String> logger;

    public SdkApiLoggingConfig() {{
        this(true, SdkApiLoggingLevel.BODY, true, true, true, true, (message -> android.util.Log.d("ApiSdk", message)));
    }}

    public SdkApiLoggingConfig(boolean enabled, SdkApiLoggingLevel level) {{
        this(enabled, level, true, true, true, true, (message -> android.util.Log.d("ApiSdk", message)));
    }}

    public SdkApiLoggingConfig(
            boolean enabled,
            SdkApiLoggingLevel level,
            boolean logRequestHeaders,
            boolean logRequestBody,
            boolean logResponseHeaders,
            boolean logResponseBody,
            Consumer<String> logger
    ) {{
        this.enabled = enabled;
        this.level = level == null ? SdkApiLoggingLevel.NONE : level;
        this.logRequestHeaders = logRequestHeaders;
        this.logRequestBody = logRequestBody;
        this.logResponseHeaders = logResponseHeaders;
        this.logResponseBody = logResponseBody;
        this.logger = logger == null ? (message -> android.util.Log.d("ApiSdk", message)) : logger;
    }}

    public static SdkApiLoggingConfig disabled() {{ return new SdkApiLoggingConfig(false, SdkApiLoggingLevel.NONE); }}
    public static SdkApiLoggingConfig basic() {{ return new SdkApiLoggingConfig(true, SdkApiLoggingLevel.BASIC); }}
    public static SdkApiLoggingConfig headers() {{ return new SdkApiLoggingConfig(true, SdkApiLoggingLevel.HEADERS); }}
    public static SdkApiLoggingConfig body() {{ return new SdkApiLoggingConfig(true, SdkApiLoggingLevel.BODY); }}

    public void log(String message) {{ logger.accept(message); }}
    public boolean basicEnabled() {{ return enabled && level != SdkApiLoggingLevel.NONE; }}
    public boolean requestHeadersEnabled() {{ return basicEnabled() && logRequestHeaders && (level == SdkApiLoggingLevel.HEADERS || level == SdkApiLoggingLevel.BODY); }}
    public boolean responseHeadersEnabled() {{ return basicEnabled() && logResponseHeaders && (level == SdkApiLoggingLevel.HEADERS || level == SdkApiLoggingLevel.BODY); }}
    public boolean requestBodyEnabled() {{ return basicEnabled() && logRequestBody && level == SdkApiLoggingLevel.BODY; }}
    public boolean responseBodyEnabled() {{ return basicEnabled() && logResponseBody && level == SdkApiLoggingLevel.BODY; }}
}}
'''


def java_api_logger(c: SdkGenerateConfig) -> str:
    return f'''package {c.package_name};

import {c.package_name}.generated.SdkDefaultHeaders;
import java.nio.charset.StandardCharsets;
import java.util.ArrayList;
import java.util.List;
import java.util.Map;

public final class SdkApiLogger {{
    private final SdkApiLoggingConfig config;

    public SdkApiLogger(SdkApiLoggingConfig config) {{
        this.config = config == null ? new SdkApiLoggingConfig() : config;
    }}

    public void logCallStart(ApiDefinition api) {{
        if (!config.basicEnabled()) return;
        config.log("[ApiSdk] --> uri=" + api.getObfuscatedUri() + " protocol=" + api.getProtocol());
    }}

    public void logRequestData(ApiDefinition api, Object data) {{
        if (!config.requestBodyEnabled()) return;
        config.log("[ApiSdk] request.body.obfuscated uri=" + api.getObfuscatedUri() + " body=" + stringify(data));
    }}

    public void logRawRequestBody(ApiDefinition api, String stage, byte[] body) {{
        if (!config.requestBodyEnabled()) return;
        config.log("[ApiSdk] request.rawBody." + stage + " uri=" + api.getObfuscatedUri() + " body=" + stringify(body));
    }}

    public void logNetworkRequest(ApiDefinition api, String url, Map<String, String> headers, byte[] body) {{
        if (!config.basicEnabled()) return;
        config.log("[ApiSdk] network.request uri=" + api.getObfuscatedUri() + " url=" + url);
        if (config.requestHeadersEnabled()) config.log("[ApiSdk] request.headers uri=" + api.getObfuscatedUri() + " headers=" + stringify(redactRequestHeaders(headers)));
        if (config.requestBodyEnabled()) config.log("[ApiSdk] request.body.network uri=" + api.getObfuscatedUri() + " body=" + stringify(body));
    }}

    public void logNetworkResponse(ApiDefinition api, Map<String, String> headers, byte[] body) {{
        if (!config.basicEnabled()) return;
        config.log("[ApiSdk] <-- uri=" + api.getObfuscatedUri());
        if (config.responseHeadersEnabled()) config.log("[ApiSdk] response.headers uri=" + api.getObfuscatedUri() + " headers=" + stringify(headers));
        if (config.responseBodyEnabled()) config.log("[ApiSdk] response.body.network uri=" + api.getObfuscatedUri() + " body=" + stringify(body));
    }}

    public void logDecodedResponseBody(ApiDefinition api, byte[] body) {{
        if (config.responseBodyEnabled()) config.log("[ApiSdk] response.body.decoded uri=" + api.getObfuscatedUri() + " body=" + stringify(body));
    }}

    public void logResponseEnvelope(ApiDefinition api, Map<String, Object> envelope) {{
        if (!config.responseBodyEnabled()) return;
        config.log("[ApiSdk] response.body.obfuscated uri=" + api.getObfuscatedUri() + " body=" + stringify(envelope));
    }}

    public void logProtobufResponse(ApiDefinition api, java.util.function.Supplier<Map<String, Object>> decoded) {{
        if (!config.responseBodyEnabled()) return;
        try {{
            Object restored = remapKeys(decoded.get(), java.util.Collections.emptyMap(), true);
            config.log("[ApiSdk] response.body.protobuf uri=" + api.getObfuscatedUri() + " body=" + stringify(restored));
        }} catch (RuntimeException ignored) {{
            // Logging must not change the decoded SDK response.
        }}
    }}

    private Map<String, String> redactRequestHeaders(Map<String, String> headers) {{
        Map<String, String> safe = new java.util.LinkedHashMap<>();
        for (Map.Entry<String, String> entry : headers.entrySet()) {{
            String key = entry.getKey();
            safe.put(key, key.equalsIgnoreCase("Authorization") || key.equalsIgnoreCase(
                    SdkDefaultHeaders.AUTHORIZATION_HEADER_NAME) ? "[REDACTED]" : entry.getValue());
        }}
        return safe;
    }}


    private Object remapKeys(Object value, Map<String, String> keyMap) {{
        return remapKeys(value, keyMap, false);
    }}

    private Object remapKeys(Object value, Map<String, String> keyMap, boolean redact) {{
        if (value instanceof Map<?, ?>) {{
            java.util.LinkedHashMap<String, Object> remapped = new java.util.LinkedHashMap<>();
            for (Map.Entry<?, ?> entry : ((Map<?, ?>) value).entrySet()) {{
                String key = String.valueOf(entry.getKey());
                String name = keyMap.getOrDefault(key, key);
                remapped.put(name, redact && sensitiveProtobufKey(name) ? "[REDACTED]" : remapKeys(entry.getValue(), keyMap, redact));
            }}
            return remapped;
        }}
        if (value instanceof Iterable<?>) {{
            List<Object> remapped = new ArrayList<>();
            for (Object item : (Iterable<?>) value) remapped.add(remapKeys(item, keyMap, redact));
            return remapped;
        }}
        return value;
    }}

    private boolean sensitiveProtobufKey(String name) {{
        String key = name.toLowerCase(java.util.Locale.ROOT).replace("_", "");
        return key.endsWith("token") || key.endsWith("password") || key.equals("authorization")
                || key.equals("smscode") || key.equals("otpcode");
    }}

    private String stringify(Object value) {{
        if (value == null) return "null";
        if (value instanceof byte[]) return stringifyBytes((byte[]) value);
        return String.valueOf(value);
    }}

    private String stringifyBytes(byte[] bytes) {{
        String utf8 = new String(bytes, StandardCharsets.UTF_8).replace("\\n", "\\\\n").replace("\\r", "\\\\r");
        String preview = utf8.length() > 4096 ? utf8.substring(0, 4096) + "..." : utf8;
        return "byte[](size=" + bytes.length + ", utf8=" + preview + ")";
    }}
}}
'''


def _tree_contains_type(node: FieldNode, target_type: str) -> bool:
    if normalize_type(getattr(node, "raw_type", "")) == target_type:
        return True
    for child in getattr(node, "children", {}).values():
        if _tree_contains_type(child, target_type):
            return True
    return False


def java_entity(c: SdkGenerateConfig, e: EntityDef) -> str:
    imports = set()

    for f in e.fields:
        jt = java_type(f.type_name)
        if "List<" in jt or jt == "List":
            imports.add("import java.util.List;")
        if "Map<" in jt or jt == "Map":
            imports.add("import java.util.Map;")
        if "BigDecimal" in jt:
            imports.add("import java.math.BigDecimal;")
        if "LocalDateTime" in jt:
            imports.add("import java.time.LocalDateTime;")
        if normalize_type(f.type_name) == "File":
            imports.add("import java.io.File;")

    import_text = ""
    if imports:
        import_text = "\n".join(sorted(imports)) + "\n\n"

    fields, methods = [], []

    for f in e.fields:
        n, t = java_safe(f.name), java_type(f.type_name)
        u = upper(n)
        fields.append(f"    private {t} {n};")
        methods.append(
            f"""    public {t} get{u}() {{
        return {n};
    }}

    public void set{u}({t} {n}) {{
        this.{n} = {n};
    }}
"""
        )

    return f"""package {c.package_name}.generated.entity;

{import_text}public class {e.name} {{

{chr(10).join(fields)}

{chr(10).join(methods)}
}}
"""


def normalize_protocol_value(protocol: Optional[str]) -> str:
    value = (protocol or "JSON").upper()
    if value == "PB":
        return "PROTOBUF"
    return value


def api_content_type(api: Dict[str, Any], default_protocol: str, api_doc: Optional[Dict[str, Any]] = None) -> str:
    protocol = effective_api_protocol(api_doc or {}, api, default_protocol)
    if protocol == MULTIPART_PROTOCOL:
        return "multipart/form-data"
    if protocol in ("FLATTEN_FORM", "FORM_WITH_JSON"):
        return "application/x-www-form-urlencoded"
    if protocol == "PROTOBUF":
        return "application/x-protobuf"
    return "application/json"


def api_returns_top_level_list(api: Dict[str, Any]) -> bool:
    """Heuristic for docs that describe data itself as a list while item fields are flat."""
    desc = str(api.get("uriDesc") or "").lower().replace("，", ",")
    return bool(
        re.search(r"返回\s*list|返回\s*列表|return\s+list|returns\s+list", desc)
    )


def _manifest_field_type(key_desc: str) -> str:
    return normalize_type(first_type_word(key_desc or ""))


def _manifest_fields(items: Any, api: Optional[Dict[str, Any]] = None, is_response: bool = False) -> List[Dict[str, Any]]:
    fields: List[Dict[str, Any]] = []
    forced_types = response_field_type_overrides(api or {}) if is_response else {}
    removed_fields = response_field_removals(api or {}) if is_response else request_field_removals(api or {})
    emitted_forced_paths: Set[str] = set()
    if not isinstance(items, list):
        return fields
    for item in items:
        if not isinstance(item, dict):
            continue
        original_key = str(item.get("originalKey") or "").strip()
        obfuscated_key = wire_key(item).strip()
        if not original_key:
            continue
        original_parts = original_key.split(".")
        if any(part in removed_fields for part in original_parts):
            continue
        obfuscated_parts = obfuscated_key.split(".") if obfuscated_key else []
        forced_index = next((index for index, part in enumerate(original_parts) if part in forced_types), None)
        forced_path = ".".join(original_parts[:forced_index + 1]) if forced_index is not None else None
        if forced_path:
            if forced_path in emitted_forced_paths:
                continue
            emitted_forced_paths.add(forced_path)
            forced_name = original_parts[forced_index] if forced_index is not None else forced_path.split(".")[-1]
            forced_obfuscated_path = ".".join(obfuscated_parts[:forced_index + 1]) if obfuscated_parts else ""
            desc = str(item.get("keyDesc") or "")
            fields.append({
                "path": forced_path,
                "name": forced_name,
                "sdkName": sdk_field_name(forced_name),
                "sdkPath": ".".join(sdk_field_name(part) for part in forced_path.split(".")),
                "type": forced_types[forced_name],
                "description": desc,
                "obfuscatedPath": forced_obfuscated_path,
                "depth": forced_path.count(".") + 1,
                "isList": False,
            })
            continue
        desc = str(item.get("keyDesc") or "")
        fields.append({
            "path": original_key,
            "name": original_key.split(".")[-1],
            "sdkName": sdk_field_name(original_key.split(".")[-1]),
            "sdkPath": ".".join(sdk_field_name(part) for part in original_key.split(".")),
            "type": _manifest_field_type(desc),
            "description": desc,
            "obfuscatedPath": obfuscated_key,
            "depth": original_key.count(".") + 1,
            "isList": _manifest_field_type(desc).lower().startswith("list"),
        })
    return fields


def _manifest_api_tags(api: Dict[str, Any]) -> List[str]:
    text = " ".join([
        str(api.get("originUri") or ""),
        str(api.get("uriDesc") or ""),
        " ".join(field.get("path", "") for field in _manifest_fields(api.get("showReqKeys", []), api=api)),
    ]).lower()
    candidates = {
        "login": ["login", "登录", "signin", "sign_in"],
        "register": ["register", "注册", "signup", "sign_up"],
        "otp": ["otp", "验证码", "captcha", "verify"],
        "user": ["user", "用户", "profile"],
        "loan": ["loan", "借款", "贷款", "credit"],
        "order": ["order", "订单"],
        "home": ["home", "首页"],
        "upload": ["upload", "上传"],
        "list": ["list", "列表"],
        "submit": ["submit", "提交"],
    }
    tags = []
    for tag, words in candidates.items():
        if any(word in text for word in words):
            tags.append(tag)
    return tags


def android_sdk_dependency_declarations(c: SdkGenerateConfig) -> List[dict]:
    """Producer-owned tested defaults; arbitrary libraries require explicit declarations."""
    if c.dependency_declarations is not None:
        return [dict(item) for item in c.dependency_declarations]
    defaults = {'okhttp': 'com.squareup.okhttp3:okhttp:4.12.0',
                'gson': 'com.google.code.gson:gson:2.11.0'}
    return [{'coordinate': defaults[name], 'configuration': 'implementation'}
            for name in (str(c.http_library).lower(), str(c.json_library).lower()) if name in defaults]


def build_api_manifest(api_doc: Dict[str, Any], c: SdkGenerateConfig) -> Dict[str, Any]:
    """生成供 APP/API/后续模块集成使用的接口能力清单，不参与 SDK 编译。"""
    api_doc = resolve_field_wire_keys(api_doc)
    default_protocol = api_doc.get("protocol", "JSON")
    response_code_key, response_msg_key, response_data_key = api_doc_response_body_keys(api_doc)
    apis = []
    for api in api_doc.get("apis", []) or []:
        if not isinstance(api, dict):
            continue
        base = api_class_name(api.get("originUri", ""))
        protocol = effective_api_protocol(api_doc, api, default_protocol)
        flatten_schema = deterministic_flatten_schema_for_api(api_doc, api)
        if is_protobuf_api(api, default_protocol):
            request_entity, response_entity = protobuf_req_resp_types(api, base)
        elif is_captcha_get_captcha_raw_binary_api(api):
            request_entity, response_entity = base + "Request", "ByteArray"
        elif is_security_get_web_page_content_string_response_api(api_doc, api, default_protocol):
            request_entity, response_entity = base + "Request", "String"
        else:
            request_entity, response_entity = base + "Request", base + "Response"
        apis.append({
            "id": base,
            "name": base,
            "description": str(api.get("uriDesc") or ""),
            "originUri": str(api.get("originUri") or ""),
            "obfuscatedUri": str(api.get("uri") or ""),
            "method": str(api.get("method") or api.get("requestMethod") or "POST").upper(),
            "protocol": protocol,
            "contentType": api_content_type(api, str(default_protocol), api_doc),
            "requestEntity": request_entity,
            "responseEntity": response_entity,
            "responseDataIsList": api_returns_top_level_list(api),
            "requestFlattened": bool(flatten_schema),
            "requestFields": _manifest_fields(api.get("showReqKeys", []), api=api, is_response=False),
            "responseFields": [] if response_entity in {"String", "ByteArray"} else _manifest_fields(api.get("showRespKeys", []), api=api, is_response=True),
            "tags": _manifest_api_tags(api),
        })
    return {
        "schemaVersion": 1,
        "kind": "api_manifest",
        "appid": c.appid,
        "language": c.language,
        "packageName": c.package_name,
        "sdkName": c.sdk_name,
        **({'dependencies': android_sdk_dependency_declarations(c)} if c.language in {'kotlin', 'java'} else {}),
        "responseEnvelope": {
            "codeKey": response_code_key,
            "messageKey": response_msg_key,
            "dataKey": response_data_key,
        },
        "apis": apis,
    }

def write_api_manifest_file(data: Dict[str, Any], output : Path) -> None:
    """写ai_generation_manifest.json文件"""
    (output / "ai_generation_manifest.json").write_text(json.dumps(data, ensure_ascii=False, indent=2),
                                                             encoding="utf-8")

def write_api_metadata_files(api_doc: Dict[str, Any], c: SdkGenerateConfig, output_path: Path, dependencies=None) -> None:
    """写入后续集成任务和 SDK zip 都需要读取的 API 清单。"""
    api_clean = json.dumps(api_doc, indent=2, ensure_ascii=False)
    api_manifest = build_api_manifest(api_doc, c)
    if dependencies is not None:
        api_manifest["dependencies"] = dependencies["dependencies"]
    output_path.mkdir(parents=True, exist_ok=True)
    (output_path / "api_clean.json").write_text(api_clean, encoding="utf-8")
    (output_path / "api_manifest.json").write_text(json.dumps(api_manifest, indent=2, ensure_ascii=False), encoding="utf-8")
    if dependencies is not None:
        (output_path / "sdk_dependencies.json").write_text(
            json.dumps(dependencies, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")


def reset_generated_output_dir(output_path: Path) -> None:
    """写入 SDK 生成文件前，先清空并重建输出目录。"""
    output_path = Path(output_path)
    if output_path.exists():
        if output_path.is_dir():
            shutil.rmtree(output_path)
        else:
            output_path.unlink()
    output_path.mkdir(parents=True, exist_ok=True)


def java_definition(
        c: SdkGenerateConfig,
        api_doc: Dict[str, Any],
        api: Dict[str, Any],
        base: str,
        default_protocol: str,
        response_code_key: str,
        response_msg_key: str,
        response_data_key: str,
        headers: Dict[str, str],
) -> str:
    protocol = effective_api_protocol(api_doc, api, default_protocol)
    return f'''package {c.package_name}.generated;

import {c.package_name}.ApiDefinition;
import {c.package_name}.ApiProtocol;
import java.util.*;

// originUri: {api.get("originUri", "")}
public final class {base}Definition {{
    public static final ApiDefinition DEFINITION = new ApiDefinition(
        "{esc(api.get("uri", ""))}",
        ApiProtocol.{protocol},
        SdkDefaultHeaders.HEADERS,
        "{esc(response_code_key)}",
        "{esc(response_msg_key)}",
        "{esc(response_data_key)}"
    );

    private {base}Definition() {{}}
}}
'''


def java_adapters(c: SdkGenerateConfig, base: str, req: str, resp: str,
                  req_root: FieldNode, resp_root: FieldNode,
                  flatten_schema: Optional[Dict[str, Any]] = None,
                  string_response: bool = False,
                  raw_binary_response: bool = False,
                  map_request_input: bool = False) -> str:
    needs_bigdecimal = _tree_contains_type(req_root, "BigDecimal") or _tree_contains_type(resp_root, "BigDecimal")

    extra_imports = []
    if needs_bigdecimal:
        extra_imports.append("import java.math.BigDecimal;")
    if _tree_contains_type(req_root, "LocalDateTime") or _tree_contains_type(resp_root, "LocalDateTime"):
        extra_imports.append("import java.time.LocalDateTime;")

    import_text = ""
    if extra_imports:
        import_text = "\n".join(sorted(extra_imports)) + "\n"

    response_adapter = "" if raw_binary_response else f'''final class {base}ResponseAdapter {{

    public static String fromObfuscatedData(Object data) {{
        return data == null ? "" : (data instanceof String ? (String) data : "");
    }}
}}''' if string_response else f'''final class {base}ResponseAdapter {{

    @SuppressWarnings("unchecked")
    public static {resp} fromObfuscatedData(Object data) {{
        if (data == null) {{
            return fromObfuscatedMap(new LinkedHashMap<>());
        }}
        if (data instanceof Map<?, ?>) {{
            Map<String, Object> map = new LinkedHashMap<>();
            for (Map.Entry<?, ?> entry : ((Map<?, ?>) data).entrySet()) {{
                map.put(String.valueOf(entry.getKey()), entry.getValue());
            }}
            return fromObfuscatedMap(map);
        }}
        return ({resp}) data;
    }}

    public static List<{resp}> listFromObfuscatedData(Object data) {{
        List<{resp}> result = new ArrayList<>();
        if (data == null) {{
            return result;
        }}
        if (!(data instanceof List<?>)) {{
            throw new IllegalStateException("Response data is not a list");
        }}
        for (Object item : (List<?>) data) {{
            result.add(fromObfuscatedData(item));
        }}
        return result;
    }}

    @SuppressWarnings("unchecked")
    public static {resp} fromObfuscatedMap(Map<String, Object> map) {{
        {resp} result = new {resp}();
{java_decode_object(resp, "result", "map", resp_root, "        ")}
        return result;
    }}
}}'''

    request_from_map_method = f'''

    @SuppressWarnings("unchecked")
    public static {req} fromObfuscatedMap(Map<String, Object> map) {{
        {req} result = new {req}();
{java_decode_object(req, "result", "map", req_root, "        ")}
        return result;
    }}''' if map_request_input else ""

    return f"""package {c.package_name}.generated;

import java.util.*;
{import_text}import {c.package_name}.generated.entity.*;

final class {base}RequestAdapter {{

    public static Map<String, Object> toObfuscatedMap({req} value) {{
        Map<String, Object> map = new LinkedHashMap<>();
{java_encode_object("value", "map", req_root, "        ", req)}
        return map;
    }}
{request_from_map_method}
{java_flatten_adapter_methods(req, flatten_schema)}
}}

{response_adapter}
"""


def java_encode_object(accessor: str, map_name: str, node: FieldNode, indent: str, owner_name: str) -> str:
    lines = []
    for ch in node.children.values():
        getter = f"{accessor}.get{upper(java_safe(ch.name))}()"
        key = esc(ch.obfuscated_name)
        expr = java_encode_value(getter, ch, indent, owner_name)
        lines.append(f'{indent}{map_name}.put("{key}", {expr});')
    return "\n".join(lines)


def java_flatten_read_expr(source_expr: str, key: str) -> str:
    if source_expr == "json":
        return f'{source_expr}.get("{esc(key)}")'
    return f'readValue({source_expr}, "{esc(key)}")'


def java_flatten_has_expr(source_expr: str, key: str) -> str:
    if source_expr == "json":
        return f'{source_expr}.containsKey("{esc(key)}")'
    return f'hasValue({source_expr}, "{esc(key)}")'


def java_emit_flatten_object(properties: List[Dict[str, Any]], source_expr: str, target_expr: str,
                             indent: str, counter: List[int]) -> List[str]:
    lines: List[str] = []
    for prop in properties:
        key = str(prop.get("key"))
        nested = flatten_schema_properties(prop)
        if not nested:
            lines.append(f"{indent}{target_expr}.add({java_flatten_read_expr(source_expr, key)});")
            continue
        value_var = f"value{counter[0]}"
        counter[0] += 1
        lines.append(f"{indent}Object {value_var} = {java_flatten_read_expr(source_expr, key)};")
        lines.append(f"{indent}if (!{java_flatten_has_expr(source_expr, key)} || {value_var} == null) {{")
        lines.append(f"{indent}    {target_expr}.add(null);")
        lines.append(f"{indent}}} else {{")
        if bool(prop.get("list", False)):
            list_var = f"list{counter[0]}"
            item_var = f"item{counter[0]}"
            array_var = f"array{counter[0]}"
            counter[0] += 1
            lines.append(f"{indent}    List<?> {list_var} = asList({value_var});")
            lines.append(f"{indent}    if ({list_var} == null) {{")
            lines.append(f"{indent}        {target_expr}.add(null);")
            lines.append(f"{indent}    }} else {{")
            lines.append(f"{indent}        List<Object> {array_var} = new ArrayList<>();")
            lines.append(f"{indent}        for (Object {item_var} : {list_var}) {{")
            element_var = f"element{counter[0]}"
            counter[0] += 1
            lines.append(f"{indent}            List<Object> {element_var} = new ArrayList<>();")
            lines.extend(java_emit_flatten_object(nested, item_var, element_var, indent + "            ", counter))
            lines.append(f"{indent}            {array_var}.add({element_var});")
            lines.append(f"{indent}        }}")
            lines.append(f"{indent}        {target_expr}.add({array_var});")
            lines.append(f"{indent}    }}")
        else:
            array_var = f"array{counter[0]}"
            counter[0] += 1
            lines.append(f"{indent}    List<Object> {array_var} = new ArrayList<>();")
            lines.extend(java_emit_flatten_object(nested, value_var, array_var, indent + "    ", counter))
            lines.append(f"{indent}    {target_expr}.add({array_var});")
        lines.append(f"{indent}}}")
    return lines


def java_flatten_adapter_methods(req: str, flatten_schema: Optional[Dict[str, Any]]) -> str:
    props = flatten_schema_properties(flatten_schema)
    if not props:
        return ""
    body = "\n".join(java_emit_flatten_object(props, "json", "list", "        ", [0]))
    return f'''

    public static List<Object> toFlattenArray({req} value) {{
        Map<String, Object> json = toObfuscatedMap(value);
        List<Object> list = new ArrayList<>();
{body}
        return list;
    }}

    @SuppressWarnings("unchecked")
    private static List<?> asList(Object value) {{
        if (value instanceof List<?>) return (List<?>) value;
        if (value != null && value.getClass().isArray()) {{
            int length = java.lang.reflect.Array.getLength(value);
            List<Object> result = new ArrayList<>(length);
            for (int i = 0; i < length; i++) result.add(java.lang.reflect.Array.get(value, i));
            return result;
        }}
        return null;
    }}

    @SuppressWarnings("unchecked")
    private static Object readValue(Object value, String key) {{
        if (value instanceof Map<?, ?>) return ((Map<String, Object>) value).get(key);
        return null;
    }}

    private static boolean hasValue(Object value, String key) {{
        if (value instanceof Map<?, ?>) return ((Map<?, ?>) value).containsKey(key);
        return false;
    }}'''


def java_encode_value(getter: str, node: FieldNode, indent: str, owner_name: str) -> str:
    raw = normalize_type(node.raw_type)
    if raw == "LocalDateTime":
        return f"{getter} == null ? null : {getter}.toString()"
    if not node.children or raw in PRIMITIVE_TYPES:
        return getter

    if raw.lower().startswith("list"):
        item_type = parse_list_generic(raw) or (owner_name + infer_entity_name(node.name, True))
        nested = java_encode_object("item", "itemMap", node, indent + "            ", item_type)
        return (
            f"{getter} == null ? null : {getter}.stream().map(item -> {{\n"
            f"{indent}    Map<String, Object> itemMap = new LinkedHashMap<>();\n"
            f"{nested}\n"
            f"{indent}    return itemMap;\n"
            f"{indent}}}).collect(java.util.stream.Collectors.toList())"
        )

    nested_type = java_type(raw) if raw not in ("Any", "Object") else owner_name + infer_entity_name(node.name, False)
    nested = java_encode_object("nestedValue", "nestedMap", node, indent + "        ", nested_type)
    return (
        f"{getter} == null ? null : (new java.util.function.Function<Object, Map<String, Object>>() {{\n"
        f"{indent}    @Override\n"
        f"{indent}    public Map<String, Object> apply(Object nestedObject) {{\n"
        f"{indent}        {nested_type} nestedValue = ({nested_type}) nestedObject;\n"
        f"{indent}        Map<String, Object> nestedMap = new LinkedHashMap<>();\n"
        f"{nested}\n"
        f"{indent}        return nestedMap;\n"
        f"{indent}    }}\n"
        f"{indent}}}).apply({getter})"
    )


def java_decode_object(owner_name: str, target: str, map_name: str, node: FieldNode, indent: str,
                       suffix: str = "") -> str:
    lines = []

    for index, ch in enumerate(node.children.values()):
        setter = f"{target}.set{upper(java_safe(ch.name))}"
        key = esc(ch.obfuscated_name)
        raw = normalize_type(ch.raw_type)

        if ch.children and raw not in PRIMITIVE_TYPES:
            var_suffix = f"{suffix}_{index}"
            if raw.lower().startswith("list"):
                item_type = parse_list_generic(raw) or (owner_name + infer_entity_name(ch.name, True))
                var_raw = f"raw{var_suffix}"
                var_list = f"list{var_suffix}"
                var_item = f"item{var_suffix}"
                var_map = f"itemMap{var_suffix}"
                var_value = f"value{var_suffix}"

                lines.append(f'{indent}Object {var_raw} = {map_name}.get("{key}");')
                lines.append(f'{indent}if ({var_raw} instanceof List<?>) {{')
                lines.append(f'{indent}    List<{item_type}> {var_list} = new ArrayList<>();')
                lines.append(f'{indent}    for (Object {var_item} : (List<?>) {var_raw}) {{')
                lines.append(f'{indent}        if ({var_item} instanceof Map<?, ?>) {{')
                lines.append(f'{indent}            Map<String, Object> {var_map} = (Map<String, Object>) {var_item};')
                lines.append(f'{indent}            {item_type} {var_value} = new {item_type}();')
                nested = java_decode_object(item_type, var_value, var_map, ch, indent + "            ", var_suffix)
                if nested:
                    lines.append(nested)
                lines.append(f'{indent}            {var_list}.add({var_value});')
                lines.append(f'{indent}        }}')
                lines.append(f'{indent}    }}')
                lines.append(f'{indent}    {setter}({var_list});')
                lines.append(f'{indent}}}')
            else:
                obj_type = owner_name + infer_entity_name(ch.name, False)
                var_raw = f"raw{var_suffix}"
                var_map = f"nestedMap{var_suffix}"
                var_value = f"value{var_suffix}"

                lines.append(f'{indent}Object {var_raw} = {map_name}.get("{key}");')
                lines.append(f'{indent}if ({var_raw} instanceof Map<?, ?>) {{')
                lines.append(f'{indent}    Map<String, Object> {var_map} = (Map<String, Object>) {var_raw};')
                lines.append(f'{indent}    {obj_type} {var_value} = new {obj_type}();')
                nested = java_decode_object(obj_type, var_value, var_map, ch, indent + "    ", var_suffix)
                if nested:
                    lines.append(nested)
                lines.append(f'{indent}    {setter}({var_value});')
                lines.append(f'{indent}}}')
        else:
            source_expr = f'{map_name}.get("{key}")'
            decoded_expr = java_decode_cast(source_expr, raw)
            lines.append(f'{indent}{setter}({decoded_expr});')

    return "\n".join(lines)


def java_decode_cast(expr: str, raw_type: str) -> str:
    typ = java_type(normalize_type(raw_type))

    if typ == "LocalDateTime":
        return f"{expr} instanceof LocalDateTime ? (LocalDateTime) {expr} : ({expr} == null ? null : LocalDateTime.parse(String.valueOf({expr})))"
    if typ == "String":
        return f"{expr} == null ? null : String.valueOf({expr})"
    if typ == "Integer":
        return f"{expr} instanceof Number ? ((Number) {expr}).intValue() : ({expr} == null ? null : Integer.valueOf(String.valueOf({expr})))"
    if typ == "Long":
        return f"{expr} instanceof Number ? ((Number) {expr}).longValue() : ({expr} == null ? null : Long.valueOf(String.valueOf({expr})))"
    if typ == "Double":
        return f"{expr} instanceof Number ? ((Number) {expr}).doubleValue() : ({expr} == null ? null : Double.valueOf(String.valueOf({expr})))"
    if typ == "Float":
        return f"{expr} instanceof Number ? ((Number) {expr}).floatValue() : ({expr} == null ? null : Float.valueOf(String.valueOf({expr})))"
    if typ == "BigDecimal":
        return f"{expr} instanceof BigDecimal ? (BigDecimal) {expr} : ({expr} instanceof Number ? new BigDecimal(String.valueOf({expr})) : ({expr} == null ? null : new BigDecimal(String.valueOf({expr}))))"
    if typ == "Boolean":
        return f"(Boolean) {expr}"

    return f"({typ}) {expr}"


def java_api(c: SdkGenerateConfig, base: str, req: str, resp: str, response_is_list: bool = False,
             request_is_flatten_array: bool = False,
             raw_binary_response: bool = False,
             map_request_input: bool = False) -> str:
    if raw_binary_response:
        encoder = f"{base}RequestAdapter::toFlattenArray" if request_is_flatten_array else f"{base}RequestAdapter::toObfuscatedMap"
        return f'''package {c.package_name}.generated;

import {c.package_name}.SdkApiClient;
import {c.package_name}.generated.entity.{req};

public class {base}Api {{
    private final SdkApiClient client;
    public {base}Api(SdkApiClient client) {{ this.client = client; }}
    public byte[] execute({req} request) throws Exception {{
        return client.callRawBinary({base}Definition.DEFINITION, request, {encoder});
    }}
}}
'''
    return_type = f"List<{resp}>" if response_is_list else resp
    decoder = f"{base}ResponseAdapter::listFromObfuscatedData" if response_is_list else f"{base}ResponseAdapter::fromObfuscatedData"
    encoder = f"{base}RequestAdapter::toFlattenArray" if request_is_flatten_array else f"{base}RequestAdapter::toObfuscatedMap"
    list_import = "\nimport java.util.List;" if response_is_list else ""
    map_import = "\nimport java.util.Map;" if map_request_input else ""
    response_import = "" if resp in PRIMITIVE_TYPES else f"\nimport {c.package_name}.generated.entity.{resp};"
    map_execute = f'''
    public {return_type} execute(Map<String, Object> request) throws Exception {{
        return execute({base}RequestAdapter.fromObfuscatedMap(request));
    }}
''' if map_request_input else ""
    return f'''package {c.package_name}.generated;

import {c.package_name}.SdkApiClient;
import {c.package_name}.generated.entity.{req};
{response_import}{list_import}{map_import}

public class {base}Api {{
    private final SdkApiClient client;
    public {base}Api(SdkApiClient client) {{ this.client = client; }}
    public {return_type} execute({req} request) throws Exception {{
        return client.call({base}Definition.DEFINITION, request, {encoder}, {decoder});
    }}
{map_execute}    }}
    '''


def java_multipart_api(c: SdkGenerateConfig, api: Dict[str, Any], base: str, req: str, resp: str,
                       response_is_list: bool = False) -> str:
    return_type = f"List<{resp}>" if response_is_list else resp
    decoder = f"{base}ResponseAdapter::listFromObfuscatedData" if response_is_list else f"{base}ResponseAdapter::fromObfuscatedData"
    list_import = "\nimport java.util.List;" if response_is_list else ""
    file_name, file_key, fields = multipart_field_keys(api)
    field_lines = ["        Map<String, Object> fields = new LinkedHashMap<>();"]
    for original, obfuscated in fields:
        getter = f"request.get{upper(java_safe(original))}()"
        field_lines.append(f'        fields.put("{esc(obfuscated)}", {getter});')
    fields_code = "\n".join(field_lines)
    return f'''package {c.package_name}.generated;

import {c.package_name}.SdkApiClient;
import {c.package_name}.generated.entity.{req};
import {c.package_name}.generated.entity.{resp};
import java.util.LinkedHashMap;
import java.util.Map;{list_import}

public class {base}Api {{
    private final SdkApiClient client;
    public {base}Api(SdkApiClient client) {{ this.client = client; }}
    public {return_type} execute({req} request) throws Exception {{
{fields_code}
        if (request.get{upper(java_safe(file_name))}() == null) {{
            throw new IllegalArgumentException("{file_name} is required");
        }}
        return client.callMultipart(
            {base}Definition.DEFINITION,
            request.get{upper(java_safe(file_name))}(),
            "{esc(file_key)}",
            fields,
            {decoder}
        );
    }}
}}
'''


def java_protobuf_log_data(c: SdkGenerateConfig) -> str:
    return f'''package {c.package_name}.generated;

import com.google.protobuf.ByteString;
import com.google.protobuf.Descriptors;
import com.google.protobuf.Message;
import java.util.ArrayList;
import java.util.LinkedHashMap;
import java.util.List;
import java.util.Map;

final class SdkProtobufLogData {{
    private SdkProtobufLogData() {{ }}

    static Map<String, Object> fields(Message message) {{
        Map<String, Object> fields = new LinkedHashMap<>();
        for (Map.Entry<Descriptors.FieldDescriptor, Object> entry : message.getAllFields().entrySet()) {{
            fields.put(entry.getKey().getName(), printable(entry.getValue()));
        }}
        return fields;
    }}

    private static Object printable(Object value) {{
        if (value instanceof Message) return fields((Message) value);
        if (value instanceof List<?>) {{
            List<Object> result = new ArrayList<>();
            for (Object item : (List<?>) value) result.add(printable(item));
            return result;
        }}
        if (value instanceof ByteString) return "<bytes:" + ((ByteString) value).size() + ">";
        if (value instanceof Descriptors.EnumValueDescriptor) return ((Descriptors.EnumValueDescriptor) value).getName();
        return value;
    }}
}}
'''


def java_protobuf_api(c: SdkGenerateConfig, api: Dict[str, Any], base: str, req: str, resp: str) -> str:
    req_ref, resp_ref, imports = proto_jvm_type_references(api, c, base, req, resp)
    import_text = "\n".join([
        f"import {c.package_name}.SdkApiClient;",
        *(f"import {name};" for name in imports),
    ])

    if resp == "ByteArray":
        return f'''package {c.package_name}.generated;

{import_text}

public class {base}Api {{
    private final SdkApiClient client;
    public {base}Api(SdkApiClient client) {{ this.client = client; }}

    public byte[] execute({req_ref} request) throws Exception {{
        return client.callProtobuf(
            {base}Definition.DEFINITION,
            request,
            {req_ref}::toByteArray,
            bytes -> bytes
        );
    }}
}}
'''
    return f'''package {c.package_name}.generated;

{import_text}

public class {base}Api {{
    private final SdkApiClient client;
    public {base}Api(SdkApiClient client) {{ this.client = client; }}

    public {resp_ref} execute({req_ref} request) throws Exception {{
        return client.callProtobuf(
            {base}Definition.DEFINITION,
            request,
            {req_ref}::toByteArray,
            bytes -> {{
                {resp_ref} decoded = {resp_ref}.parseFrom(bytes);
                client.logProtobufResponse({base}Definition.DEFINITION, () -> SdkProtobufLogData.fields(decoded));
                return decoded;
            }}
        );
    }}
}}
'''


def java_registry(c: SdkGenerateConfig, entries: List[str]) -> str:
    joined_entries = "\n".join(entries)
    return f"""package {c.package_name}.generated;

import {c.package_name}.ApiDefinition;
import java.util.*;

public final class ApiRegistry {{
    public static final Map<String, ApiDefinition> DEFINITIONS;

    static {{
        Map<String, ApiDefinition> map = new LinkedHashMap<>();
{joined_entries}
        DEFINITIONS = Collections.unmodifiableMap(map);
    }}

    private ApiRegistry() {{}}
}}
"""


def java_encode(accessor: str, map_name: str, node: FieldNode, indent: str) -> str:
    lines = []
    for ch in node.children.values():
        lines.append(
            f'{indent}{map_name}.put("{esc(ch.obfuscated_name)}", {accessor}.get{upper(java_safe(ch.name))}());')
    return "\n".join(lines)


def java_decode(target: str, map_name: str, node: FieldNode, indent: str) -> str:
    lines = []
    for ch in node.children.values():
        lines.append(
            f'{indent}{target}.set{upper(java_safe(ch.name))}(({java_type(ch.raw_type)}) {map_name}.get("{esc(ch.obfuscated_name)}"));')
    return "\n".join(lines)


def tree_contains_type(node: FieldNode, type_name: str) -> bool:
    if normalize_type(node.raw_type) == type_name:
        return True
    return any(tree_contains_type(child, type_name) for child in node.children.values())


# Analyzer and utilities

class EntityAnalyzer:
    def __init__(self):
        self.entities: Dict[str, EntityDef] = {}

    def analyze(self, root: FieldNode, name: str) -> None:
        ent = self.entities.setdefault(name, EntityDef(name))
        self._fill(ent, root, owner_name=name)

    def _fill(self, ent: EntityDef, node: FieldNode, owner_name: str) -> None:
        existing = {f.name for f in ent.fields}
        for ch in node.children.values():
            if ch.name in existing:
                continue
            typ = self._type(ch, owner_name)
            ent.fields.append(EntityField(ch.name, typ, ch.obfuscated_name, ch))
            existing.add(ch.name)

    @staticmethod
    def _nested_entity_name(owner_name: str, node: FieldNode, is_list: bool) -> str:
        # 避免不同 API / 不同父节点下的同名节点互相污染字段类型。
        # 例如 A.installment.minRateProductId:String 与 B.installment.minRateProductId:Int
        # 不能共用同一个 Installment 实体。
        return owner_name + infer_entity_name(node.name, is_list)

    def _type(self, node: FieldNode, owner_name: str) -> str:
        raw = normalize_type(node.raw_type)
        if raw in PRIMITIVE_TYPES:
            return raw

        if raw.lower().startswith("list"):
            explicit = parse_list_generic(raw)
            normalized_inner = normalize_type(explicit) if explicit else None
            if normalized_inner in PRIMITIVE_TYPES:
                return f"List<{normalized_inner}>"

            inner = explicit or self._nested_entity_name(owner_name, node, True)
            self.entities.setdefault(inner, EntityDef(inner))
            self._fill(self.entities[inner], node, owner_name=inner)
            return f"List<{inner}>"

        if raw == "Object" or node.children:
            name = self._nested_entity_name(owner_name, node, False)
            self.entities.setdefault(name, EntityDef(name))
            self._fill(self.entities[name], node, owner_name=name)
            return name

        return raw


def parse_fields(items):
    return [FieldMeta(i.get("originalKey", ""), wire_key(i), i.get("keyDesc", "") or "") for i in items if
            i.get("originalKey") and wire_key(i)]


def build_tree(fields):
    root = FieldNode("root", "root", "Object")
    for f in fields:
        op, kp = f.original_key.split("."), f.key.split(".")
        node = root
        for idx, part in enumerate(op):
            obf = kp[idx] if idx < len(kp) else part
            node = node.children.setdefault(part, FieldNode(part, obf))
            node.obfuscated_name = obf
            if idx == len(op) - 1:
                node.raw_type = normalize_type(first_type_word(f.key_desc))
    return root


def build_request_tree(api: Dict[str, Any]) -> FieldNode:
    root = build_tree(parse_fields(api.get("showReqKeys", [])))
    apply_request_field_removals(root, api)
    return secure_field_tree(root)


def apply_request_field_removals(root: FieldNode, api: Dict[str, Any]) -> None:
    removals = request_field_removals(api)
    if not removals:
        return
    apply_field_removals(root, removals)


def build_response_tree(api: Dict[str, Any]) -> FieldNode:
    root = build_tree(parse_fields(api.get("showRespKeys", [])))
    apply_response_field_removals(root, api)
    apply_response_field_type_overrides(root, api)
    return secure_field_tree(root)


def apply_response_field_removals(root: FieldNode, api: Dict[str, Any]) -> None:
    removals = response_field_removals(api)
    if not removals:
        return
    apply_field_removals(root, removals)


def apply_field_removals(root: FieldNode, removals: Set[str]) -> None:
    if not removals:
        return

    def visit(node: FieldNode) -> None:
        for child_name in list(node.children.keys()):
            if child_name in removals:
                del node.children[child_name]
            else:
                visit(node.children[child_name])

    visit(root)


def apply_response_field_type_overrides(root: FieldNode, api: Dict[str, Any]) -> None:
    overrides = response_field_type_overrides(api)
    if not overrides:
        return

    def visit(node: FieldNode) -> None:
        for child in node.children.values():
            type_name = overrides.get(child.name)
            if type_name:
                child.raw_type = normalize_type(type_name)
                child.children = {}
            else:
                visit(child)

    visit(root)


def first_type_word(desc):
    text = (desc or "").strip().replace("，", ",").replace("：", ":").replace(" ", "")
    # 泛型类型里可能包含逗号，例如 Map<String,Object>,xxx。
    # 需要先识别完整泛型，不能直接按第一个逗号截断。
    generic = re.match(r"([A-Za-z0-9_]+[<＜][^>＞]+[>＞])", text)
    if generic:
        return generic.group(1)
    if "," in text:
        return text.split(",", 1)[0]
    if ":" in text:
        return text.split(":", 1)[0]
    m = re.match(r"([A-Za-z0-9_<>\[\]＜＞]+)", text)
    return m.group(1) if m else "Any"


def normalize_type(raw):
    value = raw or ""
    low = value.strip().lower().replace(" ", "")
    if low in {"file", "multipartfile", "uploadfile"}:
        return "File"
    if low in {"byte[]", "bytes", "bytearray", "uint8list"}:
        return "ByteArray"
    if low.startswith("list"):
        return value.strip() or "List"
    if low.startswith("map") or low.startswith("hashmap") or low.startswith("linkedhashmap") or low.startswith(
            "jsonobject"):
        return "Map"
    return {"string": "String", "str": "String", "integer": "Integer", "int": "Integer", "long": "Long",
            "bigdecimal": "BigDecimal", "decimal": "BigDecimal", "double": "Double", "float": "Float",
            "boolean": "Boolean", "bool": "Boolean", "object": "Object"}.get(low, value or "Any")


def parse_list_generic(raw):
    m = re.search(r"List\s*[<＜]\s*([A-Za-z0-9_]+)\s*[>＞]", raw or "")
    return m.group(1) if m else None


def infer_entity_name(field, is_list):
    base = upper(field)
    return (base[:-4] + "ListItem") if is_list and base.endswith("List") else (base + "Item" if is_list else base)


def api_class_name(uri):
    import hashlib
    return "A" + hashlib.sha256(str(uri or "").encode("utf-8")).hexdigest()[:16]


def sdk_field_name(name):
    import hashlib
    return "f" + hashlib.sha256(str(name).encode("utf-8")).hexdigest()[:16]


def secure_field_tree(root):
    for child in root.children.values():
        child.name = sdk_field_name(child.name)
        secure_field_tree(child)
    return root


def upper(s):
    parts = re.split(r"[^A-Za-z0-9]+", s or "")
    out = "".join(p[:1].upper() + p[1:] for p in parts if p)
    return ("Entity" + out) if out and out[0].isdigit() else (out or "AutoEntity")


def kt_safe(name):
    return f"`{name}`" if not re.match(r"^[A-Za-z_][A-Za-z0-9_]*$", name or "") or name in {"val", "var", "class",
                                                                                            "object", "fun", "when",
                                                                                            "is", "in"} else name


def java_safe(name):
    s = re.sub(r"[^A-Za-z0-9_]", "_", name or "")
    if not s or s[0].isdigit(): s = "field_" + s
    if s in {"class", "public", "private", "final", "new", "return", "void", "int", "long"}: s += "_"
    return s


def kt_type(t):
    t = normalize_type(t)
    if t.startswith("List<") and t.endswith(">"):
        inner = t[len("List<"):-1]
        return f"List<{kt_type(inner)}>"
    return {
        "Integer": "Int",
        "Int": "Int",
        "Long": "Long",
        "Double": "Double",
        "Float": "Float",
        "Boolean": "Boolean",
        "Bool": "Boolean",
        "String": "String",
        "BigDecimal": "BigDecimal",
        "ByteArray": "ByteArray",
        "byte[]": "ByteArray",
        "Any": "Any",
        "Map": "Map<String, Any?>",
    }.get(t, t)


def java_type(t):
    if t.startswith("List<"): return f"List<{java_type(t[5:-1])}>"
    return {"Integer": "Integer", "Int": "Integer", "Bool": "Boolean", "Any": "Object", "ByteArray": "byte[]",
            "byte[]": "byte[]", "Map": "Map<String, Object>", "File": "File"}.get(t, t)


def kt_cast(expr, t):
    typ = kt_type(normalize_type(t))
    if typ == "LocalDateTime":
        return (
            f"when (val v = {expr}) {{ "
            f"is LocalDateTime -> v; "
            f"is String -> runCatching {{ LocalDateTime.parse(v) }}.getOrNull(); "
            f"else -> null "
            f"}}"
        )
    if typ == "BigDecimal":
        return (
            f"when (val v = {expr}) {{ "
            f"is BigDecimal -> v; "
            f"is Number -> BigDecimal(v.toString()); "
            f"is String -> v.toBigDecimalOrNull(); "
            f"else -> null "
            f"}}"
        )
    if typ == "Int":
        return f"({expr} as? Number)?.toInt()"
    if typ == "Long":
        return f"({expr} as? Number)?.toLong()"
    if typ == "Double":
        return f"({expr} as? Number)?.toDouble()"
    if typ == "Float":
        return f"({expr} as? Number)?.toFloat()"
    return f"{expr} as? {typ}"


def esc(v):
    return str(v or "").replace("\\", "\\\\").replace('"', '\\"')


# Dart / Flutter templates

def dart_file(name: str) -> str:
    return to_snake(name) + ".dart"


def dart_entity_path(name: str) -> str:
    return f"lib/generated/entity/{dart_file(name)}"


def dart_gen_path(name: str) -> str:
    return f"lib/generated/{name}"








def dart_api_logging_config() -> str:
    return '''enum SdkApiLoggingLevel {
  none,
  basic,
  headers,
  body,
}

class SdkApiLoggingConfig {
  const SdkApiLoggingConfig({
    this.enabled = true,
    this.level = SdkApiLoggingLevel.body,
    this.logRequestHeaders = true,
    this.logRequestBody = true,
    this.logResponseHeaders = true,
    this.logResponseBody = true,
    this.logger,
  });

  final bool enabled;
  final SdkApiLoggingLevel level;
  final bool logRequestHeaders;
  final bool logRequestBody;
  final bool logResponseHeaders;
  final bool logResponseBody;
  final void Function(String)? logger;

  static const SdkApiLoggingConfig disabled = SdkApiLoggingConfig(enabled: false, level: SdkApiLoggingLevel.none);

  void log(String message) => (logger ?? print)(message);

  bool get basicEnabled => enabled && level != SdkApiLoggingLevel.none;
  bool get requestHeadersEnabled => basicEnabled && logRequestHeaders && (level == SdkApiLoggingLevel.headers || level == SdkApiLoggingLevel.body);
  bool get responseHeadersEnabled => basicEnabled && logResponseHeaders && (level == SdkApiLoggingLevel.headers || level == SdkApiLoggingLevel.body);
  bool get requestBodyEnabled => basicEnabled && logRequestBody && level == SdkApiLoggingLevel.body;
  bool get responseBodyEnabled => basicEnabled && logResponseBody && level == SdkApiLoggingLevel.body;
}
'''


def dart_api_logger(sdk_name: str) -> str:
    from .common_utils import normalize_dart_sdk_byte_logging
    sdk_file = to_snake(sdk_name)
    return normalize_dart_sdk_byte_logging(f'''import 'dart:typed_data';

import 'generated/sdk_default_headers.dart';
import 'sdk_api_logging_config.dart';

class SdkApiLogger {{
  const SdkApiLogger(this.config);

  final SdkApiLoggingConfig config;

  void logCallStart(dynamic api) {{
    if (!config.basicEnabled) return;
    final protocol = (api.protocol as Enum).name.toUpperCase();
    config.log('[ApiSdk] --> uri=${{api.obfuscatedUri}} protocol=$protocol');
  }}

  void logRequestData(dynamic api, Object? data) {{
    if (!config.requestBodyEnabled) return;
    config.log('[ApiSdk] request.body.obfuscated uri=${{api.obfuscatedUri}} body=${{_stringify(data)}}');
  }}

  void logRawRequestBody(dynamic api, String stage, Uint8List body) {{
    if (!config.requestBodyEnabled) return;
    config.log('[ApiSdk] request.rawBody.$stage uri=${{api.obfuscatedUri}} body=${{_stringify(body)}}');
  }}

  void logNetworkRequest(dynamic api, String url, Map<String, String> headers, Uint8List body) {{
    if (!config.basicEnabled) return;
    config.log('[ApiSdk] network.request uri=${{api.obfuscatedUri}} url=$url');
    if (config.requestHeadersEnabled) config.log('[ApiSdk] request.headers uri=${{api.obfuscatedUri}} headers=${{_stringify(redactRequestHeaders(headers))}}');
    if (config.requestBodyEnabled) config.log('[ApiSdk] request.body.network uri=${{api.obfuscatedUri}} body=${{_stringify(body)}}');
  }}

  void logNetworkResponse(dynamic api, Map<String, String> headers, Uint8List body, {{int? statusCode}}) {{
    if (!config.basicEnabled) return;
    config.log('[ApiSdk] <-- uri=${{api.obfuscatedUri}}${{statusCode == null ? '' : ' statusCode=$statusCode'}}');
    if (config.responseHeadersEnabled) config.log('[ApiSdk] response.headers uri=${{api.obfuscatedUri}} headers=${{_stringify(headers)}}');
    if (config.responseBodyEnabled) config.log('[ApiSdk] response.body.network uri=${{api.obfuscatedUri}} body=${{_stringify(body)}}');
  }}

  void logDecodedResponseBody(dynamic api, Uint8List body) {{
    if (config.responseBodyEnabled) config.log('[ApiSdk] response.body.decoded uri=${{api.obfuscatedUri}} body=${{_stringify(body)}}');
  }}

  void logResponseEnvelope(dynamic api, Map<String, dynamic> envelope) {{
    if (!config.responseBodyEnabled) return;
    config.log('[ApiSdk] response.body.obfuscated uri=${{api.obfuscatedUri}} body=${{_stringify(envelope)}}');
  }}

  void logProtobufResponse(dynamic api, Map<String, dynamic> Function() decoded) {{
    if (!config.responseBodyEnabled) return;
    try {{
      final restored = _remapKeys(decoded(), const <String, String>{{}}, redact: true);
      config.log('[ApiSdk] response.body.protobuf uri=${{api.obfuscatedUri}} body=${{_stringify(restored)}}');
    }} catch (_) {{
      // Logging must not change the decoded SDK response.
    }}
  }}

  Map<String, String> redactRequestHeaders(Map<String, String> headers) =>
      headers.map((key, value) => MapEntry(key,
          key.toLowerCase() == 'authorization' || key.toLowerCase() ==
              SdkDefaultHeaders.authorizationHeaderName.toLowerCase() ? '[REDACTED]' : value));


  Object? _remapKeys(Object? value, Map<String, String> keyMap, {{bool redact = false}}) {{
    if (value is Map) {{
      return value.map((key, item) {{
        final name = keyMap[key.toString()] ?? key.toString();
        return MapEntry(name, redact && _sensitiveProtobufKey(name) ? '[REDACTED]' : _remapKeys(item, keyMap, redact: redact));
      }});
    }}
    if (value is Iterable) return value.map((item) => _remapKeys(item, keyMap, redact: redact)).toList();
    return value;
  }}

  bool _sensitiveProtobufKey(String name) {{
    final key = name.toLowerCase().replaceAll('_', '');
    return key.endsWith('token') || key.endsWith('password') || const {{'authorization', 'smscode', 'otpcode'}}.contains(key);
  }}

  String _stringify(Object? value) {{
    if (value == null) return 'null';
    if (value is Uint8List) return _stringifyBytes(value);
    if (value is Map) {{
      final entries = value.entries.map((entry) => '${{entry.key}}=${{_stringify(entry.value)}}');
      return '{{${{entries.join(', ')}}}}';
    }}
    if (value is Iterable) return '[${{value.map(_stringify).join(', ')}}]';
    return value.toString();
  }}

  String _stringifyBytes(Uint8List bytes) {{
    final utf8 = String.fromCharCodes(bytes).replaceAll('\\n', '\\\\n').replaceAll('\\r', '\\\\r');
    final preview = utf8.length > 4096 ? '${{utf8.substring(0, 4096)}}...' : utf8;
    return 'Uint8List(size=${{bytes.length}}, utf8=$preview)';
  }}
}}
''')


def dart_type(t: str) -> str:
    t = normalize_type(t)
    if t.startswith("List<") and t.endswith(">"):
        return f"List<{dart_type(t[5:-1])}>"
    return {
        "String": "String",
        "Integer": "int",
        "Int": "int",
        "Long": "int",
        "Double": "double",
        "Float": "double",
        "Boolean": "bool",
        "Bool": "bool",
        "BigDecimal": "String",
        "LocalDateTime": "DateTime",
        "ByteArray": "Uint8List",
        "byte[]": "Uint8List",
        "Any": "dynamic",
        "Map": "Map<String, dynamic>",
        "File": "Uint8List",
    }.get(t, t)


def dart_type_dependencies(type_name: str, all_entity_names: Set[str]) -> Set[str]:
    result: Set[str] = set()
    t = normalize_type(type_name)

    if t.startswith("List<") and t.endswith(">"):
        result |= dart_type_dependencies(t[len("List<"):-1], all_entity_names)
        return result

    if t in all_entity_names:
        result.add(t)

    return result


def dart_safe(name: str) -> str:
    reserved = {
        "class", "final", "const", "var", "void", "new", "return", "if", "else",
        "for", "while", "switch", "case", "default", "break", "continue", "true",
        "false", "null", "in", "is", "as", "async", "await", "yield", "try", "catch",
        "throw", "rethrow", "extends", "implements", "with", "mixin", "enum", "import",
        "export", "library", "part", "this", "super", "static", "get", "set"
    }
    s = re.sub(r"[^A-Za-z0-9_]", "_", name or "")
    s = s.strip("_") or s
    if not s or s[0].isdigit():
        s = "field_" + s
    if s in reserved:
        s += "_"
    return s


def dart_entity(e: EntityDef, all_entity_names: Optional[Set[str]] = None) -> str:
    all_entity_names = all_entity_names or set()

    import_lines = set()
    if any("Uint8List" in dart_type(f.type_name) for f in e.fields):
        import_lines.add("import 'dart:typed_data';")
    for f in e.fields:
        for dep in dart_type_dependencies(f.type_name, all_entity_names):
            if dep != e.name:
                import_lines.add(f"import '{dart_file(dep)}';")

    imports = ""
    if import_lines:
        imports = "\n".join(sorted(import_lines)) + "\n\n"

    # 空实体：避免生成 const Xxx({ }); 这种空命名参数构造。
    if not e.fields:
        return f"""{imports}class {e.name} {{
  const {e.name}();

  Map<String, dynamic> toJson() {{
    return {{}};
  }}

  factory {e.name}.fromJson(Map<String, dynamic> json) {{
    return const {e.name}();
  }}
}}
"""

    fields = []
    ctor = []
    to_json = []
    from_json = []

    for f in e.fields:
        fn = dart_safe(f.name)
        dt = dart_type(f.type_name)
        fields.append(f"  final {dt}? {fn};")
        ctor.append(f"    this.{fn},")
        to_json.append(f"      '{dart_escape(f.obfuscated_name)}': {dart_to_json_value(fn, f.type_name)},")
        from_json.append(f"      {fn}: {dart_from_json_value(f.obfuscated_name, f.type_name)},")

    return f"""{imports}class {e.name} {{
{chr(10).join(fields)}

  const {e.name}({{
{chr(10).join(ctor)}
  }});

  Map<String, dynamic> toJson() {{
    return {{
{chr(10).join(to_json)}
    }};
  }}

  factory {e.name}.fromJson(Map<String, dynamic> json) {{
    return {e.name}(
{chr(10).join(from_json)}
    );
  }}
}}
"""


def dart_to_json_value(field_name: str, type_name: str) -> str:
    dt = dart_type(type_name)
    if dt == "DateTime":
        return f"{field_name}?.toIso8601String()"
    if type_name.startswith("List<"):
        inner = type_name[5:-1]
        inner_dt = dart_type(inner)
        if inner_dt not in {"String", "int", "double", "bool", "dynamic",
                            "Uint8List"} and inner_dt != "Map<String, dynamic>":
            return f"{field_name}?.map((e) => e.toJson()).toList()"
    if dt not in {"String", "int", "double", "bool", "dynamic", "Uint8List",
                  "Map<String, dynamic>"} and not dt.startswith("List<"):
        return f"{field_name}?.toJson()"
    return field_name


def dart_from_json_value(original_name: str, type_name: str) -> str:
    key = original_name.replace("'", "\\'")
    dt = dart_type(type_name)

    if type_name.startswith("List<"):
        inner = type_name[5:-1]
        return dart_list_from_json(f"json['{key}']", inner)

    if dt == "String":
        return f"json['{key}']?.toString()"
    if dt == "DateTime":
        return f"DateTime.tryParse(json['{key}']?.toString() ?? '')"
    if dt == "int":
        return f"(json['{key}'] as num?)?.toInt()"
    if dt == "double":
        return f"(json['{key}'] as num?)?.toDouble()"
    if dt == "bool":
        return f"json['{key}'] as bool?"
    if dt == "Uint8List":
        return f"json['{key}'] as Uint8List?"
    if dt == "Map<String, dynamic>":
        return f"json['{key}'] as Map<String, dynamic>?"
    if dt == "dynamic":
        return f"json['{key}']"
    return f"json['{key}'] == null ? null : {type_name}.fromJson(json['{key}'] as Map<String, dynamic>)"


def dart_list_from_json(expr: str, item_type: str) -> str:
    dt = dart_type(item_type)
    if dt == "int":
        return f"({expr} as List?)?.map((e) => (e as num).toInt()).toList()"
    if dt == "double":
        return f"({expr} as List?)?.map((e) => (e as num).toDouble()).toList()"
    if dt == "String":
        return f"({expr} as List?)?.map((e) => e.toString()).toList()"
    if dt == "bool":
        return f"({expr} as List?)?.cast<bool>()"
    if dt == "Uint8List":
        return f"{expr} as List<Uint8List>?"
    if dt == "Map<String, dynamic>":
        return f"({expr} as List?)?.cast<Map<String, dynamic>>()"
    return f"({expr} as List?)?.map((e) => {item_type}.fromJson(e as Map<String, dynamic>)).toList()"


def dart_crypto_algorithm_value(algorithm: str) -> str:
    mapping = {
        "xor": "xor",
        "caesar": "caesar",
        "vigenere": "vigenere",
    }
    return mapping.get(str(algorithm).lower(), str(algorithm).lower())


def dart_protocol_value(protocol: str) -> str:
    protocol = normalize_protocol_value(protocol)
    return {
        "JSON": "json",
        "FLATTEN_FORM": "flattenForm",
        "FORM_WITH_JSON": "formWithJson",
        "PROTOBUF": "protobuf",
        "MULTIPART": "multipart",
    }.get(protocol, protocol[0:1].lower() + protocol[1:])


def dart_definition(
        api_doc: Dict[str, Any],
        api: Dict[str, Any],
        base: str,
        default_protocol: str,
        sdk_name: str,
        response_code_key: str,
        response_msg_key: str,
        response_data_key: str,
        headers: Dict[str, str],
) -> str:
    protocol = _dart_protocol_token(effective_api_protocol(api_doc, api, default_protocol))
    return f'''import '../{to_snake(sdk_name)}.dart' show ApiDefinition, ApiProtocol;
import 'sdk_default_headers.dart';
import 'sdk_request_encryption_config.dart';

// originUri: {api.get("originUri", "")}
class {base}Definition {{
  static final ApiDefinition definition = ApiDefinition(
    obfuscatedUri: '{dart_escape(api.get("uri", ""))}',
    protocol: ApiProtocol.{protocol},
    defaultHeaders: SdkDefaultHeaders.headers,
    responseCodeKey: '{dart_escape(response_code_key)}',
    responseMsgKey: '{dart_escape(response_msg_key)}',
    responseDataKey: '{dart_escape(response_data_key)}',
  );
}}
'''


def dart_flatten_read_expr(source_expr: str, key: str) -> str:
    return f"{source_expr}['{dart_escape(key)}']"


def dart_flatten_has_expr(source_expr: str, key: str) -> str:
    return f"{source_expr}.containsKey('{dart_escape(key)}')"


def dart_emit_flatten_object(properties: List[Dict[str, Any]], source_expr: str, target_expr: str,
                             indent: str, counter: List[int]) -> List[str]:
    lines: List[str] = []
    for prop in properties:
        key = str(prop.get("key"))
        nested = flatten_schema_properties(prop)
        if not nested:
            lines.append(f"{indent}{target_expr}.add({dart_flatten_read_expr(source_expr, key)});")
            continue
        value_var = f"value{counter[0]}"
        counter[0] += 1
        lines.append(f"{indent}final {value_var} = {dart_flatten_read_expr(source_expr, key)};")
        lines.append(f"{indent}if (!{dart_flatten_has_expr(source_expr, key)} || {value_var} == null) {{")
        lines.append(f"{indent}  {target_expr}.add(null);")
        lines.append(f"{indent}}} else {{")
        if bool(prop.get("list", False)):
            list_var = f"list{counter[0]}"
            item_var = f"item{counter[0]}"
            array_var = f"array{counter[0]}"
            counter[0] += 1
            lines.append(f"{indent}  final {list_var} = _asList({value_var});")
            lines.append(f"{indent}  if ({list_var} == null) {{")
            lines.append(f"{indent}    {target_expr}.add(null);")
            lines.append(f"{indent}  }} else {{")
            lines.append(f"{indent}    final {array_var} = <dynamic>[];")
            lines.append(f"{indent}    for (final {item_var} in {list_var}) {{")
            element_var = f"element{counter[0]}"
            counter[0] += 1
            lines.append(f"{indent}      final {element_var} = <dynamic>[];")
            lines.extend(dart_emit_flatten_object(nested, item_var, element_var, indent + "      ", counter))
            lines.append(f"{indent}      {array_var}.add({element_var});")
            lines.append(f"{indent}    }}")
            lines.append(f"{indent}    {target_expr}.add({array_var});")
            lines.append(f"{indent}  }}")
        else:
            array_var = f"array{counter[0]}"
            counter[0] += 1
            lines.append(f"{indent}  final {array_var} = <dynamic>[];")
            lines.extend(dart_emit_flatten_object(nested, value_var, array_var, indent + "  ", counter))
            lines.append(f"{indent}  {target_expr}.add({array_var});")
        lines.append(f"{indent}}}")
    return lines


def dart_flatten_adapter_methods(flatten_schema: Optional[Dict[str, Any]]) -> str:
    props = flatten_schema_properties(flatten_schema)
    if not props:
        return ""
    body = "\n".join(dart_emit_flatten_object(props, "json", "list", "    ", [0]))
    return f'''

  static List<dynamic> toFlattenArray(dynamic value) {{
    final json = toObfuscatedMap(value);
    final list = <dynamic>[];
{body}
    return list;
  }}

  static List<dynamic>? _asList(dynamic value) {{
    if (value is List) {{
      return value;
    }}
    return null;
  }}'''


def dart_adapters(base: str, req: str, resp: str, req_root: FieldNode, resp_root: FieldNode,
                  entity_names: Optional[Set[str]] = None,
                  flatten_schema: Optional[Dict[str, Any]] = None,
                  string_response: bool = False,
                  raw_binary_response: bool = False,
                  map_request_input: bool = False) -> str:
    entity_names = entity_names or {req, resp}
    imports = set()
    for name in entity_names:
        imports.add(f"import 'entity/{dart_file(name)}';")

    import_text = "\n".join(sorted(imports))

    response_adapter = "" if raw_binary_response else f'''class {base}ResponseAdapter {{
  static String fromObfuscatedData(dynamic data) {{
    return data == null ? '' : (data is String ? data : '');
  }}
}}''' if string_response else f'''class {base}ResponseAdapter {{
  static {resp} fromObfuscatedData(dynamic data) {{
    if (data == null) {{
      return fromObfuscatedMap(<String, dynamic>{{}});
    }}
    if (data is Map<String, dynamic>) {{
      return fromObfuscatedMap(data);
    }}
    if (data is Map) {{
      return fromObfuscatedMap(data.map((key, value) => MapEntry(key.toString(), value)));
    }}
    return data as {resp};
  }}

  static List<{resp}> listFromObfuscatedData(dynamic data) {{
    if (data == null) {{
      return <{resp}>[];
    }}
    if (data is! List) {{
      throw StateError('Response data is not a list');
    }}
    return data.map((item) => fromObfuscatedData(item)).toList();
  }}

  static {resp} fromObfuscatedMap(Map<String, dynamic> map) {{
    return {resp}(
{dart_decode_object(resp, 'map', resp_root, '      ')}
    );
  }}
}}'''

    request_from_map_method = f'''

  static {req} fromObfuscatedMap(Map<String, dynamic> map) {{
    return {req}(
{dart_decode_object(req, 'map', req_root, '      ')}
    );
  }}''' if map_request_input else ""

    return f"""{import_text}

class {base}RequestAdapter {{
  static Map<String, dynamic> toObfuscatedMap({req} value) {{
    return {{
{dart_encode_object('value', req_root, '      ')}
    }};
  }}
{request_from_map_method}
{dart_flatten_adapter_methods(flatten_schema)}
}}

{response_adapter}
"""


def dart_api(base: str, req: str, resp: str, sdk_name: str, response_is_list: bool = False,
             request_is_flatten_array: bool = False,
             raw_binary_response: bool = False,
             map_request_input: bool = False) -> str:
    if raw_binary_response:
        encoder = f"{base}RequestAdapter.toFlattenArray" if request_is_flatten_array else f"{base}RequestAdapter.toObfuscatedMap"
        return f"""import 'dart:typed_data';

import '../{to_snake(sdk_name)}.dart' show SdkApiClient;
import 'entity/{dart_file(req)}';
import '{to_snake(base)}_definition.dart';
import '{to_snake(base)}_adapters.dart';

class {base}Api {{
  final SdkApiClient client;

  const {base}Api(this.client);

  Future<Uint8List> execute({req} request) {{
    return client.callRawBinary<{req}>(
      api: {base}Definition.definition,
      request: request,
      requestEncoder: {encoder},
    );
  }}
}}
"""
    return_type = f"List<{resp}>" if response_is_list else resp
    decoder = f"{base}ResponseAdapter.listFromObfuscatedData" if response_is_list else f"{base}ResponseAdapter.fromObfuscatedData"
    encoder = f"{base}RequestAdapter.toFlattenArray" if request_is_flatten_array else f"{base}RequestAdapter.toObfuscatedMap"
    response_import = "" if resp in PRIMITIVE_TYPES else f"import 'entity/{dart_file(resp)}';\n"
    map_execute = f'''

  Future<{return_type}> executeMap(Map<String, dynamic> request) {{
    return execute({base}RequestAdapter.fromObfuscatedMap(request));
  }}''' if map_request_input else ""
    return f"""import '../{to_snake(sdk_name)}.dart' show SdkApiClient;
import 'entity/{dart_file(req)}';
{response_import}import '{to_snake(base)}_definition.dart';
import '{to_snake(base)}_adapters.dart';

class {base}Api {{
  final SdkApiClient client;

  const {base}Api(this.client);

  Future<{return_type}> execute({req} request) {{
    return client.call<{req}, {return_type}>(
      api: {base}Definition.definition,
      request: request,
      requestEncoder: {encoder},
      responseDecoder: {decoder},
    );
  }}
{map_execute}
}}
"""


def dart_multipart_api(c: SdkGenerateConfig, api: Dict[str, Any], base: str, req: str, resp: str,
                       sdk_name: str, response_is_list: bool = False) -> str:
    return_type = f"List<{resp}>" if response_is_list else resp
    decoder = f"{base}ResponseAdapter.listFromObfuscatedData" if response_is_list else f"{base}ResponseAdapter.fromObfuscatedData"
    file_name, file_key, fields = multipart_field_keys(api)
    field_lines = []
    for original, obfuscated in fields:
        field_lines.append(f"        '{dart_escape(obfuscated)}': request.{dart_safe(original)},")
    fields_literal = "<String, dynamic>{\n" + "\n".join(field_lines) + "\n      }" if field_lines else "const <String, dynamic>{}"
    return f"""import '../{to_snake(sdk_name)}.dart' show SdkApiClient;
import 'entity/{dart_file(req)}';
import 'entity/{dart_file(resp)}';
import '{to_snake(base)}_definition.dart';
import '{to_snake(base)}_adapters.dart';

class {base}Api {{
  final SdkApiClient client;

  const {base}Api(this.client);

  Future<{return_type}> execute({req} request) {{
    final file = request.{dart_safe(file_name)};
    if (file == null) {{
      throw ArgumentError('{dart_escape(file_name)} is required');
    }}
    return client.callMultipart<{return_type}>(
      api: {base}Definition.definition,
      fileFieldName: '{dart_escape(file_key)}',
      fileBytes: file,
      fileName: 'upload.bin',
      formFields: {fields_literal},
      responseDecoder: {decoder},
    );
  }}
}}
"""


def dart_protobuf_api(c: SdkGenerateConfig, api: Dict[str, Any], base: str, req: str, resp: str, sdk_name: str) -> str:
    api_file_path = dart_gen_path(to_snake(base) + "_api.dart")
    pb_import = proto_dart_import_path(c, api, api_file_path)

    if resp == "ByteArray":
        return f'''import 'dart:typed_data';

import '{pb_import}';
import '../{to_snake(sdk_name)}.dart' show SdkApiClient;
import '{to_snake(base)}_definition.dart';

class {base}Api {{
  final SdkApiClient client;

  const {base}Api(this.client);

  Future<Uint8List> execute({req} request) {{
    return client.callProtobuf<{req}, Uint8List>(
      api: {base}Definition.definition,
      request: request,
      requestEncoder: (value) => Uint8List.fromList(value.writeToBuffer()),
      responseDecoder: (bytes) => Uint8List.fromList(bytes),
    );
  }}
}}
'''
    return f'''import '{pb_import}';
import '../{to_snake(sdk_name)}.dart' show SdkApiClient;
import '{to_snake(base)}_definition.dart';

class {base}Api {{
  final SdkApiClient client;

  const {base}Api(this.client);

  Future<{resp}> execute({req} request) {{
    return client.callProtobuf<{req}, {resp}>(
      api: {base}Definition.definition,
      request: request,
      requestEncoder: (value) => Uint8List.fromList(value.writeToBuffer()),
      responseDecoder: (bytes) {{
        final decoded = {resp}.fromBuffer(bytes);
        client.logProtobufResponse({base}Definition.definition, () => Map<String, dynamic>.from(decoded.toProto3Json() as Map));
        return decoded;
      }},
    );
  }}
}}
'''


def dart_registry(entries: List[str], sdk_name: str, definition_bases: Optional[List[str]] = None) -> str:
    definition_bases = definition_bases or []
    imports = [f"import '../{to_snake(sdk_name)}.dart' show ApiDefinition;"]
    for base in definition_bases:
        imports.append(f"import '{to_snake(base)}_definition.dart';")
    import_text = "\n".join(sorted(set(imports)))

    return f"""{import_text}

class ApiRegistry {{
  static final Map<String, ApiDefinition> definitions = {{
{chr(10).join(entries)}
  }};
}}
"""


def dart_encode_object(accessor: str, node: FieldNode, indent: str) -> str:
    lines = []
    for ch in node.children.values():
        key = dart_escape(ch.obfuscated_name)
        prop = f"{accessor}.{dart_safe(ch.name)}"
        lines.append(f"{indent}'{key}': {dart_encode_value(prop, ch, indent)},")
    return "\n".join(lines)


def dart_encode_value(prop: str, node: FieldNode, indent: str) -> str:
    raw = normalize_type(node.raw_type)
    if raw == "LocalDateTime":
        return f"{prop}?.toIso8601String()"
    if not node.children or raw in PRIMITIVE_TYPES:
        return prop

    if raw.lower().startswith("list"):
        nested = dart_encode_object("item", node, indent + "    ")
        return f"{prop}?.map((item) => {{\n{nested}\n{indent}}}).toList()"

    # Dart 空安全：
    # 不能在判空后继续使用可空成员链，如 value.batteryInfo.level。
    # 使用 let 风格的局部非空参数 v，生成：
    # value.batteryInfo == null ? null : ((v) => {'x': v.level})(value.batteryInfo!)
    nested = dart_encode_object("v", node, indent + "    ")
    return f"{prop} == null ? null : ((v) => {{\n{nested}\n{indent}}})({prop}!)"


def dart_decode_object(owner_name: str, map_name: str, node: FieldNode, indent: str) -> str:
    lines = []
    for ch in node.children.values():
        key = dart_escape(ch.obfuscated_name)
        fn = dart_safe(ch.name)
        source_expr = f"{map_name}['{key}']"
        lines.append(f"{indent}{fn}: {dart_decode_value(owner_name, source_expr, ch, indent)},")
    return "\n".join(lines)


def dart_decode_value(owner_name: str, expr: str, node: FieldNode, indent: str) -> str:
    raw = normalize_type(node.raw_type)
    if node.children and raw not in PRIMITIVE_TYPES:
        if raw.lower().startswith("list"):
            item_type = parse_list_generic(raw) or (owner_name + infer_entity_name(node.name, True))
            return f"({expr} as List?)?.map((e) => {item_type}.fromJson(e as Map<String, dynamic>)).toList()"
        obj_type = owner_name + infer_entity_name(node.name, False)
        return f"{expr} == null ? null : {obj_type}.fromJson({expr} as Map<String, dynamic>)"

    if raw.lower().startswith("list"):
        item_type = parse_list_generic(raw) or (owner_name + infer_entity_name(node.name, True))
        return dart_list_from_json(expr, item_type)

    dt = dart_type(raw)
    if dt == "int":
        return f"({expr} as num?)?.toInt()"
    if dt == "double":
        return f"({expr} as num?)?.toDouble()"
    if dt == "String":
        return f"{expr}?.toString()"
    if dt == "DateTime":
        return f"DateTime.tryParse({expr}?.toString() ?? '')"
    if dt == "dynamic":
        return expr
    if dt == "bool":
        return f"{expr} as bool?"
    if dt == "Uint8List":
        return f"{expr} as Uint8List?"
    if dt == "Map<String, dynamic>":
        return f"{expr} as Map<String, dynamic>?"
    return f"{expr} as {dt}?"


def dart_escape(value: Any) -> str:
    # Dart string interpolation is active in both single and double quoted strings.
    # Escape $, backslash and single quote for generated single-quoted literals.
    return str(value or "").replace("\\", "\\\\").replace("$", "\\$").replace("'", "\\'")


def to_snake(name: str) -> str:
    s = re.sub(r"[^A-Za-z0-9]+", "_", name)
    s = re.sub(r"(?<=[a-z0-9])(?=[A-Z])", "_", s)
    return s.strip("_").lower() or "file"


def rewrite_url(url: str) -> str:
    pattern = r'(?<=/help/)[^?]+(?=\?basePath=)'
    return re.sub(pattern, 'reqRespRewrite', url)


API_DOC_HOST_MAPPING = {
    "119.13.84.31": "hw-hk3-12.17-lending-testhk24p3.mib",
    "159.138.157.71": "hw-hk3-12.144-lending-testhk25p3.mib",
    "119.8.56.84": "hw-hk1-12.20-lending-testhk20p3.mib",
}


def map_api_doc_url_host(url: str, test_mode: Optional[bool]) -> str:
    if test_mode:
        return url

    parts = urlsplit(url)
    mapped_host = API_DOC_HOST_MAPPING.get(parts.hostname or "")
    if not mapped_host:
        return url

    userinfo = ""
    if "@" in parts.netloc:
        userinfo = parts.netloc.rsplit("@", 1)[0] + "@"
    port = f":{parts.port}" if parts.port else ""
    return urlunsplit((parts.scheme, f"{userinfo}{mapped_host}{port}", parts.path, parts.query, parts.fragment))


def load_api_doc_from_url(url: str, test_mode: Optional[bool] = None):
    log("API DOC: %s" % url)
    url = map_api_doc_url_host(url, test_mode)
    log("API DOC Mapping: %s" % url)
    url = rewrite_url(url)
    response = requests.get(url)
    if response.ok:
        return response.text
    raise ApiSdkGeneratorError("Client Error for %s, code: %d" % (url, response.status_code))


def load_api_doc(path: str, test_mode: Optional[bool]):
    if path.startswith("http://") or path.startswith("https://"):
        doc_json_str = load_api_doc_from_url(path, test_mode)
        d: Dict[str, Any] = json.loads(doc_json_str)
    else:
        api_doc_path = Path(path)
        d: Dict[str, Any] = json.loads(api_doc_path.read_text(encoding="utf-8"))
    clean_d: Dict[str, Any] = {'protocol': d.get("protocol", "JSON")}
    protocol = d.get("protocol", "JSON")
    apis = d.get("apis", [])
    clean_apis = []
    submit_info_apis = []
    for api in apis:
        if is_upload_and_verify_video_api(api):
            clean_api = {
                "originUri": api["originUri"],
                "uri": api["uri"],
                "uriDesc": api.get("uriDesc", ""),
                "protocol": MULTIPART_PROTOCOL,
                "showReqKeys": api["showReqKeys"],
                "showRespKeys": api["showRespKeys"],
                "protoName": "",
                "protoSource": "",
                "reqProtoMainType": "",
                "respProtoMainType": ""
            }
            clean_apis.append(clean_api)
        elif protocol == "PROTOBUF":
            proto_name = api.get("garbleProtoName", "")
            proto_source = api.get("garbleProtoSource", "")
            req_proto_main_type = api.get("reqDynamicProtoMainTypeInfo", {}).get("protoMainType", "")
            resp_proto_main_type = api.get("respDynamicProtoMainTypeInfo", {}).get("protoMainType", "")

            raw_binary_response = is_captcha_get_captcha_raw_binary_api(api)
            if (not proto_name or not proto_source or not req_proto_main_type
                    or (not resp_proto_main_type and not raw_binary_response)):
                # 对于 PROTOBUF 协议，仅提取 PROTOBUF 定义接口
                continue
            clean_api = {
                "originUri": api["originUri"],
                "uri": api["uri"],
                "uriDesc": api.get("uriDesc", ""),
                "showReqKeys": api["showReqKeys"],
                "showRespKeys": api["showRespKeys"],
                "protoName": proto_name,
                "protoSource": proto_source,
                "reqProtoMainType": req_proto_main_type,
                "respProtoMainType": resp_proto_main_type
            }
            clean_apis.append(clean_api)
        else:
            # 专门处理util/submitInfo多版本共存情况
            if api.get("originUri", "").endswith("util/submitInfo"):
                submit_info_apis.append(api)
            else:
                clean_api = {
                    "originUri": api["originUri"],
                    "uri": api["uri"],
                    "uriDesc": api.get("uriDesc", ""),
                    "showReqKeys": api["showReqKeys"],
                    "showRespKeys": api["showRespKeys"],
                    "protoName": api.get("garbleProtoName", ""),
                    "protoSource": api.get("garbleProtoSource", ""),
                    "reqProtoMainType": api.get("reqDynamicProtoMainTypeInfo", {}).get("protoMainType", ""),
                    "respProtoMainType": api.get("respDynamicProtoMainTypeInfo", {}).get("protoMainType", "")
                }
                clean_apis.append(clean_api)

    if len(submit_info_apis) > 1:
        index = -1
        max_tag_length = 0
        for idx, submit_info_api in enumerate(submit_info_apis):
            if submit_info_api.get("tags", []):
                tag_length = len(submit_info_api.get("tags", []))
                if tag_length > max_tag_length:
                    index = idx
                    max_tag_length = tag_length
        # 取tags最长的元素
        submit_info_api = submit_info_apis[index]
    elif len(submit_info_apis) == 1:
        submit_info_api = submit_info_apis[0]
    else:
        submit_info_api = None

    if submit_info_api:
        clean_submit_info_api = {
            "originUri": submit_info_api["originUri"],
            "uri": submit_info_api["uri"],
            "uriDesc": submit_info_api.get("uriDesc", ""),
            "showReqKeys": submit_info_api["showReqKeys"],
            "showRespKeys": submit_info_api["showRespKeys"],
            "protoName": submit_info_api.get("garbleProtoName", ""),
            "protoSource": submit_info_api.get("garbleProtoSource", ""),
            "reqProtoMainType": submit_info_api.get("reqDynamicProtoMainTypeInfo", {}).get("protoMainType", ""),
            "respProtoMainType": submit_info_api.get("respDynamicProtoMainTypeInfo", {}).get("protoMainType", "")
        }
        clean_apis.append(clean_submit_info_api)

    clean_d["apis"] = clean_apis

    plugins = d.get("basePathConfigs", [])
    filtered_plugin_keys = ["CryptoPlugin", "BasePathRequestRewritePlugin", "BasePathResponseRewritePlugin"]
    for plugin in plugins:
        if plugin["configKey"] in filtered_plugin_keys:
            plugin_name = plugin["configKey"]
            plugin_config = json.loads(plugin["configValue"])
            if plugin_name == "BasePathRequestRewritePlugin":
                config_value = plugin_config["renameHeaders"]
                clean_d["headersMapping"] = config_value
            elif plugin_name == "CryptoPlugin":
                clean_d["requestEncryption"] = plugin_config
            elif plugin_name == "BasePathResponseRewritePlugin":
                clean_d["responseMapping"] = plugin_config

    if d.get("predefinedKeyJsonSchemaMap"):
        clean_d["predefinedKeyJsonSchemaMap"] = d.get("predefinedKeyJsonSchemaMap", {})

    if clean_d.get("predefinedKeyJsonSchemaMap"):
        # 配置了predefinedKeyJsonSchema协议，要求必须存在pxgw_customization_extra_headers的混淆key
        headers_mapping = clean_d.get("headersMapping", {})
        if "pxgw_customization_extra_headers" not in headers_mapping.values():
            # 未配置请求头名称混淆
            raise ApiSdkGeneratorError("pxgw_customization_extra_headers name is not obfuscated.")
        header_keys = clean_d.get("requestEncryption", {}).get("headerValueMix", {}).get("headerKeys", [])
        if "pxgw_customization_extra_headers" not in header_keys:
            raise ApiSdkGeneratorError("pxgw_customization_extra_headers name and value is not obfuscated.")

    return resolve_field_wire_keys(clean_d)


def check_args(api_doc: str, language: str, http_library: str, json_library: str, package_name: str):
    """检测参数合法性"""
    if not api_doc:
        raise FileNotFoundError(f"Api Doc Not Found {api_doc}")
    if not (api_doc.startswith("http://") or api_doc.startswith("https://")):
        api_doc_path = Path(api_doc)
        if not api_doc_path.exists() or not api_doc_path.is_file():
            raise FileNotFoundError(f"Api Doc Not Found {api_doc_path}")

    language = language.lower()
    if language not in ["kotlin", "java", "dart"]:
        raise ValueError(f"Unsupported language {language}")

    http_library = http_library.lower()
    if http_library not in ["okhttp", "retrofit", "ktor", "httpclient", "dio", "dart_http"]:
        raise ValueError(f"Unsupported http_library {http_library}")

    json_library = json_library.lower()
    if json_library not in ["gson", "moshi", "jackson", "kotlinx_serialization", "dart_json"]:
        raise ValueError(f"Unsupported json_library {json_library}")

    if language in ["kotlin", "java"] and not is_valid_java_package_name(package_name):
        raise ValueError(f"Invalid package_name {package_name}")


def parse_bool_arg(value: Any) -> bool:
    if isinstance(value, bool):
        return value
    text = str(value).strip().lower()
    if text in {"1", "true", "t", "yes", "y", "on"}:
        return True
    if text in {"0", "false", "f", "no", "n", "off"}:
        return False
    raise argparse.ArgumentTypeError(f"invalid boolean value: {value}")


def _build_provider(args) -> LLMProvider:
    if args.provider == "openai":
        from .litellm_provider import LiteLLMProvider
        return LiteLLMProvider()

    if args.provider == "gemini":
        from .gemini_provider import GeminiProvider
        return GeminiProvider()

    if args.provider == "claude-code":
        from .claude_code_provider import ClaudeCodeProvider
        return ClaudeCodeProvider(
            model=args.claude_model,
            cli_path=args.claude_cli_path,
            cwd=args.claude_cwd,
            timeout=args.claude_timeout,
            permission_mode=args.claude_permission_mode,
            tools=args.claude_tools,
            bare=args.claude_bare,
            max_turns=args.claude_max_turns,
            extra_args=args.claude_extra_arg or [],
            use_stdin=args.claude_use_stdin,
            no_session_persistence=args.claude_no_session_persistence,
        )

    raise ApiSdkGeneratorError(f"Unsupported provider: {args.provider}")


def run(
        appid: str,
        app_version: str,
        api_doc: str,
        language: str,
        http_library: str,
        json_library: str,
        package_name: str,
        version: str,
        sdk_name: str,
        base_url: str,
        llm_provider: Optional[LLMProvider] = None,
        proto_dart_output: str = "gen",
        request_gzip_enabled=True,
        response_gzip_enabled=True,
        request_predefine_key_enabled=True,
        upload_to_gitlab: bool = True,
        test_mode: Optional[bool] = None,
        verify_build: bool = True,
        build_offline: bool = False,
        repair_backend: str = "openhands",
):
    """供外部函数调用"""
    appid = unquote(appid or "")
    app_version = unquote(app_version or "")
    api_doc = unquote(api_doc or "")
    language = unquote(language or "")
    http_library = unquote(http_library or "")
    json_library = unquote(json_library or "")
    package_name = unquote(package_name or "")
    version = unquote(version or "")
    sdk_name = unquote(sdk_name or "")
    base_url = unquote(base_url or "") or "<TODO_BASE_URL>"

    try:
        check_args(
            api_doc=api_doc,
            language=language,
            http_library=http_library,
            json_library=json_library,
            package_name=package_name
        )
    except Exception as e:
        log(str(e), level=logging.ERROR)
        exit(-1)

    if language == "dart" and not proto_dart_output:
        proto_dart_output = "gen"

    api_doc_json = load_api_doc(api_doc, test_mode)
    config = SdkGenerateConfig(
        language=language,
        http_library=http_library,
        json_library=json_library,
        appid=appid,
        app_version=app_version,
        version=version,
        package_name=package_name,
        sdk_name=sdk_name,
        base_url_placeholder=base_url,
        output_dir="outputs",
        proto_dart_output=proto_dart_output,
        request_gzip_enabled=request_gzip_enabled,
        response_gzip_enabled=response_gzip_enabled,
        request_predefine_key_enabled=request_predefine_key_enabled,
        test_mode=(test_mode or False),
        verify_build=verify_build,
        build_offline=build_offline,
        repair_backend=repair_backend,
    )

    client = ApiSdkGeneratorClient(llm_provider)
    result = client.generate_sdk(
        api_doc=api_doc_json,
        config=config,
        write_to_disk=True,
        upload_to_gitlab=upload_to_gitlab,
    )
    generator = client.provider.name() if client.provider is not None else "Python templates"
    log(f"Generated {len(result['files'])} files into {api_source_output_dir(config)} using {generator}")


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--api-doc", required=True)
    parser.add_argument("--output", required=True)
    parser.add_argument("--language", required=True, choices=["kotlin", "java", "dart"])
    parser.add_argument("--http-library", required=True,
                        choices=["okhttp", "retrofit", "ktor", "httpclient", "dio", "dart_http"])
    parser.add_argument("--json-library", required=True,
                        choices=["gson", "moshi", "jackson", "kotlinx_serialization", "dart_json"])
    parser.add_argument("--appid", required=True)
    parser.add_argument("--version", default="1")
    parser.add_argument("--package-name", default="com.example.networksdk")
    parser.add_argument("--sdk-name", default="GeneratedNetworkSdk")
    parser.add_argument("--base-url-placeholder", default="https://api.example.com")
    parser.add_argument("--enable-request-gzip", default=True, required=False, type=parse_bool_arg)
    parser.add_argument("--enable-response-gzip", default=True, required=False, type=parse_bool_arg)
    parser.add_argument("--enable-request-predefine-key", default=True, required=False, type=parse_bool_arg)
    parser.add_argument("--test-mode", default=True, required=False, type=parse_bool_arg)
    parser.add_argument("--skip-build-verification", action="store_true")
    parser.add_argument("--build-offline", action="store_true")
    parser.add_argument("--repair-backend", choices=["none", "openhands"], default="openhands")
    parser.add_argument(
        "--proto-dart-output",
        default="gen",
        help="Only for language=dart. Dart protobuf output directory relative to lib, e.g. protoc --dart_out=lib/gen uses gen",
    )

    parser.add_argument(
        "--provider",
        default="openai",
        choices=["claude-code", "openai", "gemini"],
        help="LLM provider for AI-generated runtime layer. Default: openai",
    )

    # Claude Code options. These are ignored unless --provider=claude-code.
    parser.add_argument("--claude-cli-path", default="claude")
    parser.add_argument("--claude-model", default=None)
    parser.add_argument("--claude-cwd", default=None)
    parser.add_argument("--claude-timeout", type=int, default=600)
    parser.add_argument("--claude-permission-mode", default=None)
    parser.add_argument("--claude-tools", default=None)
    parser.add_argument("--claude-max-turns", type=int, default=None)
    parser.add_argument("--claude-extra-arg", action="append", default=[])
    parser.add_argument("--claude-bare", dest="claude_bare", action="store_true", default=False)
    parser.add_argument("--no-claude-bare", dest="claude_bare", action="store_false")
    parser.add_argument("--claude-use-stdin", dest="claude_use_stdin", action="store_true", default=True)
    parser.add_argument("--no-claude-use-stdin", dest="claude_use_stdin", action="store_false")
    parser.add_argument("--claude-no-session-persistence", dest="claude_no_session_persistence", action="store_true",
                        default=True)
    parser.add_argument("--no-claude-no-session-persistence", dest="claude_no_session_persistence",
                        action="store_false")

    args = parser.parse_args()

    cfg = SdkGenerateConfig(
        language=args.language,
        http_library=args.http_library,
        json_library=args.json_library,
        appid=args.appid,
        app_version="1.0.0",
        package_name=args.package_name,
        version=args.version,
        sdk_name=args.sdk_name,
        base_url_placeholder=args.base_url_placeholder,
        output_dir=args.output,
        proto_dart_output=args.proto_dart_output,
        request_gzip_enabled=args.enable_request_gzip,
        response_gzip_enabled=args.enable_response_gzip,
        request_predefine_key_enabled=args.enable_request_predefine_key,
        test_mode=args.test_mode,
        verify_build=not args.skip_build_verification,
        build_offline=args.build_offline,
        repair_backend=args.repair_backend,
    )

    api_doc_json = load_api_doc(args.api_doc, args.test_mode)
    client = ApiSdkGeneratorClient(None, provider_factory=lambda: _build_provider(args))
    result = client.generate_sdk(api_doc_json, cfg, True, True)
    generator = client.provider.name() if client.provider is not None else "Python templates"
    log(f"Generated {len(result['files'])} files into {api_source_output_dir(cfg)} using {generator}")


if __name__ == "__main__":
    main()
