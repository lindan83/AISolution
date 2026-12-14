
# Support direct execution while keeping every project import package-local.
if __package__ in (None, ''):
    import sys as _package_sys
    from pathlib import Path as _PackagePath
    _package_sys.path.insert(0, str(_PackagePath(__file__).resolve().parent.parent))
    __package__ = 'app_framework_1'
    _package_sys.modules.setdefault(__package__ + '.' + _PackagePath(__file__).stem,
                                    _package_sys.modules[__name__])

import argparse
import ast
import hashlib
import html
import json
import logging
import posixpath
import re
import subprocess
import sys
import threading
import tempfile
import time
import xml.etree.ElementTree as ET
from collections import defaultdict
from enum import Enum
from pathlib import Path
from typing import Optional, Tuple, Dict, List, Any, Union
from urllib.parse import unquote

from .android_utils import create_android_extra_components, generate_android_code_prompt, fix_android_error_codes, create_android_project_skeleton, try_build_android, android_source_language
from .app_config import AppConfig
from .common_utils import is_valid_java_package_name, extract_json, safe_json, create_values, create_drawable, create_mipmap, create_xml, create_android_manifest, create_app_class, clear_folder, write_file
from .common_utils import normalize_route_constants
from .compose_utils import fix_compose_error_codes, generate_compose_code_prompt, write_android_files, ensure_compose_screen_scrollable
from .compose_utils import normalize_compose_screen_viewmodels, hoist_compose_semantics_resources
from .flutter_utils import fix_flutter_error_codes, create_flutter_extra_components, create_flutter_project_skeleton, try_build_flutter, generate_flutter_code_prompt, write_flutter_files, normalize_flutter_generated_annotations
from .git_utils import upload_file_to_gitlab
from .job_scheduler import ParallelRequestScheduler
from .llm_request import LLMRequest
from .log_utils import log, log_error, log_exceptions, redact_log_text
from .ui_codegen_contracts import validate_page_state_ownership

SCRIPT_VERSION = "v4"
APP_BUILDER_PIPELINE_VERSION = "merged-resources-repair-progress-v5"


class LLM(str, Enum):
    gemini = 'gemini'
    openai = 'openai'
    claudecode = 'claudecode'


SUPPORTED_ARCHITECTURES = {"MVP", "MVVM", "MVI"}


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
    original = code

    def repl(match: re.Match) -> str:
        key = collector.add(match.group("text"))
        return match.group(0) if not key else f'{match.group("prefix")}@string/{key}"'

    code = re.sub(
        r'(?P<prefix>\b(?:android:)?(?:text|hint|contentDescription|title)\s*=\s*")(?P<text>[^"@][^"]*)"',
        repl,
        code,
    )
    return code, code != original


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
        lines.append(f'    <string name="{key}"{formatted}>{android_xml_escape(value)}</string>')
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
    changed_files: List[str] = []
    diagnostics: List[Dict[str, Any]] = []
    # AI and script resources must become one file, never last-writer-wins.
    resource_root = ET.Element('resources')
    resource_entries = {}
    resource_paths = set()
    if app_config.platform in {'compose', 'android'}:
        for item in iter_file_dicts(files):
            path = clean_generated_path(str(item.get('path', '')))
            if path not in {ANDROID_TEXT_RESOURCE_FILE, 'app/src/main/' + ANDROID_TEXT_RESOURCE_FILE}:
                continue
            root = ET.fromstring(item['content'])
            if root.tag != 'resources':
                raise ValueError('Generated string resources require a <resources> root: ' + path)
            resource_paths.add(path)
            for element in root:
                name = element.get('name')
                identity = (element.tag, name)
                serialized = ET.tostring(element, encoding='unicode').strip()
                if identity in resource_entries:
                    if resource_entries[identity] != serialized:
                        raise ValueError('Conflicting generated resource: ' + str(name))
                    continue
                resource_entries[identity] = serialized
                resource_root.append(element)
                if name:
                    collector.used_keys.add(name)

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
                if path.endswith((".kt", ".java")):
                    from .app_builder_utils import normalize_r_references
                    updated = normalize_r_references(updated, app_config.namespace,
                                                     getattr(app_config, 'packagename', app_config.namespace),
                                                     is_java=path.endswith(".java"))
                if app_config.platform == "compose" and path.endswith(".kt"):
                    updated, changed = replace_kotlin_ui_strings(updated, collector, source_path=path, diagnostics=diagnostics)
                    updated = normalize_r_references(updated, app_config.namespace,
                                                     getattr(app_config, 'packagename', app_config.namespace))
                elif app_config.platform == "android" and path.endswith((".kt", ".java")):
                    updated, changed = replace_android_view_code_strings(
                        updated,
                        collector,
                        app_config.namespace,
                        is_java=path.endswith(".java"),
                    )
                elif path.startswith("res/") and path.endswith(".xml") and "/values/" not in path:
                    updated, changed = replace_android_xml_strings(updated, collector)
                if path.endswith(('.kt', '.java')):
                    updated = normalize_r_references(updated, app_config.namespace,
                                                     getattr(app_config, 'packagename', app_config.namespace),
                                                     is_java=path.endswith('.java'))
            elif app_config.platform == "flutter" and path.endswith(".dart"):
                updated, changed = replace_flutter_ui_strings(path if path.startswith("lib/") else "lib/" + path, updated, collector)
            if updated != content:
                changed_files.append(path)
                item = dict(item)
                item["content"] = updated
            result.append(item)
        return result

    files = process(files)
    generated = []
    if app_config.platform in {'compose', 'android'} and (resource_paths or collector.key_to_value):
        for element in ET.fromstring(android_strings_gen_content(collector)):
            resource_root.append(element)
        def without_old_resources(items):
            return [without_old_resources(item) if isinstance(item, list) else item
                    for item in items if not (isinstance(item, dict) and
                    clean_generated_path(str(item.get('path', ''))) in resource_paths)]
        files = without_old_resources(files)
        ET.indent(resource_root, space='    ')
        generated.append({'path': ANDROID_TEXT_RESOURCE_FILE,
                          'content': '<?xml version="1.0" encoding="utf-8"?>\n'
                          + ET.tostring(resource_root, encoding='unicode') + '\n'})
    elif collector.key_to_value:
        if app_config.platform == "flutter":
            generated.append({"path": FLUTTER_TEXT_RESOURCE_FILE, "content": flutter_strings_content(collector)})
            generated.append({"path": FLUTTER_ARB_RESOURCE_FILE, "content": flutter_arb_content(collector)})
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
    elif platform in {"compose", "android"} and path.suffix == ".xml" and "/res/values/" not in relative_path:
        add_findings(r'\b(?:android:)?(?:text|hint|contentDescription|title)\s*=\s*"(?P<text>[^"@][^"]*)"', "android_xml_text")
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
        roots = [project_dir / "app/src/main/java", project_dir / "app/src/main/res"]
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

    missing_resources = []
    if app_config.platform in {'compose', 'android'}:
        from .compose_utils import _compose_vm_mask
        defined = set()
        for resource in (project_dir / 'app/src/main/res').glob('values*/*.xml'):
            try:
                root = ET.fromstring(resource.read_text(encoding='utf-8'))
            except ET.ParseError:
                continue  # The compiler reports malformed XML separately.
            defined.update(element.get('name') for element in root
                           if element.tag == 'string' or
                           (element.tag == 'item' and element.get('type') == 'string'))
        for source_root in roots[:1]:
            for source in source_root.rglob('*'):
                if source.suffix not in {'.kt', '.java'}:
                    continue
                masked = _compose_vm_mask(source.read_text(encoding='utf-8'))
                for match in re.finditer(r'(?<![\w.])R\.string\.(\w+)', masked):
                    if match[1] not in defined:
                        missing_resources.append({'file': source.relative_to(project_dir).as_posix(),
                                                  'line': masked.count('\n', 0, match.start()) + 1,
                                                  'resource': match[1]})
    report = {
        "status": "passed" if not findings and not missing_resources else "warning",
        "hardcodedCount": len(findings),
        "findings": findings[:300],
        "missingResourceCount": len(missing_resources),
        "missingResources": missing_resources[:300],
    }
    report_path = app_config.app_output_dir / "string_resource_validation_report.json"
    write_file(json.dumps(report, ensure_ascii=False, indent=2), report_path)
    if findings or missing_resources:
        log(f"⚠️ 文案资源检查发现 {len(findings)} 处疑似硬编码、{len(missing_resources)} 处缺失资源引用，详见: {report_path}", logging.WARNING)
    else:
        log(f"✅ 文案资源化检查通过: {report_path}")
    return report


