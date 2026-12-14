"""HTML variant of app_builder.py.

interaction_document.json and its HTML/CSS sources define page/component
identity, states and ownership; directory names are opaque source locators.
See README.md for input layout, argument additions and known limitations.
"""

# Support direct execution while keeping every project import package-local.
if __package__ in (None, ''):
    import sys as _package_sys
    from pathlib import Path as _PackagePath
    _package_sys.path.insert(0, str(_PackagePath(__file__).resolve().parent.parent))
    __package__ = 'app_framework_2'
    _package_sys.modules.setdefault(__package__ + '.' + _PackagePath(__file__).stem,
                                    _package_sys.modules[__name__])

import argparse
import ast
import hashlib
import html
import json
import logging
import math
import posixpath
import re
import shutil
import threading
import time
import uuid
from collections import defaultdict
from datetime import datetime
from enum import Enum
from html.parser import HTMLParser
from pathlib import Path
from typing import Optional, Tuple, Dict, List, Any, Union
from urllib.parse import unquote, urlsplit

from .android_utils import create_android_extra_components, generate_android_code_prompt, fix_android_error_codes, create_android_project_skeleton, try_build_android, android_source_language
from .app_config import AppConfig
from .technical_baselines import (technical_baseline, platform_requirements, require_mvvm,
                                  validate_baseline_files, enforce_project_baseline)
from .builder2_utils import normalize_route_constants
from .builder2_utils import validate_page_state_ownership
from .common_utils import is_valid_java_package_name, extract_json, safe_json, create_values, create_drawable, create_mipmap, create_xml, create_android_manifest, create_app_class, clear_folder, write_file
from .compose_utils import fix_compose_error_codes, generate_compose_code_prompt, ensure_compose_screen_scrollable
from .compose_utils import normalize_compose_screen_viewmodels, hoist_compose_semantics_resources
from .flutter_utils import fix_flutter_error_codes, create_flutter_extra_components, create_flutter_project_skeleton, try_build_flutter, generate_flutter_code_prompt, write_flutter_files, normalize_flutter_generated_annotations
from .git_utils import upload_file_to_gitlab
from .job_scheduler import Scheduler, ParallelRequestScheduler, is_context_length_error
from .llm_request import LLMRequest
from .log_utils import log, log_error, log_exceptions, redact_log_text

SCRIPT_VERSION = "v1"
APP_BUILDER_PIPELINE_VERSION = "interaction-source-codegen-v26-kyc-local-exit"


class LLM(str, Enum):
    gemini = 'gemini'
    openai = 'openai'
    claudecode = 'claudecode'


SUPPORTED_ARCHITECTURES = {"MVVM"}


def platform_default_language(platform: str) -> str:
    """根据 app_builder 当前技术栈产物确定源码语言。"""
    normalized = str(platform or "").strip().lower()
    if normalized == "flutter":
        return "dart"
    return "kotlin"


def normalize_llm(value: Union[LLM, str]) -> LLM:
    if isinstance(value, LLM):
        return value
    return LLM(str(value).lower())


def normalize_architecture(value: str) -> str:
    architecture = str(value or "").strip().upper()
    if architecture not in SUPPORTED_ARCHITECTURES:
        raise argparse.ArgumentTypeError(
            f"invalid architecture: {value}. Choose from {', '.join(sorted(SUPPORTED_ARCHITECTURES))}"
        )
    return architecture


def clean_generated_path(path: str) -> str:
    """统一生成文件路径，便于资源化处理和写入。"""
    return str(path or "").replace("\\", "/").lstrip("/")


def decode_source_string(value: str) -> str:
    """解码源码字符串字面量中的常见转义，失败时保持原值。"""
    if "\\" not in str(value or ""):
        return value
    try:
        return ast.literal_eval(f'"{value}"')
    except Exception:
        return value


def escape_kotlin_string(value: str) -> str:
    return value.replace("\\", "\\\\").replace('"', '\\"').replace("\n", "\\n")


def escape_dart_string(value: str) -> str:
    return value.replace("\\", "\\\\").replace("'", "\\'").replace("\n", "\\n")


def android_xml_escape(value: str) -> str:
    # Android string resources are parsed after XML entity decoding. If an
    # apostrophe is emitted as &#x27;/&apos;, aapt still sees a raw apostrophe and can
    # fail with "Apostrophe not preceded by \\". Escape Android string syntax
    # characters with backslashes, and XML-only characters with entities.
    return (
        html.escape(value, quote=False)
        .replace("\\", "\\\\")
        .replace("'", "\\'")
        .replace('"', '\\"')
    )


def string_resource_key(text: str, used: set) -> str:
    """根据文案生成稳定资源名，重复时自动追加 hash。"""
    words = re.findall(r"[A-Za-z0-9]+", text.lower())
    if words:
        base = "txt_" + "_".join(words[:6])
    else:
        base = "txt_" + hashlib.sha1(text.encode("utf-8")).hexdigest()[:8]
    if base[0].isdigit():
        base = "txt_" + base
    base = re.sub(r"_+", "_", base).strip("_")[:48] or "txt_value"
    key = base
    if key in used:
        key = f"{base}_{hashlib.sha1(text.encode('utf-8')).hexdigest()[:6]}"
    index = 2
    while key in used:
        key = f"{base}_{index}"
        index += 1
    used.add(key)
    return key


def should_externalize_text(text: str) -> bool:
    """判断字符串是否像用户可见文案，避免误改 route、bindingId、map key。"""
    value = str(text or "")
    stripped = value.strip()
    if not stripped:
        return False
    if stripped.startswith(('@', '#')):
        return False
    if "$" in stripped:
        return False
    if re.fullmatch(r"[a-z0-9_./:-]+", stripped) and not re.search(r"[A-Z ]", stripped):
        return False
    if not re.search(r"[A-Za-z\u4e00-\u9fff]", stripped):
        return False
    return True


class TextResourceCollector:
    """收集页面文案，并生成平台资源文件。"""

    def __init__(self):
        self.value_to_key: Dict[str, str] = {}
        self.key_to_value: Dict[str, str] = {}
        self.used_keys: set = set()

    def add_xml(self, text: str) -> str:
        # XML attribute context already proves this is visible text. Keep numeric,
        # lowercase and non-Latin labels, plus meaningful leading/trailing spaces.
        value = decode_source_string(text)
        if value in self.value_to_key:
            return self.value_to_key[value]
        key = string_resource_key(value, self.used_keys)
        self.value_to_key[value] = key
        self.key_to_value[key] = value
        return key

    def add(self, text: str) -> Optional[str]:
        value = decode_source_string(text).strip()
        if not should_externalize_text(value):
            return None
        if value in self.value_to_key:
            return self.value_to_key[value]
        key = string_resource_key(value, self.used_keys)
        self.value_to_key[value] = key
        self.key_to_value[key] = value
        return key


def add_kotlin_import_once(code: str, import_line: str) -> str:
    if import_line in code:
        return code
    package_match = re.search(r"^package\s+[\w.]+\s*$", code, flags=re.MULTILINE)
    if package_match:
        insert_at = package_match.end()
        return code[:insert_at] + "\n" + import_line + code[insert_at:]
    return import_line + "\n" + code


def add_dart_import_once(code: str, import_line: str) -> str:
    if import_line in code:
        return code
    imports = list(re.finditer(r"^import\s+['\"][^'\"]+['\"];\s*$", code, flags=re.MULTILINE))
    if imports:
        insert_at = imports[-1].end()
        return code[:insert_at] + "\n" + import_line + code[insert_at:]
    return import_line + "\n" + code


def add_java_import_once(code: str, import_line: str) -> str:
    if import_line in code:
        return code
    package_match = re.search(r"^package\s+[\w.]+\s*;\s*$", code, flags=re.MULTILINE)
    line = import_line if import_line.endswith(";") else import_line + ";"
    if package_match:
        insert_at = package_match.end()
        return code[:insert_at] + "\n" + line + code[insert_at:]
    return line + "\n" + code


def dart_relative_import(from_path: str, to_path: str) -> str:
    from_dir = posixpath.dirname(clean_generated_path(from_path)) or "."
    rel = posixpath.relpath(clean_generated_path(to_path), from_dir)
    if not rel.startswith("."):
        rel = "./" + rel
    return rel


def replace_kotlin_ui_strings(code: str, collector: TextResourceCollector, *,
                              source_path=None, diagnostics=None) -> Tuple[str, bool]:
    """只替换明确 Compose/Android UI 文案位置的字符串。"""
    original = code

    def res_expr(raw: str) -> Optional[str]:
        key = collector.add(raw)
        return f"stringResource(R.string.{key})" if key else None

    def replace_text_call(match: re.Match) -> str:
        expr = res_expr(match.group("text"))
        return match.group(0) if not expr else f'{match.group("prefix")}{expr}'

    code = re.sub(
        r'(?P<prefix>\bText\s*\(\s*(?:text\s*=\s*)?)"(?P<text>(?:[^"\\]|\\.)*)"',
        replace_text_call,
        code,
    )

    def replace_named_arg(match: re.Match) -> str:
        expr = res_expr(match.group("text"))
        return match.group(0) if not expr else f'{match.group("prefix")}{expr}'

    code = re.sub(
        r'(?P<prefix>\b(?:text|label|placeholder|hint|title|contentDescription)\s*=\s*)"(?P<text>(?:[^"\\]|\\.)*)"',
        replace_named_arg,
        code,
    )

    def replace_positional_label(match: re.Match) -> str:
        expr = res_expr(match.group("text"))
        return match.group(0) if not expr else f'{match.group("prefix")}{expr}'

    code = re.sub(
        r'(?P<prefix>\b(?:AuthField|PillAction|PrimaryPill|PrimaryPillButton|PrimaryButton|ScreenHeader|MenuRow)\s*\(\s*)"(?P<text>(?:[^"\\]|\\.)*)"',
        replace_positional_label,
        code,
    )

    def replace_set_text(match: re.Match) -> str:
        key = collector.add(match.group("text"))
        return match.group(0) if not key else f'{match.group("prefix")}getString(R.string.{key}){match.group("suffix")}'

    code = re.sub(
        r'(?P<prefix>\b(?:setText\(|\.text\s*=\s*))"(?P<text>(?:[^"\\]|\\.)*)"(?P<suffix>\)?)',
        replace_set_text,
        code,
    )

    code = hoist_compose_semantics_resources(code, source_path=source_path, diagnostics=diagnostics)
    if code != original:
        code = add_kotlin_import_once(code, "import androidx.compose.ui.res.stringResource")
        code = add_kotlin_import_once(code, "import R")
        # `import R` is only a placeholder for older generator output; prefer app package R where caller fixes below.
    return code, code != original


def replace_android_xml_strings(code: str, collector: TextResourceCollector) -> Tuple[str, bool]:
    from .android_text_resources import replace_xml_text
    return replace_xml_text(code, collector)


def android_get_string_expr(code: str, key: str) -> str:
    """根据 Android View 文件类型生成 getString 表达式。"""
    if re.search(r"class\s+\w+\s*:\s*Fragment\b", code) or " extends Fragment" in code:
        return f"requireContext().getString(R.string.{key})"
    if re.search(r"\bcontext\b", code):
        return f"context.getString(R.string.{key})"
    return f"getString(R.string.{key})"


def replace_android_view_code_strings(code: str, collector: TextResourceCollector, package_name: str,
                                      is_java: bool = False) -> Tuple[str, bool]:
    """替换 Android View Kotlin/Java 中明确 UI API 的硬编码文案。"""
    original = code

    def str_expr(raw: str) -> Optional[str]:
        key = collector.add(raw)
        return android_get_string_expr(code, key) if key else None

    def replace_set_text(match: re.Match) -> str:
        expr = str_expr(match.group("text"))
        return match.group(0) if not expr else f'{match.group("prefix")}{expr}{match.group("suffix")}'

    code = re.sub(
        r'(?P<prefix>\bsetText\s*\(\s*)"(?P<text>(?:[^"\\]|\\.)*)"(?P<suffix>\s*\))',
        replace_set_text,
        code,
    )
    code = re.sub(
        r'(?P<prefix>\b(?:text|hint|title|contentDescription)\s*=\s*)"(?P<text>(?:[^"\\]|\\.)*)"(?P<suffix>)',
        replace_set_text,
        code,
    )

    def replace_toast(match: re.Match) -> str:
        expr = str_expr(match.group("text"))
        return match.group(0) if not expr else f'{match.group("prefix")}{expr}{match.group("suffix")}'

    code = re.sub(
        r'(?P<prefix>\bToast\.makeText\s*\(\s*[^,]+\s*,\s*)"(?P<text>(?:[^"\\]|\\.)*)"(?P<suffix>\s*,)',
        replace_toast,
        code,
    )
    if code != original:
        if is_java:
            code = add_java_import_once(code, f"import {package_name}.R") if "package " in code else code
        else:
            code = add_kotlin_import_once(code, f"import {package_name}.R") if "package " in code else code
    return code, code != original


def replace_flutter_ui_strings(path: str, code: str, collector: TextResourceCollector) -> Tuple[str, bool]:
    original = code

    def dart_expr(raw: str) -> Optional[str]:
        key = collector.add(raw)
        return f"AppStrings.{key}" if key else None

    def replace_text_call(match: re.Match) -> str:
        expr = dart_expr(match.group("text"))
        return match.group(0) if not expr else f'{match.group("prefix")}{expr}'

    code = re.sub(
        r"(?P<prefix>\bText\s*\(\s*)'(?P<text>(?:[^'\\]|\\.)*)'",
        replace_text_call,
        code,
    )
    code = re.sub(
        r'(?P<prefix>\bText\s*\(\s*)"(?P<text>(?:[^"\\]|\\.)*)"',
        replace_text_call,
        code,
    )

    def replace_named_arg(match: re.Match) -> str:
        expr = dart_expr(match.group("text"))
        return match.group(0) if not expr else f'{match.group("prefix")}{expr}'

    code = re.sub(
        r"(?P<prefix>\b(?:labelText|hintText|helperText|errorText|tooltip|semanticLabel)\s*:\s*)'(?P<text>(?:[^'\\]|\\.)*)'",
        replace_named_arg,
        code,
    )
    code = re.sub(
        r'(?P<prefix>\b(?:labelText|hintText|helperText|errorText|tooltip|semanticLabel)\s*:\s*)"(?P<text>(?:[^"\\]|\\.)*)"',
        replace_named_arg,
        code,
    )
    if code != original:
        import_path = dart_relative_import(path, FLUTTER_TEXT_RESOURCE_FILE)
        code = add_dart_import_once(code, f"import '{import_path}';")
    return code, code != original


def android_strings_gen_content(collector: TextResourceCollector) -> str:
    lines = ['<?xml version="1.0" encoding="utf-8"?>', '<resources>']
    for key, value in sorted(collector.key_to_value.items()):
        formatted = ' formatted="false"' if "%" in value else ""
        if value != value.strip():
            from .android_app_identity import app_name_literal
            encoded = html.escape(app_name_literal(value), quote=False)
        else:
            encoded = android_xml_escape(value)
        lines.append(f'    <string name="{key}"{formatted}>{encoded}</string>')
    lines.append('</resources>')
    return "\n".join(lines) + "\n"


def flutter_strings_content(collector: TextResourceCollector) -> str:
    lines = ["class AppStrings {", "  AppStrings._();"]
    for key, value in sorted(collector.key_to_value.items()):
        lines.append(f"  static const String {key} = '{escape_dart_string(value)}';")
    lines.append("}")
    return "\n".join(lines) + "\n"


def flutter_arb_content(collector: TextResourceCollector) -> str:
    data = {"@@locale": "en"}
    for key, value in sorted(collector.key_to_value.items()):
        data[key] = value
    return json.dumps(data, ensure_ascii=False, indent=2) + "\n"


def replace_invalid_r_import(code: str, package_name: str) -> str:
    code = code.replace("import R\n", f"import {package_name}.R\n")
    code = code.replace("import R\r\n", f"import {package_name}.R\r\n")
    return code


def externalize_user_facing_strings(app_config: AppConfig, files: list) -> Tuple[list, Dict[str, Any]]:
    """把生成代码里的 UI 文案移动到 strings_gen/xml 或 Flutter 资源类。"""
    collector = TextResourceCollector()
    from .android_text_resources import is_xml_ui_resource, seed_existing_strings
    if app_config.platform in {"compose", "android"}:
        seed_existing_strings(collector, [item for item in files if isinstance(item, dict)])
    changed_files: List[str] = []
    diagnostics: List[Dict[str, Any]] = []

    def process(items: list) -> list:
        result = []
        for item in items:
            if isinstance(item, list):
                result.append(process(item))
                continue
            if not isinstance(item, dict):
                result.append(item)
                continue
            path = clean_generated_path(str(item.get("path", "")))
            content = item.get("content", "")
            if not isinstance(content, str):
                result.append(item)
                continue
            updated = content
            changed = False
            if app_config.platform in {"compose", "android"}:
                if app_config.platform == "compose" and path.endswith(".kt"):
                    updated, changed = replace_kotlin_ui_strings(updated, collector, source_path=path, diagnostics=diagnostics)
                    if changed:
                        updated = replace_invalid_r_import(updated, app_config.namespace)
                elif app_config.platform == "android" and path.endswith((".kt", ".java")):
                    updated, changed = replace_android_view_code_strings(
                        updated,
                        collector,
                        app_config.namespace,
                        is_java=path.endswith(".java"),
                    )
                elif is_xml_ui_resource(path):
                    updated, changed = replace_android_xml_strings(updated, collector)
            elif app_config.platform == "flutter" and path.endswith(".dart"):
                from .flutter_local_catalogs import is_framework_kyc_file
                if not is_framework_kyc_file(path, content):
                    updated, changed = replace_flutter_ui_strings(path if path.startswith("lib/") else "lib/" + path, updated, collector)
            if changed:
                changed_files.append(path)
                item = dict(item)
                item["content"] = updated
            result.append(item)
        return result

    files = process(files)
    generated = []
    if collector.key_to_value:
        if app_config.platform in {"compose", "android"}:
            generated.append({"path": ANDROID_TEXT_RESOURCE_FILE, "content": android_strings_gen_content(collector)})
        elif app_config.platform == "flutter":
            generated.append({"path": FLUTTER_TEXT_RESOURCE_FILE, "content": flutter_strings_content(collector)})
            generated.append({"path": FLUTTER_ARB_RESOURCE_FILE, "content": flutter_arb_content(collector)})
    if app_config.platform in {"compose", "android"} and generated:
        existing = next((item for item in files if isinstance(item, dict) and
                         Path(clean_generated_path(item.get("path", ""))).parts[-3:] ==
                         ("res", "values", "strings_gen.xml")), None)
        if existing is not None:
            addition = generated[0]["content"].split('<resources>', 1)[1].rsplit('</resources>', 1)[0]
            existing["content"] = re.sub(r'</resources\s*>', lambda _: addition + '</resources>',
                                         existing["content"], count=1)
            generated = []
    files.extend(generated)
    return files, {
        "enabled": True,
        "platform": app_config.platform,
        "resourceCount": len(collector.key_to_value),
        "changedFiles": changed_files,
        "diagnostics": diagnostics,
        "generatedFiles": [item["path"] for item in generated],
    }


def scan_hardcoded_ui_strings_in_text(path: Path, relative_path: str, content: str, platform: str) -> List[Dict[str, Any]]:
    """扫描仍残留在明确 UI 上下文中的硬编码文案。"""
    findings: List[Dict[str, Any]] = []

    def add_findings(pattern: str, kind: str):
        for match in re.finditer(pattern, content, flags=re.MULTILINE):
            raw = match.group("text") if "text" in match.groupdict() else ""
            if not should_externalize_text(decode_source_string(raw)):
                continue
            line = content.count("\n", 0, match.start()) + 1
            findings.append({
                "file": relative_path,
                "line": line,
                "kind": kind,
                "text": decode_source_string(raw),
            })

    if platform in {"compose", "android"} and path.suffix == ".kt":
        add_findings(r'\bText\s*\(\s*(?:text\s*=\s*)?"(?P<text>(?:[^"\\]|\\.)*)"', "compose_text")
        add_findings(r'\b(?:text|label|placeholder|hint|title|contentDescription)\s*=\s*"(?P<text>(?:[^"\\]|\\.)*)"', "compose_named_arg")
        add_findings(r'\b(?:AuthField|PillAction|PrimaryPill|PrimaryPillButton|PrimaryButton|ScreenHeader|MenuRow)\s*\(\s*"(?P<text>(?:[^"\\]|\\.)*)"', "compose_component_label")
        if platform == "android":
            add_findings(r'\bsetText\s*\(\s*"(?P<text>(?:[^"\\]|\\.)*)"', "android_set_text")
            add_findings(r'\bToast\.makeText\s*\(\s*[^,]+\s*,\s*"(?P<text>(?:[^"\\]|\\.)*)"', "android_toast")
    elif platform == "android" and path.suffix == ".java":
        add_findings(r'\bsetText\s*\(\s*"(?P<text>(?:[^"\\]|\\.)*)"', "android_set_text")
        add_findings(r'\bToast\.makeText\s*\(\s*[^,]+\s*,\s*"(?P<text>(?:[^"\\]|\\.)*)"', "android_toast")
    elif platform in {"compose", "android"} and path.suffix == ".xml":
        from .android_text_resources import is_xml_ui_resource, xml_text_attributes
        if is_xml_ui_resource(relative_path):
            for start, _, value, attribute in xml_text_attributes(content):
                findings.append({"file": relative_path, "line": content.count("\n", 0, start) + 1,
                                 "kind": "android_xml_text", "attribute": attribute, "text": value})
    elif platform == "flutter" and path.suffix == ".dart":
        add_findings(r"\bText\s*\(\s*'(?P<text>(?:[^'\\]|\\.)*)'", "flutter_text")
        add_findings(r'\bText\s*\(\s*"(?P<text>(?:[^"\\]|\\.)*)"', "flutter_text")
        add_findings(r"\b(?:labelText|hintText|helperText|errorText|tooltip|semanticLabel)\s*:\s*'(?P<text>(?:[^'\\]|\\.)*)'", "flutter_named_arg")
        add_findings(r'\b(?:labelText|hintText|helperText|errorText|tooltip|semanticLabel)\s*:\s*"(?P<text>(?:[^"\\]|\\.)*)"', "flutter_named_arg")
    return findings


