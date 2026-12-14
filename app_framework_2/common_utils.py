
# Support direct execution while keeping every project import package-local.
if __package__ in (None, ''):
    import sys as _package_sys
    from pathlib import Path as _PackagePath
    _package_sys.path.insert(0, str(_PackagePath(__file__).resolve().parent.parent))
    __package__ = 'app_framework_2'
    _package_sys.modules.setdefault(__package__ + '.' + _PackagePath(__file__).stem,
                                    _package_sys.modules[__name__])

import io
import os
import hashlib
import uuid
import ast
import json
import re
import shutil
import zipfile
from datetime import datetime
from pathlib import Path
from typing import Dict, Optional

from .app_config import AppConfig
from .log_utils import log


def normalize_splash_layout_files(files, screens, platform, *, issues=None):
    """One metadata-scoped dispatch for builder replay and verified copies.

    A start route alone is not a splash (it can be login/home). Require splash
    intent and a logo role, then exact conventional page source identity; do not
    match shared components or guess arbitrary entry/root ownership.
    """
    issues = issues if issues is not None else []
    from .android_utils import normalize_android_splash_layout
    from .compose_utils import normalize_compose_splash_layout
    from .flutter_utils import normalize_flutter_splash_layout
    normalize = {'android': normalize_android_splash_layout, 'compose': normalize_compose_splash_layout,
                 'flutter': normalize_flutter_splash_layout}.get(platform)
    if normalize is None:
        return files
    names = []
    for screen in screens or []:
        intent = json.dumps({k: screen.get(k) for k in ('name', 'baseLayout', 'states', 'layoutRequirements')}, ensure_ascii=False).lower()
        logos = [c for c in screen.get('components', []) if c.get('visualRole') == 'logo']
        if logos and re.search(r'\bsplash\b|\bstartup\b|启动页|启动展示', intent):
            names.append(str(screen.get('name', '')))
    matched = set()
    for file in files:
        path = Path(str(file.get('path', '')))
        stem = re.sub(r'[^a-z0-9]', '', path.stem.lower())
        selected = [name for name in names if stem in {re.sub(r'[^a-z0-9]', '', name.lower()) + suffix for suffix in ('', 'screen', 'page', 'activity', 'fragment')}]
        extension = '.xml' if platform == 'android' else '.kt' if platform == 'compose' else '.dart'
        if selected and path.suffix == extension:
            matched.update(selected)
            local = []
            file['content'] = normalize(file.get('content', ''), is_splash=True, issues=local)
            issues.extend(dict(issue, path=str(path)) for issue in local)
    for name in sorted(set(names) - matched):
        issues.append({'platform': platform, 'screen': name, 'reason': 'splash page source identity unresolved; no layout guessed'})
    return files


def validate_input_path(value, option: str, *, kind: str = "file", required: bool = False) -> Optional[Path]:
    """Read-only local input gate; outputs and remote URLs are not input paths."""
    if value is None or (isinstance(value, str) and not value.strip()):
        if required:
            raise ValueError(f"{option} is required")
        return None
    path = Path(value)
    if not path.exists():
        raise FileNotFoundError(f"{option} input path not found: {path}")
    if kind == "directory" and not path.is_dir():
        raise NotADirectoryError(f"{option} input must be a directory: {path}")
    if kind == "file" and not path.is_file():
        raise IsADirectoryError(f"{option} input must be a file: {path}")
    return path


def resolve_app_input_path(appid: Optional[str], output_base: Path,
                           app_input: Optional[str]) -> Path:
    """Resolve APP base/<appid>; validate supplied base and actual artifact."""
    if not appid:
        raise ValueError("--appid is required to resolve app input paths")
    base = validate_input_path(app_input, "--app-input", kind="directory")
    if base is None:
        return Path(output_base) / appid
    artifact = validate_input_path(base / appid, "--app-input/<appid>", kind="directory", required=True)
    assert artifact is not None
    return artifact


def resolve_api_input_path(appid: Optional[str], output_base: Path,
                           api_input: Optional[str]) -> Optional[Path]:
    """Resolve explicit SDK base/<appid>; only omitted/empty input disables API."""
    if not appid:
        raise ValueError("--appid is required to resolve api input paths")
    base = validate_input_path(api_input, "--api-input", kind="directory")
    if base is None:
        return None
    return validate_input_path(base / appid, "--api-input/<appid>", kind="directory", required=True)


RISK_CONTROL_FEATURES = ("applist", "device", "sms")


