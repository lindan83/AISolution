# -*- coding: UTF-8 -*-

import os
import sys
import json
import hashlib
import logging
import re
import shlex
import importlib
import shutil
import tempfile
import zipfile
from pathlib import Path
from typing import Any, Optional
from urllib.parse import urlsplit, urlunsplit, parse_qsl, urlencode, unquote_plus

import requests

DESIRED_PYTHON = "/usr/local/bin/python3.12"

if sys.executable != DESIRED_PYTHON:
    # 用目标版本的 Python 重新运行当前脚本，并传递原来的所有参数
    os.execv(DESIRED_PYTHON, [DESIRED_PYTHON] + sys.argv)
    # os.execv 会替换当前进程，下面的代码不会被执行
    sys.exit(1)  # 保险措施，通常执行不到这里

# 以下是脚本的正常逻辑
print(f"当前运行版本: {sys.version}")


os.environ["PYTHONIOENCODING"] = "utf-8"
os.environ["PYTHONDONTWRITEBYTECODE"] = "1"

os.environ["LLM_API_KEY"] = "sk-rkEEbSQJzcN18HkylfSa4A"
os.environ["LLM_MODEL"] = "mib-gpt-6.2-sol"
os.environ["LLM_PROVIDER"] = "openai"
os.environ["LLM_BASE_URL"] = "https://aiproxy.xcreditech.com/v1"

if hasattr(sys.stdout, "reconfigure"):
    sys.stdout.reconfigure(encoding="utf-8")
if hasattr(sys.stderr, "reconfigure"):
    sys.stderr.reconfigure(encoding="utf-8")


logger = logging.getLogger(__name__)
logger.setLevel(logging.DEBUG)
if not logger.handlers:
    ch = logging.StreamHandler()
    ch.setLevel(logging.DEBUG)
    ch.setFormatter(logging.Formatter("%(asctime)s - %(filename)s:%(lineno)d - %(levelname)s - %(message)s"))
    logger.addHandler(ch)
logger.propagate = False


def add_cache_buster(url: str, cache_key: str) -> str:
    parts = urlsplit(url)
    query = dict(parse_qsl(parts.query, keep_blank_values=True))
    query["_t"] = cache_key
    return urlunsplit((parts.scheme, parts.netloc, parts.path, urlencode(query), parts.fragment))


def delete_python_cache(script_dir: Path, module_name: str) -> None:
    pycache_dir = script_dir / "__pycache__"
    if pycache_dir.exists():
        for pyc_file in pycache_dir.glob(module_name + ".*.pyc"):
            try:
                pyc_file.unlink()
                logger.info("Deleted stale pyc: %s", pyc_file)
            except Exception as exc:
                logger.warning("Delete stale pyc failed. file=%s, err=%s", pyc_file, exc)

    if script_dir.name in {'app_framework_1', 'app_framework_2', 'api_sdk', 'app_integration_modules'}:
        prefix = script_dir.name
        for name in list(sys.modules):
            if name == prefix or name.startswith(prefix + '.'):
                del sys.modules[name]
    elif module_name in sys.modules:
        del sys.modules[module_name]
        logger.info("Removed module from sys.modules: %s", module_name)

    importlib.invalidate_caches()


def download_python_file(pylib_url: str, save_dir: Path, cur_job_log_id: str) -> str:
    if not cur_job_log_id:
        raise Exception("Download PyLib Lib Not found Cur JOB_LOG_ID")
    if not pylib_url.endswith(".py"):
        raise Exception("Download PyLib Lib Not End With .py. %s" % pylib_url)

    save_dir.mkdir(parents=True, exist_ok=True)

    basename = os.path.basename(urlsplit(pylib_url).path)
    module_name = basename[:-3]
    local_file = save_dir / basename

    delete_python_cache(save_dir, module_name)

    headers = {
        "XXL_JOB_LOG_ID": cur_job_log_id,
        "Cache-Control": "no-cache",
        "Pragma": "no-cache",
    }
    download_url = add_cache_buster(pylib_url, cur_job_log_id)

    resp = requests.get(download_url, headers=headers, stream=False, timeout=600)
    if resp.status_code != 200:
        logger.error(
            "Download Remote PyLib Fail. URL:%s code:%d res:%s",
            download_url,
            resp.status_code,
            resp.text[:1000],
        )
        exit(-1)

    with open(local_file, "wb") as f:
        f.write(resp.content)

    if str(save_dir) not in sys.path:
        sys.path.insert(0, str(save_dir))

    importlib.invalidate_caches()
    return module_name