def validate_no_hardcoded_ui_strings(app_config: AppConfig) -> Dict[str, Any]:
    """生成后扫描硬编码 UI 文案，并输出检查报告。"""
    project_dir = app_config.project_dir
    findings: List[Dict[str, Any]] = []
    if app_config.platform in {"compose", "android"}:
        roots = [project_dir / "app/src/main/java", project_dir / "app/src/main/kotlin",
                 project_dir / "app/src/main/res", project_dir / "app/src/debug/res", project_dir / "app/src/profile/res"]
        suffixes = {".kt", ".java", ".xml"}
    elif app_config.platform == "flutter":
        roots = [project_dir / "lib"]
        suffixes = {".dart"}
    else:
        roots = []
        suffixes = set()

    for root in roots:
        if not root.exists():
            continue
        for path in root.rglob("*"):
            if not path.is_file() or path.suffix not in suffixes:
                continue
            rel = path.relative_to(project_dir).as_posix()
            if rel.endswith(("strings.xml", "strings_gen.xml", "app_strings.dart")) or "/l10n/" in rel:
                continue
            try:
                content = path.read_text(encoding="utf-8", errors="ignore")
            except Exception:
                continue
            findings.extend(scan_hardcoded_ui_strings_in_text(path, rel, content, app_config.platform))

    xml_count = sum(finding["kind"] == "android_xml_text" for finding in findings)
    report = {
        "status": "failed" if xml_count else "warning" if findings else "passed",
        "hardcodedXmlCount": xml_count,
        "hardcodedCount": len(findings),
        "findings": findings[:300],
    }
    report_path = app_config.app_output_dir / "string_resource_validation_report.json"
    write_file(json.dumps(report, ensure_ascii=False, indent=2), report_path)
    if findings:
        log(f"⚠️ 文案资源化检查发现 {len(findings)} 处疑似硬编码，详见: {report_path}", logging.WARNING)
    else:
        log(f"✅ 文案资源化检查通过: {report_path}")
    if xml_count:
        raise ValueError(f"XML text resource validation failed: {xml_count} unextracted attributes; {report_path}")
    return report


from .generation_protocol import response_format as codegen_response_format, validate as validate_codegen_response
from .generation_protocol import FILES as CODEGEN_FILES, ProtocolError as CodegenProtocolError
from .generation_protocol import VERSION as CODEGEN_PROTOCOL_VERSION, MAX_RESPONSE_ATTEMPTS
from .generation_protocol import parse_response as parse_codegen_response, instructions as codegen_instructions

_FILES_RESPONSE_FORMAT = codegen_response_format(CODEGEN_FILES)

_PIL_IMAGE = None
_PIL_IMPORT_ERROR: Optional[BaseException] = None
_PIL_INSTALL_ATTEMPTED = False
_PIL_SKIP_WARNED = False
BINDING_HINTS_START = "--- AI_BINDING_HINTS_START ---"
BINDING_HINTS_END = "--- AI_BINDING_HINTS_END ---"


ANDROID_TEXT_RESOURCE_FILE = "res/values/strings_gen.xml"
FLUTTER_TEXT_RESOURCE_FILE = "lib/generated/app_strings.dart"
FLUTTER_ARB_RESOURCE_FILE = "lib/l10n/app_en.arb"


class ImageCompressionUnavailable(RuntimeError):
    pass


def split_page_description(text: str) -> Tuple[str, str]:
    """拆分页面说明：UI 描述给第一阶段生成，绑定提示仅透传给后续集成。"""
    content = text or ""
    start = content.find(BINDING_HINTS_START)
    end = content.find(BINDING_HINTS_END, start + len(BINDING_HINTS_START)) if start >= 0 else -1
    if start >= 0 and end >= 0:
        ui_text = (content[:start] + content[end + len(BINDING_HINTS_END):]).strip()
        binding_text = content[start + len(BINDING_HINTS_START):end].strip()
        return ui_text, binding_text
    if start >= 0:
        return content[:start].strip(), content[start + len(BINDING_HINTS_START):].strip()
    return content.strip(), ""


def split_binding_hint_blocks(binding_hints: str) -> List[str]:
    """按 `- 事件：xxx` 切分 AI_BINDING_HINTS 事件块。"""
    if not binding_hints:
        return []
    matches = list(re.finditer(r"(?m)^\s*-\s*事件\s*[:：]", binding_hints))
    blocks = []
    for index, match in enumerate(matches):
        end = matches[index + 1].start() if index + 1 < len(matches) else len(binding_hints)
        block = binding_hints[match.start():end].strip()
        if block:
            blocks.append(block)
    return blocks


def binding_hint_field(block: str, label: str) -> str:
    """读取 AI_BINDING_HINTS 事件块中的单行 `标签：值` 字段。"""
    pattern = re.compile(rf"(?m)^\s*(?:-\s*)?{re.escape(label)}\s*[:：]\s*(?P<value>[^\r\n]*)")
    match = pattern.search(block or "")
    return match.group("value").strip() if match else ""


def binding_hint_section(block: str, label: str) -> str:
    """读取 AI_BINDING_HINTS 事件块中的多行 `标签：` 段落。"""
    lines = (block or "").splitlines()
    label_pattern = re.compile(rf"^(?P<indent>\s*)(?:-\s*)?{re.escape(label)}\s*[:：]\s*(?P<value>.*)$")
    for index, line in enumerate(lines):
        match = label_pattern.match(line)
        if not match:
            continue
        base_indent = len(match.group("indent").replace("\t", "    "))
        values = []
        if match.group("value").strip():
            values.append(match.group("value").strip())
        for next_line in lines[index + 1:]:
            stripped = next_line.strip()
            next_indent = len(re.match(r"^\s*", next_line).group(0).replace("\t", "    "))
            if stripped and next_indent <= base_indent and re.match(r"^(?:-\s*)?[\u4e00-\u9fffA-Za-z0-9_ ]+\s*[:：]", stripped):
                break
            values.append(next_line.rstrip())
        return "\n".join(values).strip()
    return ""


def parse_hint_parameter_mappings(text: str) -> List[Dict[str, str]]:
    """解析 `mobile <- route.mobile` 形式的参数传递说明。"""
    mappings = []
    pattern = re.compile(
        r"(?P<target>[A-Za-z0-9_.$\[\]-]+)\s*(?:<-|<=|←|来自|来源于)\s*(?P<source>[A-Za-z][A-Za-z0-9_.$\[\]-]+|constant\([^\n]+?\))",
        re.IGNORECASE,
    )
    for match in pattern.finditer(text or ""):
        mappings.append({
            "target": match.group("target").strip().strip("`：:"),
            "source": match.group("source").strip().strip("`。.;；,，"),
        })
    return mappings


def extract_navigation_actions_from_hints(screen_name: str, binding_hints: str) -> List[Dict[str, Any]]:
    """从 AI_BINDING_HINTS 提取纯导航动作，避免后续按文案启发式猜测。"""
    actions = []
    for block in split_binding_hint_blocks(binding_hints):
        event_id = binding_hint_field(block, "事件")
        if not event_id:
            continue
        target_screen = (
            binding_hint_field(block, "目标页面")
            or binding_hint_field(block, "跳转目标")
            or binding_hint_field(block, "导航目标")
        )
        if not target_screen:
            continue
        intent_text = "\n".join([
            binding_hint_field(block, "接口意图"),
            binding_hint_field(block, "候选 originUri"),
            binding_hint_field(block, "是否调用接口"),
        ]).lower()
        if not any(term in intent_text for term in ["无业务接口", "不请求接口", "无 api", "no api", "否"]):
            continue
        local_event_id = event_id[len(screen_name) + 1:] if screen_name and event_id.startswith(f"{screen_name}.") else event_id
        event_parts = [part for part in local_event_id.split(".") if part]
        params_text = binding_hint_section(block, "参数传递") or binding_hint_section(block, "导航参数")
        actions.append({
            "id": f"{screen_name}.{local_event_id}" if screen_name and not event_id.startswith(f"{screen_name}.") else event_id,
            "event": event_parts[-1] if event_parts else "onClick",
            "componentId": ".".join(event_parts[:-1]) or None,
            "action": binding_hint_field(block, "动作") or "navigate",
            "triggerText": binding_hint_field(block, "触发文案") or binding_hint_field(block, "控件文案"),
            "targetScreen": target_screen,
            "targetState": binding_hint_field(block, "目标状态") or "default",
            "parameters": parse_hint_parameter_mappings(params_text),
            "source": "AI_BINDING_HINTS",
        })
    return actions




def parse_json_response(resp: str) -> Any:
    """优先直接解析 provider 输出，失败时再做提取/容错。"""
    try:
        return json.loads(resp)
    except json.JSONDecodeError:
        text = extract_json(resp)
        return safe_json(text)


def ask_json(
        prompt: str,
        scheduler: Union[Scheduler, ParallelRequestScheduler],
        system: Optional[str] = None,
        image_paths: Optional[List[str]] = None,
        task_name: str = '',
        timeout_seconds: int = 300,
        response_format: Optional[Dict[str, Any]] = None,
        parse_retries: int = 1
) -> Any:
    codegen = task_name.startswith(('generate-code', 'codegen'))
    if codegen:
        if not response_format or response_format.get('type') != 'json_schema':
            raise ValueError('Code generation requires an explicit response JSON Schema')
        parse_retries = 0  # Phase owns the single bounded response retry budget.
    protocol_kind = (response_format['json_schema']['name'].removeprefix('builder2_')
                     .removesuffix(f'_v{CODEGEN_PROTOCOL_VERSION}')) if codegen else None
    last_error = None
    current_prompt = prompt
    last_response = None

    for attempt in range(parse_retries + 1):
        result = {'done': False, 'data': None, 'error': None}
        request = LLMRequest(prompt=current_prompt, image_paths=image_paths, system=system,
                             response_format=response_format, timeout_seconds=timeout_seconds)
        log(f"LLM request: task={task_name} attempt={attempt + 1} input_chars={len(current_prompt)} timeout_s={timeout_seconds}")

        def cb(resp, result=result, request=request):
            nonlocal last_response
            if request.is_inactive():
                return
            last_response = resp
            try:
                if resp is None:
                    if request.error is not None:
                        raise request.error
                    raise ValueError("LLM returned no response")
                result['data'] = parse_codegen_response(resp, protocol_kind) if codegen else parse_json_response(resp)
                if (task_name.startswith(('generate-code', 'codegen')) and response_format
                        and response_format.get('type') == 'json_schema'):
                    from jsonschema import Draft202012Validator
                    schema = response_format['json_schema']['schema']
                    errors = list(Draft202012Validator(schema).iter_errors(result['data']))
                    if errors:
                        error = errors[0]
                        location = '/'.join(str(part) for part in error.absolute_path) or '<root>'
                        raise CodegenProtocolError(protocol_kind, f'invalid structure at {location}; rule={error.validator}',
                                                   payload=result['data'])
            except Exception as e:
                result['error'] = e
                log(f"❌ JSON解析失败: {task_name or 'unnamed task'} => {e}", logging.ERROR)
            finally:
                result['done'] = True

        scheduler.submit(
            request,
            cb,
            task_name if attempt == 0 else f"{task_name}:retry-{attempt}"
        )

        while not result['done']:
            if request.is_inactive():
                request.cancelled.set()
                raise TimeoutError(f"LLM JSON request timed out: {task_name or 'unnamed task'}; input_chars={len(current_prompt)}, timeout_s={timeout_seconds}; queued retries cancelled")
            time.sleep(0.1)

        request.cancelled.set()  # A completed attempt must not accept late/duplicate callbacks.
        if result['error'] is None and result['data'] is not None:
            return result['data']
        if request.error is not None:
            raise request.error

        last_error = result['error'] or ValueError("LLM JSON request returned null")
        if attempt < parse_retries:
            previous_response = ""
            if isinstance(last_response, str) and last_response.strip():
                raw = last_response.strip()
                if len(raw) > 180_000:
                    raw = raw[:90_000] + "\n\n...TRUNCATED...\n\n" + raw[-90_000:]
                previous_response = f"""

Previous invalid response to repair:
{raw}
"""
            current_prompt = f"""
The previous response was not valid JSON and could not be parsed.

Parse error:
{last_error}

Repair the previous response if present; otherwise regenerate the full response as STRICT valid JSON only.
- Do not use Markdown fences.
- Every string value must be JSON escaped.
- Escape backslashes as \\\\.
- Escape double quotes inside strings as \\\".
- Do not include raw control characters in strings.
- Preserve every file/object from the previous response.
{previous_response}

Original task:
{prompt}
""".strip()

    if isinstance(last_error, CodegenProtocolError):
        raise last_error
    raise ValueError(f"LLM JSON request failed: {task_name or 'unnamed task'}") from last_error










def try_build_project(project_dir: Path, platform: str) -> Tuple[bool, str]:
    """执行构建"""
    if platform == "compose" or platform == "android":
        return try_build_android(project_dir)
    elif platform == "flutter":
        return try_build_flutter("flutter", project_dir)
    else:
        log("❌ Not supported platform", logging.ERROR)
        raise ValueError("Not supported platform")




def normalize_screen_data(screen_name: str, data: Any, expected_states: Optional[List[str]] = None) -> Dict[str, Any]:
    """统一 UI 分析结果，避免后续阶段吃到漂移结构。"""
    expected_states = expected_states or ["default"]

    if not isinstance(data, dict):
        data = {}

    if "states" not in data:
        layout = data.get("layout", data.get("base_layout", {}))
        components = data.get("components", [])
        states = [{
            "name": expected_states[0] if expected_states else "default",
            "layout": layout,
            "components": components,
        }]
    else:
        states = data.get("states", [])

    fixed_states = []
    for index, state in enumerate(states):
        if not isinstance(state, dict):
            continue
        fallback_name = expected_states[index] if index < len(expected_states) else f"state_{index + 1}"
        fixed_states.append({
            "name": str(state.get("name") or fallback_name),
            "layout": state.get("layout", data.get("base_layout", {})) if isinstance(state.get("layout", {}),
                                                                                     dict) else {},
            "visual_reference": state.get("visual_reference", state.get("visualReference", {})) if isinstance(
                state.get("visual_reference", state.get("visualReference", {})), dict) else {},
            "components": state.get("components", []) if isinstance(state.get("components", []), list) else [],
        })

    if not fixed_states:
        fixed_states = [
            {"name": state_name, "layout": {}, "components": []}
            for state_name in expected_states
        ]

    return {
        "screen_name": screen_name,
        "common_description": str(data.get("common_description") or ""),
        "component_references": data.get("component_references", []),
        "design_item_id": data.get("design_item_id", screen_name),
        "prd_context": data.get("prd_context", ""),
        "is_multi_state": len(expected_states) > 1 or bool(data.get("is_multi_state", len(fixed_states) > 1)),
        "base_layout": data.get("base_layout", data.get("layout", {})) if isinstance(
            data.get("base_layout", data.get("layout", {})), dict) else {},
        "design_references": data.get("design_references", data.get("designReferences", [])) if isinstance(
            data.get("design_references", data.get("designReferences", [])), list) else [],
        "screen_size": data.get("screen_size", data.get("screenSize", {})) if isinstance(
            data.get("screen_size", data.get("screenSize", {})), dict) else {},
        "safe_area": data.get("safe_area", data.get("safeArea", {})) if isinstance(
            data.get("safe_area", data.get("safeArea", {})), dict) else {},
        "states": fixed_states,
    }


def screen_names_from_screens(screens: list) -> list[Any | None]:
    return [
        screen.get("screen_name")
        for screen in screens
        if isinstance(screen, dict) and screen.get("screen_name")
    ]


def validate_screens(screens: list, expected_names: List[str]):
    names = screen_names_from_screens(screens)
    missing = [name for name in expected_names if name not in names]
    extra = [name for name in names if name not in expected_names]
    if missing or extra:
        raise ValueError(f"UI分析结果页面不匹配 missing={missing}, extra={extra}")
    for screen in screens:
        if not isinstance(screen.get("states"), list) or not screen["states"]:
            raise ValueError(f"UI分析结果缺少 states: {screen.get('screen_name')}")


def validate_features(features: Any, screens: list) -> List[Dict[str, Any]]:
    if not isinstance(features, list):
        raise ValueError("模块分析结果不是列表")

    valid_screens = set(screen_names_from_screens(screens))
    normalized = []
    seen_screens = set()
    for index, feature in enumerate(features):
        if not isinstance(feature, dict):
            continue
        name = str(feature.get("name") or f"feature_{index + 1}").strip()
        feature_screens = [
            screen for screen in feature.get("screens", [])
            if isinstance(screen, str) and screen in valid_screens and screen not in seen_screens
        ]
        if not feature_screens:
            continue
        seen_screens.update(feature_screens)
        normalized.append({"name": name, "screens": feature_screens})

    missing = [screen for screen in screen_names_from_screens(screens) if screen not in seen_screens]
    if missing:
        normalized.append({"name": "ungrouped", "screens": missing})
        log(f"⚠️ 模块分析遗漏页面，已放入 ungrouped: {missing}", logging.WARNING)

    if not normalized:
        raise ValueError("模块分析结果为空")
    return normalized


def validate_navigation(navigation: Any, screens: list) -> Dict[str, Any]:
    if not isinstance(navigation, dict):
        raise ValueError("导航分析结果不是对象")

    valid_screens = screen_names_from_screens(screens)
    valid_set = set(valid_screens)
    start = navigation.get("start_screen")
    if start not in valid_set:
        fallback = valid_screens[0] if valid_screens else ""
        log(f"⚠️ 导航入口无效: {start}, 已使用 {fallback}", logging.WARNING)
        start = fallback

    routes = []
    seen_routes = set()
    for route in navigation.get("routes", []):
        if not isinstance(route, dict):
            continue
        route_from = route.get("from")
        route_to = route.get("to")
        if route_from not in valid_set or route_to not in valid_set:
            log(f"⚠️ 跳过无效路由: {route}", logging.WARNING)
            continue
        route_type = route.get("type") if route.get("type") in {"push", "modal", "tab"} else "push"
        route_key = (route_from, route_to, route_type)
        if route_key in seen_routes:
            continue
        seen_routes.add(route_key)
        routes.append({
            "from": route_from,
            "to": route_to,
            "type": route_type,
        })

    return {"start_screen": start, "routes": routes}


def _manifest_text_id(text: str, fallback: str) -> str:
    text = str(text or "").strip().lower()
    if not text:
        return fallback
    text = re.sub(r"[^a-z0-9\u4e00-\u9fff]+", "_", text).strip("_")
    return text[:40] or fallback


def _manifest_component_events(component_type: str) -> List[str]:
    normalized = str(component_type or "").strip().lower()
    if normalized in {"button", "icon_button"}:
        return ["onClick"]
    if normalized in {"input", "textfield", "text_field", "edittext", "edit_text"}:
        return ["onValueChange", "onFocus"]
    if normalized in {"dropdown", "select", "spinner", "checkbox", "radio", "switch", "tab"}:
        return ["onSelect"]
    if normalized in {"card", "list_item", "item", "image"}:
        return ["onClick"]
    return []


def _manifest_state_field(component: Dict[str, Any], component_id: str) -> Optional[str]:
    explicit = component.get("state_field") or component.get("stateField") or component.get("field") or component.get(
        "name")
    if explicit:
        return str(explicit)
    component_type = str(component.get("type") or "").lower()
    if component_type in {"input", "textfield", "text_field", "edittext", "edit_text", "dropdown", "select", "spinner"}:
        label = component.get("label") or component.get("placeholder") or component.get("hint") or component.get("text")
        return _manifest_text_id(str(label or component_id), component_id)
    return None


def _iter_manifest_components(components: Any, state_name: str, parent_id: str = ""):
    if not isinstance(components, list):
        return
    for index, component in enumerate(components):
        if not isinstance(component, dict):
            continue
        component_type = str(component.get("type") or "unknown")
        text = component.get("text") or component.get("label") or component.get("placeholder") or component.get(
            "hint") or ""
        fallback_id = _manifest_text_id(text, f"{component_type}_{index + 1}")
        component_id = str(
            component.get("id") or component.get("component_id") or component.get("componentId") or fallback_id)
        if parent_id:
            component_id = f"{parent_id}.{component_id}"
        events = component.get("events")
        if not isinstance(events, list):
            events = _manifest_component_events(component_type)
        item = {
            "id": component_id,
            "type": component_type,
            "text": str(text or ""),
            "state": state_name,
            "events": [str(event) for event in events if event],
        }
        for key in ["bounds", "relativeBounds", "layoutIntent", "style", "visualRole"]:
            value = component.get(key)
            if value is not None:
                item[key] = value
        state_field = _manifest_state_field(component, component_id)
        if state_field:
            item["stateField"] = state_field
        action_hint = component.get("action") or component.get("action_hint") or component.get("actionHint")
        if action_hint:
            item["actionHint"] = str(action_hint)
        yield item
        nested = component.get("children") or component.get("components") or component.get("items")
        if isinstance(nested, list):
            yield from _iter_manifest_components(nested, state_name, component_id)


def _design_descriptions_by_screen(design_dir: Path, groups=None):
    groups = groups if groups is not None else group_html_with_desc(design_dir)
    aliases = {item["sourceDirectory"]: (page, item["state"]) for page, items in groups.items() for item in items}
    return {page: {item["state"]: {
        "description": item["desc"],
        "bindingHints": normalize_html_binding_hints(item["bindingHints"], aliases),
    } for item in items} for page, items in groups.items()}


def page_description_requires_vertical_scroll(text: str) -> bool:
    """根据页面说明判断是否明确要求主内容支持纵向滚动。"""
    normalized = str(text or "").lower()
    if not normalized:
        return False
    has_scroll_word = any(term in normalized for term in ["滚动", "scroll", "scrollable", "verticalscroll", "singlechildscrollview", "scrollview"])
    has_layout_context = any(term in normalized for term in ["布局要求", "layout", "小屏", "键盘", "底部", "button", "按钮"])
    return has_scroll_word and has_layout_context


def vertical_scroll_required_screens(app_config: AppConfig) -> Dict[str, str]:
    """读取设计说明，返回明确要求纵向滚动的 screen -> 原因。"""
    descriptions = _design_descriptions_by_screen(app_config.design_dir, _config_html_groups(app_config))
    result: Dict[str, str] = {}
    for screen_name, states in descriptions.items():
        for state_name, item in states.items():
            description = str(item.get("description") or "")
            if page_description_requires_vertical_scroll(description):
                result[screen_name] = f"state={state_name}: page description requires vertical scroll"
                break
    return result


def binding_hint_screen_names(app_config: AppConfig) -> List[str]:
    """读取存在 AI_BINDING_HINTS 的页面名称。"""
    descriptions = _design_descriptions_by_screen(app_config.design_dir, _config_html_groups(app_config))
    names = []
    for screen_name, states in descriptions.items():
        if any(str(item.get("bindingHints") or "").strip() for item in states.values()):
            names.append(screen_name)
    return sorted(set(names))


