#!/usr/bin/env python3
# -*- coding: utf-8 -*-

"""Generate app-side API binding slot code from app_api_bindings.json.

本脚本是两阶段集成中的“插槽代码生成阶段”。它只读取已审核/已生成的
app_api_bindings.json，按框架交付的交互标识和 UI 契约接线。

输出策略：
- Android View / Compose: 生成 Kotlin 集成 coordinator 文件。
- Flutter: 生成 Dart 集成 coordinator 文件。
- 同时输出 integration_plan.json，供人工审核或后续自动补全任务继续使用。
"""

# Support direct execution while keeping every project import package-local.
if __package__ in (None, ''):
    import sys as _package_sys
    from pathlib import Path as _PackagePath
    _package_sys.path.insert(0, str(_PackagePath(__file__).resolve().parent.parent))
    __package__ = 'app_modules_integration_2'
    if _PackagePath(__file__).resolve().parent.name != __package__:
        import types as _package_types
        _package = _package_types.ModuleType(__package__)
        _package.__path__ = [str(_PackagePath(__file__).resolve().parent)]
        _package_sys.modules.setdefault(__package__, _package)
    _package_sys.modules.setdefault(__package__ + '.' + _PackagePath(__file__).stem,
                                    _package_sys.modules[__name__])


import argparse
import html
import json
import re
import shutil
import sys
from collections import OrderedDict
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

# Compatibility exports; patch shared repair seams in build_repair_utils.
from . import build_repair_utils as _build_repair
from .build_repair_utils import BuildRepairSkillError, openhands_repair_worker, verify_and_fix_build
from .common_utils import escape_kotlin_string, package_to_path, resolve_api_input_path, resolve_app_input_path, validate_input_path
from .common_utils import write_file, zip_dir_to_bytes, normalize_route_constants, route_constant_name
from .compose_utils import add_kotlin_import, fix_kotlin_mutable_state_usage, fix_compose_auth_field_optional_args, kotlin_local_state_value_expr, apply_kotlin_generated_source_safety_fixes, iter_kotlin_files, apply_level1_build_fixes
from .compose_utils import normalize_compose_screen_viewmodels
from .log_utils import log
from .integration_contracts import validate_page_state_ownership


def _log_stage(stage, **details):
    """Preserve the binding-generation logger seam without duplicating logging."""
    return _build_repair._log_stage(stage, _logger=log, **details)


def _logged_operation(stage):
    return _build_repair._logged_operation(stage, _logger=lambda *args, **kw: log(*args, **kw))


SCRIPT_VERSION = "v1"
ANDROID_BINDING_STRINGS_FILE = Path("app/src/main/res/values/strings_gen.xml")
SMS_PERMISSION_REQUIRED_STRING_KEY = "txt_sms_permission_is_required"
SMS_PERMISSION_REQUIRED_TEXT = "SMS permission is required"

KOTLIN_RESERVED = {
    "as", "break", "class", "continue", "do", "else", "false", "for", "fun", "if", "in", "interface",
    "is", "null", "object", "package", "return", "super", "this", "throw", "true", "try", "typealias",
    "typeof", "val", "var", "when", "while",
}

DART_RESERVED = {
    "abstract", "as", "assert", "async", "await", "break", "case", "catch", "class", "const", "continue",
    "default", "deferred", "do", "dynamic", "else", "enum", "export", "extends", "extension", "external",
    "factory", "false", "final", "finally", "for", "Function", "get", "hide", "if", "implements", "import",
    "in", "interface", "is", "late", "library", "mixin", "new", "null", "on", "operator", "part", "required",
    "rethrow", "return", "set", "show", "static", "super", "switch", "sync", "this", "throw", "true", "try",
    "typedef", "var", "void", "while", "with", "yield",
}

SUPPORTED_PLATFORMS = {"compose", "android", "flutter"}
SUPPORTED_ARCHITECTURES = {"MVP", "MVVM", "MVI"}
SUPPORTED_API_LANGUAGES = {"kotlin", "java", "dart"}
SUPPORTED_VALIDATION_LEVELS = {"manifest", "compile"}


# ---------- Generic helpers ----------


def load_json(path: Path) -> Dict[str, Any]:
    """读取 JSON 文件。"""
    return json.loads(path.read_text(encoding="utf-8"))


def required_manifest_value(manifest: Dict[str, Any], field_name: str, manifest_name: str) -> str:
    """读取必填清单字段；缺失时直接报错，禁止隐式猜测。"""
    value = str(manifest.get(field_name) or "").strip()
    if not value:
        raise ValueError(f"Missing required field `{field_name}` in {manifest_name}; cannot infer technology stack")
    return value


def validate_technology_contract(screens_manifest: Dict[str, Any], api_manifest: Optional[Dict[str, Any]]) -> Tuple[str, str, str]:
    """校验 APP 技术栈、架构和 API SDK 语言，避免代码生成阶段隐式猜测。"""
    platform = required_manifest_value(screens_manifest, "platform", "screens_manifest.json").lower()
    architecture = required_manifest_value(screens_manifest, "architecture", "screens_manifest.json").upper()
    app_language = required_manifest_value(screens_manifest, "language", "screens_manifest.json").lower()
    api_language = required_manifest_value(api_manifest, "language", "api_manifest.json").lower() if api_manifest is not None else app_language

    if platform not in SUPPORTED_PLATFORMS:
        raise ValueError(f"Unsupported screens_manifest.platform: {platform}. Expected one of {sorted(SUPPORTED_PLATFORMS)}")
    if architecture not in SUPPORTED_ARCHITECTURES:
        raise ValueError(
            f"Unsupported screens_manifest.architecture: {architecture}. Expected one of {sorted(SUPPORTED_ARCHITECTURES)}"
        )
    if api_language not in SUPPORTED_API_LANGUAGES:
        raise ValueError(f"Unsupported api_manifest.language: {api_language}. Expected one of {sorted(SUPPORTED_API_LANGUAGES)}")
    if app_language not in SUPPORTED_API_LANGUAGES:
        raise ValueError(f"Unsupported screens_manifest.language: {app_language}. Expected one of {sorted(SUPPORTED_API_LANGUAGES)}")
    if platform == "flutter" and app_language != "dart":
        raise ValueError("platform=flutter requires screens_manifest.language=dart")
    if platform == "compose" and app_language != "kotlin":
        raise ValueError("platform=compose generated by app_builder requires screens_manifest.language=kotlin")
    if platform == "android" and app_language not in {"kotlin", "java"}:
        raise ValueError("platform=android requires screens_manifest.language=kotlin or java")
    if app_language != api_language:
        raise ValueError(
            f"screens_manifest.language ({app_language}) must match api_manifest.language ({api_language})"
        )
    return platform, architecture, api_language


def lower_camel(value: str) -> str:
    """将动作、接口、字段名转换为 lowerCamelCase。"""
    parts = re.findall(r"[A-Za-z0-9]+", str(value or ""))
    if not parts:
        return "generatedBinding"
    first = parts[0][:1].lower() + parts[0][1:]
    return first + "".join(part[:1].upper() + part[1:] for part in parts[1:])


def upper_camel(value: str) -> str:
    """将接口 id/action 转换为 UpperCamelCase。"""
    name = lower_camel(value)
    return name[:1].upper() + name[1:] if name else "GeneratedBinding"


def safe_identifier(value: str, reserved: set) -> str:
    """生成不会和目标语言关键字冲突的标识符。"""
    ident = lower_camel(value)
    if ident in reserved:
        ident += "Value"
    if ident and ident[0].isdigit():
        ident = "value" + ident[:1].upper() + ident[1:]
    return ident


def normalize_path(path: str) -> str:
    return re.sub(r"[^a-z0-9]+", "", str(path or "").lower())


def source_prefix(source: str) -> str:
    if not source:
        return "manual"
    source = source.strip()
    if source.startswith("constant("):
        return "constant"
    match = re.match(r"^([A-Za-z][A-Za-z0-9_]*)\b", source)
    return match.group(1) if match else "manual"


def source_key(source: str) -> str:
    if not source:
        return ""
    if source.startswith("constant("):
        return source
    if "." in source:
        return source.split(".", 1)[1].strip()
    return source.strip()


def parse_constant(source: str) -> Optional[str]:
    """解析 constant('x') / constant(1) / constant(true)。返回不带外层引号的字面内容。"""
    match = re.match(r"^constant\((.*)\)$", str(source or "").strip())
    if not match:
        return None
    raw = match.group(1).strip()
    if (raw.startswith("'") and raw.endswith("'")) or (raw.startswith('"') and raw.endswith('"')):
        return raw[1:-1]
    return raw


def api_by_origin(api_manifest: Dict[str, Any]) -> Dict[str, Dict[str, Any]]:
    """originUri -> API manifest item。"""
    result = {}
    for api in api_manifest.get("apis", []) or []:
        if isinstance(api, dict) and api.get("originUri"):
            result[str(api.get("originUri"))] = api
    return result


def selected_origin_uri(binding: Dict[str, Any]) -> str:
    selected = binding.get("selectedApi")
    if isinstance(selected, dict):
        return str(selected.get("originUri") or selected.get("apiName") or "")
    return str(selected or "")


def is_local_business_binding(binding):
    return not binding.get('steps') and binding.get('policy') in {'kyc_exit', 'loan_application_gate'}


def grouped_bindings(bindings: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
    """按 action + selectedApi + 参数映射分组合并，避免同一流程生成重复函数。"""
    groups: "OrderedDict[Tuple[str, str, str], Dict[str, Any]]" = OrderedDict()
    for binding in bindings:
        if not isinstance(binding, dict):
            continue
        origin = selected_origin_uri(binding)
        if not origin and not is_local_business_binding(binding):
            continue
        mapping_sig = json.dumps({
            "requestMapping": binding.get("requestMapping", []),
            "steps": binding.get("steps", []),
            "onErrorSteps": binding.get("onErrorSteps", []),
            "policy": binding.get("policy"),
            "kycCacheOnly": binding.get("kycCacheOnly", False),
            "anonymousTokenTtlSeconds": binding.get("anonymousTokenTtlSeconds"),
        }, sort_keys=True, ensure_ascii=False)
        action = str(binding.get("action") or binding.get("id") or "generatedBinding")
        key = (action, origin, mapping_sig)
        if key not in groups:
            clone = dict(binding)
            clone["bindingIds"] = []
            clone["triggers"] = []
            groups[key] = clone
        groups[key]["bindingIds"].append(str(binding.get("id") or ""))
        groups[key]["triggers"].append({
            "screen": binding.get("screen"),
            "componentId": binding.get("componentId"),
            "event": binding.get("event"),
        })
    return list(groups.values())


def project_dir_from_app_input(app_input: Path) -> Path:
    """兼容新结构 outputs/<appid>/project 和旧结构 outputs/<appid>。"""
    project = app_input / "project"
    return project if project.exists() else app_input


def infer_android_package(project_dir: Path, fallback: str) -> str:
    """从 Kotlin/Java 文件 package 声明推断 APP 包名。"""
    candidates = [
        project_dir / "app/src/main/java",
        project_dir / "app/src/main/kotlin",
    ]
    for root in candidates:
        if not root.exists():
            continue
        for path in sorted(root.rglob("*.kt")) + sorted(root.rglob("*.java")):
            text = path.read_text(encoding="utf-8", errors="ignore")
            match = re.search(r"^\s*package\s+([A-Za-z_][\w.]*)", text, flags=re.MULTILINE)
            if match and not match.group(1).endswith(".api"):
                return match.group(1)
    return fallback


def default_app_package(api_manifest: Dict[str, Any], appid: str) -> str:
    api_pkg = str(api_manifest.get("packageName") or "").strip()
    if api_pkg.endswith(".api"):
        return api_pkg[:-4]
    if api_pkg:
        return api_pkg.rsplit(".", 1)[0]
    safe_appid = re.sub(r"[^a-zA-Z0-9]+", ".", appid).strip(".").lower() or "generated.app"
    return f"com.{safe_appid}"


def binding_step_items(binding: Dict[str, Any]) -> List[Tuple[str, Dict[str, Any]]]:
    """提取绑定中的主流程和错误分支 step，用于统一校验。"""
    if is_local_business_binding(binding):
        return []
    steps = [step for step in binding.get("steps", []) or [] if isinstance(step, dict)]
    if not steps:
        origin = selected_origin_uri(binding)
        steps = [{
            "type": "api",
            "originUri": origin,
            "requestMapping": binding.get("requestMapping", []),
        }]
    result = [("steps", step) for step in steps]
    result.extend(("onErrorSteps", step) for step in binding.get("onErrorSteps", []) or [] if isinstance(step, dict))
    return result


def binding_request_mappings(binding: Dict[str, Any]) -> List[Dict[str, Any]]:
    """收集绑定顶层和各 step 的 requestMapping。"""
    mappings: List[Dict[str, Any]] = []
    for mapping in binding.get("requestMapping", []) or []:
        if isinstance(mapping, dict):
            mappings.append(mapping)
    for _, step in binding_step_items(binding):
        for mapping in step.get("requestMapping", []) or []:
            if isinstance(mapping, dict):
                mappings.append(mapping)
    return mappings


def is_resolved_request_field(field: Dict[str, Any], fields: Dict[str, Dict[str, Any]]) -> bool:
    """判断 resolve_request_field 返回的字段是否来自 api_manifest.requestFields。"""
    if not fields:
        return False
    return any(field is value for value in fields.values())


def is_submit_info_integration_point_mapping(origin: str, target: str, source: str) -> bool:
    """允许 /util/submitInfo 使用整请求体插入点，而不是逐字段映射。"""
    if origin != "/util/submitInfo":
        return False
    normalized_target = normalize_path(target)
    normalized_source = normalize_path(source)
    return normalized_target in {"submitinforequest", "request", "payload"} and normalized_source.startswith(
        "integrationpointcollectsubmitinfopayload"
    )


def validate_binding_manifest(bindings: List[Dict[str, Any]], api_manifest: Dict[str, Any]) -> Dict[str, Any]:
    """只基于清单做静态校验，不编译完整 API SDK 源码。"""
    apis = api_by_origin(api_manifest)
    errors = []
    warnings = []
    checked_steps = 0
    checked_mappings = 0
    alias_mappings = []

    for binding in bindings:
        binding_id = str(binding.get("id") or binding.get("action") or "")
        if is_local_business_binding(binding):
            continue
        policy = binding.get('policy')
        if binding.get('actionKey') == 'auth.otp.send':
            origins = [step.get('originUri') for step in binding.get('steps', [])]
            if origins != ['/security/initDeviceSeed', '/security/getSmsCode']:
                errors.append({'bindingId': binding_id, 'reason': 'OTP delivery requires seed preparation before SMS delivery'})
                continue
            seed_step, sms_step = binding['steps']
            seed_sources = {m.get('target'): m.get('source') for m in seed_step.get('requestMapping', [])
                            if isinstance(m, dict)}
            sms_sources = {m.get('target'): m.get('source') for m in sms_step.get('requestMapping', [])
                           if isinstance(m, dict)}
            if (seed_sources.get('deviceId') not in {'device.androidId', 'device.globalUniqueId'}
                    or seed_sources['deviceId'] != sms_sources.get('deviceId')
                    or sms_sources.get('anonymousToken') != 'computed.anonymousToken'
                    or sms_sources.get('time') != 'computed.currentTimestampSeconds'):
                errors.append({'bindingId': binding_id,
                               'reason': 'OTP delivery requires one device ID and a derived token with its timestamp'})
                continue
            ttl = binding.get('anonymousTokenTtlSeconds')
            if ttl is not None and (type(ttl) is not int or not 0 < ttl <= 2**63 - 1):
                errors.append({'bindingId': binding_id, 'reason': 'anonymousTokenTtlSeconds must be a positive integer'})
                continue
        if policy == 'app_version_check':
            timeout = binding.get('timeoutMs')
            if type(timeout) is not int or timeout <= 0:
                errors.append({'bindingId': binding_id, 'reason': 'Version check requires a positive timeoutMs'})
                continue
            api = apis.get(selected_origin_uri(binding), {})
            if api.get('protocol') == 'PROTOBUF':
                from .protobuf_bindings import protobuf_response_fields
                fields = {name: field['type'] for name, field in protobuf_response_fields(api).items()
                          if not field.get('repeated')}
                expected = {'version': 'string', 'isForce': 'bool'}
            else:
                fields = {field.get('path'): field.get('type') for field in api.get('responseFields', [])
                          if not field.get('isList') and field.get('obfuscatedPath', True)}
                expected = {'version': 'String', 'isForce': 'Boolean'}
            if any(fields.get(name) != typ for name, typ in expected.items()):
                errors.append({'bindingId': binding_id, 'reason': 'Version check requires SDK version and isForce response fields'})
                continue
        if policy in {'authentication_profile', 'otp_authentication_profile'}:
            steps = binding.get('steps', [])
            origins = [step.get('originUri') for step in steps]
            if len(origins) < 2 or origins[-1] != '/user/getUserFullInfo':
                errors.append({'bindingId': binding_id, 'reason': 'Authentication must end by refreshing the user profile'})
                continue
            if policy == 'otp_authentication_profile':
                branch_steps = [(step.get('otpScene'), step.get('originUri')) for step in steps]
                expected = [('login', '/security/loginBySmsCode'),
                            ('register', '/security/verifySmsCodeForOTP'),
                            ('register', '/security/register'),
                            (None, '/user/getUserFullInfo')]
                if branch_steps != expected or binding.get('onErrorSteps'):
                    errors.append({'bindingId': binding_id, 'reason': 'Invalid OTP login/registration branch sequence'})
                    continue
        if binding.get("missingOrigins"):
            errors.append({"bindingId": binding_id, "reason": "SDK chain has unresolved originUri steps",
                           "missingOrigins": binding["missingOrigins"]})
        if (binding.get("status") in {"suggested", "needs_review"} and not binding.get("steps")
                and len(binding.get("candidates") or []) > 1):
            errors.append({"bindingId": binding_id, "reason": "More than one SDK operation candidate requires a product decision"})
        for step_group, step in binding_step_items(binding):
            origin = str(step.get("originUri") or "")
            if not origin:
                errors.append({
                    "bindingId": binding_id,
                    "stepGroup": step_group,
                    "reason": "missing originUri",
                })
                continue
            api = apis.get(origin)
            if not api:
                errors.append({
                    "bindingId": binding_id,
                    "stepGroup": step_group,
                    "originUri": origin,
                    "reason": "originUri not found in api_manifest",
                })
                continue
            checked_steps += 1
            mappings = step.get("requestMapping") if isinstance(step.get("requestMapping"), list) else []
            fields = request_fields_by_name(api)
            if api.get('protocol') == 'PROTOBUF':
                if not api.get('_protobufRequest'):
                    errors.append({'bindingId': binding_id, 'reason': 'SDK Protobuf request schema is missing', 'originUri': origin})
                    continue
                if origin == '/util/submitInfo':
                    errors.append({'bindingId': binding_id, 'reason': 'Collection Map needs an explicit Protobuf request adapter', 'originUri': origin})
                    continue
                from .protobuf_bindings import protobuf_response_fields
                needed = {'/security/verifySmsCodeForOTP': ('flag', 'bool'),
                          '/security/initDeviceSeed': ('seed', 'string'),
                          '/user/getUserFullInfo': ('rewrite', 'string')}
                required = needed.get(origin) if binding.get('actionKey') else None
                if policy == 'authentication_profile' and origin == origins[-2]:
                    required = ('token', 'string')
                if policy == 'otp_authentication_profile' and origin in {'/security/loginBySmsCode', '/security/register'}:
                    required = ('token', 'string')
                if required:
                    name, field_type = required
                    field = protobuf_response_fields(api).get(name, {})
                    if field.get('type') != field_type or field.get('repeated'):
                        errors.append({'bindingId': binding_id,
                                       'reason': f'SDK Protobuf response needs scalar {field_type} {name}', 'originUri': origin})
                        continue
            if step.get('kycRequest'):
                from .kyc_bindings import kotlin_request
                try:
                    kotlin_request(api, step['kycRequest'])
                except (ValueError, KeyError, TypeError) as error:
                    errors.append({'bindingId': binding_id, 'originUri': origin, 'reason': str(error)})
            for mapping in mappings:
                if not isinstance(mapping, dict):
                    continue
                target_raw = str(mapping.get("target") or "")
                target = target_raw.split(".")[-1].split("/")[-1]
                source = str(mapping.get("source") or "")
                if not target or not source or mapping.get("requiredManualCheck") is True:
                    errors.append({"bindingId": binding_id, "stepGroup": step_group,
                                   "originUri": origin, "target": target,
                                   "reason": "Request input source requires explicit mapping"})
                    continue
                checked_mappings += 1
                if is_submit_info_integration_point_mapping(origin, target, source):
                    alias_mappings.append({
                        "bindingId": binding_id,
                        "originUri": origin,
                        "target": target,
                        "resolvedTarget": "<submitInfoPayload>",
                        "source": source,
                    })
                    continue
                resolved_target, field = resolve_request_field(mapping, fields)
                if api.get('protocol') == 'PROTOBUF':
                    wire = api['_protobufRequest']['fields'].get(resolved_target, {})
                    if wire.get('repeated') or wire.get('type') not in {'string', 'bool', 'int32', 'int64', 'double'}:
                        errors.append({'bindingId': binding_id, 'originUri': origin, 'target': resolved_target,
                                       'reason': 'Protobuf mapping requires a supported scalar wire field'})
                        continue
                if not fields:
                    warnings.append({
                        "bindingId": binding_id,
                        "originUri": origin,
                        "target": target,
                        "reason": "api_manifest has no requestFields; mapping cannot be field-checked",
                    })
                    continue
                if not is_resolved_request_field(field, fields):
                    errors.append({
                        "bindingId": binding_id,
                        "originUri": origin,
                        "target": target,
                        "source": source,
                        "reason": "requestMapping target cannot be resolved to api_manifest.requestFields",
                    })
                    continue
                if resolved_target != target:
                    alias_mappings.append({
                        "bindingId": binding_id,
                        "originUri": origin,
                        "target": target,
                        "resolvedTarget": resolved_target,
                        "source": source,
                    })

    return {
        "level": "manifest",
        "status": "failed" if errors else "passed",
        "checkedBindings": len(bindings),
        "checkedApiSteps": checked_steps,
        "checkedRequestMappings": checked_mappings,
        "errors": errors,
        "warnings": warnings,
        "aliasMappings": alias_mappings,
    }


def prepare_input_paths(appid: Optional[str], output_base: Path, app_input: Optional[str],
                        api_input: Optional[str], integration_output: Optional[str]) -> Tuple[Dict[str, Optional[Path]], Optional[str]]:
    """解析本地输入目录，并返回清单路径与 integration 输出基目录。"""
    if not appid:
        raise ValueError("--appid is required")
    return resolve_inputs(appid, output_base, app_input, api_input), integration_output


def resolve_inputs(appid: Optional[str], output_base: Path, app_input: Optional[str],
                   api_input: Optional[str] = None) -> Dict[str, Optional[Path]]:
    """解析默认输入路径。"""
    app_input_path = resolve_app_input_path(appid, output_base, app_input)
    api_input_path = resolve_api_input_path(appid, output_base, api_input)

    paths = {
        "app_input": app_input_path,
        "api_input": api_input_path,
        "screens_manifest": app_input_path / "screens_manifest.json",
        "api_manifest": api_input_path / "api_manifest.json" if api_input_path is not None else None,
        "bindings": app_input_path / "app_api_bindings.json",
    }
    return paths


# ---------- Kotlin generation ----------


def risk_control_bindings(bindings: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
    """Only explicit submit-info collection insertion points may collect data."""
    result = []
    for binding in bindings:
        if not any(str(mapping.get("source") or "").startswith("integrationPoint.collectSubmitInfoPayload")
                   for mapping in binding_request_mappings(binding)):
            continue
        if any(str(step.get("originUri") or "") == "/util/submitInfo"
               for _, step in binding_step_items(binding)):
            result.append(binding)
    return result


def risk_control_post_submit_route(project_dir: Path) -> Optional[str]:
    """Require a registration in a navigation function called from app entry."""
    sources = {path: path.read_text(encoding="utf-8") for path in iter_kotlin_files(project_dir)}
    constants = {}
    for text in sources.values():
        for name, value in re.findall(r'const\s+val\s+(\w+)(?:\s*:\s*String)?\s*=\s*"([^"\n]+)"', text):
            constants.setdefault(name, set()).add(value)
    from .compose_utils import _compose_vm_mask, _compose_vm_close
    functions = []
    for path, text in sources.items():
        masked = _compose_vm_mask(text)
        for match in re.finditer(r'\bfun\s+(\w+)\s*\(', masked):
            args = masked.index('(', match.start())
            args_end = _compose_vm_close(masked, args)
            opening = args_end + 1
            while opening < len(masked) and masked[opening].isspace():
                opening += 1
            if opening >= len(masked) or masked[opening] != '{':
                continue
            closing = _compose_vm_close(masked, opening)
            functions.append((path, match[1], text[opening + 1:closing]))
    reachable_text = "\n".join(body for path, name, body in functions
                                if path.name.endswith("Activity.kt") and name in ('onCreate', 'launch'))
    scanned = set()
    while True:
        additions = []
        for index, (path, name, text) in enumerate(functions):
            if index in scanned or not re.search(r'\b' + re.escape(name) + r'\s*\(', _compose_vm_mask(reachable_text)):
                continue
            scanned.add(index)
            additions.append(text)
            for expression in re.findall(r'\bcomposable\s*\(\s*(?:route\s*=\s*)?([^,\n)]+)', text):
                expression = expression.strip()
                if expression.startswith('"'):
                    route = expression.strip('"').split("?", 1)[0]
                else:
                    values = constants.get(expression.split(".")[-1], set())
                    route = next(iter(values)) if len(values) == 1 else None
                if route == "loan_apply":
                    return route
        if not additions:
            return None
        reachable_text += "\n" + "\n".join(additions)


def connect_risk_control_coordinator(code: str, installed: Dict[str, Any]) -> str:
    """Replace the generator-owned placeholder, keeping request encoding in SDK."""
    if "class RiskControlBindingIntegrationPoints(" in code:
        return code
    marker = "object EmptyBindingIntegrationPoints : BindingIntegrationPoints"
    start = code.find(marker)
    if start < 0:
        raise ValueError("Generated collection integration point not found")
    opening = code.find("{", start)
    closing = find_matching_brace(code, opening)
    holder = installed["holder"]
    invocation = (f"{holder}.collectSubmitInfoPayload(bindingContext)" if installed.get("appLanguage") == "java"
                  else f"{holder}.collectSubmitInfoPayload(context = bindingContext)")
    replacement = f'''class RiskControlBindingIntegrationPoints(private val bindingContext: android.content.Context) : BindingIntegrationPoints {{
    override suspend fun collectSubmitInfoPayload(bindingId: String, sources: BindingValueSources): Map<String, Any?> {{
        return {invocation}
    }}
}}

object EmptyBindingIntegrationPoints : BindingIntegrationPoints {{
    override suspend fun collectSubmitInfoPayload(bindingId: String, sources: BindingValueSources): Map<String, Any?> {{
        throw NotImplementedError("SubmitInfo collection requires an Android Context-backed integration point")
    }}
}}'''
    code = code[:start] + replacement + code[closing + 1:]
    # Replays of the generated coordinator are identical; no runtime manifests.
    return code


def kotlin_type(api_type: str) -> str:
    raw = str(api_type or "String").lower()
    if any(x in raw for x in ["long", "int64"]):
        return "Long"
    if any(x in raw for x in ["int", "integer"]):
        return "Int"
    if any(x in raw for x in ["double", "float", "decimal"]):
        return "Double"
    if "bool" in raw:
        return "Boolean"
    return "String"


def kotlin_value_expr(source: str, api_type: str) -> str:
    source = preferred_source_expr(source)
    prefix = source_prefix(source)
    key = source_key(source)
    target_type = kotlin_type(api_type)
    if prefix == "constant":
        const = parse_constant(source)
        if target_type == "String":
            return f'"{escape_kotlin_string(const or "")}"'
        if target_type == "Long":
            return f"{const or '0'}L"
        if target_type == "Int":
            return const or "0"
        if target_type == "Boolean":
            return str(const or "false").lower()
        return f'"{escape_kotlin_string(const or "")}"'
    accessor = {
        "state": "state",
        "route": "route",
        "flow": "flow",
        "session": "session",
        "localConfig": "localConfig",
        "device": "device",
        "paging": "paging",
        "cache": "cache",
        "response": "response",
        "computed": "computed",
        "form": "form",
    }.get(prefix, "manual")
    method = {
        "String": "string",
        "Long": "long",
        "Int": "int",
        "Double": "double",
        "Boolean": "boolean",
    }.get(target_type, "string")
    return f'sources.{accessor}.{method}("{escape_kotlin_string(key)}")'


def sanitize_source_comment(value: str) -> str:
    """清理会写入源码注释的明文接口路径，避免源码中保留 originUri。"""
    return re.sub(r"/[A-Za-z0-9_./{}?&=%-]+", "<api-path>", str(value or ""))


def indent_multiline(text: str, spaces: int) -> str:
    """给多行文本统一增加缩进，空行保持为空。"""
    prefix = " " * spaces
    return "\n".join((prefix + line) if line.strip() else line for line in str(text or "").splitlines())


def kotlin_request_args(binding: Dict[str, Any], api: Dict[str, Any]) -> List[str]:
    return kotlin_request_args_from_mappings(binding.get("requestMapping", []), api)


def preferred_source_expr(source: str) -> str:
    """对 `route.mobile || flow.mobile` / `route.mobile 或 flow.mobile` 取首选来源。"""
    value = str(source or "").strip()
    for separator in ["||", " 或 ", " or "]:
        if separator in value:
            value = value.split(separator, 1)[0].strip()
    return value


def request_fields_by_name(api: Dict[str, Any]) -> Dict[str, Dict[str, Any]]:
    """按完整 path/name 和最后一级字段名建立请求字段索引。"""
    fields = {}
    for field in api.get("requestFields", []) or []:
        if not isinstance(field, dict):
            continue
        for key in [field.get("path"), field.get("name")]:
            raw = str(key or "")
            if raw:
                fields[raw] = field
                fields[raw.split(".")[-1].split("/")[-1]] = field
    return fields


def normalized_request_field_aliases(value: str) -> set:
    """生成请求字段匹配别名，处理页面术语和接口字段名的常见差异。"""
    normalized = normalize_path(value)
    aliases = {normalized} if normalized else set()
    if normalized in {"otp", "otpcode", "verificationcode", "verifycode"}:
        aliases.add("smscode")
    if normalized == "phone":
        aliases.add("mobile")
    if normalized == "mobilephone":
        aliases.add("mobile")
    return aliases


def resolve_request_field(mapping: Dict[str, Any], fields: Dict[str, Dict[str, Any]]) -> Tuple[str, Dict[str, Any]]:
    """将绑定目标字段解析为 API SDK 请求实体中的真实字段。"""
    target_raw = str(mapping.get("target") or "")
    target = target_raw.split(".")[-1].split("/")[-1]
    direct = fields.get(target_raw) or fields.get(target)
    if direct:
        return target, direct

    candidates = normalized_request_field_aliases(target)
    source = preferred_source_expr(str(mapping.get("source") or ""))
    candidates.update(normalized_request_field_aliases(source_key(source)))
    for field_key, field in fields.items():
        if normalize_path(field_key) in candidates:
            field_name = str(field.get("name") or field.get("path") or field_key)
            return field_name.split(".")[-1].split("/")[-1], field

    return target, {"type": mapping.get("targetType")}


def kotlin_value_expr_for_step(
        source: str,
        api_type: str,
        response_map_name: str,
        prior_step_keys_by_origin: Optional[Dict[str, str]] = None,
) -> str:
    """生成单个 step 内可直接使用的 Kotlin 参数表达式。"""
    normalized_source = preferred_source_expr(source)
    if normalized_source == "computed.currentTimestampSeconds":
        return "bindingCurrentTimestampSeconds"
    if normalized_source == "computed.anonymousToken":
        init_seed_step_key = (prior_step_keys_by_origin or {}).get("/security/initDeviceSeed")
        step_response_expr = f'{response_map_name}["{escape_kotlin_string(init_seed_step_key)}"] ?: ' if init_seed_step_key else ""
        return (
            'buildAnonymousToken('
            f'({step_response_expr}sources.flow.value("initDeviceSeedResponse")).bindingStringProperty("seed") '
            '?: sources.flow.string("anonymousTokenSeed") ?: sources.cache.string("anonymousTokenSeed"), '
            'bindingCurrentTimestampSeconds, '
            'sources.localConfig.string("packageName") ?: BINDING_APP_PACKAGE_NAME'
            ')'
        )
    if normalized_source in {"device.androidId", "device.deviceId"}:
        return 'sources.device.string("androidId") ?: sources.device.string("deviceId") ?: sources.flow.string("deviceId") ?: sources.cache.string("deviceId")'
    if normalized_source == "device.versionName":
        return 'requireNotNull(sources.device.string("versionName")?.takeIf { it.isNotBlank() }) { "Installed app version is unavailable" }'
    if normalized_source == "state.otpScene":
        return 'requireNotNull(sources.state.string("otpScene")?.takeIf { it == "login" || it == "register" }) { "OTP scene is unavailable" }'
    if normalized_source == "state.otpChannel":
        cases = '; '.join(
            f'"{channel}" -> ' + kotlin_value_expr(f"constant('{value}')", api_type)
            for channel, value in (('sms', 1), ('voice', 2), ('whatsapp_link', 3), ('whatsapp_sms', 4))
        )
        return (
            'when (sources.state.string("otpChannel")) { '
            f'{cases}; '
            'else -> error("Unsupported OTP delivery channel") }'
        )
    return kotlin_value_expr(source, api_type)


def kotlin_request_args_from_mappings(
        mappings: List[Dict[str, Any]],
        api: Dict[str, Any],
        indent: str = "            ",
        response_map_name: str = "stepResponses",
        prior_step_keys_by_origin: Optional[Dict[str, str]] = None,
        request_values: Optional[Dict[str, str]] = None,
) -> List[str]:
    fields = request_fields_by_name(api)
    args = []
    used_targets = set()
    for mapping in mappings or []:
        if not isinstance(mapping, dict):
            continue
        target_raw = str(mapping.get("target") or "")
        target = target_raw.split(".")[-1].split("/")[-1]
        source = str(mapping.get("source") or "")
        if not target or not source:
            continue
        target, field = resolve_request_field(mapping, fields)
        target_name = safe_identifier(target, KOTLIN_RESERVED)
        if target_name in used_targets:
            continue
        used_targets.add(target_name)
        expression = (request_values or {}).get(target)
        if expression is None:
            expression = kotlin_value_expr_for_step(source, str(field.get('type') or 'String'),
                                                    response_map_name, prior_step_keys_by_origin)
        args.append(f"{indent}{target_name} = {expression}")
    return args


def ensure_get_sms_code_request_mappings(step: Dict[str, Any]) -> Dict[str, Any]:
    """补齐 /security/getSmsCode 必需参数，避免页面说明遗漏时生成缺参请求。"""
    origin = str(step.get("originUri") or "")
    if origin != "/security/getSmsCode":
        return step
    updated = dict(step)
    mappings = [m for m in (step.get("requestMapping") if isinstance(step.get("requestMapping"), list) else []) if isinstance(m, dict)]
    existing_targets = {str(m.get("target") or "").split(".")[-1].split("/")[-1] for m in mappings}
    required_defaults = [
        ("mobile", "String", "route.mobile"),
        ("deviceId", "String", "device.androidId"),
        ("time", "Long", "computed.currentTimestampSeconds"),
        ("country", "String", "localConfig.countryDialCode"),
        ("smsType", "String", "constant('1')"),
    ]
    for target, target_type, source in required_defaults:
        if target not in existing_targets:
            mappings.append({"target": target, "targetType": target_type, "source": source})
    updated["requestMapping"] = mappings
    return updated


def ensure_register_request_mappings(step: Dict[str, Any]) -> Dict[str, Any]:
    """补齐 /security/register 必需参数。"""
    origin = str(step.get("originUri") or "")
    if origin != "/security/register":
        return step
    updated = dict(step)
    mappings = [m for m in (step.get("requestMapping") if isinstance(step.get("requestMapping"), list) else []) if isinstance(m, dict)]
    existing_targets = {str(m.get("target") or "").split(".")[-1].split("/")[-1] for m in mappings}
    if "deviceId" not in existing_targets:
        mappings.append({"target": "deviceId", "targetType": "String", "source": "device.androidId"})
    updated["requestMapping"] = mappings
    return updated


def kotlin_call_step_code(step: Dict[str, Any], api: Dict[str, Any], binding_id: str,
                          step_index: int, response_map_name: str, selected_origin: str,
                          assign_primary: bool,
                          step_key: Optional[str] = None,
                          prior_step_keys_by_origin: Optional[Dict[str, str]] = None,
                          request_values: Optional[Dict[str, str]] = None,
                          refresh_profile: bool = False, delivery_error: bool = False,
                          cached_profile_only: bool = False) -> str:
    """生成单个 API step 的 Kotlin 请求和调用代码。"""
    step = ensure_get_sms_code_request_mappings(step)
    step = ensure_register_request_mappings(step)
    origin = str(step.get("originUri") or api.get("originUri") or "")
    step_key = step_key or f"step{step_index}"
    api_id = str(api.get("id") or upper_camel(origin))
    request_entity = str(api.get("requestEntity") or f"{api_id}Request")
    request_var = safe_identifier(f"{api_id}Request{step_index}", KOTLIN_RESERVED)
    response_var = safe_identifier(f"{api_id}Response{step_index}", KOTLIN_RESERVED)
    if origin == "/util/submitInfo":
        payload_var = safe_identifier(f"{api_id}Payload{step_index}", KOTLIN_RESERVED)
        primary_line = ""
        if assign_primary or origin == selected_origin:
            primary_line = f"\n        primaryResponse = {response_var}"
        return f'''        val {payload_var} = sources.integrationPoints.collectSubmitInfoPayload(
            bindingId = "{escape_kotlin_string(binding_id)}",
            sources = sources
        )
        val {response_var} = {api_id}Api(apiClient).execute({payload_var})
        {response_map_name}["{escape_kotlin_string(step_key)}"] = {response_var}
        sources.callbacks.onStepSuccess("{escape_kotlin_string(binding_id)}", "{escape_kotlin_string(step_key)}", {response_var}){primary_line}'''
    mappings = step.get("requestMapping") if isinstance(step.get("requestMapping"), list) else []
    uses_timestamp = any(
        preferred_source_expr(str(mapping.get("source") or "")) in {"computed.currentTimestampSeconds", "computed.anonymousToken"}
        for mapping in mappings
        if isinstance(mapping, dict) and mapping.get('target') not in (request_values or {})
    )
    prelude = ""
    if uses_timestamp:
        prelude = "        val bindingCurrentTimestampSeconds = currentTimestampSeconds()\n"
    args = kotlin_request_args_from_mappings(
        mappings,
        api,
        response_map_name=response_map_name,
        prior_step_keys_by_origin=prior_step_keys_by_origin,
        request_values=request_values,
    )
    args_text = ",\n".join(args)
    if args_text:
        args_text = "\n" + args_text + "\n        "
    primary_line = ""
    if assign_primary or origin == selected_origin:
        primary_line = f"\n        primaryResponse = {response_var}"
    cache_seed_line = ""
    if origin == "/security/initDeviceSeed" and request_values is None:
        cache_seed_line = f'''
        AppBindingFlowStore.putAll(mapOf(
            "initDeviceSeedResponse" to {response_var},
            "anonymousTokenSeed" to {response_var}.bindingStringProperty("seed"),
            "deviceId" to {response_var}.bindingStringProperty("deviceId")
        ))'''
    execute_expr = f"{api_id}Api(apiClient).execute({request_var})"
    refresh_arg = 'forceRefresh = true, ' if refresh_profile else ''
    if origin == "/user/getUserInfo":
        execute_expr = f"AppBindingFlowStore.userInfo {{ {execute_expr} }}"
    if origin == "/user/getUserFullInfo":
        execute_expr = f"AppBindingFlowStore.userFullInfo({refresh_arg}load = {{ {execute_expr} }})"
    request_expr = f'{request_entity}({args_text})'
    proto = api.get('_protobufRequest')
    if proto:
        from .protobuf_bindings import protobuf_accessor
        setters = []
        for arg in args:
            name, expression = arg.strip().split(' = ', 1)
            descriptor = proto['fields'][name]
            setter = 'set' + protobuf_accessor(descriptor['wire'])
            setters.append(f'            ({expression})?.let {{ {setter}(it) }}')
        request_expr = proto['class'] + '.newBuilder().apply {\n' + '\n'.join(setters) + '\n        }.build()'
    response_check = ''
    response_contract = api.get('_protobufResponse') or {}
    if 'code' in response_contract.get('fields', {}):
        response_check = f'''
        check({response_var}.bindingStringProperty("code") == "0000") {{
            {response_var}.bindingStringProperty("msg") ?: "Request failed"
        }}'''
        if delivery_error:
            response_check = f'''
        val {response_var}Code = {response_var}.bindingStringProperty("code")
        if ({response_var}Code != "0000") {{
            throw BindingRejectedResponse({response_var}Code, {response_var}.bindingStringProperty("msg"))
        }}'''
    if origin in {'/user/getUserFullInfo', '/user/getUserInfo'} and response_check:
        from .protobuf_bindings import protobuf_accessor
        data = response_contract.get('dataWire')
        data_check = (f'\n                check(result.has{protobuf_accessor(data)}()) {{ "User profile is unavailable" }}'
                      if data else '')
        cache = 'userInfo' if origin == '/user/getUserInfo' else 'userFullInfo'
        cache_args = '' if cache == 'userInfo' else refresh_arg
        execute_expr = f'''AppBindingFlowStore.{cache}({cache_args}load = {{
            {api_id}Api(apiClient).execute({request_var}).also {{ result ->
                check(result.bindingStringProperty("code") == "0000") {{ result.bindingStringProperty("msg") ?: "Request failed" }}{data_check}
            }}
        }})'''
        response_check = ''
    if cached_profile_only and origin == '/user/getUserFullInfo':
        return f'''        val {response_var} = AppBindingFlowStore.value("userFullInfoResponse")
        {response_map_name}["{step_key}"] = {response_var}{primary_line}'''
    if step.get('kycRequest'):
        from .kyc_bindings import kotlin_request
        prelude += '''        val kycDraft = requireNotNull(sources.form.value("kycDraft") as? Map<*, *>) {
            "KYC form values are unavailable"
        }
'''
        request_expr = kotlin_request(api, step['kycRequest'])
    return f'''{prelude}        val {request_var} = {request_expr}
        val {response_var} = {execute_expr}
        {response_map_name}["{escape_kotlin_string(step_key)}"] = {response_var}{response_check}
        sources.callbacks.onStepSuccess("{escape_kotlin_string(binding_id)}", "{escape_kotlin_string(step_key)}", {response_var}){cache_seed_line}{primary_line}'''


def kotlin_coordinator_method_map(bindings: List[Dict[str, Any]], api_manifest: Dict[str, Any]) -> Dict[str, str]:
    """复用 coordinator 的方法命名规则，建立 bindingId -> coordinatorMethod。"""
    apis = api_by_origin(api_manifest)
    groups = grouped_bindings(bindings)
    used_names = set()
    result = {}
    for binding in groups:
        origin = selected_origin_uri(binding)
        selected_api = apis.get(origin)
        if not selected_api and not is_local_business_binding(binding):
            continue
        base_name = safe_identifier(str(binding.get("action") or (selected_api or {}).get("id") or origin), KOTLIN_RESERVED)
        method_name = base_name
        index = 2
        while method_name in used_names:
            method_name = f"{base_name}{index}"
            index += 1
        used_names.add(method_name)
        for binding_id in binding.get("bindingIds", []) or []:
            result[str(binding_id)] = method_name
    return result


def kotlin_slot_method_name(binding: Dict[str, Any]) -> str:
    """根据 binding id 生成页面可调用的 slot 方法名，避免 action 重名。"""
    raw = str(binding.get("id") or binding.get("action") or "apiBinding")
    return safe_identifier(raw, KOTLIN_RESERVED)


def persisted_profile_api(api_manifest):
    candidates = [item for item in api_manifest.get('apis', []) if item.get('originUri') == '/user/getUserFullInfo']
    return candidates[0] if len(candidates) == 1 and not candidates[0].get('requestFields') else None


def render_kotlin_binding_slots(bindings: List[Dict[str, Any]], api_manifest: Dict[str, Any], package_name: str,
                                local_config: Optional[Dict[str, Any]] = None, persisted_login: bool = False) -> str:
    """生成 Compose/MVVM 页面事件接线用的轻量 slot 层。"""
    coordinator_methods = kotlin_coordinator_method_map(bindings, api_manifest)
    session_provider = ''
    session_value = ''
    if persisted_login:
        session_provider = '''
    val sessionContext = androidx.compose.ui.platform.LocalContext.current.applicationContext
    val persistedLogin = remember(sessionContext) {
        { AppBindingPersistentStore.isLoggedIn(sessionContext) }
    }'''
        session_value = f',\n        {package_name}.authdata.LocalPersistedLogin provides persistedLogin'
    startup_profile = ''
    if (persisted_login and persisted_profile_api(api_manifest)
            and not any(binding.get('policy') == 'startup_profile' for binding in bindings)):
        startup_profile = '''
    androidx.compose.runtime.LaunchedEffect(sessionContext, coordinatorFactory) {
        if (!persistedLogin()) return@LaunchedEffect
        val session = MapBindingSource(AppBindingPersistentStore.snapshot(sessionContext))
        val empty = EmptyBindingSource
        val sources = BindingValueSources(empty, empty, empty, session, empty, empty, empty, empty, empty, empty, empty)
        try {
            withContext(Dispatchers.IO) {
                coordinatorFactory(sources)?.refreshPersistedProfileAtStartup()
            }
        } catch (cancelled: CancellationException) {
            throw cancelled
        } catch (failure: Exception) {
            android.util.Log.w("ApiBinding", "Could not refresh the restored session profile")
        }
    }'''
    methods = []
    used_names = set()
    reads_version_name = any(
        preferred_source_expr(str(mapping.get('source') or '')) == 'device.versionName'
        for binding in bindings for mapping in binding_request_mappings(binding)
    )
    version_entry = ' + ("versionName" to bindingContext.bindingVersionName())' if reads_version_name else ''
    reads_sms_hash = any(
        preferred_source_expr(str(mapping.get('source') or '')) == 'device.smsHashCode'
        for binding in bindings for mapping in binding_request_mappings(binding)
    )
    sms_hash_entry = ' + ("smsHashCode" to smsAppHash)' if reads_sms_hash else ''
    sms_hash_value = '\n    val smsAppHash = remember(bindingContext) { bindingContext.bindingSmsHashCode() }' if reads_sms_hash else ''
    sms_hash_reader = '''
@Suppress("DEPRECATION")
private fun Context.bindingSmsHashCode(): String? {
    val signatures = try {
        if (android.os.Build.VERSION.SDK_INT >= 28) {
            packageManager.getPackageInfo(packageName, android.content.pm.PackageManager.GET_SIGNING_CERTIFICATES)
                .signingInfo?.apkContentsSigners
        } else {
            packageManager.getPackageInfo(packageName, android.content.pm.PackageManager.GET_SIGNATURES).signatures
        }
    } catch (_: android.content.pm.PackageManager.NameNotFoundException) {
        return null
    }
    val signer = signatures?.singleOrNull() ?: return null
    val input = "$packageName ${signer.toCharsString()}".toByteArray(Charsets.UTF_8)
    val digest = java.security.MessageDigest.getInstance("SHA-256").digest(input).copyOf(9)
    return android.util.Base64.encodeToString(
        digest, android.util.Base64.NO_PADDING or android.util.Base64.NO_WRAP
    ).take(11)
}
''' if reads_sms_hash else ''
    version_reader = '''
@Suppress("DEPRECATION")
private fun Context.bindingVersionName(): String = try {
    packageManager.getPackageInfo(packageName, 0).versionName.orEmpty()
} catch (_: android.content.pm.PackageManager.NameNotFoundException) {
    ""
}
''' if reads_version_name else ''
    for binding in bindings:
        binding_id = str(binding.get("id") or "")
        coordinator_method = coordinator_methods.get(binding_id)
        if not coordinator_method:
            continue
        method_name = kotlin_slot_method_name(binding)
        index = 2
        while method_name in used_names:
            method_name = f"{kotlin_slot_method_name(binding)}{index}"
            index += 1
        used_names.add(method_name)
        session_gate = ('        if (sessionProvider()["token"]?.toString().isNullOrBlank()) return\n'
                        if binding.get("policy") in {"startup_profile", "home_profile_load"} else "")
        startup_scope = ', keepRunningAfterScreenExit = true' if session_gate else ''
        operation = f'coordinator.{coordinator_method}()'
        if binding.get('policy') == 'app_version_check':
            operation = (f'kotlinx.coroutines.withTimeoutOrNull({int(binding["timeoutMs"])}L) {{ {operation} }}'
                         ' ?: error("App version check timed out")')
        methods.append(f'''    /**
     * 触发绑定动作 `{escape_kotlin_string(binding_id)}`。
     *
     * 方法作用：从当前页面状态、路由参数、缓存等来源读取参数，并委托 `AppApiBindingCoordinator` 执行对应 API 流程。
     * 返回值：无。执行结果通过 `rememberAppApiBindingSlots` 的 `onResult` 或 `onError` 回调返回给页面层。
     */
    fun {method_name}() {{
{session_gate}        launchBinding("{escape_kotlin_string(binding_id)}"{startup_scope}) {{ coordinator -> {operation} }}
    }}''')
    methods_text = "\n\n".join(methods) if methods else ""
    await_cases = '\n'.join(
        f'                "{escape_kotlin_string(key)}" -> coordinator.{value}()'
        for key,value in coordinator_methods.items())
    config_items = ", ".join(f'"{escape_kotlin_string(key)}" to "{escape_kotlin_string(value)}"'
                             for key, value in sorted((local_config or {}).items()))
    config_expr = f"mapOf({config_items})" if config_items else "emptyMap()"
    return f'''package {package_name}.integration.api

import android.provider.Settings
import android.content.Context
import androidx.compose.runtime.Composable
import androidx.compose.runtime.CompositionLocalProvider
import androidx.compose.runtime.remember
import androidx.compose.runtime.rememberCoroutineScope
import androidx.compose.runtime.staticCompositionLocalOf
import androidx.compose.ui.platform.LocalContext
import kotlinx.coroutines.CoroutineScope
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.launch
import kotlinx.coroutines.withContext
import kotlinx.coroutines.CancellationException
import kotlinx.coroutines.SupervisorJob
import kotlinx.coroutines.isActive
import kotlinx.coroutines.sync.Mutex
import kotlinx.coroutines.sync.withLock

/**
 * 页面事件到 API 编排器的轻量接线层。
 *
 * 方法作用：为 Screen/ViewModel 暴露可直接调用的绑定动作，例如页面加载、按钮点击、下拉选择、刷新或加载更多。
 * 构造参数说明：
 * @param scope 执行绑定动作使用的协程作用域。
 * @param coordinatorFactory 根据当前参数来源创建 `AppApiBindingCoordinator` 的工厂函数，通常由宿主 App 或 DI 层注入。
 * @param stateProvider 页面状态参数来源，例如输入框、勾选框、验证码等当前 UI 状态。
 * @param routeProvider 路由参数来源，例如上一个页面传入的 `mobile`、`smsCode`。
 * @param flowProvider 跨页面业务流程参数来源，用于读取前置步骤缓存的临时值。
 * @param sessionProvider 登录态或用户会话参数来源，例如 token、userId。
 * @param localConfigProvider 本地配置参数来源，例如国家区号、渠道号、包名等。
 * @param deviceProvider 设备参数来源，例如 deviceId、系统信息。
 * @param pagingProvider 分页参数来源，例如 page、pageSize、cursor。
 * @param cacheProvider 本地缓存参数来源，例如匿名 token seed、已缓存配置。
 * @param responseProvider 上一次接口响应参数来源，用于后续步骤取值。
 * @param computedProvider 计算型参数来源，例如时间戳、签名、匿名 token。
 * @param formProvider 表单参数来源，适用于动态表单或非固定页面字段。
 * @param integrationPoints 外部模块插入点集合，例如设备信息采集构造 submitInfo 请求体。
 * @param onResult 绑定动作执行成功后的回调，参数为绑定 ID 和执行结果。
 * @param onError 绑定动作执行失败后的回调，参数为绑定 ID 和异常对象。
 * @param onMissingCoordinator 未注入 `AppApiBindingCoordinator` 时的回调。
 */
class AppApiBindingSlots(
    private val scope: CoroutineScope,
    private val coordinatorFactory: (BindingValueSources) -> AppApiBindingCoordinator?,
    private val stateProvider: () -> Map<String, Any?>,
    private val routeProvider: () -> Map<String, Any?>,
    private val flowProvider: () -> Map<String, Any?>,
    private val sessionProvider: () -> Map<String, Any?>,
    private val localConfigProvider: () -> Map<String, Any?>,
    private val deviceProvider: () -> Map<String, Any?>,
    private val pagingProvider: () -> Map<String, Any?>,
    private val cacheProvider: () -> Map<String, Any?>,
    private val responseProvider: () -> Map<String, Any?>,
    private val computedProvider: () -> Map<String, Any?>,
    private val formProvider: () -> Map<String, Any?>,
    private val integrationPoints: BindingIntegrationPoints,
    private val errorPolicy: BindingErrorPolicy,
    private val onResult: (String, BindingApiFlowResult) -> Unit,
    private val onError: (String, Throwable) -> Unit,
    private val onMissingCoordinator: (String) -> Unit,
    private val onFinished: (String) -> Unit = {{}}
) {{
    /** Await in the caller's operation scope; the model retains cancellation and result ownership. */
    suspend fun awaitBinding(bindingId: String): BindingApiFlowResult {{
        val currentState = stateProvider()
        val currentRoute = routeProvider()
        val sources = BindingValueSources(
            state = MapBindingSource(currentState), route = MapBindingSource(currentRoute),
            flow = MapBindingSource(AppBindingFlowStore.snapshot() + flowProvider()),
            session = MapBindingSource(sessionProvider()), localConfig = MapBindingSource(localConfigProvider()),
            device = MapBindingSource(deviceProvider()), paging = MapBindingSource(pagingProvider()),
            cache = MapBindingSource(cacheProvider()), response = MapBindingSource(responseProvider()),
            computed = MapBindingSource(computedProvider()), form = MapBindingSource(formProvider()),
            integrationPoints = integrationPoints, errorPolicy = errorPolicy
        )
        val coordinator = coordinatorFactory(sources)
            ?: throw IllegalStateException("API coordinator is not configured: " + bindingId)
        return withContext(Dispatchers.IO) {{
            when (bindingId) {{
{await_cases}
                else -> throw IllegalArgumentException("Unknown API binding: " + bindingId)
            }}
        }}
    }}

    /**
     * 启动一次 API 绑定流程。
     *
     * 方法作用：收集页面状态、路由、流程缓存、登录态、本地配置、设备信息等参数来源，创建 coordinator 后执行指定绑定块。
     * @param bindingId 当前绑定动作 ID，用于结果回调、错误回调和日志定位。
     * @param block 实际执行的 coordinator 调用逻辑。
     * 返回值：无。异步执行结果通过 `onResult`、`onError` 或 `onMissingCoordinator` 返回。
     */
    private fun launchBinding(
        bindingId: String,
        keepRunningAfterScreenExit: Boolean = false,
        block: suspend (AppApiBindingCoordinator) -> BindingApiFlowResult
    ) {{
        val executionScope = if (keepRunningAfterScreenExit) AppBindingStartupScope else scope
        executionScope.launch {{
            try {{
            val currentState = stateProvider()
            val currentRoute = routeProvider()
            AppBindingFlowStore.putAll(currentRoute)
            AppBindingFlowStore.putAll(currentState)
            val sources = BindingValueSources(
                state = MapBindingSource(currentState),
                route = MapBindingSource(currentRoute),
                flow = MapBindingSource(AppBindingFlowStore.snapshot() + flowProvider()),
                session = MapBindingSource(sessionProvider()),
                localConfig = MapBindingSource(localConfigProvider()),
                device = MapBindingSource(deviceProvider()),
                paging = MapBindingSource(pagingProvider()),
                cache = MapBindingSource(cacheProvider()),
                response = MapBindingSource(responseProvider()),
                computed = MapBindingSource(computedProvider()),
                form = MapBindingSource(formProvider()),
                integrationPoints = integrationPoints,
                errorPolicy = errorPolicy
            )
            val coordinator = coordinatorFactory(sources)
            if (coordinator == null) {{
                if (scope.isActive) onMissingCoordinator(bindingId)
                return@launch
            }}
            val result = withContext(Dispatchers.IO) {{ block(coordinator) }}
            if (scope.isActive) onResult(bindingId, result)
            }} catch (cancelled: CancellationException) {{
                throw cancelled
            }} catch (error: Throwable) {{
                if (scope.isActive) onError(bindingId, error)
            }} finally {{
                if (scope.isActive) onFinished(bindingId)
            }}
        }}
    }}

{methods_text}
}}

private val AppBindingStartupScope = CoroutineScope(SupervisorJob() + Dispatchers.Main.immediate)

/** Fixed values resolved by the generation scripts; no runtime configuration file. */
private val GENERATED_LOCAL_CONFIG: Map<String, Any?> = {config_expr}

class MapBindingSource(
    private val values: Map<String, Any?>
) : BindingSource {{
    override fun value(key: String): Any? = values[key]
}}

object AppBindingFlowStore {{
    private val values = linkedMapOf<String, Any?>()
    private const val USER_FULL_INFO_KEY = "userFullInfoResponse"
    private const val USER_INFO_KEY = "userInfoResponse"
    private var profileRevision = 0L
    private val userFullInfoMutex = Mutex()
    private val userInfoMutex = Mutex()

    @Synchronized
    fun invalidateUserProfiles() {{
        values.remove(USER_FULL_INFO_KEY)
        values.remove(USER_INFO_KEY)
        profileRevision += 1
    }}

    suspend fun userFullInfo(forceRefresh: Boolean = false, load: suspend () -> Any?): Any? =
        cachedProfile(USER_FULL_INFO_KEY, userFullInfoMutex, forceRefresh, load)

    suspend fun userInfo(load: suspend () -> Any?): Any? =
        cachedProfile(USER_INFO_KEY, userInfoMutex, false, load)

    /** One app-session cache; never publish a response from a prior session. */
    private suspend fun cachedProfile(key: String, mutex: Mutex, forceRefresh: Boolean,
                                      load: suspend () -> Any?): Any? = mutex.withLock {{
        val revision = synchronized(this) {{
            if (!forceRefresh) values[key]?.let {{ return@withLock it }}
            profileRevision
        }}
        val response = load()
        synchronized(this) {{
            check(revision == profileRevision) {{ "Session changed while loading user information" }}
            if (response != null) values[key] = response
        }}
        response
    }}

    @Synchronized
    fun putAll(newValues: Map<String, Any?>) {{
        newValues.forEach {{ (key, value) ->
            if (value != null) values[key] = value
        }}
    }}

    @Synchronized
    fun removeKeys(keys: Set<String>) {{
        keys.forEach {{ values.remove(it) }}
    }}

    @Synchronized
    fun snapshot(): Map<String, Any?> = values.toMap()

    @Synchronized
    fun value(key: String): Any? = values[key]

    fun string(key: String): String? = value(key)?.toString()
}}

/**
 * Compose 层保存 coordinator 工厂函数的 CompositionLocal。
 *
 * 方法作用：允许页面树内的 `rememberAppApiBindingSlots` 自动获取宿主注入的 `AppApiBindingCoordinator` 创建逻辑。
 */
val LocalAppApiBindingCoordinatorFactory = staticCompositionLocalOf<((BindingValueSources) -> AppApiBindingCoordinator?)?> {{ null }}

/**
 * 为子 Composable 注入 API 绑定 coordinator 工厂函数。
 *
 * 方法作用：把宿主 App 或 DI 层创建 coordinator 的能力传递给页面树。
 * @param coordinatorFactory 根据当前参数来源创建 `AppApiBindingCoordinator` 的工厂函数。
 * @param content 需要使用 API 绑定能力的 Compose 内容。
 * 返回值：无，直接渲染 `content`。
 */
@Composable
fun AppApiBindingProvider(
    coordinatorFactory: (BindingValueSources) -> AppApiBindingCoordinator?,
    content: @Composable () -> Unit
) {{
    {session_provider}{startup_profile}
    CompositionLocalProvider(LocalAppApiBindingCoordinatorFactory provides coordinatorFactory{session_value}) {{
        content()
    }}
}}

/**
 * 创建并记忆页面可调用的 API 绑定插槽对象。
 *
 * 方法作用：在 Compose 页面中集中声明页面状态、路由参数、登录态、本地配置、设备信息等取值来源，并返回 `AppApiBindingSlots` 供事件回调调用。
 * @param state 页面状态参数来源，例如手机号、密码、OTP、图形验证码等。
 * @param route 路由参数来源，例如从上一个页面传入的 `mobile`、`smsCode`。
 * @param flow 跨页面流程参数来源，默认读取空 Map；可结合 `AppBindingFlowStore` 使用。
 * @param session 登录态参数来源，例如 token、用户 ID。
 * @param localConfig 本地配置参数来源，例如国家区号、包名、渠道配置。
 * @param device 设备参数来源，例如 deviceId、AndroidId。
 * @param paging 分页参数来源，例如 page、pageSize、cursor。
 * @param cache 本地缓存参数来源，例如匿名 token seed、已缓存协议文本。
 * @param response 接口响应参数来源，用于多接口串联时从前置响应取值。
 * @param computed 计算参数来源，例如时间戳、签名值、匿名 token。
 * @param form 动态表单参数来源，用于页面字段不固定的场景。
 * @param integrationPoints 外部模块插入点集合，用于接入设备信息采集、风控采集等非 API SDK 模块。
 * @param errorPolicy 错误补偿策略，例如登录返回需要验证码时自动触发验证码刷新接口。
 * @param coordinatorFactory coordinator 工厂函数；未传入时从 `LocalAppApiBindingCoordinatorFactory` 获取。
 * @param onResult 绑定执行成功回调，参数为绑定 ID 和流程结果。
 * @param onError 绑定执行失败回调，参数为绑定 ID 和异常对象。
 * @param onMissingCoordinator 缺少 coordinator 注入时的回调。
 * @return 返回页面可直接调用的 `AppApiBindingSlots`。
 */
@Composable
fun rememberAppApiBindingSlots(
    state: () -> Map<String, Any?> = {{ emptyMap() }},
    route: () -> Map<String, Any?> = {{ emptyMap() }},
    flow: () -> Map<String, Any?> = {{ emptyMap() }},
    session: () -> Map<String, Any?> = {{ emptyMap() }},
    localConfig: () -> Map<String, Any?> = {{ emptyMap() }},
    device: () -> Map<String, Any?> = {{ emptyMap() }},
    paging: () -> Map<String, Any?> = {{ emptyMap() }},
    cache: () -> Map<String, Any?> = {{ emptyMap() }},
    response: () -> Map<String, Any?> = {{ emptyMap() }},
    computed: () -> Map<String, Any?> = {{ emptyMap() }},
    form: () -> Map<String, Any?> = {{ emptyMap() }},
    integrationPoints: BindingIntegrationPoints = EmptyBindingIntegrationPoints,
    errorPolicy: BindingErrorPolicy = NoopBindingErrorPolicy,
    coordinatorFactory: ((BindingValueSources) -> AppApiBindingCoordinator?)? = LocalAppApiBindingCoordinatorFactory.current,
    onResult: (String, BindingApiFlowResult) -> Unit = {{ _, _ -> }},
    onError: (String, Throwable) -> Unit = {{ _, _ -> }},
    onMissingCoordinator: (String) -> Unit = {{ _ -> }},
    onFinished: (String) -> Unit = {{ _ -> }}
): AppApiBindingSlots {{
    val bindingContext = LocalContext.current{sms_hash_value}
    val scope = rememberCoroutineScope()
    return remember(scope, coordinatorFactory, state, route, flow, session, localConfig, device, paging, cache, response, computed, form, integrationPoints, errorPolicy, onResult, onError, onMissingCoordinator, onFinished, bindingContext) {{
        AppApiBindingSlots(
            scope = scope,
            coordinatorFactory = coordinatorFactory ?: {{ null }},
            stateProvider = state,
            routeProvider = route,
            flowProvider = flow,
            sessionProvider = {{ AppBindingPersistentStore.snapshot(bindingContext) + session() }},
            localConfigProvider = {{
                val values = mapOf("packageName" to bindingContext.packageName) + GENERATED_LOCAL_CONFIG + localConfig()
                values
            }},
            deviceProvider = {{
                val androidId = Settings.Secure.getString(bindingContext.contentResolver, Settings.Secure.ANDROID_ID)
                mapOf(
                    "androidId" to androidId,
                    "deviceId" to androidId
                ){sms_hash_entry} + device(){version_entry}
            }},
            pagingProvider = paging,
            cacheProvider = {{ AppBindingPersistentStore.snapshot(bindingContext) + cache() }},
            responseProvider = response,
            computedProvider = {{ mapOf(
                "currentTimestampSeconds" to (System.currentTimeMillis() / 1000L)
            ) + computed() }},
            formProvider = form,
            integrationPoints = integrationPoints,
            errorPolicy = errorPolicy,
            onResult = onResult,
            onError = onError,
            onMissingCoordinator = onMissingCoordinator,
            onFinished = onFinished
        )
    }}
}}
{version_reader}{sms_hash_reader}
'''


def render_kotlin(bindings: List[Dict[str, Any]], api_manifest: Dict[str, Any], screens_manifest: Dict[str, Any],
                  app_package_name: str) -> str:
    """生成 Android/Compose Kotlin 插槽 coordinator，并按 steps/onErrorSteps 编排 API 调用。"""
    api_package = str(api_manifest.get("packageName") or f"{app_package_name}.api")
    apis = api_by_origin(api_manifest)
    groups = grouped_bindings(bindings)
    imports = {f"{api_package}.SdkApiClient", "android.util.Base64", "java.security.MessageDigest"}
    uses_anonymous_token = any(
        preferred_source_expr(str(mapping.get("source") or "")) == "computed.anonymousToken"
        for binding in groups
        for _, step in binding_step_items(binding)
        for mapping in (step.get("requestMapping") if isinstance(step.get("requestMapping"), list) else [])
        if isinstance(mapping, dict)
    )
    if uses_anonymous_token:
        imports.add("android.util.Base64")
        imports.add("java.security.MessageDigest")
    if any(binding.get('actionKey') == 'auth.otp.send' for binding in groups):
        imports.add("kotlinx.coroutines.sync.withLock")
    # Bind original manifest keys to compile-time SDK property access. R8 may
    # rename/remove getters discovered only by string-based reflection.
    # Response adapters decode wire keys but do not expose an original-key map.
    # Use qualified entity names so equal short names cannot collide with imports.
    response_property_cases = []
    seen_response_entities = set()
    for api in api_manifest.get("apis", []) or []:
        entity = str(api.get("responseEntity") or "")
        if not entity or entity in {"String", "ByteArray"} or entity in seen_response_entities:
            continue
        if api.get('protocol') == 'PROTOBUF':
            proto = api.get('_protobufResponse') or {}
            if not proto:
                continue
            from .protobuf_bindings import protobuf_accessor, protobuf_response_fields
            fields = {}
            for key, field in proto['fields'].items():
                if key in {'code', 'msg'}:
                    fields[key] = f'target.get{protobuf_accessor(field["wire"])}()'
            data = proto.get('dataWire')
            # Use presence checks for the envelope and optional scalar fields.
            for key, field in protobuf_response_fields(api).items():
                if key in fields or field.get('repeated') or field['type'] not in {'string', 'bool', 'int32', 'int64', 'double'}:
                    continue
                owner = 'target'
                if data:
                    name = protobuf_accessor(data)
                    owner += f'.get{name}()'
                field_name = protobuf_accessor(field['wire'])
                getter = owner + f'.get{field_name}()'
                checks = [f'target.has{protobuf_accessor(data)}()'] if data else []
                if field['presence']:
                    checks.append(owner + f'.has{field_name}()')
                fields[key] = f'if ({" && ".join(checks)}) {getter} else null' if checks else getter
            cases = '\n'.join(f'            "{key}" -> {expr}' for key, expr in fields.items())
            response_property_cases.append(f'        is {proto["class"]} -> return when (fieldName) {{\n'
                                           + cases + '\n            else -> null\n        }')
            seen_response_entities.add(entity)
            continue
        fields = []
        for field in api.get("responseFields", []) or []:
            path = str(field.get("path") or field.get("name") or "")
            if (not path or "." in path or int(field.get("depth") or 1) != 1
                    or ("obfuscatedPath" in field and not field["obfuscatedPath"])):
                # SDK parse_fields omits entries without a wire key. Older
                # caller-provided manifests may omit this metadata entirely.
                continue
            name = str(field.get("name") or path)
            # Kotlin quoted identifiers preserve spelling rather than recasing
            # names such as sType, user_id or SDK keyword properties.
            property_name = f"`{name}`"
            if str(api_manifest.get("language") or "kotlin").lower() == "java":
                # Match api_sdk_generator.java_safe and upper exactly, without
                # importing its AI-provider dependencies into deterministic replay.
                java_name = re.sub(r"[^A-Za-z0-9_]", "_", name)
                if not java_name or java_name[0].isdigit():
                    java_name = "field_" + java_name
                if java_name in {"class", "public", "private", "final", "new", "return", "void", "int", "long"}:
                    java_name += "_"
                property_name = "get" + java_name[:1].upper() + java_name[1:] + "()"
            fields.append(f'            "{escape_kotlin_string(path)}" -> target.{property_name}')
        response_property_cases.append(
            f"        is {api_package}.generated.entity.{entity} -> return when (fieldName) {{\n"
            + "\n".join(fields) + "\n            else -> null\n        }")
        seen_response_entities.add(entity)
    response_property_cases_text = "\n".join(response_property_cases)
    # Java SDK exceptions can be package-private; a same-package, typed bridge
    # exposes their public getters without reflective access or visibility hacks.
    if str(api_manifest.get("language") or "kotlin").lower() == "java":
        sdk_error_code = f"{api_package}.BindingSdkErrorAccess.code(this)"
        sdk_error_message = f"{api_package}.BindingSdkErrorAccess.message(this)"
    else:
        sdk_error_code = f"if (this is {api_package}.SdkBusinessException) code else null"
        sdk_error_message = f"if (this is {api_package}.SdkBusinessException) msg else null"

    methods = []
    unsupported = []
    used_names = set()
    profile = persisted_profile_api(api_manifest)
    if profile and not any(binding.get('policy') == 'startup_profile' for binding in bindings):
        origin = profile['originUri']
        api_id = profile.get('id') or upper_camel(origin)
        imports.add(f'{api_package}.generated.{api_id}Api')
        if not profile.get('_protobufRequest'):
            imports.add(f'{api_package}.generated.entity.{profile.get("requestEntity") or api_id + "Request"}')
        refresh = kotlin_call_step_code({'originUri': origin, 'requestMapping': []},
                                        profile, 'account.profile.refresh_on_startup', 1, 'stepResponses', '', False)
        methods.append(f'''    internal suspend fun refreshPersistedProfileAtStartup() {{
        val stepResponses = linkedMapOf<String, Any?>()
{refresh}
    }}''')
        used_names.add('refreshPersistedProfileAtStartup')

    for binding in groups:
        origin = selected_origin_uri(binding)
        selected_api = apis.get(origin)
        local_business = is_local_business_binding(binding)
        policy = binding.get("policy")
        if not selected_api and not local_business:
            unsupported.append((binding, f"API not found: {origin}"))
            continue

        steps = [step for step in binding.get("steps", []) or [] if isinstance(step, dict)]
        if not steps and not local_business:
            steps = [{
                "type": "api",
                "originUri": origin,
                "apiId": selected_api.get("id"),
                "method": selected_api.get("method"),
                "description": selected_api.get("description"),
                "requestMapping": binding.get("requestMapping", []),
            }]
        on_error_steps = [step for step in binding.get("onErrorSteps", []) or [] if isinstance(step, dict)]

        all_step_origins = [str(step.get("originUri") or "") for step in steps + on_error_steps]
        missing_origins = [step_origin for step_origin in all_step_origins if step_origin and step_origin not in apis]
        if missing_origins:
            unsupported.append((binding, f"Step API not found: {', '.join(missing_origins)}"))
            continue

        for step in steps + on_error_steps:
            step_origin = str(step.get('originUri') or '')
            api = apis.get(step_origin)
            if not api:
                continue
            api_id = str(api.get("id") or upper_camel(step_origin))
            request_entity = str(api.get("requestEntity") or f"{api_id}Request")
            imports.add(f"{api_package}.generated.{api_id}Api")
            if not api.get('_protobufRequest'):
                imports.add(f"{api_package}.generated.entity.{request_entity}")
                if step.get('kycRequest'):
                    imports.add(f"{api_package}.generated.entity.*")

        base_name = safe_identifier(str(binding.get("action") or (selected_api or {}).get("id") or origin), KOTLIN_RESERVED)
        method_name = base_name
        index = 2
        while method_name in used_names:
            method_name = f"{base_name}{index}"
            index += 1
        used_names.add(method_name)

        binding_id = str(binding.get("id") or method_name)
        if local_business:
            decision = ('cachedUserRequiresKyc(sources.session)' if policy == 'loan_application_gate' else 'null')
            methods.append(f'''    suspend fun {method_name}(): BindingApiFlowResult {{
        return BindingApiFlowResult(null, emptyMap(), emptyMap(), requiresKyc = {decision})
    }}''')
            continue
        main_step_code = []
        main_step_keys_by_origin: Dict[str, str] = {}
        if policy == 'kyc_submit':
            main_step_code.append('''        val kycContext = requireNotNull(bindingContext)
        val kycToken = sources.session.string("token")
        fun checkKycSession() {
            check(!kycToken.isNullOrBlank() && AppBindingPersistentStore.snapshot(kycContext)["token"] == kycToken) {
                "Session changed during KYC submission"
            }
        }''')
        otp_delivery = binding.get('actionKey') == 'auth.otp.send'
        if otp_delivery:
            device_source = next((mapping['source'] for mapping in steps[0].get('requestMapping', [])
                                  if mapping.get('target') == 'deviceId'), 'device.androidId')
            device_value = kotlin_value_expr_for_step(device_source, 'String', 'stepResponses')
            main_step_code.append(f'''        val bindingOtpDeviceId = requireNotNull(
            ({device_value})?.takeIf {{ it.isNotBlank() }}
        ) {{ "Device ID is unavailable" }}
        val bindingOtpPackage = sources.localConfig.string("packageName") ?: BINDING_APP_PACKAGE_NAME''')
        if policy == 'otp_authentication_profile':
            main_step_code.append('        val otpScene = ' + kotlin_value_expr_for_step(
                'state.otpScene', 'String', 'stepResponses'))
        for step_index, step in enumerate(steps, start=1):
            step_origin = str(step.get("originUri") or "")
            api = apis[step_origin]
            step_key = f"step{step_index}"
            request_values = None
            if policy == 'kyc_submit':
                main_step_code.append('        checkKycSession()')
            if otp_delivery:
                request_values = {'deviceId': 'bindingOtpDeviceId'}
                if step_origin == '/security/getSmsCode':
                    request_values.update(anonymousToken='otpCredential.token', time='otpCredential.timestampSeconds')
            step_code = kotlin_call_step_code(
                step,
                api,
                binding_id,
                step_index,
                "stepResponses",
                origin,
                assign_primary=(policy == 'otp_authentication_profile' and
                                step_origin == '/security/register') or
                               (step_index == len(steps) and step_origin != origin
                                and policy not in {'authentication_profile', 'otp_authentication_profile'}),
                step_key=step_key,
                prior_step_keys_by_origin=main_step_keys_by_origin,
                request_values=request_values,
                refresh_profile=policy == 'kyc_profile_load',
                delivery_error=otp_delivery,
                cached_profile_only=binding.get('kycCacheOnly', False),
            )
            if otp_delivery and step_origin == '/security/initDeviceSeed':
                ttl = binding.get('anonymousTokenTtlSeconds') or 0
                step_code = f'''        val otpCredential = OtpCredentialCache.get(bindingOtpPackage, bindingOtpDeviceId, {ttl}L) {{
{indent_multiline(step_code, 4)}
            requireNotNull(stepResponses["{step_key}"].bindingStringProperty("seed")?.takeIf {{ it.isNotBlank() }}) {{
                "Anonymous token seed is unavailable"
            }}
        }}'''
            main_step_keys_by_origin.setdefault(step_origin, step_key)
            if policy in {'authentication_profile', 'otp_authentication_profile'} and step_origin == "/security/verifySmsCodeForOTP":
                step_code += f'''
        val otpAccepted = requireNotNull(BindingApiFlowResult(primaryResponse, stepResponses, onErrorStepResponses)
            .stepBooleanValue("{step_key}", "flag")) {{ "OTP verification response is missing its result" }}
        if (!otpAccepted) throw BindingOtpRejectedException()'''
            elif (step_origin == "/security/verifySmsCodeForOTP"
                    and any(following.get('originUri') == '/security/register' for following in steps[step_index:])):
                # The declared OTP flag is a prerequisite, not just a post-flow
                # toast: never call registration when verification was rejected.
                step_code += f'''
        if (BindingApiFlowResult(primaryResponse, stepResponses, onErrorStepResponses).stepBooleanValue("{step_key}", "flag") != true) {{
            return BindingApiFlowResult(primaryResponse, stepResponses, onErrorStepResponses)
        }}'''
            if policy == 'otp_authentication_profile' and step.get('otpScene') in {'login', 'register'}:
                step_code = f'        if (otpScene == "{step["otpScene"]}") {{\n' + indent_multiline(step_code, 4) + '\n        }'
            main_step_code.append(step_code)
            if policy in {'authentication_profile', 'otp_authentication_profile'} and step_index == len(steps) - 1:
                auth_response = 'primaryResponse' if policy == 'otp_authentication_profile' else f'stepResponses["{step_key}"]'
                main_step_code.append(f'''        val authContext = requireNotNull(bindingContext)
        val authenticatedToken = requireNotNull({auth_response}.bindingStringProperty("token")?.takeIf {{ it.isNotBlank() }})
        AppBindingPersistentStore.saveSession(authContext, mapOf(
            "token" to authenticatedToken,
            "userId" to {auth_response}.bindingStringProperty("userId"),
            "customerId" to {auth_response}.bindingStringProperty("customerId"),
            "mobile" to (sources.route.string("mobile") ?: sources.flow.string("mobile") ?: sources.state.string("mobile"))
        ))''')

        on_error_step_code = []
        catch_error_step_code = []
        for step_index, step in enumerate(on_error_steps, start=1):
            step_origin = str(step.get("originUri") or "")
            api = apis[step_origin]
            step_key = f"onErrorStep{step_index}"
            call_code = kotlin_call_step_code(
                step,
                api,
                binding_id,
                step_index,
                "onErrorStepResponses",
                origin,
                assign_primary=False,
                step_key=step_key,
                prior_step_keys_by_origin=main_step_keys_by_origin,
            )
            condition_comment = escape_kotlin_string(sanitize_source_comment(str(step.get("condition") or "")))
            on_error_step_code.append(f"""        // condition: {condition_comment}
        if (sources.errorPolicy.shouldRunOnErrorStep("{escape_kotlin_string(binding_id)}", "{escape_kotlin_string(step_key)}", primaryResponse)) {{
{call_code}
        }}""")
            catch_error_step_code.append(f"""            // condition: {condition_comment}
            if (sources.errorPolicy.shouldRunOnErrorStep("{escape_kotlin_string(binding_id)}", "{escape_kotlin_string(step_key)}", bindingError)) {{
{indent_multiline(call_code, 4)}
            }}""")

        trigger_comments = "\n".join(
            f"     * - {t.get('screen')}.{t.get('componentId') or 'page'}.{t.get('event')}"
            for t in binding.get("triggers", [])
        )
        primary_api_id = str(selected_api.get("id") or upper_camel(origin))
        step_summary = " -> ".join(
            f"step{index}:{apis[str(step.get('originUri') or '')].get('id')}"
            for index, step in enumerate(steps, start=1)
        )
        error_step_summary = ", ".join(
            f"onErrorStep{index}:{apis[str(step.get('originUri') or '')].get('id')}"
            for index, step in enumerate(on_error_steps, start=1)
        ) or "none"
        success = binding.get("success") if isinstance(binding.get("success"), dict) else {}
        success_summary = escape_kotlin_string(sanitize_source_comment(str(success.get("rawSuccess") or "")))
        failure_summary = escape_kotlin_string(sanitize_source_comment(str(success.get("rawFailure") or "")))
        main_body = "\n".join(main_step_code)
        if policy in {'startup_profile', 'home_profile_load'}:
            main_body = '''        val startupContext = requireNotNull(bindingContext)
        val startupToken = sources.session.string("token")
        check(!startupToken.isNullOrBlank() && AppBindingPersistentStore.snapshot(startupContext)["token"] == startupToken) {
            "Session changed before loading user information"
        }
''' + main_body
        if policy == 'kyc_submit':
            main_body += '\n        checkKycSession()'
            if steps[-1].get('originUri') == '/user/finishPersonalInfo':
                main_body += '\n        AppBindingFlowStore.invalidateUserProfiles()'
        if policy == 'loan_application_gate':
            main_body = '''        if (cachedUserRequiresKyc(sources.session)) {
            return BindingApiFlowResult(null, stepResponses, onErrorStepResponses, requiresKyc = true)
        }
''' + main_body
        decision = ''
        result_prelude = ''
        if policy in {'authentication_profile', 'otp_authentication_profile'}:
            main_body += '''
        check(AppBindingPersistentStore.snapshot(authContext)["token"] == authenticatedToken) {
            "Session changed while loading user information"
        }'''
            decision = f',\n            requiresKyc = userRequiresKyc(stepResponses["step{len(steps)}"])'
        elif policy == 'loan_application_gate':
            decision = ',\n            requiresKyc = false'
        elif policy == 'app_version_check':
            result_prelude = '''
        val updateVersion = newerAppVersion(sources.device.string("versionName"),
            primaryResponse.bindingPropertyValue("version") as? String)'''
            decision = ''',
            appUpdateVersion = updateVersion,
            appUpdateRequired = updateVersion != null && primaryResponse.bindingPropertyValue("isForce") == true'''
        error_body = "\n" + "\n".join(on_error_step_code) if on_error_step_code else ""
        if catch_error_step_code:
            main_body = "        try {\n" + indent_multiline(main_body, 4) + "\n        } catch (bindingError: Throwable) {\n" + "\n".join(catch_error_step_code) + "\n            throw bindingError\n        }"
        methods.append(f"""    /**
     * 执行 API 绑定流程 `{escape_kotlin_string(binding_id)}`。
     *
     * 方法作用：按照绑定建议中声明的步骤顺序调用 API，并收集主流程响应与错误补偿流程响应。
     * 绑定 ID：{", ".join(binding.get("bindingIds", []))}
     * 主接口 ID：{primary_api_id}
     * 执行模式：{binding.get("executionMode") or "single"}
{trigger_comments}
     * 主流程步骤：{step_summary}
     * 错误处理步骤：{error_step_summary}
     * 成功处理建议：{success_summary}
     * 失败处理建议：{failure_summary}
     * @return 返回 `BindingApiFlowResult`，包含主响应、步骤响应集合和错误处理步骤响应集合。
     */
    suspend fun {method_name}(): BindingApiFlowResult {{
        val stepResponses = linkedMapOf<String, Any?>()
        val onErrorStepResponses = linkedMapOf<String, Any?>()
        var primaryResponse: Any? = null
{main_body}
        if (primaryResponse == null) {{
            primaryResponse = stepResponses.values.lastOrNull()
        }}{error_body}{result_prelude}
        return BindingApiFlowResult(
            primaryResponse = primaryResponse,
            stepResponses = stepResponses,
            onErrorStepResponses = onErrorStepResponses{decision}
        )
    }}""")

    unsupported_comments = "\n".join(
        f"    // 已跳过绑定 {b.get('id')}：{escape_kotlin_string(sanitize_source_comment(reason))}" for b, reason in unsupported
    )
    import_text = "\n".join(f"import {item}" for item in sorted(imports))
    methods_text = "\n\n".join(methods) if methods else "    // No API bindings were generated."

    config_items = ", ".join(f'"{escape_kotlin_string(key)}" to "{escape_kotlin_string(value)}"'
                             for key, value in sorted(screens_manifest.get("localConfig", {}).items()))
    config_expr = f"mapOf({config_items})" if config_items else "emptyMap()"
    decision_helpers = ''
    if any(binding.get('actionKey') == 'auth.otp.send' for binding in groups):
        decision_helpers += '''
private data class OtpCredential(val token: String, val timestampSeconds: Long)

private object OtpCredentialCache {
    private data class Scope(val packageName: String, val deviceId: String, val ttl: Long)
    private val mutex = kotlinx.coroutines.sync.Mutex()
    private var cached: Pair<Scope, OtpCredential>? = null

    suspend fun get(packageName: String, deviceId: String, ttl: Long, loadSeed: suspend () -> String): OtpCredential {
        suspend fun generate(): OtpCredential {
            val seed = loadSeed()
            val timestamp = currentTimestampSeconds()
            return OtpCredential(requireNotNull(buildAnonymousToken(seed, timestamp, packageName)), timestamp)
        }
        if (ttl == 0L) return generate()
        return mutex.withLock {
            val scope = Scope(packageName, deviceId, ttl)
            val existing = cached
            if (existing != null && existing.first == scope &&
                currentTimestampSeconds() - existing.second.timestampSeconds in 0L until ttl) {
                return@withLock existing.second
            }
            generate().also { cached = scope to it }
        }
    }
}
'''
    if any(binding.get('policy') in {'authentication_profile', 'otp_authentication_profile'}
           and any(step.get('originUri') == '/security/verifySmsCodeForOTP'
                   for step in binding.get('steps', []) or []) for binding in groups):
        decision_helpers += '\nclass BindingOtpRejectedException : IllegalStateException("Incorrect OTP")\n'
    if any(binding.get('policy') in {'authentication_profile', 'otp_authentication_profile', 'loan_application_gate'} for binding in groups):
        decision_helpers += '''
private fun userRequiresKyc(profile: Any?): Boolean =
    requireNotNull(profile) { "User profile is unavailable" }.bindingStringProperty("rewrite") != "N"

private fun cachedUserRequiresKyc(session: BindingSource): Boolean {
    check(!session.string("token").isNullOrBlank()) { "Authentication is required" }
    return userRequiresKyc(AppBindingFlowStore.value("userFullInfoResponse"))
}
'''
    if any(binding.get('policy') == 'app_version_check' for binding in groups):
        decision_helpers += '''
private fun numericVersion(value: String): List<java.math.BigInteger> =
    value.split('.').map { part ->
        require(part.isNotEmpty() && part.all { it in '0'..'9' }) { "Invalid app version format" }
        part.toBigInteger()
    }

private fun newerAppVersion(installed: String?, available: String?): String? {
    val remoteName = available?.trim()?.takeIf { it.isNotEmpty() } ?: return null
    val local = numericVersion(requireNotNull(installed).trim())
    val remote = numericVersion(remoteName)
    for (index in 0 until maxOf(local.size, remote.size)) {
        val comparison = (remote.getOrNull(index) ?: java.math.BigInteger.ZERO)
            .compareTo(local.getOrNull(index) ?: java.math.BigInteger.ZERO)
        if (comparison != 0) return if (comparison > 0) remoteName else null
    }
    return null
}
'''
    return f"""package {app_package_name}.integration.api

{import_text}

private val GENERATED_LOCAL_CONFIG: Map<String, Any?> = {config_expr}

private const val BINDING_APP_PACKAGE_NAME = "{escape_kotlin_string(str(screens_manifest.get('applicationId') or app_package_name))}"

private fun currentTimestampSeconds(): Long = System.currentTimeMillis() / 1000L

private fun buildAnonymousToken(seed: String?, timestampSeconds: Long, packageName: String): String? {{
    if (seed.isNullOrBlank()) return null
    val raw = packageName + seed + timestampSeconds.toString()
    val digest = MessageDigest.getInstance("SHA-1").digest(raw.toByteArray(Charsets.UTF_8))
    return Base64.encodeToString(digest, Base64.NO_WRAP)
}}

/**
 * 根据 `app_api_bindings.json` 生成的确定性 API 流程编排器。
 *
 * 方法作用：负责执行绑定建议中声明的 API 调用步骤、错误补偿步骤和步骤成功回调；页面层、ViewModel、Presenter 或 Reducer 不需要直接拼装请求参数。
 * 构造参数说明：
 * @param apiClient API SDK 的客户端实例，用于创建并执行具体接口类。
 * @param sources 参数来源集合，用于从页面状态、路由参数、登录态、本地配置、设备信息、缓存和计算值中读取请求参数。
 */
class AppApiBindingCoordinator(
    private val apiClient: SdkApiClient,
    private val sources: BindingValueSources,
    private val bindingContext: android.content.Context? = null
) {{
{unsupported_comments}

{methods_text}
}}

/**
 * API 绑定流程执行结果。
 *
 * 方法作用：统一承载主响应、主流程每一步响应，以及错误处理流程每一步响应，供页面层决定状态更新、toast 或导航。
 * @param primaryResponse 当前绑定流程的主响应，通常是最后一个主流程 API 的响应。
 * @param stepResponses 主流程步骤响应，key 为步骤 ID。
 * @param onErrorStepResponses 错误处理步骤响应，key 为步骤 ID。
 */
data class BindingApiFlowResult(
    val primaryResponse: Any?,
    val stepResponses: Map<String, Any?>,
    val onErrorStepResponses: Map<String, Any?>,
    val requiresKyc: Boolean? = null,
    val appUpdateVersion: String? = null,
    val appUpdateRequired: Boolean = false
)

{decision_helpers}

/**
 * 从绑定流程主响应或步骤响应中读取 Boolean 字段。
 *
 * 方法作用：页面层无需依赖具体 API Response 类型，通过字段名读取 `registerFlag`、`flag` 等结果值。
 * @param fieldName 响应字段名。
 * @return 字段可转换为 Boolean 时返回对应值，否则返回 null。
 */
fun BindingApiFlowResult.booleanValue(fieldName: String): Boolean? {{
    return bindingResultValues().firstNotNullOfOrNull {{ it.bindingBooleanValue(fieldName) }}
}}

/**
 * 从指定步骤响应中读取 Boolean 字段。
 *
 * 方法作用：用于多接口串联时明确读取某一步结果，避免最后一步响应覆盖前置步骤字段。
 * @param stepId 步骤 ID，例如 step1、step2。
 * @param fieldName 响应字段名。
 * @return 字段可转换为 Boolean 时返回对应值，否则返回 null。
 */
fun BindingApiFlowResult.stepBooleanValue(stepId: String, fieldName: String): Boolean? {{
    return stepResponses[stepId].bindingBooleanValue(fieldName)
}}

/**
 * 从绑定流程主响应或步骤响应中读取 String 字段。
 *
 * 方法作用：页面层无需依赖具体 API Response 类型，通过字段名读取 token、userId、customerId 等结果值。
 * @param fieldName 响应字段名。
 * @return 字段存在时返回字符串值，否则返回 null。
 */
fun BindingApiFlowResult.stringValue(fieldName: String): String? {{
    return bindingResultValues().firstNotNullOfOrNull {{ it.bindingPropertyValue(fieldName)?.toString() }}
}}

/**
 * 从指定步骤响应中读取 String 字段。
 *
 * 方法作用：用于多接口串联时明确读取某一步响应字段。
 * @param stepId 步骤 ID，例如 step1、step2。
 * @param fieldName 响应字段名。
 * @return 字段存在时返回字符串值，否则返回 null。
 */
fun BindingApiFlowResult.stepStringValue(stepId: String, fieldName: String): String? {{
    return stepResponses[stepId].bindingPropertyValue(fieldName)?.toString()
}}

fun BindingApiFlowResult.primaryFieldValue(fieldName: String): Any? =
    primaryResponse.bindingPropertyValue(fieldName)

fun bindingMaskPhone(mobile: String?, visiblePrefixDigits: Int, groups: List<Int>,
                     dialCode: String, localTrunkPrefix: String): String? {{
    val raw = mobile?.trim()?.takeIf {{ it.isNotEmpty() }} ?: return null
    val digits = raw.filter {{ it in '0'..'9' }}
    if (digits.isEmpty()) return null
    val local = when {{
        dialCode.isNotEmpty() && raw.startsWith("+") && digits.startsWith(dialCode) ->
            localTrunkPrefix + digits.removePrefix(dialCode).removePrefix(localTrunkPrefix)
        dialCode.isNotEmpty() && digits.startsWith("00" + dialCode) ->
            localTrunkPrefix + digits.removePrefix("00" + dialCode).removePrefix(localTrunkPrefix)
        else -> digits
    }}
    val prefix = local.take(minOf(visiblePrefixDigits, (local.length - 1).coerceAtLeast(0)))
    return (listOf(prefix) + groups.map {{ "•".repeat(it) }}).filter {{ it.isNotEmpty() }}.joinToString(" ")
}}

fun BindingApiFlowResult.primaryStringValue(fieldName: String): String? {{
    return primaryResponse.bindingStringProperty(fieldName)
}}

private fun BindingApiFlowResult.bindingResultValues(): List<Any?> {{
    return listOf(primaryResponse) + stepResponses.values.toList().asReversed() + onErrorStepResponses.values.toList().asReversed()
}}

private fun Any?.bindingBooleanValue(fieldName: String): Boolean? {{
    return when (val value = bindingPropertyValue(fieldName)) {{
        is Boolean -> value
        is String -> value.equals("true", ignoreCase = true) || value == "1"
        is Number -> value.toInt() != 0
        else -> null
    }}
}}

private fun Any?.bindingStringProperty(fieldName: String): String? {{
    return bindingPropertyValue(fieldName)?.toString()
}}

/** Caller-owned response adapter; return null for a missing field. Maps also work. */
interface BindingPropertySource {{
    fun bindingPropertyValue(fieldName: String): Any?
}}

/** Explicit contract for caller-owned business exceptions. */
interface BindingBusinessError {{
    val bindingCode: String?
    val bindingMsg: String?
}}

internal class BindingRejectedResponse(
    override val bindingCode: String?,
    override val bindingMsg: String?
) : IllegalStateException(bindingMsg), BindingBusinessError

private fun Any?.bindingPropertyValue(fieldName: String): Any? {{
    val target = this ?: return null
    if (target is Map<*, *>) return target[fieldName]
    if (target is BindingPropertySource) return target.bindingPropertyValue(fieldName)
    // All SDK fields are statically referenced, so shrinking can rename getters.
    when (target) {{
{response_property_cases_text}
        is String, is Number, is Boolean, is ByteArray, is Collection<*> -> return null
        else -> throw IllegalArgumentException("Unsupported binding response: implement BindingPropertySource or supply a Map")
    }}
}}

/**
 * 读取绑定流程异常中的业务错误码。
 *
 * 方法作用：页面层可判断登录是否返回 `10002` 或 `10003`，从而展示/刷新图形验证码。
 * @return 业务错误码；异常不包含 code 时返回 null。
 */
fun Throwable.bindingErrorCode(): String? {{
    if (this is BindingBusinessError) return bindingCode
    return {sdk_error_code}
}}

/**
 * 读取绑定流程异常的用户可展示文案。
 *
 * 方法作用：统一从异常 message 或业务 msg 字段中获取 toast 文案。
 * @return 可展示错误文案。
 */
fun Throwable.bindingMessage(): String {{
    return bindingResponseMessage() ?: message ?: "Request failed"
}}

fun Throwable.bindingResponseMessage(): String? =
    if (bindingErrorCode().isNullOrBlank()) null
    else if (this is BindingBusinessError) bindingMsg else {sdk_error_message}

/**
 * API 绑定流程的参数来源集合。
 *
 * 方法作用：把不同生命周期和不同层级的值统一抽象为 `BindingSource`，便于 coordinator 按绑定说明读取请求参数。
 * @param state 页面状态来源，例如输入框内容和开关状态。
 * @param route 路由参数来源，例如上一页传入的手机号或验证码。
 * @param flow 跨页面流程缓存来源，例如前置接口返回后保存的临时值。
 * @param session 登录态来源，例如 token、用户信息。
 * @param localConfig 本地配置来源，例如国家区号、包名、渠道号。
 * @param device 设备信息来源，例如 deviceId、AndroidId。
 * @param paging 分页信息来源，例如页码和 cursor。
 * @param cache 本地缓存来源，例如已缓存接口响应或 seed。
 * @param response 前置响应来源，用于多接口串联时读取上一步响应字段。
 * @param computed 计算值来源，例如时间戳、签名、匿名 token。
 * @param form 动态表单来源，适用于字段不固定的页面。
 * @param manual 手动补充值来源，默认无值。
 * @param integrationPoints 外部模块插入点集合，例如设备信息采集模块。
 * @param callbacks 流程回调集合，默认空实现。
 * @param errorPolicy 错误处理策略，默认不执行错误补偿步骤。
 */
class BindingValueSources(
    val state: BindingSource,
    val route: BindingSource,
    val flow: BindingSource,
    val session: BindingSource,
    localConfig: BindingSource,
    val device: BindingSource,
    val paging: BindingSource,
    val cache: BindingSource,
    val response: BindingSource,
    val computed: BindingSource,
    val form: BindingSource,
    val manual: BindingSource = EmptyBindingSource,
    val integrationPoints: BindingIntegrationPoints = EmptyBindingIntegrationPoints,
    val callbacks: BindingCallbacks = EmptyBindingCallbacks,
    val errorPolicy: BindingErrorPolicy = NoopBindingErrorPolicy
) {{
    val localConfig: BindingSource = object : BindingSource {{
        override fun value(key: String): Any? = localConfig.value(key) ?: GENERATED_LOCAL_CONFIG[key]
    }}
}}

/**
 * 外部模块插入点集合。
 *
 * 方法作用：为 API 绑定流程预留非 API SDK 模块的接入点，例如设备信息采集、风控采集或文件预处理。
 */
interface BindingIntegrationPoints {{
    /**
     * 构造 submitInfo 请求体。
     *
     * 方法作用：由后续设备信息采集模块实现，返回 key 已经混淆的 Map 请求体。
     * @param bindingId 当前绑定动作 ID。
     * @param sources 当前绑定流程可用的参数来源，包括登录态、路由参数、本地配置和设备基础信息。
     * @return 可直接传给 submitInfo API 的混淆 Map 请求体。
     */
    suspend fun collectSubmitInfoPayload(bindingId: String, sources: BindingValueSources): Map<String, Any?>
}}

/** 默认外部模块插入点：未接入设备信息采集模块时直接失败，避免提交空数据或假数据。 */
object EmptyBindingIntegrationPoints : BindingIntegrationPoints {{
    override suspend fun collectSubmitInfoPayload(bindingId: String, sources: BindingValueSources): Map<String, Any?> {{
        throw NotImplementedError("SubmitInfo collection integration point is not implemented")
    }}
}}

/**
 * API 绑定流程回调接口。
 *
 * 方法作用：允许宿主在每个步骤成功后缓存响应、更新状态或触发埋点。
 */
interface BindingCallbacks {{
    /**
     * 单个 API 步骤执行成功后的回调。
     * @param bindingId 当前绑定动作 ID。
     * @param stepId 当前流程内的步骤 ID，例如 step1、step2 或 onErrorStep1。
     * @param response 当前步骤响应对象。
     * 返回值：无。
     */
    suspend fun onStepSuccess(bindingId: String, stepId: String, response: Any?)
}}

/** 默认空回调实现。 */
object EmptyBindingCallbacks : BindingCallbacks {{
    override suspend fun onStepSuccess(bindingId: String, stepId: String, response: Any?) = Unit
}}

/**
 * API 绑定错误处理策略。
 *
 * 方法作用：决定主流程执行后是否需要继续执行 onErrorSteps，例如登录返回需要图形验证码时刷新验证码。
 */
interface BindingErrorPolicy {{
    /**
     * 判断是否执行指定错误处理步骤。
     * @param bindingId 当前绑定动作 ID。
     * @param stepId 错误处理步骤 ID，例如 onErrorStep1。
     * @param primaryResponse 主流程响应对象。
     * @return `true` 表示执行该错误处理步骤，`false` 表示跳过。
     */
    fun shouldRunOnErrorStep(bindingId: String, stepId: String, primaryResponse: Any?): Boolean
}}

/** 默认错误策略：不执行任何错误处理步骤。 */
object NoopBindingErrorPolicy : BindingErrorPolicy {{
    override fun shouldRunOnErrorStep(bindingId: String, stepId: String, primaryResponse: Any?): Boolean = false
}}

/**
 * 单一参数来源抽象。
 *
 * 方法作用：按 key 读取原始值，并提供常用类型转换，供请求参数映射使用。
 */
interface BindingSource {{
    /**
     * 读取指定 key 的原始值。
     * @param key 参数名称。
     * @return 返回原始值；不存在时返回 null。
     */
    fun value(key: String): Any?
    /** @return 将指定 key 的值转换为字符串。 */
    fun string(key: String): String? = value(key)?.toString()
    /** @return 将指定 key 的值转换为 Long。 */
    fun long(key: String): Long? = when (val value = value(key)) {{
        is Number -> value.toLong()
        is String -> value.toLongOrNull()
        else -> null
    }}
    /** @return 将指定 key 的值转换为 Int。 */
    fun int(key: String): Int? = when (val value = value(key)) {{
        is Number -> value.toInt()
        is String -> value.toIntOrNull()
        else -> null
    }}
    /** @return 将指定 key 的值转换为 Double。 */
    fun double(key: String): Double? = when (val value = value(key)) {{
        is Number -> value.toDouble()
        is String -> value.toDoubleOrNull()
        else -> null
    }}
    /** @return 将指定 key 的值转换为 Boolean。 */
    fun boolean(key: String): Boolean? = when (val value = value(key)) {{
        is Boolean -> value
        is String -> value.equals("true", ignoreCase = true)
        else -> null
    }}
}}

/** 空参数来源实现，所有 key 均返回 null。 */
object EmptyBindingSource : BindingSource {{
    override fun value(key: String): Any? = null
}}
"""


def screen_name_to_function_name(name: str) -> str:
    """screen_name -> XxxScreen。"""
    return upper_camel(name) + "Screen"


def find_matching_brace(text: str, open_index: int) -> int:
    """查找 Kotlin 代码块中与 open_index 对应的右大括号。"""
    return find_matching_delimiter(text, open_index, "{", "}")


def find_matching_delimiter(text: str, open_index: int, open_char: str, close_char: str) -> int:
    """查找 Kotlin 代码中与 open_index 对应的闭合符号，忽略字符串内容。"""
    if open_index < 0 or open_index >= len(text) or text[open_index] != open_char:
        return -1
    depth = 0
    in_string = False
    escaped = False
    for index in range(open_index, len(text)):
        char = text[index]
        if in_string:
            if escaped:
                escaped = False
            elif char == "\\":
                escaped = True
            elif char == '"':
                in_string = False
            continue
        if char == '"':
            in_string = True
            continue
        if char == open_char:
            depth += 1
        elif char == close_char:
            depth -= 1
            if depth == 0:
                return index
    return -1


def is_identifier_boundary(text: str, start: int, name: str) -> bool:
    """判断 name 不是更长标识符的一部分，例如避免 Button 命中 AppBackButton。"""
    before = text[start - 1] if start > 0 else ""
    after_index = start + len(name)
    after = text[after_index] if after_index < len(text) else ""
    return not ((before.isalnum() or before == "_") or (after.isalnum() or after == "_"))


def iter_kotlin_call_blocks(code: str, call_name: str):
    """枚举指定 Compose 调用的精确文本范围，包含参数和可选 trailing lambda。"""
    search_from = 0
    while True:
        call_index = code.find(call_name, search_from)
        if call_index < 0:
            return
        if not is_identifier_boundary(code, call_index, call_name):
            search_from = call_index + len(call_name)
            continue
        cursor = call_index + len(call_name)
        while cursor < len(code) and code[cursor].isspace():
            cursor += 1
        call_end = -1
        if cursor < len(code) and code[cursor] == "(":
            paren_close = find_matching_delimiter(code, cursor, "(", ")")
            if paren_close < 0:
                search_from = call_index + len(call_name)
                continue
            call_end = paren_close + 1
            cursor = call_end
            while cursor < len(code) and code[cursor].isspace():
                cursor += 1
            if cursor < len(code) and code[cursor] == "{":
                brace_close = find_matching_brace(code, cursor)
                if brace_close >= 0:
                    call_end = brace_close + 1
        elif cursor < len(code) and code[cursor] == "{":
            brace_close = find_matching_brace(code, cursor)
            if brace_close < 0:
                search_from = call_index + len(call_name)
                continue
            call_end = brace_close + 1
        if call_end > call_index:
            yield call_index, call_end
            search_from = call_end
        else:
            search_from = call_index + len(call_name)


def replace_onclick_in_range(code: str, start: int, end: int, replacement_body: str) -> Tuple[str, bool]:
    """只替换指定组件调用范围内的 onClick lambda。"""
    onclick_index = code.find("onClick", start, end)
    if onclick_index < 0:
        return code, False
    lambda_open = code.find("{", onclick_index, end)
    if lambda_open < 0:
        return code, False
    lambda_close = find_matching_brace(code, lambda_open)
    if lambda_close < 0 or lambda_close > end:
        return code, False
    return code[:lambda_open + 1] + " " + replacement_body.strip() + " " + code[lambda_close:], True


def replace_positional_lambda_after_label_in_range(
        code: str,
        start: int,
        end: int,
        label: str,
        replacement_body: str,
) -> Tuple[str, bool]:
    """替换形如 PrimaryButton("Next step", { ... }) 的位置参数点击 lambda。"""
    label_index = code.find(f'"{label}"', start, end)
    if label_index < 0:
        return code, False
    lambda_open = code.find("{", label_index, end)
    if lambda_open < 0:
        return code, False
    lambda_close = find_matching_brace(code, lambda_open)
    if lambda_close < 0 or lambda_close > end:
        return code, False
    return code[:lambda_open + 1] + " " + replacement_body.strip() + " " + code[lambda_close:], True


def binding_text_for_policy(binding: Dict[str, Any]) -> str:
    """拼接绑定文本，用于识别权限、插入点等前置策略。"""
    parts = [
        str(binding.get("id") or ""),
        str(binding.get("action") or ""),
        str(binding.get("intent") or ""),
        json.dumps(binding.get("success") or {}, ensure_ascii=False),
    ]
    for mapping in binding_request_mappings(binding):
        if isinstance(mapping, dict):
            parts.append(str(mapping.get("source") or ""))
            parts.append(json.dumps(mapping.get("integrationPoint") or {}, ensure_ascii=False))
            parts.append(json.dumps(mapping.get("sourceInfo") or {}, ensure_ascii=False))
    return "\n".join(parts)


def binding_requires_read_sms_permission(binding: Dict[str, Any]) -> bool:
    """Explicit collection options override legacy prose permission hints."""
    risk = binding.get("riskControl")
    if isinstance(risk, dict):
        return "android.permission.READ_SMS" in risk.get("permissions", [])
    text = binding_text_for_policy(binding)
    return "READ_SMS" in text or "android.permission.READ_SMS" in text


def ensure_android_manifest_permission(project_dir: Path, permission_name: str) -> bool:
    """确保 AndroidManifest.xml 声明指定 uses-permission。"""
    manifest_path = project_dir / "app/src/main/AndroidManifest.xml"
    if not manifest_path.exists():
        return False
    content = manifest_path.read_text(encoding="utf-8")
    if permission_name in content:
        return False
    permission_line = f'    <uses-permission android:name="{permission_name}" />\n'
    manifest_start = content.find("<manifest")
    manifest_close = content.find(">", manifest_start)
    if manifest_close < 0:
        return False
    insert_at = content.find("\n", manifest_close)
    if insert_at < 0:
        insert_at = manifest_close + 1
        updated = content[:insert_at] + "\n" + permission_line + content[insert_at:]
    else:
        updated = content[:insert_at + 1] + permission_line + content[insert_at + 1:]
    manifest_path.write_text(updated, encoding="utf-8")
    return True


def android_string_resource_escape(value: str) -> str:
    """转义 Android string resource 文本。"""
    return (
        html.escape(value, quote=False)
        .replace("\\", "\\\\")
        .replace("'", "\\'")
        .replace('"', '\\"')
    )


def ensure_android_string_resource(project_dir: Path, key: str, value: str) -> bool:
    """确保 strings_gen.xml 存在指定文案，避免集成代码硬编码 UI/Toast 文本。"""
    values_path = project_dir / ANDROID_BINDING_STRINGS_FILE
    values_path.parent.mkdir(parents=True, exist_ok=True)
    escaped_value = android_string_resource_escape(value)
    string_line = f'    <string name="{key}">{escaped_value}</string>'
    if not values_path.exists():
        values_path.write_text(
            '<?xml version="1.0" encoding="utf-8"?>\n<resources>\n'
            f'{string_line}\n</resources>\n',
            encoding="utf-8",
        )
        return True
    content = values_path.read_text(encoding="utf-8")
    if re.search(rf'<string\s+name="{re.escape(key)}"(?:\s+[^>]*)?>', content):
        return False
    close_index = content.rfind("</resources>")
    if close_index < 0:
        updated = content.rstrip() + "\n<resources>\n" + string_line + "\n</resources>\n"
    else:
        prefix = content[:close_index].rstrip()
        suffix = content[close_index:]
        updated = prefix + "\n" + string_line + "\n" + suffix
    values_path.write_text(updated, encoding="utf-8")
    return True


def permission_launcher_name(slot_call: str, permission_name: str) -> str:
    """生成权限 launcher 变量名。"""
    suffix = "ReadSms" if permission_name.endswith("READ_SMS") else upper_camel(permission_name.split(".")[-1].lower())
    return safe_identifier(f"{slot_call}{suffix}PermissionLauncher", KOTLIN_RESERVED)


def permission_guarded_slot_call(slot_call: str, permission_name: str) -> str:
    """Request directly; only the launcher callback may authorize the slot."""
    launcher = permission_launcher_name(slot_call, permission_name)
    manifest_permission = "Manifest.permission.READ_SMS" if permission_name.endswith("READ_SMS") else f'"{permission_name}"'
    return f"{launcher}.launch({manifest_permission})"


def ensure_compose_permission_launcher(code: str, function_name: str, slot_declaration: str,
                                       slot_call: str, permission_name: str) -> Tuple[str, bool]:
    """在 Compose Screen 中插入运行时权限申请 launcher。"""
    launcher = permission_launcher_name(slot_call, permission_name)
    toast_statement = f"Toast.makeText(bindingContext, R.string.{SMS_PERMISSION_REQUIRED_STRING_KEY}, Toast.LENGTH_SHORT).show()"
    code = code.replace(
        f'Toast.makeText(bindingContext, "{SMS_PERMISSION_REQUIRED_TEXT}", Toast.LENGTH_SHORT).show()',
        toast_statement,
    )
    code = code.replace(
        f"Toast.makeText(bindingContext, bindingContext.getString(R.string.{SMS_PERMISSION_REQUIRED_STRING_KEY}), Toast.LENGTH_SHORT).show()",
        toast_statement,
    )
    if launcher in code:
        return code, False
    manifest_permission = "Manifest.permission.READ_SMS" if permission_name.endswith("READ_SMS") else f'"{permission_name}"'
    snippet = f'''    val bindingContext = LocalContext.current
    val {launcher} = rememberLauncherForActivityResult(
        ActivityResultContracts.RequestPermission()
    ) {{ granted ->
        if (granted) {{
            apiBindings.{slot_call}()
        }} else {{
            {toast_statement}
        }}
    }}'''
    updated, changed = insert_after_text(code, slot_declaration, snippet)
    if not changed:
        updated, changed = insert_after_function_open(code, function_name, snippet)
    return updated, changed


def insert_after_function_open(code: str, function_name: str, snippet: str) -> Tuple[str, bool]:
    """在顶层 Screen 函数开头插入 snippet。"""
    if snippet.strip() in code:
        return code, False
    marker = f"fun {function_name}("
    start = code.find(marker)
    if start < 0:
        return code, False
    params_open = code.index("(", start)
    params_close = find_matching_delimiter(code, params_open, "(", ")")
    if params_close < 0:
        return code, False
    open_index = code.find("{", params_close + 1)
    if open_index < 0:
        return code, False
    return code[:open_index + 1] + "\n" + snippet.rstrip() + "\n" + code[open_index + 1:], True


def insert_after_text(code: str, anchor: str, snippet: str) -> Tuple[str, bool]:
    """在指定文本行之后插入 snippet，保持幂等。"""
    if snippet.strip() in code:
        return code, False
    anchor_index = code.find(anchor)
    if anchor_index < 0:
        return code, False
    if "\n" in anchor:
        line_end = anchor_index + len(anchor)
    else:
        line_end = code.find("\n", anchor_index)
        if line_end < 0:
            line_end = anchor_index + len(anchor)
    return code[:line_end + 1] + snippet.rstrip() + "\n" + code[line_end + 1:], True


def insert_after_view_model_or_function_open(code: str, function_name: str, snippet: str) -> Tuple[str, bool]:
    """优先在 ViewModel 或本地 remember state 声明后插入，否则插入到 Screen 函数开头。"""
    if snippet.strip() in code:
        return code, False
    marker = f"fun {function_name}("
    start = code.find(marker)
    if start < 0:
        return code, False
    params_open = code.index("(", start)
    params_close = find_matching_delimiter(code, params_open, "(", ")")
    if params_close < 0:
        return code, False
    open_index = code.find("{", params_close + 1)
    if open_index < 0:
        return code, False
    next_function = code.find("\nfun ", open_index + 1)
    search_end = next_function if next_function >= 0 else min(len(code), open_index + 1600)
    view_model_match = re.search(r"^[ \t]*val[ \t]+[A-Za-z_][A-Za-z0-9_]*\b[^\n]*ViewModel[^\n]*=[^\n]*viewModel\([^\n]*$", code[open_index + 1:search_end], flags=re.MULTILINE)
    if view_model_match:
        line_start = open_index + 1 + view_model_match.start()
        line_end = code.find("\n", line_start)
        if line_end < 0:
            line_end = line_start + len(view_model_match.group(0))
        vm_call = code.find("viewModel", line_start, line_end)
        paren_open = code.find("(", vm_call, line_end) if vm_call >= 0 else -1
        paren_close = find_matching_delimiter(code, paren_open, "(", ")") if paren_open >= 0 else -1
        semicolon = code.find(";", paren_close, line_end) if paren_close >= 0 else -1
        if semicolon >= 0:
            return code[:semicolon + 1] + "\n" + snippet.rstrip() + "\n" + code[semicolon + 1:], True
        return code[:line_end + 1] + snippet.rstrip() + "\n" + code[line_end + 1:], True
    body_start = open_index + 1
    body_end = next_function if next_function >= 0 else min(len(code), open_index + 2600)
    body_prefix = code[body_start:body_end]
    countdown_effect = body_prefix.find("LaunchedEffect(resendCountdown)")
    if countdown_effect >= 0:
        effect_start = body_start + countdown_effect
        effect_end = next(
            (end for start, end in iter_kotlin_call_blocks(code[effect_start:body_end], "LaunchedEffect") if start == 0),
            -1,
        )
        if effect_end > 0:
            insert_at = effect_start + effect_end
            if insert_at < len(code) and code[insert_at] == "\n":
                insert_at += 1
            return code[:insert_at] + snippet.rstrip() + "\n" + code[insert_at:], True
    local_state_matches = list(re.finditer(
        r"^[ \t]*(?:var|val)[ \t]+[A-Za-z_][A-Za-z0-9_]*[ \t]+by[ \t]+remember[ \t]*\{[^\n]*\}[ \t]*$",
        body_prefix,
        flags=re.MULTILINE,
    ))
    if local_state_matches:
        last_match = local_state_matches[-1]
        line_end = body_start + last_match.end()
        if line_end < len(code) and code[line_end] == "\n":
            line_end += 1
        return code[:line_end] + snippet.rstrip() + "\n" + code[line_end:], True
    return insert_after_function_open(code, function_name, snippet)


def move_api_binding_effects_after_slot_declaration(code: str) -> Tuple[str, bool]:
    """把引用 apiBindings 的 LaunchedEffect 移到 apiBindings 声明之后，避免先用后声明。"""
    api_index = code.find("val apiBindings = rememberAppApiBindingSlots")
    if api_index < 0:
        return code, False
    moved_blocks: List[str] = []
    changed = False
    for effect_start, effect_end in list(iter_kotlin_call_blocks(code, "LaunchedEffect")):
        api_index = code.find("val apiBindings = rememberAppApiBindingSlots")
        if effect_start >= api_index:
            continue
        block = code[effect_start:effect_end]
        if "apiBindings." not in block:
            continue
        line_start = code.rfind("\n", 0, effect_start) + 1
        if code[line_start:effect_start].strip():
            line_start = effect_start
        line_end = effect_end
        while line_end < len(code) and code[line_end] in " \t\r":
            line_end += 1
        if line_end < len(code) and code[line_end] == "\n":
            line_end += 1
        moved_blocks.append(code[line_start:line_end].strip())
        code = code[:line_start] + code[line_end:]
        changed = True
    if not moved_blocks:
        return code, changed
    api_index = code.find("val apiBindings = rememberAppApiBindingSlots")
    paren_open = code.find("(", api_index)
    paren_close = find_matching_delimiter(code, paren_open, "(", ")")
    if paren_close < 0:
        return code, changed
    insert_at = paren_close + 1
    insertion = "\n" + "\n".join("    " + block for block in moved_blocks) + "\n"
    return code[:insert_at] + insertion + code[insert_at:], True


def screen_view_model_variable(code: str, function_name: str) -> Optional[str]:
    """识别 Screen 函数中的 ViewModel 局部变量名，例如 viewModel 或 vm。"""
    marker = f"fun {function_name}("
    start = code.find(marker)
    if start < 0:
        return None
    params_open = code.find("(", start)
    params_close = find_matching_delimiter(code, params_open, "(", ")")
    if params_close > params_open:
        params = code[params_open + 1:params_close]
        param_match = re.search(
            r"\b([A-Za-z_][A-Za-z0-9_]*)\s*:\s*(?:[\w]+\.)*[A-Za-z_][A-Za-z0-9_]*ViewModel\b",
            params,
        )
        if param_match:
            return param_match.group(1)
    open_index = code.find("{", start)
    if open_index < 0:
        return None
    next_function = code.find("\nfun ", open_index + 1)
    search_end = next_function if next_function >= 0 else min(len(code), open_index + 1800)
    match = re.search(
        r"^[ \t]*val[ \t]+([A-Za-z_][A-Za-z0-9_]*)\b[^\n]*ViewModel[^\n]*=[^\n]*viewModel\([^\n]*$",
        code[open_index + 1:search_end],
        flags=re.MULTILINE,
    )
    return match.group(1) if match else None


def screen_view_model_class_name(code: str, function_name: str) -> Optional[str]:
    """识别 Screen 函数内使用的 ViewModel 类型名。"""
    marker = f"fun {function_name}("
    start = code.find(marker)
    if start < 0:
        return None
    params_open = code.find("(", start)
    params_close = find_matching_delimiter(code, params_open, "(", ")")
    if params_close > params_open:
        params = code[params_open + 1:params_close]
        param_match = re.search(
            r"\b[A-Za-z_][A-Za-z0-9_]*\s*:\s*([A-Za-z_][A-Za-z0-9_]*ViewModel)\b",
            params,
        )
        if param_match:
            return param_match.group(1)
    open_index = code.find("{", start)
    if open_index < 0:
        return None
    next_function = code.find("\nfun ", open_index + 1)
    search_end = next_function if next_function >= 0 else min(len(code), open_index + 1800)
    match = re.search(
        r"^[ \t]*val[ \t]+[A-Za-z_][A-Za-z0-9_]*\s*:\s*([A-Za-z_][A-Za-z0-9_]*ViewModel)\b[^\n]*=[^\n]*viewModel\([^\n]*$",
        code[open_index + 1:search_end],
        flags=re.MULTILINE,
    )
    return match.group(1) if match else None


def ensure_default_view_model_for_binding_screen(path: Path, code: str, function_name: str,
                                                 screen_bindings: List[Dict[str, Any]], screen: str) -> Tuple[str, Optional[str], bool]:
    """当 Screen 没有 ViewModel 但绑定需要状态时，复用同目录已有的轻量 ViewModel。"""
    existing = screen_view_model_variable(code, function_name)
    if existing:
        return code, existing, False
    keys = screen_binding_source_keys(screen_bindings, screen)
    state_keys = set(keys.get("state", []))
    if not state_keys.intersection({"otpCode", "otp", "password", "captcha", "confirmPassword"}):
        return code, None, False
    vm_class = "OtpViewModel" if state_keys.intersection({"otpCode", "otp"}) and path.with_name("OtpViewModel.kt").exists() else None
    if not vm_class:
        return code, None, False
    updated = add_kotlin_import(code, "import androidx.lifecycle.viewmodel.compose.viewModel")
    updated, changed = insert_after_function_open(updated, function_name, f"    val vm: {vm_class} = viewModel()")
    return updated, "vm" if changed else None, changed


def kotlin_model_value_expr(code: str, model_var: str, key: str) -> str:
    """生成安全读取 ViewModel 状态字段的表达式，适配 mutableStateOf/StateFlow/uiState。"""
    aliases = {
        "otpCode": ["otpCode", "otp"],
        "mobile": ["mobile"],
        "password": ["password"],
        "confirmPassword": ["confirmPassword"],
        "captcha": ["captcha"],
    }.get(key, [key])
    if key == "resendCountdown" and re.search(rf"\b{re.escape(model_var)}\.seconds\b", code):
        return f"{model_var}.seconds"
    if key == "countdownSeconds" and re.search(rf"\b{re.escape(model_var)}\.seconds\b", code):
        return f"{model_var}.seconds"
    for candidate in aliases:
        if re.search(rf"\b{re.escape(model_var)}\.{re.escape(candidate)}\.value\b", code):
            return f"{model_var}.{candidate}.value"
        if re.search(rf"\bval\s+[A-Za-z_][A-Za-z0-9_]*\s+by\s+{re.escape(model_var)}\.{re.escape(candidate)}\.collectAsState\s*\(", code):
            return f"{model_var}.{candidate}.value"
        if re.search(rf"\b{re.escape(model_var)}\.{re.escape(candidate)}\b", code):
            return f"{model_var}.{candidate}"
    if re.search(rf"\b{re.escape(model_var)}\.uiState\b", code) or re.search(r"\bval\s+state\s*=\s*" + re.escape(model_var) + r"\.uiState\b", code):
        return f"{model_var}.uiState.{key}"
    return f"{model_var}.{key}"


def kotlin_binding_value_expr(code: str, model_var: Optional[str], key: str) -> str:
    """生成页面绑定取值表达式，优先 ViewModel，否则本地 remember state。"""
    if model_var:
        return kotlin_model_value_expr(code, model_var, key)
    local_expr = kotlin_local_state_value_expr(code, key)
    if local_expr:
        return local_expr
    return f'AppBindingFlowStore.string("{escape_kotlin_string(key)}")'


def screen_binding_source_keys(bindings: List[Dict[str, Any]], screen: str) -> Dict[str, List[str]]:
    """收集指定页面绑定中用到的 state/route/form 参数 key。"""
    result = {"state": [], "route": [], "form": []}
    for binding in bindings:
        if str(binding.get("screen") or "") != screen:
            continue
        for _, step in binding_step_items(binding):
            mappings = step.get("requestMapping") if isinstance(step.get("requestMapping"), list) else []
            for mapping in mappings:
                if not isinstance(mapping, dict):
                    continue
                source = preferred_source_expr(str(mapping.get("source") or ""))
                prefix = source_prefix(source)
                key = source_key(source)
                if prefix in result and key and key not in result[prefix]:
                    result[prefix].append(key)
    return result


def screen_route_keys(bindings: List[Dict[str, Any]], screen: str) -> List[str]:
    """收集指定页面绑定明确声明的 route.xxx 参数 key。"""
    return screen_binding_source_keys(bindings, screen).get("route", [])


def kotlin_route_param_name(key: str) -> str:
    """将 route 参数名转换为 Kotlin 参数名。"""
    return safe_identifier(key, KOTLIN_RESERVED)


def upper_snake(value: str) -> str:
    """将 screen_name 转为 AppRoutes 常量命名。"""
    parts = re.findall(r"[A-Za-z0-9]+", str(value or ""))
    return "_".join(part.upper() for part in parts)


def route_keys_by_screen(bindings: List[Dict[str, Any]]) -> Dict[str, List[str]]:
    """建立 screen -> route 参数列表，用于 Screen 签名和 NavHost 路由。"""
    result: Dict[str, List[str]] = {}
    for binding in bindings:
        screen = str(binding.get("screen") or "")
        if not screen:
            continue
        for key in screen_route_keys(bindings, screen):
            if key and key not in result.setdefault(screen, []):
                result[screen].append(key)
    return result


def navigation_actions_from_manifest(screens_manifest: Dict[str, Any]) -> List[Dict[str, Any]]:
    """读取 screens_manifest 中显式声明的纯导航动作。"""
    actions = []
    for screen in screens_manifest.get("screens", []) or []:
        if not isinstance(screen, dict):
            continue
        screen_name = str(screen.get("name") or "")
        for action in screen.get("navigationActions", []) or []:
            if isinstance(action, dict) and action.get("targetScreen"):
                copied = dict(action)
                copied.setdefault("screen", screen_name)
                actions.append(copied)
    return actions


def navigation_action_route_bindings(actions: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
    """把纯导航动作转换为 route 参数声明，复用现有 NavHost/AppRoutes 更新逻辑。"""
    bindings = []
    for action in actions:
        screen = str(action.get("screen") or "")
        target_screen = str(action.get("targetScreen") or "")
        mappings = []
        for param in action.get("parameters", []) or []:
            if not isinstance(param, dict):
                continue
            target = str(param.get("target") or "").strip()
            source = str(param.get("source") or "").strip()
            if target:
                mappings.append({"target": target, "source": f"route.{target}"})
            if source_prefix(source) == "route" and source_key(source):
                mappings.append({"target": source_key(source), "source": source})
        if screen and mappings:
            bindings.append({"screen": screen, "steps": [{"requestMapping": mappings}]})
        if target_screen:
            target_mappings = [
                {"target": str(param.get("target") or ""), "source": f"route.{str(param.get('target') or '')}"}
                for param in action.get("parameters", []) or []
                if isinstance(param, dict) and str(param.get("target") or "").strip()
            ]
            if target_mappings:
                bindings.append({"screen": target_screen, "steps": [{"requestMapping": target_mappings}]})
    return bindings


def route_pattern(screen: str, keys: List[str]) -> str:
    """生成 Navigation Compose 可选 query 参数 route pattern。"""
    clean_keys = [key for key in keys if key]
    if not clean_keys:
        return screen
    query = "&".join(f"{key}={{{key}}}" for key in clean_keys)
    return f"{screen}?{query}"


def render_nav_arguments(keys: List[str]) -> str:
    """生成 Navigation Compose navArgument 列表。"""
    items = [
        f'navArgument("{escape_kotlin_string(key)}") {{ type = NavType.StringType; nullable = true; defaultValue = null }}'
        for key in keys
    ]
    return "listOf(" + ", ".join(items) + ")"


def render_screen_call_with_route_args(function_name: str, keys: List[str]) -> str:
    """生成 Screen(navController, key = backStackEntry.arguments?.getString(key)) 调用。"""
    args = ["navController"]
    for key in keys:
        param_name = kotlin_route_param_name(key)
        args.append(f'{param_name} = backStackEntry.arguments?.getString("{escape_kotlin_string(key)}")')
    return f"{function_name}(" + ", ".join(args) + ")"


def find_routes_file(project_dir: Path) -> Optional[Path]:
    """查找项目现有 Routes/AppRoutes 文件。"""
    root = project_dir / "app/src/main/java"
    for name in ["AppRoutes.kt", "Routes.kt"]:
        matches = list(root.rglob(name)) if root.exists() else []
        if matches:
            return matches[0]
    return None


def route_literals_from_nav_host(project_dir: Path) -> Tuple[str, List[str]]:
    """当项目没有 Routes.kt 时，从 AppNavHost 的 composable("route") 中提取路由常量。"""
    root = project_dir / "app/src/main/java"
    if not root.exists():
        return "", []
    nav_hosts = list(root.rglob("AppNavHost.kt")) + list(root.rglob("AppNavGraph.kt"))
    for nav_host in nav_hosts:
        code = nav_host.read_text(encoding="utf-8", errors="ignore")
        package_match = re.search(r"^\s*package\s+([\w.]+)", code, flags=re.MULTILINE)
        package_name = package_match.group(1) if package_match else ""
        routes: List[str] = []
        for match in re.finditer(r'''\bcomposable\(\s*"([A-Za-z0-9_./?={}&-]+)"''', code):
            route = match.group(1).split("?", 1)[0]
            if route and route not in routes:
                routes.append(route)
        start_match = re.search(r'''\bstartDestination\s*=\s*"([A-Za-z0-9_./?={}&-]+)"''', code)
        if start_match:
            route = start_match.group(1).split("?", 1)[0]
            if route and route not in routes:
                routes.insert(0, route)
        if routes:
            return package_name, routes
    return "", []


def ensure_app_routes_bridge(project_dir: Path) -> Optional[Path]:
    """当项目只有 Routes 时生成 AppRoutes 兼容对象，供绑定代码统一引用。"""
    root = project_dir / "app/src/main/java"
    if not root.exists():
        return None
    existing = list(root.rglob("AppRoutes.kt"))
    if existing:
        return existing[0]
    routes_file = find_routes_file(project_dir)
    consts = []
    if routes_file and routes_file.name == "Routes.kt":
        code = routes_file.read_text(encoding="utf-8", errors="ignore")
        package_match = re.search(r"^\s*package\s+([\w.]+)", code, flags=re.MULTILINE)
        package_name = package_match.group(1) if package_match else ""
        for match in re.finditer(r"const\s+val\s+([A-Za-z_][A-Za-z0-9_]*)\s*(?::\s*String)?\s*=\s*\"([^\"]+)\"", code):
            consts.append(f'    const val {match.group(1)}: String = "{escape_kotlin_string(match.group(2))}"')
        app_routes = routes_file.with_name("AppRoutes.kt")
    else:
        app_package, routes = route_literals_from_nav_host(project_dir)
        if not app_package or not routes:
            return None
        package_name = f"{app_package}.navigation"
        for route in routes:
            consts.append(f'    const val {route_constant_name(route, 'kotlin')}: String = "{escape_kotlin_string(route)}"')
        app_routes = root / package_to_path(package_name) / "AppRoutes.kt"
    if not consts:
        return None
    app_routes.parent.mkdir(parents=True, exist_ok=True)
    app_routes.write_text(f'''package {package_name}

object AppRoutes {{
{chr(10).join(consts)}
}}
''', encoding="utf-8")
    return app_routes


def add_app_routes_args(project_dir: Path, routes: Dict[str, List[str]]) -> List[Path]:
    """给 AppRoutes.kt 增加 *_ROUTE pattern 和带参 builder，供后续导航代码使用。"""
    changed = []
    bridge = ensure_app_routes_bridge(project_dir)
    if bridge:
        changed.append(bridge)
    for path in (project_dir / "app/src/main/java").rglob("AppRoutes.kt"):
        code = path.read_text(encoding="utf-8", errors="ignore")
        if "// API binding route helpers" in code:
            continue
        code = add_kotlin_import(code, "import android.net.Uri")
        route_consts = []
        builders = []
        for screen, keys in sorted(routes.items()):
            if not keys:
                continue
            const_name = upper_snake(screen)
            route_consts.append(f'    const val {const_name}_ROUTE = "{escape_kotlin_string(route_pattern(screen, keys))}"')
            params = ", ".join(f"{kotlin_route_param_name(key)}: String? = null" for key in keys)
            param_map = ", ".join(f'"{escape_kotlin_string(key)}" to {kotlin_route_param_name(key)}' for key in keys)
            builders.append(
                f'    fun {safe_identifier(screen, KOTLIN_RESERVED)}({params}): String = '
                f'appendQuery("{escape_kotlin_string(screen)}", mapOf({param_map}))'
            )
        if not route_consts:
            continue
        helper = """

    // API binding route helpers
__ROUTE_CONSTS__

__BUILDERS__

    private fun appendQuery(route: String, params: Map<String, String?>): String {
        val query = params.entries
            .filter { !it.value.isNullOrBlank() }
            .joinToString("&") { (key, value) -> "$key=${Uri.encode(value)}" }
        return if (query.isBlank()) route else "$route?$query"
    }
""".replace("__ROUTE_CONSTS__", "\n".join(route_consts)).replace("__BUILDERS__", "\n".join(builders))
        insert_index = code.rfind("}")
        if insert_index < 0:
            continue
        code = code[:insert_index].rstrip() + helper + code[insert_index:]
        path.write_text(code, encoding="utf-8")
        changed.append(path)
    return changed


def update_nav_file_route_args(path: Path, routes: Dict[str, List[str]]) -> bool:
    """更新一个 NavHost/NavGraph 文件，从 backStackEntry 读取可选 route 参数。"""
    code = path.read_text(encoding="utf-8", errors="ignore")
    original = code
    for screen, keys in sorted(routes.items(), key=lambda item: len(item[0]), reverse=True):
        if not keys:
            continue
        function_name = screen_name_to_function_name(screen)
        const_name = upper_snake(screen)
        camel_const_name = upper_camel(screen)
        args = render_nav_arguments(keys)
        call = render_screen_call_with_route_args(function_name, keys)
        route_literal = route_pattern(screen, keys)
        replacement = f'composable(route = AppRoutes.{const_name}_ROUTE, arguments = {args}) {{ backStackEntry -> {call} }}'
        for route_const in [const_name, camel_const_name]:
            code = re.sub(
                rf'composable\(\s*AppRoutes\.{route_const}\s*\)\s*\{{\s*{function_name}\(navController\)\s*\}}',
                replacement,
                code,
            )
        code = re.sub(
            rf'composable\("{re.escape(screen)}"\)\s*\{{\s*{function_name}\(navController\)\s*\}}',
            f'composable(route = "{escape_kotlin_string(route_literal)}", arguments = {args}) {{ backStackEntry -> {call} }}',
            code,
        )
        # Preserve existing Screen arguments/factories; only rewrite the graph header.
        found = False
        pattern = rf'\bcomposable\(\s*(?:route\s*=\s*)?(?:"{re.escape(screen)}"|(?:AppRoutes|Routes)\.(?:{const_name}|{camel_const_name}))\s*\)'
        def replace_header(match):
            nonlocal found
            found = True
            return f'composable(route = "{escape_kotlin_string(route_literal)}", arguments = {args})'
        code = re.sub(pattern, replace_header, code)
        if not found and not re.search(rf'\bcomposable\([^\n]*[".]{re.escape(screen)}(?:\?|"|\b)', code, re.IGNORECASE):
            # Bindings may introduce a destination absent from the UI navigation edges.
            candidates = list(path.parent.rglob(function_name + ".kt"))
            if not candidates:
                candidates = list(path.parent.parent.rglob(function_name + ".kt"))
            if candidates:
                source = candidates[0].read_text(encoding="utf-8")
                package = re.search(r"^\s*package\s+([\w.]+)", source, re.MULTILINE)
                if package:
                    code = add_kotlin_import(code, f"import {package[1]}.{function_name}")
                screen_call = f"{function_name}(navController, viewModel = viewModel())" if re.search(r"\bviewModel\s*:", source) else f"{function_name}(navController)"
                code = add_kotlin_import(code, "import androidx.lifecycle.viewmodel.compose.viewModel")
                host = re.search(r"\bNavHost\s*\(", code)
                if host:
                    close = find_matching_delimiter(code, code.find("(", host.start()), "(", ")")
                    opening = code.find("{", close)
                    end = find_matching_brace(code, opening)
                    if end >= 0:
                        code = code[:end] + f'\n        composable(route = "{escape_kotlin_string(route_literal)}", arguments = {args}) {{ {screen_call} }}\n    ' + code[end:]
    if code != original:
        code = add_kotlin_import(code, "import androidx.navigation.NavType")
        code = add_kotlin_import(code, "import androidx.navigation.navArgument")
        path.write_text(code, encoding="utf-8")
        return True
    return False


def apply_kotlin_compose_route_args(project_dir: Path, bindings: List[Dict[str, Any]]) -> List[str]:
    """将绑定中的 route 参数同步到 AppRoutes 与 NavHost/NavGraph。"""
    routes = route_keys_by_screen(bindings)
    changed = [str(path) for path in add_app_routes_args(project_dir, routes)]
    roots = [project_dir / "app/src/main/java", project_dir / "app/src/main/kotlin"]
    for root in roots:
        if not root.exists():
            continue
        for path in root.rglob("*.kt"):
            if path.name not in {"AppNavHost.kt", "AppNavGraph.kt"}:
                continue
            if update_nav_file_route_args(path, routes):
                changed.append(str(path))
    return changed


def is_permissions_content_binding(binding: Dict[str, Any]) -> bool:
    return (binding.get("screen") == "permissions" and binding.get("id") == "permissions.onLoad"
            and selected_origin_uri(binding) == "/security/getWebPageContent")


def screen_result_handler_code(screen: str, screen_bindings: List[Dict[str, Any]], model_var: Optional[str], code: str = "") -> Tuple[str, bool, bool]:
    """生成页面级 onResult/onError 分发代码。"""
    model = model_var or "vm"
    mobile_expr = kotlin_binding_value_expr(code, model_var, "mobile")
    otp_expr = kotlin_binding_value_expr(code, model_var, "otpCode")
    ids = {str(binding.get("id") or "") for binding in screen_bindings}
    result_cases: List[str] = []
    needs_value_helpers = False

    def has(binding_id: str) -> bool:
        return binding_id in ids

    if screen == "permissions" and model_var and any(is_permissions_content_binding(item) for item in screen_bindings):
        # This SDK endpoint unwraps data into String, not a response object/map.
        return f'''onResult = {{ bindingId, result ->
        if (bindingId == "permissions.onLoad") {{
            val html = result.primaryResponse as? String
                ?: error("Permission content response must be a String")
            {model}.onPermissionContentLoaded(html)
        }}
    }},
        onError = {{ bindingId, error ->
        if (bindingId == "permissions.onLoad") {{
            {model}.onPermissionContentFailed(error.bindingMessage())
            Toast.makeText(bindingContext, error.bindingMessage(), Toast.LENGTH_SHORT).show()
        }}
    }}''', False, True

    if screen in {"profile", "personal"} and model_var and f"{model}.updateProfileMobile(" in code and has(f"{screen}.onLoad"):
        # Read only the selected full-info response: nullable mobile must not
        # fall through to a prior step or a screenshot/session placeholder.
        return f'''onResult = {{ bindingId, result ->
        if (bindingId == "{screen}.onLoad") {{
            {model}.updateProfileMobile(result.primaryStringValue("mobile"))
        }}
    }},
        onError = {{ bindingId, error ->
        if (bindingId == "{screen}.onLoad") {{
            val cachedProfile = AppBindingFlowStore.value("userFullInfoResponse")
            val mobile = if (cachedProfile != null) {{
                BindingApiFlowResult(cachedProfile, emptyMap(), emptyMap()).primaryStringValue("mobile")
            }} else {{
                AppBindingPersistentStore.snapshot(bindingContext)["mobile"] as? String
            }}
            {model}.updateProfileMobile(mobile)
        }}
        Toast.makeText(bindingContext, error.bindingMessage(), Toast.LENGTH_SHORT).show()
    }}''', False, True

    if screen == "mobile_input" and has("mobile_input.next_step_button.onClick"):
        needs_value_helpers = True
        result_cases.append(f'''            "mobile_input.next_step_button.onClick" -> {{
                AppBindingFlowStore.putAll(mapOf("mobile" to {mobile_expr}))
                if (result.booleanValue("registerFlag") == true) {{
                    navController.navigate(AppRoutes.loginByOtp(mobile = {mobile_expr}))
                }} else {{
                    navController.navigate(AppRoutes.register(mobile = {mobile_expr}))
                }}
            }}''')

    if screen == "login_by_otp":
        if model_var and has("login_by_otp.onLoad"):
            result_cases.append(f'''            "login_by_otp.onLoad" -> {model}.resetCountdown()''')
        elif has("login_by_otp.onLoad"):
            result_cases.append('''            "login_by_otp.onLoad" -> resetResendCountdown()''')
        if model_var and has("login_by_otp.resend_otp_button.onClick"):
            result_cases.append(f'''            "login_by_otp.resend_otp_button.onClick" -> {model}.resetCountdown()''')
        elif has("login_by_otp.resend_otp_button.onClick"):
            result_cases.append('''            "login_by_otp.resend_otp_button.onClick" -> resetResendCountdown()''')
        if has("login_by_otp.otp_code_input.onValueChange"):
            needs_value_helpers = True
            result_cases.append(f'''            "login_by_otp.otp_code_input.onValueChange" -> {{
                val sessionValues = mapOf(
                    "mobile" to (mobile ?: AppBindingFlowStore.string("mobile")),
                    "token" to result.stringValue("token"),
                    "userId" to result.stringValue("userId"),
                    "customerId" to result.stringValue("customerId")
                )
                AppBindingPersistentStore.saveSession(bindingContext, sessionValues)
                navController.navigate("home") {{
                    popUpTo(0) {{ inclusive = true }}
                    launchSingleTop = true
                }}
            }}''')

    if screen == "login_by_password":
        if has("login_by_password.refresh_captcha_button.onClick"):
            if model_var:
                result_cases.append(f'''            "login_by_password.refresh_captcha_button.onClick" -> {{
                {model}.onCaptchaLoaded(result.primaryResponse as? ByteArray ?: ByteArray(0))
                {model}.clearCaptcha()
            }}''')
            else:
                result_cases.append('''            "login_by_password.refresh_captcha_button.onClick" -> {
                captchaImageBytes = result.primaryResponse as? ByteArray ?: ByteArray(0)
                captcha = ""
            }''')
        if has("login_by_password.login_button.onClick"):
            needs_value_helpers = True
            result_cases.append(f'''            "login_by_password.login_button.onClick" -> {{
                val sessionValues = mapOf(
                    "mobile" to (mobile ?: AppBindingFlowStore.string("mobile")),
                    "token" to result.stringValue("token"),
                    "userId" to result.stringValue("userId"),
                    "customerId" to result.stringValue("customerId")
                )
                AppBindingPersistentStore.saveSession(bindingContext, sessionValues)
                navController.navigate("home") {{
                    popUpTo(0) {{ inclusive = true }}
                    launchSingleTop = true
                }}
            }}''')

    if screen == "permission" and has("permission.onLoad"):
        result_cases.append(f'''            "permission.onLoad" -> {{
                {model}.onPermissionContentLoaded(result.primaryResponse as? String ?: "")
            }}''')

    if screen == "register":
        if model_var and has("register.onLoad"):
            result_cases.append(f'''            "register.onLoad" -> {model}.resetCountdown()''')
        elif has("register.onLoad"):
            result_cases.append('''            "register.onLoad" -> resetResendCountdown()''')
        if model_var and has("register.resend_otp_button.onClick"):
            result_cases.append(f'''            "register.resend_otp_button.onClick" -> {model}.resetCountdown()''')
        elif has("register.resend_otp_button.onClick"):
            result_cases.append('''            "register.resend_otp_button.onClick" -> resetResendCountdown()''')
        if has("register.otp_input.onValueChange"):
            needs_value_helpers = True
            result_cases.append(f'''            "register.otp_input.onValueChange" -> {{
                if (result.stepBooleanValue("step1", "flag") != true) {{
                    Toast.makeText(bindingContext, "OTP verification failed", Toast.LENGTH_SHORT).show()
                }} else {{
                    val currentMobile = mobile ?: AppBindingFlowStore.string("mobile")
                    val sessionValues = mapOf(
                        "mobile" to currentMobile,
                        "smsCode" to {otp_expr},
                        "token" to result.stringValue("token"),
                        "userId" to result.stringValue("userId"),
                        "customerId" to result.stringValue("customerId")
                    )
                    AppBindingPersistentStore.saveSession(bindingContext, sessionValues)
                    navController.navigate(AppRoutes.registerSetPassword(mobile = currentMobile, smsCode = {otp_expr}))
                }}
            }}''')

    if screen == "register_set_password" and has("register_set_password.register_button.onClick"):
            needs_value_helpers = True
            result_cases.append(f'''            "register_set_password.register_button.onClick" -> {{
                val sessionValues = mapOf(
                    "mobile" to (mobile ?: AppBindingFlowStore.string("mobile")),
                    "smsCode" to (smsCode ?: AppBindingFlowStore.string("smsCode")),
                    "token" to result.stringValue("token"),
                    "userId" to result.stringValue("userId"),
                    "customerId" to result.stringValue("customerId")
                )
                AppBindingPersistentStore.saveSession(bindingContext, sessionValues, allowExistingToken = true)
                navController.navigate("home") {{
                    popUpTo(0) {{ inclusive = true }}
                    launchSingleTop = true
                }}
            }}''')

    if screen == "reset_password_otp":
        if model_var and has("reset_password_otp.onLoad"):
            result_cases.append(f'''            "reset_password_otp.onLoad" -> {model}.resetCountdown()''')
        elif has("reset_password_otp.onLoad"):
            result_cases.append('''            "reset_password_otp.onLoad" -> resetResendCountdown()''')
        if model_var and has("reset_password_otp.resend_otp_button.onClick"):
            result_cases.append(f'''            "reset_password_otp.resend_otp_button.onClick" -> {model}.resetCountdown()''')
        elif has("reset_password_otp.resend_otp_button.onClick"):
            result_cases.append('''            "reset_password_otp.resend_otp_button.onClick" -> resetResendCountdown()''')
        if has("reset_password_otp.otp_code_input.onValueChange"):
            needs_value_helpers = True
            result_cases.append(f'''            "reset_password_otp.otp_code_input.onValueChange" -> {{
                if (result.booleanValue("flag") == true) {{
                    val currentMobile = mobile ?: AppBindingFlowStore.string("mobile")
                    AppBindingFlowStore.putAll(mapOf("mobile" to currentMobile, "smsCode" to {otp_expr}))
                    navController.navigate(AppRoutes.resetPasswordNewPassword(mobile = currentMobile, smsCode = {otp_expr}))
                }} else {{
                    Toast.makeText(bindingContext, "OTP verification failed", Toast.LENGTH_SHORT).show()
                }}
            }}''')

    if screen == "reset_password_new_password" and has("reset_password_new_password.confirm_button.onClick"):
        result_cases.append(f'''            "reset_password_new_password.confirm_button.onClick" -> {{
                navController.navigate(AppRoutes.loginByPassword(mobile = (mobile ?: AppBindingFlowStore.string("mobile")))) {{
                    popUpTo("mobile_input") {{ inclusive = false }}
                }}
            }}''')

    vm_owned_otp = model_var and f"{model}.otpVerificationAction" in code
    otp_id = {"login_by_otp": "login_by_otp.otp_code_input.onValueChange",
              "register": "register.otp_input.onValueChange"}.get(screen)
    if vm_owned_otp:
        updated_cases = []
        for case in result_cases:
            if otp_id and f'"{otp_id}"' in case:
                if screen == "register":
                    case = case.replace('if (result.stepBooleanValue("step1", "flag") != true) {',
                        f'if (result.stepBooleanValue("step1", "flag") != true) {{\n                    {model}.onOtpVerificationFinished(successful = false)')
                    case = case.replace('} else {', f'}} else {{\n                    {model}.onOtpVerificationFinished(successful = true)', 1)
                else:
                    case = case.replace('-> {', f'-> {{\n                {model}.onOtpVerificationFinished(successful = true)', 1)
            if f'"{screen}.onLoad"' in case or f'"{screen}.resend_otp_button.onClick"' in case:
                case = case.replace(f'{model}.resetCountdown()', f'{model}.onOtpSendFinished(successful = true)')
            updated_cases.append(case)
        result_cases = updated_cases
    if not result_cases:
        return "", needs_value_helpers, False

    on_result = "onResult = { bindingId, result ->\n        when (bindingId) {\n" + "\n".join(result_cases) + "\n        }\n    }"
    on_error_cases = []
    if vm_owned_otp:
        if otp_id and has(otp_id):
            on_error_cases.append(f'            "{otp_id}" -> {model}.onOtpVerificationFinished(successful = false)')
        send_ids = [value for value in (f"{screen}.onLoad", f"{screen}.resend_otp_button.onClick") if has(value)]
        if send_ids:
            on_error_cases.append('            ' + ', '.join(f'"{value}"' for value in send_ids) + f' -> {model}.onOtpSendFinished(successful = false)')
    if screen == "login_by_password" and has("login_by_password.login_button.onClick"):
        if model_var:
            on_error_cases.append(f'''            "login_by_password.login_button.onClick" -> {{
                val code = error.bindingErrorCode()
                    if (code == "10002" || code == "10003") {{
                        {model}.requireCaptcha()
                    }} else if ({model}.captchaRequired) {{
                        {model}.requestCaptchaRefresh()
                    }}
                }}''')
        else:
            on_error_cases.append('''            "login_by_password.login_button.onClick" -> {
                val code = error.bindingErrorCode()
                if (code == "10002" || code == "10003") {
                    captchaRequired = true
                    captchaRefreshRequest += 1
                    captcha = ""
                } else if (captchaRequired) {
                    captchaRefreshRequest += 1
                    captcha = ""
                }
            }''')
    if screen == "login_by_password" and has("login_by_password.refresh_captcha_button.onClick"):
        if model_var:
            on_error_cases.append(f'''            "login_by_password.refresh_captcha_button.onClick" -> {{
                if ({model}.captchaRequired) {{
                    {model}.requestCaptchaRefresh()
                }}
            }}''')
        else:
            on_error_cases.append('''            "login_by_password.refresh_captcha_button.onClick" -> {
                if (captchaRequired) {
                    captchaRefreshRequest += 1
                    captcha = ""
                }
            }''')
    on_error_body = ""
    if on_error_cases:
        on_error_body = "        when (bindingId) {\n" + "\n".join(on_error_cases) + "\n        }\n"
    on_error = f'''onError = {{ bindingId, error ->
{on_error_body}        Toast.makeText(bindingContext, error.bindingMessage(), Toast.LENGTH_SHORT).show()
    }}'''
    return on_result + ",\n        " + on_error, needs_value_helpers, True


def verified_kotlin_binding_state(code: str, model_var: Optional[str], key: str,
                                  model_source: Optional[str] = None) -> Optional[str]:
    """Resolve only proven state sources; never invent a ViewModel member."""
    if not model_var:
        return kotlin_local_state_value_expr(code, key)
    # Existing generated declarations are not evidence of source ownership.
    evidence = code
    for match in reversed(list(re.finditer(r"val apiBindings = rememberAppApiBindingSlots\(", evidence))):
        opening = evidence.index("(", match.start())
        closing = find_matching_delimiter(evidence, opening, "(", ")")
        evidence = evidence[:match.start()] + evidence[closing + 1:]
    escaped = re.escape(key)
    if re.search(rf"\b{re.escape(model_var)}\.values\[\"{escaped}\"\]", evidence):
        return f'{model_var}.values["{escape_kotlin_string(key)}"].orEmpty()'
    expression = kotlin_model_value_expr(evidence, model_var, key)
    member = expression.split(".")[1]
    if model_source is not None:
        from .compose_utils import _compose_vm_mask, _compose_vm_close
        masked = _compose_vm_mask(model_source)
        declaration = re.search(r"\bclass\s+\w+ViewModel\b", masked)
        if declaration is None:
            return None
        start = masked.index("{", declaration.end())
        end = _compose_vm_close(masked, start)
        depth, members = 0, set()
        for line in masked[start + 1:end].splitlines():
            if depth == 0:
                found = re.match(r"\s*(?:(?:private|public|internal|override|lateinit)\s+)*(?:val|var)\s+(\w+)", line)
                if found:
                    members.add(found[1])
            depth += line.count("{") - line.count("}")
        if member not in members:
            return None
        # A uiState field needs evidence of the nested property as well.
        if member == "uiState" and not re.search(re.escape(expression) + r"\b", evidence):
            return None
        return expression
    return expression if re.search(re.escape(expression) + r"\b", evidence) else None


def binding_view_model_source(project_dir: Path, code: str, model_var: Optional[str]) -> Optional[str]:
    if not model_var:
        return None
    declaration = re.search(rf"\b{re.escape(model_var)}\s*:\s*(\w+ViewModel)\b", code)
    if not declaration:
        return None
    name = declaration[1]
    qualified = re.search(rf"(?m)^import\s+([\w.]+\.{name})\s*$", code)
    package = qualified[1].rsplit('.', 1)[0] if qualified else re.search(r"(?m)^package\s+([\w.]+)", code)[1]
    matches = [path for root in ('java', 'kotlin') for path in (project_dir / 'app/src/main' / root).rglob(name + '.kt')
               if re.search(rf"(?m)^package\s+{re.escape(package)}\s*$", path.read_text(encoding='utf-8'))]
    return matches[0].read_text(encoding='utf-8') if len(matches) == 1 else None


def render_screen_slot_declaration(code: str, screen_bindings: List[Dict[str, Any]], screen: str,
                                   model_var: Optional[str], model_source: Optional[str] = None) -> str:
    """生成页面侧 rememberAppApiBindingSlots 声明，尽量传入已有 ViewModel 字段。"""
    keys = screen_binding_source_keys(screen_bindings, screen)
    state_items = []
    route_items = []
    for key in keys.get("state", []):
        expression = verified_kotlin_binding_state(code, model_var, key, model_source)
        if expression is not None:
            state_items.append(f'"{escape_kotlin_string(key)}" to {expression}')
    for key in keys.get("route", []):
        param_name = kotlin_route_param_name(key)
        if re.search(rf"\b{re.escape(param_name)}\s*:", code):
            route_items.append(
                f'"{escape_kotlin_string(key)}" to ({param_name} ?: AppBindingFlowStore.string("{escape_kotlin_string(key)}"))'
            )
        elif model_var and (re.search(rf"\b{re.escape(model_var)}\.{re.escape(key)}\b", code) or re.search(rf"\b{re.escape(model_var)}\.uiState\b", code)):
            route_items.append(f'"{escape_kotlin_string(key)}" to {kotlin_model_value_expr(code, model_var, key)}')
    args = []
    if state_items:
        args.append("state = { mapOf(" + ", ".join(state_items) + ") }")
    if route_items:
        args.append("route = { mapOf(" + ", ".join(route_items) + ") }")
    if route_items or state_items:
        args.append("flow = { AppBindingFlowStore.snapshot() }")
    if screen == "login_by_password":
        captcha_required_expr = f"{model_var}.captchaRequired" if model_var else "captchaRequired"
        args.append(f'''errorPolicy = object : BindingErrorPolicy {{
            override fun shouldRunOnErrorStep(bindingId: String, stepId: String, primaryResponse: Any?): Boolean {{
                val code = (primaryResponse as? Throwable)?.bindingErrorCode()
                return bindingId == "login_by_password.login_button.onClick"
                    && stepId == "onErrorStep1"
                    && (code == "10002" || code == "10003" || {captcha_required_expr})
            }}
        }}''')
    handlers, _, needs_context = screen_result_handler_code(screen, screen_bindings, model_var, code)
    prefix = ""
    if needs_context and "val bindingContext = LocalContext.current" not in code:
        prefix = "    val bindingContext = LocalContext.current\n"
    if handlers:
        args.append(handlers)
    if not args:
        return "    val apiBindings = rememberAppApiBindingSlots()"
    return prefix + "    val apiBindings = rememberAppApiBindingSlots(\n        " + ",\n        ".join(args) + "\n    )"


def merge_screen_slot_declaration(code: str, generated: str) -> str:
    """Keep caller sources/factories and compose callbacks once, not per replay."""
    def arguments(call: str) -> Dict[str, str]:
        opening = call.index("(")
        end = find_matching_delimiter(call, opening, "(", ")")
        result = {}
        start = opening + 1
        i = start
        while i < end:
            if call[i] in '({[':
                closing = {"(": ")", "{": "}", "[": "]"}[call[i]]
                i = find_matching_delimiter(call, i, call[i], closing) + 1
                continue
            if call[i] == '"':
                i += 1
                while i < end:
                    if call[i] == "\\":
                        i += 2
                    elif call[i] == '"':
                        i += 1
                        break
                    else:
                        i += 1
                continue
            if call[i] == ',':
                item = call[start:i].strip()
                if '=' in item:
                    key, value = item.split('=', 1)
                    result[key.strip()] = value.strip()
                start = i + 1
            i += 1
        item = call[start:end].strip()
        if '=' in item:
            key, value = item.split('=', 1)
            result[key.strip()] = value.strip()
        return result

    existing = next(iter(iter_kotlin_call_blocks(code, "rememberAppApiBindingSlots")), None)
    if not existing:
        return generated
    old = arguments(code[existing[0]:existing[1]])
    new = arguments(generated[generated.index("rememberAppApiBindingSlots"):])
    for key, value in old.items():
        if key not in new:
            new[key] = value
        elif key in {"onResult", "onError"}:
            if "updateProfileMobile(" in value or "onPermissionContentLoaded(" in value or "onPermissionContentFailed(" in value or "// binding-generated callback" in value:
                new[key] = value
            else:
                params = "bindingId, result" if key == "onResult" else "bindingId, error"
                callback_type = "(String, BindingApiFlowResult) -> Unit" if key == "onResult" else "(String, Throwable) -> Unit"
                new[key] = '{ ' + params + ' ->\n        // binding-generated callback\n        val bindingGeneratedCallback: ' + callback_type + ' = ' + new[key] + '\n        val bindingCallerCallback: ' + callback_type + ' = ' + value + '\n        bindingGeneratedCallback(' + params + ')\n        bindingCallerCallback(' + params + ')\n    }'
        else:
            new[key] = value
    prefix = generated[:generated.index("    val apiBindings")]
    return prefix + "    val apiBindings = rememberAppApiBindingSlots(\n        " + ",\n        ".join(key + " = " + value for key, value in new.items()) + "\n    )"


def replace_named_call_lambda(code: str, call_name: str, label: str, replacement_body: str) -> Tuple[str, bool]:
    """替换命名参数或位置参数按钮中的点击 lambda。"""
    label_pattern = f'text = "{label}"'
    for call_index, call_end in iter_kotlin_call_blocks(code, call_name):
        block_text = code[call_index:call_end]
        if label_pattern not in block_text and f'"{label}"' not in block_text:
            continue
        updated, changed = replace_onclick_in_range(code, call_index, call_end, replacement_body)
        if changed:
            return updated, True
        return replace_positional_lambda_after_label_in_range(code, call_index, call_end, label, replacement_body)
    return code, False


def replace_text_child_button_lambda(code: str, label: str, replacement_body: str) -> Tuple[str, bool]:
    """替换 Button/TextButton 子节点 Text(\"Label\") 所属的 onClick lambda。"""
    text_patterns = [
        re.compile(rf'Text\(\s*"[^"]*{re.escape(label)}[^"]*"'),
        re.compile(rf'Text\(\s*text\s*=\s*"[^"]*{re.escape(label)}[^"]*"'),
    ]
    for pattern in text_patterns:
        match = pattern.search(code)
        if not match:
            continue
        text_index = match.start()
        candidates = []
        for call_name in ["TextButton", "PrimaryActionButton", "PrimaryPillButton", "PrimaryPill", "PrimaryButton", "Button"]:
            for call_index, call_end in iter_kotlin_call_blocks(code, call_name):
                if call_index <= text_index < call_end:
                    candidates.append((call_index, call_end))
        if not candidates:
            continue
        call_index, call_end = max(candidates, key=lambda item: item[0])
        return replace_onclick_in_range(code, call_index, call_end, replacement_body)
    return code, False


def replace_icon_button_by_content_description(code: str, label: str, replacement_body: str) -> Tuple[str, bool]:
    """替换包含指定 contentDescription 的 IconButton onClick。"""
    desc_index = code.find(f'contentDescription = "{label}"')
    if desc_index < 0:
        return code, False
    for call_index, call_end in iter_kotlin_call_blocks(code, "IconButton"):
        if call_index <= desc_index < call_end:
            return replace_onclick_in_range(code, call_index, call_end, replacement_body)
    return code, False


def is_inside_clickable_call(code: str, index: int) -> bool:
    """判断当前位置是否已经位于可点击组件内，避免重复包装 Text。"""
    for call_name in ["TextButton", "PrimaryActionButton", "PrimaryPillButton", "PrimaryPill", "PrimaryButton", "Button", "IconButton", "HelpButton"]:
        for call_index, call_end in iter_kotlin_call_blocks(code, call_name):
            if call_index <= index < call_end:
                return True
    return False


def wrap_text_call_containing_label_as_button(code: str, label: str, replacement_body: str) -> Tuple[str, bool]:
    """当 AI 把可点击文字误生成为静态 Text 时，把该 Text 安全包成 TextButton。"""
    for text_index, text_end in iter_kotlin_call_blocks(code, "Text"):
        block_text = code[text_index:text_end]
        if label not in block_text or is_inside_clickable_call(code, text_index):
            continue
        enabled_arg = ""
        resend_match = re.search(r"if \(([A-Za-z_][A-Za-z0-9_]*)\.resendCountdown == 0\)", replacement_body)
        if resend_match:
            enabled_arg = f", enabled = {resend_match.group(1)}.resendCountdown == 0"
        wrapped = f"TextButton(onClick = {{ {replacement_body.strip()} }}{enabled_arg}) {{ {block_text} }}"
        return code[:text_index] + wrapped + code[text_end:], True
    return code, False


def add_clickable_to_text_label(code: str, label: str, replacement_body: str) -> Tuple[str, bool]:
    """给包含指定文案的静态 Text 增加 clickable，文案来自交付清单。"""
    for text_index, text_end in iter_kotlin_call_blocks(code, "Text"):
        block_text = code[text_index:text_end]
        if label not in block_text or "clickable" in block_text or is_inside_clickable_call(code, text_index):
            continue
        modifier_match = re.search(r"modifier\s*=\s*(Modifier[^,\n)]*)", block_text)
        if modifier_match:
            replacement = modifier_match.group(1).rstrip() + f".clickable {{ {replacement_body.strip()} }}"
            updated_block = block_text[:modifier_match.start(1)] + replacement + block_text[modifier_match.end(1):]
        else:
            insert_index = len(block_text) - 1
            updated_block = block_text[:insert_index] + f", modifier = Modifier.clickable {{ {replacement_body.strip()} }}" + block_text[insert_index:]
        return code[:text_index] + updated_block + code[text_end:], True
    return code, False


def text_label_already_clickable_to_target(code: str, label: str, target_screen: str) -> bool:
    """判断指定文案是否已经存在点击跳转到目标页面的实现。"""
    target_tokens = {target_screen, safe_identifier(target_screen, KOTLIN_RESERVED), upper_snake(target_screen)}
    for text_index, text_end in iter_kotlin_call_blocks(code, "Text"):
        block_text = code[text_index:text_end]
        if label not in block_text or "clickable" not in block_text:
            continue
        context_start = max(0, text_index - 500)
        context_end = min(len(code), text_end + 500)
        context = code[context_start:context_end]
        if "navController.navigate" in context and any(token in context for token in target_tokens):
            return True
        if "onPassword" in block_text and any(token in code for token in target_tokens) and "navController.navigate" in code:
            return True
    return False


def replace_call_block_containing_label(code: str, call_name: str, label: str, replacement_body: str) -> Tuple[str, bool]:
    """替换整个组件调用块中包含 label 的 onClick lambda，支持动态 Text 表达式。"""
    for call_index, call_end in iter_kotlin_call_blocks(code, call_name):
        block_text = code[call_index:call_end]
        if label not in block_text:
            continue
        return replace_onclick_in_range(code, call_index, call_end, replacement_body)
    return code, False


def add_screen_route_params(code: str, function_name: str, route_keys: List[str]) -> Tuple[str, bool]:
    """给 Screen 顶层 Composable 函数追加 route 参数，避免引用不存在的 ViewModel 字段。"""
    unique_keys = [key for key in route_keys if key]
    if not unique_keys:
        return code, False
    marker = f"fun {function_name}("
    start = code.find(marker)
    if start < 0:
        return code, False
    open_index = code.find("(", start)
    close_index = find_matching_delimiter(code, open_index, "(", ")")
    if close_index < 0:
        return code, False
    params = code[open_index + 1:close_index]
    additions = []
    for key in unique_keys:
        param_name = kotlin_route_param_name(key)
        if not re.search(rf"\b{re.escape(param_name)}\s*:", params):
            additions.append(f"{param_name}: String? = null")
    if not additions:
        return code, False
    separator = ", " if params.strip() else ""
    new_params = params.rstrip() + separator + ", ".join(additions)
    return code[:open_index + 1] + new_params + code[close_index:], True


def route_arg_expr(key: str, route_keys: List[str], model_var: Optional[str], code: str) -> str:
    """生成跳转到下一页时某个 route 参数的取值表达式。"""
    param_name = kotlin_route_param_name(key)
    fallback = f'AppBindingFlowStore.string("{escape_kotlin_string(key)}")'
    if key in route_keys:
        return f'({param_name} ?: {fallback})'
    if model_var and re.search(rf"\b{re.escape(model_var)}\.(?:{re.escape(key)}|otp)\b", code):
        return kotlin_model_value_expr(code, model_var, key)
    if model_var and re.search(rf"\b{re.escape(model_var)}\.uiState\b", code):
        return f"{model_var}.uiState.{key}"
    return fallback


def navigation_action_value_expr(source: str, target_key: str, route_keys: List[str], model_var: Optional[str], code: str) -> str:
    """把 navigationActions.parameters 中的 source 转换为 Kotlin 表达式。"""
    source = str(source or "").strip()
    if source.startswith("constant(") and source.endswith(")"):
        value = source[len("constant("):-1].strip().strip("'\"")
        return f'"{escape_kotlin_string(value)}"'
    prefix = source_prefix(source)
    key = source_key(source) or target_key
    if prefix == "route":
        name = kotlin_route_param_name(key)
        fallback = f'AppBindingFlowStore.string("{escape_kotlin_string(key)}")'
        return f"({name} ?: {fallback})" if key in route_keys else fallback
    if prefix == "flow":
        return f'AppBindingFlowStore.string("{escape_kotlin_string(key)}")'
    if prefix == "state":
        return route_arg_expr(key, route_keys, model_var, code)
    return route_arg_expr(target_key, route_keys, model_var, code)


def navigation_action_call(action: Dict[str, Any], route_keys: List[str], model_var: Optional[str], code: str) -> str:
    """根据 navigationActions 生成 navController.navigate(...) 调用。"""
    target_screen = str(action.get("targetScreen") or "").strip()
    params = [param for param in action.get("parameters", []) or [] if isinstance(param, dict)]
    args = []
    for param in params:
        target = str(param.get("target") or "").strip()
        if not target:
            continue
        expr = navigation_action_value_expr(str(param.get("source") or ""), target, route_keys, model_var, code)
        args.append(f"{kotlin_route_param_name(target)} = {expr}")
    if args:
        target_expr = f"AppRoutes.{safe_identifier(target_screen, KOTLIN_RESERVED)}({', '.join(args)})"
    else:
        target_expr = f"AppRoutes.{upper_snake(target_screen)}"
    if should_clear_back_stack_for_navigation_action(action):
        return clear_back_stack_navigation_call(target_expr)
    return f"navController.navigate({target_expr})"


def should_clear_back_stack_for_navigation_action(action: Dict[str, Any]) -> bool:
    """判断纯导航动作是否必须清空历史栈，避免回退到启动、权限或认证流程页面。"""
    screen = str(action.get("screen") or "").strip()
    target = str(action.get("targetScreen") or "").strip()
    if screen == "splash" and target in {"permission", "mobile_input", "home"}:
        return True
    if screen == "permission" and target in {"mobile_input", "home"}:
        return True
    if target == "home" and screen in {"login_by_otp", "login_by_password", "register", "register_set_password"}:
        return True
    return False


def clear_back_stack_navigation_call(target_expr: str) -> str:
    """生成 Compose Navigation 清空 back stack 的 navigate 调用。"""
    return f'''navController.navigate({target_expr}) {{
        popUpTo(0) {{ inclusive = true }}
        launchSingleTop = true
    }}'''


def rewrite_navigation_calls_with_route_args(
        code: str,
        current_route_keys: List[str],
        model_var: Optional[str],
        all_route_keys: Dict[str, List[str]],
) -> Tuple[str, bool]:
    """把跳转到需要参数的页面改为 AppRoutes.xxx(args) builder 调用。"""
    original = code
    for target_screen, target_keys in sorted(all_route_keys.items(), key=lambda item: len(item[0]), reverse=True):
        if not target_keys:
            continue
        const_name = upper_snake(target_screen)
        camel_const_name = upper_camel(target_screen)
        builder_name = safe_identifier(target_screen, KOTLIN_RESERVED)
        args = ", ".join(
            f"{kotlin_route_param_name(key)} = {route_arg_expr(key, current_route_keys, model_var, code)}"
            for key in target_keys
        )
        for route_const in [const_name, camel_const_name]:
            code = re.sub(
                rf"navController\.navigate\(AppRoutes\.{route_const}\)",
                f"navController.navigate(AppRoutes.{builder_name}({args}))",
                code,
            )
        code = re.sub(
            rf'''navController\.navigate\(\s*"{re.escape(target_screen)}"\s*\)''',
            f"navController.navigate(AppRoutes.{builder_name}({args}))",
            code,
        )
    return code, code != original


def apply_kotlin_compose_global_route_navigation_rewrites(
        project_dir: Path,
        package_name: str,
        route_bindings: List[Dict[str, Any]],
) -> List[str]:
    """全局修复直接跳转到带参 Screen 的导航调用，避免页面间参数丢失。"""
    all_route_keys = route_keys_by_screen(route_bindings)
    if not any(keys for keys in all_route_keys.values()):
        return []
    path_to_screen = {path: screen for screen, path in screen_file_by_name(project_dir).items()}
    changed_files = []
    for path in iter_kotlin_files(project_dir):
        if path.name in {"AppRoutes.kt", "Routes.kt", "AppNavHost.kt", "AppNavGraph.kt"}:
            continue
        code = path.read_text(encoding="utf-8", errors="ignore")
        if "navController.navigate" not in code:
            continue
        original = code
        screen = path_to_screen.get(path, "")
        function_name = screen_name_to_function_name(screen) if screen else ""
        model_var = screen_view_model_variable(code, function_name) if function_name else None
        code, changed = rewrite_navigation_calls_with_route_args(
            code,
            all_route_keys.get(screen, []),
            model_var,
            all_route_keys,
        )
        if changed:
            code = add_kotlin_import(code, f"import {package_name}.navigation.AppRoutes")
            code = add_kotlin_import(code, f"import {package_name}.integration.api.AppBindingFlowStore")
        if code != original:
            path.write_text(code, encoding="utf-8")
            changed_files.append(str(path))
    return changed_files


def view_model_file_for_screen(path: Path, function_name: str, screen_code: str = "") -> Path:
    """找到 Screen 使用的 ViewModel 文件，优先按函数签名中的类型查找。"""
    if screen_code:
        vm_class = screen_view_model_class_name(screen_code, function_name)
        if vm_class:
            imported = re.search(rf"^\s*import\s+([\w.]+\.{re.escape(vm_class)})\s*$", screen_code, flags=re.MULTILINE)
            if imported:
                root = next((parent for parent in path.parents if parent.as_posix().endswith("app/src/main/java") or parent.as_posix().endswith("app/src/main/kotlin")), None)
                if root:
                    package_path = imported.group(1).replace(".", "/") + ".kt"
                    candidate = root / package_path
                    if candidate.exists():
                        return candidate
            candidate = path.with_name(f"{vm_class}.kt")
            if candidate.exists():
                return candidate
    screen_class = function_name[:-len("Screen")] if function_name.endswith("Screen") else function_name
    return path.with_name(f"{screen_class}ViewModel.kt")


def ensure_profile_mobile_binding_methods(path: Path, function_name: str, screen_code: str = "") -> Optional[str]:
    """Attach response state only to a directly rendered, owned String field."""
    model = screen_view_model_variable(screen_code, function_name)
    vm_path = view_model_file_for_screen(path, function_name, screen_code)
    if not model or not vm_path.exists():
        return None
    source = vm_path.read_text(encoding="utf-8")
    candidates = []
    for field in ("maskedMobile", "mobile"):
        declaration = re.search(rf'\bvar\s+{field}(?:\s*:\s*String)?\s+by\s+mutableStateOf(?:<String>)?\(\s*"[^"\\]*"\s*\)', source)
        if declaration and re.search(rf'\b{re.escape(model)}\.{field}\b', screen_code):
            candidates.append((field, declaration))
    if len(candidates) != 1:
        return None
    field, declaration = candidates[0]
    updated = source[:declaration.start()] + re.sub(r'"[^"\\]*"', '""', declaration.group()) + source[declaration.end():]
    if "fun updateProfileMobile(" not in updated:
        class_match = re.search(r'\bclass\s+\w+[^\n{]*\{', updated)
        if not class_match:
            return None
        end = find_matching_brace(updated, class_match.end() - 1)
        updated = updated[:end] + f'    fun updateProfileMobile(mobile: String?) {{\n        this.{field} = mobile.orEmpty()\n    }}\n' + updated[end:]
    # Migrate only the exact old generated body; custom setters own their logic.
    updated = re.sub(
        rf'(fun\s+updateProfileMobile\(mobile:\s*String\?\)\s*\{{\s*){field}(\s*=\s*mobile\.orEmpty\(\)\s*\}})',
        rf'\1this.{field}\2', updated,
    )
    if updated != source:
        vm_path.write_text(updated, encoding="utf-8")
    return field


def ensure_resend_countdown_reset_method(path: Path, function_name: str, screen_code: str = "") -> bool:
    """如果 Screen 需要 resend 但 ViewModel 缺少 resetCountdown，则补齐该方法。"""
    vm_path = view_model_file_for_screen(path, function_name, screen_code)
    if not vm_path.exists():
        return False
    code = vm_path.read_text(encoding="utf-8", errors="ignore")
    original = code
    # Reuse the UI builder's timer and visible state, never create an alias timer.
    if re.search(r"\bvar\s+countdown\b", code) and "fun startCountdown(" in code:
        if "fun resetCountdown(" not in code:
            index = code.rfind("}")
            code = code[:index] + "\n    fun resetCountdown() { startCountdown(60) }\n" + code[index:]
            vm_path.write_text(code, encoding="utf-8")
        return code != original
    code = add_kotlin_import(code, "import androidx.lifecycle.viewModelScope")
    code = add_kotlin_import(code, "import kotlinx.coroutines.Job")
    code = add_kotlin_import(code, "import kotlinx.coroutines.delay")
    code = add_kotlin_import(code, "import kotlinx.coroutines.launch")
    if "mutableStateOf" in code:
        code = add_kotlin_import(code, "import androidx.compose.runtime.mutableStateOf")
    insert_index = code.rfind("}")
    if insert_index < 0:
        return False
    if "resendCountdownJob" not in code:
        code = code[:insert_index].rstrip() + "\n    private var resendCountdownJob: Job? = null\n" + code[insert_index:]
        insert_index = code.rfind("}")
    countdown_body = '''fun resetCountdown() {
        resendCountdownJob?.cancel()
        resendCountdown = 60
        resendCountdownJob = viewModelScope.launch {
            while (resendCountdown > 0) {
                delay(1000)
                resendCountdown -= 1
            }
        }
    }'''
    has_resend_countdown_field = bool(re.search(r"\b(?:var|val)\s+resendCountdown\b", code))
    if "fun resetCountdown(" in code and has_resend_countdown_field:
        function_match = re.search(r"fun\s+resetCountdown\s*\(\)\s*\{", code)
        if function_match:
            open_index = code.find("{", function_match.start())
            close_index = find_matching_brace(code, open_index)
            if close_index >= 0:
                code = code[:function_match.start()] + countdown_body + code[close_index + 1:]
        if code != original:
            vm_path.write_text(fix_kotlin_mutable_state_usage(code), encoding="utf-8")
        return code != original
    if "uiState" in code:
        snippet = "\n    fun resetCountdown() { uiState = uiState.copy(countdownSeconds = 60) }\n"
    elif "seconds" in code:
        alias = "" if re.search(r"\b(?:var|val)\s+resendCountdown\b", code) else "\n    var resendCountdown by mutableStateOf(seconds)\n        private set\n"
        snippet = alias + "\n    " + countdown_body.replace("\n", "\n    ") + "\n"
    elif has_resend_countdown_field:
        snippet = "\n    " + countdown_body.replace("\n", "\n    ") + "\n"
    else:
        snippet = "\n    var resendCountdown by mutableStateOf(0)\n        private set\n\n    " + countdown_body.replace("\n", "\n    ") + "\n"
    vm_path.write_text(fix_kotlin_mutable_state_usage(code[:insert_index].rstrip() + snippet + code[insert_index:]), encoding="utf-8")
    return True


def ensure_login_password_binding_methods(path: Path, function_name: str, screen_code: str = "") -> bool:
    """补齐密码登录结果处理需要的图形验证码状态方法。"""
    vm_path = view_model_file_for_screen(path, function_name, screen_code)
    if not vm_path.exists():
        return False
    code = vm_path.read_text(encoding="utf-8", errors="ignore")
    if (
        "fun requireCaptcha(" in code
        and "fun clearCaptcha(" in code
        and "captchaImageBytes" in code
        and "fun onCaptchaLoaded(" in code
        and "fun requestCaptchaRefresh(" in code
    ):
        return False
    insert_index = code.rfind("}")
    if insert_index < 0:
        return False
    additions = []
    if re.search(r"\bprivate\s+val\s+_captcha\s*=\s*MutableStateFlow\s*\(", code):
        captcha_value_expr = "_captcha.value"
    elif re.search(r"\bval\s+captcha\s*=\s*mutableStateOf\s*\(", code):
        captcha_value_expr = "captcha.value"
    elif re.search(r"\bvar\s+captcha\s+by\s+mutableStateOf\s*\(", code):
        captcha_value_expr = "captcha"
    else:
        captcha_value_expr = "captcha"
        additions.append('''    var captcha by mutableStateOf("")''')
    if "captchaRequired" not in code:
        additions.append('''    var captchaRequired by mutableStateOf(false)
        private set''')
    if "captchaImageBytes" not in code:
        additions.append('''    var captchaImageBytes by mutableStateOf<ByteArray?>(null)
        private set''')
    if "captchaRefreshRequest" not in code:
        additions.append('''    var captchaRefreshRequest by mutableStateOf(0)
        private set''')
    if "fun requireCaptcha(" not in code:
        if "uiState" in code and "captcha" in code:
            additions.append('''    fun requireCaptcha() {
        captchaRequired = true
        captchaRefreshRequest += 1
        uiState = uiState.copy(captcha = "")
    }''')
        else:
            additions.append(f'''    fun requireCaptcha() {{
        captchaRequired = true
        captchaRefreshRequest += 1
        {captcha_value_expr} = ""
    }}''')
    if "fun clearCaptcha(" not in code:
        if "uiState" in code and "captcha" in code:
            additions.append('''    fun clearCaptcha() {
        uiState = uiState.copy(captcha = "")
    }''')
        else:
            additions.append(f'''    fun clearCaptcha() {{
        {captcha_value_expr} = ""
    }}''')
    if "fun onCaptchaLoaded(" not in code:
        additions.append('''    fun onCaptchaLoaded(bytes: ByteArray) {
        captchaImageBytes = bytes
    }''')
    if "fun requestCaptchaRefresh(" not in code:
        additions.append(f'''    fun requestCaptchaRefresh() {{
        captchaRefreshRequest += 1
        {captcha_value_expr} = ""
    }}''')
    if not additions:
        return False
    snippet = "\n\n" + "\n\n".join(additions) + "\n"
    code = code[:insert_index].rstrip() + snippet + code[insert_index:]
    code = fix_kotlin_mutable_state_usage(code)
    vm_path.write_text(code, encoding="utf-8")
    return True


def ensure_permissions_content_binding_methods(path: Path, function_name: str, screen_code: str) -> bool:
    """Fill the existing permissionHtml state; rendering owns contentRendered."""
    vm_path = view_model_file_for_screen(path, function_name, screen_code)
    if not vm_path.exists():
        raise ValueError("Permissions content binding requires its existing ViewModel")
    source = vm_path.read_text(encoding="utf-8")
    for field in ("permissionHtml", "loading", "errorMessage", "contentRendered", "hasReadToBottom"):
        if not re.search(rf"\bvar\s+{field}\b", source):
            raise ValueError(f"Permissions content binding requires owned state: {field}")
    methods = {
        "onPermissionContentLoaded": '''    fun onPermissionContentLoaded(value: String) {
        if (permissionHtml != value) {
            contentRendered = false
            hasReadToBottom = false
        }
        permissionHtml = value
        loading = false
        errorMessage = null
    }''',
        "onPermissionContentFailed": '''    fun onPermissionContentFailed(message: String) {
        loading = false
        errorMessage = message
    }''',
    }
    additions = [body for name, body in methods.items() if not re.search(rf"\bfun\s+{name}\s*\(", source)]
    if not additions:
        return False
    closing = source.rfind("}")
    if closing < 0:
        raise ValueError("Permissions ViewModel requires a class body")
    vm_path.write_text(source[:closing].rstrip() + "\n\n" + "\n\n".join(additions) + "\n" + source[closing:], encoding="utf-8")
    return True


def ensure_permission_binding_methods(path: Path, function_name: str, screen_code: str = "") -> bool:
    """补齐权限声明页 API 内容渲染和 Agree 启用所需状态。"""
    vm_path = view_model_file_for_screen(path, function_name, screen_code)
    if not vm_path.exists():
        screen_code = path.read_text(encoding="utf-8", errors="ignore")
        package_match = re.search(r"^\s*package\s+([\w.]+)", screen_code, flags=re.MULTILINE)
        package_name = package_match.group(1) if package_match else ""
        vm_code = f'''package {package_name}

import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.setValue
import androidx.lifecycle.ViewModel

class PermissionViewModel : ViewModel() {{
    var permissionContent by mutableStateOf("")
        private set

    var contentLoaded by mutableStateOf(false)
        private set

    var agreeEnabled by mutableStateOf(false)
        private set

    fun onPermissionContentLoaded(value: String) {{
        permissionContent = value
        contentLoaded = true
    }}

    fun enableAgree() {{
        agreeEnabled = true
    }}
}}
'''
        vm_path.write_text(vm_code, encoding="utf-8")
        return True
    code = vm_path.read_text(encoding="utf-8", errors="ignore")
    original = code
    code = add_kotlin_import(code, "import androidx.compose.runtime.getValue")
    code = add_kotlin_import(code, "import androidx.compose.runtime.mutableStateOf")
    code = add_kotlin_import(code, "import androidx.compose.runtime.setValue")
    code = re.sub(r"class\s+PermissionViewModel\s*:\s*ViewModel\(\)\s*$", "class PermissionViewModel : ViewModel() {\n}", code)
    if "fun onPermissionContentLoaded(" not in code:
        insert_index = code.rfind("}")
        if insert_index < 0:
            return False
        additions = []
        if "permissionContent" not in code:
            additions.append('''    var permissionContent by mutableStateOf("")
        private set''')
        if "contentLoaded" not in code:
            additions.append('''    var contentLoaded by mutableStateOf(false)
        private set''')
        if "agreeEnabled" not in code:
            additions.append('''    var agreeEnabled by mutableStateOf(false)
        private set''')
        additions.append('''    fun onPermissionContentLoaded(value: String) {
        permissionContent = value
        contentLoaded = true
    }''')
        if "fun enableAgree(" not in code:
            additions.append('''    fun enableAgree() {
        agreeEnabled = true
    }''')
        snippet = "\n\n" + "\n\n".join(additions) + "\n"
        code = code[:insert_index].rstrip() + snippet + code[insert_index:]
    if re.search(r"\b(?:var|val)\s+isAgreeEnabled\b", code):
        code = re.sub(r'^[ \t]*var agreeEnabled by mutableStateOf\(false\)\n[ \t]*private set\n?', '', code, flags=re.MULTILINE)
        code = re.sub(r"\bagreeEnabled\b", "isAgreeEnabled", code)
    if code != original:
        vm_path.write_text(code, encoding="utf-8")
        return True
    return False


def replace_permission_scroll_content(code: str, content_block: str) -> Tuple[str, bool]:
    """将权限声明可滚动正文区域替换为接口返回 HTML 的富文本渲染。"""
    scroll_index = code.find("verticalScroll(permissionScrollState)")
    if scroll_index < 0:
        scroll_index = code.find("verticalScroll(rememberScrollState())")
    if scroll_index < 0:
        return code, False

    call_index = code.rfind("Column(", 0, scroll_index)
    if call_index < 0:
        return code, False
    paren_index = code.find("(", call_index)
    paren_close = find_matching_delimiter(code, paren_index, "(", ")")
    if paren_close < 0:
        return code, False
    brace_open = code.find("{", paren_close)
    if brace_open < 0:
        return code, False
    brace_close = find_matching_brace(code, brace_open)
    if brace_close < 0:
        return code, False

    line_start = code.rfind("\n", 0, brace_open) + 1
    base_indent = re.match(r"[ \t]*", code[line_start:brace_open]).group(0)
    child_indent = base_indent + "    "
    replacement = "\n" + child_indent + content_block + "\n" + base_indent
    return code[:brace_open + 1] + replacement + code[brace_close:], True


def add_permission_agree_enabled(code: str) -> Tuple[str, bool]:
    """给 Permission 页 Agree 主按钮添加 enabled=vm.agreeEnabled，避免插入到嵌套调用参数中。"""
    for call_name in ["PrimaryPillButton", "PrimaryPill", "PrimaryButton", "Button"]:
      for call_start, call_end in iter_kotlin_call_blocks(code, call_name):
        block = code[call_start:call_end]
        if '"Agree"' not in block or "enabled =" in block:
            continue
        paren_start = code.find("(", call_start, call_end)
        paren_close = find_matching_delimiter(code, paren_start, "(", ")")
        if paren_start < 0 or paren_close < 0 or paren_close > call_end:
            continue
        insert = ", enabled = vm.agreeEnabled"
        return code[:paren_close] + insert + code[paren_close:], True
    return code, False


def apply_permission_accept_persistence(code: str, package_name: str) -> Tuple[str, bool]:
    """Compatibility seam; page-model completion owns acceptance persistence."""
    # Business completion attaches persistence to the existing page model after
    # navigation rewrites; never replace callbacks based on translated labels.
    return code, False


def apply_permission_screen_state(code: str) -> Tuple[str, bool]:
    """把权限声明页静态占位内容改为可由 API 更新的状态渲染。"""
    original = code
    vm_class = screen_view_model_class_name(code, "PermissionScreen")
    if vm_class:
        # The binding methods are installed on the Screen's actual parameter type.
        code = re.sub(r"val vm:\s*PermissionViewModel\s*=\s*viewModel\(\)", "val vm = viewModel", code)
        if "val vm = viewModel" not in code:
            code, _ = insert_after_function_open(code, "PermissionScreen", "    val vm = viewModel")
    else:
        code = code.replace("viewModel<PermissionViewModel>()", "val vm: PermissionViewModel = viewModel()")
        if "val vm: PermissionViewModel = viewModel()" not in code:
            code = add_kotlin_import(code, "import androidx.lifecycle.viewmodel.compose.viewModel")
            code, _ = insert_after_function_open(code, "PermissionScreen", "    val vm: PermissionViewModel = viewModel()")
    scroll_match = re.search(r"\bverticalScroll\(\s*([A-Za-z_]\w*)\s*\)", code)
    if scroll_match and scroll_match[1] != "permissionScrollState":
        code = re.sub(r"\b" + re.escape(scroll_match[1]) + r"\b", "permissionScrollState", code)
    code = code.replace("verticalScroll(rememberScrollState())", "verticalScroll(permissionScrollState)")
    if "val permissionScrollState = rememberScrollState()" not in code:
        code, _ = insert_after_view_model_or_function_open(code, "PermissionScreen", "    val permissionScrollState = rememberScrollState()")
    if "LaunchedEffect(vm.contentLoaded)" not in code and "val permissionScrollState = rememberScrollState()" in code:
        snippet = '''    LaunchedEffect(vm.contentLoaded) {
        if (vm.contentLoaded) {
            kotlinx.coroutines.delay(3000)
            vm.enableAgree()
        }
    }
    LaunchedEffect(permissionScrollState.value, permissionScrollState.maxValue) {
        if (permissionScrollState.maxValue > 0 && permissionScrollState.value >= permissionScrollState.maxValue) {
            vm.enableAgree()
        }
    }'''
        code, _ = insert_after_text(code, "val permissionScrollState = rememberScrollState()", snippet)
    placeholder_block = '''repeat(5) {
                Text(text = "XXXXXXXXXXXXXXXXXXXXXXXXXXXXXXXXXXXXXXXXXXXX\nXXXXXXXXXXXXXXXXXXXXXXXXXXXXXXXXXXXXXXXXXXXX\nXXXXXXXXXXXXXXXXXXXXXXXXXXXXXXXXXXXXX", color = Color(0xFFB5BDCC), fontSize = 21.sp, lineHeight = 31.sp, fontWeight = FontWeight.Medium)
                Spacer(modifier = Modifier.height(34.dp))
            }'''
    content_block = 'Text(text = htmlToAnnotatedString(vm.permissionContent), color = Color(0xFFB5BDCC), fontSize = 21.sp, lineHeight = 31.sp, fontWeight = FontWeight.Medium)'
    code, replaced_scroll_content = replace_permission_scroll_content(code, content_block)
    code = code.replace(placeholder_block, content_block)
    if not replaced_scroll_content and "repeat(5)" in code and "XXXXXXXXXXXXXXXXXXXXXXXXXXXXXXXXXXXXXXXXXXXX" in code:
        repeat_index = code.find("repeat(5)")
        repeat_open = code.find("{", repeat_index)
        repeat_close = find_matching_brace(code, repeat_open)
        if repeat_open >= 0 and repeat_close >= 0:
            indent_start = code.rfind("\n", 0, repeat_index) + 1
            indent = code[indent_start:repeat_index]
            code = code[:indent_start] + indent + content_block + code[repeat_close + 1:]
    if not replaced_scroll_content and "htmlToAnnotatedString(vm.permissionContent" not in code:
        repeat_match = re.search(r"\n([ \t]*)repeat\(\d+\)\s*\{", code)
        if repeat_match:
            repeat_index = repeat_match.start()
            repeat_open = code.find("{", repeat_match.start())
            repeat_close = find_matching_brace(code, repeat_open)
            if repeat_open >= 0 and repeat_close >= 0:
                block = code[repeat_index:repeat_close + 1]
                if "Permission" in block or "XXXX" in block:
                    indent = repeat_match.group(1)
                    code = code[:repeat_index] + "\n" + indent + content_block + code[repeat_close + 1:]
    if replaced_scroll_content and not re.search(r"\bPermissionSection\s*\(", code[:code.find("private fun PermissionSection")] if "private fun PermissionSection" in code else code):
        helper = re.search(r"@Composable\s+private\s+fun\s+PermissionSection\s*\(", code)
        if helper:
            opening = code.find("{", helper.end())
            closing = find_matching_brace(code, opening)
            if closing >= 0:
                code = code[:helper.start()] + code[closing + 1:]
    code = code.replace(
        "Button(onClick = { navController.popBackStack() }",
        "Button(onClick = { (bindingContext as? android.app.Activity)?.finish() }",
    )
    code = re.sub(
        r'Button\(onClick = \{ navController\.navigate\((Routes|AppRoutes)\.HOME\) \},\s*modifier',
        r'Button(onClick = { navController.navigate(\1.HOME) }, enabled = vm.agreeEnabled, modifier',
        code,
    )
    code = re.sub(
        r'PrimaryPillButton\(text = "Disagree", onClick = \{[^}]*\}',
        'PrimaryPillButton(text = "Disagree", onClick = { (bindingContext as? android.app.Activity)?.finish() }',
        code,
    )
    if 'PrimaryPillButton(text = "Agree"' in code and 'enabled = vm.agreeEnabled' not in code:
        code, _ = add_permission_agree_enabled(code)
    if 'PrimaryPill("Agree"' in code and 'enabled = vm.agreeEnabled' not in code:
        code, _ = add_permission_agree_enabled(code)
    code = code.replace(
        "navController.navigate(AppRoutes.Home, enabled = vm.agreeEnabled)",
        "navController.navigate(AppRoutes.Home)",
    )
    code = code.replace(
        "modifier = Modifier.weight(1f, enabled = vm.agreeEnabled)",
        "modifier = Modifier.weight(1f), enabled = vm.agreeEnabled",
    )
    code = re.sub(
        r'PrimaryButton\(text = "Disagree", onClick = \{[^}]*\}',
        'PrimaryButton(text = "Disagree", onClick = { (bindingContext as? android.app.Activity)?.finish() }',
        code,
    )
    code = re.sub(
        r'PrimaryButton\(text = "Agree", onClick = \{ navController\.navigate\(AppRoutes\.MOBILE_INPUT\) \}',
        'PrimaryButton(text = "Agree", onClick = { navController.navigate(AppRoutes.MOBILE_INPUT) }, enabled = vm.agreeEnabled',
        code,
    )
    return code, code != original


def apply_callback_host_session_routing(project_dir: Path, package_name: str) -> List[str]:
    """Bridge confirmed host consent/session decisions to persistent integration state."""
    changed = []
    for root in ('java', 'kotlin'):
        for path in (project_dir / 'app/src/main' / root).rglob('*.kt'):
            code = path.read_text(encoding='utf-8')
            if 'SplashScreen(viewModel = vm, onComplete = {' not in code or 'val context = LocalContext.current' not in code:
                continue
            updated = code.replace('!consent.getBoolean("accepted", false)',
                                   '!AppBindingPersistentStore.isPermissionAccepted(context)')
            updated = updated.replace('sessionStore.validSession', 'AppBindingPersistentStore.isLoggedIn(context)')
            updated = updated.replace('if (consent.edit().putBoolean("accepted", true).commit()) {',
                'AppBindingPersistentStore.markPermissionAccepted(context)\n                                if (AppBindingPersistentStore.isPermissionAccepted(context)) {')
            if updated != code:
                updated = add_kotlin_import(updated, f'import {package_name}.integration.api.AppBindingPersistentStore')
                path.write_text(updated, encoding='utf-8')
                changed.append(str(path))
    return changed


def apply_splash_first_launch_routing(project_dir: Path, package_name: str) -> List[str]:
    """让 Splash 根据权限确认标记和登录态决定首屏路由。"""
    changed: List[str] = apply_callback_host_session_routing(project_dir, package_name)
    roots = [project_dir / "app/src/main/java", project_dir / "app/src/main/kotlin"]
    for root in roots:
        if not root.exists():
            continue
        for path in root.rglob("SplashScreen.kt"):
            code = path.read_text(encoding="utf-8", errors="ignore")
            original = code
            function = re.search(r"fun\s+SplashScreen\s*\(", code)
            if function:
                opening = code.index("(", function.start())
                closing = find_matching_delimiter(code, opening, "(", ")")
                signature = code[opening + 1:closing] if closing >= 0 else ""
                if re.search(r"onComplete\s*:\s*\(\)\s*->\s*Unit", signature) and not re.search(r"\bnavController\s*:", signature):
                    continue
            code = add_kotlin_import(code, "import androidx.compose.ui.platform.LocalContext")
            code = add_kotlin_import(code, "import kotlinx.coroutines.delay")
            code = add_kotlin_import(code, f"import {package_name}.integration.api.AppBindingPersistentStore")
            if "val bindingContext = LocalContext.current" not in code:
                code, _ = insert_after_function_open(code, "SplashScreen", "    val bindingContext = LocalContext.current")
            replacement = '''LaunchedEffect(Unit) {
        delay(900)
        val targetRoute = when {
            !AppBindingPersistentStore.isPermissionAccepted(bindingContext) -> AppRoutes.Permission
            AppBindingPersistentStore.isLoggedIn(bindingContext) -> AppRoutes.Home
            else -> AppRoutes.MobileInput
        }
        navController.navigate(targetRoute) {
            popUpTo(0) { inclusive = true }
            launchSingleTop = true
        }
    }'''
            code = add_kotlin_import(code, f"import {package_name}.navigation.AppRoutes")
            effect_match = re.search(r"LaunchedEffect\(Unit\)\s*\{", code)
            if effect_match:
                open_index = code.find("{", effect_match.start())
                close_index = find_matching_brace(code, open_index)
                if close_index >= 0:
                    code = code[:effect_match.start()] + replacement + code[close_index + 1:]
            elif "val bindingContext = LocalContext.current" in code:
                code, _ = insert_after_text(code, "val bindingContext = LocalContext.current", "\n" + replacement)
            else:
                code, _ = insert_after_function_open(code, "SplashScreen", replacement)
            if code != original:
                path.write_text(code, encoding="utf-8")
                changed.append(str(path))
    return changed


def wrap_simple_navigate_with_clear_stack(code: str, route_exprs: List[str]) -> Tuple[str, bool]:
    """把指定目标的简单 navController.navigate(...) 包装为清空 back stack 的跳转。"""
    original = code
    for expr in route_exprs:
        escaped = re.escape(expr)
        code = re.sub(
            rf"navController\.navigate\({escaped}\)(?!\s*\{{)",
            clear_back_stack_navigation_call(expr),
            code,
        )
    return code, code != original


def normalize_clear_stack_navigate_blocks(code: str, route_exprs: List[str]) -> Tuple[str, bool]:
    """修正已有 navigate block，确保使用 popUpTo(0) 且设置 launchSingleTop。"""
    original = code
    for expr in route_exprs:
        search_start = 0
        prefix = f"navController.navigate({expr})"
        while True:
            index = code.find(prefix, search_start)
            if index < 0:
                break
            block_open = index + len(prefix)
            while block_open < len(code) and code[block_open].isspace():
                block_open += 1
            if block_open >= len(code) or code[block_open] != "{":
                search_start = index + len(prefix)
                continue
            block_close = find_matching_brace(code, block_open)
            if block_close < 0:
                search_start = index + len(prefix)
                continue
            block = code[block_open:block_close + 1]
            updated = re.sub(r'popUpTo\([^)]*\)\s*\{\s*inclusive\s*=\s*true\s*\}', 'popUpTo(0) { inclusive = true }', block)
            if "popUpTo(0)" not in updated:
                updated = updated[:-1].rstrip() + "\n        popUpTo(0) { inclusive = true }\n    }"
            if "launchSingleTop" not in updated:
                updated = updated[:-1].rstrip() + "\n        launchSingleTop = true\n    }"
            code = code[:block_open] + updated + code[block_close + 1:]
            search_start = block_open + len(updated)
    return code, code != original


def apply_compose_back_stack_clear_fallbacks(project_dir: Path, package_name: str) -> List[str]:
    """兜底修复关键流程导航栈：启动/权限/登录/注册成功后禁止回退到旧页面。"""
    changed: List[str] = []
    screen_files = screen_file_by_name(project_dir)
    route_exprs_by_screen = {
        "splash": ["targetRoute", "AppRoutes.Permission", "AppRoutes.PERMISSION", "AppRoutes.MobileInput", "AppRoutes.MOBILE_INPUT", "AppRoutes.Home", "AppRoutes.HOME", '"permission"', '"mobile_input"', '"home"'],
        "permission": ["AppRoutes.MobileInput", "AppRoutes.MOBILE_INPUT", "AppRoutes.Home", "AppRoutes.HOME", '"mobile_input"', '"home"'],
        "login_by_otp": ["AppRoutes.Home", "AppRoutes.HOME", '"home"'],
        "login_by_password": ["AppRoutes.Home", "AppRoutes.HOME", '"home"'],
        "register_set_password": ["AppRoutes.Home", "AppRoutes.HOME", '"home"'],
    }
    for screen, route_exprs in route_exprs_by_screen.items():
        path = screen_files.get(screen)
        if not path or not path.exists():
            continue
        code = path.read_text(encoding="utf-8", errors="ignore")
        original = code
        if screen == "register_set_password":
            code = re.sub(r'navController\.navigate\("kyc"\)', 'navController.navigate("home")', code)
            code = re.sub(r'navController\.navigate\(AppRoutes\.(?:Kyc|KYC)\)', 'navController.navigate(AppRoutes.Home)', code)
        code, _ = wrap_simple_navigate_with_clear_stack(code, route_exprs)
        code, _ = normalize_clear_stack_navigate_blocks(code, route_exprs)
        if code != original:
            path.write_text(code, encoding="utf-8")
            changed.append(str(path))
    return changed


def apply_login_password_captcha_state(code: str, model_var: Optional[str]) -> Tuple[str, bool]:
    """把密码登录页图形验证码区域改为按 captchaRequired 条件显示。"""
    return code, False


def apply_login_password_runtime_wiring(code: str, package_name: str, model_var: Optional[str]) -> Tuple[str, bool]:
    """把密码登录页的验证码图片、刷新触发和文本跳转改为确定性实现。"""
    model = model_var or "vm"
    original = code

    if "BitmapFactory.decodeByteArray" not in code:
        code = add_kotlin_import(code, "import android.graphics.BitmapFactory")
    code = add_kotlin_import(code, "import androidx.compose.foundation.Image")
    code = add_kotlin_import(code, "import androidx.compose.foundation.background")
    code = add_kotlin_import(code, "import androidx.compose.foundation.clickable")
    code = add_kotlin_import(code, "import androidx.compose.foundation.layout.Box")
    code = add_kotlin_import(code, "import androidx.compose.foundation.layout.Row")
    code = add_kotlin_import(code, "import androidx.compose.foundation.layout.Spacer")
    code = add_kotlin_import(code, "import androidx.compose.foundation.layout.fillMaxWidth")
    code = add_kotlin_import(code, "import androidx.compose.foundation.layout.height")
    code = add_kotlin_import(code, "import androidx.compose.foundation.layout.padding")
    code = add_kotlin_import(code, "import androidx.compose.foundation.layout.size")
    code = add_kotlin_import(code, "import androidx.compose.foundation.shape.RoundedCornerShape")
    code = add_kotlin_import(code, "import androidx.compose.material3.OutlinedTextField")
    code = add_kotlin_import(code, "import androidx.compose.material3.Text")
    code = add_kotlin_import(code, "import androidx.compose.runtime.LaunchedEffect")
    code = add_kotlin_import(code, "import androidx.compose.runtime.getValue")
    code = add_kotlin_import(code, "import androidx.compose.runtime.mutableStateOf")
    code = add_kotlin_import(code, "import androidx.compose.runtime.remember")
    code = add_kotlin_import(code, "import androidx.compose.runtime.setValue")
    code = add_kotlin_import(code, "import androidx.compose.ui.Alignment")
    code = add_kotlin_import(code, "import androidx.compose.ui.Modifier")
    code = add_kotlin_import(code, "import androidx.compose.ui.draw.clip")
    code = add_kotlin_import(code, "import androidx.compose.ui.graphics.Color")
    code = add_kotlin_import(code, "import androidx.compose.ui.unit.dp")
    code = add_kotlin_import(code, "import androidx.compose.ui.unit.sp")
    if "asImageBitmap" not in code:
        code = add_kotlin_import(code, "import androidx.compose.ui.graphics.asImageBitmap")
    code = add_kotlin_import(code, f"import {package_name}.navigation.AppRoutes")
    code = add_kotlin_import(code, f"import {package_name}.integration.api.AppBindingFlowStore")

    if not model_var and "captchaRequired" not in code:
        state_snippet = '''
    var captchaRequired by remember { mutableStateOf(false) }
    var captchaImageBytes by remember { mutableStateOf<ByteArray?>(null) }
    var captchaRefreshRequest by remember { mutableStateOf(0) }
'''
        anchor = re.search(r"\n\s*(?:var|val)\s+captcha\s+by\s+remember\s*\{[^\n]*\}", code)
        if not anchor:
            anchor = re.search(r"\n\s*(?:var|val)\s+password\s+by\s+remember\s*\{[^\n]*\}", code)
        if anchor:
            code = code[:anchor.end()] + state_snippet.rstrip("\n") + code[anchor.end():]
        else:
            code, _ = insert_after_function_open(code, "LoginByPasswordScreen", state_snippet.rstrip("\n"))

    captcha_required_expr = f"{model}.captchaRequired" if model_var else "captchaRequired"
    captcha_refresh_expr = f"{model}.captchaRefreshRequest" if model_var else "captchaRefreshRequest"
    captcha_image_expr = f"{model}.captchaImageBytes" if model_var else "captchaImageBytes"
    captcha_refresh_action = f"{model}.requestCaptchaRefresh()" if model_var else 'captchaRefreshRequest += 1; captcha = ""'

    if f"LaunchedEffect({captcha_refresh_expr})" not in code and "rememberAppApiBindingSlots" in code:
        anchor = re.search(r"\n\s*val\s+captcha\s+by\s+[^\n]+", code)
        if not anchor:
            anchor = re.search(r"\n\s*val\s+password\s+by\s+[^\n]+", code)
        effect = f'''
    LaunchedEffect({captcha_refresh_expr}) {{
        if ({captcha_refresh_expr} > 0) {{
            apiBindings.loginByPasswordRefreshCaptchaButtonOnClick()
        }}
    }}'''
        if anchor:
            code = code[:anchor.end()] + effect + code[anchor.end():]
        else:
            column_anchor = re.search(r"\n\s*Column\s*\(", code)
            if column_anchor:
                code = code[:column_anchor.start()] + effect + code[column_anchor.start():]

    captcha_value = "captcha" if re.search(r"\b(?:var|val)\s+captcha\s+by\b", code) else f"{model}.captcha"
    if model_var:
        captcha_setter = f"{model}::setCaptcha" if f"fun setCaptcha" in code or f"{model}::setCaptcha" in code else f"{{ {model}.captcha = it.take(4) }}"
    else:
        captcha_setter = "{ captcha = it.take(4) }"

    captcha_block = f'''            if ({captcha_required_expr}) {{
                Spacer(Modifier.height(26.dp))
                Text("Captcha img", color = Color(0xFFA8B9AD), fontSize = 14.sp)
                Spacer(Modifier.height(8.dp))
                Row(
                    modifier = Modifier.fillMaxWidth(),
                    verticalAlignment = Alignment.CenterVertically
                ) {{
                    OutlinedTextField(
                    value = {captcha_value},
                    onValueChange = {captcha_setter},
                    modifier = Modifier.weight(1f),
                    trailingIcon = {{
                        Row(
                            verticalAlignment = Alignment.CenterVertically,
                            modifier = Modifier.clickable {{ {captcha_refresh_action} }}
                        ) {{
                            val captchaBytes = {captcha_image_expr}
                            val captchaBitmap = remember(captchaBytes) {{
                                captchaBytes?.takeIf {{ it.isNotEmpty() }}?.let {{ bytes ->
                                    BitmapFactory.decodeByteArray(bytes, 0, bytes.size)
                                }}
                            }}
                            if (captchaBitmap != null) {{
                                Image(
                                    bitmap = captchaBitmap.asImageBitmap(),
                                    contentDescription = "Captcha",
                                    modifier = Modifier
                                        .size(96.dp, 36.dp)
                                        .clip(RoundedCornerShape(6.dp))
                                        .background(Color.White)
                                )
                            }} else {{
                                Box(
                                    Modifier
                                        .size(96.dp, 36.dp)
                                        .clip(RoundedCornerShape(6.dp))
                                        .background(Color.White)
                                )
                            }}
                            Text(
                                "↻",
                                color = Color(0xFF7D9686),
                                fontSize = 26.sp,
                                modifier = Modifier.padding(horizontal = 8.dp)
                            )
                        }}
                    }}
                )
                }}
                Spacer(Modifier.height(28.dp))
            }}'''
    commented_pattern = re.compile(
        r'''\n\s*//\s*AuthField\("Captcha img"[\s\S]*?\)\s*\n\s*//\s*Spacer\(Modifier\.height\(28\.dp\)\)'''
    )
    if commented_pattern.search(code):
        code = commented_pattern.sub("\n" + captcha_block, code, count=1)
    else:
        inline_pattern = re.compile(
            r'''\n\s*AuthField\("Captcha img"[\s\S]*?\}\s*\}\s*\)\s*\n\s*Spacer\(Modifier\.height\(28\.dp\)\)'''
        )
        if inline_pattern.search(code):
            code = inline_pattern.sub("\n" + captcha_block, code, count=1)
        else:
            generated_compose_pattern = re.compile(
                r'''\n\s*Text\("Captcha img"[\s\S]*?(?=\n\s*Row\(modifier\s*=\s*Modifier\.fillMaxWidth\(\),\s*horizontalArrangement\s*=\s*Arrangement\.SpaceBetween\))'''
            )
            if generated_compose_pattern.search(code):
                code = generated_compose_pattern.sub("\n" + captcha_block + "\n", code, count=1)
    if f"if ({captcha_required_expr})" not in code and "AuthField(\n                \"Password\"" in code:
        password_match = re.search(r"\n\s*AuthField\(\n\s*\"Password\"[\s\S]*?\n\s*\}\)", code)
        if password_match:
            code = code[:password_match.end()] + "\n" + captcha_block + code[password_match.end():]

    code = re.sub(
        rf'''(?m)(\n\s*)if\s*\(\s*{re.escape(captcha_required_expr)}\s*\)\s*\{{\s*\n\s*Spacer\(Modifier\.height\(26\.dp\)\)\s*\n\s*if\s*\(\s*{re.escape(captcha_required_expr)}\s*\)\s*\{{''',
        rf'''\1if ({captcha_required_expr}) {{''',
        code,
        count=1,
    )

    reset_route = 'AppRoutes.resetPasswordOtp(mobile = mobile ?: AppBindingFlowStore.string("mobile"))'
    otp_route = 'AppRoutes.loginByOtp(mobile = mobile ?: AppBindingFlowStore.string("mobile"))'
    code = re.sub(r'''navController\.navigate\(Routes\.ResetPasswordOtp\)''', f'''navController.navigate({reset_route})''', code)
    code = re.sub(r'''navController\.navigate\("reset_password_otp"\)''', f'''navController.navigate({reset_route})''', code)
    code = re.sub(r'''navController\.navigate\("login_by_otp"\)''', f'''navController.navigate({otp_route})''', code)
    code = re.sub(
        r'''Text\("Forgot password\?",\s*color\s*=\s*AppColors\.Blue,\s*fontSize\s*=\s*18\.sp,\s*modifier\s*=\s*Modifier\.weight\(1f\)\.padding\(4\.dp\)\)''',
        f'''Text("Forgot password?", color = AppColors.Blue, fontSize = 18.sp, modifier = Modifier.weight(1f).padding(4.dp).clickable {{ navController.navigate({reset_route}) }})''',
        code,
        count=1,
    )
    code = re.sub(
        r'''Text\("Login by OTP",\s*color\s*=\s*AppColors\.Blue,\s*fontSize\s*=\s*18\.sp,\s*modifier\s*=\s*Modifier\.padding\(4\.dp\)\)''',
        f'''Text("Login by OTP", color = AppColors.Blue, fontSize = 18.sp, modifier = Modifier.padding(4.dp).clickable {{ navController.navigate({otp_route}) }})''',
        code,
        count=1,
    )
    code = re.sub(
        r'''\n\s*// TODO\(binding-slot\): login_by_password\.refresh_captcha_button\.onClick\n\s*// Wire this UI event to: apiBindings\.loginByPasswordRefreshCaptchaButtonOnClick\(\)\n?''',
        "\n",
        code,
    )
    return code, code != original


def apply_login_otp_password_link(code: str, package_name: str) -> Tuple[str, bool]:
    """把 OTP 登录页 Password Login 文本明确接到密码登录路由并透传手机号。"""
    original = code
    if "Password Login" not in code:
        return code, False
    code = add_kotlin_import(code, f"import {package_name}.navigation.AppRoutes")
    code = add_kotlin_import(code, f"import {package_name}.integration.api.AppBindingFlowStore")
    code = code.replace(
        "{ navController.navigate(Routes.LoginByPassword) }",
        "{ navController.navigate(AppRoutes.loginByPassword(mobile = mobile ?: AppBindingFlowStore.string(\"mobile\"))) }",
    )
    code = code.replace(
        "color = AppColors.TextDim,\n                fontSize = 18.sp,\n                modifier = Modifier\n                    .padding(8.dp)\n                    .clickable(onClick = onPassword)",
        "color = AppColors.Blue,\n                fontSize = 18.sp,\n                modifier = Modifier\n                    .padding(8.dp)\n                    .clickable(onClick = onPassword)",
    )
    code = code.replace(
        "color = AppColors.TextDim, fontSize = 18.sp, modifier = Modifier.padding(8.dp).then(Modifier)",
        "color = AppColors.Blue, fontSize = 18.sp, modifier = Modifier.padding(8.dp).clickable(onClick = onPassword)",
    )
    code = code.replace(
        "color = AppColors.Blue, fontSize = 18.sp, modifier = Modifier.padding(8.dp).then(Modifier)",
        "color = AppColors.Blue, fontSize = 18.sp, modifier = Modifier.padding(8.dp).clickable(onClick = onPassword)",
    )
    return code, code != original


def replace_otp_effect(code: str, slot_call: str, model_var: str) -> Tuple[str, bool]:
    """把 AI 生成的 OTP 假成功跳转替换为绑定 slot 调用。"""
    anchors = [
        f"LaunchedEffect({model_var}.otpCode)",
        f"LaunchedEffect({model_var}.otpCode.value)",
        f"LaunchedEffect({model_var}.uiState.otpCode)",
        "LaunchedEffect(otp)",
        "LaunchedEffect(state.otpCode)",
    ]
    anchor = next((item for item in anchors if item in code), "")
    index = code.find(anchor) if anchor else -1
    if index < 0:
        return code, False
    open_index = code.find("{", index)
    if open_index < 0:
        return code, False
    close_index = find_matching_brace(code, open_index)
    if close_index < 0:
        return code, False
    if anchor == "LaunchedEffect(state.otpCode)":
        otp_expr = "state.otpCode"
    elif anchor == "LaunchedEffect(otp)":
        otp_expr = "otp"
    else:
        otp_expr = kotlin_model_value_expr(code, model_var, "otpCode")
    replacement = f'''LaunchedEffect({otp_expr}) {{
        if ({otp_expr}.length == 4) {{
            apiBindings.{slot_call}()
        }}
    }}'''
    return code[:index] + replacement + code[close_index + 1:], True


def replace_otp_input_fake_navigation(code: str, slot_call: str, model_var: str) -> Tuple[str, bool]:
    """替换 OTP 输入框 onValueChange 中的假成功跳转为 API 绑定调用。"""
    otp_expr = kotlin_model_value_expr(code, model_var, "otpCode")
    for call_index, call_end in iter_kotlin_call_blocks(code, "AppInput"):
        block = code[call_index:call_end]
        if "otp" not in block.lower() and "OTP" not in block:
            continue
        if "onValueChange" not in block:
            continue
        if_match = re.search(rf"if\s*\(\s*{re.escape(otp_expr)}\.length\s*==\s*4\s*\)", block)
        if not if_match:
            continue
        nav_index = block.find("navController.navigate", if_match.end())
        if nav_index < 0:
            continue
        nav_args_open = block.find("(", nav_index)
        nav_args_close = find_matching_delimiter(block, nav_args_open, "(", ")")
        if nav_args_close < 0:
            continue
        updated_block = (
            block[:if_match.start()]
            + f"if ({otp_expr}.length == 4) apiBindings.{slot_call}()"
            + block[nav_args_close + 1:]
        )
        return code[:call_index] + updated_block + code[call_end:], True
    return code, False


def otp_value_expr_from_block(code: str, block: str, model_var: Optional[str]) -> Tuple[str, str]:
    """根据 OTP 输入框 block 推断更新语句和长度判断表达式。"""
    value_match = re.search(r"value\s*=\s*([^,\n)]+)", block)
    value_expr = value_match.group(1).strip() if value_match else "otp"
    if model_var and re.search(rf"\b{re.escape(model_var)}\.updateOtp\s*\(", block):
        return f"{model_var}.updateOtp(it)", value_expr
    if model_var and f"{model_var}::updateOtp" in block:
        return f"{model_var}.updateOtp(it)", kotlin_model_value_expr(code, model_var, "otpCode")
    if model_var and re.search(rf"\b{re.escape(model_var)}\.otp\b", value_expr):
        if re.search(rf"\bfun\s+updateOtp\s*\(", code) or f"{model_var}::updateOtp" in code:
            return f"{model_var}.updateOtp(it)", kotlin_model_value_expr(code, model_var, "otpCode")
        return f"{model_var}.otp = it.filter(Char::isDigit).take(4)", kotlin_model_value_expr(code, model_var, "otpCode")
    if "otp" in value_expr.lower():
        target = value_expr
        return f"{target} = it.filter(Char::isDigit).take(4)", target
    return "otp = it.filter(Char::isDigit).take(4)", "otp"


def replace_on_value_change_argument(block: str, replacement_lambda: str) -> Tuple[str, bool]:
    """替换 Kotlin 调用块中的 onValueChange 参数。"""
    match = re.search(r"onValueChange\s*=\s*", block)
    if not match:
        return block, False
    value_start = match.end()
    while value_start < len(block) and block[value_start].isspace():
        value_start += 1
    if value_start >= len(block):
        return block, False
    if block[value_start] == "{":
        value_end = find_matching_delimiter(block, value_start, "{", "}")
        if value_end < 0:
            return block, False
        return block[:value_start] + replacement_lambda + block[value_end + 1:], True
    comma = block.find(",", value_start)
    if comma < 0:
        paren = block.rfind(")")
        comma = paren if paren >= 0 else len(block)
    return block[:value_start] + replacement_lambda + block[comma:], True


def replace_otp_outlined_text_field_on_value_change(code: str, slot_call: str, model_var: Optional[str]) -> Tuple[str, bool]:
    """把 OTP OutlinedTextField 的 onValueChange 接到 API binding。"""
    for call_index, call_end in iter_kotlin_call_blocks(code, "OutlinedTextField"):
        block = code[call_index:call_end]
        lowered = block.lower()
        if "onvaluechange" not in lowered:
            continue
        if "otp" not in lowered and "verification" not in lowered:
            continue
        if f"apiBindings.{slot_call}()" in block:
            return code, True
        update_stmt, otp_expr = otp_value_expr_from_block(code, block, model_var)
        replacement_lambda = f'''{{
                {update_stmt}
                if ({otp_expr}.length == 4) {{
                    apiBindings.{slot_call}()
                }}
            }}'''
        updated_block, changed = replace_on_value_change_argument(block, replacement_lambda)
        if changed:
            return code[:call_index] + updated_block + code[call_end:], True
    return code, False


def replace_otp_app_field_on_value_change(code: str, slot_call: str, model_var: Optional[str]) -> Tuple[str, bool]:
    """把封装组件 AppField 的 OTP 输入回调接到绑定流程。"""
    for call_index, call_end in iter_kotlin_call_blocks(code, "AppField"):
        block = code[call_index:call_end]
        lowered = block.lower()
        if "otp" not in lowered or f"apiBindings.{slot_call}()" in block:
            continue
        update_stmt, otp_expr = otp_value_expr_from_block(code, block, model_var)
        replacement_lambda = f'''{{
                {update_stmt}
                if ({otp_expr}.length == 4) {{
                    apiBindings.{slot_call}()
                }}
            }}'''
        updated_block = re.sub(
            r'''AppField\(\s*([^,]+),\s*[^,]+,''',
            lambda match: f"AppField({match.group(1)}, {replacement_lambda},",
            block,
            count=1,
        )
        if updated_block != block:
            return code[:call_index] + updated_block + code[call_end:], True
    return code, False


def wrap_resend_text_as_button(code: str, replacement_body: str) -> Tuple[str, bool]:
    """当 resend 被生成为普通 Text/stringResource 时，包装成 TextButton 触发绑定。"""
    for text_index, text_end in iter_kotlin_call_blocks(code, "Text"):
        block = code[text_index:text_end]
        lowered = block.lower()
        if "resend" not in lowered or is_inside_clickable_call(code, text_index):
            continue
        wrapped = f"TextButton(onClick = {{ {replacement_body.strip()} }}) {{ {block} }}"
        return code[:text_index] + wrapped + code[text_end:], True
    return code, False


def replace_otp_confirm_action(code: str, slot_call: str) -> Tuple[str, bool]:
    """OTP 页面如果存在 Confirm 按钮，避免其绕过 OTP API 直接导航。"""
    return replace_likely_component_onclick(code, "confirm_button", f"apiBindings.{slot_call}()")


def wire_captcha_refresh_trailing_icon(code: str, replacement_body: str) -> Tuple[str, bool]:
    """当验证码刷新图标没有明确按钮文案时，将 trailingIcon Row 包装为 clickable。"""
    if "Icons.Default.Refresh" not in code and "Icons.Filled.Refresh" not in code:
        return code, False
    marker = "trailingIcon = { Row("
    index = code.find(marker)
    if index < 0:
        return code, False
    row_start = code.find("Row(", index)
    row_args_open = code.find("(", row_start)
    row_args_close = find_matching_delimiter(code, row_args_open, "(", ")")
    if row_args_close < 0:
        return code, False
    args = code[row_args_open + 1:row_args_close]
    if "Modifier.clickable" in args:
        return code, False
    clickable_modifier = f"modifier = Modifier.clickable {{ {replacement_body.strip()} }}"
    new_args = clickable_modifier + (", " + args.strip() if args.strip() else "")
    return code[:row_args_open + 1] + new_args + code[row_args_close:], True


def fix_otp_helper_binding_scope(code: str, slot_call: str, model_var: str) -> Tuple[str, bool]:
    """修复私有 OTP helper 中误引用外层 ViewModel/apiBindings 的情况。"""
    original = code
    helper_match = re.search(r"private\s+fun\s+(\w+)\s*\(", code)
    if not helper_match:
        return code, False
    helper_name = helper_match.group(1)
    params_start = code.find("(", helper_match.start())
    params_end = find_matching_delimiter(code, params_start, "(", ")")
    if params_start < 0 or params_end < 0:
        return code, False
    body_open = code.find("{", params_end)
    body_close = find_matching_brace(code, body_open)
    if body_open < 0 or body_close < 0:
        return code, False
    helper_body = code[body_open:body_close]
    if f"apiBindings.{slot_call}()" not in helper_body:
        return code, False
    params = code[params_start + 1:params_end]
    inserted_params = ""
    if "resendCountdown" not in params:
        inserted_params += ", resendCountdown: Int"
    if "onResend" not in params:
        inserted_params += ", resendEnabled: Boolean, onResend: () -> Unit"
    if inserted_params:
        code = code[:params_end] + inserted_params + code[params_end:]
        body_open += len(inserted_params)
        body_close += len(inserted_params)
    code = re.sub(
        rf"((?:androidx\.compose\.material3\.)?TextButton)\(onClick\s*=\s*\{{\s*if \({re.escape(model_var)}\.resendCountdown == 0\) \{{\s*{re.escape(model_var)}\.resetCountdown\(\);\s*apiBindings\.{slot_call}\(\)\s*\}}\s*\}},\s*enabled\s*=\s*{re.escape(model_var)}\.resendCountdown == 0\)",
        r"\1(onClick = onResend, enabled = resendEnabled)",
        code,
    )
    for call_start, call_end in iter_kotlin_call_blocks(code, helper_name):
        if call_start >= helper_match.start():
            continue
        block = code[call_start:call_end]
        if "onResend" in block:
            continue
        paren_start = code.find("(", call_start, call_end)
        paren_close = find_matching_delimiter(code, paren_start, "(", ")")
        if paren_start < 0 or paren_close < 0:
            continue
        addition = f", resendCountdown = {model_var}.resendCountdown, resendEnabled = {model_var}.resendCountdown == 0, onResend = {{ if ({model_var}.resendCountdown == 0) {{ {model_var}.resetCountdown(); apiBindings.{slot_call}() }} }}"
        code = code[:paren_close] + addition + code[paren_close:]
        break
    code = re.sub(
        r'Text\("Resend in \d+s"',
        'Text(if (resendCountdown > 0) "Resend in ${resendCountdown}s" else "Resend"',
        code,
    )
    code = code.replace(
        f'Text(if ({model_var}.resendCountdown > 0) "Resend in ${{{model_var}.resendCountdown}}s" else "Resend"',
        'Text(if (resendCountdown > 0) "Resend in ${resendCountdown}s" else "Resend"',
    )
    return code, code != original


def fix_resend_countdown_text(code: str, model_var: Optional[str]) -> str:
    """把固定 resend 文案改为绑定 ViewModel 倒计时秒数。"""
    if model_var:
        countdown_expr = kotlin_model_value_expr(code, model_var, "resendCountdown")
    elif "resendCountdown" in code:
        countdown_expr = "resendCountdown"
    else:
        return code
    return re.sub(
        r'Text\("Resend in \d+s"',
        f'Text(if ({countdown_expr} > 0) "Resend in ${{{countdown_expr}}}s" else "Resend"',
        code,
    )


def screen_has_binding_component(bindings: List[Dict[str, Any]], screen: str, component_id: str, event: str = "") -> bool:
    """判断指定页面是否存在某个组件事件绑定。"""
    for binding in bindings:
        if str(binding.get("screen") or "") != screen:
            continue
        if str(binding.get("componentId") or "") != component_id:
            continue
        if event and str(binding.get("event") or "") != event:
            continue
        return True
    return False


def ensure_local_resend_countdown_state(code: str, function_name: str) -> Tuple[str, bool]:
    """无 ViewModel 的 OTP 页面补齐本地 resend 倒计时状态和重置函数。"""
    if "fun resetResendCountdown(" in code and "resendCountdown" in code:
        return code, False
    snippet = '''    var resendCountdown by remember { mutableStateOf(0) }
    fun resetResendCountdown() {
        resendCountdown = 60
    }
    LaunchedEffect(resendCountdown) {
        if (resendCountdown > 0) {
            kotlinx.coroutines.delay(1000)
            resendCountdown -= 1
        }
    }'''
    return insert_after_view_model_or_function_open(code, function_name, snippet)


def append_binding_todo(code: str, binding_id: str, slot_call: str) -> str:
    """无法安全定位事件时，在文件尾追加明确 TODO slot。"""
    marker = f"// TODO(binding-slot): {binding_id}"
    if marker in code:
        return code
    return code.rstrip() + f'''\n\n{marker}\n// Wire this UI event to: apiBindings.{slot_call}()\n'''


def remove_binding_todo(code: str, binding_id: str, slot_call: str) -> str:
    """事件已自动接线后，移除旧产物残留的 TODO slot。"""
    return re.sub(
        rf'''\n*\s*//\s*TODO\(binding-slot\):\s*{re.escape(binding_id)}\s*\n\s*//\s*Wire this UI event to:\s*apiBindings\.{re.escape(slot_call)}\(\)\s*\n?''',
        "\n",
        code,
        count=1,
    )


def has_real_api_binding_call(code: str, slot_call: str) -> bool:
    """判断文件中是否存在非注释的 apiBindings.slot 调用。"""
    needle = f"apiBindings.{slot_call}("
    for line in code.splitlines():
        if needle in line and not line.strip().startswith("//"):
            return True
    return False


def component_label(component_id: str) -> Optional[str]:
    """根据约定组件 id 推断当前 UI 中常见按钮文案。"""
    mapping = {
        "next_step_button": "Next step",
        "login_button": "Login",
        "register_button": "Register",
        "confirm_button": "Confirm",
        "check_credit_button": "Check my credit",
        "agree_button": "Agree",
        "resend_otp_button": "Resend",
        "refresh_captcha_button": "Refresh",
    }
    return mapping.get(str(component_id or ""))


def component_label_keywords(component_id: str) -> List[str]:
    """组件 id 到常见按钮文案关键词，用于精确文案失败后的温和兜底。"""
    mapping = {
        "next_step_button": ["next", "confirm", "continue", "submit", "proceed", "verify", "start"],
        "login_button": ["login", "log in", "sign in"],
        "register_button": ["register", "sign up", "create"],
        "confirm_button": ["confirm", "submit", "done", "ok"],
        "check_credit_button": ["check", "credit", "check my credit"],
        "agree_button": ["agree", "accept"],
        "resend_otp_button": ["resend"],
        "refresh_captcha_button": ["refresh", "captcha"],
    }
    return mapping.get(str(component_id or ""), [])


def navigation_component_labels(component_id: str, target_screen: str = "") -> List[str]:
    """纯导航组件 id 到常见文本变体。"""
    mapping = {
        "password_login_text": ["Password Login", "Login by password", "Password login"],
        "otp_login_text": ["OTP Login", "Login by OTP", "Login by otp"],
        "forgot_password_text": ["Forgot password?", "Forgot password", "Reset password"],
    }
    labels = list(mapping.get(str(component_id or ""), []))
    if target_screen:
        labels.append(upper_camel(target_screen).replace("By", " by ").replace("Otp", "OTP"))
    return [label for label in labels if label]


def kotlin_string_literals(text: str) -> List[str]:
    """提取 Kotlin 片段中的普通字符串字面量，供按钮语义匹配使用。"""
    values = []
    for match in re.finditer(r'"((?:[^"\\]|\\.)*)"', text):
        values.append(match.group(1).replace('\\"', '"'))
    return values


def replace_likely_component_onclick(code: str, component_id: str, replacement_body: str) -> Tuple[str, bool]:
    """精确文案定位失败时，按组件 id 语义替换最可能的按钮 onClick。"""
    keywords = component_label_keywords(component_id)
    if not keywords:
        return code, False
    primary_calls = ["GreenPrimaryButton", "PillAction", "PrimaryActionButton", "PrimaryPillButton", "PrimaryPill", "PrimaryButton", "Button"]
    candidates: List[Tuple[int, int, int]] = []
    for call_name in primary_calls:
        priority = 0 if call_name.startswith("Primary") else 10
        for start, end in iter_kotlin_call_blocks(code, call_name):
            block = code[start:end]
            if "onClick" not in block:
                continue
            literals = " ".join(kotlin_string_literals(block)).lower()
            score = priority
            if any(keyword in literals for keyword in keywords):
                score -= 20
            if "navController.navigate" in block:
                score -= 5
            candidates.append((score, start, end))
    if not candidates:
        return code, False
    matched = [item for item in candidates if item[0] < 0]
    pool = matched or candidates
    pool.sort(key=lambda item: (item[0], -item[1]))
    _, start, end = pool[0]
    return replace_onclick_in_range(code, start, end, replacement_body)


def screen_file_by_name(project_dir: Path) -> Dict[str, Path]:
    """扫描 APP 源码，建立 screen_name -> Screen.kt 文件路径。"""
    roots = [project_dir / "app/src/main/java", project_dir / "app/src/main/kotlin"]
    result = {}
    for root in roots:
        if not root.exists():
            continue
        for path in root.rglob("*Screen.kt"):
            text = path.read_text(encoding="utf-8", errors="ignore")
            for match in re.finditer(r"@Composable[\s\S]*?fun\s+(\w+Screen)\s*\(", text):
                screen_name = re.sub(r"(?<!^)(?=[A-Z])", "_", match.group(1)[:-len("Screen")]).lower()
                result[screen_name] = path
    return result


def apply_kotlin_compose_binding_slots(project_dir: Path, package_name: str, bindings: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
    """把生成的 slot 调用接入 Compose Screen 的 onLoad/onClick/onValueChange。"""
    screen_files = screen_file_by_name(project_dir)
    all_route_keys = route_keys_by_screen(bindings)
    reports = []
    for binding in bindings:
        binding_id = str(binding.get("id") or "")
        screen = str(binding.get("screen") or "")
        event = str(binding.get("event") or "")
        component_id = str(binding.get("componentId") or "")
        path = screen_files.get(screen)
        slot_call = kotlin_slot_method_name(binding)
        report = {
            "bindingId": binding_id,
            "screen": screen,
            "event": event,
            "componentId": component_id or None,
            "slotMethod": slot_call,
            "status": "skipped",
            "reason": None,
            "file": str(path) if path else None,
        }
        if not path:
            report["reason"] = "screen file not found"
            reports.append(report)
            continue

        code = path.read_text(encoding="utf-8")
        original = code
        function_name = screen_name_to_function_name(screen)
        route_keys = screen_route_keys(bindings, screen)
        code, _ = add_screen_route_params(code, function_name, route_keys)
        if screen == "permission":
            code = add_kotlin_import(code, f"import {package_name}.integration.api.htmlToAnnotatedString")
            ensure_permission_binding_methods(path, function_name, code)
            code, _ = apply_permission_screen_state(code)
            code, _ = apply_permission_accept_persistence(code, package_name)
        model_var = screen_view_model_variable(code, function_name)
        if is_permissions_content_binding(binding):
            ensure_permissions_content_binding_methods(path, function_name, code)
        if screen in {"profile", "personal"} and any(
                b.get("id") == f"{screen}.onLoad" and selected_origin_uri(b) == "/user/getUserFullInfo" for b in bindings):
            profile_field = ensure_profile_mobile_binding_methods(path, function_name, code)
            if profile_field:
                marker = f"    // Profile response target: {model_var}.updateProfileMobile("
                if marker not in code:
                    code, _ = insert_after_function_open(code, function_name, marker)
                code = add_kotlin_import(code, f"import {package_name}.integration.api.primaryStringValue")
        binding_source_keys = screen_binding_source_keys(bindings, screen)
        if model_var is None and binding_source_keys.get("state"):
            code, model_var, _ = ensure_default_view_model_for_binding_screen(path, code, function_name, bindings, screen)
        _, needs_binding_value_helpers, needs_binding_callbacks = screen_result_handler_code(screen, bindings, model_var, code)
        code = add_kotlin_import(code, f"import {package_name}.integration.api.rememberAppApiBindingSlots")
        if needs_binding_callbacks:
            code = add_kotlin_import(code, "import android.widget.Toast")
            code = add_kotlin_import(code, "import androidx.compose.ui.platform.LocalContext")
            code = add_kotlin_import(code, f"import {package_name}.integration.api.bindingMessage")
        if needs_binding_value_helpers:
            code = add_kotlin_import(code, f"import {package_name}.integration.api.booleanValue")
            code = add_kotlin_import(code, f"import {package_name}.integration.api.stringValue")
            code = add_kotlin_import(code, f"import {package_name}.integration.api.stepBooleanValue")
            code = add_kotlin_import(code, f"import {package_name}.integration.api.stepStringValue")
        if screen == "login_by_password":
            code = add_kotlin_import(code, f"import {package_name}.integration.api.BindingErrorPolicy")
            code = add_kotlin_import(code, f"import {package_name}.integration.api.bindingErrorCode")
            ensure_login_password_binding_methods(path, function_name, code)
            model_var = screen_view_model_variable(code, function_name)
            code, _ = apply_login_password_captcha_state(code, model_var)
            code, _ = apply_login_password_runtime_wiring(code, package_name, model_var)
        if screen == "login_by_otp":
            code, _ = apply_login_otp_password_link(code, package_name)
        if model_var and screen in {"login_by_otp", "register", "reset_password_otp"}:
            ensure_resend_countdown_reset_method(path, function_name, code)
        if not model_var and screen_has_binding_component(bindings, screen, "resend_otp_button", "onClick"):
            code = add_kotlin_import(code, "import androidx.compose.runtime.LaunchedEffect")
            code, _ = ensure_local_resend_countdown_state(code, function_name)
        if route_keys or binding_source_keys.get("state"):
            code = add_kotlin_import(code, f"import {package_name}.integration.api.AppBindingFlowStore")
        model_source = binding_view_model_source(project_dir, code, model_var)
        unresolved_state = [key for key in screen_binding_source_keys([binding], screen).get("state", [])
                            if verified_kotlin_binding_state(code, model_var, key, model_source) is None]
        report["unresolvedStateSources"] = unresolved_state
        slot_declaration = render_screen_slot_declaration(code, bindings, screen, model_var, model_source)
        if is_permissions_content_binding(binding):
            slot_declaration = merge_screen_slot_declaration(code, slot_declaration)
            code = add_kotlin_import(code, f"import {package_name}.integration.api.BindingApiFlowResult")
        if screen in {"profile", "personal"} and "updateProfileMobile(" in slot_declaration:
            slot_declaration = merge_screen_slot_declaration(code, slot_declaration)
            code = add_kotlin_import(code, f"import {package_name}.integration.api.BindingApiFlowResult")
            code = add_kotlin_import(code, f"import {package_name}.integration.api.AppBindingFlowStore")
        if "AppBindingPersistentStore" in slot_declaration or "AppBindingPersistentStore" in code:
            code = add_kotlin_import(code, f"import {package_name}.integration.api.AppBindingPersistentStore")
        # Replace the existing slot declaration rather than appending another
        # when route-aware callbacks change during a later binding event.
        existing_slots = list(re.finditer(r"^[ \t]*val apiBindings = rememberAppApiBindingSlots\(", code, flags=re.MULTILINE))
        for existing in reversed(existing_slots):
            opening = code.find("(", existing.start())
            ending = find_matching_delimiter(code, opening, "(", ")")
            if ending < 0:
                raise ValueError(f"Unbalanced API binding slot declaration in {path}")
            code = code[:existing.start()] + code[ending + 1:]
        code, _ = insert_after_view_model_or_function_open(code, function_name, slot_declaration)
        if needs_binding_callbacks:
            code = re.sub(r"^[ \t]*val bindingContext = LocalContext.current[ \t]*\n", "", code, flags=re.MULTILINE)
            code, _ = insert_after_function_open(code, function_name, "    val bindingContext = LocalContext.current")
        # Local dependencies must precede callbacks that capture them.
        if screen == "permission":
            for declaration in ("val vm = viewModel", "val bindingContext = LocalContext.current"):
                if declaration in code:
                    code = re.sub(r"^[ \t]*" + re.escape(declaration) + r"[ \t]*\n", "", code, flags=re.MULTILINE)
                    code, _ = insert_after_function_open(code, function_name, "    " + declaration)
        if screen == "register" and "AppRoutes.registerSetPassword(" in code:
            _, actual_routes = route_literals_from_nav_host(project_dir)
            if "register_set_password" not in actual_routes:
                destination = next((route for route in ("kyc_personal", "kyc", "home") if route in actual_routes), None)
                if destination:
                    calls = list(iter_kotlin_call_blocks(code, "registerSetPassword"))
                    for start, end in reversed(calls):
                        prefix = "AppRoutes."
                        prefix_start = start - len(prefix)
                        if code[prefix_start:start] == prefix:
                            code = code[:prefix_start] + f'"{destination}"' + code[end:]
        if "AppBindingPersistentStore" in code:
            code = add_kotlin_import(code, f"import {package_name}.integration.api.AppBindingPersistentStore")
        requires_read_sms = binding_requires_read_sms_permission(binding)
        if requires_read_sms:
            # Declaration comes from the collection AAR; host owns runtime consent.
            ensure_android_string_resource(
                project_dir,
                SMS_PERMISSION_REQUIRED_STRING_KEY,
                SMS_PERMISSION_REQUIRED_TEXT,
            )
            code = add_kotlin_import(code, f"import {package_name}.R")
            code = add_kotlin_import(code, "import android.Manifest")
            code = add_kotlin_import(code, "import android.widget.Toast")
            code = add_kotlin_import(code, "import androidx.activity.compose.rememberLauncherForActivityResult")
            code = add_kotlin_import(code, "import androidx.activity.result.contract.ActivityResultContracts")
            code = add_kotlin_import(code, "import androidx.compose.ui.platform.LocalContext")
            code, _ = ensure_compose_permission_launcher(
                code,
                function_name,
                slot_declaration,
                slot_call,
                "android.permission.READ_SMS",
            )
        code, navigation_rewritten = rewrite_navigation_calls_with_route_args(code, route_keys, model_var, all_route_keys)
        if navigation_rewritten:
            code = add_kotlin_import(code, f"import {package_name}.integration.api.AppBindingFlowStore")
        if "AppRoutes." in code:
            code = add_kotlin_import(code, f"import {package_name}.navigation.AppRoutes")

        if model_var:
            vm_path = view_model_file_for_screen(path, function_name, code)
            if vm_path.exists() and re.search(r"\bfun\s+updateOtp\s*\(", vm_path.read_text(encoding="utf-8")):
                code = re.sub(rf"{re.escape(model_var)}\.otp\s*=\s*it\.filter\(Char::isDigit\)\.take\(4\)",
                              f"{model_var}.updateOtp(it)", code)
        vm_owned_otp = False
        if model_var:
            code, vm_owned_otp = ensure_compose_otp_business_actions(path, function_name, code, model_var, screen, bindings)
        event_changed = False
        is_otp_value_change = event == "onValueChange" and ("otp" in component_id.lower() or "otp" in binding_id.lower())
        is_resend_click = event == "onClick" and component_id == "resend_otp_button"
        if vm_owned_otp and is_otp_value_change:
            event_changed = bool(re.search(rf"onValueChange\s*=\s*{re.escape(model_var)}::updateOtp", code))
        elif vm_owned_otp and is_resend_click:
            for widget in ("PrimaryPillButton", "PrimaryButton", "Button", "TextButton"):
                for start, end in reversed(list(iter_kotlin_call_blocks(code, widget))):
                    block = code[start:end]
                    if not ("Resend" in block or "resend" in block or "txt_resend" in block):
                        continue
                    block, changed = replace_onclick_in_range(block, 0, len(block), f"{model_var}.resend()")
                    if not changed and f"{model_var}::resend" in block:
                        block = block.replace(f"{model_var}::resend", f"{{ {model_var}.resend() }}")
                        changed = True
                    code = code[:start] + block + code[end:]
                    event_changed = event_changed or changed
        elif has_real_api_binding_call(code, slot_call) and not requires_read_sms and not is_otp_value_change and not is_resend_click:
            code = remove_binding_todo(code, binding_id, slot_call)
            event_changed = True
        elif event == "onLoad":
            load_action = f"apiBindings.{slot_call}()"
            if vm_owned_otp and f"{model_var}.otpVerificationAction" in code:
                load_action = f"if ({model_var}.beginOtpSend()) {{ {load_action} }}"
            snippet = f'''    LaunchedEffect("{escape_kotlin_string(binding_id)}") {{
        {load_action}
    }}'''
            code, event_changed = insert_after_text(code, slot_declaration, snippet)
            if not event_changed:
                code, event_changed = insert_after_function_open(code, function_name, snippet)
        elif is_otp_value_change:
            event_changed = has_real_api_binding_call(code, slot_call)
            if not event_changed:
                code, event_changed = replace_otp_effect(code, slot_call, model_var or "viewModel")
            if not event_changed:
                code, event_changed = replace_otp_input_fake_navigation(code, slot_call, model_var or "viewModel")
            if not event_changed:
                code, event_changed = replace_otp_outlined_text_field_on_value_change(code, slot_call, model_var)
            if not event_changed:
                code, event_changed = replace_otp_app_field_on_value_change(code, slot_call, model_var)
            code, otp_confirm_changed = replace_otp_confirm_action(code, slot_call)
            event_changed = event_changed or otp_confirm_changed
            if not event_changed:
                code = append_binding_todo(code, binding_id, slot_call)
            else:
                code, _ = fix_otp_helper_binding_scope(code, slot_call, model_var or "viewModel")
        elif event == "onClick":
            label = component_label(component_id)
            replacement_body = f"apiBindings.{slot_call}()"
            if requires_read_sms:
                replacement_body = permission_guarded_slot_call(slot_call, "android.permission.READ_SMS")
            if component_id == "resend_otp_button" and model_var:
                ensure_resend_countdown_reset_method(path, function_name, code)
                countdown_expr = kotlin_model_value_expr(code, model_var, "resendCountdown")
                if countdown_expr.endswith(".resendCountdown") and "countdownSeconds" in code:
                    countdown_expr = kotlin_model_value_expr(code, model_var, "countdownSeconds")
                replacement_body = f"if ({countdown_expr} == 0) {{ {model_var}.resetCountdown(); apiBindings.{slot_call}() }}"
            elif component_id == "resend_otp_button" and "resendCountdown" in code:
                replacement_body = f"if (resendCountdown == 0) {{ resetResendCountdown(); apiBindings.{slot_call}() }}"
            if label:
                for call_name in ["GreenPrimaryButton", "PillAction", "PrimaryActionButton", "PrimaryPillButton", "PrimaryPill", "PrimaryButton", "TextButton", "IconButton", "HelpButton", "Button"]:
                    code, event_changed = replace_named_call_lambda(code, call_name, label, replacement_body)
                    if event_changed:
                        break
                if not event_changed:
                    for call_name in ["GreenPrimaryButton", "PillAction", "TextButton", "PrimaryPillButton", "PrimaryPill", "Button", "IconButton"]:
                        code, event_changed = replace_call_block_containing_label(code, call_name, label, replacement_body)
                        if event_changed:
                            break
                if not event_changed:
                    code, event_changed = replace_text_child_button_lambda(code, label, replacement_body)
                if not event_changed:
                    code, event_changed = replace_icon_button_by_content_description(code, label, replacement_body)
                if not event_changed and component_id == "resend_otp_button":
                    code, event_changed = wrap_text_call_containing_label_as_button(code, label, replacement_body)
                if not event_changed and component_id == "resend_otp_button":
                    code, event_changed = wrap_resend_text_as_button(code, replacement_body)
                if not event_changed and component_id == "refresh_captcha_button":
                    code, event_changed = wire_captcha_refresh_trailing_icon(code, replacement_body)
            if not event_changed:
                code, event_changed = replace_likely_component_onclick(code, component_id, replacement_body)
            if not event_changed:
                code = append_binding_todo(code, binding_id, slot_call)
            elif component_id == "resend_otp_button" and model_var:
                code, _ = fix_otp_helper_binding_scope(code, slot_call, model_var)
        else:
            code = append_binding_todo(code, binding_id, slot_call)

        # Generated components often use method references and resource labels,
        # neither of which literal-text matching can identify reliably.
        if not event_changed and model_var:
            if is_otp_value_change:
                callback = model_var + "::updateOtp"
                for widget in ("OtpInput", "OtpCells", "OtpField"):
                    for start, end in iter_kotlin_call_blocks(code, widget):
                        block = code[start:end]
                        if callback not in block:
                            continue
                        value = kotlin_model_value_expr(code, model_var, "otpCode")
                        block = block.replace(callback, f"{{ value -> {model_var}.updateOtp(value); if ({value}.length == 4) apiBindings.{slot_call}() }}")
                        code = code[:start] + block + code[end:]
                        event_changed = True
                        break
                    if event_changed:
                        break
            elif event == "onClick":
                method = {"next_step_button": "confirm", "check_credit_button": "apply",
                          "resend_otp_button": "resend", "deactivate_entry": "deactivate"}.get(component_id)
                if method:
                    callback = model_var + "::" + method
                    if callback in code:
                        action = permission_guarded_slot_call(slot_call, "android.permission.READ_SMS") if requires_read_sms else f"apiBindings.{slot_call}()"
                        if is_resend_click:
                            countdown = kotlin_model_value_expr(code, model_var, "resendCountdown")
                            action = f"if ({countdown} == 0) {{ {action} }}"
                        code = code.replace(callback, "{ " + action + " }")
                        event_changed = True
        if event_changed:
            code = remove_binding_todo(code, binding_id, slot_call)

        code, _ = move_api_binding_effects_after_slot_declaration(code)
        code = fix_resend_countdown_text(code, model_var)
        code = fix_kotlin_mutable_state_usage(code)
        code = fix_compose_auth_field_optional_args(code)
        if is_permissions_content_binding(binding) or (screen in {"profile", "personal"} and "updateProfileMobile(" in code):
            code = re.sub(r"\n(?:[ \t]*\n){2,}", "\n\n", code)
        if code != original:
            path.write_text(code, encoding="utf-8")
        report["status"] = "wired" if event_changed and not unresolved_state else "todo"
        if unresolved_state:
            report["reason"] = "unresolved state sources: " + ", ".join(unresolved_state)
        elif not event_changed:
            report["reason"] = "event location not found safely; TODO slot appended"
        reports.append(report)
    return reports


def apply_kotlin_compose_navigation_actions(
        project_dir: Path,
        package_name: str,
        screens_manifest: Dict[str, Any],
        route_bindings: List[Dict[str, Any]],
) -> List[Dict[str, Any]]:
    """把交付清单中声明的纯导航动作接入 Compose Screen。"""
    screen_files = screen_file_by_name(project_dir)
    all_route_keys = route_keys_by_screen(route_bindings)
    reports = []
    for action in navigation_actions_from_manifest(screens_manifest):
        screen = str(action.get("screen") or "")
        path = screen_files.get(screen)
        report = {
            "id": action.get("id"),
            "screen": screen,
            "event": action.get("event"),
            "componentId": action.get("componentId"),
            "targetScreen": action.get("targetScreen"),
            "status": "skipped",
            "reason": None,
            "file": str(path) if path else None,
        }
        if not path:
            report["reason"] = "screen file not found"
            reports.append(report)
            continue
        if str(action.get("event") or "") != "onClick":
            report["reason"] = "only onClick navigation actions are supported"
            reports.append(report)
            continue
        code = path.read_text(encoding="utf-8")
        original = code
        function_name = screen_name_to_function_name(screen)
        route_keys = all_route_keys.get(screen, [])
        code, _ = add_screen_route_params(code, function_name, route_keys)
        model_var = screen_view_model_variable(code, function_name)
        code = add_kotlin_import(code, f"import {package_name}.navigation.AppRoutes")
        if action.get("parameters"):
            code = add_kotlin_import(code, f"import {package_name}.integration.api.AppBindingFlowStore")
        replacement_body = navigation_action_call(action, route_keys, model_var, code)
        label = str(action.get("triggerText") or "").strip()
        labels = []
        if label:
            labels.append(label)
        labels.extend(navigation_component_labels(str(action.get("componentId") or ""), str(action.get("targetScreen") or "")))
        labels = list(dict.fromkeys(labels))
        changed = False
        for label in labels:
            if changed:
                break
            if text_label_already_clickable_to_target(code, label, str(action.get("targetScreen") or "")):
                changed = True
                break
            for call_name in ["TextButton", "GreenPrimaryButton", "PillAction", "PrimaryActionButton", "PrimaryPillButton", "PrimaryPill", "PrimaryButton", "Button", "IconButton"]:
                if changed:
                    break
                code, changed = replace_named_call_lambda(code, call_name, label, replacement_body)
                if changed:
                    break
            if not changed:
                code, changed = replace_text_child_button_lambda(code, label, replacement_body)
            if not changed:
                code, changed = add_clickable_to_text_label(code, label, replacement_body)
            if not changed and "onPassword: () -> Unit" in code:
                code = code.replace(
                    f'"{label}", color = AppColors.TextDim, fontSize = 18.sp, modifier = Modifier.padding(8.dp).then(Modifier)',
                    f'"{label}", color = AppColors.Blue, fontSize = 18.sp, modifier = Modifier.padding(8.dp).clickable(onClick = onPassword)',
                )
                changed = code != original
        if changed:
            code, navigation_rewritten = rewrite_navigation_calls_with_route_args(code, route_keys, model_var, all_route_keys)
            if navigation_rewritten:
                code = add_kotlin_import(code, f"import {package_name}.integration.api.AppBindingFlowStore")
            path.write_text(code, encoding="utf-8")
            report["status"] = "wired"
        else:
            report["status"] = "todo"
            report["reason"] = "triggerText not found safely; TODO not inserted for pure navigation action"
        reports.append(report)
    return reports


def slot_call_locations(project_dir: Path, slot_method: str) -> Tuple[List[str], List[str]]:
    """查找 slot 方法的真实调用位置和 TODO 注释位置。"""
    real: List[str] = []
    todo: List[str] = []
    for path in iter_kotlin_files(project_dir):
        if path.name == "AppApiBindingSlots.kt":
            continue
        try:
            lines = path.read_text(encoding="utf-8", errors="ignore").splitlines()
        except Exception:
            continue
        for index, line in enumerate(lines, 1):
            if f"apiBindings.{slot_method}(" not in line:
                continue
            location = f"{path}:{index}"
            if line.strip().startswith("//") or "Wire this UI event" in line:
                todo.append(location)
            else:
                real.append(location)
    return real, todo


def build_binding_wiring_report(project_dir: Path, slot_wiring: List[Dict[str, Any]]) -> Dict[str, Any]:
    """生成接线完整性报告：区分真实调用和 TODO 注释。"""
    items = []
    total = 0
    wired = 0
    todo_count = 0
    for item in slot_wiring or []:
        slot_method = str(item.get("slotMethod") or "")
        if not slot_method:
            if item.get("mode") == "contract" and item.get("status") != "wired":
                total += 1
                todo_count += 1
                items.append(dict(item, actualStatus="todo", realCallLocations=[], todoLocations=[]))
            continue
        total += 1
        real_locations, todo_locations = slot_call_locations(project_dir, slot_method)
        if item.get('status') == 'wired' and item.get('mode') == 'contract':
            real_locations = list(dict.fromkeys([*real_locations, *item.get('realCallLocations', [])]))
        status = "wired_with_stale_todo" if real_locations and todo_locations else "wired" if real_locations else "todo" if todo_locations or item.get("status") == "todo" else str(item.get("status") or "unknown")
        if item.get("unresolvedStateSources") or (item.get("mode") == "contract" and item.get("status") != "wired"):
            status = "todo"
        if status == "wired":
            wired += 1
        if status in {"todo", "wired_with_stale_todo"}:
            todo_count += 1
        enriched = dict(item)
        enriched.update({
            "actualStatus": status,
            "realCallLocations": real_locations,
            "todoLocations": todo_locations,
        })
        items.append(enriched)
    return {
        "status": "passed" if todo_count == 0 else "failed",
        "total": total,
        "wired": wired,
        "todo": todo_count,
        "items": items,
    }


def infer_network_utils_client_expression(project_dir: Path, api_package: str, sdk_name: str) -> str:
    """根据生成的 NetworkUtils 源码判断 create() 是直接返回 SdkApiClient 还是包装对象。"""
    source_roots = [project_dir / "app/src/main/java", project_dir / "app/src/main/kotlin"]
    expected_suffix = Path(*api_package.split("."), f"{sdk_name}.kt")
    for root in source_roots:
        candidate = root / expected_suffix
        paths = [candidate] if candidate.exists() else list(root.rglob(f"{sdk_name}.kt")) if root.exists() else []
        for path in paths:
            code = path.read_text(encoding="utf-8", errors="ignore")
            create_match = re.search(r"fun\s+create\s*\([^)]*\)\s*:\s*([A-Za-z_][A-Za-z0-9_]*)", code, flags=re.DOTALL)
            if create_match and create_match.group(1) == "SdkApiClient":
                return f"{sdk_name}.create()"
            if re.search(r"val\s+apiClient\s*:\s*SdkApiClient", code) or re.search(r"var\s+apiClient\s*:\s*SdkApiClient", code):
                return f"{sdk_name}.create().apiClient"
            if re.search(r"val\s+client\s*:\s*SdkApiClient", code) or re.search(r"var\s+client\s*:\s*SdkApiClient", code):
                return f"{sdk_name}.create().client"
            if "return SdkApiClient(" in code:
                return f"{sdk_name}.create()"
    return f"{sdk_name}.create()"


def render_kotlin_binding_setup(package_name: str, api_manifest: Dict[str, Any], include_manual_todo: bool = False,
                                default_client_expr: Optional[str] = None) -> str:
    """生成 API Binding 默认安装辅助文件。"""
    api_package = str(api_manifest.get("packageName") or f"{package_name}.api")
    sdk_name = str(api_manifest.get("sdkName") or "NetworkUtils")
    default_client_expr = default_client_expr or f"{sdk_name}.create()"
    authorization_constant = "AUTHORIZATION_HEADER_NAME" if str(api_manifest.get("language") or "kotlin").lower() == "java" else "authorizationHeaderName"
    usage_note = "生成器已自动包裹 App 根入口，通常无需手动调用。" if not include_manual_todo else "生成器未能自动找到 App 根入口，请按本文档中的 TODO 手动添加。"
    manual_todo = '''

/**
 * 手动安装 TODO。
 *
 * 如果生成器没有自动找到 `MainActivity.setContent` 或 `AppNavHost` 包裹点，请开发人员在 App 根 Composable 外层添加：
 *
 * val apiBindingContext = androidx.compose.ui.platform.LocalContext.current.applicationContext
 * val apiBindingCoordinatorFactory = remember(apiBindingContext) { AppApiBindingSetup.defaultCoordinatorFactory(context = apiBindingContext) }
 * AppApiBindingProvider(coordinatorFactory = apiBindingCoordinatorFactory) {
 *     AppNavHost()
 * }
 */
''' if include_manual_todo else ""
    return f'''package {package_name}.integration.api

import android.content.Context
import {api_package}.{sdk_name}
import {api_package}.SdkApiClient
import {api_package}.generated.SdkDefaultHeaders

/**
 * API 绑定功能的默认安装辅助类。
 *
 * 方法作用：集中创建 `AppApiBindingCoordinator` 工厂，供 `AppApiBindingProvider` 注入到 Compose 页面树。
 * 使用方式：{usage_note}
 */
object AppApiBindingSetup {{
    /**
     * 创建默认的 API 绑定 coordinator 工厂。
     *
     * 方法作用：复用同一个 `SdkApiClient`，并在每次页面事件触发时使用最新的 `BindingValueSources` 创建 `AppApiBindingCoordinator`。
     * @param apiClient API SDK 客户端；默认通过 `{default_client_expr}` 创建。
     * @return 返回可传给 `AppApiBindingProvider` 的 coordinator 工厂函数。
     */
    fun defaultCoordinatorFactory(
        context: Context,
        apiClient: SdkApiClient = {default_client_expr}
    ): (BindingValueSources) -> AppApiBindingCoordinator {{
        configureSessionHeaders(context, apiClient)
        return {{ sources ->
            AppApiBindingCoordinator(
                apiClient = apiClient,
                sources = sources,
                bindingContext = context.applicationContext
            )
        }}
    }}

    /** 为客户端连接实时登录态；其他直接调用 SDK 的代码也可复用此入口。 */
    fun configureSessionHeaders(context: Context, apiClient: SdkApiClient): SdkApiClient {{
        val applicationContext = context.applicationContext
        apiClient.setRequestHeadersProvider {{
            AppBindingPersistentStore.requestHeaders(applicationContext, SdkDefaultHeaders.{authorization_constant})
        }}
        return apiClient
    }}
}}
{manual_todo}
'''


def render_kotlin_html_annotated_string_utils(package_name: str) -> str:
    """生成 Compose 权限声明页使用的 HTML -> AnnotatedString 工具。"""
    return f'''package {package_name}.integration.api

import android.graphics.Typeface
import android.text.Spanned
import android.text.style.ForegroundColorSpan
import android.text.style.StyleSpan
import android.text.style.UnderlineSpan
import android.text.style.URLSpan
import androidx.compose.ui.graphics.Color
import androidx.compose.ui.text.AnnotatedString
import androidx.compose.ui.text.SpanStyle
import androidx.compose.ui.text.font.FontStyle
import androidx.compose.ui.text.font.FontWeight
import androidx.compose.ui.text.style.TextDecoration
import androidx.core.text.HtmlCompat

/**
 * 将后端返回的 HTML 文档转换为 Compose 可渲染的 AnnotatedString。
 *
 * 方法作用：解析基础 HTML 标签，并保留粗体、斜体、下划线、前景色和链接注解，避免 Text 直接显示 HTML 标签文本。
 * @param html 后端返回的 HTML 字符串。
 * @return 可直接传给 Compose Text(text = ...) 的富文本对象。
 */
fun htmlToAnnotatedString(html: String): AnnotatedString {{
    if (html.isBlank()) return AnnotatedString("")
    val spanned = HtmlCompat.fromHtml(html, HtmlCompat.FROM_HTML_MODE_LEGACY)
    val plainText = spanned.toString()
    val builder = AnnotatedString.Builder(plainText)
    val spans = spanned.getSpans(0, spanned.length, Any::class.java)
    for (span in spans) {{
        val start = spanned.getSpanStart(span).coerceIn(0, plainText.length)
        val end = spanned.getSpanEnd(span).coerceIn(0, plainText.length)
        if (start >= end) continue
        when (span) {{
            is StyleSpan -> builder.addStyle(span.toComposeSpanStyle(), start, end)
            is UnderlineSpan -> builder.addStyle(SpanStyle(textDecoration = TextDecoration.Underline), start, end)
            is ForegroundColorSpan -> builder.addStyle(SpanStyle(color = Color(span.foregroundColor)), start, end)
            is URLSpan -> {{
                builder.addStyle(
                    SpanStyle(color = Color(0xFF0A7CFF), textDecoration = TextDecoration.Underline),
                    start,
                    end
                )
                builder.addStringAnnotation(tag = "URL", annotation = span.url.orEmpty(), start = start, end = end)
            }}
        }}
    }}
    return builder.toAnnotatedString()
}}

private fun StyleSpan.toComposeSpanStyle(): SpanStyle {{
    return when (style) {{
        Typeface.BOLD -> SpanStyle(fontWeight = FontWeight.Bold)
        Typeface.ITALIC -> SpanStyle(fontStyle = FontStyle.Italic)
        Typeface.BOLD_ITALIC -> SpanStyle(fontWeight = FontWeight.Bold, fontStyle = FontStyle.Italic)
        else -> SpanStyle()
    }}
}}
'''


def ensure_compose_otp_business_actions(path: Path, function_name: str, code: str,
                                        model: str, screen: str, bindings: list) -> Tuple[str, bool]:
    """Attach real slots to upstream VM-owned OTP methods, not arbitrary buttons."""
    if screen not in {"login_by_otp", "register"}:
        return code, False
    vm_path = view_model_file_for_screen(path, function_name, code)
    if not vm_path.exists():
        return code, False
    vm = vm_path.read_text(encoding="utf-8")
    if not re.search(r"fun\s+updateOtp\s*\(value:\s*String\)", vm) or not re.search(r"var\s+otpCode\s+by\s+mutableStateOf", vm):
        return code, False
    otp = next((b for b in bindings if b.get("screen") == screen and b.get("event") == "onValueChange" and "otp" in str(b.get("componentId"))), None)
    resend = next((b for b in bindings if b.get("screen") == screen and b.get("componentId") == "resend_otp_button"), None)
    if not otp or not resend:
        return code, False
    countdown = "countdown" if re.search(r"var\s+countdown\b", vm) else "resendCountdown"
    if "otpVerificationAction" not in vm:
        # Only upgrade the verified upstream placeholder shape. An already real
        # repository/API path must never be overwritten or submitted a second time.
        placeholder = "Binding layer verifies OTP" if screen == "login_by_otp" else "Binding layer verifies the shared OTP"
        if placeholder not in vm:
            return code, True
        # Replace this known upstream placeholder path as a unit. In particular,
        # updateOtp must not also invoke its old private verify stub.
        bodies = {
            "updateOtp": '''if (isVerifying || isSendingOtp) return
        otpCode = value.filter { it in '0'..'9' }.take(4)
        if (otpCode.length != 4) { lastSubmittedOtp = null; return }
        verify()''',
            "verify": '''if (isVerifying || isSendingOtp) return
        if (otpCode.length != 4 || lastSubmittedOtp == otpCode) return
        isVerifying = true
        lastSubmittedOtp = otpCode
        try {
            otpVerificationAction?.invoke() ?: error("OTP verification is not configured")
        } catch (error: Throwable) {
            onOtpVerificationFinished(successful = false)
            throw error
        }''',
            "resend": f'''if ({countdown} != 0 || isVerifying || isSendingOtp) return
        isSendingOtp = true
        try {{
            otpResendAction?.invoke() ?: error("OTP resend is not configured")
        }} catch (error: Throwable) {{
            onOtpSendFinished(successful = false)
            throw error
        }}''',
        }
        edits = []
        found = set()
        for match in re.finditer(r"\bfun\s+(updateOtp|verify|resend)\s*\([^)]*\)\s*\{", vm):
            opening = vm.find("{", match.start())
            end = find_matching_brace(vm, opening)
            if end < 0:
                return code, False
            found.add(match[1])
            edits.append((opening + 1, end, "\n        " + bodies[match[1]] + "\n    "))
        for start, end, body in reversed(edits):
            vm = vm[:start] + body + vm[end:]
        additions = '''
    var otpVerificationAction: (() -> Unit)? = null
    var otpResendAction: (() -> Unit)? = null
    private var lastSubmittedOtp: String? = null
    var isSendingOtp by mutableStateOf(false)
        private set
    fun beginOtpSend(): Boolean {
        if (isVerifying || isSendingOtp) return false
        isSendingOtp = true
        return true
    }
    fun onOtpVerificationFinished(successful: Boolean) {
        isVerifying = false
        if (!successful) lastSubmittedOtp = null
    }
    fun onOtpSendFinished(successful: Boolean) {
        isSendingOtp = false
        if (successful) {
            otpCode = ""
            lastSubmittedOtp = null
            resetCountdown()
        }
    }
'''
        if not re.search(r"var\s+isVerifying\b", vm):
            additions += "    var isVerifying by mutableStateOf(false)\n        private set\n"
        if "verify" not in found:
            additions += "    private fun verify() {\n        " + bodies["verify"] + "\n    }\n"
        vm = add_kotlin_import(vm, "import androidx.compose.runtime.mutableStateOf")
        vm = add_kotlin_import(vm, "import androidx.compose.runtime.getValue")
        vm = add_kotlin_import(vm, "import androidx.compose.runtime.setValue")
        index = vm.rfind("}")
        vm_path.write_text(vm[:index] + additions + vm[index:], encoding="utf-8")
    # Keep either wrapper or BasicTextField's original VM callback intact.
    if f"{model}.otpVerificationAction" not in code:
        code = add_kotlin_import(code, "import androidx.compose.runtime.SideEffect")
        snippet = f'''    SideEffect {{
        {model}.otpVerificationAction = {{ apiBindings.{kotlin_slot_method_name(otp)}() }}
        {model}.otpResendAction = {{ apiBindings.{kotlin_slot_method_name(resend)}() }}
    }}'''
        marker = code.find("val apiBindings = rememberAppApiBindingSlots(")
        if marker < 0:
            return code, False
        close = find_matching_delimiter(code, code.find("(", marker), "(", ")")
        code = code[:close + 1] + "\n" + snippet + code[close + 1:]
    return code, True


def complete_compose_viewmodel_business_actions(project_dir: Path, package_name: str, bindings: list) -> dict:
    """Complete known actions; report unresolved business contracts, never fake success."""
    report = {"status": "complete", "completed": [], "unresolved": []}
    screens = screen_file_by_name(project_dir)
    methods_by_screen = {"mobile_input": {"confirm": "next_step_button"},
                         "home": {"apply": "check_credit_button"},
                         "profile": {"deactivate": "deactivate_entry"},
                         "login_by_otp": {"verifyOtp": "otp_code_input", "resend": "resend_otp_button"},
                         "register": {"resend": "resend_otp_button"}}
    for root in (project_dir / "app/src/main/java", project_dir / "app/src/main/kotlin"):
        for path in root.rglob("*ViewModel.kt"):
            code = path.read_text(encoding="utf-8")
            screen_name = next((name for name, screen in screens.items()
                                if view_model_file_for_screen(screen, screen_name_to_function_name(name), screen.read_text()) == path), "")
            screen_path = screens.get(screen_name)
            screen_code = screen_path.read_text() if screen_path else ""
            if screen_name == "permission":
                model = screen_view_model_variable(screen_code, "PermissionScreen") or "viewModel"
                # Recover inline page navigation by destination, not button label.
                from .compose_utils import _compose_vm_mask
                mask = _compose_vm_mask(screen_code)
                edits_inline = []
                for click in re.finditer(r"\bonClick\s*=\s*\{", mask):
                    opening = mask.index("{", click.start())
                    closing = find_matching_brace(screen_code, opening)
                    body = screen_code[opening + 1:closing]
                    if re.search(r'navController\.navigate\(\s*(?:(?:AppRoutes|Routes)\.(?:MOBILE_INPUT|HOME|MobileInput|Home)|"(?:mobile_input|home)")\s*\)', body):
                        edits_inline.append((opening + 1, closing))
                for opening, closing in reversed(edits_inline):
                    screen_code = screen_code[:opening] + f" {model}.onPermissionAccepted() " + screen_code[closing:]
                if edits_inline and not re.search(r"\bfun\s+onPermissionAccepted\b", code):
                    index = code.rfind("}")
                    code = code[:index] + "\n    fun onPermissionAccepted() { }\n" + code[index:]
            matches = list(re.finditer(r"\bfun\s+(\w+)\s*\(\s*\)\s*\{", code))
            edits = []
            callbacks = []
            for match in matches:
                opening = code.find("{", match.start())
                end = find_matching_brace(code, opening)
                if end < 0:
                    report["unresolved"].append({"file": str(path), "method": match[1], "reason": "unbalanced method"})
                    continue
                body = code[opening + 1:end]
                executable = re.sub(r"/\*[\s\S]*?\*/|//[^\n]*", "", body).strip()
                if executable and "TODO" not in body:
                    continue
                method = match[1]
                replacement = None
                permission_model = screen_view_model_variable(screen_code, "PermissionScreen") or "viewModel"
                permission_agree = method in {"agree", "onAgree", "onPermissionAccepted"} and re.search(
                    rf"\b{re.escape(permission_model)}(?:::|\.){re.escape(method)}\b", screen_code)
                permission_cancel = method in {"cancel", "onCancel"}
                if screen_name == "permission" and (permission_agree or permission_cancel):
                    enabled = next((name for name in ("agreeEnabled", "isAgreeEnabled")
                                    if re.search(rf"\b(?:var|val)\s+{name}\b", code)), None)
                    replacement = ((f'if (!{enabled}) return\n        ' if enabled else '') + 'recordPermissionAccepted()\n        permissionDestination = if (hasAuthenticatedSession()) "home" else "mobile_input"'
                                   if permission_agree else 'permissionDestination = "exit"')
                else:
                    component = methods_by_screen.get(screen_name, {}).get(method)
                    binding = next((b for b in bindings if b.get("screen") == screen_name and (b.get("componentId") == component or str(b.get("id", "")).endswith("." + str(component) + ".onClick"))), None) if component else None
                    if binding and screen_path:
                        slot = kotlin_slot_method_name(binding)
                        if method == "resend" or re.search(r"\bapiBindings\." + re.escape(slot) + r"\s*\(", re.sub(r"//[^\n]*", "", screen_code)):
                            callback = method + "BindingAction"
                            callbacks.append((method, callback, slot))
                            replacement = f'{callback}?.invoke() ?: error("Business action {method} is not configured")'
                if replacement is None:
                    report["unresolved"].append({"file": str(path), "screen": screen_name, "method": method,
                                                 "reason": "No verified binding or local business policy; implementation requires explicit requirements/API contract"})
                else:
                    edits.append((opening + 1, end, "\n        " + replacement + "\n    "))
                    report["completed"].append({"file": str(path), "method": method})
            for start, end, body in reversed(edits):
                code = code[:start] + body + code[end:]
            if callbacks:
                declarations = "\n".join(f"    var {callback}: (() -> Unit)? = null" for _, callback, _ in callbacks)
                code = code[:code.rfind("}")] + declarations + "\n" + code[code.rfind("}"):]
                model = screen_view_model_variable(screen_code, screen_name_to_function_name(screen_name)) or "viewModel"
                snippet = "\n    SideEffect {\n" + "\n".join(f"        {model}.{callback} = {{ apiBindings.{slot}() }}" for _, callback, slot in callbacks) + "\n    }\n"
                screen_code = add_kotlin_import(screen_code, "import androidx.compose.runtime.SideEffect")
                for method, callback, slot in callbacks:
                    if method == "resend":
                        for start, end in iter_kotlin_call_blocks(screen_code, "PrimaryButton"):
                            block = screen_code[start:end]
                            if "Resend" in block:
                                opening = screen_code.find("{", screen_code.find("onClick", start, end), end)
                                closing = find_matching_brace(screen_code, opening) if opening >= 0 else -1
                                if closing >= 0:
                                    screen_code = screen_code[:opening + 1] + f" {model}.resend() " + screen_code[closing:]
                                break
                marker = screen_code.find("val apiBindings = rememberAppApiBindingSlots(")
                if marker >= 0:
                    close = find_matching_delimiter(screen_code, screen_code.find("(", marker), "(", ")")
                    screen_code = screen_code[:close + 1] + snippet + screen_code[close + 1:]
            if screen_name == "permission" and edits:
                code = add_kotlin_import(code, "import androidx.compose.runtime.getValue")
                code = add_kotlin_import(code, "import androidx.compose.runtime.setValue")
                code = add_kotlin_import(code, "import androidx.compose.runtime.mutableStateOf")
                additions = '''
    var permissionDestination by mutableStateOf<String?>(null)
        private set
    var recordPermissionAccepted: () -> Unit = { error("Permission persistence is not configured") }
    var hasAuthenticatedSession: () -> Boolean = { error("Session provider is not configured") }
    fun consumePermissionDestination() { permissionDestination = null }
'''
                code = code[:code.rfind("}")] + additions + code[code.rfind("}"):]
                screen_code = add_kotlin_import(screen_code, "import androidx.compose.runtime.SideEffect")
                screen_code = add_kotlin_import(screen_code, "import androidx.compose.runtime.LaunchedEffect")
                screen_code = add_kotlin_import(screen_code, "import androidx.compose.ui.platform.LocalContext")
                screen_code = add_kotlin_import(screen_code, f"import {package_name}.integration.api.AppBindingPersistentStore")
                snippet = '''    val permissionActionContext = LocalContext.current
    SideEffect {
        viewModel.recordPermissionAccepted = { AppBindingPersistentStore.markPermissionAccepted(permissionActionContext) }
        viewModel.hasAuthenticatedSession = { AppBindingPersistentStore.isLoggedIn(permissionActionContext) }
    }
    LaunchedEffect(viewModel.permissionDestination) {
        val destination = viewModel.permissionDestination
        if (destination == "exit") {
            (permissionActionContext as? android.app.Activity)?.finishAffinity()
        } else if (destination != null) {
            navController.navigate(destination) {
                popUpTo(0) { inclusive = true }
                launchSingleTop = true
            }
        }
        viewModel.consumePermissionDestination()
    }'''
                permission_model = screen_view_model_variable(screen_code, "PermissionScreen") or "viewModel"
                snippet = re.sub(r"\bviewModel\b", permission_model, snippet)
                screen_code, _ = insert_after_function_open(screen_code, "PermissionScreen", snippet)
            path.write_text(code, encoding="utf-8")
            if screen_path:
                screen_path.write_text(screen_code, encoding="utf-8")
    if report["unresolved"]:
        report["status"] = "incomplete"
    return report


def render_kotlin_persistent_store(package_name: str) -> str:
    """生成集成层使用的 SharedPreferences 持久化缓存。"""
    return f'''package {package_name}.integration.api

import android.content.Context

/**
 * API 绑定集成层的轻量持久化存储。
 *
 * 方法作用：保存登录态、手机号、匿名 token seed、权限页已确认标记等跨启动需要保留的数据。
 */
object AppBindingPersistentStore {{
    private const val PREFS_NAME = "app_binding_persistent_store"
    private val SESSION_KEYS = setOf("token", "userId", "customerId", "mobile", "smsCode")
    private val KNOWN_KEYS = setOf(
        "token",
        "userId",
        "customerId",
        "mobile",
        "smsCode",
        "anonymousTokenSeed",
        "deviceId",
        "permissionAccepted"
    )

    /** 保存一批非空值到本地缓存。 */
    fun putAll(context: Context, values: Map<String, Any?>) {{
        val editor = context.applicationContext.getSharedPreferences(PREFS_NAME, Context.MODE_PRIVATE).edit()
        values.forEach {{ (key, value) ->
            when (value) {{
                null -> Unit
                is Boolean -> editor.putBoolean(key, value)
                is Int -> editor.putInt(key, value)
                is Long -> editor.putLong(key, value)
                is Float -> editor.putFloat(key, value)
                else -> editor.putString(key, value.toString())
            }}
        }}
        editor.apply()
    }}

    /** 每次请求读取最新原始 token；无登录态时不发送认证头。 */
    fun requestHeaders(context: Context, authorizationHeaderName: String): Map<String, String> {{
        val token = context.applicationContext.getSharedPreferences(PREFS_NAME, Context.MODE_PRIVATE)
            .getString("token", null)
        return if (token.isNullOrBlank()) emptyMap() else mapOf(authorizationHeaderName to "Bearer $token")
    }}

    /** 登录/注册必须返回有效 token；仅设置注册密码时允许沿用刚注册的会话。 */
    @Synchronized
    fun saveSession(context: Context, values: Map<String, Any?>, allowExistingToken: Boolean = false) {{
        val existing = if (allowExistingToken) snapshot(context).filterKeys {{ it in SESSION_KEYS }} else emptyMap()
        val provided = values.filterValues {{ it != null && (it !is String || it.isNotBlank()) }}
        val session = existing + provided
        val token = session["token"] as? String
        require(!token.isNullOrBlank()) {{ "Authentication response is missing a token" }}
        val prefs = context.applicationContext.getSharedPreferences(PREFS_NAME, Context.MODE_PRIVATE)
        val editor = prefs.edit()
        SESSION_KEYS.forEach {{ editor.remove(it) }}
        session.filterKeys {{ it in SESSION_KEYS }}.forEach {{ (key, value) -> editor.putString(key, value.toString()) }}
        check(editor.commit()) {{ "Unable to persist authentication session" }}
        AppBindingFlowStore.invalidateUserProfiles()
        AppBindingFlowStore.removeKeys(SESSION_KEYS)
        AppBindingFlowStore.putAll(session.filterKeys {{ it in SESSION_KEYS }})
    }}

    /** 退出登录/会话失效时调用；保留设备 seed 和权限确认等非会话缓存。 */
    @Synchronized
    fun clearSession(context: Context) {{
        val editor = context.applicationContext.getSharedPreferences(PREFS_NAME, Context.MODE_PRIVATE).edit()
        SESSION_KEYS.forEach {{ editor.remove(it) }}
        val saved = editor.commit()
        AppBindingFlowStore.invalidateUserProfiles()
        AppBindingFlowStore.removeKeys(SESSION_KEYS)
        check(saved) {{ "Unable to clear authentication session" }}
    }}

    /** 读取已知业务 key 的快照，用作 session/cache 参数来源。 */
    fun snapshot(context: Context): Map<String, Any?> {{
        val prefs = context.applicationContext.getSharedPreferences(PREFS_NAME, Context.MODE_PRIVATE)
        return KNOWN_KEYS.mapNotNull {{ key ->
            if (!prefs.contains(key)) return@mapNotNull null
            key to (prefs.all[key])
        }}.toMap()
    }}

    /** 标记权限声明页已经确认。 */
    fun markPermissionAccepted(context: Context) {{
        putAll(context, mapOf("permissionAccepted" to true))
    }}

    /** 是否已确认过权限声明页。 */
    fun isPermissionAccepted(context: Context): Boolean {{
        return context.applicationContext.getSharedPreferences(PREFS_NAME, Context.MODE_PRIVATE)
            .getBoolean("permissionAccepted", false)
    }}

    /** 是否存在可用登录态。 */
    fun isLoggedIn(context: Context): Boolean {{
        return !context.applicationContext.getSharedPreferences(PREFS_NAME, Context.MODE_PRIVATE)
            .getString("token", null).isNullOrBlank()
    }}
}}
'''


def install_kotlin_compose_binding_provider(project_dir: Path, package_name: str) -> Tuple[List[str], bool]:
    """自动在 Compose 根入口注入 AppApiBindingProvider。"""
    roots = [project_dir / "app/src/main/java", project_dir / "app/src/main/kotlin"]
    candidates: List[Path] = []
    for root in roots:
        if not root.exists():
            continue
        candidates.extend(sorted(root.rglob("MainActivity.kt")))
        candidates.extend(path for path in sorted(root.rglob("*.kt")) if path.name in {"AppNavHost.kt", "AppNavGraph.kt"})

    changed: List[str] = []
    for path in candidates:
        code = path.read_text(encoding="utf-8", errors="ignore")
        if "AppApiBindingProvider(" in code:
            # Upgrade only the exact wrapper owned by this generator; preserve custom factories.
            updated = re.sub(
                r"(?m)^(?P<indent>[ \t]*)val apiBindingCoordinatorFactory = remember \{ AppApiBindingSetup\.defaultCoordinatorFactory\(\) \}",
                lambda match: (
                    match["indent"] + "val apiBindingContext = androidx.compose.ui.platform.LocalContext.current.applicationContext\n"
                    + match["indent"] + "val apiBindingCoordinatorFactory = remember(apiBindingContext) { AppApiBindingSetup.defaultCoordinatorFactory(context = apiBindingContext) }"
                ),
                code,
            )
            if updated != code:
                path.write_text(updated, encoding="utf-8")
                changed.append(str(path))
            return changed, True
        updated, installed = wrap_set_content_with_binding_provider(code, package_name)
        if not installed:
            updated, installed = wrap_app_nav_host_function_with_binding_provider(code, package_name)
        if installed and updated != code:
            path.write_text(updated, encoding="utf-8")
            changed.append(str(path))
            return changed, True
    return changed, False


def binding_provider_wrapper(inner_code: str, outer_indent: str, content_indent: str) -> str:
    """生成 AppApiBindingProvider 包裹代码。"""
    inner = inner_code.strip()
    indented_inner = "\n".join(content_indent + line.strip() if line.strip() else line for line in inner.splitlines())
    return f'''{outer_indent}val apiBindingContext = androidx.compose.ui.platform.LocalContext.current.applicationContext
{outer_indent}val apiBindingCoordinatorFactory = remember(apiBindingContext) {{ AppApiBindingSetup.defaultCoordinatorFactory(context = apiBindingContext) }}
{outer_indent}AppApiBindingProvider(coordinatorFactory = apiBindingCoordinatorFactory) {{
{indented_inner}
{outer_indent}}}'''


def wrap_set_content_with_binding_provider(code: str, package_name: str) -> Tuple[str, bool]:
    """优先在 MainActivity 的 setContent lambda 内包裹 AppApiBindingProvider。"""
    set_content = re.search(r'''\bsetContent\s*\{''', code)
    if not set_content:
        return code, False
    open_index = code.find("{", set_content.start())
    close_index = find_matching_delimiter(code, open_index, "{", "}")
    if close_index < 0:
        return code, False
    body = code[open_index + 1:close_index]
    if "AppApiBindingProvider(" in body:
        return code, True
    if "AppNavHost(" not in body and not re.search(r'''\w+Nav(?:Host|Graph)\s*\(''', body):
        return code, False

    wrapper = "\n" + binding_provider_wrapper(body, "            ", "                ") + "\n        "
    updated = code[:open_index + 1] + wrapper + code[close_index:]
    updated = add_kotlin_import(updated, "import androidx.compose.runtime.remember")
    updated = add_kotlin_import(updated, f"import {package_name}.integration.api.AppApiBindingProvider")
    updated = add_kotlin_import(updated, f"import {package_name}.integration.api.AppApiBindingSetup")
    return updated, True


def wrap_app_nav_host_function_with_binding_provider(code: str, package_name: str) -> Tuple[str, bool]:
    """在找不到 setContent 时，尝试包裹 AppNavHost/AppNavGraph 函数体。"""
    match = re.search(r'''@Composable[\s\S]*?fun\s+(AppNavHost|AppNavGraph)\s*\([^)]*\)\s*\{''', code)
    if not match:
        return code, False
    open_index = code.rfind("{", 0, match.end())
    close_index = find_matching_delimiter(code, open_index, "{", "}")
    if close_index < 0:
        return code, False
    body = code[open_index + 1:close_index]
    if "AppApiBindingProvider(" in body:
        return code, True
    if "NavHost(" not in body:
        return code, False

    wrapper = "\n" + binding_provider_wrapper(body, "    ", "        ") + "\n"
    updated = code[:open_index + 1] + wrapper + code[close_index:]
    updated = add_kotlin_import(updated, "import androidx.compose.runtime.remember")
    updated = add_kotlin_import(updated, f"import {package_name}.integration.api.AppApiBindingProvider")
    updated = add_kotlin_import(updated, f"import {package_name}.integration.api.AppApiBindingSetup")
    return updated, True


# ---------- Dart generation ----------


def dart_value_expr(source: str) -> str:
    prefix = source_prefix(source)
    key = source_key(source)
    if prefix == "constant":
        const = parse_constant(source)
        if const in {"true", "false"} or re.fullmatch(r"-?\d+(\.\d+)?", const or ""):
            return const or "null"
        return f"'{escape_dart_string(const or '')}'"
    accessor = prefix if prefix in {
        "state", "route", "flow", "session", "localConfig", "device", "paging", "cache", "response", "computed", "form"
    } else "manual"
    return f"sources.{accessor}['{escape_dart_string(key)}']"


def escape_dart_string(value: str) -> str:
    return str(value).replace("\\", "\\\\").replace("'", "\\'")


def render_dart(bindings: List[Dict[str, Any]], api_manifest: Dict[str, Any], screens_manifest: Dict[str, Any], *, sdk: Optional[Dict[str, Any]] = None) -> str:
    """Generate real typed SDK calls only for verified producer contracts."""
    apis = api_by_origin(api_manifest)
    groups = grouped_bindings(bindings)
    imports = {"import 'package:" + sdk['packageName'] + '/' + sdk['entryFile'] + "';"} if sdk else set()
    methods = []
    used_names = set()
    for binding in groups:
        binding_imports = set(imports)
        origin = selected_origin_uri(binding)
        api = apis.get(origin)
        if not api:
            continue
        method_name = safe_identifier(str(binding.get("action") or api.get("id") or "generatedBinding"), DART_RESERVED)
        index = 2
        base = method_name
        while method_name in used_names:
            method_name = f"{base}{index}"
            index += 1
        used_names.add(method_name)
        calls = []
        steps = [step for branch, step in binding_step_items(binding) if branch == "steps"]
        unsupported = bool(binding.get('onErrorSteps')) or binding.get('executionMode', 'sequential') not in {'single', 'sequential'}
        for number, step in enumerate(steps):
            step_origin = str(step.get('originUri') or selected_origin_uri(step))
            step_api = apis.get(step_origin, {})
            contract = (sdk or {}).get('contracts', {}).get(step_origin)
            if not contract:
                unsupported = True
                break
            prefix = "package:" + sdk['packageName'] + "/"
            imports.add("import '" + prefix + contract['apiFile'] + "';")
            if step_origin == '/util/submitInfo' and contract['executeMap']:
                calls.append("    final request = await sources.integrationPoints.collectSubmitInfoPayload(\n"
                             + "      bindingId: '" + escape_dart_string(str(binding.get('id') or method_name)) + "',\n"
                             + "      sources: sources,\n    );")
                expression = contract['apiClass'] + '(client).executeMap(request)'
            else:
                imports.add("import '" + prefix + contract['requestFile'] + "';")
                args = []
                fields = {str(field.get('path')): field for field in step_api.get('requestFields', [])}
                for mapping in step.get('requestMapping', []) or []:
                    if not mapping.get('source'):
                        continue
                    target, field = resolve_request_field(mapping, fields)
                    if not field.get('path') or int(field.get('depth') or 1) > 1 or field.get('isList'):
                        unsupported = True
                        break
                    wire_target = str(field.get('obfuscatedPath') or target)
                    args.append("      '" + escape_dart_string(wire_target) + "': " + dart_value_expr(preferred_source_expr(mapping['source'])) + ',')
                expression = contract['apiClass'] + '(client).execute(' + contract['requestClass'] + '.fromJson(<String, dynamic>{\n' + '\n'.join(args) + '\n    }))'
            if len(steps) == 1:
                calls.append('    return await ' + expression + ';')
            else:
                calls.append("    results['" + escape_dart_string(step_api['id']) + "'] = await " + expression + ';')
                if step_origin == '/security/verifySmsCodeForOTP' and number == 0 and len(steps) == 2 and steps[1].get('originUri') == '/security/register':
                    flag = next((item for item in step_api.get('responseFields', []) if item.get('path') == 'flag'), {})
                    flag_name = str(flag.get('sdkPath') or flag.get('sdkName') or '')
                    if not flag_name:
                        unsupported = True
                        break
                    calls.append("    if ((results['" + escape_dart_string(step_api['id']) + "'] as dynamic)." + flag_name + " != true) throw StateError('OTP verification failed');")
        if unsupported:
            imports = binding_imports
            request_body = "    throw UnsupportedError('Manual Flutter binding required: " + escape_dart_string(str(binding.get('id') or method_name)) + " (missing SDK contract or unsupported mapping/flow)');"
        else:
            request_body = ('    final results = <String, Object?>{};\n' if len(steps) > 1 else '') + '\n'.join(calls)
            if len(steps) > 1:
                request_body += '\n    return results;'
        methods.append(f'''  /// apiId: {api.get("id") or upper_camel(origin)}
  /// bindingIds: {", ".join(binding.get("bindingIds", []))}
  Future<Object?> {method_name}() async {{
{request_body}
  }}''')
    methods_text = "\n\n".join(methods) if methods else "  // No API bindings were generated."
    config_items = ", ".join(f"'{escape_dart_string(key)}': '{escape_dart_string(value)}'"
                             for key, value in sorted(screens_manifest.get("localConfig", {}).items()))
    sdk_header = '\n'.join(sorted(imports)) + '\n\n' if imports else ''
    constructor = ('  AppApiBindingCoordinator(this.sources, {SdkApiClient? client})\n'
                   '      : client = client ?? ' + sdk['sdkName'] + '.create().apiClient;\n\n  final SdkApiClient client;') if sdk else '  AppApiBindingCoordinator(this.sources);'
    code = f'''{sdk_header}final Map<String, dynamic> _generatedLocalConfig = {{{config_items}}};

/// Deterministic API binding slots generated from app_api_bindings.json.
/// Screen-specific wiring should call these methods from the generated Flutter layer.
class AppApiBindingCoordinator {{
{constructor}

  final BindingValueSources sources;

{methods_text}
}}

class BindingValueSources {{
  BindingValueSources({{
    this.state = const {{}},
    this.route = const {{}},
    this.flow = const {{}},
    this.session = const {{}},
    Map<String, dynamic> localConfig = const {{}},
    this.device = const {{}},
    this.paging = const {{}},
    this.cache = const {{}},
    this.response = const {{}},
    this.computed = const {{}},
    this.form = const {{}},
    this.manual = const {{}},
    this.integrationPoints = const EmptyBindingIntegrationPoints(),
  }}) : localConfig = {{..._generatedLocalConfig, ...localConfig}};

  final Map<String, dynamic> state;
  final Map<String, dynamic> route;
  final Map<String, dynamic> flow;
  final Map<String, dynamic> session;
  final Map<String, dynamic> localConfig;
  final Map<String, dynamic> device;
  final Map<String, dynamic> paging;
  final Map<String, dynamic> cache;
  final Map<String, dynamic> response;
  final Map<String, dynamic> computed;
  final Map<String, dynamic> form;
  final Map<String, dynamic> manual;
  final BindingIntegrationPoints integrationPoints;
}}

/// External integration points used by generated bindings.
///
/// Device/SMS/contact collection is Android-native work and must be implemented
/// in Kotlin. Flutter projects should call a MethodChannel or custom plugin whose
/// Android implementation is Kotlin, then return a request payload compatible
/// with the generated submitInfo API SDK adapter.
abstract class BindingIntegrationPoints {{
  const BindingIntegrationPoints();

  Future<Map<String, dynamic>> collectSubmitInfoPayload({{
    required String bindingId,
    required BindingValueSources sources,
  }});
}}

class EmptyBindingIntegrationPoints extends BindingIntegrationPoints {{
  const EmptyBindingIntegrationPoints();

  @override
  Future<Map<String, dynamic>> collectSubmitInfoPayload({{
    required String bindingId,
    required BindingValueSources sources,
  }}) async {{
    throw UnimplementedError(
      'SubmitInfo collection integration point is not implemented. '
      'Flutter must call a Kotlin-backed bridge/plugin for native collection.',
    );
  }}
}}
'''
    from .flutter_protocol_literals import protect_dart_protocol, protocol_fields
    return protect_dart_protocol(code, {origin: api['id'] for origin, api in apis.items()},
                                 protocol_fields(api_manifest))


# ---------- Plan / output ----------


def reset_integration_output(source_app_input: Path, integration_output: Path) -> Dict[str, Any]:
    """Copy and verify the final disk artifact before any integration rewrites."""
    from .common_utils import verified_copy_app_artifact
    return verified_copy_app_artifact(source_app_input, integration_output)


def install_sdk_app_info_provider(project_dir: Path, sdk_package: str) -> None:
    """The SDK sources are embedded in the app module, so copy its provider declaration."""
    import xml.etree.ElementTree as ET

    path = project_dir / 'app/src/main/AndroidManifest.xml'
    sdk_provider = f'{sdk_package}.SdkAppInfoProvider'
    ns = '{http://schemas.android.com/apk/res/android}'
    app = ET.parse(path).getroot().find('application')
    if app is None:
        raise ValueError('App manifest has no application element for SDK app metadata')
    if any(item.get(ns + 'name') == sdk_provider for item in app.findall('provider')):
        return
    source = path.read_text(encoding='utf-8')
    ending = '</application>'
    if source.count(ending) != 1:
        raise ValueError('App manifest has no unique application closing tag')
    declaration = (f'    <provider android:name="{sdk_provider}"\n'
                   f'            android:authorities="${{applicationId}}.{sdk_package}.app-info"\n'
                   '            android:exported="false" />\n    ')
    path.write_text(source.replace(ending, declaration + ending), encoding='utf-8')


def copy_api_sdk_source_into_android_project(api_manifest_path: Path, project_dir: Path) -> Optional[Path]:
    """把 API SDK 源码复制进 APP module，确保 coordinator 的 API imports 可解析。"""
    source_root = api_manifest_path.parent / "source" / "src" / "main" / "java"
    if not source_root.exists():
        log(f"API SDK source root not found, skip copy: {source_root}")
        return None
    target_root = project_dir / "app" / "src" / "main" / "java"
    target_root.mkdir(parents=True, exist_ok=True)
    from .android_utils import read_android_sdk_dependencies, merge_android_sdk_dependencies
    dependencies = read_android_sdk_dependencies(api_manifest_path)
    merge_android_sdk_dependencies(project_dir, dependencies)
    (project_dir / 'api_sdk_dependencies.json').write_text(json.dumps(dependencies, indent=2), encoding='utf-8')
    from .protobuf_bindings import install_protobuf_sources
    dependencies_path = api_manifest_path.parent / 'sdk_dependencies.json'
    toolchain = load_json(dependencies_path).get('toolchain', {}) if dependencies_path.is_file() else {}
    install_protobuf_sources(project_dir, api_manifest_path.parent / 'source', toolchain.get('protobuf'))
    shutil.copytree(source_root, target_root, dirs_exist_ok=True)
    manifest = load_json(api_manifest_path)
    sdk_package = manifest.get('packageName', '')
    sdk_package_root = source_root / package_to_path(sdk_package)
    if sdk_package and any((sdk_package_root / f'SdkAppInfoProvider.{extension}').is_file()
                           for extension in ('kt', 'java')):
        install_sdk_app_info_provider(project_dir, sdk_package)
    generated = target_root / package_to_path(sdk_package) / 'generated'
    customization = generated / 'SdkRequestCustomizationConfig.kt'
    if customization.is_file():
        code = customization.read_text(encoding='utf-8')
        normalized = re.sub(r'(val \w+: Set<String> = )emptyList\(\)\.toSet\(\)', r'\1emptySet()', code)
        if code != normalized:
            write_file(normalized, customization)
    video = next((api for api in manifest.get('apis', []) if api.get('originUri') == '/user/uploadAndVerifyVideo'
                  and api.get('protocol') == 'MULTIPART'), {})
    upload = generated / 'entity/UserUploadAndVerifyVideoRequest.kt'
    if upload.is_file() and video.get('requestEntity') == upload.stem:
        fields = {field.get('path'): field.get('type') for field in video.get('requestFields', [])}
        code = upload.read_text(encoding='utf-8')
        if fields == {'idCardVideo': 'File', 'matiCheckId': 'String', 'videoType': 'String'} and re.fullmatch(
            r'\s*package [\w.]+\s+class UserUploadAndVerifyVideoRequest\s*', code
        ):
            normalized = code.rstrip() + '''(
    val idCardVideo: java.io.File? = null,
    val matiCheckId: String? = null,
    val videoType: String? = null
)
'''
            write_file(normalized, upload)
    from .integration_contracts import normalize_sdk_coroutine_opt_in
    for source in target_root.rglob('OkHttpTransport.kt'):
        text=source.read_text(encoding='utf-8')
        updated=normalize_sdk_coroutine_opt_in(text)
        if updated!=text:write_file(updated,source)
    return target_root


def render_java_sdk_error_access(api_package: str) -> str:
    """Typed same-package bridge for the Java SDK's package-private exceptions."""
    return f'''package {api_package};

public final class BindingSdkErrorAccess {{
    private BindingSdkErrorAccess() {{}}

    public static String code(Throwable error) {{
        return error instanceof SdkBusinessException
            ? ((SdkBusinessException) error).getCode() : null;
    }}

    public static String message(Throwable error) {{
        return error instanceof SdkBusinessException
            ? ((SdkBusinessException) error).getBusinessMessage() : null;
    }}
}}
'''


def resolve_integration_output_dir(integration_output_base: Optional[str], appid: str) -> Path:
    """将 integration 输出基目录解析为最终目录：<integration-output>/<appid>。"""
    appid = str(appid or "").strip()
    if not appid:
        raise ValueError("Missing appid for integration output path")
    base = Path(integration_output_base) if integration_output_base else Path("outputs") / "integration_2"
    return base / appid


def build_gitlab_repo_file_path(appid: str, app_version: str, app_generation_version: str,
                                api_generation_version: str, version: str) -> str:
    """构造 GitLab 仓库内 zip 文件路径。"""
    clean_appid = str(appid or "").strip().strip("/")
    if not clean_appid:
        raise ValueError("Missing appid for GitLab repo file path")
    parts = [
        clean_appid,
        str(app_version or "1.0.0").strip(),
        str(f"app_v{app_generation_version or '1'}").strip(),
        str(f"api_v{api_generation_version or '1'}").strip(),
        str(f"v{version or '1'}").strip(),
    ]
    return f"{clean_appid}/{'_'.join(parts)}.zip"


def upload_integration_to_gitlab(integration_output: Path, appid: str, app_version: str,
                                 app_generation_version: str, api_generation_version: str,
                                 version: str, gitlab_project_id: str = "1609",
                                 gitlab_branch: str = "master") -> Dict[str, Any]:
    """压缩 integration/<appid> 目录并上传到 GitLab。"""
    from .git_utils import upload_file_to_gitlab

    repo_file_path = build_gitlab_repo_file_path(
        appid=appid,
        app_version=app_version,
        app_generation_version=app_generation_version,
        api_generation_version=api_generation_version,
        version=version,
    )
    success, error, download_url = upload_file_to_gitlab(
        project_id=gitlab_project_id,
        file=zip_dir_to_bytes(dir_path=integration_output),
        repo_file_path=repo_file_path,
        branch=gitlab_branch,
    )
    result = {
        "projectId": gitlab_project_id,
        "branch": gitlab_branch,
        "repoFilePath": repo_file_path,
        "success": success,
        "error": error,
        "downloadUrl": download_url,
    }
    if success:
        log("stage=upload status=passed")
    else:
        log("stage=upload status=failed", level=30)
    return result


def build_integration_plan(bindings_manifest: Dict[str, Any], api_manifest: Dict[str, Any],
                           screens_manifest: Dict[str, Any], generated_files: List[str],
                           effective_bindings: Optional[List[Dict[str, Any]]] = None,
                           skipped_bindings: Optional[List[Dict[str, Any]]] = None,
                           validation_result: Optional[Dict[str, Any]] = None,
                           slot_wiring: Optional[List[Dict[str, Any]]] = None) -> Dict[str, Any]:
    """生成机器可读的集成计划，后续插槽补全可以继续读取。"""
    apis = api_by_origin(api_manifest)
    bindings = effective_bindings if effective_bindings is not None else [
        b for b in bindings_manifest.get("bindings", []) or [] if isinstance(b, dict)
    ]
    items = []
    for binding in bindings:
        origin = selected_origin_uri(binding)
        api = apis.get(origin)
        items.append({
            "id": binding.get("id"),
            "interactionId": binding.get("interactionId"),
            "pageId": binding.get("pageId"),
            "eventId": binding.get("eventId"),
            "screen": binding.get("screen"),
            "componentId": binding.get("componentId"),
            "event": binding.get("event"),
            "action": binding.get("action"),
            "originUri": origin,
            "apiId": api.get("id") if api else None,
            "status": "generated" if (api and origin) or is_local_business_binding(binding) else "skipped",
            "skipReason": None if (api and origin) or is_local_business_binding(binding) else "missing selectedApi or api_manifest entry",
            "actionKey": binding.get("actionKey"),
            "businessPolicy": binding.get("policy"),
            "apiRequired": binding.get("apiRequired", True),
            "executionMode": binding.get("executionMode") or "single",
            **({"anonymousTokenTtlSeconds": binding.get("anonymousTokenTtlSeconds")}
               if binding.get("actionKey") == "auth.otp.send" else {}),
            "requestMapping": binding.get("requestMapping", []),
            "steps": binding.get("steps", []),
            "onErrorSteps": binding.get("onErrorSteps", []),
            "success": binding.get("success", {}),
        })
    return {
        "schemaVersion": 1,
        "kind": "app_binding_code_generation_plan",
        "module": "api",
        "appid": screens_manifest.get("appid") or api_manifest.get("appid") or bindings_manifest.get("appid"),
        "platform": screens_manifest.get("platform"),
        "architecture": screens_manifest.get("architecture"),
        "language": screens_manifest.get("language"),
        "apiLanguage": api_manifest.get("language"),
        "policy": {
            "requiresPageBindingHints": False,
            "missingBindingHintsBehavior": "use_explicit_interaction_id_and_typed_ui_event",
            "codeGeneratorDoesNotInferMissingBindings": True,
        },
        "generatedFiles": generated_files,
        "bindings": items,
        "skippedScreens": bindings_manifest.get("skippedScreens", []),
        "nonApiEvents": bindings_manifest.get("nonApiEvents", []),
        "unresolvedEvents": bindings_manifest.get("unresolvedEvents", []),
        "skippedBindings": skipped_bindings or [],
        "validation": validation_result or {},
        "slotWiring": slot_wiring or [],
    }


@_logged_operation("generation")
def generate_binding_code(
        screens_manifest_path: str,
        api_manifest_path: Optional[str],
        bindings_path: Optional[str],
        app_input_dir: str,
        integration_output_dir: Optional[str] = None,
        package_name: Optional[str] = None,
        overwrite: bool = True,
        validation_level: str = "manifest",
        app_version: str = "1.0.0",
        app_generation_version: str = "1",
        api_generation_version: str = "1",
        version: str = "1",
        gitlab_project_id: str = "1609",
        gitlab_branch: str = "master",
        verify_build: bool = True,
        auto_fix_build: bool = True,
        max_fix_rounds: Optional[int] = None,
        build_command: Optional[str] = None,
        build_timeout_seconds: int = 600,
        fail_on_build_error: bool = False,
        repair_agent_command: Optional[str] = None,
        repair_agent_timeout_seconds: int = 300,
        max_agent_rounds: Optional[int] = None,
        repair_time_budget_seconds: Optional[int] = None,
        max_repair_cycles: Optional[int] = 10,
        repair_agent_backend: str = "openhands",
        repair_skill_dir: Optional[str] = None,
        repair_skill_url: Optional[str] = None,
        repair_agent_max_iterations: int = 20,
        repair_agent_python: Optional[str] = None,
        rc_input: Optional[str] = None,
        appid: Optional[str] = None,
) -> Dict[str, Any]:
    """普通函数入口，供 XXL_JOB 或其他 Python 脚本调用。

    Default: independently compile/analyze, repair with fresh diagnostics until
    compiler + Android packaging pass, without total round/time caps. None limit
    values mean unlimited; supplied integers are explicit finite overrides.
    Individual commands remain bounded and terminal blockers remain failures,
    not a universal guarantee. Explicit verify_build=False preserves offline
    generation compatibility (validation_level="compile" still verifies).
    """
    from .common_utils import validate_risk_control_options
    validate_risk_control_options(rc_input)
    validate_input_path(app_input_dir, "app_input_dir", kind="directory", required=True)
    validate_input_path(screens_manifest_path, "screens_manifest_path", required=True)
    validate_input_path(api_manifest_path, "api_manifest_path")
    validate_input_path(bindings_path, "bindings_path")
    validation_level = str(validation_level or "manifest").strip().lower()
    if validation_level not in SUPPORTED_VALIDATION_LEVELS:
        raise ValueError(f"Unsupported validation_level: {validation_level}. Expected one of {sorted(SUPPORTED_VALIDATION_LEVELS)}")
    from .common_utils import prepare_risk_control_input, resolve_integration_local_config, validate_app_framework_input
    screens_manifest = load_json(Path(screens_manifest_path))
    validate_app_framework_input(screens_manifest)
    api_enabled = api_manifest_path is not None
    if not api_enabled:
        log("stage=api status=skipped reason=api_input_unavailable")
    with _log_stage("manifests") as stage:
        api_manifest = load_json(Path(api_manifest_path)) if api_manifest_path is not None else None
        bindings_manifest = load_json(Path(bindings_path)) if bindings_path is not None else {}
        if api_enabled:
            assert api_manifest is not None and bindings_manifest is not None
        stage.update(screens=len(screens_manifest.get("screens", []) or []),
                     apis=len(api_manifest.get("apis", []) or []) if api_manifest is not None else 0,
                     bindings=len(bindings_manifest.get("bindings", []) or []) if bindings_manifest is not None else 0)
    appid = str(screens_manifest.get("appid") or (api_manifest or {}).get("appid")
                or bindings_manifest.get("appid") or appid or "app")
    with _log_stage("local_config") as stage:
        local_config = resolve_integration_local_config(screens_manifest, appid)
        local_config.setdefault("pageSize", 20)
        screens_manifest.setdefault("appid", appid)
        screens_manifest["localConfig"] = local_config
        stage.update(appid=appid, keys=",".join(sorted(local_config)))
    risk_control = prepare_risk_control_input(rc_input, logger=log)
    selected_modules = (["api"] if api_enabled else []) + (["rc"] if risk_control['status'] == 'ready' else [])
    source_app_input = Path(app_input_dir)
    with _log_stage("technology") as stage:
        platform, architecture, app_language = validate_technology_contract(screens_manifest, api_manifest)
        stage.update(platform=platform, architecture=architecture, language=app_language)
    if platform in {"android", "flutter"}:
        source_project = project_dir_from_app_input(source_app_input)
        source_roots = [source_project / "lib"] if platform == "flutter" else [source_project / "app/src/main/java", source_project / "app/src/main/kotlin"]
        suffix = "*.dart" if platform == "flutter" else "*.java" if app_language == "java" else "*.kt"
        page_sources = [{"path": str(path), "content": path.read_text(encoding="utf-8")}
                        for root in source_roots for path in root.rglob(suffix)]
        with _log_stage("page_state_validation") as stage:
            validate_page_state_ownership(page_sources, platform, screens_manifest.get("architecture"))
            stage["source_files"] = len(page_sources)
    integration_output = resolve_integration_output_dir(integration_output_dir, appid)
    raw_bindings = [b for b in (bindings_manifest or {}).get("bindings", []) or [] if isinstance(b, dict)]
    ui_contract = None
    if platform == "compose":
        from .integration_contracts import load_contract
        contract_path = source_app_input / "ui_binding_manifest.json"
        if contract_path.exists():
            ui_contract = load_contract(contract_path)
        elif screens_manifest.get("uiBindingContract"):
            ui_contract = screens_manifest["uiBindingContract"]
    from .integration_contracts import prepare_framework2_bindings
    ui_contract, raw_bindings = prepare_framework2_bindings(screens_manifest, ui_contract, raw_bindings)
    for binding in raw_bindings:
        if not binding.get('interactionId'):
            binding['uiContractIssue'] = 'No explicit interactionId for this binding'
    contract_wiring_report = None
    with _log_stage("binding_filter") as stage:
        bindings = [binding for binding in raw_bindings if not binding.get('uiContractIssue')]
        stage.update(raw=len(raw_bindings), effective=len(bindings), skipped=len(raw_bindings) - len(bindings))
    with _log_stage("input_copy") as stage:
        marker_path = source_app_input / "app_artifact_manifest.json"
        if marker_path.exists():
            marker = json.loads(marker_path.read_text(encoding="utf-8"))
            if marker.get("buildStatus") == "failed":
                raise ValueError("Upstream APP compilation failed; repair and verify the APP before integration")
        input_copy_verification = reset_integration_output(source_app_input, integration_output)
        project_dir = project_dir_from_app_input(integration_output)
        stage.update(source=source_app_input, output=integration_output, project=project_dir,
                     verification=input_copy_verification["status"], mode=input_copy_verification["mode"],
                     files=input_copy_verification["fileCount"])
    from .integration_contracts import (build_integration_wiring_statistics, framework2_actions,
                                        load_prototype_wiring, mark_framework2_placeholders,
                                        startup_interaction_id, wire_prototype_validations)
    prototype_points, prototype_issues = load_prototype_wiring(integration_output, screens_manifest)
    navigation_path = integration_output / 'interaction_navigation.json'
    navigation_evidence = screens_manifest.get('interactionNavigation') or {}
    if navigation_path.is_file():
        try:
            extracted_navigation = load_json(navigation_path)
            if not isinstance(extracted_navigation, dict):
                raise ValueError('Expected navigation evidence object')
            navigation_evidence = extracted_navigation
        except (ValueError, OSError) as error:
            prototype_issues.append(f'Could not read interaction navigation evidence: {error}')
    prototype_rules = bindings_manifest.get('prototypeValidationRules',
                                            navigation_evidence.get('prototypeValidationRules', []))
    _, _, prototype_changes = wire_prototype_validations(project_dir, prototype_points, prototype_rules)
    if platform == 'flutter' and api_enabled:
        # Recover metadata only after the finalized APP copy has been verified.
        from .common_utils import normalize_sms_request_bindings
        recovered_bindings = normalize_sms_request_bindings(bindings, api_manifest)
        for binding, recovered in zip(bindings, recovered_bindings):
            binding.clear()
            binding.update(recovered)
    from .common_utils import strip_legacy_app_local_config
    strip_legacy_app_local_config(project_dir)
    if platform == 'android':
        from .android_phone_input import normalize_android_phone_project
        normalize_android_phone_project(project_dir)
    if platform == "compose":
        # Recover old builder layouts only on the verified integration copy.
        # Builder uses the same normalizer before publication/cache replay.
        from .compose_utils import normalize_compose_single_line_input_layout
        for source in iter_kotlin_files(project_dir):
            original = source.read_text(encoding="utf-8")
            normalized = normalize_compose_single_line_input_layout(original)
            if normalized != original:
                write_file(normalized, source)
    if platform in {"android", "flutter"}:
        if platform == "android":
            from .android_utils import normalize_android_single_line_input_layout as normalize_input_layout
            sources = list((project_dir / "app/src/main/res").rglob("*.xml"))
            if app_language == 'java':
                sources.extend((project_dir / 'app/src/main/java').rglob('*.java'))
        else:
            from .flutter_utils import normalize_flutter_single_line_input_layout as normalize_input_layout
            sources = (project_dir / "lib").rglob("*.dart")
        layout_issues = []
        for source in sources:
            original = source.read_text(encoding="utf-8")
            issues = []
            normalized = normalize_input_layout(original, issues=issues)
            layout_issues.extend(dict(issue, path=str(source.relative_to(project_dir))) for issue in issues)
            if normalized != original:
                write_file(normalized, source)
        if layout_issues:
            write_file(json.dumps({"platform": platform, "issues": layout_issues}, ensure_ascii=False, indent=2),
                       integration_output / "input_layout_audit.json")
            log(f"Unresolved native input layout shapes: platform={platform} count={len(layout_issues)}")
    from .common_utils import normalize_splash_layout_files
    splash_sources = []
    source_extension = '.xml' if platform == 'android' else '.dart' if platform == 'flutter' else '.kt'
    for source in project_dir.rglob('*' + source_extension):
        if any(part in {'build', '.gradle', '.dart_tool'} for part in source.relative_to(project_dir).parts):
            continue
        splash_sources.append({'path': str(source.relative_to(project_dir)), 'content': source.read_text(encoding='utf-8')})
    splash_issues = []
    if app_language == 'java':
        from .android_utils import normalize_android_splash_layout
        for source in (project_dir / 'app/src/main/java').rglob('*Splash*.java'):
            issues = []
            normalize_android_splash_layout(source.read_text(encoding='utf-8'), is_splash=True, issues=issues)
            splash_issues.extend(dict(issue, path=str(source.relative_to(project_dir))) for issue in issues)
    normalize_splash_layout_files(splash_sources, screens_manifest.get('screens', []), platform, issues=splash_issues)
    for source in splash_sources:
        target = project_dir / source['path']
        if target.read_text(encoding='utf-8') != source['content']:
            write_file(source['content'], target)
    if splash_issues:
        write_file(json.dumps({'platform': platform, 'issues': splash_issues}, ensure_ascii=False, indent=2),
                   integration_output / 'splash_layout_audit.json')
        log(f"Unresolved splash layout shapes: platform={platform} count={len(splash_issues)}")
    write_file(json.dumps(screens_manifest, ensure_ascii=False, indent=2), integration_output / "screens_manifest.json")
    collection_bindings = risk_control_bindings(bindings)
    with _log_stage("manifest_validation") as stage:
        if api_manifest is not None and (app_language == 'kotlin'
                                         or platform == 'android' and 'nativeBusinessContract' in screens_manifest):
            from .protobuf_bindings import attach_protobuf_contracts
            attach_protobuf_contracts(api_manifest, Path(api_manifest_path).parent / 'source')
        validation_result = validate_binding_manifest(bindings, api_manifest) if api_manifest is not None else {"errors": [], "warnings": [], "status": "skipped"}
        if api_enabled:
            sdk_source = Path(api_manifest_path).parent / 'source'
            if platform == 'flutter':
                sdk_name = re.sub(r'(?<!^)(?=[A-Z])', '_', str(api_manifest.get('sdkName') or '')).lower()
                sdk_present = bool(sdk_name and (sdk_source / 'lib' / (sdk_name + '.dart')).is_file()
                                   and (sdk_source / 'lib/sdk_api_client.dart').is_file())
            else:
                sdk_present = any((sdk_source / 'src/main/java').rglob('*.' + ('java' if app_language == 'java' else 'kt')))
            if not sdk_present:
                validation_result['errors'].extend(
                    {'bindingId': binding.get('id'), 'reason': 'API SDK native sources are missing'}
                    for binding in bindings
                    if not any(item.get('bindingId') == binding.get('id') for item in validation_result['errors'])
                )
                api_enabled = False
                selected_modules.remove('api')
                stage['sdk_sources'] = 'missing'
        if not api_enabled:
            for binding in bindings:
                if not any(item.get('bindingId') == binding.get('id') for item in validation_result['errors']):
                    validation_result['errors'].append({'bindingId': binding.get('id'), 'reason': 'No API SDK supplied'})
        invalid_ids = {item['bindingId'] for item in validation_result['errors']}
        bindings = [binding for binding in bindings if str(binding.get('id') or binding.get('action') or '') not in invalid_ids]
        stage.update(errors=len(validation_result['errors']), warnings=len(validation_result.get('warnings', [])),
                     deferred=len(invalid_ids))
    rc_bindings = risk_control_bindings(bindings) if api_enabled else collection_bindings
    if risk_control["status"] == "ready":
        identity = risk_control["manifest"].get("identity", {})
        if str(identity.get("app_id") or "") != appid:
            raise ValueError("Risk-control artifact app_id does not match application manifest")
        for binding in rc_bindings:
            binding["riskControl"] = {
                "status": "ready", "features": risk_control["features"],
                "permissions": risk_control["permissions"],
            }
    else:
        # Analysis-side plans never imply an installed collector or permissions.
        for binding in rc_bindings:
            binding.pop("riskControl", None)
    risk_control_report = {"status": risk_control["status"], "reason": risk_control.get("reason"),
                           "features": risk_control.get("features", []), "bindings": []}
    collector_events = risk_control_bindings([binding for binding in raw_bindings if binding.get('interactionId')])
    risk_control_report["requiredBindings"] = [
        {"bindingId": key, "screen": event.get("screen"), "interactionId": event.get("interactionId"),
         "capability": "collectSubmitInfoPayload"}
        for key, event in {item["id"]: item for item in collector_events if item.get("id")}.items()
    ]
    navigation_actions = navigation_actions_from_manifest(screens_manifest)
    route_bindings = bindings + navigation_action_route_bindings(navigation_actions)
    generated_binding_ids = {id(binding) for binding in bindings}
    skipped_bindings = [
        {
            "id": binding.get("id"),
            "screen": binding.get("screen"),
            "reason": binding.get('uiContractIssue') or (
                "API mapping requires review" if str(binding.get('id') or binding.get('action') or '') in invalid_ids
                else "No explicit interactionId for this binding"),
        }
        for binding in raw_bindings
        if id(binding) not in generated_binding_ids
    ]

    with _log_stage("code_generation") as generation_summary:
        generated_files: List[str] = sorted(prototype_changes)
        if platform == 'flutter':
            from .flutter_utils import ensure_flutter_android_launcher_dsl
            launcher_dsl = ensure_flutter_android_launcher_dsl(project_dir)
            if launcher_dsl is not None:
                generated_files.append(str(launcher_dsl))
        slot_wiring: List[Dict[str, Any]] = []
        resolved_package = package_name or screens_manifest.get("namespace") or infer_android_package(project_dir, "")
        java_wiring = {'wired': [], 'unresolved': [], 'generatedFiles': []}
        target = None
        code = None
        flutter_sdk = None
        flutter_page_wiring = {'wired': [], 'unresolved': [], 'generatedFiles': []}
        native_business_wiring = {'wired': [], 'unresolved': [], 'generatedFiles': []}
        if not api_enabled and risk_control['status'] == 'ready':
            if platform == "flutter":
                from .flutter_utils import install_flutter_risk_control
                installed_rc = install_flutter_risk_control(project_dir, resolved_package, risk_control, rc_bindings)
                wiring = {"wired": [], "unresolved": installed_rc.get("unresolved", [])}
            else:
                from .android_utils import install_risk_control_android
                installed_rc = install_risk_control_android(project_dir, resolved_package, risk_control, app_language)
                wiring = {"wired": [], "unresolved": [{"reason": "native_holder_only_manual_page_hook_required"}]}
                if app_language == 'java':
                    from .android_utils import apply_java_android_binding_wiring
                    wiring = apply_java_android_binding_wiring(project_dir, resolved_package, rc_bindings, risk_control['permissions'], api_enabled=False)
                if platform == "compose":
                    from .compose_utils import apply_compose_risk_control_collection_wiring
                    wiring = apply_compose_risk_control_collection_wiring(project_dir, resolved_package, rc_bindings, risk_control['permissions'])
            generated_files.extend(installed_rc['generatedFiles'])
            generated_files.extend(wiring.get('generatedFiles', []))
            risk_control_report.update(installed_rc)
            risk_control_report.update(status="ready", wiring=wiring, submission="manual_api_hook_required")
        elif api_enabled:
            assert api_manifest is not None and api_manifest_path is not None
            if platform == "flutter":
                from .flutter_utils import install_flutter_api_sdk
                with _log_stage('sdk_copy') as stage:
                    flutter_sdk = install_flutter_api_sdk(Path(api_manifest_path), project_dir)
                    stage.update(status='completed', source_files=flutter_sdk['sourceFileCount'], target=flutter_sdk['packagePath'])
                generated_files.extend(flutter_sdk['generatedFiles'])
                code = render_dart(bindings, api_manifest, screens_manifest, sdk=flutter_sdk)
                if risk_control['status'] == 'ready':
                    from .flutter_utils import install_flutter_risk_control, wire_flutter_risk_control_binding
                    installed_rc = install_flutter_risk_control(project_dir, resolved_package, risk_control, rc_bindings)
                    code = wire_flutter_risk_control_binding(code)
                    generated_files.extend(installed_rc['generatedFiles'])
                    risk_control_report.update(installed_rc)
                    risk_control_report.update(status='ready', submission='manual_api_hook_required',
                                               wiring={'wired': [], 'unresolved': installed_rc.get('unresolved', [])})
                target = project_dir / "lib/integration/api/app_api_binding_coordinator.dart"
            else:
                with _log_stage("sdk_copy") as stage:
                    copied_api_root = copy_api_sdk_source_into_android_project(Path(api_manifest_path), project_dir)
                    stage.update(status="completed" if copied_api_root else "skipped", target=copied_api_root or "none")
                if copied_api_root:
                    generated_files.append(str(copied_api_root))
                    if str(api_manifest.get("language") or "kotlin").lower() == "java":
                        api_package = str(api_manifest.get("packageName") or "")
                        bridge = copied_api_root / package_to_path(api_package) / "BindingSdkErrorAccess.java"
                        write_file(render_java_sdk_error_access(api_package), bridge)
                        generated_files.append(str(bridge))
                generated_files.extend(apply_kotlin_generated_source_safety_fixes(project_dir))
                fallback_package = default_app_package(api_manifest, appid)
                resolved_package = package_name or screens_manifest.get("namespace") or infer_android_package(project_dir, fallback_package)
                # 上游 app_builder 产物可能已经存在可确定修复的语法/签名问题；必须在事件接线前修复，
                # 否则按钮文案等无法被安全识别，只会留下 TODO(binding-slot)。
                generated_files.extend(fix.get("file", "") for fix in apply_level1_build_fixes(project_dir, resolved_package))
                if app_language == 'java':
                    from .android_utils import render_java_android_binding_sources
                    java_sources = render_java_android_binding_sources(resolved_package, api_manifest, bindings, local_config)
                    for java_name, java_code in java_sources.items():
                        java_target = project_dir / 'app/src/main/java' / package_to_path(resolved_package + '.integration.api') / java_name
                        write_file(java_code, java_target)
                        generated_files.append(str(java_target))
                    code = None
                elif platform == 'android' and screens_manifest.get('nativeBusinessContract'):
                    # Android Views owns API calls through Builder2Business. Its
                    # session/cache implementation is generated with that port.
                    code = None
                else:
                    code = render_kotlin(bindings, api_manifest, screens_manifest, resolved_package)
                if risk_control["status"] == "ready":
                    from .android_utils import install_risk_control_android
                    installed_rc = install_risk_control_android(project_dir, resolved_package, risk_control, app_language)
                    installed_rc["appLanguage"] = app_language
                    generated_files.extend(installed_rc["generatedFiles"])
                    if rc_bindings and code is not None:
                        code = connect_risk_control_coordinator(code, installed_rc)
                    risk_control_report.update(installed_rc)
                    risk_control_report["status"] = "ready"
                target = (project_dir / "app/src/main/java" / package_to_path(f"{resolved_package}.integration.api")
                          / "AppApiBindingCoordinator.kt") if code is not None else None
                if platform=='compose' and target is not None and code is not None:
                    # The semantic candidate must contain the coordinator/flow types before
                    # inspecting adapters or compiling. The final write retains existing order.
                    write_file(code,target)
                if app_language == 'java':
                    from .android_utils import apply_java_android_binding_wiring
                    java_wiring = apply_java_android_binding_wiring(project_dir, resolved_package, bindings, risk_control.get('permissions', []), api_enabled=True, rc_enabled=risk_control['status'] == 'ready', api_manifest=api_manifest)
                    generated_files.extend(java_wiring['generatedFiles'])
                    slot_wiring = java_wiring['wired']
                    if risk_control['status'] == 'ready': risk_control_report['wiring'] = java_wiring
                with _log_stage("route_api_wiring") as stage:
                    if platform == "compose":
                        if screens_manifest.get("architecture") == "MVVM":
                            generated_files.extend(normalize_compose_screen_viewmodels(project_dir)["changedFiles"])
                        # The typed contract reads route values from the existing page model.
                        # Framework 2 owns the graph and its prototype destinations.
                        persisted_login_path = (project_dir / 'app/src/main/java'
                                                / package_to_path(resolved_package + '.authdata') / 'PersistedLogin.kt')
                        slots_code = render_kotlin_binding_slots(bindings, api_manifest, resolved_package, local_config,
                                                                persisted_login=persisted_login_path.is_file())
                        if risk_control_report["status"] == "ready" and rc_bindings:
                            slots_code = slots_code.replace(
                                "            formProvider = form,\n            integrationPoints = integrationPoints,",
                                "            formProvider = form,\n"
                                "            integrationPoints = if (integrationPoints === EmptyBindingIntegrationPoints) "
                                "RiskControlBindingIntegrationPoints(bindingContext.applicationContext) else integrationPoints,",
                            )
                        slots_target = project_dir / "app/src/main/java" / package_to_path(f"{resolved_package}.integration.api") / "AppApiBindingSlots.kt"
                        write_file(slots_code, slots_target)
                        generated_files.append(str(slots_target))
                        setup_target = project_dir / "app/src/main/java" / package_to_path(f"{resolved_package}.integration.api") / "AppApiBindingSetup.kt"
                        provider_changes, provider_installed = install_kotlin_compose_binding_provider(project_dir, resolved_package)
                        api_package = str(api_manifest.get("packageName") or f"{resolved_package}.api")
                        sdk_name = str(api_manifest.get("sdkName") or "NetworkUtils")
                        default_client_expr = infer_network_utils_client_expression(project_dir, api_package, sdk_name)
                        setup_code = render_kotlin_binding_setup(
                            resolved_package,
                            api_manifest,
                            include_manual_todo=not provider_installed,
                            default_client_expr=default_client_expr,
                        )
                        write_file(setup_code, setup_target)
                        generated_files.append(str(setup_target))
                        html_utils_target = project_dir / "app/src/main/java" / package_to_path(f"{resolved_package}.integration.api") / "HtmlAnnotatedStringUtils.kt"
                        write_file(render_kotlin_html_annotated_string_utils(resolved_package), html_utils_target)
                        generated_files.append(str(html_utils_target))
                        persistent_store_target = project_dir / "app/src/main/java" / package_to_path(f"{resolved_package}.integration.api") / "AppBindingPersistentStore.kt"
                        write_file(render_kotlin_persistent_store(resolved_package), persistent_store_target)
                        generated_files.append(str(persistent_store_target))
                        generated_files.extend(provider_changes)
                        if ui_contract is None:
                            contract_wiring_report = {"status": "unresolved", "mode": "framework2_contract",
                                "total": len(bindings), "wired": 0, "unresolved": [
                                    {"bindingId": b.get("id"), "reason": "explicit UI binding contract missing"} for b in bindings]}
                        else:
                            from .integration_contracts import apply_contract_bindings, build_contract_report
                            from .protobuf_bindings import install_kyc_profile_converters, install_page_refresh_converters
                            generated_converters = install_kyc_profile_converters(
                                project_dir, resolved_package, bindings, ui_contract, api_manifest)
                            generated_converters.extend(install_page_refresh_converters(
                                project_dir, resolved_package, bindings, ui_contract, api_manifest))
                            if generated_converters:
                                generated_files.extend(generated_converters)
                                write_file(json.dumps(ui_contract, ensure_ascii=False, indent=2),
                                           integration_output / 'ui_binding_manifest.json')
                            slot_wiring = apply_contract_bindings(project_dir, resolved_package, ui_contract, bindings, api_manifest)
                            contract_wiring_report = build_contract_report(slot_wiring)
                            if (contract_wiring_report['status'] != 'passed' and repair_agent_backend == 'openhands'
                                    and (verify_build or validation_level == 'compile')):
                                from .integration_contracts import repair_contract_wiring
                                with _log_stage('ui_contract_repair'):
                                    ui_contract, slot_wiring, semantic_repair_report = repair_contract_wiring(
                                        project_dir, resolved_package, ui_contract, bindings, api_manifest, screens_manifest,
                                        backend=repair_agent_backend, timeout_seconds=repair_agent_timeout_seconds,
                                        max_iterations=repair_agent_max_iterations, python=repair_agent_python)
                                write_file(json.dumps(semantic_repair_report, ensure_ascii=False, indent=2),
                                           integration_output / 'ui_binding_adapter_repair_report.json')
                                write_file(json.dumps(ui_contract, ensure_ascii=False, indent=2),
                                           integration_output / 'ui_binding_manifest.json')
                                contract_wiring_report = build_contract_report(slot_wiring)
                        # Route rewrites can recreate Screen calls. Repair against the final
                        # signatures after all API/event/navigation wiring has completed.
                        generated_files.extend(normalize_compose_screen_viewmodels(project_dir)["changedFiles"])
                        routes_file = project_dir / "app/src/main/java" / package_to_path(resolved_package + ".navigation") / "AppRoutes.kt"
                        if routes_file.exists():
                            route_code = routes_file.read_text(encoding="utf-8")
                            constants = dict(re.findall(r'const val (\w+)(?:\s*:\s*String)?\s*=\s*"([^"]+)"', route_code))
                            by_value = {value: name for name, value in constants.items()}
                            for source in (project_dir / "app/src/main/java").rglob("*.kt"):
                                text = source.read_text(encoding="utf-8")
                                updated = text
                                for name, value in (("Splash", "splash"), ("Permission", "permission"), ("Home", "home"), ("MobileInput", "mobile_input")):
                                    if name not in constants and value in by_value:
                                        updated = re.sub(r"\bAppRoutes\." + name + r"\b", "AppRoutes." + by_value[value], updated)
                                if updated != text:
                                    source.write_text(updated, encoding="utf-8")
                                    generated_files.append(str(source))

                    stage.update(route_bindings=len(route_bindings), navigation_actions=len(navigation_actions), slot_records=len(slot_wiring))

        if api_enabled and platform == 'android' and 'nativeBusinessContract' in screens_manifest:
            from .native_business_ports import wire_native_business
            native_business_wiring = wire_native_business(project_dir, screens_manifest, api_manifest, app_language)
            generated_files.extend(native_business_wiring['generatedFiles'])
        business_actions_report = None
        native_navigation = {'wired': [], 'unresolved': [], 'generatedFiles': []}
        native_graph = None
        if app_language == 'java':
            from .android_utils import audit_java_android_business_actions, apply_java_permission_startup_wiring, apply_java_android_navigation_actions, audit_java_android_navigation_graph
            native_actions = [dict(action, screen=action.get('screen') or screen.get('name')) for screen in screens_manifest.get('screens', []) for action in screen.get('navigationActions', []) or []]
            native_navigation = apply_java_android_navigation_actions(project_dir, resolved_package, native_actions) if native_actions else {'wired': [], 'unresolved': [], 'generatedFiles': []}
            generated_files.extend(native_navigation['generatedFiles'])
            permission_wiring = apply_java_permission_startup_wiring(project_dir, resolved_package)
            generated_files.extend(permission_wiring['generatedFiles'])
            native_graph = audit_java_android_navigation_graph(project_dir)
            business_actions_report = audit_java_android_business_actions(project_dir)
            business_actions_report['unresolved'].extend(native_graph['unresolved'])
            business_actions_report['unresolved'].extend(native_navigation['unresolved'])
            if any('permission' in str(screen.get('name', '')).lower() for screen in screens_manifest.get('screens', [])):
                business_actions_report['unresolved'].extend(permission_wiring['unresolved'])
            if api_enabled:
                business_actions_report['unresolved'].extend(java_wiring['unresolved'])
            else:
                business_actions_report['unresolved'].extend(risk_control_report.get('wiring', {}).get('unresolved', []))
            business_actions_report['status'] = 'unresolved' if business_actions_report['unresolved'] else 'passed'
            report_target = integration_output / 'viewmodel_business_completion_report.json'
            write_file(json.dumps(business_actions_report, ensure_ascii=False, indent=2), report_target)
            generated_files.append(str(report_target))
        generated_files.extend(normalize_route_constants(project_dir))
        if api_enabled and platform == "compose" and risk_control_report["status"] == "ready" and rc_bindings:
            # Business completion can recreate the ViewModel action assignment.
            from .compose_utils import apply_compose_risk_control_wiring
            rc_route = risk_control_post_submit_route(project_dir)
            decorated_bindings = [dict(binding, rcSlotMethod=kotlin_slot_method_name(binding),
                                       rcFunctionName=screen_name_to_function_name(str(binding.get("screen") or "")),
                                       rcPostSubmitRoute=rc_route) for binding in rc_bindings
                                  if binding.get("policy") != "loan_application_gate"]
            rc_wiring = apply_compose_risk_control_wiring(project_dir, resolved_package, decorated_bindings, risk_control["permissions"])
            generated_files.extend(rc_wiring.get("generatedFiles", []))
            risk_control_report["wiring"] = rc_wiring
            risk_control_report["postSubmitRoute"] = rc_route
        if target is not None:
            if target.exists() and not overwrite:
                raise FileExistsError(f"Output file already exists: {target}")
            assert code is not None
            write_file(code, target)
            generated_files.append(str(target))
        if platform == "flutter":
            from .flutter_utils import normalize_flutter_generated_annotations, wire_flutter_page_bindings
            flutter_page_wiring = wire_flutter_page_bindings(project_dir, bindings, flutter_sdk) if flutter_sdk else {'wired': [], 'unresolved': [], 'generatedFiles': []}
            if flutter_sdk:
                from .flutter_root_bindings import wire_flutter_root_bindings
                root_wiring = wire_flutter_root_bindings(project_dir, screens_manifest, api_manifest, flutter_sdk)
                for key in ('wired', 'unresolved', 'generatedFiles'):
                    flutter_page_wiring[key].extend(root_wiring[key])
                if root_wiring.get('protectedSources'):
                    flutter_page_wiring['protectedSources'] = root_wiring['protectedSources']
                if root_wiring.get('protocolLiteralProtection'):
                    flutter_page_wiring['protocolLiteralProtection'] = root_wiring['protocolLiteralProtection']
            generated_files.extend(flutter_page_wiring['generatedFiles'])
            generated_files.extend(str(path) for path in normalize_flutter_generated_annotations(project_dir))
            if flutter_sdk:
                from .flutter_protocol_literals import strip_flutter_sdk_comments
                generated_files.extend(str(path) for path in strip_flutter_sdk_comments(project_dir, flutter_sdk))
            if target is not None and target.is_file() and api_enabled:
                from hashlib import sha256
                from .flutter_protocol_literals import protocol_fields
                relative = target.relative_to(project_dir).as_posix()
                flutter_page_wiring.setdefault('protectedSources', {})[relative] = sha256(target.read_bytes()).hexdigest()
                protection = flutter_page_wiring.setdefault('protocolLiteralProtection', {
                    'status': 'passed', 'dartSources': [],
                    'routes': {api['originUri']: api['id'] for api in api_manifest.get('apis', [])},
                    'fields': sorted(protocol_fields(api_manifest)),
                })
                protection['dartSources'].append(relative)
        if platform == 'flutter' and flutter_sdk and risk_control_report.get('status') == 'ready':
            rc_wired = [item for item in flutter_page_wiring['wired'] if item['bindingId'] == 'home.check_credit_button.onClick']
            if rc_wired:
                risk_control_report.update(businessWiringStatus='passed', unresolved=[], submission='real_sdk_executeMap', wiring={'wired': rc_wired, 'unresolved': []})
        from .compose_utils import migrate_integration_permission_prechecks
        # The copied input may retain old integration helpers. Migrate only recognized branches.
        for source_path in project_dir.rglob('*'):
            if source_path.is_file() and source_path.suffix in {'.kt', '.java', '.dart', '.xml'} and not any(part in {'.gradle', 'build', '.dart_tool'} for part in source_path.relative_to(project_dir).parts):
                old_source = source_path.read_text(encoding='utf-8')
                new_source = migrate_integration_permission_prechecks(old_source) if source_path.suffix == '.kt' else old_source
                if new_source != old_source:
                    source_path.write_text(new_source, encoding='utf-8')
                    generated_files.append(str(source_path))
        generation_summary.update(generated_entries=len(generated_files), slot_records=len(slot_wiring))

    actions = navigation_evidence.get('actions') or framework2_actions(screens_manifest)
    navigation_evidence = dict(navigation_evidence, actions=actions)
    from .integration_contracts import permission_notice_continuation_ids, wire_dependent_option_catalogs
    from .local_option_catalogs import NATIVE_KYC_MANIFEST, require_declared_catalogs
    local_option_wiring, local_option_changes = wire_dependent_option_catalogs(
        project_dir, screens_manifest, ui_contract, platform=platform)
    requires_local_catalogs = platform in ('compose', 'flutter') or NATIVE_KYC_MANIFEST in screens_manifest
    if requires_local_catalogs:
        require_declared_catalogs(screens_manifest.get('dependentOptionCatalogs', []), local_option_wiring)
    generated_files.extend(sorted(local_option_changes))
    guarded_wiring = navigation_evidence.get('guardedPrototypeWiring') is True
    startup_id = startup_interaction_id(navigation_evidence)
    startup_options = {}
    if startup_id and platform == 'compose' and prototype_points:
        from .common_utils import bundled_resource

        startup_rule = next(rule for rule in load_json(bundled_resource(
            'resources/shared_business_binding_rules.json'))['rules'] if rule['actionKey'] == 'app.startup')
        startup_options = {'startup_id': startup_id, 'startup_wait_ms': startup_rule['maxSplashWaitMs']}
    wired_ids = {item.get('bindingId') for item in slot_wiring if item.get('status') == 'wired'}
    pending_bindings = [binding for binding in raw_bindings if binding.get('id') not in wired_ids]
    resolved_interactions = {binding['interactionId'] for binding in raw_bindings
                             if binding.get('interactionId') and binding.get('id') in wired_ids}
    resolved_interactions.update(item['interactionId'] for item in local_option_wiring
                                 if item['status'] == 'wired' and item.get('interactionId'))
    if platform == 'flutter' and flutter_sdk:
        resolved_interactions.update(item['interactionId'] for item in flutter_page_wiring['wired']
                                     if item.get('interactionId'))
    resolved_interactions.update(item['interactionId'] for item in native_business_wiring['wired'])
    permission_notice_continuations = permission_notice_continuation_ids(actions, ui_contract) - resolved_interactions
    _, _, fallback_changes = mark_framework2_placeholders(
        project_dir, app_language, resolved_package, prototype_points, actions, pending_bindings,
        resolved_interactions=resolved_interactions, guarded_wiring=guarded_wiring,
        permission_notice_continuations=permission_notice_continuations, **startup_options,
    )
    generated_files.extend(sorted(fallback_changes))
    plan_path = integration_output / "app_binding_code_generation_plan.json"
    generated_files.append(str(plan_path))
    if api_enabled:
        assert bindings_manifest is not None and api_manifest is not None
        plan = build_integration_plan(
            bindings_manifest,
            api_manifest,
            screens_manifest,
            generated_files,
            effective_bindings=bindings,
            skipped_bindings=skipped_bindings,
            validation_result=validation_result,
            slot_wiring=slot_wiring,
        )
    else:
        plan = {"appid": appid, "platform": platform, "architecture": architecture, "appLanguage": app_language,
                "generatedFiles": generated_files, "bindings": [], "validation": {"manifest": validation_result},
                "unresolvedEvents": bindings_manifest.get("unresolvedEvents", [])}
    if contract_wiring_report is not None:
        contract_report_path = integration_output / "ui_binding_contract_verification_report.json"
        write_file(json.dumps(contract_wiring_report, ensure_ascii=False, indent=2), contract_report_path)
        generated_files.append(str(contract_report_path))
        plan["uiBindingContractVerification"] = contract_wiring_report
    plan["selectedModules"] = selected_modules
    plan["apiIntegration"] = {"status": "ready" if api_enabled else "skipped",
                              "reason": ("valid_api_input" if api_enabled else
                                         "api_sdk_sources_missing" if api_manifest_path else "api_input_unavailable")}
    if platform == "compose" and contract_wiring_report is not None:
        plan["apiIntegration"]["businessWiringStatus"] = contract_wiring_report["status"]
    if flutter_sdk is not None:
        wired_ids = {item['bindingId'] for item in flutter_page_wiring['wired']}
        plan['unresolvedEvents'] = [event for event in plan.get('unresolvedEvents', [])
                                    if event.get('interactionId') not in resolved_interactions]
        remaining = [binding for binding in bindings if binding.get('id') not in wired_ids]
        plan['apiIntegration'].update(sdk=flutter_sdk,
            businessWiringStatus='unresolved' if remaining or plan['unresolvedEvents'] or flutter_page_wiring['unresolved'] else 'passed',
            pageWiring=flutter_page_wiring,
            unresolved=[{'bindingId': binding.get('id'), 'screen': binding.get('screen'),
                         'reason': 'manual_page_callback_state_session_success_policy_required'} for binding in bindings if binding.get('id') not in wired_ids])
        plan['apiIntegration']['unsupportedMethods'] = re.findall(r"Manual Flutter binding required: ([^']+)", code or '')
        from .flutter_utils import audit_flutter_binding_paths
        assert bindings_manifest is not None
        wiring_report = audit_flutter_binding_paths(
            project_dir, dict(bindings_manifest, unresolvedEvents=plan['unresolvedEvents']), flutter_page_wiring,
        )
        wiring_report_path = integration_output / 'binding_wiring_verification_report.json'
        write_file(json.dumps(wiring_report, ensure_ascii=False, indent=2), wiring_report_path)
        generated_files.append(str(wiring_report_path))
        plan['bindingWiringVerification'] = wiring_report
        plan['apiIntegration']['unresolved'] = [
            {'bindingId': item['bindingId'], 'screen': item.get('screen'), 'reason': item['reason']}
            for item in wiring_report['bindings'] if item['status'] == 'unresolved'
        ]
    plan["riskControl"] = risk_control_report
    plan["inputCopyVerification"] = input_copy_verification
    if business_actions_report is not None:
        plan["viewModelBusinessCompletion"] = business_actions_report
    if app_language == 'java':
        plan['nativeNavigationWiring'] = native_navigation
        plan['nativeNavigationGraphAudit'] = native_graph
        native_unresolved = list(java_wiring['unresolved'] if api_enabled else risk_control_report.get('wiring', {}).get('unresolved', []))
        native_unresolved.extend(native_navigation['unresolved'])
        wiring_report = {'status': 'unresolved' if native_unresolved else 'passed', 'total': len(bindings) if api_enabled else len(rc_bindings), 'wired': len(slot_wiring) if api_enabled else len(risk_control_report.get('wiring', {}).get('wired', [])), 'todo': len(native_unresolved), 'unresolved': native_unresolved,
                         'items': [dict(item, bindingId=item.get('id')) for item in slot_wiring]}
        wiring_report_path = integration_output / 'binding_wiring_verification_report.json'
        write_file(json.dumps(wiring_report, ensure_ascii=False, indent=2), wiring_report_path)
        generated_files.append(str(wiring_report_path))
        plan['bindingWiringVerification'] = wiring_report
    if 'nativeBusinessContract' in screens_manifest and platform == 'android' and api_enabled:
        report = plan.setdefault('bindingWiringVerification', {'status': 'passed', 'items': [], 'unresolved': []})
        report['items'].extend(native_business_wiring['wired'])
        report['unresolved'].extend(native_business_wiring['unresolved'])
        report['status'] = 'unresolved' if report['unresolved'] else 'passed'
        report.update(total=len(report['items']) + len(native_business_wiring['unresolved']),
                      wired=len(report['items']), todo=len(report['unresolved']))
        plan['apiIntegration']['pageWiring'] = native_business_wiring
    if platform == "compose":
        with _log_stage("wiring_report") as stage:
            wiring_report = build_binding_wiring_report(project_dir, slot_wiring)
            stage.update(status=wiring_report["status"], total=wiring_report["total"], wired=wiring_report["wired"], todo=wiring_report["todo"])
        wiring_report_path = integration_output / "binding_wiring_verification_report.json"
        write_file(json.dumps(wiring_report, ensure_ascii=False, indent=2), wiring_report_path)
        generated_files.append(str(wiring_report_path))
        plan["bindingWiringVerification"] = wiring_report
    from .android_manifest_rules import (
        ensure_debug_index_manifest, ensure_optional_hardware_features, validate_project_activity_declarations,
    )
    if platform == 'android' and screens_manifest.get('interactionNavigation', {}).get('prototypePageIndex'):
        ensure_debug_index_manifest(project_dir, resolved_package)
    if platform == 'android':
        from .android_ui_rules import normalize_android_design_styles
        normalize_android_design_styles(project_dir)
    ensure_optional_hardware_features(project_dir, platform)
    validate_project_activity_declarations(project_dir, platform, screens_manifest.get('namespace') or resolved_package)
    if platform == 'android':
        from .android_phone_input import verify_android_phone_project
        verify_android_phone_project(project_dir)
    effective_verify_build = bool(verify_build or validation_level == "compile")
    effective_fail_on_build_error = bool(fail_on_build_error or validation_level == "compile")
    if not effective_verify_build:
        log("stage=build status=skipped reason=verification_disabled duration_s=0.000")
    build_report = None
    build_report_path = integration_output / "build_verification_report.json"
    if effective_verify_build:
        try:
            build_report = verify_and_fix_build(
                project_dir=project_dir,
                platform=platform,
                package_name=resolved_package if platform != "flutter" else None,
                language=app_language,
                build_command=build_command,
                verify_build=True,
                auto_fix_build=auto_fix_build,
                max_fix_rounds=max_fix_rounds,
                build_timeout_seconds=build_timeout_seconds,
                repair_agent_command=repair_agent_command,
                repair_agent_timeout_seconds=repair_agent_timeout_seconds,
                max_agent_rounds=max_agent_rounds,
                repair_time_budget_seconds=repair_time_budget_seconds,
                max_repair_cycles=max_repair_cycles,
                repair_agent_backend=repair_agent_backend,
                repair_skill_dir=repair_skill_dir,
                repair_skill_url=repair_skill_url,
                repair_agent_max_iterations=repair_agent_max_iterations,
                repair_agent_python=repair_agent_python,
            )
        except BuildRepairSkillError as error:
            build_report = {"status": "failed", "enabled": True,
                            "failureReason": "repair_skill_loading_failed", "errorType": type(error).__name__}
            plan["validation"] = {"status": "failed", "build": build_report, "manifest": validation_result}
            write_file(json.dumps(build_report, ensure_ascii=False, indent=2), build_report_path)
            write_file(json.dumps(plan, ensure_ascii=False, indent=2), plan_path)
            raise
        except Exception as error:
            # Build is diagnostic, never an archive-upload gate; do not log exception payloads.
            build_report = {"status": "failed", "enabled": True,
                            "failureReason": "build_verification_exception", "errorType": type(error).__name__}
            log(f"stage=build status=failed error_type={type(error).__name__} publication=continue", level=30)
        with _log_stage("build_report") as stage:
            write_file(json.dumps(build_report, ensure_ascii=False, indent=2), build_report_path)
            stage.update(path=build_report_path, build_status=build_report["status"])
        generated_files.append(str(build_report_path))
        plan["validation"] = {
            "level": "compile" if validation_level == "compile" else "build",
            "manifest": validation_result,
            "build": build_report,
            "status": "passed" if build_report["status"] == "passed" else "failed",
        }
        if build_report["status"] != "passed":
            log("stage=build status=failed publication=continue duration_s=0.000", level=30)
        if platform == "compose":
            wiring_report = build_binding_wiring_report(project_dir, slot_wiring)
            write_file(json.dumps(wiring_report, ensure_ascii=False, indent=2), wiring_report_path)
            plan["bindingWiringVerification"] = wiring_report
    from hashlib import sha256
    ensure_optional_hardware_features(project_dir, platform)
    validate_project_activity_declarations(project_dir, platform, screens_manifest.get('namespace') or resolved_package)
    for wiring in (flutter_page_wiring, native_business_wiring):
        for relative, expected in wiring.get('protectedSources', {}).items():
            source = project_dir / relative
            if not source.is_file() or sha256(source.read_bytes()).hexdigest() != expected:
                raise ValueError(f'Generated business adapter changed during compilation repair: {relative}')
    from .native_business_ports import verify_native_protocol_protection
    verify_native_protocol_protection(project_dir, native_business_wiring)
    from .flutter_root_bindings import verify_flutter_protocol_protection
    verify_flutter_protocol_protection(project_dir, flutter_page_wiring)
    if platform == 'flutter' and flutter_sdk:
        from .flutter_protocol_literals import verify_flutter_sdk_paths
        verify_flutter_sdk_paths(project_dir, flutter_sdk, api_manifest)
    if platform == "flutter" and screens_manifest.get('flutterBusinessContract'):
        from .flutter_root_bindings import verify_flutter_business_host
        plan["flutterRootPortVerification"] = verify_flutter_business_host(project_dir, screens_manifest)
    if platform == "android" and screens_manifest.get('nativeBusinessContract'):
        from .native_business_ports import verify_native_business_calls
        verify_native_business_calls(project_dir, screens_manifest, app_language)
    render_reviews = {}
    if platform == "compose" and ui_contract is not None:
        from .integration_contracts import audit_contract_bindings, build_contract_report
        audited = audit_contract_bindings(project_dir, ui_contract, bindings, api_manifest)
        render_reviews = {item['interactionId']: item.get('renderEvidence', [])
                          for item in audited if item.get('interactionId')}
        contract_wiring_report = build_contract_report(audited)
        plan["uiBindingContractVerification"] = contract_wiring_report
        plan["apiIntegration"]["businessWiringStatus"] = contract_wiring_report["status"]
        write_file(json.dumps(contract_wiring_report, ensure_ascii=False, indent=2),
                   integration_output / "ui_binding_contract_verification_report.json")
        wiring_report = build_binding_wiring_report(project_dir, audited)
        plan["bindingWiringVerification"] = wiring_report
        write_file(json.dumps(wiring_report, ensure_ascii=False, indent=2),
                   integration_output / "binding_wiring_verification_report.json")
    plan['localOptionWiring'], _ = wire_dependent_option_catalogs(
        project_dir, screens_manifest, ui_contract, platform=platform, apply=False)
    if requires_local_catalogs:
        require_declared_catalogs(screens_manifest.get('dependentOptionCatalogs', []), plan['localOptionWiring'])
    plan['kycOptionIssues'] = [
        {'screen': field['screenId'], 'field': field['field'], 'reason': field['status']}
        for field in (screens_manifest.get('kycFormData') or {}).get('choiceFields', [])
        if field.get('status')
    ]
    plan['kycProfileFieldIssues'] = [
        {'screen': binding.get('screen'), 'field': field, 'reason': 'SDK profile field mapping is unconfirmed'}
        for binding in bindings for field in binding.get('unmappedProfileFields', [])
    ]
    from .ui_render_evidence import kyc_profile_render_report
    plan['kycProfileRenderVerification'] = kyc_profile_render_report(screens_manifest, audited=render_reviews)
    repaired_points, rule_issues, _ = wire_prototype_validations(project_dir, prototype_points, prototype_rules, apply=False)
    placeholders, detached, _ = mark_framework2_placeholders(
        project_dir, app_language, resolved_package, prototype_points, actions, pending_bindings, apply=False,
        resolved_interactions=resolved_interactions, guarded_wiring=guarded_wiring,
        permission_notice_continuations=permission_notice_continuations, **startup_options,
    )
    verified_notice_ids = {key[0] for key, value in placeholders.items() if value == 'local_permission_continuation'}
    plan['unresolvedEvents'] = [event for event in plan.get('unresolvedEvents', [])
                                if event.get('interactionId') not in (verified_notice_ids | resolved_interactions)]
    wiring_statistics = build_integration_wiring_statistics(
        project_dir, plan, raw_bindings, prototype_points, prototype_issues + rule_issues,
        navigation_evidence, repaired_points, placeholders=placeholders, detached=detached,
    )
    statistics_path = integration_output / 'integration_wiring_statistics.json'
    write_file(json.dumps(wiring_statistics, ensure_ascii=False, indent=2), statistics_path)
    generated_files.append(str(statistics_path))
    plan['integrationWiringStatistics'] = {'path': statistics_path.name, 'status': wiring_statistics['status'],
                                            'simulated': wiring_statistics['simulated'],
                                            **wiring_statistics['totals']}
    if api_enabled:
        from .integration_contracts import api_wiring_summary
        api_coverage = api_wiring_summary(wiring_statistics, framework2_actions(screens_manifest))
        plan['apiIntegration']['businessCoverage'] = api_coverage
        plan['apiIntegration']['businessWiringStatus'] = api_coverage['status']
        verification = plan.get('bindingWiringVerification')
        if verification is not None:
            verification['businessCoverage'] = api_coverage
            if api_coverage['status'] == 'unresolved':
                verification['status'] = 'unresolved'
            write_file(json.dumps(verification, ensure_ascii=False, indent=2),
                       integration_output / 'binding_wiring_verification_report.json')
    with _log_stage("reports") as stage:
        # Repair candidates copy the project directory and need this evidence
        # until the final build succeeds. Publish it alongside the reports.
        sdk_dependencies = project_dir / 'api_sdk_dependencies.json'
        if (build_report is not None and build_report['status'] == 'passed'
                and project_dir != integration_output and sdk_dependencies.is_file()):
            published_dependencies = sdk_dependencies.replace(integration_output / sdk_dependencies.name)
            generated_files.append(str(published_dependencies))
        write_file(json.dumps(plan, ensure_ascii=False, indent=2), plan_path)
        stage["path"] = plan_path
    with _log_stage("publish") as stage:
        upload_result = upload_integration_to_gitlab(
            integration_output=integration_output,
            appid=appid,
            app_version=app_version,
            app_generation_version=app_generation_version,
            api_generation_version=api_generation_version,
            version=version,
            gitlab_project_id=gitlab_project_id,
            gitlab_branch=gitlab_branch,
        )
        stage["status"] = upload_result.get("status", "passed" if upload_result.get("success") else "failed")
    plan["gitlabUpload"] = upload_result
    with _log_stage("reports_final") as stage:
        write_file(json.dumps(plan, ensure_ascii=False, indent=2), plan_path)
        stage["path"] = plan_path
    if build_report is not None and effective_fail_on_build_error and build_report["status"] != "passed":
        raise RuntimeError(
            "Build verification remains failed (see terminal blocker or explicit limits in report); integration upload was attempted. "
            f"See {build_report_path} for details."
        )
    log(f"Generated integration modules={','.join(selected_modules)} into {integration_output}")
    log(f"Generated binding integration plan into {plan_path}")
    return plan


@_logged_operation("run")
def run(
        appid: Optional[str] = None,
        output_base: str = "outputs",
        app_input: Optional[str] = None,
        api_input: Optional[str] = None,
        integration_output: Optional[str] = None,
        package_name: Optional[str] = None,
        overwrite: bool = True,
        validation_level: str = "manifest",
        app_version: str = "1.0.0",
        app_generation_version: str = "1",
        api_generation_version: str = "1",
        version: str = "1",
        gitlab_project_id: str = "1609",
        gitlab_branch: str = "master",
        verify_build: bool = True,
        auto_fix_build: bool = True,
        max_fix_rounds: Optional[int] = None,
        build_command: Optional[str] = None,
        build_timeout_seconds: int = 600,
        fail_on_build_error: bool = False,
        repair_agent_command: Optional[str] = None,
        repair_agent_timeout_seconds: int = 300,
        max_agent_rounds: Optional[int] = None,
        repair_time_budget_seconds: Optional[int] = None,
        max_repair_cycles: Optional[int] = 10,
        repair_agent_backend: str = "openhands",
        repair_skill_dir: Optional[str] = None,
        repair_skill_url: Optional[str] = None,
        repair_agent_max_iterations: int = 20,
        repair_agent_python: Optional[str] = None,
        rc_input: Optional[str] = None,
) -> Dict[str, Any]:
    """外部脚本调用入口；output_base 是 outputs 这样的基目录。"""
    with _log_stage("input_resolution") as stage:
        paths, effective_integration_output = prepare_input_paths(
            appid=appid,
            output_base=Path(output_base),
            app_input=app_input,
            api_input=api_input,
            integration_output=integration_output,
        )
        from .common_utils import validate_risk_control_options
        validate_risk_control_options(rc_input)
        stage.update(paths=len(paths), source=paths["app_input"])
    return generate_binding_code(
        screens_manifest_path=str(paths["screens_manifest"]),
        api_manifest_path=str(paths["api_manifest"]) if paths["api_manifest"] is not None else None,
        bindings_path=str(paths["bindings"]) if paths["bindings"].is_file() else None,
        app_input_dir=str(paths["app_input"]),
        integration_output_dir=effective_integration_output,
        package_name=package_name,
        overwrite=overwrite,
        validation_level=validation_level,
        app_version=app_version,
        app_generation_version=app_generation_version,
        api_generation_version=api_generation_version,
        version=version,
        gitlab_project_id=gitlab_project_id,
        gitlab_branch=gitlab_branch,
        verify_build=verify_build,
        auto_fix_build=auto_fix_build,
        max_fix_rounds=max_fix_rounds,
        build_command=build_command,
        build_timeout_seconds=build_timeout_seconds,
        fail_on_build_error=fail_on_build_error,
        repair_agent_command=repair_agent_command,
        repair_agent_timeout_seconds=repair_agent_timeout_seconds,
        max_agent_rounds=max_agent_rounds,
        repair_time_budget_seconds=repair_time_budget_seconds,
        max_repair_cycles=max_repair_cycles,
        repair_agent_backend=repair_agent_backend,
        repair_skill_dir=repair_skill_dir,
        repair_skill_url=repair_skill_url,
        repair_agent_max_iterations=repair_agent_max_iterations,
        repair_agent_python=repair_agent_python,
        rc_input=rc_input,
        appid=appid,
    )


def main():
    worker_parser = argparse.ArgumentParser(add_help=False)
    worker_parser.add_argument("--openhands-repair-worker", nargs=3, help=argparse.SUPPRESS)
    worker_args, _ = worker_parser.parse_known_args()
    if worker_args.openhands_repair_worker:
        context_path, skill_path, iterations = worker_args.openhands_repair_worker
        try:
            openhands_repair_worker(Path(context_path), Path(skill_path), int(iterations))
        except Exception as exc:
            # Do not emit arbitrary SDK/configuration exception payloads.
            print("OpenHands repair worker failed: " + type(exc).__name__, file=sys.stderr)
            raise SystemExit(1)
        return
    parser = argparse.ArgumentParser(description="Generate app-side API binding slot code")
    parser.add_argument("--appid", default=None, required=True, help="APPID; used with output base dirs to resolve default paths")
    parser.add_argument("--output-base", default="outputs", help="Base output directory, default: outputs")
    parser.add_argument("--app-input", required=True, help="Existing app base dir and <app-input>/<appid> artifact; screens_manifest.json must exist")
    parser.add_argument("--api-input", default=None, help="Optional API SDK base dir; <api-input>/<appid>; omitted/empty disables API; supplied base and <appid> directory must exist")
    parser.add_argument("--integration-output", default=None, help="Integration output base dir; local final path is <integration-output>/<appid>")
    parser.add_argument("--rc-input", default=None, help="Optional local tar (must exist) or HTTP/HTTPS URL; omitted/empty disables RC; download failures abort; artifact errors skip RC")
    parser.add_argument("--package-name", default=None, help="Override APP base package for Android/Compose output")
    parser.add_argument("--app-version", default="1.0.0", help="App version used in uploaded zip path. Default: 1.0.0")
    parser.add_argument("--app-generation-version", default="1", help="app generated version used in uploaded zip path. Default: 1")
    parser.add_argument("--api-generation-version", default="1", help="api generated version used in uploaded zip path. Default: 1")
    parser.add_argument("--version", default="1", help="integration generated version used in uploaded zip path. Default: 1")
    parser.add_argument("--gitlab-project-id", default="1609", help="GitLab project ID used for integration upload. Default: 1609")
    parser.add_argument("--gitlab-branch", default="master", help="GitLab branch used for integration upload. Default: master")
    parser.add_argument(
        "--validation-level",
        default="manifest",
        choices=sorted(SUPPORTED_VALIDATION_LEVELS),
        help="Manifest mapping validation level; build verification runs by default at either level. compile also fails after archival on unresolved build errors",
    )
    parser.add_argument("--verify-build", action="store_true", default=True, help="Run generated project build/analyze verification after integration")
    parser.add_argument("--auto-fix-build", action="store_true", default=True, help="Repeat guarded L1/L2/agent repair after compiler/packaging failure; terminal blockers remain failed")
    parser.add_argument("--max-fix-rounds", type=int, default=None, help="Explicit total deterministic attempt limit; omitted repeats L1/L2 until success or a terminal blocker")
    parser.add_argument("--build-command", default=None, help="Override build command, e.g. './gradlew :app:compileDebugKotlin --rerun-tasks'")
    parser.add_argument("--build-timeout-seconds", type=int, default=600, help="Build command timeout in seconds. Default: 600")
    parser.add_argument("--repair-agent-command", default=None, help="Opt-in trusted coding CLI wrapper: reads JSON on stdin, edits isolated cwd; requires --auto-fix-build. Existing Kotlin/Java/Dart sources only")
    parser.add_argument("--repair-agent-backend", choices=["none", "openhands", "cli"], default="openhands")
    parser.add_argument("--repair-skill-dir", default=None, help="Optional skill directory inside app_modules_integration_2; defaults to bundled skills/build-compile-repair")
    parser.add_argument("--repair-skill-url", default=None, help="Unsupported: repair skills are bundled locally")
    parser.add_argument("--repair-agent-max-iterations", type=int, default=20)
    parser.add_argument("--repair-agent-python", default=None, help="SDK worker Python executable; defaults to current interpreter")
    parser.add_argument("--repair-agent-timeout-seconds", type=int, default=300)
    parser.add_argument("--max-repair-cycles", type=int, default=10, help="Maximum repair cycles (default: 10); each cycle runs L1/L2/L3 as needed and recompiles")
    parser.add_argument("--max-agent-rounds", type=int, default=None, help="Explicit total agent attempt limit; omitted is unlimited")
    parser.add_argument("--repair-time-budget-seconds", type=int, default=None, help="Explicit total verification/repair/packaging budget; omitted has no total timeout (individual commands remain bounded)")
    parser.add_argument("--fail-on-build-error", action="store_true", default=False, help="Exit with error when build verification still fails")
    parser.add_argument("--overwrite", dest="overwrite", action="store_true", default=True)
    parser.add_argument("--no-overwrite", dest="overwrite", action="store_false")
    args = parser.parse_args()

    run(
        appid=args.appid,
        output_base=args.output_base,
        app_input=args.app_input,
        api_input=args.api_input,
        integration_output=args.integration_output,
        package_name=args.package_name,
        overwrite=args.overwrite,
        validation_level=args.validation_level,
        app_version=args.app_version,
        app_generation_version=args.app_generation_version,
        api_generation_version=args.api_generation_version,
        version=args.version,
        gitlab_project_id=args.gitlab_project_id,
        gitlab_branch=args.gitlab_branch,
        verify_build=args.verify_build,
        auto_fix_build=args.auto_fix_build,
        max_fix_rounds=args.max_fix_rounds,
        build_command=args.build_command,
        build_timeout_seconds=args.build_timeout_seconds,
        fail_on_build_error=args.fail_on_build_error,
        repair_agent_command=args.repair_agent_command,
        repair_agent_timeout_seconds=args.repair_agent_timeout_seconds,
        max_agent_rounds=args.max_agent_rounds,
        repair_time_budget_seconds=args.repair_time_budget_seconds,
        max_repair_cycles=args.max_repair_cycles,
        repair_agent_backend=args.repair_agent_backend,
        repair_skill_dir=args.repair_skill_dir,
        repair_skill_url=args.repair_skill_url,
        repair_agent_max_iterations=args.repair_agent_max_iterations,
        repair_agent_python=args.repair_agent_python,
        rc_input=args.rc_input,
    )


if __name__ == "__main__":
    main()
