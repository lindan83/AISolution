"""Generated standalone historical SMS refresh GLUE; edit glue_spec/template."""

import hashlib
import importlib
import json
import os
import shlex
import subprocess
import sys
import tarfile
import tempfile
import urllib.error
import urllib.request
from pathlib import Path

BASE_URL = "http://localhost:8089/xxl-job-admin"
PY_BASE_URL = BASE_URL + "/build_tool/tool/"

PROJECT_FILE_BASE_URL = 'https://app.xcreditech.com/build_tool/tool/ai_risk_control_sms/sms_refresh/v2'
SUBMIT_PARAMS_URL = BASE_URL + "/aisolution/submitParams"
RUNTIME_ARCHIVE_NAME = "risk_control_sms_refresh_runtime.tar"
CACHE_HOME = Path(__file__).resolve().parent / ".sms_refresh_v2_runtime"
BOOTSTRAP_REVISION = "2026-11-02.1"
DOWNLOAD_HEADERS = {}
GLUE_DEFAULT_PARAMETERS = {'gradle_java_home': '/Users/lindan/Library/Java/JavaVirtualMachines/jbr-17.0.14/Contents/Home'}


class RuntimeDownloadError(RuntimeError):
    def __init__(self, code, resource, http_status=None):
        super().__init__(code)
        self.code = code
        self.resource = resource
        self.http_status = http_status


class SchedulerParameterError(ValueError):
    pass


def parameters(value):
    try:
        tokens = shlex.split(value)
    except ValueError:
        raise SchedulerParameterError("Invalid scheduler parameter quoting.") from None
    result = {}
    index = 0
    while index < len(tokens):
        token = tokens[index]
        if not token.startswith("--"):
            raise SchedulerParameterError("Expected named scheduler parameter.")
        name, separator, data = token[2:].partition("=")
        if not separator:
            index += 1
            if index >= len(tokens) or tokens[index].startswith("--"):
                raise SchedulerParameterError("Scheduler parameter requires a value.")
            data = tokens[index]
        if name in result:
            raise SchedulerParameterError("Duplicate scheduler parameter.")
        result[name] = data
        index += 1
    return result


def download(url, max_bytes=268435456):
    # Match the working generation GLUE's HTTP client, CA/proxy handling and
    # scheduler header. A stdlib fallback keeps clean Python bootstrap usable.
    dependency_root = CACHE_HOME / "dependencies-requests-2.33.1"
    if (dependency_root / "requests" / "__init__.py").is_file():
        sys.path.insert(0, str(dependency_root))
    try:
        import requests
    except ImportError:
        request = urllib.request.Request(url, headers=dict(DOWNLOAD_HEADERS))
        with urllib.request.urlopen(request, timeout=600) as response:
            data = response.read(max_bytes + 1)
    else:
        try:
            with requests.get(url, headers=dict(DOWNLOAD_HEADERS), stream=True, timeout=600) as response:
                if response.status_code != 200:
                    raise urllib.error.HTTPError(url, response.status_code, "Download failed", {}, None)
                content = bytearray()
                for chunk in response.iter_content(65536):
                    content.extend(chunk)
                    if len(content) > max_bytes:
                        raise ValueError("Download exceeds limit.")
                data = bytes(content)
        except requests.RequestException as error:
            raise urllib.error.URLError(type(error).__name__) from None
    if len(data) > max_bytes:
        raise ValueError("Download exceeds limit.")
    return data


def runtime_file(filename, resource, max_bytes=268435456):
    try:
        return download(PROJECT_FILE_BASE_URL + "/" + filename, max_bytes)
    except urllib.error.HTTPError as error:
        code = "RUNTIME_" + resource.upper() + "_NOT_FOUND" if error.code == 404 else "RUNTIME_HTTP_FAILED"
        raise RuntimeDownloadError(code, resource, error.code) from None
    except (urllib.error.URLError, TimeoutError):
        raise RuntimeDownloadError("RUNTIME_NETWORK_FAILED", resource) from None


