
from __future__ import annotations

import hashlib
import importlib
import logging
import os
import re
import secrets
import shlex
import shutil
import subprocess
import sys
import tarfile
import tempfile
import urllib.parse
from pathlib import Path

import requests


LOGGER = logging.getLogger(__name__)
LOGGER.setLevel(logging.DEBUG)
if not LOGGER.handlers:
    _handler = logging.StreamHandler()
    _handler.setLevel(logging.DEBUG)
    _handler.setFormatter(
        logging.Formatter("%(asctime)s - %(filename)s:%(lineno)d - %(levelname)s - %(message)s")
    )
    LOGGER.addHandler(_handler)
LOGGER.propagate = False

SCRIPT_DIR = Path(__file__).resolve().parent
BASE_LIB_URL = "https://app.xcreditech.com/build_tool/tool/base_lib.py"

PROJECT_FILE_BASE_URL = "http://localhost:8089/xxl-job-admin/build_tool/tool/ai_context_isolation_script"
RUNTIME_ARCHIVE_NAME = "context_isolation_script.tar"
SUBMIT_PARAMS_URL = "http://localhost:8089/xxl-job-admin/aisolution/submitParams"

# Temporary until the scheduler provides MIB_OPEN_AI_KEY securely.
_TEMPORARY_API_KEY = "sk-rkEEbSQJzcN18HkylfSa4A"

# Scheduler-only defaults. Keep a value empty to use run_context_isolation.run()
# defaults. A non-empty platform parameter always takes precedence.
GLUE_DEFAULT_PARAMETERS = {
    "reasoning": "medium",
    "max_retries": "3",
    "test_mode": "jvm",
    # "skip_tests": "",
    # "analyze_readme": "",
    # "app_output_root": "",
    # "app_config": "",
    # "publish_repo_url": "",
    # "publish_branch": "",
    # "skip_publish": "",
    # "overwrite_publish_branch": "",
    "dynamic_key_count": "4-7",
    "script_version": "v4",
}

RUNTIME_DEPENDENCY_DIR = SCRIPT_DIR / ".context_isolation_dependencies"
RUNTIME_ARCHIVE_PATH = SCRIPT_DIR / RUNTIME_ARCHIVE_NAME
RUNTIME_PROJECTS_DIR = SCRIPT_DIR / ".context_isolation_runtime"
RUNTIME_REQUIREMENTS = {
    "openai": "openai==2.36.0",
    "jsonschema": "jsonschema==4.26.0",
}

TRUE_VALUES = {"1", "true", "yes", "y", "on"}
FALSE_VALUES = {"0", "false", "no", "n", "off", ""}


def submit_params(record_id, headers=None, request_post=requests.post, **params):
    payload = {"recordId": str(record_id)}
    payload.update(
        {key: "" if value is None else str(value) for key, value in params.items()}
    )
    request_headers = {"Content-Type": "application/json"}
    if headers:
        request_headers.update(headers)
    response = request_post(
        SUBMIT_PARAMS_URL,
        json=payload,
        headers=request_headers,
        timeout=60,
    )
    response.raise_for_status()
    result = response.json()
    if result.get("code") != "0000":
        raise RuntimeError(f"submitParams failed: {result}")
    return result


def _download_file(url: str, destination: Path, job_log_id: str | None) -> None:
    headers = {"XXL_JOB_LOG_ID": str(job_log_id)} if job_log_id else {}
    response = requests.get(url, headers=headers, stream=False, timeout=600)
    if response.status_code != 200:
        raise RuntimeError(
            f"Download failed: path={destination.name}, "
            f"status={response.status_code}, response={response.text[:500]}"
        )

    destination.parent.mkdir(parents=True, exist_ok=True)
    temporary = destination.with_name(f"{destination.name}.download")
    try:
        temporary.write_bytes(response.content)
        os.replace(temporary, destination)
    finally:
        if temporary.exists():
            temporary.unlink()
    LOGGER.debug("Downloaded %s", destination.relative_to(SCRIPT_DIR))


def _extract_job_log_id(env_parameter: str) -> str | None:
    match = re.search(r"(?:^|\s)--job_log_id=(\d+)(?=\s|$)", env_parameter)
    return match.group(1) if match else None


def _normalize_env_parameter(env_parameter: str) -> str:
    return re.sub(r"\s+", " ", str(env_parameter or "")).strip()


def _build_base_lib_env_parameter(env_parameter: str, job_log_id: str) -> str:
    params = parse_scheduler_parameters(_normalize_env_parameter(env_parameter))
    base_params = [f"--job_log_id={job_log_id}"]
    for name in ("--job_group", "--webhook"):
        if name in params:
            base_params.append(f"{name}={params[name] or ''}")
    return " ".join(base_params)


