#!/usr/bin/env python3
# -*- coding: UTF-8 -*-

import os
import sys
import shlex
import json
import zipfile
import logging
import tempfile
import shutil
import importlib
from pathlib import Path
from urllib.parse import unquote_plus, urlsplit, urlunsplit, parse_qsl, urlencode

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
ch = logging.StreamHandler()
ch.setLevel(logging.DEBUG)
ch.setFormatter(logging.Formatter("%(asctime)s - %(filename)s:%(lineno)d - %(levelname)s - %(message)s"))
logger.addHandler(ch)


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


def download_python_file(pylib_url: str, save_dir: Path, cur_job_log_id: str) -> Path:
    if not pylib_url.endswith(".py"):
        raise RuntimeError("Python lib url must end with .py: %s" % pylib_url)

    save_dir.mkdir(parents=True, exist_ok=True)

    basename = os.path.basename(urlsplit(pylib_url).path)
    module_name = basename[:-3]
    save_path = save_dir / basename

    delete_python_cache(save_dir, module_name)

    headers = {
        "XXL_JOB_LOG_ID": cur_job_log_id,
        "Cache-Control": "no-cache",
        "Pragma": "no-cache",
    }
    download_url = add_cache_buster(pylib_url, cur_job_log_id)

    response = requests.get(download_url, headers=headers, stream=False, timeout=600)

    if response.status_code != 200:
        raise RuntimeError(
            "Download python lib failed. url=%s, status=%s, response=%s"
            % (download_url, response.status_code, response.text[:1000])
        )

    with save_path.open("wb") as file:
        file.write(response.content)

    logger.info("Download python lib success. local_path=%s size=%d", save_path, save_path.stat().st_size)

    if str(save_dir) not in sys.path:
        sys.path.insert(0, str(save_dir))

    importlib.invalidate_caches()
    return save_path


def download_framework_zip(url: str, cur_job_log_id: str, save_path: Path) -> None:
    headers = {
        "XXL_JOB_LOG_ID": cur_job_log_id,
        "Cache-Control": "no-cache",
        "Pragma": "no-cache",
    }
    response = requests.get(add_cache_buster(url, cur_job_log_id), headers=headers, stream=True, timeout=600)
    try:
        if response.status_code != 200:
            raise RuntimeError("Download framework zip failed. status=%s, response=%s" %
                               (response.status_code, response.text[:1000]))
        with save_path.open("wb") as file:
            for chunk in response.iter_content(chunk_size=1024 * 1024):
                if chunk:
                    file.write(chunk)
    finally:
        response.close()


def extract_framework_zip(zip_path: Path, target_dir: Path) -> None:
    target_root = target_dir.resolve()
    with zipfile.ZipFile(zip_path, "r") as archive:
        members = archive.infolist()
        names = {member.filename for member in members}
        required = {"app_builder.py", "__init__.py", "module_manifest.json",
                    "template/AndroidManifest.xml", "skills/ui-build-repair/SKILL.md"}
        if not required <= names:
            raise RuntimeError("Framework zip must contain root Python files, template and skills")
        for member in members:
            path = Path(member.filename)
            if path.is_absolute() or ".." in path.parts or "\\" in member.filename:
                raise RuntimeError("Unsafe framework zip entry: %s" % member.filename)
            if (member.external_attr >> 16) & 0o170000 == 0o120000:
                raise RuntimeError("Framework zip symlink is not supported: %s" % member.filename)
            target_path = (target_root / path).resolve()
            if not target_path.is_relative_to(target_root) or target_path == target_root:
                raise RuntimeError("Unsafe framework zip entry: %s" % member.filename)
        archive.extractall(target_root)
        for member in members:
            mode = (member.external_attr >> 16) & 0o777
            if mode and not member.is_dir():
                (target_root / member.filename).chmod(mode)


def download_and_extract_framework(script_dir: Path, cur_job_log_id: str) -> Path:
    script_dir.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(prefix="app_framework_download_") as temporary:
        temporary = Path(temporary)
        zip_path = temporary / "app_framework_1.zip"
        download_framework_zip("https://app.xcreditech.com/build_tool/tool/ai_solution/app_framework_1.zip", cur_job_log_id, zip_path)
        validate_zip(zip_path)
        staged = temporary / "extracted"
        staged.mkdir()
        extract_framework_zip(zip_path, staged)
        manifest = json.loads((staged / "module_manifest.json").read_text(encoding="utf-8"))
        for item in manifest["modules"]:
            path = Path(item["path"])
            if path.is_absolute() or ".." in path.parts or not (staged / path).is_file():
                raise RuntimeError("Missing or invalid framework module: %s" % path)
        for path in staged.rglob("*"):
            if not (script_dir / path.relative_to(staged)).resolve().is_relative_to(script_dir.resolve()):
                raise RuntimeError("Unsafe framework destination: %s" % path.relative_to(staged))
        for path in staged.rglob("*"):
            destination = script_dir / path.relative_to(staged)
            if path.is_dir():
                destination.mkdir(parents=True, exist_ok=True)
            else:
                destination.parent.mkdir(parents=True, exist_ok=True)
                shutil.copy2(path, destination)
        for path in staged.glob("*.py"):
            pycache = script_dir / "__pycache__"
            for cached in pycache.glob(path.stem + ".*.pyc"):
                cached.unlink()
    for name in list(sys.modules):
        if name in {"app_builder", "app_framework_1"} or name.startswith("app_framework_1."):
            del sys.modules[name]
    importlib.invalidate_caches()
    logger.info("Framework files extracted beside GLUE: %s", script_dir)
    return script_dir / "template"


