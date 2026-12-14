# -*- coding: UTF-8 -*-

import os
import sys
import logging
import re
import shlex
import importlib
import json
import hashlib
import shutil
import tempfile
import zipfile
from pathlib import Path
from typing import Any, Optional, Tuple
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

BASE_URL = "https://app.xcreditech.com"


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

    if script_dir.name in {'app_framework_1', 'app_framework_2', 'api_sdk', 'app_modules_integration_1'}:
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


def download_and_add_sys_path(pylib_url: str, save_dir: Path, cur_job_log_id: str,
                              base_lib_env_param: Optional[str] = None) -> str:
    module_name = download_python_file(pylib_url, save_dir, cur_job_log_id)

    if base_lib_env_param and module_name == "base_lib":
        os.environ["ENV_PARAM"] = base_lib_env_param

    return module_name


def download_integration_zip(url: str, cur_job_log_id: str, save_path: Path) -> None:
    headers = {"XXL_JOB_LOG_ID": cur_job_log_id, "Cache-Control": "no-cache", "Pragma": "no-cache"}
    response = requests.get(add_cache_buster(url, cur_job_log_id), headers=headers, stream=True, timeout=600)
    try:
        if response.status_code != 200:
            raise RuntimeError("Download integration package failed: HTTP %s" % response.status_code)
        with save_path.open("wb") as output:
            for chunk in response.iter_content(chunk_size=1024 * 1024):
                if chunk:
                    output.write(chunk)
    finally:
        response.close()


def integration_relative_path(value: str) -> Path:
    if not isinstance(value, str) or not value or "\\" in value or ":" in value:
        raise ValueError("Invalid integration package path: %s" % value)
    path = Path(value)
    if path.is_absolute() or ".." in path.parts or str(path) == ".":
        raise ValueError("Unsafe integration package path: %s" % value)
    return path


def extract_integration_zip(zip_path: Path, target: Path) -> None:
    with zipfile.ZipFile(zip_path) as archive:
        names = set()
        for member in archive.infolist():
            if member.filename.casefold() in names:
                raise ValueError("Duplicate integration package path: %s" % member.filename)
            names.add(member.filename.casefold())
            if (member.external_attr >> 16) & 0o170000 == 0o120000:
                raise ValueError("Integration package symlinks are forbidden")
        required = {"__init__.py", "module_manifest.json", "app_binding_assistant.py",
                    "app_binding_code_generator.py", "skills/build-compile-repair/SKILL.md",
                    "resources/business_requirements.md"}
        if not required <= {member.filename for member in archive.infolist()}:
            raise ValueError("Integration ZIP must contain root Python files and bundled skills/resources")
        archive.extractall(target)


def download_and_extract_integration(script_dir: Path, cur_job_log_id: str) -> Path:
    script_dir = script_dir.resolve()
    package_dir = script_dir / "app_modules_integration_1"
    if package_dir.is_symlink():
        raise ValueError("Unsafe integration package directory: " + str(package_dir))
    with tempfile.TemporaryDirectory(prefix="integration_1_package_download_") as temporary:
        temporary = Path(temporary)
        zip_path = temporary / "app_modules_integration_1.zip"
        download_integration_zip("https://app.xcreditech.com/build_tool/tool/ai_solution/app_modules_integration_1.zip", cur_job_log_id, zip_path)
        staged = temporary / "extracted"
        staged.mkdir()
        extract_integration_zip(zip_path, staged)
        manifest = json.loads((staged / "module_manifest.json").read_text(encoding="utf-8"))
        if manifest.get('package') != 'app_modules_integration_1':
            raise ValueError('Invalid integration package namespace')
        if set(manifest.get('entries', [])) != {'app_binding_assistant.py', 'app_binding_code_generator.py'}:
            raise ValueError('Invalid integration entry manifest')
        allowed = {'__init__.py', 'module_manifest.json', 'README.md'}
        for item in manifest['modules'] + manifest['resources']:
            path = integration_relative_path(item['path'])
            file = staged / path
            if not file.is_file():
                raise ValueError('Missing integration module/resource: ' + str(path))
            digest = item.get('sourceSha256', item.get('sha256'))
            if hashlib.sha256(file.read_bytes()).hexdigest() != digest:
                raise ValueError('Integration module/resource hash mismatch: ' + str(path))
            allowed.add(path.as_posix())
        for path in staged.rglob('*'):
            relative = path.relative_to(staged)
            if path.is_file() and relative.as_posix() not in allowed:
                raise ValueError('Unexpected integration package file: ' + str(relative))
            destination = package_dir / relative
            if destination.is_symlink() or not destination.resolve().is_relative_to(package_dir):
                raise ValueError('Unsafe integration destination: ' + str(relative))
            if destination.exists() and destination.is_dir() != path.is_dir():
                raise ValueError('Integration destination type conflict: ' + str(relative))
        for path in staged.rglob('*'):
            destination = package_dir / path.relative_to(staged)
            if path.is_dir():
                destination.mkdir(parents=True, exist_ok=True)
            else:
                destination.parent.mkdir(parents=True, exist_ok=True)
                shutil.copy2(path, destination)
        for path in staged.glob('*.py'):
            for cached in (package_dir / '__pycache__').glob(path.stem + '.*.pyc'):
                cached.unlink()
    for name in list(sys.modules):
        if name == 'app_modules_integration_1' or name.startswith('app_modules_integration_1.'):
            del sys.modules[name]
    importlib.invalidate_caches()
    logger.info('Integration package extracted to %s', package_dir)
    return package_dir