def code_generation_binding_screen_rules(app_config: AppConfig) -> str:
    """生成代码阶段关于绑定页面必须独立实现的提示词片段。"""
    names = binding_hint_screen_names(app_config)
    scope = getattr(app_config, 'codegen_screen_scope', None)
    if scope is not None:
        names = [name for name in names if name in scope]
    if not names:
        return "No screens contain AI_BINDING_HINTS."
    joined = ", ".join(names)
    return f"""Screens containing AI_BINDING_HINTS: {joined}
- These screens are integration-sensitive and must have their own concrete page implementation.
- Do NOT implement any of these screens by delegating/reusing another Screen as the body, for example `RegisterScreen {{ LoginByOtpScreen(...) }}` or `ResetPasswordNewPasswordScreen {{ RegisterSetPasswordScreen(...) }}`.
- Do NOT call another `*Screen(...)` composable/widget/activity from inside these screens to represent the whole page.
- If layouts look similar, extract only small reusable components such as headers, inputs, buttons, or form sections; keep the screen-level function/class independent.
- Preserve visible controls for every event described by the page description so later binding code can replace the correct slot.
- For every explicit request source in the supplied binding hints, declare its actual model member in the UI contract sources. Keep paymentId distinct from orderId/loanId, and retain real user choices. Pagination starts at pageNo=1 and resets on filter changes; pageSize defaults to 20 with configuration override.
- Shared login/registration input must retain each scene-specific API event identity and explicit scene dispatch; do not omit these events because the UI is shared."""


def screen_name_to_class_name(screen_name: str) -> str:
    """把 snake_case screen 名转换为 XxxScreen 类/函数名。"""
    parts = [part for part in re.split(r"[^A-Za-z0-9]+", str(screen_name or "")) if part]
    return "".join(part[:1].upper() + part[1:] for part in parts) + "Screen"


def file_matches_screen(path: str, content: str, screen_name: str) -> bool:
    """判断生成文件是否对应某个 screen，screen_name 来自输入文件而非脚本硬编码。"""
    normalized_path = str(path or "").replace("\\", "/").lower()
    normalized_screen = str(screen_name or "").lower()
    compact_screen = re.sub(r"[^a-z0-9]", "", normalized_screen)
    class_name = screen_name_to_class_name(screen_name)
    return (
        normalized_screen in normalized_path
        or compact_screen in re.sub(r"[^a-z0-9]", "", normalized_path)
        or f"fun {class_name}(" in content
        or f"class {class_name}" in content
    )


def iter_file_dicts(files: Any):
    """递归遍历 LLM 返回的文件字典。"""
    if isinstance(files, list):
        for item in files:
            yield from iter_file_dicts(item)
    elif isinstance(files, dict):
        yield files


def find_matching_delimiter(text: str, start: int, open_char: str, close_char: str) -> int:
    """查找匹配分隔符，忽略字符串内字符。"""
    if start < 0 or start >= len(text) or text[start] != open_char:
        return -1
    depth = 0
    in_string = False
    escaped = False
    quote_char = ""
    for index in range(start, len(text)):
        char = text[index]
        if in_string:
            if escaped:
                escaped = False
            elif char == "\\":
                escaped = True
            elif char == quote_char:
                in_string = False
            continue
        if char in {'"', "'"}:
            in_string = True
            quote_char = char
        elif char == open_char:
            depth += 1
        elif char == close_char:
            depth -= 1
            if depth == 0:
                return index
    return -1


def ensure_flutter_screen_scrollable(code: str, class_name: str) -> str:
    """确保 Flutter screen 中的主 Column 可滚动。"""
    if "SingleChildScrollView" in code or "ListView" in code or f"class {class_name}" not in code:
        return code
    class_index = code.find(f"class {class_name}")
    column_index = code.find("Column(", class_index)
    if column_index < 0:
        return code
    paren_start = code.find("(", column_index)
    paren_end = find_matching_delimiter(code, paren_start, "(", ")")
    if paren_end < 0:
        return code
    column_call = code[column_index:paren_end + 1]
    return code[:column_index] + f"SingleChildScrollView(child: {column_call})" + code[paren_end + 1:]


def ensure_android_xml_scrollable(content: str) -> str:
    """确保 Android View XML 布局外层有 ScrollView。"""
    # Scrollable content and pinned navigation must remain siblings. A wrapping
    # ScrollView would move the navigation and overlays with the document.
    import xml.etree.ElementTree as ET
    root = ET.fromstring(content)
    android = '{http://schemas.android.com/apk/res/android}'
    if any(node.tag.endswith(('ScrollView', 'RecyclerView', 'SwipeRefreshLayout'))
           or node.get(android + 'layout_gravity') == 'bottom' for node in root.iter()):
        return content
    if "<ScrollView" in content or "<androidx.core.widget.NestedScrollView" in content:
        return content
    xml_decl = ""
    body = content.strip()
    if body.startswith("<?xml"):
        close = body.find("?>")
        if close >= 0:
            xml_decl = body[:close + 2] + "\n"
            body = body[close + 2:].strip()
    if not body.startswith("<"):
        return content
    return xml_decl + '''<ScrollView xmlns:android="http://schemas.android.com/apk/res/android"
    android:layout_width="match_parent"
    android:layout_height="match_parent"
    android:fillViewport="true">

''' + body + '''

</ScrollView>
'''


def apply_vertical_scroll_requirements(app_config: AppConfig, files: list) -> list:
    """按页面 txt 中的布局要求，对 compose/view/flutter 统一应用滚动布局兜底。"""
    required = vertical_scroll_required_screens(app_config)
    if not required:
        return files
    for file_item in iter_file_dicts(files):
        path = str(file_item.get("path") or "")
        content = str(file_item.get("content") or "")
        if not path or not content:
            continue
        for screen_name in required:
            if not file_matches_screen(path, content, screen_name):
                continue
            class_name = screen_name_to_class_name(screen_name)
            if app_config.platform == "compose" and path.endswith(".kt"):
                content = ensure_compose_screen_scrollable(content, class_name)
            elif app_config.platform == "flutter" and path.endswith(".dart"):
                content = ensure_flutter_screen_scrollable(content, class_name)
            elif app_config.platform == "android" and path.endswith(".xml"):
                content = ensure_android_xml_scrollable(content)
            file_item["content"] = content
            break
    return files


def build_screens_manifest(app_config: AppConfig, screens: list, features: list, navigation: Dict[str, Any]) -> Dict[
    str, Any]:
    """生成供后续业务/API/模块集成使用的页面事件清单。"""
    local_config = dict(_interaction_design(app_config)['localConfig'])
    descriptions = _design_descriptions_by_screen(app_config.design_dir, _config_html_groups(app_config))
    vertical_scroll_screens = vertical_scroll_required_screens(app_config)
    feature_by_screen = {}
    for feature in features or []:
        if not isinstance(feature, dict):
            continue
        for screen_name in feature.get("screens", []) or []:
            feature_by_screen[str(screen_name)] = str(feature.get("name") or "")

    route_targets: Dict[str, List[Dict[str, str]]] = defaultdict(list)
    for route in (navigation or {}).get("routes", []) or []:
        if not isinstance(route, dict):
            continue
        route_targets[str(route.get("from") or "")].append({
            "to": str(route.get("to") or ""),
            "type": str(route.get("type") or "push"),
        })

    local_config.setdefault("pageSize", 20)
    manifest_screens = []
    for screen in screens or []:
        if not isinstance(screen, dict):
            continue
        screen_name = str(screen.get("screen_name") or "")
        if not screen_name:
            continue
        components = []
        states = []
        for state in screen.get("states", []) or []:
            if not isinstance(state, dict):
                continue
            state_name = str(state.get("name") or "default")
            state_description = descriptions.get(screen_name, {}).get(state_name, {})
            states.append({
                "name": state_name,
                "description": state_description.get("description", ""),
                "bindingHints": state_description.get("bindingHints", ""),
                "navigationActions": extract_navigation_actions_from_hints(
                    screen_name,
                    state_description.get("bindingHints", ""),
                ),
                "layoutRequirements": {
                    "verticalScroll": page_description_requires_vertical_scroll(state_description.get("description", "")),
                },
                "layout": state.get("layout", {}),
                "visualReference": state.get("visual_reference", state.get("visualReference", {})),
            })
            components.extend(_iter_manifest_components(state.get("components", []), state_name) or [])
        screen_binding_hints = [
            item.get("bindingHints", "")
            for item in descriptions.get(screen_name, {}).values()
            if item.get("bindingHints")
        ]
        navigation_actions = []
        for item in descriptions.get(screen_name, {}).values():
            navigation_actions.extend(extract_navigation_actions_from_hints(screen_name, item.get("bindingHints", "")))
        if (Path(app_config.design_dir) / 'interaction_document.json').is_file():
            navigation_actions.extend(a for a in (navigation or {}).get('actions', []) if a.get('screen') == screen_name)
        manifest_screens.append({
            "name": screen_name,
            "feature": feature_by_screen.get(screen_name, ""),
            "isMultiState": bool(screen.get("is_multi_state")),
            "screenSize": screen.get("screen_size", screen.get("screenSize", {})),
            "safeArea": screen.get("safe_area", screen.get("safeArea", {})),
            "baseLayout": screen.get("base_layout", screen.get("baseLayout", {})),
            "layoutRequirements": {
                "verticalScroll": screen_name in vertical_scroll_screens,
            },
            "events": ["onLoad"],
            "states": states,
            "bindingHints": deduplicate_binding_hints(screen_binding_hints),
            "inputType": "interaction_document" if (Path(app_config.design_dir) / 'interaction_document.json').is_file() else "html",
            "sourceAliases": screen.get("source_aliases", {}),
            "designReferences": [{key: value for key, value in ref.items() if key != "htmlContent"}
                                 for ref in screen.get("design_references", [])],
            "designItemId": screen.get("design_item_id", screen_name),
            "prdContext": screen.get("prd_context", ""),
            "ownedComponents": [
                {**component, "states": [
                    {key: value for key, value in state.items() if key != "htmlContent"}
                    for state in component.get("states", [])
                ]}
                for component in screen.get("component_references", [])
            ],
            "navigationActions": navigation_actions,
            "components": components,
            "routes": route_targets.get(screen_name, []),
        })

    return {
        "schemaVersion": 1,
        "kind": "screens_manifest",
        "applicationId": app_config.packagename,
        "namespace": app_config.namespace,
        "appid": app_config.appid,
        "appname": app_config.appname,
        "platform": app_config.platform,
        "architecture": app_config.architecture,
        "technicalBaseline": technical_baseline(app_config.platform),
        "language": android_source_language(app_config) if app_config.platform == 'android' else platform_default_language(app_config.platform),
        "localConfig": local_config,
        "dependentOptionCatalogs": _interaction_design(app_config)['dependentOptionCatalogs'],
        "dependentOptionResets": _interaction_design(app_config).get('dependentOptionResets', {}),
        "kycFormData": _interaction_design(app_config)['kycFormData'],
        "nativeResources": [{k: r[k] for k in ('name', 'digest', 'androidResource', 'androidXmlResource',
                                               'androidResourcePath', 'assetKey', 'outputFormat', 'encodingPolicy')}
                            for r in html_assets(app_config).values() if r.get('nativeBitmap')],
        "startScreen": (navigation or {}).get("start_screen", ""),
        "interactionNavigation": navigation if (Path(app_config.design_dir) / 'interaction_document.json').is_file() else None,
        "screens": manifest_screens,
    }


def write_screens_manifest(app_config: AppConfig, screens: list, features: list, navigation: Dict[str, Any]) -> Dict[
    str, Any]:
    from .prototype_wiring import PROTOTYPE_WIRING_MANIFEST

    manifest = build_screens_manifest(app_config, screens, features, navigation)
    manifest["prototypeWiringManifest"] = PROTOTYPE_WIRING_MANIFEST
    if app_config.platform == "flutter":
        from .flutter_local_catalogs import MANIFEST_KEY, flutter_kyc_manifest
        if metadata := flutter_kyc_manifest(manifest):
            manifest[MANIFEST_KEY] = metadata
        if (Path(app_config.design_dir) / 'interaction_document.json').is_file():
            from .flutter_business_ports import KEY, business_manifest
            manifest[KEY] = business_manifest(app_config.namespace, manifest, navigation)
    if app_config.platform in ("compose", "android"):
        from .native_kyc_catalog import MANIFEST_KEY, native_kyc_manifest
        if metadata := native_kyc_manifest(app_config.namespace, manifest['language'], manifest):
            manifest[MANIFEST_KEY] = metadata
    if app_config.platform == 'android' and (Path(app_config.design_dir) / 'interaction_document.json').is_file():
        from .native_business_ports import KEY, native_business_manifest
        manifest[KEY] = native_business_manifest(app_config.project_dir, app_config.namespace, manifest['language'], navigation)
    if app_config.platform == "compose":
        from .builder2_utils import prepare_identities, attach_screen_identities, install_contract_manifest
        registry = getattr(app_config, "ui_binding_registry", None) or prepare_identities(app_config.design_dir, manifest["screens"])
        attach_screen_identities(manifest, registry)
        contract = install_contract_manifest(app_config, manifest)
        if contract['status'] != 'passed':
            raise ValueError(f"Upstream UI source contract failed after writing: {contract.get('issues', [])}")
        manifest["uiBindingManifest"] = "ui_binding_manifest.json"
        manifest["uiBindingContractStatus"] = contract["status"]
        # Keep explicit locations with the screen input for binding analysis.
        manifest["uiBindingContract"] = contract
    from .ui_render_evidence import kyc_profile_render_report
    manifest["kycProfileRenderVerification"] = kyc_profile_render_report(manifest)
    output_path = app_config.app_output_dir / "screens_manifest.json"
    write_file(json.dumps(manifest, ensure_ascii=False, indent=2), output_path)
    write_file(json.dumps(manifest, ensure_ascii=False, indent=2),
               Path("result") / app_config.appid / "screens_manifest.json")
    log(f"🧾 已生成页面事件清单: {output_path}")
    return manifest


def validate_generated_files(files: Any) -> list:
    if not isinstance(files, list):
        raise ValueError("代码生成结果不是文件列表")

    normalized = []
    for item in files:
        if isinstance(item, list):
            normalized.extend(validate_generated_files(item))
            continue
        if not isinstance(item, dict):
            continue
        path = str(item.get("path", "")).strip()
        content = item.get("content")
        if not path or not isinstance(content, str):
            log(f"⚠️ 跳过无效生成文件: {item}", logging.WARNING)
            continue
        normalized.append({"path": path, "content": content})

    if not normalized:
        raise ValueError("代码生成结果没有有效文件")
    return normalized


def generated_file_paths(files: list) -> set:
    return {str(item.get("path", "")).replace("\\", "/").lstrip("/") for item in files if isinstance(item, dict)}


def find_missing_flutter_local_imports(files: list) -> List[str]:
    existing = generated_file_paths(files)
    missing = []
    import_re = re.compile(r"""^\s*(import|export|part)\s+['"]([^'"]+\.dart)['"]""", re.MULTILINE)

    for item in files:
        path = str(item.get("path", "")).replace("\\", "/").lstrip("/")
        if not path.endswith(".dart"):
            continue
        content = item.get("content", "")
        if not isinstance(content, str):
            continue
        for directive, target in import_re.findall(content):
            # Annotation-generated parts may be produced after source emission.
            # Keep ordinary imports/exports and handwritten parts mandatory.
            if directive == "part" and target.endswith(".g.dart"):
                continue
            if target.startswith(("dart:", "package:")):
                continue
            resolved = posixpath.normpath(posixpath.join(posixpath.dirname(path), target))
            if resolved not in existing:
                missing.append(f"{path} -> {target} ({resolved})")

    return sorted(set(missing))


def find_compose_screen_wrappers(files: list) -> List[str]:
    """检查 Compose Screen 是否被错误包在 class/object 中。"""
    invalid = []
    wrapper_re = re.compile(r"\b(?:class|object)\s+([A-Za-z_][A-Za-z0-9_]*Screen)\b")
    for item in files:
        path = str(item.get("path", "")).replace("\\", "/").lstrip("/")
        content = item.get("content", "")
        if not path.endswith("Screen.kt") or not isinstance(content, str):
            continue
        matches = wrapper_re.findall(content)
        if matches:
            invalid.append(f"{path}: {', '.join(matches)}")
    return invalid


def _extract_kotlin_function_body(content: str, function_name: str) -> str:
    """提取 Kotlin 顶层/局部函数体；找不到时返回空字符串。"""
    match = re.search(rf"\bfun\s+{re.escape(function_name)}\s*\(", content)
    if not match:
        return ""
    params_open = content.find("(", match.start())
    params_close = find_matching_delimiter(content, params_open, "(", ")")
    if params_close < 0:
        return ""
    open_index = content.find("{", params_close)
    if open_index < 0:
        return ""
    close_index = find_matching_delimiter(content, open_index, "{", "}")
    if close_index < 0:
        return ""
    return content[open_index + 1:close_index]


def _extract_dart_class_body(content: str, class_name: str) -> str:
    """提取 Dart class 代码块；找不到时返回空字符串。"""
    match = re.search(rf"\bclass\s+{re.escape(class_name)}\b", content)
    if not match:
        return ""
    open_index = content.find("{", match.end())
    if open_index < 0:
        return ""
    close_index = find_matching_delimiter(content, open_index, "{", "}")
    if close_index < 0:
        return ""
    return content[open_index + 1:close_index]


def find_binding_screen_delegations(app_config: AppConfig, files: list) -> List[str]:
    """检查带 AI_BINDING_HINTS 的页面是否错误地委托到其他 Screen 实现。"""
    binding_screens = binding_hint_screen_names(app_config)
    if not binding_screens:
        return []
    invalid = []
    for screen_name in binding_screens:
        class_name = screen_name_to_class_name(screen_name)
        for item in files:
            if not isinstance(item, dict):
                continue
            path = str(item.get("path", "")).replace("\\", "/").lstrip("/")
            content = item.get("content", "")
            if not isinstance(content, str) or not file_matches_screen(path, content, screen_name):
                continue
            delegated: List[str] = []
            if app_config.platform == "compose" and path.endswith(".kt"):
                body = _extract_kotlin_function_body(content, class_name)
                delegated = [
                    name for name in re.findall(r"\b([A-Z][A-Za-z0-9_]*Screen)\s*\(", body)
                    if name != class_name
                ]
            elif app_config.platform == "flutter" and path.endswith(".dart"):
                body = _extract_dart_class_body(content, class_name)
                delegated = [
                    name for name in re.findall(r"\b([A-Z][A-Za-z0-9_]*Screen)\s*\(", body)
                    if name != class_name
                ]
            elif app_config.platform == "android" and path.endswith((".kt", ".java")):
                delegated = [
                    name for name in re.findall(r"\b([A-Z][A-Za-z0-9_]*Screen)\s*\(", content)
                    if name != class_name
                ]
            if delegated:
                invalid.append(f"{path}: {class_name} delegates to {', '.join(sorted(set(delegated)))}")
    return invalid


def _source_without_comments(content: str) -> str:
    """Remove source comments while preserving quoted imports and URL literals."""
    result, pos, length = [], 0, len(content)
    while pos < length:
        start = pos
        if content.startswith('//', pos):
            end = content.find('\n', pos + 2)
            pos = length if end < 0 else end
        elif content.startswith('/*', pos):
            depth, pos = 1, pos + 2
            while pos < length and depth:
                if content.startswith('/*', pos):
                    depth, pos = depth + 1, pos + 2
                elif content.startswith('*/', pos):
                    depth, pos = depth - 1, pos + 2
                else:
                    pos += 1
        elif content[pos] in ('"', "'"):
            quote = content[pos] * (3 if content.startswith(content[pos] * 3, pos) else 1)
            raw = pos > 0 and content[pos - 1] in 'rR' and (pos < 2 or not (content[pos - 2].isalnum() or content[pos - 2] == '_'))
            pos += len(quote)
            while pos < length:
                if content.startswith(quote, pos):
                    pos += len(quote)
                    break
                if content[pos] == '\\' and not raw:
                    pos += 2
                else:
                    pos += 1
            result.append(content[start:pos])
            continue
        else:
            result.append(content[pos])
            pos += 1
            continue
        result.append(''.join(char if char in '\r\n' else ' ' for char in content[start:pos]))
    return ''.join(result)


def find_forbidden_network_code(files: list) -> List[str]:
    """检查 app_builder 产物是否越界生成网络/API 层代码。"""
    invalid = []
    forbidden_path_re = re.compile(
        r"(^|/)(api|network|remote|repository|repositories|datasource|data_source)(/|$)",
        re.IGNORECASE,
    )
    forbidden_file_re = re.compile(
        r"(^|/)(api_client|apiclient|api_service|apiservice|network_module|networkmodule|"
        r"retrofit_client|retrofitclient|http_client|httpclient|dio_client|dioclient|"
        r"[a-z0-9_]*(repository|datasource|data_source))\.(kt|java|dart)$",
        re.IGNORECASE,
    )
    forbidden_content_re = re.compile(
        r"\b(retrofit2|okhttp3|Retrofit\b|OkHttpClient\b|@GET\b|@POST\b|@PUT\b|@DELETE\b|"
        r"Dio\b|package:http/http\.dart|HttpClient\b|URLConnection\b|"
        r"class\s+[A-Za-z_][A-Za-z0-9_]*(Repository|DataSource)\b|"
        r"object\s+[A-Za-z_][A-Za-z0-9_]*(Repository|DataSource)\b)"
    )
    for item in files:
        if not isinstance(item, dict):
            continue
        path = str(item.get("path", "")).replace("\\", "/").lstrip("/")
        content = item.get("content", "")
        if not path or not isinstance(content, str):
            continue
        if not path.endswith((".kt", ".java", ".dart")):
            continue
        reasons = []
        if forbidden_path_re.search(path):
            reasons.append("forbidden path")
        if forbidden_file_re.search(path):
            reasons.append("forbidden file name")
        if forbidden_content_re.search(_source_without_comments(content)):
            reasons.append("forbidden network/API symbol")
        if reasons:
            invalid.append(f"{path}: {', '.join(reasons)}")
    return invalid


def find_prompt_text_leakage(files: list) -> List[str]:
    """检查生成代码是否把脚本提示词/范围说明误当作可见 UI 文案。"""
    leaked_phrases = [
        "No backend integration is implemented",
        "backend integration is implemented",
        "UI skeleton",
        "API binding hints",
        "business binding hints",
        "generator instructions",
    ]
    invalid = []
    for item in files:
        if not isinstance(item, dict):
            continue
        path = str(item.get("path", "")).replace("\\", "/").lstrip("/")
        content = item.get("content", "")
        if not isinstance(content, str) or not path.endswith((".kt", ".java", ".dart", ".xml")):
            continue
        if path.endswith('.xml'):
            import xml.etree.ElementTree as ET
            try:
                content = ET.tostring(ET.fromstring(content), encoding='unicode')
            except ET.ParseError:
                content = re.sub(r'<!--[\s\S]*?-->', '', content)
        else:
            from .builder2_utils import _repair_without_comments, builder2_without_kotlin_comments
            content = (builder2_without_kotlin_comments(content) if path.endswith('.kt') else
                       _repair_without_comments(content, dart=path.endswith('.dart')))
        hits = [phrase for phrase in leaked_phrases if phrase in content]
        if hits:
            invalid.append(f"{path}: {', '.join(hits)}")
    return invalid