def download_task_artifact(url: str, target_file: Path, *, admin_base, record_id, job_log_id, token, http_get=None) -> None:
    """Send task credentials only to this dispatcher's admin download endpoint."""
    from urllib.parse import urlsplit, urlunsplit, parse_qsl, urlencode
    context = {"record_id": record_id, "job_log_id": job_log_id, "token": token}
    if http_get is None:
        import requests
        http_get = requests.get
    parsed, admin = urlsplit(url), urlsplit(admin_base)
    endpoint = admin.path.rstrip("/") + "/aisolution/downloadTaskGenerateRecord"
    headers = {}
    if parsed.path == endpoint and parsed.netloc == admin.netloc and parsed.scheme == admin.scheme:
        if not context.get("token"):
            raise RuntimeError("Task download credentials are missing; recreate the integration task")
        query = dict(parse_qsl(parsed.query))
        query["recordId"] = context["record_id"]
        url = urlunsplit((parsed.scheme, parsed.netloc, parsed.path, urlencode(query), ""))
        headers = {"XXL_JOB_LOG_ID": context["job_log_id"], "X-Task-Download-Token": context["token"]}
    target_file.parent.mkdir(parents=True, exist_ok=True)
    response = None
    try:
        response = http_get(url, headers=headers, stream=True, timeout=(15, 120), allow_redirects=False)
        if 300 <= response.status_code < 400:
            raise RuntimeError("Artifact download redirected; authentication or download URL is invalid")
        response.raise_for_status()
        if "text/html" in response.headers.get("Content-Type", "").lower():
            raise RuntimeError("Artifact download returned HTML instead of an archive")
        with target_file.open("wb") as output:
            for chunk in response.iter_content(chunk_size=65536):
                if chunk:
                    output.write(chunk)
    except Exception:
        target_file.unlink(missing_ok=True)
        raise
    finally:
        if response is not None:
            response.close()


def is_http_url(value) -> bool:
    """Recognize HTTP(S) artifact locations without treating local paths as URLs."""
    return isinstance(value, str) and value.lower().startswith(("http://", "https://"))


APP_ARTIFACT_MANIFEST = "app_artifact_manifest.json"
APP_ARTIFACT_EXCLUDED_DIRS = frozenset({"build", ".git", ".dart_tool", ".gradle", "__pycache__", ".idea", "secrets", "__MACOSX"})
APP_ARTIFACT_EXCLUDED_FILES = frozenset({APP_ARTIFACT_MANIFEST, "local.properties", "key.properties", ".env", ".DS_Store"})


def _artifact_excluded(name: str) -> bool:
    return (name in APP_ARTIFACT_EXCLUDED_DIRS or name in APP_ARTIFACT_EXCLUDED_FILES
            or name.startswith(".env.") or name.endswith((".jks", ".keystore", ".pem", ".key"))
            or name.startswith((".app-artifact-", "._")))


def _artifact_path_excluded(relative: Path) -> bool:
    """Apply one ownership policy to hashing, copying and old manifest entries."""
    parts = Path(relative).parts
    # Legacy binding analysis unpacked RC inputs here after publication. This
    # root sidecar cache is not app source; same-named project folders still are.
    # HTML page statistics are optional builder2 diagnostics, not app source.
    # Ignore the root file, including entries in previously finalized manifests.
    return parts == ("page_statistics.json",) or (bool(parts) and parts[0] == "risk_control_input") or any(
        _artifact_excluded(part) for part in parts)


def app_artifact_hashes(root: Path) -> Dict[str, str]:
    """Hash the safe disk artifact, including source, declarations and lockfiles."""
    root = Path(root)
    if not root.is_dir():
        raise FileNotFoundError(f"App output directory not found: {root}")
    files = {}
    for directory, names, filenames in os.walk(root, followlinks=False):
        relative_dir = Path(directory).relative_to(root)
        names[:] = sorted(name for name in names if not _artifact_path_excluded(relative_dir / name))
        for name in names + sorted(filenames):
            if _artifact_path_excluded(relative_dir / name):
                continue
            path = Path(directory) / name
            if path.is_symlink():
                raise ValueError(f"App artifact cannot contain symlinks: {path.relative_to(root)}")
            if path.is_file():
                digest = hashlib.sha256()
                with path.open("rb") as source:
                    for chunk in iter(lambda: source.read(1024 * 1024), b""):
                        digest.update(chunk)
                files[path.relative_to(root).as_posix()] = digest.hexdigest()
    return dict(sorted(files.items()))


def _write_app_artifact_manifest(root: Path, manifest: Dict) -> None:
    temporary = root / (".app-artifact-" + uuid.uuid4().hex)
    try:
        temporary.write_text(json.dumps(manifest, indent=2, sort_keys=True), encoding="utf-8")
        temporary.replace(root / APP_ARTIFACT_MANIFEST)
    finally:
        temporary.unlink(missing_ok=True)