def runtime():
    print('{"phase":"runtime","step":"manifest","status":"STARTED"}', flush=True)
    manifest = json.loads(runtime_file("manifest.json", "manifest", 1048576))
    info = manifest["runtime"]
    filename, digest = info["file"], info["sha256"]
    if Path(filename).name != filename or "/" in filename or "\\" in filename:
        raise ValueError("Invalid runtime filename.")
    import re

    if not re.fullmatch(r"[0-9a-f]{64}", digest):
        raise ValueError("Invalid runtime digest.")
    print('{"phase":"runtime","step":"manifest","status":"READY"}', flush=True)
    print('{"phase":"runtime","step":"cache","status":"STARTED"}', flush=True)
    CACHE_HOME.mkdir(parents=True, exist_ok=True)
    destination = CACHE_HOME / digest
    if (destination / ".complete").is_file():
        return destination
    print('{"phase":"runtime","step":"cache","status":"READY"}', flush=True)
    print('{"phase":"runtime","step":"archive","status":"STARTED"}', flush=True)
    content = runtime_file(filename, "archive")
    if hashlib.sha256(content).hexdigest() != digest or len(content) != info["size"]:
        raise ValueError("Runtime integrity check failed.")
    print('{"phase":"runtime","step":"archive","status":"READY"}', flush=True)
    print('{"phase":"runtime","step":"extract","status":"STARTED"}', flush=True)
    import io

    temporary = Path(tempfile.mkdtemp(prefix="extract-", dir=CACHE_HOME)).resolve()
    names, total = set(), 0
    with tarfile.open(fileobj=io.BytesIO(content)) as archive:
        members = archive.getmembers()
        if len(members) > 10000:
            raise ValueError("Too many runtime members.")
        for member in members:
            name = member.name.replace("\\", "/")
            parts = tuple(part for part in name.split("/") if part not in ("", "."))
            normalized = "/".join(parts)
            target = temporary.joinpath(*parts).resolve()
            total += member.size
            if (
                not parts
                or ".." in parts
                or name.startswith("/")
                or normalized in names
                or ":" in name
                or not (member.isfile() or member.isdir())
                or total > 536870912
            ):
                raise ValueError("Unsafe runtime archive.")
            target.relative_to(temporary)
            names.add(normalized)
            if member.isdir():
                target.mkdir(parents=True, exist_ok=True)
                continue
            target.parent.mkdir(parents=True, exist_ok=True)
            target.write_bytes(archive.extractfile(member).read())
    if not (temporary / "refresh_risk_control_sms.py").is_file():
        raise ValueError("Runtime entry is missing.")
    (temporary / ".complete").write_text(digest, encoding="ascii")
    try:
        temporary.rename(destination)
    except OSError:
        if not (destination / ".complete").is_file():
            raise
    print('{"phase":"runtime","step":"extract","status":"READY"}', flush=True)
    return destination


def dependencies(root):
    dependency_root = CACHE_HOME / "dependencies-requests-2.33.1"
    sys.path.insert(0, str(dependency_root))
    try:
        import requests
        if requests.__version__ == "2.33.1":
            return
    except ImportError:
        pass
    completed = subprocess.run(
        [sys.executable, "-m", "pip", "install", "--disable-pip-version-check",
         "--target", str(dependency_root), "--upgrade", "-r", str(root / "requirements-refresh.txt")],
        capture_output=True, timeout=600, check=False)
    if completed.returncode:
        raise RuntimeError("Cannot install refresh runtime dependencies.")
    importlib.invalidate_caches()
    # The download may have used the executor's preinstalled requests. Restart
    # automatically before any business work, with the pinned target on PATH.
    if "requests" in sys.modules:
        return True


def restart_with_dependencies(value):
    if os.environ.get("SMS_REFRESH_DEPENDENCY_RESTART") == "1":
        raise RuntimeError("Pinned dependency restart did not resolve requests.")
    environment = dict(os.environ)
    dependency_root = str(CACHE_HOME / "dependencies-requests-2.33.1")
    environment["PYTHONPATH"] = os.pathsep.join(
        part for part in (dependency_root, environment.get("PYTHONPATH", "")) if part
    )
    environment["SMS_REFRESH_DEPENDENCY_RESTART"] = "1"
    print('{"phase":"dependencies","status":"RESTARTING"}', flush=True)
    return subprocess.call([sys.executable, str(Path(__file__).resolve()), value], env=environment)


def submit_params(record_id, job_log_id, script_version, repo_file_path):
    import requests

    payload = {"recordId": record_id, "scriptVersion": script_version, "repoFilePath": repo_file_path}
    response = requests.post(
        SUBMIT_PARAMS_URL,
        json=payload,
        headers={"Content-Type": "application/json", "XXL_JOB_LOG_ID": job_log_id},
        timeout=60,
    )
    response.raise_for_status()
    result = response.json()
    if result.get("code") != "0000":
        raise RuntimeError("Platform receipt failed.")