def load_integration_package(script_dir: Path):
    import importlib.util
    spec = importlib.util.spec_from_file_location('app_modules_integration_1', script_dir / '__init__.py',
                                                submodule_search_locations=[str(script_dir)])
    package = importlib.util.module_from_spec(spec)
    sys.modules['app_modules_integration_1'] = package
    spec.loader.exec_module(package)
    return package


def is_http_url(value: Optional[str]) -> bool:
    """判断输入是否为 HTTP/HTTPS 下载链接。"""
    return str(value or "").strip().lower().startswith(("http://", "https://"))


def safe_extract_zip(zip_path: Path, target_dir: Path) -> None:
    """安全解压 zip，禁止路径穿越写出目标目录。"""
    target_dir.mkdir(parents=True, exist_ok=True)
    target_root = target_dir.resolve()
    with zipfile.ZipFile(zip_path) as archive:
        for member in archive.infolist():
            destination = (target_dir / member.filename).resolve()
            if destination != target_root and target_root not in destination.parents:
                raise ValueError("Unsafe zip entry path: %s" % member.filename)
        archive.extractall(target_dir)


def download_task_artifact(url: str, target_file: Path) -> None:
    from app_modules_integration_1.common_utils import download_task_artifact as download
    context = globals().get("task_download_context", {})
    download(url, target_file, admin_base=BASE_URL, record_id=context.get("record_id"),
             job_log_id=context.get("job_log_id"), token=context.get("token"), http_get=requests.get)


def download_zip(url: str, target_file: Path) -> None:
    """下载远程 zip 文件，GitLab 链接自动使用 PRIVATE_TOKEN。"""
    target_file.parent.mkdir(parents=True, exist_ok=True)
    from app_modules_integration_1.git_utils import download_file_from_gitlab, is_gitlab_url

    if is_gitlab_url(url):
        download_file_from_gitlab(url, target_file)
        return

    download_task_artifact(url, target_file)
    if not zipfile.is_zipfile(target_file):
        target_file.unlink(missing_ok=True)
        raise RuntimeError("Downloaded APP/API artifact is not a ZIP file")


def ensure_extracted_appid_dir(extract_base: Path, appid: str, marker_file: str) -> None:
    """兼容 zip 根目录即产物目录的情况，统一整理成 <base>/<appid>。"""
    expected = extract_base / appid
    if (expected / marker_file).exists():
        return
    if (extract_base / marker_file).exists():
        expected.mkdir(parents=True, exist_ok=True)
        for child in list(extract_base.iterdir()):
            if child == expected:
                continue
            shutil.move(str(child), str(expected / child.name))
        return
    candidates = [path.parent for path in extract_base.rglob(marker_file)]
    candidates = [path for path in candidates if path.name == appid] or candidates
    if len(candidates) == 1 and candidates[0] != expected:
        if expected.exists():
            shutil.rmtree(expected)
        shutil.move(str(candidates[0]), str(expected))


def download_and_extract_output_zip(url: str, extract_base: Path, appid: str, marker_file: str, zip_name: str) -> None:
    """下载并解压 APP/API 生成产物 zip。"""
    zip_path = extract_base.parent.parent / "downloads" / zip_name
    logger.info("Downloading %s to %s", url, zip_path)
    download_zip(url, zip_path)
    safe_extract_zip(zip_path, extract_base)
    ensure_extracted_appid_dir(extract_base, appid, marker_file)


def prepare_input_base_dirs(appid: str, output: str, app_input: str, api_input: Optional[str]) -> Tuple[str, Optional[str], str]:
    """由 GLUE 统一准备 app-input/api-input，远程 zip 只下载解压一次。"""
    if not str(app_input or "").strip():
        raise ValueError("--app-input is required")

    if not is_http_url(app_input) and not is_http_url(api_input):
        return app_input, api_input, app_input

    temp_root = Path(tempfile.mkdtemp(prefix=f"app_binding_{appid}_"))
    app_input_base = temp_root / "outputs" / "app"
    api_input_base = temp_root / "outputs" / "api"

    if is_http_url(app_input):
        download_and_extract_output_zip(app_input, app_input_base, appid, "screens_manifest.json", "app_input.zip")
    else:
        app_input_base = Path(app_input)

    if api_input is not None and is_http_url(api_input):
        download_and_extract_output_zip(api_input, api_input_base, appid, "api_manifest.json", "api_input.zip")
    else:
        api_input_base = Path(api_input) if api_input else None

    assistant_output_base = str(app_input_base)
    logger.info("Prepared integration input dirs. app_input=%s api_input=%s assistant_output=%s",
                app_input_base, api_input_base, assistant_output_base)
    return str(app_input_base), str(api_input_base) if api_input_base is not None else None, assistant_output_base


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

    logger.info("Parsed executor parameter names: %s", sorted(result))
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