def load_app_builder(script_dir: Path):
    # Register the flat directory as the package path for existing relative imports.
    import importlib.util
    spec = importlib.util.spec_from_file_location(
        "app_framework_1", script_dir / "__init__.py",
        submodule_search_locations=[str(script_dir)],
    )
    package = importlib.util.module_from_spec(spec)
    sys.modules["app_framework_1"] = package
    spec.loader.exec_module(package)
    sys.path.insert(0, str(script_dir))
    import app_builder
    return app_builder


def download_and_add_sys_path(pylib_url, save_path, cur_job_log_id, base_lib_env_param=None):
    save_dir = Path(save_path)
    downloaded_path = download_python_file(pylib_url, save_dir, cur_job_log_id)

    if base_lib_env_param and downloaded_path.stem == "base_lib":
        os.environ["ENV_PARAM"] = base_lib_env_param


def parse_xxl_job_params() -> dict:
    if len(sys.argv) < 2:
        raise ValueError("Missing XXL-JOB executor params: sys.argv[1]")

    raw_param = sys.argv[1] or ""
    logger.info("Raw executor param: %s", raw_param)

    result = {}
    for token in shlex.split(raw_param):
        if not token.startswith("--"):
            continue

        key_value = token[2:].split("=", 1)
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
        raise ValueError("Missing required param: --%s" % key)
    return str(value).strip()


def optional_param(params: dict, key: str, default: str = "") -> str:
    value = params.get(key, default)
    if value is None:
        return default
    return str(value).strip()


def download_zip(zip_download_url: str, save_path: Path) -> None:
    logger.info("Start downloading input zip from: %s", zip_download_url)
    response = requests.get(zip_download_url, stream=True, timeout=600)

    if response.status_code != 200:
        raise RuntimeError(
            "Download input zip failed. status=%s, response=%s"
            % (response.status_code, response.text[:1000])
        )

    with save_path.open("wb") as file:
        for chunk in response.iter_content(chunk_size=1024 * 1024):
            if chunk:
                file.write(chunk)

    logger.info("Download complete. local_path=%s size=%d", save_path, save_path.stat().st_size)


def validate_zip(zip_path: Path) -> None:
    if not zip_path.exists() or zip_path.stat().st_size <= 0:
        raise RuntimeError("Downloaded zip is empty or missing: %s" % zip_path)

    if not zipfile.is_zipfile(zip_path):
        raise RuntimeError("Downloaded file is not a valid zip: %s" % zip_path)

    with zipfile.ZipFile(zip_path, "r") as zip_file:
        bad_file = zip_file.testzip()
        if bad_file:
            raise RuntimeError("Zip integrity check failed. bad_file=%s" % bad_file)

    logger.info("Zip validation passed: %s", zip_path)


def safe_extract_zip(zip_path: Path, extract_dir: Path) -> Path:
    extract_root = extract_dir.resolve()

    with zipfile.ZipFile(zip_path, "r") as zip_file:
        for member in zip_file.infolist():
            target_path = (extract_root / member.filename).resolve()
            if not str(target_path).startswith(str(extract_root) + os.sep) and target_path != extract_root:
                raise RuntimeError("Unsafe zip entry path detected: %s" % member.filename)

        zip_file.extractall(extract_root)

    logger.info("Zip extracted to: %s", extract_root)

    work_dir = find_real_work_dir(extract_root)
    logger.info("Resolved real work dir: %s", work_dir)
    return work_dir


def find_real_work_dir(extract_root: Path) -> Path:
    candidate_dirs = {}

    for root, dirs, files in os.walk(extract_root):
        root_path = Path(root)

        for filename in files:
            if is_ignored_zip_file(root_path, filename, extract_root):
                continue

            file_path = root_path / filename
            relative_path = file_path.relative_to(extract_root)

            if len(relative_path.parts) >= 2:
                top_dir_name = relative_path.parts[0]
                candidate_dirs[top_dir_name] = candidate_dirs.get(top_dir_name, 0) + 1

    if not candidate_dirs:
        logger.warning("No real business files found after filtering macOS metadata. Use extract root as work dir.")
        return extract_root

    selected_top_dir = sorted(candidate_dirs.items(), key=lambda item: item[1], reverse=True)[0][0]
    return (extract_root / selected_top_dir).resolve()


def is_ignored_zip_file(root_path: Path, filename: str, extract_root: Path) -> bool:
    relative_root = root_path.relative_to(extract_root)

    if len(relative_root.parts) > 0 and relative_root.parts[0] == "__MACOSX":
        return True

    if filename.startswith("._"):
        return True

    if filename == ".DS_Store":
        return True

    return False