def execute(value):
    print(f"原始参数：{value}")
    params = parameters(value)
    for name in ("appid", "app_version_old", "version_old"):
        if not params.get(name):
            raise SchedulerParameterError("Missing required historical parameter: " + name)
    operation = params.get("operation", "run")
    if operation not in {"inspect", "prepare", "publish", "run"}:
        raise SchedulerParameterError("Invalid refresh operation.")
    publication = params.get("publish", "true").lower()
    if publication not in {"true", "false"}:
        raise SchedulerParameterError("publish must be true or false.")
    if operation == "run" and publication == "false":
        operation = "prepare"
    if bool(params.get("app_version")) != bool(params.get("version")):
        raise SchedulerParameterError("Provide target app_version and version together.")
    if operation != "inspect" and not all(params.get(name) for name in ("app_version", "version")):
        raise SchedulerParameterError("Refresh requires target app_version and version.")
    if operation == "publish" and not params.get("refresh_id"):
        raise SchedulerParameterError("publish requires refresh_id.")
    DOWNLOAD_HEADERS.clear()
    if params.get("job_log_id", "").strip():
        DOWNLOAD_HEADERS["XXL_JOB_LOG_ID"] = params["job_log_id"].strip()
    print('{"phase":"runtime","status":"STARTED"}', flush=True)
    root = runtime()
    print('{"phase":"runtime","status":"READY"}', flush=True)
    print('{"phase":"dependencies","status":"STARTED"}', flush=True)
    if dependencies(root):
        return restart_with_dependencies(value)
    print('{"phase":"dependencies","status":"READY"}', flush=True)
    for import_root in (root, root / "lib", root / "vendor"):
        sys.path.insert(0, str(import_root))
    os.environ["MIB_CODEGEN_CORE_SRC"] = str(root / "vendor")
    # One standalone process owns this runtime, avoiding cross-version module reuse.
    module = importlib.import_module("refresh_risk_control_sms")
    result = module.run(
        app_id=params["appid"],
        app_version_old=params["app_version_old"],
        version_old=params["version_old"],
        app_version=params.get("app_version"),
        version=params.get("version"),
        operation=operation,
        refresh_id=params.get("refresh_id"),
        work_root=params.get("work_root") or str(CACHE_HOME / "work"),
        publish_authorized=publication == "true",
        gradle_java_home=params.get("gradle_java_home") or GLUE_DEFAULT_PARAMETERS["gradle_java_home"],
        android_sdk=params.get("android_sdk"),
        category_mapping=params.get("category_mapping"),
    )
    print(json.dumps({"job_id": result.job_id, "refresh_id": result.refresh_id, "status": result.status,
                      "delivery_path": getattr(result, "delivery_path", None),
                      "source_commit": getattr(result, "source_commit", None),
                      "tar_commit": getattr(result, "tar_commit", None)}), flush=True)
    if result.status == "COMPLETED" and all(params.get(k) for k in ("record_id", "job_log_id")):
        try:
            from lib.sms_refresh.models import Identity

            identity = Identity(params["appid"], params["app_version"], params["version"])
            submit_params(
                params["record_id"],
                params["job_log_id"],
                params.get("script_version", "sms-refresh-v1"),
                result.delivery_path or identity.tar_path,
            )
            print('{"phase":"callback","status":"COMPLETED"}', flush=True)
            print("[平台回调] submitParams 成功；交付路径已回写", flush=True)
        except Exception:
            print('{"status":"CALLBACK_PENDING","error_code":"CALLBACK_PENDING"}', flush=True)
            print("[平台回调] 交付已发布，回调待补交；请使用相同 refresh_id 恢复", flush=True)
            return 42
    elif result.status == "COMPLETED":
        missing = [name for name in ("record_id", "job_log_id") if not params.get(name)]
        print(json.dumps({"phase": "callback", "status": "SKIPPED", "missing_parameters": missing}), flush=True)
        print("[平台回调] 已跳过：缺少 " + "、".join(missing) + "；交付发布已完成", flush=True)
    return result.exit_code


def main():
    try:
        # XXL-JOB appends shard index/total after the single ENV_PARAM string.
        # Only argv[1] contains business parameters; do not join the tail.
        if len(sys.argv) < 2:
            print('{"status":"FAILED","error_code":"SCHEDULER_ARGUMENTS_INVALID","phase":"arguments"}', flush=True)
            return 1
        print(json.dumps({"phase": "bootstrap", "status": "STARTED", "revision": BOOTSTRAP_REVISION,
                          "python_version": list(sys.version_info[:3])}), flush=True)
        if sys.version_info < (3, 11):
            print('{"status":"FAILED","error_code":"RUNTIME_PYTHON_UNSUPPORTED","required_python":"3.11+"}', flush=True)
            return 1
        return execute(sys.argv[1])
    except Exception as error:
        # Parameters and uncontrolled exception strings may contain credentials.
        if isinstance(error, SchedulerParameterError):
            print(json.dumps({"status": "FAILED", "error_code": "INVALID_ARGUMENT", "phase": "arguments",
                              "message": str(error)}), flush=True)
            return 2
        if isinstance(error, RuntimeDownloadError):
            payload = {"status": "FAILED", "error_code": error.code, "phase": "runtime", "resource": error.resource}
            if error.http_status is not None:
                payload["http_status"] = error.http_status
            print(json.dumps(payload), flush=True)
            return 1
        models = sys.modules.get("lib.sms_refresh.models")
        if models and isinstance(error, models.RefreshError):
            print(json.dumps({"status": "FAILED", "error_code": error.code}), flush=True)
            return error.exit_code
        # Report only exception class, errno and our own code location. Never
        # print str(error), traceback source lines, locals or parameter values.
        payload = {"status": "FAILED", "error_code": "SCHEDULER_FAILED",
                   "exception_type": type(error).__name__, "revision": BOOTSTRAP_REVISION}
        if isinstance(getattr(error, "errno", None), int):
            payload["errno"] = error.errno
        trace = error.__traceback__
        while trace is not None:
            if trace.tb_frame.f_code.co_filename == __file__:
                payload["location"] = {"function": trace.tb_frame.f_code.co_name, "line": trace.tb_lineno}
            trace = trace.tb_next
        print(json.dumps(payload), flush=True)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