_FILES_RESPONSE_FORMAT = {
    "type": "json_schema",
    "json_schema": {
        "name": "generated_app_files",
        "strict": True,
        "schema": {
            "type": "object",
            "additionalProperties": False,
            "required": ["files"],
            "properties": {
                "files": {
                    "type": "array",
                    "items": {
                        "type": "object",
                        "additionalProperties": False,
                        "required": ["path", "content"],
                        "properties": {
                            "path": {"type": "string"},
                            "content": {"type": "string"}
                        }
                    }
                }
            }
        }
    }
}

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
            "parameters": parse_hint_parameter_mappings(params_text),
            "source": "AI_BINDING_HINTS",
        })
    return actions


def load_pillow_image():
    """加载 Pillow 的 Image 模块；缺失时最多尝试安装一次。"""
    global _PIL_IMAGE, _PIL_IMPORT_ERROR, _PIL_INSTALL_ATTEMPTED

    if _PIL_IMAGE is not None:
        return _PIL_IMAGE
    if _PIL_IMPORT_ERROR is not None:
        raise ImageCompressionUnavailable("Pillow 未安装或加载失败，跳过图片压缩") from _PIL_IMPORT_ERROR

    try:
        from PIL import Image
        _PIL_IMAGE = Image
        return _PIL_IMAGE
    except ImportError as import_error:
        _PIL_IMPORT_ERROR = import_error

    if not _PIL_INSTALL_ATTEMPTED:
        _PIL_INSTALL_ATTEMPTED = True
        try:
            log("PIL 未安装，正在尝试自动安装 Pillow wheel...", logging.WARNING)
            subprocess.check_call([
                sys.executable,
                "-m",
                "pip",
                "install",
                "--only-binary=:all:",
                "Pillow",
            ])
            from PIL import Image
            _PIL_IMAGE = Image
            _PIL_IMPORT_ERROR = None
            return _PIL_IMAGE
        except Exception as install_error:
            _PIL_IMPORT_ERROR = install_error

    raise ImageCompressionUnavailable("Pillow 未安装或自动安装 wheel 失败，跳过图片压缩") from _PIL_IMPORT_ERROR


def parse_json_response(resp: str) -> Any:
    """优先直接解析 provider 输出，失败时再做提取/容错。"""
    try:
        return json.loads(resp)
    except json.JSONDecodeError:
        text = extract_json(resp)
        return safe_json(text)


def ask_json(
        prompt: str,
        scheduler: ParallelRequestScheduler,
        system: Optional[str] = None,
        image_paths: Optional[List[str]] = None,
        task_name: str = '',
        timeout_seconds: int = 300,
        response_format: Optional[Dict[str, Any]] = None,
        parse_retries: int = 1
) -> Any:
    last_error = None
    current_prompt = prompt
    last_response = None

    for attempt in range(parse_retries + 1):
        result = {'done': False, 'data': None, 'error': None}
        request = LLMRequest(
            prompt=current_prompt, image_paths=image_paths, system=system,
            response_format=response_format, timeout_seconds=timeout_seconds)

        def cb(resp):
            nonlocal last_response
            last_response = resp
            try:
                if resp is None:
                    raise request.error or ValueError("LLM returned no response")
                result['data'] = parse_json_response(resp)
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

        start = time.monotonic()
        while not result['done']:
            if time.monotonic() - start > timeout_seconds:
                request.cancelled.set()
                raise TimeoutError(f"LLM JSON request timed out: {task_name or 'unnamed task'}")
            time.sleep(0.1)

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

    raise ValueError(f"LLM JSON request failed: {task_name or 'unnamed task'}") from last_error


def compress_image(image_path: Path, max_size_kb: int = 500, max_dim: int = 1280) -> Path:
    """Cache compressed images by source bytes and parameters, outside design inputs."""
    Image = load_pillow_image()
    image_path = Path(image_path)
    with Image.open(image_path) as img:
        width, height = img.size
        if max(width, height) <= max_dim and image_path.stat().st_size <= max_size_kb * 1024:
            return image_path
        key = hashlib.sha256(image_path.read_bytes() +
                             f':{max_size_kb}:{max_dim}:jpeg95:v2'.encode()).hexdigest()
        cache_dir = Path(tempfile.gettempdir()) / 'ai-gen-code' / 'app_framework_1' / 'images'
        cache_dir.mkdir(parents=True, exist_ok=True)
        compressed_path = cache_dir / (key + '.jpg')
        if compressed_path.is_file():
            return compressed_path
        scale = min(1.0, max_dim / max(width, height))
        resized = img.resize((max(1, int(width * scale)), max(1, int(height * scale))))
        with tempfile.NamedTemporaryFile(dir=cache_dir, suffix='.jpg', delete=False) as handle:
            temporary = Path(handle.name)
        try:
            resized.convert('RGB').save(temporary, 'JPEG', quality=95, optimize=True)
            temporary.replace(compressed_path)
        finally:
            temporary.unlink(missing_ok=True)
        return compressed_path


SUPPORTED_DESIGN_IMAGE_EXTENSIONS = {".png", ".jpg", ".jpeg"}


def design_image_files(design_dir: Path) -> List[Path]:
    """读取支持的设计稿图片，跳过脚本生成的压缩副本。"""
    return sorted(
        path for path in design_dir.iterdir()
        if path.is_file()
        and path.suffix.lower() in SUPPORTED_DESIGN_IMAGE_EXTENSIONS
        and not path.stem.endswith("_compressed")
    )


def read_image_size(image_path: Path) -> Dict[str, int]:
    """读取设计稿原始像素尺寸；失败时返回空对象，不阻塞 UI 生成。"""
    try:
        Image = load_pillow_image()
        with Image.open(image_path) as img:
            width, height = img.size
        return {"width": int(width), "height": int(height)}
    except Exception as e:
        log(f"⚠️ 读取设计稿尺寸失败，继续生成: {image_path.name}, error: {e}", logging.WARNING)
        return {}


def try_build_project(project_dir: Path, platform: str) -> Tuple[bool, str]:
    """执行构建"""
    if platform == "compose" or platform == "android":
        return try_build_android(project_dir)
    elif platform == "flutter":
        return try_build_flutter("flutter", project_dir)
    else:
        log("❌ Not supported platform", logging.ERROR)
        raise ValueError("Not supported platform")


def parse_errors(build_log: str):
    """解析编译日志错误"""
    errors = {
        "missing_symbols": set(),
        "type_mismatches": [],
        "unresolved_calls": []
    }
    # Unresolved reference
    for match in re.findall(r"Unresolved reference: (\w+)", build_log):
        errors["missing_symbols"].add(match)

    # Type mismatch
    for match in re.findall(r"Type mismatch: inferred type is (.+?) but (.+?) was expected", build_log):
        errors["type_mismatches"].append(match)

    # Cannot find symbol / function
    for match in re.findall(r"Cannot find a parameter with this name: (\w+)", build_log):
        errors["unresolved_calls"].append(match)
    for match in re.findall(r"cannot find symbol\s+symbol:\s+(?:class|variable|method)\s+(\w+)", build_log,
                            flags=re.IGNORECASE):
        errors["missing_symbols"].add(match)

    return errors