def list_extracted_files(extract_dir: Path) -> None:
    logger.info("Extracted file list:")
    count = 0

    for root, dirs, files in os.walk(extract_dir):
        dirs.sort()
        files.sort()

        for filename in files:
            count += 1
            file_path = Path(root) / filename
            relative_path = file_path.relative_to(extract_dir)
            logger.info("  [%d] %s size=%d", count, relative_path, file_path.stat().st_size)

    if count == 0:
        logger.error("Zip extracted successfully, but no files found.")
        sys.exit(-1)

    logger.info("Total extracted files: %d", count)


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


def configure_build_environment(platform: str) -> None:
    os.environ["JAVA_HOME"] = "/data/app/jdk-17"
    os.environ["ANDROID_HOME"] = "/data/app/android_sdk"
    os.environ["ANDROID_SDK_ROOT"] = os.environ["ANDROID_HOME"]
    if platform.strip().lower() == "flutter":
        os.environ["FLUTTER_HOME"] = "/data/app/flutter-sdk"


def main() -> None:
    params = parse_xxl_job_params()

    script_dir = Path(os.path.dirname(__file__)).resolve()

    job_log_id = require_param(params, "job_log_id")
    if not job_log_id:
        logger.error("Not Found Job Log Id")
        sys.exit(-1)

    download_and_add_sys_path("https://app.xcreditech.com/build_tool/tool/base_lib.py", script_dir, job_log_id, base_lib_env_param=sys.argv[1])

    import base_lib
    base_lib.init_env_param(env_parameter=sys.argv[1])

    template_dir = download_and_extract_framework(script_dir, job_log_id)

    importlib.invalidate_caches()

    record_id = require_param(params, "record_id")
    appid = require_param(params, "appid")
    app_version = require_param(params, "app_version")
    solution_type = require_param(params, "solution_type")
    version = require_param(params, "version")
    zip_upload_path = require_param(params, "zip_upload_path")
    zip_download_url = require_param(params, "zip_download_url")
    gitlab_project_id = optional_param(params, "gitlab_project_id")
    gitlab_branch = optional_param(params, "gitlab_branch")
    repo_file_path = optional_param(params, "repo_file_path")
    app_name = require_param(params, "app_name")
    application_id = require_param(params, "application_id")
    package_path = require_param(params, "package_path")
    tech_platform = require_param(params, "tech_platform")
    android_ui_arch = require_param(params, "android_ui_arch")
    configure_build_environment(tech_platform)

    logger.info("record_id=%s", record_id)
    logger.info("appid=%s", appid)
    logger.info("app_version=%s", app_version)
    logger.info("solution_type=%s", solution_type)
    logger.info("version=%s", version)
    logger.info("zip_upload_path=%s", zip_upload_path)
    logger.info("zip_download_url=%s", zip_download_url)
    logger.info("gitlab_project_id=%s", gitlab_project_id)
    logger.info("gitlab_branch=%s", gitlab_branch)
    logger.info("repo_file_path=%s", repo_file_path)
    logger.info("app_name=%s", app_name)
    logger.info("application_id=%s", application_id)
    logger.info("package_path=%s", package_path)
    logger.info("tech_platform=%s", tech_platform)
    logger.info("android_ui_arch=%s", android_ui_arch)

    temp_root = Path(tempfile.mkdtemp(prefix="ai_solution_app_framework_"))
    zip_path = temp_root / ("%s_v%s.zip" % (appid, version))
    extract_dir = temp_root / "extract"

    logger.info("APP framework generation started.")
    try:
        extract_dir.mkdir(parents=True, exist_ok=True)

        download_zip(zip_download_url, zip_path)
        validate_zip(zip_path)

        work_dir = safe_extract_zip(zip_path, extract_dir)

        logger.info("APP framework input zip download/extract is successful.")

        logger.info("Work dir after input zip extraction: %s", work_dir)
        logger.info("Template dir from framework archive: %s", template_dir)
        list_extracted_files(work_dir)

        old_cwd = os.getcwd()
        try:
            os.chdir(str(script_dir))
            logger.info("Changed cwd to script dir for template lookup: %s", script_dir)

            app_builder = load_app_builder(script_dir)
            app_builder.create(
                design_path=str(work_dir),
                appid=appid,
                app_version=app_version,
                platform=tech_platform,
                appname=app_name,
                packagename=application_id,
                namespace=package_path,
                architecture=android_ui_arch,
                try_build=True,
                use_cache=False,
                version=version
            )

            submit_result = submit_params(record_id=record_id,
                                          headers={"XXL_JOB_LOG_ID": job_log_id},
                                          scriptVersion=app_builder.SCRIPT_VERSION,
                                          repoFilePath=f"{appid}/{appid}_{app_version}_v{version}.zip")
            logger.info("submit_params_result: %s", submit_result)
        finally:
            os.chdir(old_cwd)
    finally:
        shutil.rmtree(temp_root, ignore_errors=True)


if __name__ == "__main__":
    try:
        main()
    except Exception as exc:
        logger.exception("APP framework generation failed: %s", exc)
        sys.exit(-1)