def begin_app_artifact(root: Path) -> str:
    """Invalidate the previous publication before any generation writes/cleanup."""
    root = Path(root)
    root.mkdir(parents=True, exist_ok=True)
    publication_id = uuid.uuid4().hex
    _write_app_artifact_manifest(root, {"schemaVersion": 1, "status": "generating", "publicationId": publication_id})
    return publication_id


def finalize_app_artifact(root: Path, *, build_status: str, publication_id: str) -> Dict:
    """Publish final disk bytes only after repairs; final does not mean compiled."""
    root = Path(root)
    marker = json.loads((root / APP_ARTIFACT_MANIFEST).read_text(encoding="utf-8"))
    if marker.get("status") != "generating" or marker.get("publicationId") != publication_id:
        raise ValueError("App artifact publication changed during generation")
    manifest = {"schemaVersion": 1, "status": "finalized", "publicationId": publication_id,
                "buildStatus": build_status, "files": app_artifact_hashes(root)}
    if json.loads((root / APP_ARTIFACT_MANIFEST).read_text(encoding="utf-8")) != marker:
        raise ValueError("App artifact publication changed during finalization")
    _write_app_artifact_manifest(root, manifest)
    return manifest


def _assert_app_artifact_hashes(marker: Dict, actual: Dict[str, str]) -> None:
    """Compare builder bytes while respecting analysis-sidecar ownership."""
    sidecars = {"app_api_bindings.json"}
    published = marker.get("files")
    actual_builder = {key: value for key, value in actual.items() if key not in sidecars}
    declared_builder = ({key: value for key, value in published.items()
                         if key not in sidecars and not _artifact_path_excluded(Path(key))}
                        if isinstance(published, dict) else None)
    if declared_builder != actual_builder:
        added = sorted(actual_builder.keys() - (declared_builder or {}).keys())
        removed = sorted((declared_builder or {}).keys() - actual_builder.keys())
        changed = sorted(key for key in actual_builder.keys() & (declared_builder or {}).keys()
                         if actual_builder[key] != (declared_builder or {})[key])
        raise ValueError(f"Finalized app artifact hash mismatch: added={added}, removed={removed}, changed={changed}")




def verified_copy_app_artifact(source: Path, destination: Path) -> Dict:
    """Validate publication and copied bytes before integration edits any sources."""
    source, destination = Path(source).resolve(), Path(destination).resolve()
    if source == destination or source in destination.parents or destination in source.parents:
        raise ValueError("App artifact source and destination paths overlap")
    marker_path = source / APP_ARTIFACT_MANIFEST
    marker_bytes = marker_path.read_bytes() if marker_path.exists() else None
    marker = json.loads(marker_bytes) if marker_bytes is not None else None
    if marker_bytes is not None and (not isinstance(marker, dict) or marker.get("schemaVersion") != 1 or marker.get("status") != "finalized"):
        raise ValueError("App artifact is not finalized (in-progress or invalid publication)")
    expected = app_artifact_hashes(source)
    if marker is not None:
        # Binding analysis runs after builder publication and owns this root
        # sidecar. It is copied/verified below, but is not builder source output.
        _assert_app_artifact_hashes(marker, expected)
    if destination.exists():
        if destination.is_dir():
            shutil.rmtree(destination)
        else:
            destination.unlink()
    destination.parent.mkdir(parents=True, exist_ok=True)
    shutil.copytree(source, destination, ignore=lambda directory, names: [
        name for name in names if _artifact_path_excluded(Path(directory).relative_to(source) / name)])
    if marker_bytes is not None:
        (destination / APP_ARTIFACT_MANIFEST).write_bytes(marker_bytes)
    if app_artifact_hashes(destination) != expected:
        raise ValueError("Copied app artifact hash mismatch")
    current_marker = marker_path.read_bytes() if marker_path.exists() else None
    if current_marker != marker_bytes or app_artifact_hashes(source) != expected:
        raise ValueError("App artifact changed during copy")
    return {"status": "verified", "mode": "finalized_manifest" if marker else "legacy_snapshot",
            "publicationId": marker.get("publicationId") if marker else None,
            "buildStatus": marker.get("buildStatus") if marker else "unknown", "files": expected,
            "fileCount": len(expected)}