def download_and_add_sys_path(pylib_url: str, save_dir: Path, cur_job_log_id: str, base_lib_env_param: Optional[str] = None) -> str:
    module_name = download_python_file(pylib_url, save_dir, cur_job_log_id)

    if base_lib_env_param and module_name == "base_lib":
        os.environ["ENV_PARAM"] = base_lib_env_param

    return module_name


def download_sdk_zip(url: str, cur_job_log_id: str, save_path: Path) -> None:
    headers = {
        "XXL_JOB_LOG_ID": cur_job_log_id,
        "Cache-Control": "no-cache",
        "Pragma": "no-cache",
    }
    response = requests.get(add_cache_buster(url, cur_job_log_id), headers=headers,
                            stream=True, timeout=600)
    try:
        if response.status_code != 200:
            raise RuntimeError("Download SDK zip failed. status=%s, response=%s" %
                               (response.status_code, response.text[:1000]))
        with save_path.open("wb") as file:
            for chunk in response.iter_content(chunk_size=1024 * 1024):
                if chunk:
                    file.write(chunk)
    finally:
        response.close()


AI_PY_LIB_URL = os.environ.get(
    "AI_PY_LIB_URL", "https://app.xcreditech.com/build_tool/tool/ai_solution/api_sdk.zip"
)
SDK_COUNTRY_CONFIG = "resources/country_config.json"
SDK_REQUIRED_MODULES = {
    "__init__.py", "api_sdk_generator.py", "sdk_build.py", "sdk_security.py",
    "kotlin_runtime_templates.py",
}


def validate_sdk_filename(name: str) -> None:
    if (not isinstance(name, str) or not name or name in {".", ".."}
            or any(character in name for character in ("/", "\\", ":", "\x00"))):
        raise RuntimeError("SDK zip permits only root files, without folder paths: %s" % name)


def extract_sdk_zip(zip_path: Path, target_dir: Path) -> None:
    try:
        with zipfile.ZipFile(zip_path, "r") as archive:
            members = archive.infolist()
            names = set()
            for member in members:
                if member.orig_filename != member.filename:
                    raise RuntimeError("Invalid SDK zip entry: %s" % member.orig_filename)
                name = member.filename
                file_type = (member.external_attr >> 16) & 0o170000
                if name == "resources/":
                    if file_type not in {0, 0o040000}:
                        raise RuntimeError("Invalid SDK resource directory")
                else:
                    if name != SDK_COUNTRY_CONFIG:
                        validate_sdk_filename(name)
                    if member.is_dir() or file_type not in {0, 0o100000}:
                        raise RuntimeError("SDK zip supports only regular files: %s" % name)
                canonical = name.rstrip("/").casefold()
                if canonical in names:
                    raise RuntimeError("Duplicate SDK zip entry: %s" % name)
                names.add(canonical)
            required = {"api_sdk_generator.py", "__init__.py", "module_manifest.json"}
            if not required <= {member.filename for member in members}:
                raise RuntimeError("SDK zip must contain root Python files and module_manifest.json")
            corrupt_entry = archive.testzip()
            if corrupt_entry:
                raise RuntimeError("Corrupt SDK zip entry: %s" % corrupt_entry)
            target_dir.mkdir(parents=True, exist_ok=True)
            archive.extractall(target_dir)
    except zipfile.BadZipFile as exc:
        raise RuntimeError("Invalid SDK zip") from exc