def group_images_with_desc(design_dir: Path) -> Dict[str, List[Dict[str, Any]]]:
    """图片按前缀分组，用于多设计图为同一页面的情况"""
    global _PIL_SKIP_WARNED
    groups = defaultdict(list)
    for img in design_image_files(design_dir):
        name = img.stem

        if "#" in name:
            # 多状态页面
            screen, state = name.split("#", 1)
        else:
            # 单状态页面
            screen = name
            state = "default"

        txt_path = img.with_suffix(".txt")
        raw_desc = txt_path.read_text(encoding="utf-8") if txt_path.exists() else ""
        ui_desc, binding_hints = split_page_description(raw_desc)

        try:
            processed_img = compress_image(img)
        except ImageCompressionUnavailable as e:
            if not _PIL_SKIP_WARNED:
                log(f"⚠️ {e}，后续图片均使用原图", logging.WARNING)
                _PIL_SKIP_WARNED = True
            processed_img = img
        except Exception as e:
            log(f"⚠️ 图片压缩失败，使用原图: {img.name}, error: {e}", logging.WARNING)
            processed_img = img

        groups[screen].append({
            "image": processed_img,
            "sourceImage": img,
            "screenSize": read_image_size(img),
            "state": state,
            "desc": ui_desc,
            "bindingHints": binding_hints,
            "rawDesc": raw_desc,
        })
    return groups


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


def _design_descriptions_by_screen(design_dir: Path) -> Dict[str, Dict[str, Dict[str, str]]]:
    descriptions: Dict[str, Dict[str, Dict[str, str]]] = {}
    for txt_path in sorted(design_dir.glob("*.txt")):
        if txt_path.name.startswith("platform_") or txt_path.name.endswith("_description.txt"):
            continue
        name = txt_path.stem
        if "#" in name:
            screen, state = name.split("#", 1)
        else:
            screen, state = name, "default"
        raw_text = txt_path.read_text(encoding="utf-8")
        ui_text, binding_hints = split_page_description(raw_text)
        descriptions.setdefault(screen, {})[state] = {
            "description": ui_text,
            "bindingHints": binding_hints,
        }
    return descriptions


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
    descriptions = _design_descriptions_by_screen(app_config.design_dir)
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
    descriptions = _design_descriptions_by_screen(app_config.design_dir)
    names = []
    scope = getattr(app_config, 'codegen_screen_scope', None)
    for screen_name, states in descriptions.items():
        if scope is not None and screen_name not in scope:
            continue
        if any(str(item.get("bindingHints") or "").strip() for item in states.values()):
            names.append(screen_name)
    return sorted(set(names))


def code_generation_binding_screen_rules(app_config: AppConfig) -> str:
    """生成代码阶段关于绑定页面必须独立实现的提示词片段。"""
    names = binding_hint_screen_names(app_config)
    if not names:
        return "No screens contain AI_BINDING_HINTS."
    joined = ", ".join(names)
    return f"""Screens containing AI_BINDING_HINTS: {joined}
- These screens are integration-sensitive and must have their own concrete page implementation.
- Do NOT implement any of these screens by delegating/reusing another Screen as the body, for example `RegisterScreen {{ LoginByOtpScreen(...) }}` or `ResetPasswordNewPasswordScreen {{ RegisterSetPasswordScreen(...) }}`.
- Do NOT call another `*Screen(...)` composable/widget/activity from inside these screens to represent the whole page.
- If layouts look similar, extract only small reusable components such as headers, inputs, buttons, or form sections; keep the screen-level function/class independent.
- Preserve visible controls for every event described by the page description so later binding code can replace the correct slot."""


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
    from .common_utils import read_app_local_config
    local_config = read_app_local_config(app_config.design_dir / "app_local_config.json")
    descriptions = _design_descriptions_by_screen(app_config.design_dir)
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
            "bindingHints": "\n\n".join(screen_binding_hints),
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
        "language": android_source_language(app_config) if app_config.platform == 'android' else platform_default_language(app_config.platform),
        "localConfig": local_config,
        "startScreen": (navigation or {}).get("start_screen", ""),
        "screens": manifest_screens,
    }


def write_screens_manifest(app_config: AppConfig, screens: list, features: list, navigation: Dict[str, Any]) -> Dict[
    str, Any]:
    manifest = build_screens_manifest(app_config, screens, features, navigation)
    if app_config.platform == "compose":
        from .ui_binding_report import prepare_identities, attach_screen_identities, install_contract_manifest
        registry = getattr(app_config, "ui_binding_registry", None) or prepare_identities(app_config.design_dir, manifest["screens"])
        attach_screen_identities(manifest, registry)
        contract = install_contract_manifest(app_config, manifest)
        manifest["uiBindingManifest"] = "ui_binding_manifest.json"
        manifest["uiBindingContractStatus"] = contract["status"]
        # Keep explicit locations with the screen input for binding analysis.
        manifest["uiBindingContract"] = contract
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
        if forbidden_content_re.search(content):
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
    """检测会明显破坏设计稿还原度的 Compose 布局写法。"""
    if app_config.platform != "compose":
        return []

    errors = []
    horizontal_padding_re = re.compile(
        r"\.padding\s*\(\s*horizontal\s*=\s*(\d+(?:\.\d+)?)\.dp",
        re.DOTALL,
    )
    font_size_re = re.compile(r"fontSize\s*=\s*(\d+(?:\.\d+)?)\.sp")
    manual_newline_re = re.compile(
        r"\bText\s*\(\s*(?:\"[^\"]*(?:\\n|\n)[^\"]*\"|'[^']*(?:\\n|\n)[^']*')",
        re.DOTALL,
    )

    for item in files:
        if not isinstance(item, dict):
            continue
        path = str(item.get("path", "")).replace("\\", "/").lstrip("/")
        content = item.get("content", "")
        if not isinstance(content, str) or not path.endswith("Screen.kt"):
            continue

        reasons = []
        large_paddings = [float(value) for value in horizontal_padding_re.findall(content)]
        has_over_narrow_content = any(value >= 56 for value in large_paddings)
        if has_over_narrow_content:
            reasons.append("uses >=56.dp horizontal content padding on a phone screen")

        font_sizes = [float(value) for value in font_size_re.findall(content)]
        body_like_sizes = [value for value in font_sizes if 20 <= value <= 30]
        title_like_sizes = [value for value in font_sizes if value > 52]
        if has_over_narrow_content and len(body_like_sizes) >= 3:
            reasons.append("uses many 20-30.sp body/link/label texts, likely copied screenshot pixels as sp")
        if title_like_sizes and has_over_narrow_content:
            reasons.append("combines oversized title text with narrow horizontal padding")

        if manual_newline_re.search(content):
            reasons.append("uses manual newline in visible Text")

        if reasons:
            errors.append(f"{path}: {', '.join(reasons)}")

    return errors