def normalize_kotlin_sdk_logging_references(code: str) -> str:
    """Canonical Python-generated SDK logging ownership and legacy body call."""
    package = re.search(r"(?m)^package\s+([\w.]+)", code)
    if not package:
        return code
    root = package.group(1)
    for name in ("SdkApiLogger", "SdkApiLoggingConfig", "SdkApiLoggingLevel"):
        code = code.replace(f"import {root}.generated.{name}", f"import {root}.{name}")
    if "class SdkApiClient" in code:
        # Legacy three-argument logger carries logical data; retain it in the
        # canonical data logger when a network logger already follows.
        code = re.sub(
            r"(?m)^([ \t]*)logRequest\(api,\s*headers,\s*(\w+)\)(?=\s*\n\s*apiLogger\.logNetworkRequest\()",
            r"\1apiLogger.logRequestData(api, \2)", code)
        # Migrate the known exchange logger only when no custom implementation
        # remains. Preserve logical data and the exact final wire request.
        if not re.search(r"\bfun\s+logRequest\s*\(", code):
            legacy = re.search(r"(?m)^([ \t]*)logRequest\(api,\s*headers,\s*(decodeUtf8\(\w+\)|\w+)\)\s*$", code)
            request = re.search(r"transport\.execute\(HttpRequest\(([^,\n]+),\s*headers,\s*(\w+)\)\)", code)
            if legacy and request:
                indent, value = legacy[1], legacy[2]
                replacement = f"{indent}apiLogger.logRequestData(api, {value})"
                if "apiLogger.logNetworkRequest(" not in code:
                    replacement += f"\n{indent}apiLogger.logNetworkRequest(api, {request[1]}, headers, {request[2]})"
                code = code[:legacy.start()] + replacement + code[legacy.end():]
        # A previous unwrap patch inserted a premature return before the
        # existing business-code check. Preserve the later validated return.
        code = re.sub(
            r"(?m)^[ \t]*return responseDecoder\(dataValue\)\s*\n(?=[ \t]*val baseResponse = BaseResponse\(code, msg, dataValue\))",
            "", code)
        # Only migrate a decoded byte variable directly produced by decrypt.
        decoded = re.findall(r"\bval\s+(\w+)\s*=\s*cryptoPipeline\.decrypt\(", code)
        for variable in decoded:
            code = re.sub(rf"(?m)^(\s*)logResponseBody\(api,\s*{re.escape(variable)}\)",
                          rf"\1apiLogger.logDecodedResponseBody(api, {variable})", code)
        # This obsolete combined logger is equivalent only when DATA logging
        # already owns the same value immediately before preparation.
        code = re.sub(
            r"(?m)(^[ \t]*apiLogger\.logRequestData\(api,\s*(?P<value>\w+)\)\s*\n"
            r"[ \t]*val\s+(?P<prepared>\w+)\s*=\s*prepareRequest\(api,\s*(?P=value)\)\s*\n)"
            r"(?P<indent>[ \t]*)logRequest\(api,\s*(?P=prepared)\.headers,\s*(?P=value),\s*(?P=prepared)\.body\)",
            lambda match: match.group(1) + match.group('indent')
            + f"apiLogger.logNetworkRequest(api, resolveUrl(api.obfuscatedUri), {match.group('prepared')}.headers, {match.group('prepared')}.body)",
            code,
        )
    return code


def normalize_kotlin_sdk_request_headers_contract(code: str) -> str:
    """Keep the Python-owned linked-map helper compatible with SDK consumers."""
    if "class SdkApiClient" not in code or "sessionRequestHeadersProvider" not in code:
        return code
    return re.sub(
        r"(private\s+fun\s+mergeRequestHeaders\(defaults:\s*Map<String,\s*String>\):\s*)"
        r"MutableMap<String,\s*String>(\s*\{\s*val\s+headers\s*=\s*linkedMapOf<String,\s*String>\(\))",
        r"\1LinkedHashMap<String, String>\2", code,
    )


def match_app_country(appid: str, countries) -> Optional[str]:
    _, separator, country = appid.strip().lower().partition("-")
    while separator:
        if country in countries:
            return country
        _, separator, country = country.partition("-")
    return None


def bundled_country_calling_code(appid: str) -> str:
    """Resolve the longest configured country suffix, as in SDK language selection."""
    path = Path(__file__).resolve().parent / "resources" / "country_config.json"
    try:
        countries = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError) as error:
        raise ValueError(f"Cannot read {path} for appid {appid!r}: {error}") from error
    if not isinstance(countries, dict):
        raise ValueError(f"Expected a country mapping in {path} for appid {appid!r}")

    country = match_app_country(appid, countries)
    if country is None:
        raise ValueError(f"Missing countryDialCode: no country suffix for appid {appid!r} matches {path}")
    entry = countries[country]
    calling_code = entry.get("calling_code") if isinstance(entry, dict) else None
    if not isinstance(calling_code, str) or not re.fullmatch(r"[1-9][0-9]{0,2}", calling_code):
        raise ValueError(f"Missing or invalid calling_code for country {country!r}, appid {appid!r}, in {path}")
    return calling_code