def find_responsive_layout_warnings(app_config: AppConfig, files: list) -> List[str]:
    """提示可能由截图绝对坐标误用造成的响应式布局风险。"""
    warnings = []
    compose_offset_re = re.compile(r"\bModifier\s*\.\s*offset\s*\(")
    compose_forced_break_re = re.compile(r"\bText\s*\([^)]*(?:\\\\n|\n)", re.DOTALL)
    xml_forced_break_re = re.compile(r"android:text\s*=\s*['\"][^'\"]*(?:\\n|&#10;)")
    flutter_positioned_re = re.compile(r"\bPositioned\s*\(")
    flutter_forced_break_re = re.compile(r"\bText\s*\(\s*(?:'[^']*(?:\\n|\n)[^']*'|\"[^\"]*(?:\\n|\n)[^\"]*\")", re.DOTALL)

    for item in files:
        if not isinstance(item, dict):
            continue
        path = str(item.get("path", "")).replace("\\", "/").lstrip("/")
        content = item.get("content", "")
        if not isinstance(content, str):
            continue

        reasons = []
        if app_config.platform == "compose" and path.endswith(".kt"):
            if compose_offset_re.search(content):
                reasons.append("uses Modifier.offset for layout")
            if compose_forced_break_re.search(content):
                reasons.append("uses manual newline in Text")
        elif app_config.platform == "android" and path.endswith(".xml"):
            if xml_forced_break_re.search(content):
                reasons.append("uses manual newline in android:text")
        elif app_config.platform == "flutter" and path.endswith(".dart"):
            if flutter_positioned_re.search(content):
                reasons.append("uses Positioned; verify it is not primary layout")
            if flutter_forced_break_re.search(content):
                reasons.append("uses manual newline in Text")
        if reasons:
            warnings.append(f"{path}: {', '.join(reasons)}")
    return warnings


def find_visual_fidelity_errors(app_config: AppConfig, files: list) -> List[str]:
    """HTML has explicit CSS sizes; screenshot-specific guessed font/margin thresholds do not apply."""
    return []


def validate_generated_project_files(
        app_config: AppConfig,
        screens: list,
        files: list,
        strict_visual_fidelity: bool = True,
        *,
        navigation: Optional[dict] = None,
) -> list:
    from .prototype_wiring import PROTOTYPE_WIRING_MANIFEST

    files = validate_generated_files(files)
    from .kyc_exit_navigation import validate_kyc_exit_navigation
    validate_kyc_exit_navigation(files, navigation, app_config.platform)
    from .agp9_kotlin import normalize_agp9_files
    files = normalize_agp9_files(files)
    if getattr(app_config, "technical_baseline", None):
        validate_baseline_files(app_config.platform, files)
    if app_config.platform == 'android':
        if navigation and navigation.get('mainContainer'):
            from .fragment_lifecycle import install_attachment
            files = install_attachment(app_config, files)
        from .android_phone_input import normalize_android_phone_files
        files = normalize_android_phone_files(files)
        from .android_ui_rules import validate_android_theme_sources
        validate_android_theme_sources(files)
        from .android_runtime_wiring import validate_android_runtime_application
        validate_android_runtime_application(files)
        from .android_wheel import wheel_file, validate_wheel_sources, same_wheel_source
        wheel = wheel_file(app_config.namespace)
        for item in files:
            if item['path'] == wheel['path'] and not same_wheel_source(item['content'], wheel['content']):
                raise ValueError('Generated code changed the builder-owned wheel selector')
        if not any(item['path'] == wheel['path'] for item in files):
            files.append(wheel)
        kyc = (getattr(app_config, 'interaction_design', None) or {}).get('kycFormData', {})
        validate_wheel_sources(files, app_config.namespace,
                               required=bool(kyc.get('choiceFields') or kyc.get('birthYearFields')))
    from .main_container import validate_main_container_sources
    validate_main_container_sources(files, navigation or {}, app_config.platform)
    if any(Path(item["path"]).name == PROTOTYPE_WIRING_MANIFEST for item in files):
        raise ValueError(f"{PROTOTYPE_WIRING_MANIFEST} is derived by the builder from native source")
    if app_config.platform in ('compose', 'android') and (design := getattr(app_config, 'interaction_design', None)):
        from .native_kyc_catalog import missing_native_kyc_calls, native_kyc_files, require_native_kyc_ownership
        language = android_source_language(app_config) if app_config.platform == 'android' else 'kotlin'
        owned = native_kyc_files(app_config.namespace, language, design, navigation)
        if owned:
            require_native_kyc_ownership(files, owned)
            present = {item['path'] for item in files}
            authored = (item['content'] for item in files if item['path'].endswith(('.kt', '.java'))
                        and item['path'] != owned[0]['path'])
            if missing := missing_native_kyc_calls(design, authored):
                raise ValueError('Native KYC pages must call the builder-owned KycFormOptions APIs: ' + ', '.join(missing))
            files.extend(item for item in owned if item['path'] not in present)
        if app_config.platform == 'android' and (Path(app_config.design_dir) / 'interaction_document.json').is_file():
            from .native_business_ports import native_business_evidence, native_business_file, native_business_roles
            port = native_business_file(app_config.namespace, language)
            evidence = native_business_evidence(files, port, navigation or {})
            if missing := set(native_business_roles(navigation or {})) - evidence.keys():
                raise ValueError('Android business actions need source-backed calls: ' + ', '.join(sorted(missing)))
            if not any(item['path'] == port['path'] for item in files):
                files.append(port)
    if app_config.platform == 'compose':
        from .builder2_utils import validate_builder2_ui_contract
        files = validate_builder2_ui_contract(files,getattr(app_config,'ui_binding_registry',None))
    if app_config.platform == "flutter":
        from .flutter_utils import normalize_flutter_source_path, validate_flutter_project_configuration
        from .native_navigation import validate_flutter_back_dispatch
        files = [dict(item, path=normalize_flutter_source_path(item["path"])) for item in files]
        validate_flutter_back_dispatch(files)
        if (Path(app_config.design_dir) / 'interaction_document.json').is_file():
            from .flutter_business_ports import business_port_files, require_business_port_ownership, validate_business_host
            from .flutter_local_catalogs import (
                CONTRACT_PATH, materialize_flutter_kyc_sources, references_kyc_bindings,
            )
            from .native_navigation import include_flutter_prototype_index, materialize_flutter_prototype_navigation
            if design := getattr(app_config, 'interaction_design', None):
                ports = business_port_files(app_config.namespace, design, navigation)
                require_business_port_ownership(files, ports)
                present = {item['path'] for item in files}
                files.extend(item for item in ports if item['path'] not in present)
                validate_business_host(files, navigation or {})
                files = materialize_flutter_kyc_sources(files, design, navigation)
                if any(file['path'] == CONTRACT_PATH for file in files) and not any(
                    file['path'].endswith('.dart') and file['path'] != CONTRACT_PATH
                    and references_kyc_bindings(file['content']) for file in files
                ):
                    raise ValueError('Flutter KYC pages must consume the builder-owned KycBindings')
            files = include_flutter_prototype_index(files)
            if navigation and navigation.get('prototypePageIndex'):
                files = materialize_flutter_prototype_navigation(files, navigation)
        validate_flutter_project_configuration(files)
    validate_page_state_ownership(files, app_config.platform, app_config.architecture)

    forbidden_network_code = find_forbidden_network_code(files)
    if forbidden_network_code:
        preview = "; ".join(forbidden_network_code[:20])
        extra = "" if len(forbidden_network_code) <= 20 else f"; ... 共 {len(forbidden_network_code)} 个"
        from .builder2_utils import raise_located_file_error
        raise_located_file_error(
            "app_builder 只允许生成 UI 框架/导航/状态骨架，不能生成网络/API SDK/Repository 代码: "
            f"{preview}{extra}", forbidden_network_code, [f['path'] for f in files]
        )

    prompt_leakage = find_prompt_text_leakage(files)
    if prompt_leakage:
        preview = "; ".join(prompt_leakage[:20])
        extra = "" if len(prompt_leakage) <= 20 else f"; ... 共 {len(prompt_leakage)} 个"
        from .builder2_utils import raise_located_file_error
        raise_located_file_error(f"生成代码包含提示词/脚本说明泄漏的可见文案，请重新生成: {preview}{extra}",
                                 prompt_leakage, [f['path'] for f in files])

    binding_delegations = find_binding_screen_delegations(app_config, files)
    if binding_delegations:
        preview = "; ".join(binding_delegations[:20])
        extra = "" if len(binding_delegations) <= 20 else f"; ... 共 {len(binding_delegations)} 个"
        from .builder2_utils import raise_located_file_error
        raise_located_file_error(
            "带 AI_BINDING_HINTS 的页面必须独立实现，不能用调用其他 Screen 的方式复用整页，"
            "否则后续插槽绑定找不到本页面控件: "
            f"{preview}{extra}", binding_delegations, [f['path'] for f in files]
        )

    if app_config.platform == "compose":
        screen_wrappers = find_compose_screen_wrappers(files)
        if screen_wrappers:
            preview = "; ".join(screen_wrappers[:20])
            extra = "" if len(screen_wrappers) <= 20 else f"; ... 共 {len(screen_wrappers)} 个"
            from .builder2_utils import raise_located_file_error
            raise_located_file_error(
                "Compose Screen 必须是顶层 @Composable fun XxxScreen，不能生成 class/object XxxScreen: "
                f"{preview}{extra}", screen_wrappers, [f['path'] for f in files]
            )

        visual_fidelity_errors = find_visual_fidelity_errors(app_config, files)
        if visual_fidelity_errors and strict_visual_fidelity:
            preview = "; ".join(visual_fidelity_errors[:20])
            extra = "" if len(visual_fidelity_errors) <= 20 else f"; ... 共 {len(visual_fidelity_errors)} 个"
            raise ValueError(
                "Compose 代码存在明显设计稿还原风险，请按截图视觉比例重新生成，避免像素值直用为 dp/sp: "
                f"{preview}{extra}"
            )
        if visual_fidelity_errors and not strict_visual_fidelity:
            preview = "; ".join(visual_fidelity_errors[:20])
            extra = "" if len(visual_fidelity_errors) <= 20 else f"; ... 共 {len(visual_fidelity_errors)} 个"
            log(
                "⚠️ 最后一轮仍检测到设计稿还原风险，已降级为告警并继续输出，避免生成任务整体失败: "
                f"{preview}{extra}",
                logging.WARNING,
            )

    responsive_warnings = find_responsive_layout_warnings(app_config, files)
    if responsive_warnings:
        preview = "; ".join(responsive_warnings[:20])
        extra = "" if len(responsive_warnings) <= 20 else f"; ... 共 {len(responsive_warnings)} 个"
        log(f"⚠️ 检测到可能影响多分辨率适配的布局写法: {preview}{extra}", logging.WARNING)

    if app_config.platform == "flutter":
        paths = generated_file_paths(files)
        if "lib/main.dart" not in paths:
            raise ValueError(f"Flutter 代码生成结果缺少 lib/main.dart；实际文件路径: {sorted(paths)}")

        missing_imports = find_missing_flutter_local_imports(files)
        if missing_imports:
            preview = "; ".join(missing_imports[:20])
            extra = "" if len(missing_imports) <= 20 else f"; ... 共 {len(missing_imports)} 个"
            raise ValueError(f"Flutter 代码生成结果缺少本地 import 文件: {preview}{extra}")

    if (Path(app_config.design_dir) / 'interaction_document.json').is_file():
        from .native_assets import validate_bitmap_references
        validate_bitmap_references(html_assets(app_config).values(), files, app_config.platform)
    return files


def file_digest(path: Path) -> str:
    h = hashlib.sha256()
    h.update(path.read_bytes())
    return h.hexdigest()


def build_input_fingerprint(app_config: AppConfig) -> str:
    design_root = Path(app_config.design_dir).resolve()
    groups = _config_html_groups(app_config)
    paths = {design_root / 'interaction_document.json'}
    all_inputs = [item for states in groups.values() for item in states] + [state for component in _config_html_components(app_config) for state in component["inputs"]]
    for item in all_inputs:
        paths.add(item["sourceHtml"])
        if item.get('layoutPath'):
            paths.add(item['layoutPath'])
        if item["descriptionPath"]:
            paths.add(item["descriptionPath"])
        if item.get("commonDescriptionPath"):
            paths.add(item["commonDescriptionPath"])
        paths.update(Path(resource["path"]) for resource in item["resources"])
    # HTML loading resolves paths; legacy descriptions may retain relative paths.
    # Normalize and deduplicate physical inputs before deriving portable names.
    paths = {Path(path).resolve() for path in paths}
    payload = {key: getattr(app_config, key) for key in ("appid", "appname", "packagename", "namespace", "platform", "architecture", "description", "platform_description")}
    if (design_root / 'interaction_document.json').is_file():
        design = _interaction_design(app_config)
        payload['localConfig'] = design['localConfig']
        payload['dependentOptionCatalogs'] = design['dependentOptionCatalogs']
        payload['dependentOptionResets'] = design.get('dependentOptionResets', {})
        payload['kycFormData'] = design['kycFormData']
        if app_config.platform == 'flutter':
            from .flutter_local_catalogs import flutter_kyc_contract_digest
            from .flutter_business_ports import business_digest
            payload['flutterKycContractDigest'] = flutter_kyc_contract_digest()
            payload['flutterBusinessContractDigest'] = business_digest()
        elif app_config.platform in ('compose', 'android'):
            from .native_kyc_catalog import native_kyc_digest
            language = android_source_language(app_config) if app_config.platform == 'android' else 'kotlin'
            payload['nativeKycContractDigest'] = native_kyc_digest(language)
            if app_config.platform == 'android':
                from . import native_business_ports
                payload['nativeBusinessContractDigest'] = hashlib.sha256(
                    Path(native_business_ports.__file__).read_bytes()
                ).hexdigest()
                from . import android_runtime_wiring, android_ui_rules
                from .android_wheel import wheel_file
                payload['androidWheelContractDigest'] = hashlib.sha256(
                    wheel_file(app_config.namespace)['content'].encode('utf-8')).hexdigest()
                payload['androidThemeContractDigest'] = hashlib.sha256(
                    Path(android_ui_rules.__file__).read_bytes()).hexdigest()
                payload['androidRuntimeWiringDigest'] = hashlib.sha256(
                    Path(android_runtime_wiring.__file__).read_bytes()).hexdigest()
                from . import android_phone_input
                payload['androidPhoneInputDigest'] = hashlib.sha256(
                    Path(android_phone_input.__file__).read_bytes()).hexdigest()
        from .platform_permissions import requested_android_permission
        payload['platformPermissions'] = {
            action['id']: permission for action in design['document']['interactions']
            if (permission := requested_android_permission(action))
        }
    payload["technicalBaseline"] = technical_baseline(app_config.platform)
    payload.update({"script_version": SCRIPT_VERSION, "pipeline_version": HTML_PIPELINE_VERSION,
                    "application_pipeline_version": APP_BUILDER_PIPELINE_VERSION,
                    "referenceViewport": [getattr(app_config, "viewport_width", 390), getattr(app_config, "viewport_height", 844)],
                    "classification_source": "interaction_document.json",
                    "sourcePages": {page: [(item["sourceDirectory"], item["state"]) for item in states] for page, states in groups.items()},
                    "design_files": [{"name": path.relative_to(design_root).as_posix(), "digest": file_digest(path)} for path in sorted(paths) if path.is_file()]})
    payload['codegen_mode'] = getattr(app_config, 'codegen_mode', 'auto')
    payload['codegen_batch_size'] = getattr(app_config, 'codegen_batch_size', 2)
    payload["ui_binding_contract_version"] = 1 if app_config.platform == "compose" else None
    identity_path = design_root / "ui_binding_identities.json"
    payload["ui_binding_identity_digest"] = file_digest(identity_path) if identity_path.is_file() else None
    return hashlib.sha256(json.dumps(payload, ensure_ascii=False, sort_keys=True).encode("utf-8")).hexdigest()


def read_cache(cache_path: Path, fingerprint: str):
    if not cache_path.exists():
        return None
    try:
        data = json.loads(cache_path.read_text(encoding="utf-8"))
        if isinstance(data, dict) and data.get("fingerprint") == fingerprint and "data" in data:
            return data["data"]
        log(f"⚠️ 缓存已过期或格式不兼容: {cache_path}", logging.WARNING)
    except Exception as e:
        log(f"⚠️ 缓存读取失败: {cache_path} => {e}", logging.WARNING)
    return None


def write_cache(cache_path: Path, fingerprint: str, data: Any):
    write_file(json.dumps({
        "fingerprint": fingerprint,
        "data": data,
    }, ensure_ascii=False, indent=2), cache_path)


def analysis_wait_timeout(app_config, count, retry=False):
    workers = getattr(app_config, 'llm_workers', 3) if getattr(app_config, 'execution_mode', 'parallel') == 'parallel' else 1
    qps = getattr(app_config, 'llm_qps', 0.5)
    per_wave = getattr(app_config, 'llm_timeout_seconds', 600) + workers / qps
    return max(120 if retry else 300, math.ceil(count / workers) * per_wave)


def _scoped_analysis_source(states):
    from .prompt_visual_inputs import scope_projected_html

    state_ids = {item['state'] for item in states}
    projected = [dict(item, htmlContent=scope_projected_html(item['htmlContent'], state_ids))
                 for item in states]
    return html_source_blocks(projected)


def _analysis_state_batches(states):
    # Proactive byte budget. The selected model has the final say on context size.
    budget = 370_000
    content = html_source_blocks(states)
    if len(content.encode('utf-8')) <= budget:
        yield states, content
        return
    content = _scoped_analysis_source(states)
    if len(content.encode('utf-8')) <= budget or len(states) == 1:
        yield states, content
        return
    mid = len(states) // 2
    yield from _analysis_state_batches(states[:mid])
    yield from _analysis_state_batches(states[mid:])