def require_any_param(params: dict, *keys: str) -> str:
    for key in keys:
        value = optional_param(params, key)
        if value:
            return value
    raise ValueError("Missing required param: %s" % " or ".join(keys))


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
    url = "https://app.xcreditech.com/aisolution/submitParams"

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

    package_dir = download_and_extract_integration(script_dir, job_log_id)
    load_integration_package(package_dir)

    global task_download_context
    task_download_context = {"record_id": require_param(params, "--record_id"),
                             "job_log_id": require_param(params, "--job_log_id"),
                             "token": optional_param(params, "--download_token")}
    record_id = require_param(params, "--record_id")
    job_log_id = require_param(params, "--job_log_id")
    appid = require_param(params, "--appid")
    app_version = require_param(params, "--app_version")
    version = require_param(params, "--version")
    app_input = require_any_param(params, "--app-input", "--app_input")
    api_input = optional_param(params, "--api-input") or optional_param(params, "--api_input") or None
    app_generation_version = require_param(params, "--app_generation_version")
    api_generation_version = optional_param(params, "--api_generation_version") or "1"
    requirements = optional_param(params, "--requirements")
    rc_input = optional_param(params, "--rc-input") or optional_param(params, "--rc_input") or None
    output = optional_param(params, "--output") or "outputs"
    provider = optional_param(params, "--provider") or "none"
    gitlab_project_id = optional_param(params, "--gitlab_project_id") or "1609"
    gitlab_branch = optional_param(params, "--gitlab_branch") or "master"

    logger.info("record_id: %s", record_id)
    logger.info("job_log_id: %s", job_log_id)
    logger.info("appid: %s", appid)
    logger.info("app_version: %s", app_version)
    logger.info("version: %s", version)
    logger.info("app_input: %s", app_input)
    logger.info("api_input: %s", api_input)
    logger.info("app_generation_version: %s", app_generation_version)
    logger.info("api_generation_version: %s", api_generation_version)
    logger.info("requirements: %s", requirements)
    logger.info("rc_input: %s", rc_input)
    logger.info("output: %s", output)
    logger.info("provider: %s", provider)
    logger.info("gitlab_project_id: %s", gitlab_project_id)
    logger.info("gitlab_branch: %s", gitlab_branch)

    # Reuse the binding stages' read-only gates before any artifact download.
    from app_modules_integration_1.common_utils import (resolve_app_input_path, resolve_api_input_path,
                                                        validate_input_path, validate_risk_control_options, bundled_resource)
    if not is_http_url(app_input):
        resolve_app_input_path(appid, Path(output), app_input)
    if not is_http_url(api_input):
        resolve_api_input_path(appid, Path(output), api_input)
    validate_risk_control_options(rc_input)
    validate_input_path(requirements, "--requirements")

    if not requirements:
        requirements = bundled_resource('resources/business_requirements.md')
    requirements = str(Path(requirements).resolve())

    prepared_app_input, prepared_api_input, assistant_output = prepare_input_base_dirs(
        appid=appid,
        output=output,
        app_input=app_input,
        api_input=api_input,
    )

    if rc_input and rc_input.startswith(BASE_URL.rstrip("/") + "/aisolution/downloadTaskGenerateRecord?"):
        rc_path = Path(tempfile.mkdtemp(prefix="rc_task_")) / "input.tar"
        download_task_artifact(rc_input, rc_path)
        import tarfile
        if not tarfile.is_tarfile(rc_path):
            rc_path.unlink(missing_ok=True)
            raise RuntimeError("Downloaded RC artifact is not a TAR file")
        rc_input = str(rc_path)

    from app_modules_integration_1 import app_binding_assistant, app_binding_code_generator

    app_binding_assistant.run(
        appid=appid,
        requirements=requirements,
        app_input=prepared_app_input,
        api_input=prepared_api_input,
        rc_input=rc_input,
        output=assistant_output
    )

    app_binding_code_generator.run(
        appid=appid,
        app_input=prepared_app_input,
        api_input=prepared_api_input,
        integration_output="outputs/integration_1",
        rc_input=rc_input,
        app_version=app_version,
        app_generation_version=app_generation_version,
        api_generation_version=api_generation_version,
        version=version,
        gitlab_project_id=gitlab_project_id,
        gitlab_branch=gitlab_branch,
    )

    submit_result = submit_params(record_id=record_id,
                                  headers={"XXL_JOB_LOG_ID": job_log_id},
                                  scriptVersion=app_binding_code_generator.SCRIPT_VERSION,
                                  repoFilePath=app_binding_code_generator.build_gitlab_repo_file_path(
                                      appid=appid,
                                      app_version=app_version,
                                      app_generation_version=app_generation_version,
                                      api_generation_version=api_generation_version,
                                      version=version
                                  ))
    logger.info("submit_params_result: %s", submit_result)


if __name__ == "__main__":
    try:
        main()
    except Exception as exc:
        logger.exception("APP integration solution failed to execute: %s", exc)
        sys.exit(-1)