def _bootstrap_base_lib(env_parameter: str, job_log_id: str):
    base_lib_env_parameter = _build_base_lib_env_parameter(env_parameter, job_log_id)
    base_lib_path = SCRIPT_DIR / "base_lib.py"
    _download_file(BASE_LIB_URL, base_lib_path, job_log_id)
    if str(SCRIPT_DIR) not in sys.path:
        sys.path.insert(0, str(SCRIPT_DIR))
    importlib.invalidate_caches()
    base_lib = importlib.import_module("base_lib")
    base_lib.init_env_param(env_parameter=base_lib_env_parameter)
    return base_lib


def _project_file_url(relative_path: str) -> str:
    base_url = PROJECT_FILE_BASE_URL.strip().rstrip("/")
    if not base_url:
        raise ValueError("PROJECT_FILE_BASE_URL is empty; fill it before scheduling this script.")
    encoded_path = urllib.parse.quote(relative_path.replace("\\", "/"), safe="/")
    return f"{base_url}/{encoded_path}"


def _runtime_archive_digest(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as stream:
        for block in iter(lambda: stream.read(1024 * 1024), b""):
            digest.update(block)
    return digest.hexdigest()


def _safe_extract_runtime_archive(archive_path: Path) -> Path:
    digest = _runtime_archive_digest(archive_path)
    destination = RUNTIME_PROJECTS_DIR / digest
    marker = destination / ".complete"
    if marker.is_file():
        return destination

    RUNTIME_PROJECTS_DIR.mkdir(parents=True, exist_ok=True)
    temporary = Path(tempfile.mkdtemp(prefix="extract-", dir=RUNTIME_PROJECTS_DIR))
    try:
        root = temporary.resolve()
        with tarfile.open(archive_path, "r:*") as archive:
            members = archive.getmembers()
            if len(members) > 10000:
                raise ValueError("Runtime archive contains too many members.")
            total_size = 0
            names = set()
            for member in members:
                name = member.name.replace("\\", "/")
                parts = tuple(
                    part for part in name.split("/") if part not in ("", ".")
                )
                if not parts or ".." in parts or name.startswith("/"):
                    raise ValueError(f"Unsafe runtime archive member: {member.name}")
                normalized = "/".join(parts)
                if normalized in names:
                    raise ValueError(f"Duplicate runtime archive member: {member.name}")
                names.add(normalized)
                if member.issym() or member.islnk() or member.isdev() or member.isfifo():
                    raise ValueError(
                        f"Unsupported runtime archive member: {member.name}"
                    )
                if not member.isdir() and not member.isfile():
                    raise ValueError(
                        f"Unsupported runtime archive member: {member.name}"
                    )
                total_size += member.size
                if total_size > 1024 * 1024 * 1024:
                    raise ValueError("Runtime archive expands beyond 1 GiB.")
                target = temporary.joinpath(*parts).resolve()
                target.relative_to(root)
                if member.isdir():
                    target.mkdir(parents=True, exist_ok=True)
                    continue
                target.parent.mkdir(parents=True, exist_ok=True)
                source = archive.extractfile(member)
                if source is None:
                    raise ValueError(f"Unreadable runtime archive member: {member.name}")
                with source, target.open("wb") as output:
                    shutil.copyfileobj(source, output)

        if not (temporary / "run_context_isolation.py").is_file():
            raise ValueError("Runtime archive is missing run_context_isolation.py.")
        marker_text = digest + "\n"
        (temporary / ".complete").write_text(marker_text, encoding="utf-8")
        try:
            os.replace(temporary, destination)
        except OSError:
            if not marker.is_file():
                raise
        return destination
    finally:
        if temporary.exists():
            shutil.rmtree(temporary, ignore_errors=True)


def _prepare_runtime_project(job_log_id: str | None) -> Path:
    _download_file(
        _project_file_url(RUNTIME_ARCHIVE_NAME),
        RUNTIME_ARCHIVE_PATH,
        job_log_id,
    )
    project_root = _safe_extract_runtime_archive(RUNTIME_ARCHIVE_PATH)
    for import_root in (project_root, project_root / "lib"):
        value = str(import_root)
        if value not in sys.path:
            sys.path.insert(0, value)
    importlib.invalidate_caches()
    return project_root


def _missing_runtime_modules() -> list[str]:
    importlib.invalidate_caches()
    return [
        module_name
        for module_name in RUNTIME_REQUIREMENTS
        if importlib.util.find_spec(module_name) is None
    ]


def _ensure_runtime_dependencies() -> None:
    dependency_path = str(RUNTIME_DEPENDENCY_DIR)
    if dependency_path not in sys.path:
        sys.path.insert(0, dependency_path)
    missing_modules = _missing_runtime_modules()
    if not missing_modules:
        return

    RUNTIME_DEPENDENCY_DIR.mkdir(parents=True, exist_ok=True)
    requirements = [RUNTIME_REQUIREMENTS[name] for name in missing_modules]
    LOGGER.info("Installing missing runtime dependencies: %s", ", ".join(missing_modules))
    result = subprocess.run(
        [
            sys.executable,
            "-m",
            "pip",
            "install",
            "--disable-pip-version-check",
            "--upgrade",
            "--target",
            dependency_path,
            *requirements,
        ],
        stdout=subprocess.PIPE,
        stderr=subprocess.STDOUT,
        text=True,
        timeout=600,
        check=False,
    )
    if result.returncode != 0:
        raise RuntimeError(
            "Unable to install runtime dependencies into the scheduler directory "
            f"(pip exit code {result.returncode})."
        )
    remaining = _missing_runtime_modules()
    if remaining:
        raise RuntimeError(
            "Runtime dependencies remain unavailable after installation: "
            + ", ".join(remaining)
        )


def _split_env_parameter(env_parameter: str) -> list[str]:
    tokens = shlex.split(env_parameter, posix=os.name != "nt")
    if os.name == "nt":
        return [token[1:-1] if len(token) >= 2 and token[0] == token[-1] == '"' else token for token in tokens]
    return tokens


def parse_scheduler_parameters(env_parameter: str) -> dict[str, str | None]:
    params: dict[str, str | None] = {}
    for token in _split_env_parameter(env_parameter.strip()):
        if not token.startswith("--"):
            LOGGER.debug("Ignoring non-option scheduler token.")
            continue
        if "=" in token:
            name, value = token.split("=", 1)
            params[name] = value
        else:
            params[token] = None
    return params


def _optional_boolean(params: dict[str, str | None], name: str) -> bool:
    value = params.get(name)
    if value is None:
        return name in params
    normalized = str(value).strip().lower()
    if normalized in TRUE_VALUES:
        return True
    if normalized in FALSE_VALUES:
        return False
    raise ValueError(f"{name} must be a boolean value, got: {value}")


def _required_parameter(params: dict[str, str | None], *names: str) -> str:
    value = next((params.get(name) for name in names if params.get(name)), None)
    if value is None or not value.strip():
        raise ValueError(f"Scheduler parameter {names[0]} is required.")
    return value.strip()


def _configured_parameter(params, option_name, default_name=None):
    value = params.get(option_name)
    if value is not None and str(value).strip():
        return str(value).strip()
    configured = GLUE_DEFAULT_PARAMETERS.get(default_name or option_name.removeprefix("--"), "")
    return str(configured or "").strip() or None


def _configured_boolean(params, option_name, default_name=None):
    value = params.get(option_name)
    if value is None and option_name not in params:
        value = GLUE_DEFAULT_PARAMETERS.get(
            default_name or option_name.removeprefix("--"),
            "",
        )
    if value is None:
        return True
    normalized = str(value).strip().lower()
    if not normalized:
        return None
    if normalized in TRUE_VALUES:
        return True
    if normalized in FALSE_VALUES:
        return False
    raise ValueError(f"{option_name} must be a boolean value, got: {value}")


def _resolve_dynamic_key_count(value, randbelow=None):
    """Resolve a positive integer or an inclusive range such as ``4-7``."""
    if value is None:
        return None

    normalized = str(value).strip()
    match = re.fullmatch(r"(\d+)(?:\s*-\s*(\d+))?", normalized)
    if not match:
        raise ValueError(
            "--dynamic_key_count must be a positive integer or an inclusive "
            f"range such as 4-7, got: {value}"
        )

    minimum = int(match.group(1))
    maximum = int(match.group(2) or minimum)
    if minimum <= 0 or maximum <= 0:
        raise ValueError("--dynamic_key_count values must be positive integers.")
    if minimum > maximum:
        raise ValueError(
            "--dynamic_key_count range minimum must not exceed its maximum, "
            f"got: {value}"
        )
    if minimum == maximum:
        return minimum

    choose_offset = randbelow or secrets.randbelow
    return minimum + choose_offset(maximum - minimum + 1)


def _resolve_scheduler_versions(params):
    """Resolve independent platform, generation, and script version values."""
    app_version = _required_parameter(params, "--app_version", "--app-version")
    version = _required_parameter(params, "--version")
    script_version = _configured_parameter(params, "--script_version")
    if script_version is None:
        script_version = _configured_parameter(params, "--script-version")
    return app_version, version, script_version


def execute(env_parameter: str) -> int:
    env_parameter = _normalize_env_parameter(env_parameter)
    LOGGER.info("env_parameter: %s", env_parameter)
    params = parse_scheduler_parameters(env_parameter)
    job_log_id = _extract_job_log_id(env_parameter)
    record_id = str(params.get("--record_id") or "").strip() or None
    app_version, version, script_version = _resolve_scheduler_versions(params)
    LOGGER.info("record_id: %s", record_id)
    LOGGER.info("job_log_id: %s", job_log_id)
    LOGGER.info("app_version: %s", app_version)
    LOGGER.info("version: %s", version)
    LOGGER.info("script_version: %s", script_version)
    if job_log_id:
        _bootstrap_base_lib(env_parameter, job_log_id)
    else:
        LOGGER.info("Skipping base_lib initialization because job_log_id is unavailable.")
    _prepare_runtime_project(job_log_id)
    _ensure_runtime_dependencies()

    app_id = _required_parameter(params, "--appId", "--appid")
    language = params.get("--language") or "kotlin"
    test_mode = _configured_parameter(params, "--test_mode")
    reasoning = _configured_parameter(params, "--reasoning")
    max_retries = _configured_parameter(params, "--max_retries")
    dynamic_key_count_value = _configured_parameter(params, "--dynamic_key_count")
    dynamic_key_count = _resolve_dynamic_key_count(dynamic_key_count_value)
    delivery_id = f"{app_id}-{app_version}-{version}"
    repo_file_path = f"{app_id}/{delivery_id}.tar"
    LOGGER.info(
        "Starting context isolation: appId=%s app_version=%s script_version=%s "
        "language=%s test_mode=%s dynamic_key_count=%s job_id=%s",
        app_id,
        app_version,
        script_version,
        language,
        test_mode or "<run default>",
        dynamic_key_count if dynamic_key_count is not None else "<run default>",
        delivery_id,
    )

    importlib.invalidate_caches()
    import run_context_isolation

    run_kwargs = dict(
        app_id=app_id,
        version=version,
        api_key=_TEMPORARY_API_KEY,
        language=language,
    )
    optional_values = {
        "app_version": app_version,
        "script_version": script_version,
        "reasoning": reasoning,
        "max_retries": int(max_retries) if max_retries is not None else None,
        "test_mode": test_mode,
        "app_output_root": _configured_parameter(params, "--app_output_root"),
        "app_config": _configured_parameter(params, "--app_config"),
        "publish_repo_url": _configured_parameter(params, "--publish_repo_url"),
        "publish_branch": _configured_parameter(params, "--publish_branch"),
        "dynamic_key_count": dynamic_key_count,
    }
    for name, value in optional_values.items():
        if value is not None:
            run_kwargs[name] = value
    boolean_values = {
        "skip_tests": _configured_boolean(params, "--skip_tests"),
        "analyze_readme": _configured_boolean(params, "--analyze_readme"),
        "skip_publish": _configured_boolean(params, "--skip_publish"),
        "overwrite_publish_branch": _configured_boolean(
            params, "--overwrite_publish_branch"
        ),
    }
    for name, value in boolean_values.items():
        if value is not None:
            run_kwargs[name] = value
    exit_code = run_context_isolation.run(**run_kwargs)
    LOGGER.info("Context isolation finished with exit code %d.", exit_code)
    if record_id and job_log_id and script_version:
        submit_params(
            record_id=record_id,
            headers={"XXL_JOB_LOG_ID": job_log_id},
            scriptVersion=script_version,
            repoFilePath=repo_file_path,
        )
    else:
        missing = []
        if not record_id:
            missing.append("record_id")
        if not job_log_id:
            missing.append("job_log_id")
        if not script_version:
            missing.append("script_version")
        LOGGER.info(
            "Skipping submitParams because scheduler parameter(s) are unavailable: %s.",
            ", ".join(missing),
        )
    return exit_code


def main() -> int:
    if len(sys.argv) < 2:
        LOGGER.error("Missing scheduler ENV_PARAM argument.")
        return 1
    env_parameter = sys.argv[1]
    try:
        return execute(env_parameter)
    except Exception:
        LOGGER.exception("Context isolation scheduler execution failed.")
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