def analyze_ui(app_config: AppConfig, scheduler: Scheduler) -> list:
    """HTML页面批量分析；沿用原脚本的并行调度和解析重试。"""
    groups = _config_html_groups(app_config)
    if not groups:
        raise ValueError(f"{app_config.design_dir} /html 下没有找到合法 HTML 页面")
    parts = {}
    done = 0
    expected_state_map = {}
    screen_size_map = {}
    task_inputs = {}
    failed_queue = []
    context_rejected = []
    failure_errors = {}
    max_parse_retry_rounds = 2
    callback_lock = threading.RLock()
    run_started = time.monotonic()
    analysis_report = {'schemaVersion': 1, 'runId': uuid.uuid4().hex, 'cacheUsed': False,
                       'startedAt': datetime.now().astimezone().isoformat(),
                       'executionMode': getattr(app_config, 'execution_mode', 'parallel'),
                       'status': 'running', 'requests': []}

    def persist_analysis_report():
        analysis_report['durationSeconds'] = round(time.monotonic()-run_started, 3)
        report_path = Path('result') / app_config.appid / 'ui_analysis_report.json'
        write_file(json.dumps(analysis_report, ensure_ascii=False, indent=2), report_path)
        if getattr(app_config, 'app_output_dir', None):
            write_file(json.dumps(analysis_report, ensure_ascii=False, indent=2),
                       Path(app_config.app_output_dir) / 'ui_analysis_report.json')

    system = "You are a senior mobile UI designer. Output strict JSON only. " + HTML_REFERENCE_RULES + DATA_BUSINESS_RULES

    def make_callback(task_id, attempt: int = 0, request=None):
        def cb(resp):
            nonlocal done
            task = task_inputs[task_id]
            screen_name = task['screen']
            states = task['states']
            parse_started = time.monotonic()
            record = {'page': screen_name, 'states': expected_state_map[task_id],
                      'parseAttempt': attempt+1, 'status': 'failed'}
            try:
                if resp is None:
                    if request is not None and request.error is not None:
                        raise request.error
                    raise ValueError("LLM returned no response")
                cleaned = extract_json(resp)
                data = safe_json(cleaned)
                if not isinstance(data, dict):
                    raise ValueError("HTML UI analysis must return a JSON object")
                if screen_size_map.get(task_id):
                    data["screen_size"] = screen_size_map[task_id]
                if isinstance(data, dict):
                    data["design_references"] = [
                        {"state": item["state"], "html": str(item["sourceHtml"].resolve()),
                         "sourceDirectory": item["sourceDirectory"], "relativeHtmlPath": item["relativeHtmlPath"], "screenSize": item["screenSize"],
                         "designRoot": str(app_config.design_dir.resolve()),
                         "htmlContent": item.get('htmlContent'), "stateSelector": item.get('stateMetadata', {}).get('stateSelector', ''),
                         "description": item.get("stateDescription", item["desc"])}
                        for item in states
                    ]
                    data["common_description"] = groups[screen_name][0].get("commonDescription", "")
                    data["component_references"] = groups[screen_name][0].get("componentLibrary", [])
                    data["design_item_id"] = screen_name
                    data["prd_context"] = "\n\n".join(dict.fromkeys(item.get("prdContext", "") for item in groups[screen_name]))
                    actual_states = [state.get("name") for state in data.get("states", []) if isinstance(state, dict)]
                    if actual_states and (set(actual_states) != set(expected_state_map[task_id]) or len(actual_states) != len(expected_state_map[task_id])):
                        raise ValueError(f"HTML states mismatch: expected={expected_state_map[task_id]}, actual={actual_states}")
                    if not actual_states:
                        raise ValueError("HTML analysis must include all declared states")
                data = normalize_screen_data(screen_name, data, expected_state_map[task_id])
                if (Path(app_config.design_dir) / 'interaction_document.json').is_file():
                    from .interaction_inputs import apply_control_semantics
                    data = apply_control_semantics(_interaction_design(app_config), screen_name, data)
                data["is_multi_state"] = len(groups[screen_name]) > 1
                if attempt > 0:
                    log(f"✅ {screen_name} 重试解析完成: retry={attempt}")
                else:
                    log(f"✅ {screen_name} 解析完成")
                write_cache(task['cachePath'], task['cacheKey'], cleaned)
                parts[task_id] = data
                failure_errors.pop(task_id, None)
                record['status'] = 'passed'
            except Exception as e:
                record['errorType'] = type(e).__name__
                failure_errors[task_id] = str(e)
                if request is not None and request.error is not None and is_context_length_error(request.error):
                    record['status'] = 'context_rejected'
                    context_rejected.append(task_id)
                elif request is None or request.error is None:
                    failed_queue.append(task_id)
                if attempt > 0:
                    log(f"❌ 重试解析失败: {screen_name}, retry={attempt} => {str(e)}", logging.ERROR)
                else:
                    log(f"❌ 解析失败: {screen_name} => {str(e)}", logging.ERROR)
            metrics = getattr(request, 'builder2_metrics', {})
            attempts = metrics.get('attempts', [])
            record.update(inputChars=len(request.prompt) if request is not None else 0,
                          inputBytes=len(request.prompt.encode('utf-8')) if request is not None else 0,
                          cacheUsed=bool(getattr(request, 'builder2_cache_hit', False)),
                          submittedAt=metrics.get('submittedAtTime'), completedAt=datetime.now().astimezone().isoformat(),
                          systemChars=len(system), outputChars=len(resp) if isinstance(resp, str) else 0,
                          transportAttempts=len(attempts), transportRetries=max(0,len(attempts)-1),
                          rateLimitFailures=sum(bool(a.get('rateLimited')) for a in attempts),
                          queueSeconds=round(attempts[0]['waitSeconds'],3) if attempts else None,
                          retryWaitSeconds=round(sum(a['waitSeconds'] for a in attempts[1:]),3),
                          requestSeconds=round(sum(a['durationSeconds'] for a in attempts),3) if attempts else None,
                          callbackWaitSeconds=round(parse_started-attempts[-1]['endedAt'],3) if attempts else None,
                          parseSeconds=round(time.monotonic()-parse_started,3),
                          totalSeconds=round(time.monotonic()-metrics.get('submittedAt',parse_started),3),
                          attempts=[{k:v for k,v in a.items() if k not in {'startedAt','endedAt'}} for a in attempts])
            analysis_report['requests'].append(record)
            persist_analysis_report()
            log('Builder2 UI timing: '+json.dumps(record,ensure_ascii=False))
            done += 1

        def guarded_callback(resp):
            with callback_lock:
                cb(resp)
        return guarded_callback

    def submit_analysis_task(task_id: str, attempt: int = 0):
        task = task_inputs[task_id]
        screen_name = task['screen']
        prompt = task["prompt"]
        if attempt > 0:
            prompt += f"""

RETRY CONTEXT:
- Previous UI analysis JSON parse failed for screen `{screen_name}`.
- Previous parse error: {failure_errors.get(task_id, 'unknown error')}
- Regenerate the JSON for all states listed in this request only.
- The response must be strict valid JSON and must not include Markdown fences or comments.
"""
        task_name = f"analyze-ui:{task_id}" if attempt == 0 else f"analyze-ui:{task_id}:retry-{attempt}"
        request = LLMRequest(prompt=prompt, system=system)
        request.builder2_metrics = {'submittedAt': time.monotonic(),
                                   'submittedAtTime': datetime.now().astimezone().isoformat(), 'attempts': []}
        if attempt == 0 and getattr(app_config, 'use_cache', False):
            cached = read_cache(task['cachePath'], task['cacheKey'])
            if isinstance(cached, str):
                try:
                    candidate = safe_json(cached)
                    names = [s.get('name') for s in candidate.get('states', [])]
                    if set(names) != set(expected_state_map[task_id]) or len(names) != len(expected_state_map[task_id]):
                        raise ValueError('Cached state identities differ')
                    candidate = normalize_screen_data(screen_name, candidate, expected_state_map[task_id])
                    if (Path(app_config.design_dir) / 'interaction_document.json').is_file():
                        from .interaction_inputs import apply_control_semantics
                        apply_control_semantics(_interaction_design(app_config), screen_name, candidate)
                except (ValueError, TypeError, AttributeError, KeyError):
                    pass  # Revalidate page-level caches under the current contracts.
                else:
                    request.builder2_cache_hit = True
                    log(f'UI page cache hit: {screen_name}')
                    make_callback(task_id, attempt, request)(cached)
                    return
        scheduler.submit(
            req=request,
            cb=make_callback(task_id, attempt, request),
            name=task_name,
        )

    def register_analysis_task(task_id, screen, states, states_text):
        expected_state_map[task_id] = [s["state"] for s in states] or ["default"]
        screen_size_map[task_id] = next((s.get("screenSize") for s in states if s.get("screenSize")), {})
        is_multi_state = len(groups[screen]) > 1
        batch_rule = '\n- This request covers a subset of the screen. Keep the same screen name.' if task_id != screen else ''
        prompt = f"""
Analyze HTML mobile UI sources at the supplied CSS reference viewport.

Screen Name: {screen}

STATE IDENTITY CONTRACT:
- Required state names: {json.dumps(expected_state_map[task_id], ensure_ascii=False)}
- Source HTML state projections: {json.dumps([{'relativeHtmlPath': s['relativeHtmlPath'], 'state': s['state'], 'stateSelector': s.get('stateMetadata', {}).get('stateSelector', '')} for s in states], ensure_ascii=False)}
- Return exactly one states entry for each required name, with no missing, duplicate or extra names.
- states[*].name MUST use the exact document-declared state name above. Business labels, description
  wording and HTML identifiers do not rename states; do not invent aliases such as loanReviewing.{batch_rule}

IMPORTANT:
{"These are multiple states of ONE screen." if is_multi_state else "This is a single screen."}

{states_text}

IMPORTANT FOR THIS STAGE:
- The description above has been filtered to remove AI_BINDING_HINTS blocks.
- If any API binding or backend interface text remains, ignore it for UI extraction.
- Only extract UI structure, visible components, state fields, and event slots.
- Do NOT implement or infer API calls here.
- If the UI description says the user clicks/taps a visible text or icon, model that item as a clickable component
  (for example button/icon button/text button) with an onClick event instead of a static text/image.
- If the description says an input automatically triggers after value completion, keep the input's onValueChange event.

TASK:
1. Extract shared layout
2. Extract components
3. If multiple states, identify differences

STRICT OUTPUT FORMAT:
{{
  "screen_name": "{screen}",
  "is_multi_state": {str(is_multi_state).lower()},
  "base_layout": {{
    "type": "column | row | stack",
    "padding": number,
    "background": "hex",
    "layoutIntent": "responsive summary such as centered content with bottom action"
  }},
  "screen_size": {{"width": number, "height": number}},
  "safe_area": {{"top": number, "bottom": number, "left": number, "right": number}},
  "states": [
    {{
      "name": "state_name",
      "layout": {{
        "type": "column | row | stack",
        "padding": number,
        "background": "hex"
      }},
      "visual_reference": {{
        "layoutIntent": "responsive screen-level layout intent",
        "notes": "important visual observations"
      }},
      "components": [
        {{
          "type": "text | image | button | input | card",
          "id": "stable_component_id_for_event_binding",
          "text": "",
          "label": "",
          "placeholder": "",
          "events": ["onClick | onValueChange | onSelect | onFocus"],
          "stateField": "state_field_name_for_input_or_selection",
          "actionHint": "natural_language_action_if_component_triggers_business",
          "style": {{
            "font_size": number,
            "color": "hex"
          }},
          "bounds": {{"x": number, "y": number, "width": number, "height": number}},
          "relativeBounds": {{"x": 0.0, "y": 0.0, "width": 0.0, "height": 0.0}},
          "layoutIntent": "responsive intent: full-width input, centered logo, bottom-pinned primary button, etc.",
          "visualRole": "logo | title | subtitle | primaryAction | secondaryAction | input | icon | content",
          "textLayoutIntent": "singleLine | naturalWrap | inlineRichText | explicitMultiline | none",
          "contentWidthIntent": "fullWidth | normalMargins | narrowColumn | intrinsic"
        }}
      ]
    }}
  ]
}}
"""
        task_inputs[task_id] = {
            "screen": screen,
            "states": states,
            "visualText": states_text,
            "prompt": prompt,
            "cacheKey": hashlib.sha256(('ui-page-v1\0' + system + '\0' + prompt).encode()).hexdigest(),
            "cachePath": Path('result') / app_config.appid / 'ui_pages' / (task_id + '.json'),
        }
        return task_id, 0

    ready = []
    for screen, states in groups.items():
        screen_batches = list(_analysis_state_batches(states))
        if len(screen_batches) > 1:
            log(f'{screen}: UI analysis split into {len(screen_batches)} state batches')
        for i, (subset, text) in enumerate(screen_batches, 1):
            task_id = f'{screen}.part-{i}' if len(screen_batches) > 1 else screen
            ready.append(register_analysis_task(task_id, screen, subset, text))

    while ready:
        done = 0
        attempts_by_task = dict(ready)
        for task_id, attempt in ready:
            submit_analysis_task(task_id, attempt)
        total = len(ready)
        start = time.monotonic()
        timeout = analysis_wait_timeout(app_config, total, retry=any(attempts_by_task.values()))
        while done < total:
            if time.monotonic() - start > timeout:
                analysis_report.update(status='timed_out',endedAt=datetime.now().astimezone().isoformat())
                persist_analysis_report()
                raise TimeoutError(f"UI分析超时: done={done}, total={total}")
            time.sleep(0.2)

        ready = [(task_id, attempts_by_task[task_id] + 1) for task_id in failed_queue
                 if attempts_by_task[task_id] < max_parse_retry_rounds]
        failed_queue.clear()
        for task_id in context_rejected:
            task = task_inputs[task_id]
            screen, states = task['screen'], task['states']
            if len(states) > 1:
                mid = len(states) // 2
                for i, subset in enumerate((states[:mid], states[mid:]), 1):
                    ready.append(register_analysis_task(f'{task_id}.split-{i}', screen, subset,
                                                        _scoped_analysis_source(subset)))
                log(f'{task_id}: model rejected the prompt size, splitting analysis by state', logging.WARNING)
            else:
                compacted = _scoped_analysis_source(states)
                if len(compacted.encode('utf-8')) < len(task['visualText'].encode('utf-8')):
                    ready.append(register_analysis_task(f'{task_id}.scoped', screen, states, compacted))
                else:
                    size = len(task['prompt'].encode('utf-8')) + len(system.encode('utf-8'))
                    failure_errors[task_id] = (
                        f"页面 {screen} 的单个状态 {states[0]['state']} 已超过模型上下文"
                        f"（输入约 {size:,} 字节）。请精简该状态的设计输入或使用更大上下文的模型。"
                    )
                    continue
            failure_errors.pop(task_id, None)
        context_rejected.clear()

    failed_screen_names = list(failure_errors)
    analysis_report['status'] = 'failed' if failed_screen_names else 'passed'
    analysis_report['endedAt'] = datetime.now().astimezone().isoformat()
    persist_analysis_report()
    if failed_screen_names:
        log(f"❌ UI解析重试后仍失败的页面名称列表: {failed_screen_names}", logging.ERROR)
        raise ValueError(f"HTML UI analysis failed after retries: {failure_errors}")
    else:
        log("✅ UI解析重试后仍失败的页面名称列表: []")
    analyzed_states = defaultdict(dict)
    analyzed_references = defaultdict(dict)
    by_state = {}
    for part in parts.values():
        name = part['screen_name']
        for state in part['states']:
            analyzed_states[name][state['name']] = state
            by_state[name, state['name']] = part
        analyzed_references[name].update({ref['state']: ref for ref in part['design_references']})
    screens = []
    for name, original_states in groups.items():
        names = [item['state'] for item in original_states]
        screen = dict(by_state[name, names[0]])
        screen['states'] = [analyzed_states[name][state] for state in names]
        screen['design_references'] = [analyzed_references[name][state] for state in names]
        screen["source_aliases"] = page_source_aliases(groups[screen["screen_name"]])
        screen["input_type"] = "html"
        write_file(json.dumps(screen, ensure_ascii=False, indent=2),
                   Path("result") / app_config.appid / f"{name}.json")
        screens.append(screen)
    validate_screens(screens, list(groups.keys()))
    return screens


def generate_features(app_config: AppConfig, screens: list, scheduler: Scheduler):
    if (Path(app_config.design_dir) / 'interaction_document.json').is_file():
        design = _interaction_design(app_config)
        modules = defaultdict(list)
        for screen in screens:
            name = screen['screen_name']
            modules[design['pages'][name].get('module') or 'app'].append(name)
        return validate_features([{'name': name, 'screens': names} for name, names in modules.items()], screens)
    """生成模块划分"""
    from .builder2_utils import analysis_screen_inventory
    screen_names = screen_names_from_screens(screens)
    prompt = f"""
Group screens into features.

App:
{app_config.description}

Screens (business/navigation semantics):
{json.dumps(analysis_screen_inventory(screens), ensure_ascii=False)}

Valid screen names:
{screen_names}

Architecture:
{app_config.architecture}

Focus on:
- Read module definitions from the App description first
- Keep module names and included pages consistent with the description
- Every screen must belong to exactly one feature
- Use only valid screen names

Return JSON:
{{
    "features":[
        {{
            "name":"login",
            "screens":["login"]
        }}
    ]
}}
"""
    result = ask_json(prompt, scheduler, system="You are a senior product architect. Output JSON only.",
                      task_name="generate-features")
    return validate_features(result.get("features"), screens)


def generate_navigation(app_config: AppConfig, screens: list, features: list, scheduler: Scheduler):
    """生成导航结构"""
    if (Path(app_config.design_dir) / 'interaction_document.json').is_file():
        from .interaction_inputs import navigation_from_document
        return navigation_from_document(_interaction_design(app_config))
    from .builder2_utils import analysis_screen_inventory
    screen_names = screen_names_from_screens(screens)
    prompt = f"""
Design navigation for this app.

App:
{app_config.description}

Screens (business/navigation semantics):
{json.dumps(analysis_screen_inventory(screens), ensure_ascii=False)}

Features:
{features}

Valid screen names:
{screen_names}

Architecture:
{app_config.architecture}

Requirements:
- Identify entry screen
- Define navigation flow
- Respect feature/module boundaries
- Consider UX best practices
- Use only valid screen names in start_screen and routes

Return JSON:
{{
 "start_screen":"",
 "routes":[
   {{
     "from":"",
     "to":"",
     "type":"push | modal | tab"
   }}
 ]
}}
"""
    result = ask_json(prompt, scheduler, system="You are a senior UX designer. Output JSON only.",
                      task_name="generate-navigation")
    return validate_navigation(result, screens)




def auto_fix(app_config: AppConfig, scheduler=None, max_round: int = 2, build_options=None) -> bool:
    """Use the shared diagnostic-driven transactional OpenHands repair loop."""
    from .build_repair_utils import verify_and_fix_build, BuildRepairSkillError
    options = dict(build_options or {})
    language = platform_default_language(app_config.platform)
    if language != "dart":
        has_kotlin = any(app_config.project_dir.rglob("*.kt"))
        has_java = any(app_config.project_dir.rglob("*.java"))
        if has_java and not has_kotlin:
            language = "java"
    kwargs: Dict[str, Any] = dict(project_dir=app_config.project_dir, platform=app_config.platform,
                  package_name=app_config.namespace, language=language,
                  verify_build=True, auto_fix_build=True, max_fix_rounds=max_round,
                  repair_agent_backend="openhands")
    kwargs.update(options)
    # Dependency resolution and source/API repairs often require separate rounds.
    # Keep explicit user caps; otherwise the overall time budget bounds retries.
    kwargs.setdefault("max_agent_rounds", None)
    kwargs.setdefault("repair_skill_dir", str(Path(__file__).resolve().parent / "skills/ui-build-repair"))
    if kwargs['repair_agent_backend'] == 'openhands':
        from .builder2_utils import Builder2BuildRepairPolicy
        kwargs.setdefault('repair_policy', Builder2BuildRepairPolicy(app_config))
    report_path = app_config.app_output_dir / "build_verification_report.json"
    try:
        report = verify_and_fix_build(**kwargs)
    except BuildRepairSkillError:
        report_path.parent.mkdir(parents=True, exist_ok=True)
        report_path.write_text(json.dumps({"status": "failed", "failureReason": "repair_skill_loading_failed"}, indent=2), encoding="utf-8")
        raise
    except Exception as exc:
        log_error('Build verification raised an exception', exc)
        report = {"status": "failed", "failureReason": "build_verification_exception",
                  "errorType": type(exc).__name__, 'error': redact_log_text(str(exc))}
    report_path.parent.mkdir(parents=True, exist_ok=True)
    report_path.write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")
    return report["status"] == "passed"






def generate_code_prompt(app_config: AppConfig, screens: list, features, navigation) -> str:
    from .interaction_inputs import UI_GENERATION_SCOPE, ui_navigation_context

    generators = {"compose": generate_compose_code_prompt, "android": generate_android_code_prompt,
                  "flutter": generate_flutter_code_prompt}
    if app_config.platform not in generators:
        raise ValueError(f"Unsupported platform: {app_config.platform}")
    prompt = generators[app_config.platform](app_config, screens, features, ui_navigation_context(navigation))
    from .main_container import main_container_prompt
    prompt += main_container_prompt(navigation, app_config.platform)
    if app_config.platform == 'android':
        from .android_ui_rules import ANDROID_THEME_RULES
        prompt += ANDROID_THEME_RULES
        from .android_runtime_wiring import ANDROID_RUNTIME_RULES
        from .android_wheel import wheel_prompt
        prompt += ANDROID_RUNTIME_RULES + wheel_prompt(app_config.namespace)
        from .android_phone_input import ANDROID_PHONE_INPUT_RULES
        prompt += ANDROID_PHONE_INPUT_RULES
    prompt += '''\nBASE APPLICATION PERMISSION CONTRACT:
- Preserve <uses-permission android:name="android.permission.INTERNET" /> in the main
  Android manifest for every platform. This is a template requirement, independent of
  simulated permission text or whether backend API implementation is generated.
- Do not restrict it with maxSdkVersion or remove it through manifest-merger directives.
'''
    from .builder2_utils import BUILDER2_ASYNC_RULES
    from .prototype_wiring import PROTOTYPE_WIRING_RULES
    prompt += '\n' + BUILDER2_ASYNC_RULES
    prompt += '\n' + UI_GENERATION_SCOPE + PROTOTYPE_WIRING_RULES
    if (Path(app_config.design_dir) / 'interaction_document.json').is_file():
        from .interaction_inputs import INTERACTION_GENERATION_RULES
        from .native_navigation import NATIVE_PROTOTYPE_NAVIGATION_RULES
        prompt = re.sub(r'(?m)^- .*minimal no-op/state-only click handler.*$',
                '- Business-dependent controls call prototype wiring methods and expose typed production result receivers.', prompt)
        prompt = prompt.replace('leave a ViewModel TODO/state placeholder only',
                                'expose typed ViewModel state and host-event/result interfaces')
        prompt = re.sub(r'(?m)^- .*leave a Controller/ViewModel TODO/state placeholder only.*$',
                        '- Expose typed page state and host intent/result interfaces for business data.', prompt)
        prompt = re.sub(r'(?m)^- Direct navigation is allowed only for purely local navigation.*$',
                        '- UI-only navigation follows the implementation scope below.', prompt)
        prompt += '\n' + INTERACTION_GENERATION_RULES
        prompt += NATIVE_PROTOTYPE_NAVIGATION_RULES.get(app_config.platform, '')
        if app_config.platform == 'android':
            prompt = prompt.replace('- AndroidManifest.xml\n',
                '- AndroidManifest.xml, except when declaring a permission explicitly required by a system action. '
                'The builder preserves permission declarations and registers generated Activities.\n')
            from .native_business_ports import native_business_prompt
            prompt += native_business_prompt(app_config.namespace, android_source_language(app_config), navigation)
        if app_config.platform in ('compose', 'android'):
            from .flutter_local_catalogs import flutter_kyc_screens
            from .native_kyc_catalog import native_kyc_prompt
            if flutter_kyc_screens(_interaction_design(app_config), navigation):
                language = android_source_language(app_config) if app_config.platform == 'android' else 'kotlin'
                prompt += native_kyc_prompt(app_config.namespace, language)
        if app_config.platform == 'flutter':
            prompt = prompt.replace('- Android/iOS native files (AndroidManifest.xml, Info.plist, etc.)',
                '- Native platform files unrelated to a declared system action')
            prompt = prompt.replace('All file paths are project-relative and start with lib/;',
                'Dart paths are project-relative and start with lib/; native files use their platform paths;')
            from .flutter_local_catalogs import flutter_kyc_prompt, uses_flutter_kyc
            from .flutter_business_ports import business_port_prompt
            prompt += business_port_prompt(app_config.namespace, _interaction_design(app_config), navigation)
            if uses_flutter_kyc(_interaction_design(app_config), navigation):
                prompt += flutter_kyc_prompt()
    if app_config.platform == 'compose':
        from .builder2_utils import BUILDER2_PROTOTYPE_NAVIGATION_RULES, BUILDER2_UI_CONTRACT_RULES
        prompt += BUILDER2_UI_CONTRACT_RULES
        if navigation.get('prototypePageIndex') and getattr(app_config, 'codegen_screen_scope', None) is None:
            prompt += BUILDER2_PROTOTYPE_NAVIGATION_RULES
        prompt += '''

COMPOSE APPLICATION HOST CONTRACT:
- The generated MainActivity calls AppNavHost() without arguments.
- Generate one public @Composable fun AppNavHost() in the application namespace,
  containing the complete NavDisplay/entryProvider graph and connecting every required screen callback.
- Render each page's ui_binding_manifest source.symbol in its own composable destination
  within the Nav3 entryProvider. Keep typed entry registrations inline in the graph used by AppNavHost.
- Other graph functions may require inputs, but AppNavHost must supply them using
  the supplied localConfig and page/flow draft state. Business wiring points must not require services.
- Preserve startup completion callbacks, input values, return context and navigation results.
- Do not remove callbacks, give them empty defaults, hardcode a success destination,
  or invent authenticated/consented state to satisfy the entry signature.
'''
    prompt = re.sub(r"RESPONSIVE VISUAL REFERENCE RULES \(CRITICAL\):.*?(?=SPLASH VIEWPORT CONTRACT)", HTML_REFERENCE_RULES + "\n", prompt, flags=re.DOTALL)
    prompt = prompt.replace("screenshots", "HTML/CSS sources").replace("screenshot", "HTML/CSS reference")
    aliases = {source: {"screen": s["screen_name"], "state": state} for s in screens for source, state in s.get("source_aliases", {}).items()}
    return prompt + "\nHTML SOURCE ALIASES (not routes):\n" + json.dumps(aliases, ensure_ascii=False) + "\n" + HTML_REFERENCE_RULES + DATA_BUSINESS_RULES + "\nINTERACTION DOCUMENT GLOBAL RULES:\n" + prd_global_rules(app_config.design_dir, appid=app_config.appid) + "\nDESIGN CLASSIFICATION AND COMPONENT CONNECTIONS:\n" + classification_generation_context(app_config)