def read_app_local_config(source: Optional[Path] = None, *, values: Optional[Dict] = None,
                          required_country_dial_code: bool = False, appid: Optional[str] = None,
                          phone_country_code: Optional[str] = None) -> Dict:
    """Resolve the calling code at generation time from explicit values or the bundled resource."""
    label = str(source) if source is not None else "localConfig"
    if values is not None:
        config = values
    elif source is not None and source.exists():
        try:
            config = json.loads(source.read_text(encoding="utf-8"))
        except (ValueError, UnicodeError) as error:
            raise ValueError(f"Invalid app local configuration JSON: {label}") from error
    else:
        config = {}
    if not isinstance(config, dict):
        raise ValueError(f"App local configuration must be a JSON object: {label}")
    dial_code = config.get("countryDialCode")
    if isinstance(dial_code, str) and re.fullmatch(r"[1-9][0-9]{0,2}", dial_code):
        return {"countryDialCode": dial_code}
    if isinstance(phone_country_code, str):
        dial_code = phone_country_code.strip().removeprefix("+")
        if re.fullmatch(r"[1-9][0-9]{0,2}", dial_code):
            return {"countryDialCode": dial_code}
    if appid is not None:
        return {"countryDialCode": bundled_country_calling_code(appid)}
    if "countryDialCode" in config:
        raise ValueError(f"Invalid countryDialCode in {label}; use a string without '+'")
    if required_country_dial_code:
        raise ValueError(f"Missing required localConfig.countryDialCode in {label}")
    return {}


def strip_legacy_app_local_config(project_dir: Path) -> None:
    """Remove only obsolete generated configuration assets (Android and Flutter)."""
    roots = [project_dir / "app/src", project_dir / "android/app/src", project_dir / "assets"]
    for root in roots:
        for path in root.rglob("app_local_config.json") if root.exists() else []:
            if root.name == "assets" or "assets" in path.relative_to(root).parts:
                path.unlink()


def is_valid_java_package_name(package_name: str) -> bool:
    """检测包名是否合法"""
    java_keywords = {
        "abstract", "assert", "boolean", "break", "byte", "case", "catch", "char", "class",
        "const", "continue", "default", "do", "double", "else", "enum", "extends", "final",
        "finally", "float", "for", "goto", "if", "implements", "import", "instanceof", "int",
        "interface", "long", "native", "new", "package", "private", "protected", "public",
        "return", "short", "static", "strictfp", "super", "switch", "synchronized", "this",
        "throw", "throws", "transient", "try", "void", "volatile", "while"
    }

    # 检查基本格式
    if not re.fullmatch(r"^[a-zA-Z_][a-zA-Z0-9_]*(\.[a-zA-Z_][a-zA-Z0-9_]*)*$", package_name):
        return False

    # 检查每一部分是否java关键字
    parts = package_name.split(".")
    for part in parts:
        if part in java_keywords:
            return False

    return True


def route_constant_name(name: str, language: str) -> str:
    """Kotlin/Java constants use UPPER_SNAKE_CASE; Dart uses lowerCamelCase."""
    separated = re.sub(r"([A-Z]+)([A-Z][a-z])", r"\1_\2", name)
    separated = re.sub(r"([a-z0-9])([A-Z])", r"\1_\2", separated)
    words = [word.lower() for word in re.split(r"[^A-Za-z0-9]+", separated) if word]
    if not words:
        raise ValueError("Empty route constant name")
    if language.lower() in {"kotlin", "java"}:
        return "_".join(words).upper()
    if language.lower() == "dart":
        return words[0] + "".join(word.capitalize() for word in words[1:])
    raise ValueError(f"Unsupported route language: {language}")