def download_and_extract_sdk(script_dir: Path, cur_job_log_id: str, pylib_url: Optional[str] = None) -> Path:
    script_dir = script_dir.resolve()
    script_dir.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(prefix="api_sdk_download_") as temporary:
        temporary = Path(temporary)
        zip_path = temporary / "api_sdk.zip"
        download_sdk_zip(pylib_url or os.environ.get("AI_PY_LIB_URL", AI_PY_LIB_URL), cur_job_log_id, zip_path)
        staged = temporary / "extracted"
        extract_sdk_zip(zip_path, staged)
        manifest = json.loads((staged / "module_manifest.json").read_text(encoding="utf-8"))
        if (manifest.get("package") != "api_sdk"
                or manifest.get("entries") != ["api_sdk_generator.py"]
                or not isinstance(manifest.get("modules"), list)):
            raise RuntimeError("Invalid SDK module manifest")
        module_names = set()
        for item in manifest["modules"]:
            name = item.get("path") if isinstance(item, dict) else None
            validate_sdk_filename(name)
            if not name.endswith(".py") or name in module_names or not (staged / name).is_file():
                raise RuntimeError("Missing or invalid SDK module: %s" % name)
            expected_hash = item.get("sourceSha256")
            actual_hash = hashlib.sha256((staged / name).read_bytes()).hexdigest()
            if (not isinstance(expected_hash, str) or not re.fullmatch(r"[0-9a-f]{64}", expected_hash)
                    or actual_hash != expected_hash):
                raise RuntimeError("SDK module SHA-256 mismatch: %s" % name)
            module_names.add(name)
        if not SDK_REQUIRED_MODULES <= module_names:
            raise RuntimeError("SDK module manifest is missing required modules: %s" %
                               ", ".join(sorted(SDK_REQUIRED_MODULES - module_names)))
        packaged_modules = {path.name for path in staged.glob("*.py")}
        if packaged_modules != module_names:
            raise RuntimeError("SDK Python files differ from module manifest")
        resource = staged / SDK_COUNTRY_CONFIG
        resources = manifest.get("resources", [])
        if resource.is_file():
            expected = {"path": SDK_COUNTRY_CONFIG, "sha256": hashlib.sha256(resource.read_bytes()).hexdigest()}
            if resources != [expected]:
                raise RuntimeError("Invalid SDK country configuration resource")
        elif resources:
            raise RuntimeError("Missing SDK country configuration resource")
        files = [path for path in staged.rglob("*") if path.is_file()]
        for path in files:
            destination = script_dir / path.relative_to(staged)
            if (destination.parent.is_symlink()
                    or (destination.parent.exists() and not destination.parent.is_dir())
                    or destination.is_symlink() or (destination.exists() and not destination.is_file())):
                raise RuntimeError("Unsafe SDK destination: %s" % path.relative_to(staged))
        for path in files:
            destination = script_dir / path.relative_to(staged)
            destination.parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(path, destination)
        for path in staged.glob("*.py"):
            for cached in (script_dir / "__pycache__").glob(path.stem + ".*.pyc"):
                cached.unlink()
    for name in list(sys.modules):
        if name == "api_sdk_generator" or name == "api_sdk" or name.startswith("api_sdk."):
            del sys.modules[name]
    importlib.invalidate_caches()
    logger.info("SDK files extracted beside GLUE: %s", script_dir)
    return script_dir


def load_api_sdk_generator(script_dir: Path):
    # Register the flat directory as a package so helper relative imports remain local.
    import importlib.util
    spec = importlib.util.spec_from_file_location(
        "api_sdk", script_dir / "__init__.py",
        submodule_search_locations=[str(script_dir)],
    )
    package = importlib.util.module_from_spec(spec)
    sys.modules["api_sdk"] = package
    spec.loader.exec_module(package)
    return importlib.import_module("api_sdk.api_sdk_generator")


def parse_xxl_job_params(raw_param: str) -> dict:
    raw_param = raw_param or ""
    logger.info("Raw executor param: %s", raw_param)

    result = {}
    for token in shlex.split(raw_param.strip()):
        if not token.startswith("--"):
            continue

        key_value = token.split("=", 1)
        if len(key_value) != 2:
            result[key_value[0]] = ""
            continue

        key, value = key_value
        result[key] = unquote_plus(value)

    logger.info("Parsed executor params: %s", json.dumps(result, ensure_ascii=False, indent=2))
    return result


def require_param(params: dict, key: str) -> str:
    value = params.get(key, "")
    if value is None or str(value).strip() == "":
        raise ValueError("Missing required param: %s" % key)
    return str(value).strip()


def optional_param(params: dict, key: str, default: str = "") -> str:
    value = params.get(key, default)
    if value is None:
        return default
    return str(value).strip()


def parse_bool_arg(value: Any) -> Optional[bool]:
    if value is None:
        return None
    if isinstance(value, bool):
        return value

    text = str(value).strip().lower()
    if text == "":
        return None
    if text in {"1", "true", "t", "yes", "y", "on"}:
        return True
    if text in {"0", "false", "f", "no", "n", "off"}:
        return False
    return None