def generate_code(app_config: AppConfig, screens: list, features, navigation, scheduler: Scheduler) -> list:
    from .builder2_utils import estimate_input_chars, generate_batched_code, MAX_SINGLE_INPUT_CHARS
    mode = getattr(app_config, 'codegen_mode', 'auto')
    if mode not in {'auto', 'single', 'batched'}:
        raise ValueError('codegen_mode must be auto, single or batched')
    size = estimate_input_chars(app_config, screens) if screens and mode != 'single' else 0
    batched = mode == 'batched' or (mode == 'auto' and size > MAX_SINGLE_INPUT_CHARS)
    log(f"Code generation: mode={'batched' if batched else 'single'} estimated_input_chars={size}")
    if batched:
        return generate_batched_code(app_config, screens, features, navigation, scheduler)
    return _generate_code_single(app_config, screens, features, navigation, scheduler)


def _generate_code_single(app_config: AppConfig, screens: list, features, navigation, scheduler: Scheduler) -> list:
    """生成代码"""
    if app_config.platform == "compose":
        from .builder2_utils import prepare_identities
        contract_screens = build_screens_manifest(app_config, screens, features, navigation)["screens"]
        app_config.ui_binding_registry = getattr(app_config, "ui_binding_registry", None) or prepare_identities(app_config.design_dir, contract_screens)
        from .builder2_utils import attach_builder2_request_sources
        app_config.ui_binding_registry = attach_builder2_request_sources(app_config.ui_binding_registry, contract_screens, navigation)
    from .builder2_utils import compact_screen
    base_prompt = generate_code_prompt(app_config, [compact_screen(screen) for screen in screens],
                                       features, navigation) + """

HTML SOURCE REFERENCE RULES (CRITICAL):
- Full HTML and local CSS/SVG source are supplied below, not screenshot attachments.
- Preserve their cascade, responsive hierarchy, actual spacing/font sizes and current state.
- Never render whole HTML in a WebView or add browser/network runtime dependencies.
- Never generate UI copy from API hints or generator instructions.
- Backend-dependent actions use named prototype wiring methods. Continue declared prototype navigation.
- Native layout adapts to the host viewport, insets and keyboard.

TEXT RESOURCE RULES (CRITICAL):
- Do not intentionally hardcode user-facing copy as permanent inline literals.
- The generator will post-process visible UI copy into generated resource files such as `strings_gen.xml` or `AppStrings`.
- Keep visible text literals simple and localized to UI arguments only; do not mix route IDs, API IDs, binding IDs, or state keys with visible labels.
- Do not create or overwrite Android `res/values/strings.xml`; generated UI copy belongs in `res/values/strings_gen.xml`.

HTML SOURCE REFERENCES:
""" + code_generation_html_index(screens, app_config) + """

AI BINDING SCREEN IMPLEMENTATION RULES (CRITICAL):
""" + code_generation_binding_screen_rules(app_config) + """

JSON VALIDITY REQUIREMENTS (CRITICAL):
- Return a single valid JSON object matching {"files":[{"path":"","content":""}]}.
- Each content value is source code embedded in a JSON string.
- Escape every backslash as \\.
- Escape every double quote inside content as \".
- Do not include raw control characters in strings.
- Do not use Markdown fences.
- Generate every local source file referenced by imports/exports/parts except files explicitly supplied by the builder.
- Do not return only an entry file unless all referenced classes are defined inside it.
"""
    last_error = None
    last_paths = []
    retained = None
    retained_issue = None
    navigation_contract_files = getattr(app_config, 'compose_navigation_contract_files', None)

    max_generation_attempts = MAX_RESPONSE_ATTEMPTS
    for attempt in range(max_generation_attempts):
        prompt = base_prompt
        if navigation_contract_files is not None:
            from .compose_utils import discover_compose_screens
            prompt += '\nREQUIRED SCREEN CONTRACTS TO PRESERVE DURING NAVIGATION REPAIR:\n' + json.dumps(
                discover_compose_screens(navigation_contract_files, app_config.namespace), ensure_ascii=False)
            prompt += '\nEXISTING NAVIGATION SOURCES TO CONNECT THROUGH THE APPLICATION HOST:\n' + json.dumps(
                [item for item in navigation_contract_files if 'NavHost(' in str(item.get('content', ''))], ensure_ascii=False)
        if last_error is not None:
            prompt += f"""

The previous generated file set was incomplete.
Validation error:
{last_error}

Previous file paths:
{last_paths}

Regenerate the FULL files JSON. Include all missing local import targets and keep lib/main.dart consistent.
For Jetpack Compose, every screen entry MUST be a top-level @Composable fun XxxScreen(...), never class/object XxxScreen.
Do NOT generate network/API SDK/repository/data-source code. Preserve callable prototype stubs and their wiring markers.
If validation mentions visual fidelity, follow the supplied HTML/CSS values and responsive intent; do not substitute generic margins or typography.
If the validation error mentions AI_BINDING_HINTS or delegating to another Screen, regenerate the affected screens as independent pages. Do not use `OtherScreen(...)` as the whole body; duplicate the visible layout or extract only small reusable components.
"""
        repair_paths = getattr(retained_issue or last_error, 'repair_paths', None)
        if retained is not None and repair_paths:
            from .builder2_utils import phase_repair_context
            prompt += ('\nFILE REPAIR SCOPE overrides full-generation instructions: emit ONLY '+json.dumps(repair_paths)+
                       '\nOther files are retained and all validations will run again. Existing evidence:\n'+
                       json.dumps(phase_repair_context(retained,repair_paths),ensure_ascii=False))
        task_name = "generate-code" if attempt == 0 else f"generate-code:visual-retry-{attempt}"
        log(f"🧩 代码生成第 {attempt + 1}/{max_generation_attempts} 轮提交: {task_name}")
        accepted_candidate = False
        try:
            result = ask_json(
                prompt=prompt + codegen_instructions(CODEGEN_FILES),
                scheduler=scheduler,
                system="You are a senior UI engineer. Output JSON only.",
                image_paths=None,
                task_name=task_name,
                timeout_seconds=getattr(app_config, "llm_timeout_seconds", 600),
                response_format=codegen_response_format(CODEGEN_FILES, repair_paths),
                parse_retries=0
            )
            validate_codegen_response(result, CODEGEN_FILES, repair_paths)
            if retained is not None and repair_paths:
                from .builder2_utils import merge_phase_file_patch
                result = merge_phase_file_patch(retained,result,repair_paths)
            retained = result
            accepted_candidate = True
            files = validate_generated_files(result.get("files"))
            last_paths = sorted(generated_file_paths(files))
            validated = validate_generated_project_files(
                app_config,
                screens,
                files,
                strict_visual_fidelity=attempt + 1 < max_generation_attempts,
                navigation=navigation,
            )
            from .prototype_wiring import collect_prototype_wiring
            collect_prototype_wiring(validated, navigation)
            if app_config.platform == 'compose':
                from .compose_utils import validate_compose_screen_contracts_preserved
                from .builder2_utils import validate_builder2_compose_navigation_inputs
                if navigation_contract_files is not None:
                    validate_compose_screen_contracts_preserved(navigation_contract_files, validated, app_config.namespace)
                validate_builder2_compose_navigation_inputs(app_config, navigation, validated)
            elif navigation.get('prototypePageIndex'):
                from .native_navigation import validate_native_prototype_navigation
                validate_native_prototype_navigation(app_config.platform, validated, navigation)
            return validated
        except ValueError as e:
            from .compose_utils import ComposeNavigationContractError
            if isinstance(e, ComposeNavigationContractError) and navigation_contract_files is None:
                navigation_contract_files = files
            if not isinstance(e, CodegenProtocolError) and accepted_candidate:
                retained_issue = e
            last_error = e
            if attempt + 1 < max_generation_attempts:
                log(f"⚠️ 代码生成结果不完整，准备第 {attempt + 2}/{max_generation_attempts} 轮重试: {e}", logging.WARNING)
            else:
                log(f"❌ 代码生成结果仍不完整，已无剩余重试次数: {e}", logging.ERROR)

    raise ValueError(f"代码生成结果不完整: {last_error}")


def create_project_structure(app_config: AppConfig):
    """创建项目结构"""
    if app_config.platform == "compose" or app_config.platform == "android":
        create_android_project_skeleton(app_config)
        merge(app_config)
    elif app_config.platform == "flutter":
        create_flutter_project_skeleton(app_config)


def merge(app_config: AppConfig):
    """合并其他项目必需文件"""
    if app_config.platform == "compose" or app_config.platform == "android":
        create_values(app_config)
        create_drawable(app_config)
        create_mipmap(app_config)
        create_xml(app_config)
        create_android_manifest(app_config)
        create_app_class(app_config)
    elif app_config.platform == "flutter":
        pass


def create_extra_components(app_config: AppConfig, navigation: dict, files: Optional[list] = None):
    """创建额外的不依赖AI生成的组件"""
    if app_config.platform == "compose":
        from .builder2_utils import create_builder2_compose_extra_components
        create_builder2_compose_extra_components(app_config, navigation, files or [])
    elif app_config.platform == "android":
        create_android_extra_components(app_config, navigation, preserve_runtime_permissions=True)
        if navigation.get('prototypePageIndex'):
            from .native_navigation import install_android_prototype_index
            install_android_prototype_index(app_config, navigation, files or [])
    elif app_config.platform == "flutter":
        create_flutter_extra_components(app_config)


def apply_splash_layout_requirements(app_config, files, screens):
    from .common_utils import normalize_splash_layout_files
    issues = []
    files = normalize_splash_layout_files(files, screens, app_config.platform, issues=issues)
    if issues:
        log(f"Unresolved splash layout shapes: platform={app_config.platform} count={len(issues)}", logging.WARNING)
        if getattr(app_config, 'app_output_dir', None):
            write_file(json.dumps({'platform': app_config.platform, 'issues': issues}, ensure_ascii=False, indent=2),
                       app_config.app_output_dir / 'splash_layout_audit.json')
    return files


def fix_error_codes(app_config: AppConfig, files: list) -> list:
    """修复错误"""
    if getattr(app_config, 'builder2_openhands_mode', False):
        from .builder2_utils import builder2_safe_source_files
        return builder2_safe_source_files(files)
    if app_config.platform == "compose":
        files = fix_compose_error_codes(files)
    elif app_config.platform == "android":
        files = fix_android_error_codes(files, app_config)
    elif app_config.platform == "flutter":
        files = fix_flutter_error_codes(files, app_config)
    return files


def write_files(app_config: AppConfig, files: list):
    """批量写入文件"""
    if app_config.platform == "compose" or app_config.platform == "android":
        from .builder2_utils import write_builder2_android_files
        write_builder2_android_files(app_config, files)
    elif app_config.platform == "flutter":
        write_flutter_files(app_config, files)
        normalize_flutter_generated_annotations(app_config.project_dir)
    else:
        raise ValueError("Unsupported platform")
    from .common_utils import ensure_project_internet_permission
    ensure_project_internet_permission(app_config.project_dir, app_config.platform)


def create_request_scheduler(app_config):
    from .job_scheduler import ParallelRequestScheduler
    from .builder2_utils import Builder2ObservedProvider
    provider = Builder2ObservedProvider(app_config.llm_provider)
    mode = getattr(app_config, 'execution_mode', 'parallel')
    if mode == 'serial':
        return Scheduler(provider, qps=getattr(app_config, 'llm_qps', 0.5),
                         retries=getattr(app_config, 'llm_max_attempts', 8),
                         timeout_seconds=getattr(app_config, 'llm_timeout_seconds', 600))
    if mode != 'parallel':
        raise ValueError('execution_mode must be parallel or serial')
    return ParallelRequestScheduler(provider,
        workers=getattr(app_config, 'llm_workers', 3), qps=getattr(app_config, 'llm_qps', 0.5),
        max_attempts=getattr(app_config, 'llm_max_attempts', 8),
        timeout_seconds=getattr(app_config, 'llm_timeout_seconds', 600))


@log_exceptions('HTML project generation')
def build_project(app_config: AppConfig, build_options=None):
    check_interaction_delivery(app_config.design_dir, app_config.appid)
    _interaction_design(app_config)
    return _build_after_delivery_check(app_config, build_options)


def _build_after_delivery_check(app_config: AppConfig, build_options):
    scheduler = create_request_scheduler(app_config)
    try:
        return _build_project(app_config, build_options, scheduler)
    finally:
        if hasattr(scheduler, 'close'):
            scheduler.close()


def _build_project(app_config: AppConfig, build_options, scheduler):
    """构建工程项目"""
    app_config.builder2_openhands_mode = (build_options or {}).get('repair_agent_backend', 'openhands') == 'openhands'
    log(f"🤖 LLM: {app_config.llm_provider.name()}")
    prepare_html_manifest(app_config, scheduler)
    log("🧹 清理输出目录...")
    app_root = app_config.app_output_dir
    from .common_utils import APP_ARTIFACT_MANIFEST, begin_app_artifact, finalize_app_artifact
    publication_id = begin_app_artifact(app_root)
    clear_folder(app_root, preserve=(APP_ARTIFACT_MANIFEST,))
    app_config.project_dir.mkdir(parents=True, exist_ok=True)

    if app_config.platform == "compose":
        from .builder2_utils import prepare_source_identities
        app_config.ui_binding_registry = prepare_source_identities(app_config.design_dir, _config_html_groups(app_config))
    fingerprint = build_input_fingerprint(app_config)
    write_interaction_diagnostics(app_config, fingerprint)
    write_file(json.dumps(technical_baseline(app_config.platform), ensure_ascii=False, indent=2),
               app_config.app_output_dir / "technical_baseline.json")
    # UI分析
    log("🔍 分析 UI...")
    if app_config.use_cache:
        ui_cache_path = Path("result") / app_config.appid / "temp_ui.json"
        screens = read_cache(ui_cache_path, fingerprint)
        if screens is not None:
            log("🔍 读取 UI 分析缓存...")
            now=datetime.now().astimezone().isoformat()
            ui_report={'schemaVersion':1,'runId':uuid.uuid4().hex,'cacheUsed':True,'status':'passed',
                       'startedAt':now,'endedAt':now,'durationSeconds':0,'requests':[],
                       'cachedPages':[s['screen_name'] for s in screens]}
            write_file(json.dumps(ui_report,ensure_ascii=False,indent=2),Path('result')/app_config.appid/'ui_analysis_report.json')
            write_file(json.dumps(ui_report,ensure_ascii=False,indent=2),Path(app_config.app_output_dir)/'ui_analysis_report.json')
        else:
            screens = analyze_ui(app_config, scheduler)
            write_cache(ui_cache_path, fingerprint, screens)
    else:
        screens = analyze_ui(app_config, scheduler)
        ui_cache_path = Path("result") / app_config.appid / "temp_ui.json"
        write_cache(ui_cache_path, fingerprint, screens)

    # feature划分
    log("🧠 生成模块...")
    if app_config.use_cache:
        feature_cache_path = Path("result") / app_config.appid / "temp_feature.json"
        features = read_cache(feature_cache_path, fingerprint)
        if features is not None:
            log("🔍 读取 模块 分析缓存...")
        else:
            features = generate_features(app_config, screens, scheduler)
            write_cache(feature_cache_path, fingerprint, features)
    else:
        features = generate_features(app_config, screens, scheduler)
        feature_cache_path = Path("result") / app_config.appid / "temp_feature.json"
        write_cache(feature_cache_path, fingerprint, features)

    # navigation
    log("🧭 生成导航...")
    if app_config.use_cache:
        navigation_cache_path = Path("result") / app_config.appid / "temp_navigation.json"
        navigation = read_cache(navigation_cache_path, fingerprint)
        if navigation is not None:
            log("🔍 读取 导航 分析缓存...")
        else:
            navigation = generate_navigation(app_config, screens, features, scheduler)
            write_cache(navigation_cache_path, fingerprint, navigation)
    else:
        navigation = generate_navigation(app_config, screens, features, scheduler)
        navigation_cache_path = Path("result") / app_config.appid / "temp_navigation.json"
        write_cache(navigation_cache_path, fingerprint, navigation)

    # code
    log("💻 生成代码...")
    from .builder2_utils import load_builder2_verified_code, builder2_verified_source_files, restore_builder2_verified_code, save_builder2_verified_code
    from .prototype_wiring import PROTOTYPE_WIRING_MANIFEST, collect_prototype_wiring, written_prototype_wiring
    verified_snapshot = load_builder2_verified_code(app_config, fingerprint) if app_config.use_cache else None
    if verified_snapshot is not None:
        try:
            snapshot_files = builder2_verified_source_files(verified_snapshot)
            files = validate_generated_project_files(app_config, screens, snapshot_files, navigation=navigation)
            if app_config.platform == 'flutter' and navigation.get('prototypePageIndex'):
                snapshot_dart = {item['path']: item['content'] for item in snapshot_files if item['path'].endswith('.dart')}
                validated_dart = {item['path']: item['content'] for item in files if item['path'].endswith('.dart')}
                if snapshot_dart != validated_dart:
                    raise ValueError('Flutter route registration changed and requires a fresh build')
            collect_prototype_wiring(files, navigation)
            if app_config.platform == 'compose':
                from .builder2_utils import validate_builder2_compose_navigation_inputs
                validate_builder2_compose_navigation_inputs(app_config, navigation, files)
            elif navigation.get('prototypePageIndex'):
                from .native_navigation import validate_native_prototype_navigation
                validate_native_prototype_navigation(app_config.platform, files, navigation)
        except ValueError as error:
            log(f"⚠️ 已验证代码缓存未通过当前检查，回退生成缓存: {error}", logging.WARNING)
            verified_snapshot = None
        else:
            log("🔍 复用编译通过的项目缓存...")
    if verified_snapshot is not None:
        pass
    elif app_config.use_cache:
        code_cache_path = Path("result") / app_config.appid / "temp_code.json"
        files = read_cache(code_cache_path, fingerprint)
        if files is not None:
            log("🔍 读取 代码 生成缓存...")
            try:
                files = validate_generated_project_files(app_config, screens, files, navigation=navigation)
                collect_prototype_wiring(files, navigation)
                if app_config.platform == 'compose':
                    from .builder2_utils import validate_builder2_compose_navigation_inputs
                    validate_builder2_compose_navigation_inputs(app_config, navigation, files)
                elif navigation.get('prototypePageIndex'):
                    from .native_navigation import validate_native_prototype_navigation
                    validate_native_prototype_navigation(app_config.platform, files, navigation)
            except ValueError as e:
                from .compose_utils import ComposeNavigationContractError
                if isinstance(e, ComposeNavigationContractError):
                    app_config.compose_navigation_contract_files = files
                log(f"⚠️ 代码缓存不完整，忽略并重新生成: {e}", logging.WARNING)
                files = None
        if files is None:
            files = generate_code(app_config, screens, features, navigation, scheduler)
            code_cache_path = Path("result") / app_config.appid / "temp_code.json"
            write_cache(code_cache_path, fingerprint, files)
    else:
        files = generate_code(app_config, screens, features, navigation, scheduler)
        code_cache_path = Path("result") / app_config.appid / "temp_code.json"
        write_cache(code_cache_path, fingerprint, files)

    from .native_kyc_catalog import is_native_kyc_file
    from .native_business_ports import is_native_business_file
    from .flutter_business_ports import is_business_port_file
    owned_files = []
    authored_files = []
    for file in files:
        path, source = file['path'], file['content']
        owned = is_native_kyc_file(path, source) or is_business_port_file(path, source) or is_native_business_file(path, source)
        target = owned_files if owned else authored_files
        target.append(file)
    files = fix_error_codes(app_config, authored_files)
    files = apply_vertical_scroll_requirements(app_config, files)
    files = apply_splash_layout_requirements(app_config, files, screens)
    files, string_resource_report = externalize_user_facing_strings(app_config, files)
    from .builder2_utils import builder2_safe_source_files
    files = [*builder2_safe_source_files(files), *owned_files]
    if string_resource_report.get("resourceCount", 0) > 0:
        log(
            f"🌐 已抽取 {string_resource_report['resourceCount']} 条 UI 文案到资源文件: "
            f"{', '.join(string_resource_report.get('generatedFiles', []))}"
        )

    log("📁 写入项目...")
    create_project_structure(app_config)
    if app_config.platform == 'compose' and verified_snapshot is None:
        from .interaction_inputs import (
            render_compose_home_back, render_compose_otp_registration_scene,
            render_compose_persisted_login,
        )
        generated = [
            render_compose_otp_registration_scene(app_config.namespace, navigation),
            render_compose_home_back(app_config.namespace, navigation),
            render_compose_persisted_login(app_config.namespace),
        ]
        files = [*files, *(item for item in generated if item)]
    write_files(app_config, files)
    create_extra_components(app_config, navigation, files)
    if verified_snapshot is not None:
        restore_builder2_verified_code(app_config, verified_snapshot)
    from .builder2_utils import enforce_builder2_gradle_identity, ensure_android_refresh_dependency
    from .agp9_kotlin import normalize_agp9_project
    normalize_agp9_project(app_config)
    enforce_builder2_gradle_identity(app_config)
    ensure_android_refresh_dependency(app_config, navigation)
    enforce_project_baseline(app_config)
    if (app_config.platform == "compose" and app_config.architecture == "MVVM"
            and not app_config.builder2_openhands_mode):
        normalize_compose_screen_viewmodels(app_config.project_dir)
    normalize_route_constants(app_config.project_dir)
    from .common_utils import strip_legacy_app_local_config
    strip_legacy_app_local_config(app_config.project_dir)
    if app_config.platform == 'android':
        from .android_ui_rules import normalize_android_design_styles
        normalize_android_design_styles(app_config.project_dir)
        if android_source_language(app_config) == 'kotlin' and not navigation.get('mainContainer'):
            from .android_main_tabs import materialize_android_main_tabs
            materialize_android_main_tabs(app_config.project_dir, app_config.namespace, navigation)
    screens_manifest = write_screens_manifest(app_config, screens, features, navigation)
    if app_config.platform == 'flutter':
        from .flutter_local_catalogs import verify_flutter_kyc_sources
        from .flutter_business_ports import verify_business_files
        verify_flutter_kyc_sources(app_config.project_dir, screens_manifest)
        verify_business_files(app_config.project_dir, screens_manifest)
    elif app_config.platform in ('compose', 'android'):
        from .native_kyc_catalog import verify_native_kyc_sources
        verify_native_kyc_sources(app_config.project_dir, screens_manifest)
    from .android_text_resources import externalize_project_xml
    externalize_project_xml(app_config)
    validate_no_hardcoded_ui_strings(app_config)
    copy_html_assets(app_config)
    from .common_utils import ensure_project_internet_permission
    from .platform_permissions import ensure_android_platform_permissions
    ensure_project_internet_permission(app_config.project_dir, app_config.platform)
    ensure_android_platform_permissions(app_config.project_dir, app_config.platform, navigation)
    from .android_manifest_rules import ensure_optional_hardware_features
    ensure_optional_hardware_features(app_config.project_dir, app_config.platform)

    from .android_app_identity import ensure_android_app_name
    ensure_android_app_name(app_config)
    build_status = "not_requested"
    if app_config.try_build:
        log("🔧 编译修复...")
        success = auto_fix(app_config, scheduler, build_options=build_options)
        build_status = "passed" if success else "failed"
        if not success:
            log("⚠️ 项目未完全修复，可能无法编译")

    # All source/dependency repairs are now on disk; never replay the skeleton/cache.
    xml_changes = externalize_project_xml(app_config)
    validate_no_hardcoded_ui_strings(app_config)
    from .kyc_exit_navigation import validate_written_kyc_exit
    validate_written_kyc_exit(app_config, navigation)
    permissions_changed = ensure_android_platform_permissions(app_config.project_dir, app_config.platform, navigation)
    features_changed = ensure_optional_hardware_features(app_config.project_dir, app_config.platform)
    if (permissions_changed or features_changed or xml_changes["changedFiles"]) and build_status == "passed":
        log("Framework resources or manifest restored after repair; verifying the final project.")
        build_status = "passed" if try_build_project(app_config.project_dir, app_config.platform)[0] else "failed"
    enforce_builder2_gradle_identity(app_config, validate_only=True)
    ensure_android_app_name(app_config, validate_only=True)
    enforce_project_baseline(app_config, validate_only=True)
    if app_config.platform == 'android':
        from .android_ui_rules import validate_written_android_themes
        validate_written_android_themes(app_config.project_dir)
        from .android_runtime_wiring import validate_written_android_runtime
        validate_written_android_runtime(app_config.project_dir)
        from .fragment_lifecycle import validate_written_fragment_lifecycle
        validate_written_fragment_lifecycle(app_config)
    if navigation.get('mainContainer'):
        from .main_container import validate_main_container_sources
        source_root = app_config.project_dir / ('lib' if app_config.platform == 'flutter' else 'app/src/main')
        written = [{'path': path.relative_to(app_config.project_dir).as_posix(),
                    'content': path.read_text(encoding='utf-8')}
                   for path in source_root.rglob('*') if path.is_file()
                   and path.suffix in {'.kt', '.java', '.dart', '.xml'}]
        validate_main_container_sources(written, navigation, app_config.platform)
    if app_config.platform == 'android' and navigation.get('prototypePageIndex'):
        from .android_manifest_rules import ensure_debug_index_manifest
        ensure_debug_index_manifest(app_config.project_dir, app_config.namespace)
    if app_config.platform == 'compose' and 'pages' in navigation:
        from .builder2_utils import validate_written_builder2_compose_navigation
        validate_written_builder2_compose_navigation(app_config, navigation)
    elif navigation.get('prototypePageIndex'):
        from .native_navigation import validate_written_native_navigation
        validate_written_native_navigation(app_config, navigation)
    if app_config.platform == 'flutter':
        verify_flutter_kyc_sources(app_config.project_dir, screens_manifest)
        verify_business_files(app_config.project_dir, screens_manifest)
    elif app_config.platform in ('compose', 'android'):
        from .native_kyc_catalog import verify_native_kyc_sources
        verify_native_kyc_sources(app_config.project_dir, screens_manifest)
    if app_config.platform == 'android':
        from .native_business_ports import KEY, native_business_manifest
        if KEY in screens_manifest and screens_manifest[KEY] != native_business_manifest(
            app_config.project_dir, app_config.namespace, screens_manifest['language'], navigation,
        ):
            raise ValueError('Android business contract changed during compilation repair')
    from .android_manifest_rules import validate_project_activity_declarations
    validate_project_activity_declarations(app_config.project_dir, app_config.platform, app_config.namespace)
    wiring = written_prototype_wiring(app_config.project_dir, app_config.platform, navigation)
    write_file(json.dumps(wiring, ensure_ascii=False, indent=2),
               app_config.app_output_dir / PROTOTYPE_WIRING_MANIFEST)
    finalize_app_artifact(app_root, build_status=build_status, publication_id=publication_id)
    if build_status == 'passed':
        save_builder2_verified_code(app_config, fingerprint)
    log("✅ 生成完成，编译通过" if build_status == "passed" else
        "⚠️ 生成完成，编译失败" if build_status == "failed" else "生成完成，未请求编译")
    log(f"✅ 统计: {app_config.llm_provider.get_usage()}")

    from .builder2_utils import package_builder2_source_artifact
    upload_zip, package_report = package_builder2_source_artifact(app_config.app_output_dir)
    log(f"📦 源码 ZIP: {package_report['fileCount']} 个文件，"
        f"{package_report['zipBytes'] / (1024 * 1024):.2f} MB，已排除构建产物与缓存")
    success, error, download_url = upload_file_to_gitlab(
        project_id="1449",
        file=upload_zip,
        repo_file_path=f"{app_config.appid}/{app_config.appid}_{app_config.app_version}_v{app_config.version}.zip"
    )
    if success:
        log("✅ 上传完成！下载地址: %s" % download_url)
    else:
        log("⚠️ 上传失败！")