def normalize_route_constants(project_dir: Path) -> list:
    """Normalize Routes/AppRoutes declarations and qualified references together."""
    roots = [project_dir / "app/src/main/java", project_dir / "app/src/main/kotlin", project_dir / "lib"]
    files = [path for root in roots for path in root.rglob("*") if path.suffix in {".kt", ".java", ".dart"}]
    originals = {path: path.read_text(encoding="utf-8") for path in files}
    pending = dict(originals)
    for path, source in originals.items():
        if path.stem not in {"Routes", "AppRoutes", "routes", "app_routes"}:
            continue
        language = {".kt": "kotlin", ".java": "java", ".dart": "dart"}[path.suffix]
        pattern = {"kotlin": r"\bconst\s+val\s+(\w+)",
                   "java": r"\bstatic\s+final\s+String\s+(\w+)",
                   "dart": r"\b(?:static\s+)?const\s+(?:String\s+)?(\w+)\s*="}[language]
        names = [match.group(1) for match in re.finditer(pattern, source)]
        normalized = [route_constant_name(name, language) for name in names]
        if len(set(normalized)) != len(normalized):
            raise ValueError(f"Route constant normalization collision: {path}")
        owner = re.search(r"\b(?:object|class)\s+(\w+)", source)
        for old, new in zip(names, normalized):
            if old == new:
                continue
            tokens = r'"(?:\\.|[^"\\])*"|\'(?:\\.|[^\'\\])*\'|//[^\n]*|/\*[\s\S]*?\*/|\b' + re.escape(old) + r'\b'
            pending[path] = re.sub(tokens, lambda match: new if match.group() == old else match.group(), pending[path])
            if owner:
                for target in files:
                    pending[target] = re.sub(r"\b" + re.escape(owner.group(1)) + r"\." + re.escape(old) + r"\b",
                                             owner.group(1) + "." + new, pending[target])
    changed = []
    for path, source in pending.items():
        if source != originals[path]:
            path.write_text(source, encoding="utf-8")
            changed.append(str(path))
    return changed


def package_to_path(package: str) -> Path:
    """将包名/命名空间转换为路径"""
    return Path(*package.split("."))


def snake_case_to_camel_case(text: str) -> str:
    """将下划线命名法转换为骆驼命名法"""
    if not text:
        return ""
    words = text.split("_")
    first_word = words[0].lower()
    capitalized_rest = [word.capitalize() for word in words[1:]]
    return first_word + "".join(capitalized_rest)


def camel_case_to_snake_case(text: str) -> str:
    """将骆驼命名法转换为下划线命名法"""
    if not text:
        return ""
    pattern = re.compile(r"(?<=[a-z])(?=[A-Z])|(?<=[A-Z])(?=[A-Z][a-z])")
    snake = pattern.sub("_", text).lower()
    return snake


def clean_markdown(text: str) -> str:
    """清理AI生成的markdown"""
    if not text:
        return ""
    text = re.sub(r"```[a-zA-Z]*", "", text)
    text = text.replace("```", "")
    return text.strip()


def extract_json(text: str) -> str:
    """提取完整 JSON，忽略字符串内部的括号。"""

    text = clean_markdown(text).strip()

    # 找第一个JSON起点
    start = None
    for i, ch in enumerate(text):
        if ch in ["{", "["]:
            start = i
            break

    if start is None:
        return text

    # 用栈匹配括号；源码内容会包含大量 { } [ ]，必须跳过 JSON 字符串内部字符。
    stack = []
    in_string = False
    escaped = False
    for i in range(start, len(text)):
        ch = text[i]

        if in_string:
            if escaped:
                escaped = False
            elif ch == "\\":
                escaped = True
            elif ch == '"':
                in_string = False
            continue

        if ch == '"':
            in_string = True
            continue

        if ch in ["{", "["]:
            stack.append(ch)
        elif ch in ["}", "]"]:
            if not stack:
                continue

            last = stack.pop()

            # 校验括号匹配
            if (last == "{" and ch != "}") or (last == "[" and ch != "]"):
                continue

            # 栈空 找到完整 JSON
            if not stack:
                json_str = text[start:i + 1]
                return json_str

    return text


def escape_raw_control_chars_in_json_strings(text: str) -> str:
    """修复模型偶尔在 JSON 字符串中输出的原始换行/制表符。"""
    out = []
    in_string = False
    escaped = False
    for ch in text:
        if in_string:
            if escaped:
                out.append(ch)
                escaped = False
                continue
            if ch == "\\":
                out.append(ch)
                escaped = True
                continue
            if ch == '"':
                out.append(ch)
                in_string = False
                continue
            if ch == "\n":
                out.append("\\n")
                continue
            if ch == "\r":
                out.append("\\r")
                continue
            if ch == "\t":
                out.append("\\t")
                continue
            out.append(ch)
            continue

        out.append(ch)
        if ch == '"':
            in_string = True
    return "".join(out)


def safe_json(text: str):
    text = text.strip()
    try:
        return json.loads(text)
    except json.JSONDecodeError as first_error:
        try:
            return json.loads(escape_raw_control_chars_in_json_strings(text))
        except json.JSONDecodeError:
            pass

        # 仅兼容简单 Python 字面量风格；不要全局替换单引号，否则会破坏 Dart/Kotlin 代码。
        if '"' not in text and "'" in text:
            try:
                return ast.literal_eval(text)
            except (SyntaxError, ValueError):
                pass
        raise first_error


