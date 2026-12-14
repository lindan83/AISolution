"""Embedded GLUE: private settings and a small verified launcher invocation."""

from __future__ import annotations

import hashlib
import importlib.util
import os
import re
import shlex
import sys
import tempfile
from collections.abc import Mapping
from pathlib import Path
from urllib.parse import unquote

import requests

RUNTIME_URL = "https://app.xcreditech.com/build_tool/tool/ai_risk_control/risk_control_runtime.tar"
RUNTIME_SHA256 = ""  # Optional runtime pin; ordinary releases follow the published checksum.
RUNTIME_CREDENTIALS = {'MIB_OPEN_AI_KEY': 'sk-rkEEbSQJzcN18HkylfSa4A', 'RC_GITLAB_USERNAME': 'appsync', 'RC_GITLAB_PASSWORD': 'xae9Yoyixae9Yoyi', 'RC_GITLAB_TOKEN': 'glpat-_jJsPb_Kwh1h4Ap2uETo', 'RC_FEISHU_APP_ID': 'cli_a77c8f862db7d00d', 'RC_FEISHU_APP_SECRET': 'Yqd1Oq5yGyJi5xY2WSpp0eWtITfU3r4G', 'RC_SMS_FEISHU_APP_SECRET': 'Yqd1Oq5yGyJi5xY2WSpp0eWtITfU3r4G', 'RC_DEVICE_FEISHU_APP_SECRET': 'Yqd1Oq5yGyJi5xY2WSpp0eWtITfU3r4G'}
RUNTIME_SIGNING_FILES = {'test.jks': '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', 'key.properties': 'DQpkZWJ1Zy5rZXlfZmlsZT0va2V5c3RvcmUvdGVzdC5qa3MNCmRlYnVnLmtleV9hbGlhcz10ZXN0DQpkZWJ1Zy5zdG9yZV9wYXNzd29yZD0xMjM0NTYNCmRlYnVnLmtleV9wYXNzd29yZD0xMjM0NTYNCg0KcmVsZWFzZS5rZXlfZmlsZT0va2V5c3RvcmUvdGVzdC5qa3MNCnJlbGVhc2Uua2V5X2FsaWFzPXRlc3QNCnJlbGVhc2Uuc3RvcmVfcGFzc3dvcmQ9MTIzNDU2DQpyZWxlYXNlLmtleV9wYXNzd29yZD0xMjM0NTYNCg=='}
DEFAULT_SCRIPT_VERSION = "v2"
RISK_CONTROL_SUBMIT_PARAMS_URL = "https://app.xcreditech.com/xxl-job-admin/aisolution/submitParams"


def run_risk_control(parameters: str | Mapping[str, object], *, check: bool = True) -> int:
    """Fetch the verified scheduler entry; all runtime preparation lives in that script."""
    if isinstance(parameters, Mapping):
        parameters = dict(parameters)
        context = parameters
    elif isinstance(parameters, str):
        context = {
            token.partition("=")[0].removeprefix("--"): unquote(token.partition("=")[2])
            for token in shlex.split(parameters)
        }
    else:
        raise ValueError("Scheduler parameters must be a string or mapping")
    if "script_version" not in context:
        context["script_version"] = DEFAULT_SCRIPT_VERSION
        if isinstance(parameters, str):
            parameters = f"{parameters} --script_version={shlex.quote(DEFAULT_SCRIPT_VERSION)}"
    log_id = context.get("job_log_id")
    url = RUNTIME_URL.rsplit("/", 1)[0] + "/run_risk_control_scheduler.py"
    headers = {"Cache-Control": "no-cache"}
    if log_id:
        headers["XXL_JOB_LOG_ID"] = str(log_id)
    options = {"headers": headers, "timeout": 600, "verify": os.environ.get("RC_RUNTIME_CA_FILE") or True}
    with requests.get(url + ".sha256", **options) as response:
        response.raise_for_status()
        digest = response.text.strip()
    if not re.fullmatch(r"[0-9a-f]{64}", digest):
        raise ValueError("Scheduler entry SHA-256 is invalid")
    with requests.get(url, stream=True, **options) as response:
        response.raise_for_status()
        chunks, size = [], 0
        for chunk in response.iter_content(chunk_size=65536):
            size += len(chunk)
            if size > 1024 * 1024:
                raise ValueError("Scheduler entry exceeded the size limit")
            chunks.append(chunk)
    source = b"".join(chunks)
    if hashlib.sha256(source).hexdigest() != digest:
        raise ValueError("Scheduler entry SHA-256 mismatch")
    cache = Path(os.environ.get("RC_RUNTIME_CACHE") or Path.home() / ".cache/risk_control_runtime")
    target = cache.expanduser().resolve() / "launchers" / digest / "run_risk_control_scheduler.py"
    target.parent.mkdir(parents=True, exist_ok=True)
    if not target.is_file() or hashlib.sha256(target.read_bytes()).hexdigest() != digest:
        with tempfile.NamedTemporaryFile(dir=target.parent, delete=False) as temporary:
            temporary.write(source)
        os.replace(temporary.name, target)
    spec = importlib.util.spec_from_file_location(f"_risk_control_scheduler_{digest}", target)
    if spec is None or spec.loader is None:
        raise RuntimeError("Could not load the scheduler entry")
    scheduler = importlib.util.module_from_spec(spec)
    # Execute the verified source bytes without reusing a cached .pyc.
    exec(compile(source, str(target), "exec"), scheduler.__dict__)
    result = {}
    code = scheduler.run_scheduled_task(
        parameters, credentials=RUNTIME_CREDENTIALS, signing_files=RUNTIME_SIGNING_FILES,
        runtime_url=RUNTIME_URL, runtime_sha256=RUNTIME_SHA256, check=check, result=result,
    )
    publishing = str(context.get("publish", True)).lower() in {"true", "1"}
    if code == 0 and publishing and context.get("record_id") and log_id:
        receipt = result.get("publication", {})
        if not all(receipt.get(name) for name in ("source", "tar", "feishu")):
            raise RuntimeError("Publication receipt is incomplete; submitParams was not called")
        response = requests.post(
            RISK_CONTROL_SUBMIT_PARAMS_URL,
            headers={"XXL_JOB_LOG_ID": str(log_id)},
            json={
                "recordId": str(context["record_id"]),
                "scriptVersion": str(context["script_version"]),
                "repoFilePath": receipt["tar"],
            },
            timeout=60, verify=options["verify"], allow_redirects=False,
        )
        if response.status_code != 200 or response.json().get("code") != "0000":
            raise RuntimeError(f"submitParams failed (HTTP {response.status_code})")
    return code


def main() -> int:
    if len(sys.argv) < 2:
        raise ValueError("Missing XXL-JOB ENV_PARAM argument")
    return run_risk_control(sys.argv[1], check=False)


if __name__ == "__main__":
    raise SystemExit(main())
