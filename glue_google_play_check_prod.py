# -*- coding: UTF-8 -*-
import sys
import os
DESIRED_PYTHON = "/usr/local/bin/python3.12"

if sys.executable != DESIRED_PYTHON:
    # 用目标版本的 Python 重新运行当前脚本，并传递原来的所有参数
    os.execv(DESIRED_PYTHON, [DESIRED_PYTHON] + sys.argv)
    # os.execv 会替换当前进程，下面的代码不会被执行
    sys.exit(1)  # 保险措施，通常执行不到这里

# 以下是脚本的正常逻辑
print(f"当前运行版本: {sys.version}")

import importlib
import json
import logging
import re
from pathlib import Path
from typing import Optional
from urllib.parse import urlsplit, urlunsplit, parse_qsl, urlencode, unquote_plus
from urllib.error import HTTPError, URLError
from urllib.request import Request, urlopen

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
PY_BASE_URL = BASE_URL + "/build_tool/tool/"
BASE_LIB_URL = PY_BASE_URL + "base_lib.py"
OPEN_HANDS_LIB_URL = PY_BASE_URL = "ai_solution/openhands_utils.py"
CHECK_GOOGLE_PLAY_LIB_URL = PY_BASE_URL + "check_google_play.py"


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

    if module_name in sys.modules:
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

    request = Request(download_url, headers=headers, method="GET")
    try:
        with urlopen(request, timeout=600) as resp:
            status_code = resp.getcode()
            content = resp.read()
    except HTTPError as exc:
        error_body = exc.read().decode("utf-8", errors="replace") if exc.fp else ""
        logger.error(
            "Download Remote PyLib Fail. URL:%s code:%d res:%s",
            download_url,
            exc.code,
            error_body[:1000],
        )
        exit(-1)
    except URLError as exc:
        logger.error("Download Remote PyLib Fail. URL:%s error:%s", download_url, exc)
        exit(-1)

    if status_code != 200:
        logger.error("Download Remote PyLib Fail. URL:%s code:%d", download_url, status_code)
        exit(-1)

    with open(local_file, "wb") as f:
        f.write(content)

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


def parse_xxl_job_params(raw_param: str) -> dict:
    raw_param = raw_param or ""
    logger.info("Raw executor param: %s", raw_param)

    result = {}
    pattern = re.compile(r"(?:^|\s)(--[A-Za-z0-9_\-]+)=((?:(?!\s--[A-Za-z0-9_\-]+=).)*)", re.S)
    for matcher in pattern.finditer(raw_param.strip()):
        key = matcher.group(1)
        value = matcher.group(2).strip()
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
        BASE_LIB_URL,
        script_dir,
        job_log_id,
        base_lib_env_param=env_param,
    )

    import base_lib
    base_lib.init_env_param(env_parameter=env_param)

    download_python_file(OPEN_HANDS_LIB_URL, script_dir, job_log_id)
    download_python_file(CHECK_GOOGLE_PLAY_LIB_URL, script_dir, job_log_id)

    job_log_id = require_param(params, "--job_log_id")
    job_group = optional_param(params, "--job_group")
    job_id = optional_param(params, "--job_id")
    appid = require_param(params, "--appid")
    gitlab = require_param(params, "--gitlab")
    branch = require_param(params, "--branch")
    commit_id = require_param(params, "--commit_id")
    package_name = require_param(params, "--pkgname")
    play_store_info = require_param(params, "--play_store_info")

    logger.info("job_log_id: %s", job_log_id)
    logger.info("job_group: %s", job_group)
    logger.info("job_id: %s", job_id)
    logger.info("appid: %s", appid)
    logger.info("gitlab: %s", re.sub(r"(https?://[^:/]+:)([^@]+)(@)", r"\1***\3", gitlab))
    logger.info("branch: %s", branch)
    logger.info("commit_id: %s", commit_id)
    logger.info("package_name: %s", package_name)

    import check_google_play

    os.environ["LLM_API_KEY"] = "sk-rkEEbSQJzcN18HkylfSa4A"
    os.environ["LLM_MODEL"] = "mib-gpt-6.2-sol"
    os.environ["LLM_PROVIDER"] = "openai"
    os.environ["LLM_BASE_URL"] = "https://aiproxy.xcreditech.com/v1"

    check_result = check_google_play.run_google_play_compliance_check(
        play_store_info_param=play_store_info,
        gitlab=gitlab,
        commit_id=commit_id,
        branch=branch,
        package_name=package_name,
        target_sdk="36",
        job_log_id=job_log_id,
        env_param=env_param,
        base_lib_module=base_lib,
    )
    if not check_result:
        raise Exception("Google Play Compliance check failed")


if __name__ == "__main__":
    try:
        main()
    except Exception as exc:
        logger.error("%s", exc)
        sys.exit(-1)