def write_file(data: str, save_path: Path):
    """保存文件"""
    save_path.parent.mkdir(parents=True, exist_ok=True)
    save_path.write_text(data, encoding="utf-8")


def clear_folder(dir_path: Path, *, preserve=()):
    """清空文件夹，可保留生成状态标记。"""
    for item in dir_path.iterdir():
        if item.name in preserve:
            continue
        if item.is_file() or item.is_symlink():
            try:
                item.unlink()
            except FileNotFoundError:
                pass
        elif item.is_dir():
            shutil.rmtree(item, ignore_errors=True)


def cleanup_kotlin_syntax(code: str) -> str:
    """Kotlin语法清洗"""
    code = re.sub(r",\s*,", ",", code)
    code = re.sub(r"\(\s*,", "(", code)
    code = re.sub(r",\s*\)", ")", code)

    return code


def ensure_project_internet_permission(project_dir, platform):
    """Retain the template's basic permission after generated/cache/repair writes."""
    import xml.etree.ElementTree as ET

    relative = ('android/app/src/main/AndroidManifest.xml' if platform == 'flutter'
                else 'app/src/main/AndroidManifest.xml')
    manifest = Path(project_dir) / relative
    if not manifest.is_file():
        return False
    content = manifest.read_text(encoding='utf-8')
    root = ET.fromstring(content)
    android = '{http://schemas.android.com/apk/res/android}'
    tools = '{http://schemas.android.com/tools}'
    permissions = [node for node in root.findall('uses-permission')
                   if node.get(android + 'name') == 'android.permission.INTERNET']
    if permissions and all(node.get(android + 'maxSdkVersion') is None and
                           node.get(tools + 'node') not in ('remove', 'removeAll') for node in permissions):
        return False
    if permissions:
        def normalize(match):
            tag = match.group()
            if not re.search(r'\b[\w.-]+:name\s*=\s*["\']android\.permission\.INTERNET["\']', tag):
                return tag
            tag = re.sub(r'\s+[\w.-]+:maxSdkVersion\s*=\s*(["\']).*?\1', '', tag)
            return re.sub(r'\s+[\w.-]+:node\s*=\s*(["\'])(?:remove|removeAll)\1', '', tag)
        updated = re.sub(r'<uses-permission\b[^>]*>', normalize, content)
    else:
        opening = re.search(r'<manifest\b[^>]*>', content)
        if opening is None:
            raise ValueError(f'Invalid application manifest: {manifest}')
        tag = opening.group()
        empty = tag.endswith('/>')
        tag = tag[:-2] + '>' if empty else tag
        if not re.search(r'\bxmlns:android\s*=', tag):
            tag = tag[:-1] + ' xmlns:android="http://schemas.android.com/apk/res/android">'
        permission = '\n    <uses-permission android:name="android.permission.INTERNET" />\n'
        updated = content[:opening.start()] + tag + permission + ('</manifest>' if empty else '') + content[opening.end():]
    ET.fromstring(updated)
    manifest.write_text(updated, encoding='utf-8')
    return updated != content


def create_android_manifest(app_config: AppConfig):
    """创建清单文件"""
    app_root = app_config.project_dir
    if not app_root.exists():
        app_root.mkdir(parents=True, exist_ok=True)

    path = app_root / "app/src/main"
    if not path.exists():
        path.mkdir(parents=True, exist_ok=True)

    manifest_path = Path(__file__).resolve().parent / "template" / "AndroidManifest.xml"
    manifest_content = manifest_path.read_text(encoding="utf-8")
    manifest_content = manifest_content.replace("{APP_NAME}", app_config.appname)
    (path / "AndroidManifest.xml").write_text(manifest_content, encoding="utf-8")


def create_app_class(app_config: AppConfig):
    """创建应用入口类文件"""
    app_root = app_config.project_dir
    if not app_root.exists():
        app_root.mkdir(parents=True, exist_ok=True)

    path = app_root / "app/src/main/java" / package_to_path(app_config.namespace)
    if not path.exists():
        path.mkdir(parents=True, exist_ok=True)

    from .android_utils import android_source_language
    if getattr(app_config, 'platform', '') == 'android' and android_source_language(app_config) == 'java':
        app_class = path / f"{app_config.appname}App.java"
        app_class.write_text(f'package {app_config.namespace};\n\npublic class {app_config.appname}App extends android.app.Application {{\n    @Override public void onCreate() {{ super.onCreate(); }}\n}}\n', encoding='utf-8')
        return
    app_class = path / f"{app_config.appname}App.kt"
    app_path = Path(__file__).resolve().parent / "template" / "App.kt"
    app_class_content = app_path.read_text(encoding="utf-8")
    app_class_content = app_class_content.replace("{APP_NAME}", app_config.appname).replace("{PACKAGE_NAME}",
                                                                                            app_config.namespace)
    app_class.write_text(app_class_content, encoding="utf-8")


