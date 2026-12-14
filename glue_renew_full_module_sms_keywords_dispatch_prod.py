"""Independent refresh GLUE; load both checksum-verified launcher files."""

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
RUNTIME_SHA256 = ""
RUNTIME_CREDENTIALS = {'RC_GITLAB_USERNAME': 'appsync', 'RC_GITLAB_PASSWORD': 'xae9Yoyixae9Yoyi', 'RC_GITLAB_TOKEN': 'glpat-_jJsPb_Kwh1h4Ap2uETo', 'RC_SMS_FEISHU_APP_SECRET': 'Yqd1Oq5yGyJi5xY2WSpp0eWtITfU3r4G'}
RUNTIME_SIGNING_FILES = {'test.jks': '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', 'key.properties': 'DQpkZWJ1Zy5rZXlfZmlsZT0va2V5c3RvcmUvdGVzdC5qa3MNCmRlYnVnLmtleV9hbGlhcz10ZXN0DQpkZWJ1Zy5zdG9yZV9wYXNzd29yZD0xMjM0NTYNCmRlYnVnLmtleV9wYXNzd29yZD0xMjM0NTYNCg0KcmVsZWFzZS5rZXlfZmlsZT0va2V5c3RvcmUvdGVzdC5qa3MNCnJlbGVhc2Uua2V5X2FsaWFzPXRlc3QNCnJlbGVhc2Uuc3RvcmVfcGFzc3dvcmQ9MTIzNDU2DQpyZWxlYXNlLmtleV9wYXNzd29yZD0xMjM0NTYNCg=='}
SUBMIT_PARAMS_URL = "https://app.xcreditech.com/xxl-job-admin/aisolution/submitParams"


def load_launcher(name, directory, headers):
    base = RUNTIME_URL.rsplit("/", 1)[0]
    options = {"headers": {"Cache-Control": "no-cache", **headers}, "timeout": 600,
               "verify": os.environ.get("RC_RUNTIME_CA_FILE") or True, "allow_redirects": False}
    response = requests.get(base + "/" + name + ".sha256", **options)
    response.raise_for_status()
    digest = response.text.strip()
    if not re.fullmatch(r"[0-9a-f]{64}", digest):
        raise ValueError("Invalid launcher checksum")
    response = requests.get(base + "/" + name, **options)
    response.raise_for_status()
    source = response.content
    if len(source) > 1024 * 1024:
        raise ValueError("Launcher exceeded the size limit")
    if hashlib.sha256(source).hexdigest() != digest:
        raise ValueError("Launcher checksum mismatch")
    path = directory / name
    path.write_bytes(source)
    module_name = name.removesuffix(".py")
    spec = importlib.util.spec_from_file_location(module_name, path)
    module = importlib.util.module_from_spec(spec)
    exec(compile(source, str(path), "exec"), module.__dict__)
    sys.modules[module_name] = module
    return module


def parse_parameters(parameters):
    if isinstance(parameters, Mapping):
        return {
            str(key): str(value).lower() if isinstance(value, bool) else str(value)
            for key, value in parameters.items()
        }
    if not isinstance(parameters, str):
        raise ValueError("调度参数必须是字符串或字典")
    tokens = iter(shlex.split(parameters))
    data = {}
    for token in tokens:
        name, equal, value = token.removeprefix("--").partition("=")
        if not equal:
            value = next(tokens, None)
            if value is None or value.startswith("--"):
                raise ValueError("调度参数缺少值")
        if name in data:
            raise ValueError("重复调度参数")
        data[name] = unquote(value)
    return data


def submit_params(context, receipt, headers):
    path = receipt.get("delivery_path")
    if not path:
        raise ValueError("发布回执缺少交付路径")
    response = requests.post(
        SUBMIT_PARAMS_URL,
        json={"recordId": context["record_id"],
              "scriptVersion": context.get("script_version", "v1"),
              "repoFilePath": path},
        headers=headers, timeout=60,
        verify=os.environ.get("RC_RUNTIME_CA_FILE") or True, allow_redirects=False,
    )
    response.raise_for_status()
    body = response.json()
    if not isinstance(body, Mapping) or body.get("code") != "0000":
        raise ValueError("submitParams 返回失败")


def run_sms_refresh(parameters, *, check=True, result=None):
    try:
        context = parse_parameters(parameters)
    except ValueError:
        if check:
            raise
        print('{"status":"FAILED","error_code":"INVALID_ARGUMENT"}', file=sys.stderr, flush=True)
        return 2
    log_id = context.get("job_log_id")
    headers = {"XXL_JOB_LOG_ID": log_id} if log_id else {}
    # With an older runtime, forwarding record_id would also trigger its callback.
    runtime_parameters = dict(context)
    runtime_parameters.pop("record_id", None)
    receipt = {} if result is None else result
    with tempfile.TemporaryDirectory(prefix="sms-refresh-launcher-") as temporary:
        directory = Path(temporary)
        bootstrap = load_launcher("run_risk_control_scheduler.py", directory, headers)
        bootstrap.DOWNLOAD_HEADERS.update(headers)
        launcher = load_launcher("refresh_risk_control_sms_scheduler.py", directory, headers)
        code = launcher.run_scheduled_task(
            runtime_parameters, credentials=RUNTIME_CREDENTIALS, signing_files=RUNTIME_SIGNING_FILES,
            runtime_url=RUNTIME_URL, runtime_sha256=RUNTIME_SHA256, check=check, result=receipt,
        )
    if code or receipt.get("status") != "COMPLETED":
        return code
    if not (context.get("record_id") and log_id):
        print("[调度回调] 缺少 record_id 或 job_log_id，跳过 submitParams", flush=True)
        return code
    try:
        submit_params(context, receipt, headers)
    except (requests.RequestException, ValueError):
        receipt.update(status="CALLBACK_PENDING", exit_code=42)
        print('[调度回调] submitParams 失败', file=sys.stderr, flush=True)
        print('{"status":"CALLBACK_PENDING","exit_code":42}', flush=True)
        if check:
            raise RuntimeError("SMS refresh callback failed (exit code 42)") from None
        return 42
    print("[调度回调] submitParams 成功", flush=True)
    return code


def main():
    if len(sys.argv) < 2:
        return 2
    try:
        return run_sms_refresh(sys.argv[1], check=False)
    except Exception:
        # Remote/bootstrap exception bodies must not reach task logs.
        print('{"status":"FAILED","error_code":"RUNTIME_FAILED"}', file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