def validate_generated_project_files(
        app_config: AppConfig,
        screens: list,
        files: list,
        strict_visual_fidelity: bool = True,
        navigation: Optional[dict] = None,
) -> list:
    files = validate_generated_files(files)
    if app_config.platform == "flutter":
        from .flutter_utils import normalize_flutter_source_path
        files = [dict(item, path=normalize_flutter_source_path(item["path"])) for item in files]
    validate_page_state_ownership(files, app_config.platform, app_config.architecture)

    forbidden_network_code = find_forbidden_network_code(files)
    if forbidden_network_code:
        preview = "; ".join(forbidden_network_code[:20])
        extra = "" if len(forbidden_network_code) <= 20 else f"; ... 共 {len(forbidden_network_code)} 个"
        raise ValueError(
            "app_builder 只允许生成 UI 框架/导航/状态骨架，不能生成网络/API SDK/Repository 代码: "
            f"{preview}{extra}"
        )

    prompt_leakage = find_prompt_text_leakage(files)
    if prompt_leakage:
        preview = "; ".join(prompt_leakage[:20])
        extra = "" if len(prompt_leakage) <= 20 else f"; ... 共 {len(prompt_leakage)} 个"
        raise ValueError(f"生成代码包含提示词/脚本说明泄漏的可见文案，请重新生成: {preview}{extra}")

    binding_delegations = find_binding_screen_delegations(app_config, files)
    if binding_delegations:
        preview = "; ".join(binding_delegations[:20])
        extra = "" if len(binding_delegations) <= 20 else f"; ... 共 {len(binding_delegations)} 个"
        raise ValueError(
            "带 AI_BINDING_HINTS 的页面必须独立实现，不能用调用其他 Screen 的方式复用整页，"
            "否则后续插槽绑定找不到本页面控件: "
            f"{preview}{extra}"
        )

    if app_config.platform == "compose":
        screen_wrappers = find_compose_screen_wrappers(files)
        if screen_wrappers:
            preview = "; ".join(screen_wrappers[:20])
            extra = "" if len(screen_wrappers) <= 20 else f"; ... 共 {len(screen_wrappers)} 个"
            raise ValueError(
                "Compose Screen 必须是顶层 @Composable fun XxxScreen，不能生成 class/object XxxScreen: "
                f"{preview}{extra}"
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
        from .page_references import validate_flutter_page_references
        validate_flutter_page_references(files, app_config.appname)

    if app_config.platform == "android" and navigation is not None:
        from .page_references import validate_android_page_references
        validate_android_page_references(files, app_config.namespace, navigation=navigation)

    return files


def file_digest(path: Path) -> str:
    h = hashlib.sha256()
    h.update(path.read_bytes())
    return h.hexdigest()


def build_input_fingerprint(app_config: AppConfig) -> str:
    payload = {
        "script_version": SCRIPT_VERSION,
        "pipeline_version": APP_BUILDER_PIPELINE_VERSION,
        "appid": app_config.appid,
        "appname": app_config.appname,
        "packagename": app_config.packagename,
        "namespace": app_config.namespace,
        "platform": app_config.platform,
        "architecture": app_config.architecture,
        "description": app_config.description,
        "platform_description": app_config.platform_description,
        "design_files": [],
    }
    for path in sorted(app_config.design_dir.glob("*")):
        if not path.is_file() or (path.suffix.lower() in SUPPORTED_DESIGN_IMAGE_EXTENSIONS and path.stem.endswith("_compressed")):
            continue
        if path.name != "app_local_config.json" and path.suffix.lower() not in SUPPORTED_DESIGN_IMAGE_EXTENSIONS | {".txt"}:
            continue
        payload["design_files"].append({
            "name": path.name,
            "size": path.stat().st_size,
            "digest": file_digest(path),
        })
    payload["ui_binding_contract_version"] = 1 if app_config.platform == "compose" else None
    identity_path = Path(app_config.design_dir) / "ui_binding_identities.json"
    payload["ui_binding_identity_digest"] = file_digest(identity_path) if identity_path.is_file() else None
    text = json.dumps(payload, ensure_ascii=False, sort_keys=True)
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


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


def analyze_ui(app_config: AppConfig, scheduler: ParallelRequestScheduler) -> list:
    """UI批量分析"""
    groups = group_images_with_desc(app_config.design_dir)
    if not groups:
        raise ValueError(f"{app_config.design_dir} 下没有找到 PNG/JPG/JPEG 设计稿")
    screens = []
    done = 0
    index_map = {}
    expected_state_map = {}
    screen_size_map = {}
    task_inputs = {}
    failed_queue = []
    failure_errors = {}
    total = len(groups)
    max_parse_retry_rounds = 2
    completion_lock = threading.RLock()
    requests = []
    transport_failures = {}
    from .app_builder_utils import analysis_wait_timeout

    system = """
You are a senior mobile UI designer and frontend engineer.

Your job is to convert UI screenshots into structured design data.

IMPORTANT:
- Extract shared layout and state differences
- Ignore system UI (status bar, gesture bar)
- Only analyze app content
- Preserve layout, spacing, colors
- Ignore API/business binding hints if they appear in descriptions
- Do NOT design or generate API calling logic in this stage

CRITICAL:
- Screens may contain MULTIPLE STATES
- DO NOT treat states as separate screens
- Identify shared layout and state differences

STRICT REQUIREMENTS:
- Capture layout hierarchy (column, row, stack)
- Extract spacing (padding, margin)
- Extract background colors
- Extract text styles (size, weight, color)
- Extract alignment (center, start, end)
- Preserve visual structure
- Capture approximate component bounds and screen size as visual reference data

RESPONSIVE LAYOUT REFERENCE RULES:
- screenSize and bounds are ONLY reference data for layout intent; they are not code coordinates.
- Use bounds to infer relative alignment, grouping, width ratio, vertical order, and bottom-pinned intent.
- Do NOT require generated UI to use absolute x/y positions or fixed offsets.
- Do NOT force manual text line breaks only because the screenshot wraps text; text should wrap naturally by container width.
- If a text explicitly contains a required newline in the page description, preserve it; otherwise keep natural text.
- Do NOT treat screenshot pixels as Android dp/sp. Record visual intent instead of raw implementation sizes.
- Identify whether text is intended to be single-line, a natural paragraph, or inline rich text with a colored/clickable segment.
- Estimate whether the main content uses normal phone margins (about 24-32dp) or an intentionally narrow centered column.
- For inline sentence/link groups, keep them as one text flow in the analysis; do not split a short link into stacked words.

Output MUST be JSON only.
"""

    def make_callback(screen_name, request, attempt: int = 0):
        def cb(resp):
            nonlocal done
            try:
                if resp is None:
                    if request.error is not None:
                        transport_failures[screen_name] = str(request.error)
                    raise ValueError("LLM returned no response")
                cleaned = extract_json(resp)
                data = safe_json(cleaned)
                if isinstance(data, dict) and screen_size_map.get(screen_name):
                    data.setdefault("screen_size", screen_size_map[screen_name])
                    data.setdefault("screenSize", screen_size_map[screen_name])
                if isinstance(data, dict):
                    data.setdefault("design_references", [
                        {
                            "state": item.get("state"),
                            "image": str(item.get("sourceImage") or item.get("image")),
                            "screenSize": item.get("screenSize", {}),
                        }
                        for item in groups.get(screen_name, [])
                    ])
                if attempt > 0:
                    log(f"✅ {screen_name} 重试解析完成: retry={attempt}")
                else:
                    log(f"✅ {screen_name} 解析完成")
                data = normalize_screen_data(screen_name, data, expected_state_map.get(screen_name))
                idx = index_map[screen_name]
                screens[idx] = data
                failure_errors.pop(screen_name, None)
                write_file(json.dumps(data, ensure_ascii=False, indent=2),
                           Path("result") / app_config.appid / f"{screen_name}.json")
            except Exception as e:
                failure_errors[screen_name] = str(e)
                failed_queue.append(screen_name)
                if attempt > 0:
                    log(f"❌ 重试解析失败: {screen_name}, retry={attempt} => {str(e)}", logging.ERROR)
                else:
                    log(f"❌ 解析失败: {screen_name} => {str(e)}", logging.ERROR)
            with completion_lock:
                done += 1

        return cb

    def submit_analysis_task(screen_name: str, attempt: int = 0):
        task = task_inputs[screen_name]
        prompt = task["prompt"]
        if attempt > 0:
            prompt += f"""

RETRY CONTEXT:
- Previous UI analysis JSON parse failed for screen `{screen_name}`.
- Previous parse error: {failure_errors.get(screen_name, 'unknown error')}
- Regenerate the FULL screen JSON only.
- The response must be strict valid JSON and must not include Markdown fences or comments.
"""
        task_name = f"analyze-ui:{screen_name}" if attempt == 0 else f"analyze-ui:{screen_name}:retry-{attempt}"
        request = LLMRequest(prompt=prompt, image_paths=task["image_paths"], system=system)
        requests.append(request)
        scheduler.submit(
            req=request,
            cb=make_callback(screen_name, request, attempt),
            name=task_name,
        )

    # 提交任务
    for i, (screen, states) in enumerate(groups.items()):
        index_map[screen] = i
        expected_state_map[screen] = [s["state"] for s in states] or ["default"]
        screen_size_map[screen] = next((s.get("screenSize") for s in states if s.get("screenSize")), {})
        screens.append(None)
        is_multi_state = len(states) > 1
        # 拼接prompt
        state_blocks = []
        for index, s in enumerate(states):
            state_blocks.append(f"""
STATE {index + 1}:
Name: {s["state"]}
ScreenSize: {json.dumps(s.get("screenSize", {}), ensure_ascii=False)}
Description:
{s["desc"]}
""")

        states_text = "\n-----------------\n".join(state_blocks)
        prompt = f"""
Analyze UI Screens.

Screen Name: {screen}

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
        image_paths = [str(s["image"]) for s in states]
        task_inputs[screen] = {
            "prompt": prompt,
            "image_paths": image_paths,
        }
        submit_analysis_task(screen, attempt=0)

    start = time.monotonic()
    while done < total:
        if time.monotonic() - start > analysis_wait_timeout(app_config, total):
            for request in requests:
                request.cancelled.set()
            raise TimeoutError(f"UI分析超时: done={done}, total={total}")
        time.sleep(0.2)

    if transport_failures:
        raise ValueError(f"UI分析请求失败（调度器重试已耗尽）: {transport_failures}")

    for retry_round in range(1, max_parse_retry_rounds + 1):
        retry_names = []
        seen_retry_names = set()
        for name in failed_queue:
            if name not in seen_retry_names and screens[index_map[name]] is None:
                seen_retry_names.add(name)
                retry_names.append(name)
        failed_queue.clear()
        if not retry_names:
            break
        log(f"🔁 UI解析失败队列开始第 {retry_round}/{max_parse_retry_rounds} 轮重试: {retry_names}", logging.WARNING)
        done = 0
        retry_total = len(retry_names)
        for screen_name in retry_names:
            submit_analysis_task(screen_name, attempt=retry_round)
        retry_start = time.monotonic()
        while done < retry_total:
            if time.monotonic() - retry_start > analysis_wait_timeout(app_config, retry_total):
                for request in requests:
                    request.cancelled.set()
                raise TimeoutError(f"UI分析重试超时: retry={retry_round}, done={done}, total={retry_total}")
            time.sleep(0.2)
        if transport_failures:
            raise ValueError(f"UI分析请求失败（调度器重试已耗尽）: {transport_failures}")

    failed_screen_names = [name for name in groups.keys() if screens[index_map[name]] is None]
    if failed_screen_names:
        log(f"❌ UI解析重试后仍失败的截图名称列表: {failed_screen_names}", logging.ERROR)
        for screen_name in failed_screen_names:
            fallback = normalize_screen_data(screen_name, {
                "screen_size": screen_size_map.get(screen_name, {}),
            }, expected_state_map.get(screen_name))
            fallback["analysisStatus"] = "failed"
            fallback["analysisError"] = failure_errors.get(screen_name, "unknown error")
            screens[index_map[screen_name]] = fallback
    else:
        log("✅ UI解析重试后仍失败的截图名称列表: []")
    validate_screens(screens, list(groups.keys()))
    return screens


def generate_features(app_config: AppConfig, screens: list, scheduler: ParallelRequestScheduler):
    """生成模块划分"""
    screen_names = screen_names_from_screens(screens)
    prompt = f"""
Group screens into features.

App:
{app_config.description}

Screens (structured UI data):
{screens}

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


def generate_navigation(app_config: AppConfig, screens: list, features: list, scheduler: ParallelRequestScheduler):
    """生成导航结构"""
    screen_names = screen_names_from_screens(screens)
    prompt = f"""
Design navigation for this app.

App:
{app_config.description}

Screens (with UI structure):
{screens}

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


def should_auto_fix_file(path: str, content: str) -> bool:
    file_path = Path(path)
    if file_path.suffix not in {".kt", ".java", ".xml", ".dart"}:
        return False
    if len(content) > 120_000:
        return False
    skipped_parts = {"build", ".gradle", ".idea"}
    return not any(part in skipped_parts for part in file_path.parts)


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
    from .app_builder_utils import configure_compose_repair
    kwargs.setdefault("repair_skill_dir", str(Path(__file__).resolve().parent / "skills/ui-build-repair"))
    if kwargs.get("repair_skill_url"):
        raise ValueError("app_framework_1 uses a local repair skill; remote repair_skill_url is unsupported")
    from .app_builder_utils import AppBuilderComposeRepairPolicy
    kwargs.setdefault("repair_policy", AppBuilderComposeRepairPolicy(app_config, getattr(app_config, "codegen_screens", None)))
    configure_compose_repair(kwargs)
    report_path = app_config.app_output_dir / "build_verification_report.json"
    try:
        report = verify_and_fix_build(**kwargs)
        skill_metadata = getattr(kwargs.get('repair_agent'), 'repair_skill_metadata', None)
        if skill_metadata is not None:
            report.setdefault('repairSkill', skill_metadata)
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


def compile_project(app_config: AppConfig) -> bool:
    """编译项目"""

    log("\n🔍 验证编译...")
    project_dir = app_config.project_dir
    if app_config.platform == "flutter":
        # Keep annotation generation and exact-target acceptance in the same
        # shared transaction gate as builder auto-fix and integration repair.
        success = auto_fix(app_config, max_round=0, build_options={
            "max_agent_rounds": 0, "repair_agent_backend": "none"})
    else:
        success, _ = try_build_project(project_dir, app_config.platform)

    if success:
        log("✅ 编译成功")
        return True

    log("❌ 编译失败", logging.ERROR)
    return False


def fix_code_by_errors(file_content: str, errors: dict, scheduler: ParallelRequestScheduler) -> str:
    """让模型修复错误"""
    missing = "\n".join(f"- {s}" for s in errors["missing_symbols"])
    prompt = f"""
Fix the file based on compilation errors.

Errors:
Missing symbols:
{missing}

Type mismatches:
{errors["type_mismatches"]}

Invalid parameters:
{errors["unresolved_calls"]}

STRICT RULES:
- Only fix compilation errors
- Add missing imports
- Fix types if needed
- DO NOT change UI structure
- DO NOT remove features
- Return FULL corrected file

Code:
{file_content}
"""
    result = {"data": None}

    def cb(resp):
        result["data"] = resp

    scheduler.submit(LLMRequest(prompt=prompt), cb=cb)
    start = time.monotonic()
    while result["data"] is None:
        if time.monotonic() - start > 180:
            raise TimeoutError("LLM code fix timed out")
        time.sleep(0.1)
    return str(result["data"])


def generate_code_prompt(app_config: AppConfig, screens: list, features, navigation) -> str:
    """生成代码的提示词"""
    if app_config.platform == "compose":
        from .app_builder_utils import compose_generation_contract
        return (generate_compose_code_prompt(app_config, screens, features, navigation)
                + compose_generation_contract(app_config))
    elif app_config.platform == "android":
        return generate_android_code_prompt(app_config, screens, features, navigation)
    elif app_config.platform == "flutter":
        return generate_flutter_code_prompt(app_config, screens, features, navigation)
    else:
        raise ValueError(f"Unsupported platform: {app_config.platform}")


def code_generation_image_paths(screens: list) -> List[str]:
    """收集代码生成阶段可参考的原始设计图路径。"""
    result = []
    seen = set()
    for screen in screens or []:
        if not isinstance(screen, dict):
            continue
        for ref in screen.get("design_references", []) or []:
            if not isinstance(ref, dict):
                continue
            image = str(ref.get("image") or "").strip()
            if image and image not in seen and Path(image).exists():
                seen.add(image)
                result.append(image)
    return result


def code_generation_image_index(screens: list) -> str:
    """生成设计图附件顺序说明，帮助模型把图片和 screen/state 对齐。"""
    lines = []
    index = 1
    seen = set()
    for screen in screens or []:
        if not isinstance(screen, dict):
            continue
        screen_name = str(screen.get("screen_name") or "")
        for ref in screen.get("design_references", []) or []:
            if not isinstance(ref, dict):
                continue
            image = str(ref.get("image") or "").strip()
            if not image or image in seen or not Path(image).exists():
                continue
            seen.add(image)
            state = str(ref.get("state") or "default")
            size = ref.get("screenSize") or {}
            lines.append(f"{index}. screen={screen_name}, state={state}, screenSize={json.dumps(size, ensure_ascii=False)}, image={Path(image).name}")
            index += 1
    return "\n".join(lines)


def generate_code(app_config: AppConfig, screens: list, features, navigation, scheduler: ParallelRequestScheduler) -> list:
    """生成共享契约后并发生成页面，最后组装入口。"""
    if app_config.platform == "compose":
        from .ui_binding_report import prepare_identities
        contract_screens = build_screens_manifest(app_config, screens, features, navigation)["screens"]
        app_config.ui_binding_registry = getattr(app_config, "ui_binding_registry", None) or prepare_identities(app_config.design_dir, contract_screens)
    mode = getattr(app_config, 'codegen_mode', 'auto')
    if mode not in {'auto', 'single', 'batched'}:
        raise ValueError('codegen_mode must be auto, single or batched')
    if mode == 'batched' or (mode == 'auto' and len(screens) > getattr(app_config, 'codegen_batch_size', 2)):
        from .app_builder_utils import generate_batched_code
        return generate_batched_code(app_config, screens, features, navigation, scheduler)
    return _generate_code_single(app_config, screens, features, navigation, scheduler)


def _generate_code_single(app_config: AppConfig, screens: list, features, navigation, scheduler: ParallelRequestScheduler) -> list:
    base_prompt = generate_code_prompt(app_config, screens, features, navigation) + """

DESIGN IMAGE REFERENCE RULES (CRITICAL):
- Original design screenshots are attached to this request.
- Use the attached screenshots as the authoritative source for visual fidelity: proportions, alignment, colors, typography scale, component shapes, vertical rhythm, and bottom/top pinned areas.
- The UI_STRUCTURE JSON is a structured aid, but if it loses visual detail, prefer the screenshot and page description.
- Do NOT render generator instructions, API notes, business binding hints, or phrases like "No backend integration is implemented" as visible UI text.
- Do NOT invent long placeholder paragraphs when the real content is loaded later; use empty state variables/placeholders only.
- Do NOT infer backend-dependent business navigation from field values. In particular, never generate logic like `if (mobile.length ...) navigate(login/register)`; API binding code will replace backend-dependent event handlers later.
- For buttons/events whose final behavior depends on API/business binding hints, keep a minimal no-op or local state-only handler instead of fake navigation.
- Preserve natural wrapping. Do not force line breaks solely because the screenshot wraps on its captured screen width.
- Do NOT copy screenshot pixel values into dp/sp. Convert visually to mobile UI scale.
- For 360-430dp phone layouts, prefer 24-32.dp horizontal screen content margins. Avoid 56.dp, 60.dp, or 64.dp horizontal content padding unless the design is visibly a narrow centered column.
- Keep title typography in realistic Compose scale: large page titles are usually 36-48.sp; body, label, helper, link, and button text are usually 14-18.sp.
- If a short title is one line in the screenshot, generate enough width and a reasonable font size so it remains one line on a normal phone.
- If gray helper text and blue action text are inline in the screenshot, implement them as one inline text flow with AnnotatedString/ClickableText or a full-width Row/FlowRow. Never let a short link wrap one word/letter per line.
- For bullet copy, preserve bullet indentation and natural paragraph flow instead of creating a narrow column.

TEXT RESOURCE RULES (CRITICAL):
- Do not intentionally hardcode user-facing copy as permanent inline literals.
- The generator will post-process visible UI copy into generated resource files such as `strings_gen.xml` or `AppStrings`.
- Keep visible text literals simple and localized to UI arguments only; do not mix route IDs, API IDs, binding IDs, or state keys with visible labels.
- Do not create or overwrite Android `res/values/strings.xml`; generated UI copy belongs in `res/values/strings_gen.xml`.

DESIGN IMAGE ORDER:
""" + (code_generation_image_index(screens) or "No design screenshots were attached.") + """

AI BINDING SCREEN IMPLEMENTATION RULES (CRITICAL):
""" + code_generation_binding_screen_rules(app_config) + """

JSON VALIDITY REQUIREMENTS (CRITICAL):
- Return a single valid JSON object matching {"files":[{"path":"","content":""}]}.
- Each content value is source code embedded in a JSON string.
- Escape every backslash as \\.
- Escape every double quote inside content as \".
- Do not include raw control characters in strings.
- Do not use Markdown fences.
- Generate every local source file referenced by imports/exports/parts.
- Do not return only an entry file unless all referenced classes are defined inside it.
""" + f"\nAndroid R imports MUST use {app_config.namespace}.R (the namespace), regardless of applicationId.\n"
    last_error = None
    last_paths = []

    max_generation_attempts = 2
    for attempt in range(max_generation_attempts):
        prompt = base_prompt
        if last_error is not None:
            prompt += f"""

The previous generated file set was incomplete.
Validation error:
{last_error}

Previous file paths:
{last_paths}

Regenerate the FULL files JSON. Include all missing local import targets and keep lib/main.dart consistent.
For Jetpack Compose, every screen entry MUST be a top-level @Composable fun XxxScreen(...), never class/object XxxScreen.
Do NOT generate network/API SDK/repository/data-source code. Leave UI state placeholders instead of backend calls.
If the validation error mentions visual fidelity, regenerate the affected screens with normal phone margins (24-32.dp), realistic Compose typography (titles 36-48.sp, body/link/label 14-18.sp), full-width text containers, and inline rich text for inline links. Do not copy screenshot pixel values directly into dp/sp.
If the validation error mentions AI_BINDING_HINTS or delegating to another Screen, regenerate the affected screens as independent pages. Do not use `OtherScreen(...)` as the whole body; duplicate the visible layout or extract only small reusable components.
"""
        task_name = "generate-code" if attempt == 0 else f"generate-code:visual-retry-{attempt}"
        log(f"🧩 代码生成第 {attempt + 1}/{max_generation_attempts} 轮提交: {task_name}")
        result = ask_json(
            prompt=prompt,
            scheduler=scheduler,
            system="You are a senior UI engineer. Output JSON only.",
            image_paths=code_generation_image_paths(screens),
            task_name=task_name,
            timeout_seconds=getattr(app_config, 'llm_timeout_seconds', 600),
            response_format=_FILES_RESPONSE_FORMAT,
            parse_retries=2
        )
        files = validate_generated_files(result.get("files"))
        last_paths = sorted(generated_file_paths(files))
        try:
            from .app_builder_utils import validate_compose_codegen_artifacts
            validate_compose_codegen_artifacts(app_config, files)
            return validate_generated_project_files(
                app_config,
                screens,
                files,
                strict_visual_fidelity=attempt + 1 < max_generation_attempts,
                navigation=navigation,
            )
        except ValueError as e:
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
        from .app_builder_utils import validate_compose_codegen_artifacts
        validate_compose_codegen_artifacts(app_config, files or [])
    elif app_config.platform == "android":
        create_android_extra_components(app_config, navigation)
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
    if app_config.platform == "compose":
        files = fix_compose_error_codes(files)
    elif app_config.platform == "android":
        files = fix_android_error_codes(files, app_config)
    elif app_config.platform == "flutter":
        files = fix_flutter_error_codes(files, app_config)
    return files


def write_files(app_config: AppConfig, files: list):
    """批量写入文件"""
    if app_config.platform == "compose":
        from .app_builder_utils import write_compose_codegen_files
        write_compose_codegen_files(app_config, files)
    elif app_config.platform == "android":
        write_android_files(app_config, files)
    elif app_config.platform == "flutter":
        write_flutter_files(app_config, files)
        normalize_flutter_generated_annotations(app_config.project_dir)
    else:
        raise ValueError("Unsupported platform")


@log_exceptions('Screenshot project generation')
def build_project(app_config: AppConfig, build_options=None):
    from .app_builder_utils import create_request_scheduler
    scheduler = create_request_scheduler(app_config)
    try:
        return _build_project(app_config, build_options, scheduler)
    finally:
        if hasattr(scheduler, 'close'):
            scheduler.close()


def _build_project(app_config: AppConfig, build_options, scheduler):
    """构建工程项目"""
    log(f"🤖 LLM: {app_config.llm_provider.name()}")
    log("🧹 清理输出目录...")
    app_root = app_config.app_output_dir
    from .common_utils import APP_ARTIFACT_MANIFEST, begin_app_artifact, finalize_app_artifact
    publication_id = begin_app_artifact(app_root)
    clear_folder(app_root, preserve=(APP_ARTIFACT_MANIFEST,))
    app_config.project_dir.mkdir(parents=True, exist_ok=True)

    if app_config.platform == "compose":
        from .ui_binding_report import prepare_source_identities
        app_config.ui_binding_registry = prepare_source_identities(app_config.design_dir, group_images_with_desc(app_config.design_dir))
    fingerprint = build_input_fingerprint(app_config)
    # UI分析
    log("🔍 分析 UI...")
    if app_config.use_cache:
        ui_cache_path = Path("result") / app_config.appid / "temp_ui.json"
        screens = read_cache(ui_cache_path, fingerprint)
        if screens is not None:
            log("🔍 读取 UI 分析缓存...")
        else:
            screens = analyze_ui(app_config, scheduler)
            write_cache(ui_cache_path, fingerprint, screens)
    else:
        screens = analyze_ui(app_config, scheduler)
        if app_config.use_cache:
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
        if app_config.use_cache:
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
        if app_config.use_cache:
            navigation_cache_path = Path("result") / app_config.appid / "temp_navigation.json"
            write_cache(navigation_cache_path, fingerprint, navigation)

    app_config.codegen_screens = screens
    # code
    log("💻 生成代码...")
    if app_config.use_cache:
        code_cache_path = Path("result") / app_config.appid / "temp_code.json"
        files = read_cache(code_cache_path, fingerprint)
        if files is not None:
            log("🔍 读取 代码 生成缓存...")
            try:
                from .app_builder_utils import validate_compose_codegen_artifacts
                validate_compose_codegen_artifacts(app_config, files)
                files = validate_generated_project_files(app_config, screens, files, navigation=navigation)
            except ValueError as e:
                log(f"⚠️ 代码缓存不完整，忽略并重新生成: {e}", logging.WARNING)
                files = None
        if files is None:
            files = generate_code(app_config, screens, features, navigation, scheduler)
            code_cache_path = Path("result") / app_config.appid / "temp_code.json"
            write_cache(code_cache_path, fingerprint, files)
    else:
        files = generate_code(app_config, screens, features, navigation, scheduler)
        if app_config.use_cache:
            code_cache_path = Path("result") / app_config.appid / "temp_code.json"
            write_cache(code_cache_path, fingerprint, files)

    # Keep accepted AI output independently of --use-cache for diagnosis/recovery.
    write_file(json.dumps(files, ensure_ascii=False, indent=2),
               app_config.app_output_dir / 'code_generation_output.json')
    files = fix_error_codes(app_config, files)
    files = apply_vertical_scroll_requirements(app_config, files)
    files = apply_splash_layout_requirements(app_config, files, screens)
    files, string_resource_report = externalize_user_facing_strings(app_config, files)
    if string_resource_report.get("resourceCount", 0) > 0:
        log(
            f"🌐 已抽取 {string_resource_report['resourceCount']} 条 UI 文案到资源文件: "
            f"{', '.join(string_resource_report.get('generatedFiles', []))}"
        )

    log("📁 写入项目...")
    create_project_structure(app_config)
    write_files(app_config, files)
    create_extra_components(app_config, navigation, files)
    from .app_builder_utils import normalize_project_r_references
    normalize_project_r_references(app_config)
    if app_config.platform == "compose" and app_config.architecture == "MVVM":
        normalize_compose_screen_viewmodels(app_config.project_dir)
    normalize_route_constants(app_config.project_dir)
    from .common_utils import strip_legacy_app_local_config
    strip_legacy_app_local_config(app_config.project_dir)
    write_screens_manifest(app_config, screens, features, navigation)
    validate_no_hardcoded_ui_strings(app_config)
    from .app_builder_utils import ensure_project_internet_permission
    ensure_project_internet_permission(app_config)

    if app_config.platform == 'compose':
        contract = app_config.app_output_dir / 'ui_binding_manifest.json'
        if contract.is_file():
            (app_config.project_dir / contract.name).write_bytes(contract.read_bytes())
    build_status = "not_requested"
    if app_config.try_build:
        log("🔧 编译修复...")
        success = auto_fix(app_config, scheduler, build_options=build_options)
        build_status = "passed" if success else "failed"
        if not success:
            log("⚠️ 项目未完全修复，可能无法编译")

    if build_status != "failed":
        from .app_builder_utils import validate_written_page_references
        validate_written_page_references(app_config)

    if build_status == 'passed':
        if app_config.platform == 'compose':
            contract = app_config.project_dir / 'ui_binding_manifest.json'
            if contract.is_file():
                (app_config.app_output_dir / contract.name).write_bytes(contract.read_bytes())
        write_screens_manifest(app_config, screens, features, navigation)
    # Finalized describes preserved disk bytes; only passed builds are successful.
    finalize_app_artifact(app_root, build_status=build_status, publication_id=publication_id)
    log(f"✅ 统计: {app_config.llm_provider.get_usage()}")
    if build_status == 'failed':
        raise RuntimeError(f"编译失败，工程和诊断报告已保留: {app_root / 'build_verification_report.json'}")
    if build_status != 'passed':
        log("工程已生成但未验证编译，不上传产物。", logging.WARNING)
        return {'success': False, 'buildStatus': build_status, 'uploadStatus': 'skipped',
                'projectDir': str(app_config.project_dir)}
    log("✅ 编译通过，开始上传工程。")
    from .app_builder_utils import package_app_source_artifact
    upload_zip, package_report = package_app_source_artifact(app_config.app_output_dir)
    log(f"📦 源码 ZIP: {package_report['fileCount']} 个文件，"
        f"{package_report['zipBytes'] / (1024 * 1024):.2f} MB，已排除构建产物与缓存")
    uploaded, error, download_url = upload_file_to_gitlab(
        project_id="1449",
        file=upload_zip,
        repo_file_path=f"{app_config.appid}/{app_config.appid}_{app_config.app_version}_v{app_config.version}.zip"
    )
    if uploaded:
        log("✅ 上传完成！下载地址: %s" % download_url)
    else:
        log("⚠️ 编译通过，但上传失败。", logging.WARNING)
    return {'success': True, 'buildStatus': 'passed',
            'uploadStatus': 'passed' if uploaded else 'failed',
            'downloadUrl': download_url if uploaded else None,
            'projectDir': str(app_config.project_dir)}


def check_input_files(design_dir: Path, appid: str, packagename: str, platform: str) -> Optional[str]:
    """验证输入有效性"""
    if not design_dir.exists() or not design_dir.is_dir():
        return f"{design_dir} 不存在或不是合法的文件夹"
    if not is_valid_java_package_name(packagename):
        return f"{packagename} 不是合法的包名"
    description_path = design_dir / f"{appid.lower()}_description.txt"
    if not description_path.exists():
        return f"{description_path} 不存在"
    platform_path = design_dir / f"platform_{platform}_prompt.txt"
    if not platform_path.exists():
        return f"{platform_path} 不存在"
    if not list(design_dir.glob("*.png")):
        return f"{design_dir} 下没有找到 PNG 设计稿"
    return None


@log_exceptions('Screenshot builder API')
def create(
        design_path: str,
        platform: str,
        appid: str,
        app_version: str,
        appname: str,
        packagename: str,
        architecture: str,
        try_build: bool = True,
        use_cache: bool = False,
        version: str = "1",
        llm: LLM = LLM.openai,
        namespace: Optional[str] = None,
        build_options: Optional[dict] = None,
        repair_agent_backend: str = "openhands",
        execution_mode: str = "parallel",
        llm_workers: int = 3,
        llm_qps: float = 0.5,
        llm_max_attempts: int = 8,
        llm_timeout_seconds: float = 600,
        codegen_mode: str = "auto",
        codegen_batch_size: int = 2
):
    """从UI设计稿截图生成app工程项目"""
    design_path = unquote(design_path or "")
    platform = unquote(platform or "")
    appid = unquote(appid or "")
    appname = unquote(appname or "")
    packagename = unquote(packagename or "")
    namespace = unquote(namespace or "") or packagename
    if not is_valid_java_package_name(namespace):
        raise ValueError(f"{namespace} 不是合法的 namespace")
    architecture = normalize_architecture(unquote(architecture or ""))
    from .app_builder_utils import positive_int, positive_float
    if execution_mode not in {'parallel', 'serial'}:
        raise ValueError('execution_mode must be parallel or serial')
    if codegen_mode not in {'auto', 'single', 'batched'}:
        raise ValueError('codegen_mode must be auto, single or batched')
    llm_workers = positive_int(llm_workers)
    llm_qps = positive_float(llm_qps)
    llm_max_attempts = positive_int(llm_max_attempts)
    llm_timeout_seconds = positive_float(llm_timeout_seconds)
    codegen_batch_size = positive_int(codegen_batch_size)

    design_path = Path(design_path)
    check_result = check_input_files(design_path, appid, packagename, platform)
    if check_result:
        log(check_result, logging.ERROR)
        exit(-1)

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
        llm_provider=llm_provider
    )
    if repair_agent_backend not in {"none", "openhands", "cli"}:
        raise ValueError("repair_agent_backend must be none, openhands or cli")
    for name, value in dict(execution_mode=execution_mode, llm_workers=llm_workers,
                            llm_qps=llm_qps, llm_max_attempts=llm_max_attempts,
                            llm_timeout_seconds=llm_timeout_seconds, codegen_mode=codegen_mode,
                            codegen_batch_size=codegen_batch_size).items():
        setattr(app_config, name, value)
    options = dict(build_options or {})
    if options.get("repair_skill_url"):
        raise ValueError("app_framework_1 uses the bundled local repair skill; remote URLs are unsupported")
    options.setdefault("repair_agent_backend", repair_agent_backend)
    return build_project(app_config, build_options=options)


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
    parser = argparse.ArgumentParser(description="从 UI 设计稿截图生成 app 工程项目")
    parser.add_argument("design_path", help="设计稿目录路径")
    parser.add_argument("--platform", required=True, choices=["compose", "android", "flutter"])
    parser.add_argument("--appid", required=True)
    parser.add_argument("--appname", required=True)
    parser.add_argument("--packagename", required=True, help="应用 applicationId")
    parser.add_argument("--namespace", default=None, help="代码组织包名；为空时使用 --packagename")
    parser.add_argument("--architecture", default="MVVM", type=normalize_architecture,
                        choices=sorted(SUPPORTED_ARCHITECTURES))
    parser.add_argument("--try-build", default=True, type=parse_bool_arg, nargs="?", const=True,
                        help="生成后运行编译检查并默认用 OpenHands 修复失败")
    parser.add_argument("--repair-agent-backend", choices=["openhands", "cli", "none"], default="openhands")
    from .app_builder_utils import positive_int, positive_float
    parser.add_argument('--execution-mode', choices=['parallel', 'serial'], default='parallel')
    parser.add_argument('--llm-workers', type=positive_int, default=3)
    parser.add_argument('--llm-qps', type=positive_float, default=0.5)
    parser.add_argument('--llm-max-attempts', type=positive_int, default=8)
    parser.add_argument('--llm-timeout-seconds', type=positive_float, default=600)
    parser.add_argument('--codegen-mode', choices=['auto', 'single', 'batched'], default='auto')
    parser.add_argument('--codegen-batch-size', type=positive_int, default=2)
    parser.add_argument("--repair-agent-command", default=None)
    parser.add_argument("--repair-skill-dir", default=None)
    parser.add_argument("--repair-skill-url", default=None, help="已停用：仅支持本目录打包的本地 repair skill")
    parser.add_argument("--repair-agent-python", default=None)
    parser.add_argument("--repair-agent-max-iterations", type=int, default=20)
    parser.add_argument("--max-fix-rounds", type=int, default=2)
    parser.add_argument("--max-agent-rounds", type=int, default=2)
    parser.add_argument("--build-timeout-seconds", type=int, default=600)
    parser.add_argument("--repair-agent-timeout-seconds", type=int, default=300)
    parser.add_argument("--repair-time-budget-seconds", type=int, default=1200)
    parser.add_argument("--build-command", default=None)
    parser.add_argument("--use-cache", default=False, type=parse_bool_arg)
    parser.add_argument("--version", default="1")
    parser.add_argument("--llm", default=LLM.openai.value, choices=[item.value for item in LLM])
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
        execution_mode=args.execution_mode,
        llm_workers=args.llm_workers,
        llm_qps=args.llm_qps,
        llm_max_attempts=args.llm_max_attempts,
        llm_timeout_seconds=args.llm_timeout_seconds,
        codegen_mode=args.codegen_mode,
        codegen_batch_size=args.codegen_batch_size,
        build_options={name: getattr(args, name) for name in (
            "repair_agent_command", "repair_skill_dir", "repair_skill_url",
            "repair_agent_python", "repair_agent_max_iterations", "max_fix_rounds", "max_agent_rounds",
            "build_timeout_seconds", "repair_agent_timeout_seconds", "repair_time_budget_seconds", "build_command")},
    )

    if result and not result.get("success"):
        raise SystemExit(1)


if __name__ == "__main__":
    main()