def create_values(app_config: AppConfig):
    """创建基础资源文件"""
    values = app_config.project_dir / "app/src/main/res/values"
    values.mkdir(parents=True, exist_ok=True)
    from .android_app_identity import ensure_android_app_name
    ensure_android_app_name(app_config)
    write_file("""
<?xml version="1.0" encoding="utf-8"?>
<resources>
    <color name="purple_500">#6200EE</color>
</resources>
""".strip(), values / "colors.xml")

    values_night = app_config.project_dir / "app/src/main/res/values-night"
    values_night.mkdir(parents=True, exist_ok=True)
    if app_config.platform == "compose":
        write_file(f"""
<?xml version="1.0" encoding="utf-8"?>
<resources>
    <style name="Theme.{app_config.appname}" parent="android:Theme.Material.Light.NoActionBar" />
</resources>
""".strip(), values / "themes.xml")
        write_file(f"""
<?xml version="1.0" encoding="utf-8"?>
<resources>
    <style name="Theme.{app_config.appname}" parent="android:Theme.Material.Light.NoActionBar"/>
</resources>
""".strip(), values_night / "themes.xml")
    elif app_config.platform == "android":
        write_file(f"""
<?xml version="1.0" encoding="utf-8"?>
<resources>
    <style name="Theme.{app_config.appname}" parent="Theme.MaterialComponents.DayNight.NoActionBar" />
</resources>
""".strip(), values / "themes.xml")
        write_file(f"""
<?xml version="1.0" encoding="utf-8"?>
<resources>
    <style name="Theme.{app_config.appname}" parent="Theme.MaterialComponents.DayNight.NoActionBar"/>
</resources>
""".strip(), values_night / "themes.xml")


def create_drawable(app_config: AppConfig):
    """创建基础drawable"""
    drawable = app_config.project_dir / "app/src/main/res/drawable"
    drawable.mkdir(parents=True, exist_ok=True)
    write_file("""
<vector xmlns:android="http://schemas.android.com/apk/res/android"
    android:width="108dp"
    android:height="108dp"
    android:viewportWidth="108"
    android:viewportHeight="108"/>
""".strip(), drawable / "ic_launcher_background.xml")


def create_mipmap(app_config: AppConfig):
    """创建基础mipmap"""
    mipmap = app_config.project_dir / "app/src/main/res/mipmap-anydpi-v26"
    mipmap.mkdir(parents=True, exist_ok=True)
    write_file("""
<adaptive-icon xmlns:android="http://schemas.android.com/apk/res/android">
    <background android:drawable="@drawable/ic_launcher_background"/>
    <foreground android:drawable="@drawable/ic_launcher_background"/>
</adaptive-icon>
""".strip(), mipmap / "ic_launcher.xml")
    write_file("""
<adaptive-icon xmlns:android="http://schemas.android.com/apk/res/android">
    <background android:drawable="@drawable/ic_launcher_background"/>
    <foreground android:drawable="@drawable/ic_launcher_background"/>
</adaptive-icon>
""".strip(), mipmap / "ic_launcher_round.xml")


def create_xml(app_config: AppConfig):
    """创建xml资源"""
    xml = app_config.project_dir / "app/src/main/res/xml"
    xml.mkdir(parents=True, exist_ok=True)
    write_file("""<?xml version="1.0" encoding="utf-8"?><full-backup-content />""", xml / "backup_rules.xml")
    write_file("""<?xml version="1.0" encoding="utf-8"?><data-extraction-rules><cloud-backup /></data-extraction-rules>""", xml / "data_extraction_rules.xml")




def zip_dir_to_bytes(dir_path: Path) -> bytes:
    """打包压缩本地文件夹为zip，并返回文件的字节数组"""
    if not dir_path.exists() or not dir_path.is_dir():
        return b""

    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, "w", zipfile.ZIP_DEFLATED) as zf:
        for file_path in dir_path.rglob("*"):
            if file_path.is_file():
                # 保留原文件夹作为zip根目录
                arcname = file_path.relative_to(dir_path.parent)
                zf.write(file_path, arcname=arcname)

    return buffer.getvalue()









def escape_kotlin_string(value: str) -> str:
    return str(value).replace("\\", "\\\\").replace('"', '\\"')