def submit_params(record_id, headers=None, **params):
    url = "https://app.xcreditech.com/xxl-job-admin/aisolution/submitParams"

    payload = {
        "recordId": str(record_id)
    }
    for key, value in params.items():
        payload[key] = "" if value is None else str(value)

    request_headers = {
        "Content-Type": "application/json"
    }
    if headers:
        request_headers.update(headers)

    resp = requests.post(url, json=payload, headers=request_headers)
    resp.raise_for_status()

    result = resp.json()
    if result.get("code") != "0000":
        raise RuntimeError(f"submitParams failed: {result}")
    return result


def main() -> None:
    if len(sys.argv) < 2:
        raise ValueError("Missing XXL-JOB executor params: sys.argv[1]")

    env_param = sys.argv[1]
    params = parse_xxl_job_params(env_param)

    job_log_id = params.get("--job_log_id")
    if not job_log_id:
        job_log_match = re.search(r"(?:^|\s)--job_log_id=(\d+)(?=\s|$)", env_param)
        job_log_id = job_log_match.group(1) if job_log_match else ""

    if not job_log_id:
        logger.error("Not Found Job Log Id")
        exit(-1)

    script_dir = Path(os.path.dirname(__file__)).resolve()

    download_and_add_sys_path(
        "https://app.xcreditech.com/build_tool/tool/base_lib.py",
        script_dir,
        job_log_id,
        base_lib_env_param=env_param,
    )

    import base_lib
    base_lib.init_env_param(env_parameter=env_param)
    os.environ["JAVA_HOME"] = "/data/app/jdk-17"
    os.environ["ANDROID_HOME"] = "/data/app/android_sdk"
    os.environ["ANDROID_SDK_ROOT"] = os.environ["ANDROID_HOME"]
    os.environ["FLUTTER_HOME"] = "/data/app/flutter-sdk"

    download_and_extract_sdk(script_dir, job_log_id,
                             pylib_url=optional_param(params, "--ai_py_lib_url") or None)

    record_id = require_param(params, "--record_id")
    job_log_id = require_param(params, "--job_log_id")
    appid = require_param(params, "--appid")
    app_version = require_param(params, "--app_version")
    api_doc = require_param(params, "--api_doc")
    language = require_param(params, "--language")
    http_library = require_param(params, "--http_library")
    json_library = require_param(params, "--json_library")
    package_name = require_param(params, "--package_name")
    version = require_param(params, "--version")
    sdk_name = require_param(params, "--sdk_name")
    base_url = require_param(params, "--base_url")
    test_mode = optional_param(params, "--test_mode")

    logger.info("record_id: %s", record_id)
    logger.info("job_log_id: %s", job_log_id)
    logger.info("appid: %s", appid)
    logger.info("app_version: %s", app_version)
    logger.info("api_doc: %s", api_doc)
    logger.info("language: %s", language)
    logger.info("http_library: %s", http_library)
    logger.info("json_library: %s", json_library)
    logger.info("package_name: %s", package_name)
    logger.info("version: %s", version)
    logger.info("sdk_name: %s", sdk_name)
    logger.info("base_url: %s", base_url)
    logger.info("test_mode: %s", test_mode)

    api_sdk_generator = load_api_sdk_generator(script_dir)

    api_sdk_generator.run(
        api_doc=api_doc,
        appid=appid,
        app_version=app_version,
        language=language,
        http_library=http_library,
        json_library=json_library,
        package_name=package_name,
        sdk_name=sdk_name,
        version=version,
        base_url=base_url,
        test_mode=parse_bool_arg(test_mode),
        verify_build=not parse_bool_arg(optional_param(params, "--skip_build_verification")),
        build_offline=parse_bool_arg(optional_param(params, "--build_offline")),
        repair_backend=optional_param(params, "--repair_backend") or "openhands",
    )

    submit_result = submit_params(record_id=record_id,
                                  headers={"XXL_JOB_LOG_ID": job_log_id},
                                  scriptVersion=api_sdk_generator.SCRIPT_VERSION,
                                  repoFilePath=f"{appid}/{appid}_{app_version}_v{version}.zip")
    logger.info("submit_params_result: %s", submit_result)


if __name__ == "__main__":
    try:
        main()
    except Exception as exc:
        logger.exception("API SDK generation failed: %s", exc)
        sys.exit(-1)