def check_input_files(design_dir: Path, appid: str, packagename: str, platform: str,
                      refresh_html_manifest: bool = False) -> Optional[str]:
    if not design_dir.is_dir():
        return f"{design_dir} 不存在或不是合法的文件夹"
    if not is_valid_java_package_name(packagename):
        return f"{packagename} 不是合法的包名"
    from .interaction_inputs import load_interaction_design
    try:
        design = load_interaction_design(design_dir, appid=appid)
        for source in set(design['paths'].values()) | set(design['statePaths'].values()):
            read_html_resources(source, design_dir)
    except (ValueError, OSError, TypeError, KeyError) as error:
        return str(error)
    return None


class InteractionDeliveryBlocked(ValueError):
    """The delivery assessment found blockers and its report has been written."""


def check_interaction_delivery(design_dir: Path, appid: str) -> None:
    from .assess_interaction_delivery import assess_and_write_report
    from .interaction_inputs import DOCUMENT_FILE

    report = Path("result") / appid / "interaction_delivery_assessment.md"
    report.parent.mkdir(parents=True, exist_ok=True)
    can_generate, summary = assess_and_write_report(Path(design_dir) / DOCUMENT_FILE, report)
    level = logging.ERROR if not can_generate else logging.INFO
    log(f"stage=interaction_delivery appid={appid} source={design_dir} report={report} {summary}", level)
    if not can_generate:
        error = InteractionDeliveryBlocked(f"交互交付评估不通过，详见 {report}")
        error._task_error_logged = True
        raise error


@log_exceptions('HTML builder API')
def create(
        design_path: str,
        platform: str,
        appid: str,
        app_version: str,
        appname: str,
        packagename: str,
        architecture: str = "MVVM",
        try_build: bool = True,
        use_cache: bool = False,
        version: str = "1",
        llm: LLM = LLM.openai,
        namespace: Optional[str] = None,
        build_options: Optional[dict] = None,
        repair_agent_backend: str = "openhands",
        viewport_width: Optional[int] = None,
        viewport_height: Optional[int] = None,
        refresh_html_manifest: bool = False,
        manifest_only: bool = False,
        codegen_mode: str = "auto",
        codegen_batch_size: int = 2,
        llm_timeout_seconds: int = 600,
        execution_mode: str = "parallel",
        llm_workers: int = 3,
        llm_qps: float = 0.5,
        llm_max_attempts: int = 8
):
    """从 interaction_document.json 和其 HTML/CSS 生成原生 UI 和导航。"""
    design_path = unquote(design_path or "")
    platform = unquote(platform or "")
    appid = unquote(appid or "")
    appname = unquote(appname or "")
    packagename = unquote(packagename or "")
    namespace = unquote(namespace or "") or packagename
    if not is_valid_java_package_name(namespace):
        raise ValueError(f"{namespace} 不是合法的 namespace")
    architecture = require_mvvm(unquote(architecture or "MVVM"))
    baseline = technical_baseline(platform)

    design_path = Path(design_path).resolve()
    viewport_width = positive_int(viewport_width) if viewport_width is not None else None
    viewport_height = positive_int(viewport_height) if viewport_height is not None else None
    check_interaction_delivery(design_path, appid)
    check_result = check_input_files(design_path, appid, packagename, platform, refresh_html_manifest)
    if check_result:
        log(check_result, logging.ERROR)
        exit(-1)

    if manifest_only:
        from .interaction_inputs import load_interaction_design, public_inventory, navigation_from_document
        design = load_interaction_design(design_path, appid=appid)
        return dict(public_inventory(design), technicalBaseline=baseline, localConfig=design['localConfig'],
                    kycFormData=design['kycFormData'], navigation=navigation_from_document(design))

    llm = normalize_llm(llm)

    if llm == LLM.openai:
        from .litellm_provider import LiteLLMProvider
        llm_provider = LiteLLMProvider()
    elif llm == LLM.gemini:
        from .gemini_provider import GeminiProvider
        llm_provider = GeminiProvider()
    elif llm == LLM.claudecode:
        from .claude_code_provider import ClaudeCodeProvider
        llm_provider = ClaudeCodeProvider()
    else:
        raise ValueError("Unsupported LLM provider")

    app_config = AppConfig(
        appid=appid,
        app_version=app_version,
        appname=appname,
        packagename=packagename,
        namespace=namespace,
        platform=platform,
        architecture=architecture,
        design_dir=design_path,
        output=Path("outputs"),
        try_build=try_build,
        use_cache=use_cache,
        version=version,
        llm_provider=llm_provider,
        description_override=builder2_app_description(design_path, appid),
        platform_description_override=builder2_platform_description(design_path, platform)
    )
    app_config.viewport_width = viewport_width
    app_config.viewport_height = viewport_height
    if codegen_mode not in {'auto', 'single', 'batched'}:
        raise ValueError('codegen_mode must be auto, single or batched')
    app_config.codegen_mode = codegen_mode
    app_config.codegen_batch_size = positive_int(codegen_batch_size)
    app_config.llm_timeout_seconds = positive_int(llm_timeout_seconds)
    app_config.refresh_html_manifest = refresh_html_manifest
    if execution_mode not in {'parallel', 'serial'}:
        raise ValueError('execution_mode must be parallel or serial')
    app_config.execution_mode = execution_mode
    app_config.llm_workers = positive_int(llm_workers)
    app_config.llm_qps = positive_float(llm_qps)
    app_config.llm_max_attempts = positive_int(llm_max_attempts)
    if manifest_only:
        scheduler = create_request_scheduler(app_config)
        try:
            return prepare_html_manifest(app_config, scheduler)
        finally:
            if hasattr(scheduler, 'close'):
                scheduler.close()
    if repair_agent_backend not in {"none", "openhands", "cli"}:
        raise ValueError("repair_agent_backend must be none, openhands or cli")
    options = dict(build_options or {})
    options.setdefault("repair_agent_backend", repair_agent_backend)
    _build_after_delivery_check(app_config, options)


def parse_bool_arg(value: Any) -> bool:
    if isinstance(value, bool):
        return value
    text = str(value).strip().lower()
    if text in {"1", "true", "t", "yes", "y", "on"}:
        return True
    if text in {"0", "false", "f", "no", "n", "off"}:
        return False
    raise argparse.ArgumentTypeError(f"invalid boolean value: {value}")


def main() -> None:
    parser = argparse.ArgumentParser(description="从交互文档及 HTML/CSS 生成原生 app UI 和导航")
    parser.add_argument("design_path", help="包含 interaction_document.json 的设计根目录；HTML/CSS 路径由文档指定")
    parser.add_argument("--platform", required=True, choices=["compose", "android", "flutter"])
    parser.add_argument("--appid", required=True)
    parser.add_argument("--appname", required=True)
    parser.add_argument("--packagename", required=True, help="应用 applicationId")
    parser.add_argument("--namespace", default=None, help="代码组织包名；为空时使用 --packagename")
    parser.add_argument("--architecture", default="MVVM", type=normalize_architecture,
                        choices=sorted(SUPPORTED_ARCHITECTURES),
                        help="兼容旧任务参数；技术基线固定为 MVVM，无需指定")
    parser.add_argument("--try-build", default=True, type=parse_bool_arg, nargs="?", const=True,
                        help="生成后检查编译并修复，默认启用 OpenHands")
    parser.add_argument("--repair-agent-backend", choices=["openhands", "cli", "none"], default="openhands")
    parser.add_argument("--repair-agent-command", default=None)
    parser.add_argument("--repair-skill-dir", default=None)
    parser.add_argument("--repair-agent-python", default=None)
    parser.add_argument("--repair-agent-max-iterations", type=int, default=20)
    parser.add_argument("--max-fix-rounds", type=int, default=2)
    parser.add_argument("--max-agent-rounds", type=int, default=None,
                        help="AI修复轮数上限；默认不限制轮数，受修复总时间预算约束")
    parser.add_argument("--build-timeout-seconds", type=int, default=600)
    parser.add_argument("--repair-agent-timeout-seconds", type=int, default=300)
    parser.add_argument("--repair-time-budget-seconds", type=int, default=1200)
    parser.add_argument("--build-command", default=None)
    parser.add_argument("--use-cache", default=True, type=parse_bool_arg)
    parser.add_argument("--version", default="1")
    parser.add_argument("--llm", default=LLM.openai.value, choices=[item.value for item in LLM])
    parser.add_argument("--viewport-width", default=None, type=positive_int, help="覆盖文档参考宽度，CSS 逻辑像素")
    parser.add_argument("--viewport-height", default=None, type=positive_int, help="覆盖文档参考高度，CSS 逻辑像素")
    parser.add_argument("--refresh-html-manifest", action="store_true", help=argparse.SUPPRESS)
    parser.add_argument("--manifest-only", action="store_true", help="校验交互输入并返回页面/组件清单，不调用模型或生成工程")
    parser.add_argument("--codegen-mode", choices=["auto", "single", "batched"], default="auto", help="大输入自动分批；single 为整包生成，batched 强制分批")
    parser.add_argument("--codegen-batch-size", type=positive_int, default=2, help="每批最多逻辑页面数；一个页面的所有状态保持在同一批")
    parser.add_argument("--llm-timeout-seconds", type=positive_int, default=600, help="每次代码生成请求的等待期限，包含排队和传输重试")
    parser.add_argument("--execution-mode", choices=["parallel", "serial"], default="parallel", help="请求执行方式：默认并行；serial 保留原串行流程")
    parser.add_argument("--llm-workers", type=positive_int, default=3, help="并行请求/代码批次的最大并发数；串行模式忽略")
    parser.add_argument("--llm-qps", type=positive_float, default=0.5, help="请求启动频率；并行模式对所有首次请求及重试统一限速")
    parser.add_argument("--llm-max-attempts", type=positive_int, default=8, help="每个请求最多尝试次数，包含首次请求")
    args = parser.parse_args()

    result = create(
        design_path=args.design_path,
        platform=args.platform,
        appid=args.appid,
        app_version="1.0.0",
        appname=args.appname,
        packagename=args.packagename,
        namespace=args.namespace,
        architecture=args.architecture,
        try_build=args.try_build,
        use_cache=args.use_cache,
        version=args.version,
        llm=LLM(args.llm),
        repair_agent_backend=args.repair_agent_backend,
        viewport_width=args.viewport_width,
        viewport_height=args.viewport_height,
        refresh_html_manifest=args.refresh_html_manifest,
        manifest_only=args.manifest_only,
        codegen_mode=args.codegen_mode,
        codegen_batch_size=args.codegen_batch_size,
        llm_timeout_seconds=args.llm_timeout_seconds,
        execution_mode=args.execution_mode,
        llm_workers=args.llm_workers,
        llm_qps=args.llm_qps,
        llm_max_attempts=args.llm_max_attempts,
        build_options={name: getattr(args, name) for name in (
            "repair_agent_command", "repair_skill_dir",
            "repair_agent_python", "repair_agent_max_iterations", "max_fix_rounds", "max_agent_rounds",
            "build_timeout_seconds", "repair_agent_timeout_seconds", "repair_time_budget_seconds", "build_command")},
    )
    if args.manifest_only:
        print(json.dumps(result, ensure_ascii=False, indent=2))


HTML_PIPELINE_VERSION = "interaction-html-codegen-v5-embedded-bitmaps"

def positive_float(value: Any) -> float:
    number = float(value)
    if not math.isfinite(number) or number <= 0:
        raise argparse.ArgumentTypeError("value must be a positive finite number")
    return number


def positive_int(value: Any) -> int:
    number = int(value)
    if number <= 0:
        raise argparse.ArgumentTypeError("viewport must be a positive integer")
    return number


def page_description_path(design_dir: Path, page_dir: Path, html_path: Path) -> Optional[Path]:
    """保持同名 .txt 规则；兼容原来的平铺文件和现有 prompt 子目录。"""
    for path in (
        Path(design_dir) / (page_dir.name + ".txt"),
        Path(design_dir) / "prompt" / (page_dir.name + ".txt"),
        page_dir / (page_dir.name + ".txt"),
        html_path.with_suffix(".txt"),
    ):
        if path.is_file():
            return path
    return None

def merge_page_binding_hints(common: str, state: str) -> str:
    """继承公共事件；状态文件同名事件整块覆盖，其他事件保留。"""
    headers = []
    events = {}
    for text in (common, state):
        match = re.search(r"(?m)^\s*-\s*事件\s*[:：]", text or "")
        header = (text[:match.start()] if match else text).strip()
        if header and header not in headers:
            headers.append(header)
        for block in split_binding_hint_blocks(text):
            event = binding_hint_field(block, "事件")
            if event:
                events[event] = block
    return "\n\n".join(headers + list(events.values()))


class _HtmlLocalReferences(HTMLParser):
    def __init__(self):
        super().__init__()
        self.references = []

    def handle_starttag(self, tag, attrs):
        attrs = dict(attrs)
        if tag == "link" and "stylesheet" in attrs.get("rel", "").lower():
            self.references.append(attrs.get("href", ""))
        if tag in {"script", "img", "source", "image", "use"}:
            self.references.append(attrs.get("src") or attrs.get("href") or attrs.get("xlink:href") or "")
        if tag in {'img', 'source'} and attrs.get('srcset'):
            # Read URL tokens before descriptors. Commas inside a data URL are not local filenames.
            remaining = attrs['srcset']
            while remaining.strip(' ,\t\r\n'):
                remaining = remaining.lstrip(' ,\t\r\n')
                match = re.match(r'(\S+)(.*)', remaining, re.S)
                url, remaining = match.groups()
                if url.lower().startswith('data:'):
                    self.references.append(url.rstrip(','))
                else:
                    self.references.extend(value for value in url.rstrip(',').split(',') if value)
                if not url.endswith(','):
                    remaining = remaining.partition(',')[2]

def read_html_resources(html_path: Path, design_dir: Path) -> List[Dict[str, Any]]:
    """读取本地 CSS、JS、SVG 与资源清单；不执行 JS，不请求远程 URL。"""
    from .native_assets import bitmap_resource_metadata, embedded_bitmap_resource

    root = Path(design_dir).resolve()
    pending = [html_path.resolve()]
    seen = {html_path.resolve()}
    seen_embedded = set()
    resources = []
    while pending:
        source = pending.pop(0)
        text = source.read_text(encoding="utf-8")
        references = []
        if source.suffix.lower() in {".html", ".htm"}:
            parser = _HtmlLocalReferences()
            parser.feed(text)
            references.extend(parser.references)
        references.extend(re.findall(r"url\(\s*['\"]?([^'\"\s)]+)", text))
        references.extend(re.findall(r"@import\s+['\"]([^'\"]+)['\"]", text))
        for reference in references:
            if reference.lower().startswith('data:'):
                if reference not in seen_embedded:
                    seen_embedded.add(reference)
                    embedded = embedded_bitmap_resource(reference, source)
                    if embedded:
                        resources.append(embedded)
                continue
            url = urlsplit(reference)
            if url.scheme or url.netloc or not url.path:
                continue
            target = (source.parent / unquote(url.path)).resolve()
            if not target.is_relative_to(root):
                raise ValueError(f"HTML 本地资源超出设计目录: {reference}")
            if target in seen:
                continue
            seen.add(target)
            if not target.is_file():
                if (root / 'interaction_document.json').is_file():
                    raise ValueError(f"HTML 引用的本地资源不存在: {target}")
                log(f"⚠️ HTML 引用的本地资源不存在: {target}", logging.WARNING)
                continue
            name = target.relative_to(root).as_posix()
            item = {"path": str(target), "name": name, "digest": file_digest(target)}
            if target.suffix.lower() in {".css", ".js", ".svg"}:
                item["content"] = target.read_text(encoding="utf-8")
                pending.append(target)
            else:
                item["asset"] = True
                item["assetKey"] = "assets/design/" + name
                item["androidAssetKey"] = "design/" + name
                bitmap = bitmap_resource_metadata(target, name)
                if bitmap:
                    item.update(bitmap)
                    item.pop('androidAssetKey', None)
            resources.append(item)
    return resources

def builder2_app_description(root, appid):
    from .interaction_inputs import app_description, load_interaction_design
    return app_description(load_interaction_design(root, appid=appid))


def builder2_platform_description(root, platform):
    """Compatibility helper: only package-owned requirements are used."""
    return platform_requirements(platform)


def prepare_html_manifest(app_config, scheduler):
    from .interaction_inputs import public_inventory, design_groups

    design = _interaction_design(app_config, refresh=True)
    app_config.html_design_manifest = design['manifest']
    app_config.html_input_groups, app_config.html_component_inputs = design_groups(
        design, getattr(app_config, 'viewport_width', None), getattr(app_config, 'viewport_height', None))
    data = public_inventory(design)
    stats = data['statistics']
    log(f"🧾 interaction_document.json: {stats['pageCount']} 个页面，"
        f"{stats['componentCount']} 个组件，{stats['stateCount']} 个状态")
    return data


def write_interaction_diagnostics(app_config, fingerprint):
    from .interaction_inputs import public_inventory, navigation_from_document

    design = _interaction_design(app_config)
    inventory = public_inventory(design)
    inventory.update(sourceDesignRoot=str(design['root']), inputFingerprint=fingerprint)
    write_file(json.dumps(inventory, ensure_ascii=False, indent=2),
               app_config.app_output_dir / 'interaction_input_inventory.json')
    write_file(json.dumps(navigation_from_document(design), ensure_ascii=False, indent=2),
               app_config.app_output_dir / 'interaction_navigation.json')

def _design_aliases(manifest, root):
    from .builder2_utils import html_evidence
    choices = defaultdict(set)
    for item in manifest['items']:
        for state in item['states']:
            relative = state['relativeHtmlPath']
            source = Path(root)/relative
            aliases = [relative, source.parent.relative_to(root).as_posix(), source.parent.name]
            aliases += html_evidence(source)['screenIds']
            for alias in aliases:
                choices[alias].add((item['id'], state['name']))
    return {alias: next(iter(values)) for alias, values in choices.items() if len(values)==1}


def page_source_aliases(states):
    choices = defaultdict(set)
    for item in states:
        for alias in (item['relativeHtmlPath'], item['sourceDirectory']):
            choices[alias].add(item['state'])
    return {alias: next(iter(values)) for alias, values in choices.items() if len(values)==1}


def _read_manifest_design(root, design, state, aliases, viewport_width, viewport_height):
    from .builder2_utils import relative_file, html_evidence
    source = relative_file(root, state['relativeHtmlPath'], {'.html', '.htm'})
    txt = relative_file(root, state['descriptionPath'], {'.txt'}) if state.get('descriptionPath') else page_description_path(root, source.parent, source)
    if txt is None:
        # HTML metadata may retain the matching old description filename after a folder rename.
        for html_id in html_evidence(source)['screenIds']:
            if re.fullmatch(r'[A-Za-z0-9_-]+', html_id):
                candidate = Path(root)/'prompt'/(html_id+'.txt')
                if candidate.is_file():
                    txt = candidate
                    break
    state_raw = txt.read_text(encoding='utf-8') if txt else ''
    common = relative_file(root, design['commonDescriptionPath'], {'.txt'}) if design.get('commonDescriptionPath') else Path(root)/'prompt'/(design['id']+'.txt')
    common = common if common.is_file() and common != txt else None
    common_raw = common.read_text(encoding='utf-8') if common else ''
    common_desc, common_hints = split_page_description(common_raw)
    state_desc, state_hints = split_page_description(state_raw)
    section = state.get('prdContext', design.get('prdContext', ''))
    semantic = str(state.get('description') or '')
    state_desc = '\n\n'.join(part for part in (semantic, state_desc) if part)
    desc = ('页面公共描述：\n'+common_desc+'\n\n当前状态差异（仅显式差异覆盖公共描述）：\n'+state_desc).strip() if common_desc else state_desc
    hints = merge_page_binding_hints(normalize_html_binding_hints(common_hints, aliases),
                                    normalize_html_binding_hints(state_hints, aliases))
    return {'html':source, 'sourceHtml':source, 'htmlContent':source.read_text(encoding='utf-8'),
            'relativeHtmlPath':state['relativeHtmlPath'], 'resources':read_html_resources(source, root),
            'sourceDirectory':source.parent.name, 'descriptionPath':txt,
            'screenSize':{'width':viewport_width,'height':viewport_height},
            'commonDescriptionPath':common, 'commonDescription':common_desc,
            'stateDescription':state_desc, 'state':state['name'], 'desc':desc, 'bindingHints':hints,
            'rawDesc':desc, 'designItemId':design['id'], 'stateMetadata':state, 'prdContext':section}


def manifest_component_inputs(root, manifest, aliases, viewport_width=390, viewport_height=844):
    result=[]
    for item in manifest['items']:
        if item['type']=='component':
            result.append({'definition':item, 'inputs':[_read_manifest_design(root,item,state,aliases,viewport_width,viewport_height) for state in item['states']]})
    return result


def component_reference(component, owners):
    definition=component['definition']
    return {'id':definition['id'], 'name':definition.get('name',definition['id']),
            'type':'component', 'common':definition.get('common',False), 'owners':owners,
            'globalTrigger':definition.get('globalTrigger'),
            'pendingConfirmation':definition.get('pendingConfirmation',[]),
            'states':[{'name':s['state'],'html':str(s['sourceHtml'].resolve()), 'htmlContent':s.get('htmlContent'),
                       'layoutMetadata': s.get('layoutMetadata', {}),
                       'relativeHtmlPath':s['relativeHtmlPath'], 'description':s['desc'], 'prdContext':s.get('prdContext',''),
                       'screenSize':s['screenSize']} for s in component['inputs']]}


def group_html_with_desc(design_dir: Path, viewport_width=None, viewport_height=None):
    if (Path(design_dir) / 'interaction_document.json').is_file():
        from .interaction_inputs import load_interaction_design, design_groups
        return design_groups(load_interaction_design(design_dir), viewport_width, viewport_height)[0]
    viewport_width, viewport_height = viewport_width or 390, viewport_height or 844
    from .builder2_utils import load_manifest
    root=Path(design_dir)
    manifest=load_manifest(root)
    aliases=_design_aliases(manifest, root)
    component_inputs=manifest_component_inputs(root,manifest,aliases,viewport_width,viewport_height)
    groups={}
    for page in manifest['items']:
        if page['type']!='page':
            continue
        states=[_read_manifest_design(root,page,state,aliases,viewport_width,viewport_height) for state in page['states']]
        library=[]
        for component in component_inputs:
            definition=component['definition']
            owners=[owner for owner in definition.get('owners',[]) if owner['pageId']==page['id']]
            if not owners and not definition.get('common'):
                continue
            reference=component_reference(component,owners)
            library.append(reference)
            for state in states:
                applicable=[owner for owner in owners if state['state'] in owner['pageStates']]
                if not applicable and not definition.get('common'):
                    continue
                state.setdefault('ownedComponents',[]).append(reference['id'])
                # Components belong to the owner page's event namespace; preserve their identity.
                merged=[]
                for input_state in component['inputs']:
                    # Source aliases were normalized once when reading the design.
                    # Qualify only event IDs; navigation targets retain page IDs.
                    hints=input_state['bindingHints']
                    for block in split_binding_hint_blocks(hints):
                        event=binding_hint_field(block,'事件')
                        if event and not event.startswith(page['id']+'.'):
                            scoped=page['id']+'.'+(event if event.startswith(definition['id']+'.') else definition['id']+'.'+event)
                            block=re.sub(r'(?m)^(\s*(?:-\s*)?事件[：:]\s*)'+re.escape(event)+r'\s*$',
                                         lambda m:m[1]+scoped,block)
                        merged.append(block)
                state['bindingHints']=merge_page_binding_hints(state['bindingHints'],'\n\n'.join(merged))
        for state in states:
            state['componentLibrary']=library
        groups[page['id']]=states
    return groups


def _interaction_design(app_config, refresh=False):
    from .interaction_inputs import load_interaction_design
    cached = getattr(app_config, 'interaction_design', None)
    if cached is None or refresh:
        cached = load_interaction_design(app_config.design_dir, appid=app_config.appid)
        app_config.interaction_design = cached
    return cached


def _config_html_groups(app_config):
    cached=getattr(app_config,'html_input_groups',None)
    if cached is None:
        if (Path(app_config.design_dir) / 'interaction_document.json').is_file():
            from .interaction_inputs import design_groups
            cached, app_config.html_component_inputs = design_groups(
                _interaction_design(app_config), getattr(app_config, 'viewport_width', None),
                getattr(app_config, 'viewport_height', None))
            app_config.html_input_groups = cached
            return cached
        cached=group_html_with_desc(app_config.design_dir,getattr(app_config,'viewport_width',390),getattr(app_config,'viewport_height',844))
        if getattr(app_config,'html_design_manifest',None) is not None:app_config.html_input_groups=cached
    return cached


def _config_html_components(app_config):
    from .builder2_utils import load_manifest
    cached=getattr(app_config,'html_component_inputs',None)
    if cached is None:
        if (Path(app_config.design_dir) / 'interaction_document.json').is_file():
            _config_html_groups(app_config)
            cached = app_config.html_component_inputs
        else:
            manifest=load_manifest(app_config.design_dir)
            cached=manifest_component_inputs(app_config.design_dir,manifest,_design_aliases(manifest,app_config.design_dir),
                                            getattr(app_config,'viewport_width',390),getattr(app_config,'viewport_height',844))
        if getattr(app_config,'html_design_manifest',None) is not None:app_config.html_component_inputs=cached
    scope = getattr(app_config, 'codegen_screen_scope', None)
    if scope is not None:
        return [c for c in cached if not c['definition'].get('common') and
                any(o.get('pageId') in scope for o in c['definition'].get('owners', []))]
    return cached


def normalize_html_binding_hints(hints: str, aliases: Dict[str, Tuple[str, str]]) -> str:
    """保留业务事件与参数语义，将设计目录目标映射到逻辑页面及状态。"""
    for source in sorted(aliases, key=len, reverse=True):
        page, state = aliases[source]
        target = re.compile(r"(?m)^(\s*(?:目标页面|跳转目标|导航目标)\s*[:：]\s*)" + re.escape(source) + r"\s*$")
        hints = target.sub(lambda m: m.group(1) + page + ("\n  目标状态：" + state if state != "default" else ""), hints)
        hints = re.sub(r"(?<![A-Za-z0-9_-])" + re.escape(source) + r"(?![A-Za-z0-9_-])", page, hints)
    return hints

def deduplicate_prompt_resources(payloads):
    """Share identical inputs and repeated parts of otherwise different states."""
    from collections import Counter
    from .prompt_visual_inputs import share_html_fragments
    from .native_assets import replace_inline_bitmap_urls

    def inline_resources(value):
        if isinstance(value, dict):
            if 'inlineData' in value:
                yield value
            for item in value.values():
                yield from inline_resources(item)
        elif isinstance(value, list):
            for item in value:
                yield from inline_resources(item)

    inline = list(inline_resources(payloads))
    if inline:
        def prepare(value):
            if isinstance(value, dict):
                return {key: prepare(item) for key, item in value.items() if key != 'inlineData'}
            if isinstance(value, list):
                return [prepare(item) for item in value]
            if isinstance(value, str) and 'data:image/' in value.lower():
                return replace_inline_bitmap_urls(value, inline)
            return value
        payloads = prepare(payloads)
    payloads = share_html_fragments(payloads)
    keys = {'localResources', 'layoutMetadata', 'html', 'htmlContent', 'content'}
    encoded = {}
    def collect(value):
        if isinstance(value, dict):
            for key, item in value.items():
                if key in keys and item:
                    text = json.dumps(item, ensure_ascii=False, sort_keys=True)
                    if len(text) >= 512:
                        encoded.setdefault(text, item)
                        yield text
                yield from collect(item)
        elif isinstance(value, list):
            for item in value:
                yield from collect(item)
    counts = Counter(text for payload in payloads for text in collect(payload))
    catalog = {}
    def rewrite(value):
        if isinstance(value, dict):
            result = {}
            for key, item in value.items():
                text = json.dumps(item, ensure_ascii=False, sort_keys=True) if key in keys and item else None
                if text in encoded and counts[text] > 1:
                    identity = 'input-' + hashlib.sha256(text.encode()).hexdigest()
                    catalog.setdefault(identity, encoded[text])
                    result[key + 'Ref'] = identity
                else:
                    result[key] = rewrite(item)
            return result
        if isinstance(value, list):
            return [rewrite(item) for item in value]
        return value
    result = [rewrite(payload) for payload in payloads]
    if not catalog:
        return result
    return [{'sharedVisualInputs': catalog,
             'referenceRule': 'Every htmlRef/htmlContentRef/localResourcesRef/layoutMetadataRef/contentRef resolves to the exact value in sharedVisualInputs. Apply it wherever referenced; no visual input was omitted.'}] + result


def html_source_blocks(states) -> str:
    common=states[0].get('commonDescription','') if states else ''
    blocks=['页面公共描述（适用于下列所有状态）：\n'+common+'\n状态描述仅覆盖显式差异。'] if common else []
    context='\n\n'.join(dict.fromkeys(item.get('prdContext','') for item in states))
    if context:blocks.append('PAGE PRD REQUIREMENTS:\n'+context)
    payloads = [{'relativeHtmlPath':item['relativeHtmlPath'],'sourceDirectory':item['sourceDirectory'],
        'state':item['state'],'referenceViewport':item['screenSize'],
        'description':item.get('stateDescription',item['desc']), 'stateMetadata':item.get('stateMetadata',{}),
        'html':item['htmlContent'],'localResources':item['resources'],
        'ownedComponents':item.get('ownedComponents',[]), 'layoutMetadata':item.get('layoutMetadata', {})} for item in states]
    # Shared/global components are not re-sent once per page state.
    for component in states[0].get('componentLibrary',[]) if states else []:
        payload=dict(component)
        if component['common']:
            payload.pop('states',None)
            payload['visualSource']='Common component HTML is supplied once in code generation.'
        else:
            payload['states']=[dict({k:v for k,v in state.items() if k!='htmlContent'},
                html=state.get('htmlContent') or Path(state['html']).read_text(encoding='utf-8')) for state in component['states']]
        payloads.append({'ownedComponentDefinition':payload})
    blocks += [json.dumps(payload,ensure_ascii=False) for payload in deduplicate_prompt_resources(payloads)]
    return '\n\n'.join(blocks)


def prd_global_rules(root, *, appid=None):
    from .interaction_inputs import load_interaction_design, INTERACTION_GENERATION_RULES

    document = load_interaction_design(root, appid=appid)['document']
    return INTERACTION_GENERATION_RULES + '\n' + json.dumps({key: document.get(key) for key in (
        'architecture', 'pendingProductConfirmation', 'candidateCopy')}, ensure_ascii=False)


def classification_generation_context(app_config):
    from .builder2_utils import load_manifest
    if (Path(app_config.design_dir) / 'interaction_document.json').is_file():
        from .interaction_inputs import public_inventory
        data = public_inventory(_interaction_design(app_config))
    else:
        data=load_manifest(app_config.design_dir)
    scope = getattr(app_config, 'codegen_screen_scope', None)
    if scope is not None:
        data = dict(data, items=[item for item in data['items'] if
            (item['type'] == 'page' and item['id'] in scope) or
            (item['type'] == 'component' and (item.get('common') or
             any(o.get('pageId') in scope for o in item.get('owners', []))))])
    return json.dumps({'items':[{k:v for k,v in item.items() if k not in ('states','evidence')} | {
        'states':[{k:v for k,v in state.items() if k not in ('evidence',)} for state in item['states']]}
        for item in data['items']], 'issues':data.get('issues',[]),
        'missingDesigns':data.get('missingDesigns',[]),
        'rules':'Generate listed pages and reusable components only; missingDesigns are diagnostics. Component owners are not routes; uncertain opening conditions remain host callbacks.'},ensure_ascii=False)


HTML_REFERENCE_RULES = """
HTML/CSS MOBILE REFERENCE RULES (CRITICAL):
- The supplied HTML DOM, CSS and inline SVG are the visual authority; page descriptions specify
  page-specific native layout, interaction and business constraints without duplicating CSS values.
- Generate native Compose, Android Views or Flutter widgets; never embed the whole page in WebView.
- Preserve CSS variables, cascade, flex/grid hierarchy, spacing, typography, borders, colors and fixed areas.
- Evaluate responsive CSS at the reference viewport in CSS logical pixels, NOT physical device pixels.
- The viewport is a reference only: adapt to different phone widths, safe areas and the keyboard.
- Do not override explicit CSS spacing/font sizes with generic 24-32dp margins or 36-48sp titles.
- Preserve scrolling and fixed bottom actions. Do not copy vh/svh or coordinates as fixed native heights.
- Keep fields and actions accessible on small screens and with the keyboard open; preserve each page's
  scroll scope and fixed areas rather than making every page scrollable. Hide scrollbar indicators
  where the HTML does, without disabling scrolling.
- Hidden/disabled/expanded states and aria-label are semantics; never render accessibility labels as extra visible text.
- Map accessibility names and control states to native semantics; decorative icons must not be announced twice.
- Preserve initially hidden, collapsed and empty regions; do not fabricate content for empty data slots.
- Let text wrap naturally within the native layout; do not force screenshot-style line breaks.
- Preserve data-element-id for controls and events. Inline SVG must be recreated as vector/native drawing.
- Inline/local JS is interaction reference only; do not execute it or introduce browser routing/runtime dependencies.
- External URLs/fonts are references only; no runtime network dependency or fabricated remote data.
- AI_BINDING_HINTS and generator instructions must not appear as visible UI copy or backend code.
- The normalized source inventory is the page/type/state/ownership authority. Never parse directory prefixes or hyphens.
- Components are reusable Dialog/Sheet/Picker views, not routes. Generate common components once.
- If the manifest records a page-vs-dialog presentation conflict, follow its page type and PRD navigation
  structure while preserving the reference content and styles; do not recreate it as a popup.
- Connect components only to their declared owners and real trigger elements. Inferred/needsConfirmation
  relations expose explicit host callbacks; never invent automatic opening or business navigation.
- Use logical page names in routes; directory aliases identify states of the same page, not extra routes.
- Referenced PNG/JPEG bitmaps, including embedded data URLs, are converted to WebP by the builder;
  existing WebP files are reused. The synthetic embedded/ URL in HTML identifies its localResources entry.
  localResources maps each original name/path to androidResource/androidXmlResource/assetKey.
  Compose must use Image(painter = painterResource(R.drawable.<mapped name>)); Android Views uses
  @drawable/<mapped name> or its R.drawable ID; Flutter uses Image.asset(assetKey).
  The builder writes Android bitmaps to drawable-nodpi and registers Flutter assets. Preserve CSS image
  sizing, cropping and alpha; never replace supplied images with blocks, emoji, network loads or base64 code.
  Do not generate binary resource contents; the script owns mapped bitmap files. PNG is lossless,
  JPEG quality is 85, no resizing. Only non-bitmap binaries use Android AssetManager/androidAssetKey.
"""

DATA_BUSINESS_RULES = """
DATA AND BUSINESS RULES (ALL NATIVE PLATFORMS):
- Apply these rules only to data and actions relevant to the current page; do not add unrelated fields or flows.
- User information, phone numbers, orders, amounts, dates, coupons, installed app version and contact details
  must come from actual runtime data or confirmed configuration. HTML demo values are preview data only,
  never default user data or submitted request parameters.
- Preserve documented local control availability and prototype transitions. A local draft or
  prototype continuation must not populate fields as if a real save, disbursement or payment occurred.
- During UI framework generation, expose clear event callbacks and relevant loading/error states.
  API addresses, validation thresholds and product policies come from confirmed app contracts;
  do not invent missing rules. Keep unresolved business decisions explicit.
- For forms, filters and page-owned components, preserve valid input and calling context on back/close.
  On failure, stop the affected busy state and retain valid data; use actual error information for messages.
  Explicit page-specific exit/reset rules still apply.
- These are implementation constraints, not visible UI text. Page descriptions and AI_BINDING_HINTS
  provide the concrete page-specific data, event, success and failure contracts.
"""

def code_generation_html_index(screens: list, app_config=None) -> str:
    blocks = []
    for screen in screens:
        if screen.get("prd_context"):
            blocks.append({"screen": screen["screen_name"], "prdRequirements": screen["prd_context"]})
        if screen.get("common_description"):
            blocks.append({"screen": screen["screen_name"],
                "commonPageDescription": screen["common_description"],
                "descriptionMergeRule": "Each state inherits the common description; only explicit state differences override it."})
        for ref in screen.get("design_references", []):
            source = Path(ref["html"])
            blocks.append({
                "screen": screen["screen_name"], "state": ref["state"],
                "sourceDirectory": ref["sourceDirectory"], "referenceViewport": ref["screenSize"],
                "html": ref.get('htmlContent') or source.read_text(encoding="utf-8"),
                "localResources": read_html_resources(source, Path(ref["designRoot"])),
                "pageDescription": ref.get("description", ""),
            })
    components={c['id']:c for screen in screens for c in screen.get('component_references',[])}
    if app_config is not None:
        components.update({c['definition']['id']:component_reference(c,c['definition'].get('owners',[])) for c in _config_html_components(app_config)})
    for component in components.values():
        if getattr(app_config, 'codegen_screen_scope', None) is not None and (component.get('common') or component['id'] in getattr(app_config, 'codegen_shared_component_ids', set())):
            continue  # Common implementation was emitted in the foundation phase.
        root=app_config.design_dir if app_config else next((ref['designRoot'] for screen in screens for ref in screen.get('design_references',[])),None)
        payload=dict(component)
        payload['states']=[dict({key: value for key, value in state.items() if key != 'htmlContent'},
            html=state.get('htmlContent') or Path(state['html']).read_text(encoding='utf-8'),
            localResources=read_html_resources(Path(state['html']),Path(root)) if root else []) for state in component['states']]
        blocks.append({'componentSource':payload})
    return "\n\n".join(json.dumps(block, ensure_ascii=False) for block in deduplicate_prompt_resources(blocks))

def html_assets(app_config: AppConfig):
    inputs=[i for states in _config_html_groups(app_config).values() for i in states] + [i for c in _config_html_components(app_config) for i in c["inputs"]]
    return {r["name"]: r for item in inputs for r in item["resources"] if r.get("asset")}


def copy_html_assets(app_config: AppConfig):
    from .native_assets import BITMAP_PIPELINE_VERSION, write_native_bitmap
    assets = html_assets(app_config)
    bitmap_report = []
    for resource in assets.values():
        relative = resource["assetKey"] if app_config.platform == "flutter" else (
            resource['androidResourcePath'] if resource.get('nativeBitmap') else
            "app/src/main/assets/" + resource["androidAssetKey"])
        destination = app_config.project_dir / relative
        destination.parent.mkdir(parents=True, exist_ok=True)
        if resource.get('nativeBitmap'):
            report = write_native_bitmap(resource, destination)
            report['output'] = relative
            if 'inlineData' in resource:
                report['designSource'] = Path(resource['path']).relative_to(app_config.design_dir.resolve()).as_posix()
            bitmap_report.append(report)
        else:
            shutil.copy2(resource["path"], destination)
    if bitmap_report:
        write_file(json.dumps({'pipelineVersion': BITMAP_PIPELINE_VERSION, 'resources': bitmap_report},
                              ensure_ascii=False, indent=2), app_config.app_output_dir / 'native_bitmap_resources.json')
    if assets and app_config.platform == "flutter":
        path = app_config.project_dir / "pubspec.yaml"
        text = path.read_text(encoding="utf-8")
        missing = [r["assetKey"] for r in assets.values() if r["assetKey"] not in text]
        if missing:
            lines = "".join("    - " + key + "\n" for key in sorted(missing))
            if re.search(r"(?m)^  assets:\s*$", text):
                text = re.sub(r"(?m)^  assets:[ \t]*\n", lambda m: m.group(0) + lines, text, count=1)
            elif re.search(r"(?m)^flutter:\s*$", text):
                text = re.sub(r"(?m)^flutter:[ \t]*\n", lambda m: m.group(0) + "  assets:\n" + lines, text, count=1)
            else:
                raise ValueError("pubspec.yaml 缺少 flutter 配置，无法登记 HTML 本地资源")
            path.write_text(text, encoding="utf-8")


def deduplicate_binding_hints(hints):
    blocks = {}
    for text in hints:
        for block in split_binding_hint_blocks(text):
            event = binding_hint_field(block, "事件")
            if event:
                blocks.setdefault(event, block)
    return "\n\n".join(blocks.values())


if __name__ == "__main__":
    try:
        main()
    except InteractionDeliveryBlocked:
        raise SystemExit(1) from None
