#!/usr/bin/env python3
# -*- coding: utf-8 -*-
from __future__ import print_function

import argparse
import json
import logging
import shlex
import subprocess
import time
from collections import namedtuple
from typing import Optional, Any, Tuple, Dict

logger = logging.getLogger(__name__)
logger.setLevel(logging.DEBUG)
ch = logging.StreamHandler()
ch.setLevel(logging.DEBUG)
ch.setFormatter(logging.Formatter('%(asctime)s - %(filename)s:%(lineno)d - %(levelname)s - %(message)s'))
logger.addHandler(ch)


DEFAULT_AUTHORITY = "com.app.service.installer.data.provider"
DEFAULT_APP_PACKAGE = "com.app.service.installer"
DEFAULT_METHOD = "collectData"
DEFAULT_URI_PATH = "query"
REQUIRED_BOOLEAN_FIELDS = [
    "collectContacts",
    "collectAppList",
    "collectDeviceInfo",
    "collectCalendarInfo",
    "collectClipboardInfo",
    "collectLocationInfo",
]


_ContentProviderCallResult = namedtuple(
    "ContentProviderCallResult",
    ["command", "returncode", "stdout", "stderr"]
)


class ContentProviderCallResult(_ContentProviderCallResult):
    __slots__ = ()

    @property
    def ok(self):
        parsed = self.parsed_result
        return self.returncode == 0 and parsed is not None and parsed.get("status") == "success"

    @property
    def result_json(self):
        return extract_bundle_string_value(self.stdout, "result")

    @property
    def parsed_result(self):
        result_json = self.result_json
        if not result_json:
            return None
        try:
            return json.loads(result_json)
        except ValueError:
            return None


def call_data_provider(
        options,
        adb="adb",
        serial=None,
        authority=DEFAULT_AUTHORITY,
        app_package=DEFAULT_APP_PACKAGE,
        method=DEFAULT_METHOD,
        uri_path=DEFAULT_URI_PATH,
        timeout=120,
        start_timeout=10,
        retry_when_provider_missing=True) -> ContentProviderCallResult:
    """Call AppInstaller DataContentProvider via adb.

    Args:
        options: dict or JSON string of RiskDataCollectOptions. Required.
        adb: adb executable path.
        serial: optional adb device serial.
        authority: ContentProvider authority.
        app_package: package name used to wake app when provider is missing.
        method: ContentProvider call method.
        uri_path: ContentProvider uri path.
        timeout: subprocess timeout seconds.
        start_timeout: app launch timeout seconds when retrying provider missing.
        retry_when_provider_missing: start app and retry once if provider is missing.

    Returns:
        ContentProviderCallResult(command, returncode, stdout, stderr).

    Raises:
        ValueError: options is missing, invalid JSON, or schema validation failed.
    """
    options_dict, options_json = normalize_options(options)
    validate_options(options_dict)

    remote_command = [
        "content",
        "call",
        "--uri",
        "content://{0}/{1}".format(authority, uri_path),
        "--method",
        method,
        "--arg",
        options_json,
    ]

    command = [adb]
    if serial:
        command.extend(["-s", serial])
    command.extend(["shell", shell_quote_args(remote_command)])

    result = run_command(command, timeout)
    if retry_when_provider_missing and is_provider_missing(result) and app_package:
        start_app(adb, serial, app_package, timeout=start_timeout)
        time.sleep(1)
        result = run_command(command, timeout)

    return result


def run_command(command, timeout):
    completed = subprocess.Popen(
        command,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE
    )
    try:
        stdout_bytes, stderr_bytes = completed.communicate(timeout=timeout)
    except TypeError:
        stdout_bytes, stderr_bytes = completed.communicate()
    except subprocess.TimeoutExpired:
        completed.kill()
        completed.communicate()
        raise

    return ContentProviderCallResult(
        command=command,
        returncode=completed.returncode,
        stdout=_decode_output(stdout_bytes).strip(),
        stderr=_decode_output(stderr_bytes).strip(),
    )


def start_app(adb, serial, app_package, timeout=10):
    command = [adb]
    if serial:
        command.extend(["-s", serial])
    command.extend([
        "shell",
        "am start -a android.intent.action.MAIN -c android.intent.category.LAUNCHER -p {0}".format(
            shlex.quote(app_package)
        )
    ])
    return run_command(command, timeout)


def is_provider_missing(result):
    output = "{0}\n{1}".format(result.stdout, result.stderr).lower()
    return (
        "could not find provider" in output or
        "unable to find provider" in output or
        "failed to find provider" in output or
        "no content provider" in output
    )


def normalize_options(options):
    if options is None:
        raise ValueError("Missing required parameter: options")

    if isinstance(options, str):
        if not options.strip():
            raise ValueError("Missing required parameter: options")
        try:
            options_dict = json.loads(options)
        except ValueError as exc:
            raise ValueError("Invalid options JSON: {0}".format(exc))
        options_json = json.dumps(options_dict, ensure_ascii=False, separators=(",", ":"))
    elif isinstance(options, dict):
        options_dict = options
        options_json = json.dumps(options_dict, ensure_ascii=False, separators=(",", ":"))
    else:
        raise ValueError("options must be a JSON string or dict")

    return options_dict, options_json


def validate_options(options):
    require(isinstance(options, dict), "options must be a JSON object")

    country = require_key(options, "country")
    require(is_non_empty_string(country), "country is required")

    sms_options = require_key(options, "smsOptions")
    call_logs_options = require_key(options, "callLogsOptions")

    for field in REQUIRED_BOOLEAN_FIELDS:
        value = require_key(options, field)
        require(isinstance(value, bool), "{0} must be boolean".format(field))

    if sms_options is not None:
        validate_sms_options(sms_options)
    if call_logs_options is not None:
        validate_call_logs_options(call_logs_options)

    has_collect_target = sms_options is not None or call_logs_options is not None
    for field in REQUIRED_BOOLEAN_FIELDS:
        has_collect_target = has_collect_target or options[field]
    require(has_collect_target, "At least one collect option must be enabled")


def validate_sms_options(options):
    require(isinstance(options, dict), "smsOptions must be an object or null")
    full_collection = require_key(options, "fullCollection")
    require(isinstance(full_collection, bool), "smsOptions.fullCollection must be boolean")

    max_sms_count = require_key(options, "maxSmsCount")
    within_months = require_key(options, "withinMonths")
    require(max_sms_count is None or is_positive_int(max_sms_count),
            "smsOptions.maxSmsCount must be null or greater than 0")
    require(within_months is None or is_positive_int(within_months),
            "smsOptions.withinMonths must be null or greater than 0")


def validate_call_logs_options(options):
    require(isinstance(options, dict), "callLogsOptions must be an object or null")

    full_collection = require_key(options, "fullCollection")
    require(isinstance(full_collection, bool), "callLogsOptions.fullCollection must be boolean")

    emergency_contacts = require_key(options, "emergencyContacts")
    require(isinstance(emergency_contacts, list) and len(emergency_contacts) > 0,
            "callLogsOptions.emergencyContacts is required")
    for index, value in enumerate(emergency_contacts):
        require(isinstance(value, str),
                "callLogsOptions.emergencyContacts[{0}] must be string".format(index))

    collect_timestamp = require_key(options, "collectTimestamp")
    require(is_positive_int(collect_timestamp),
            "callLogsOptions.collectTimestamp must be greater than 0")

    algorithm = require_key(options, "algorithm")
    require(is_non_empty_string(algorithm), "callLogsOptions.algorithm is required")

    encoding = require_key(options, "encoding")
    require(encoding is None or isinstance(encoding, str),
            "callLogsOptions.encoding must be string or null")

    key = require_key(options, "key")
    require(key is None or isinstance(key, str), "callLogsOptions.key must be string or null")

    max_call_log_count = require_key(options, "maxCallLogCount")
    require(max_call_log_count is None or is_positive_int(max_call_log_count),
            "callLogsOptions.maxCallLogCount must be null or greater than 0")


def require_key(options, key):
    if key not in options:
        raise ValueError("Missing required field: {0}".format(key))
    return options[key]


def require(condition, message):
    if not condition:
        raise ValueError(message)


def is_non_empty_string(value):
    return isinstance(value, str) and bool(value.strip())


def is_positive_int(value):
    return type(value) is int and value > 0


def _decode_output(output):
    if output is None:
        return ""
    if isinstance(output, str):
        return output
    return output.decode("utf-8", "replace")


def extract_bundle_string_value(stdout, key) -> Optional[str]:
    if not stdout:
        return None

    marker = key + "="
    start = stdout.find(marker)
    if start < 0:
        return None
    start += len(marker)

    end = stdout.rfind("}]")
    if end < start:
        end = len(stdout)
    return stdout[start:end]


def shell_quote_args(args):
    return " ".join(shlex.quote(arg) for arg in args)


def load_options(path):
    if not path:
        raise ValueError("Missing required argument: --options")
    try:
        with open(path, "r") as file_obj:
            return json.load(file_obj)
    except ValueError as exc:
        raise ValueError("Invalid options JSON file: {0}".format(exc))


def main() -> Tuple[int, Optional[Dict[str, Any]]]:
    parser = argparse.ArgumentParser(description="Call AppInstaller DataContentProvider via adb.")
    parser.add_argument("--options", required=True, help="Path to DataCollectOptions JSON file.")
    parser.add_argument("--adb", default="adb", help="adb executable path.")
    parser.add_argument("--serial", help="adb device serial.")
    parser.add_argument("--authority", default=DEFAULT_AUTHORITY)
    parser.add_argument("--package", default=DEFAULT_APP_PACKAGE,
                        help="App package to launch before retrying when provider is missing.")
    parser.add_argument("--no-retry-start", action="store_true",
                        help="Do not launch app and retry when provider is missing.")
    parser.add_argument("--method", default=DEFAULT_METHOD)
    parser.add_argument("--timeout", type=int, default=120)
    parser.add_argument("--start-timeout", type=int, default=10,
                        help="Timeout seconds for launching app before retry.")
    args = parser.parse_args()

    try:
        result = call_data_provider(
            load_options(args.options),
            adb=args.adb,
            serial=args.serial,
            authority=args.authority,
            app_package=args.package,
            method=args.method,
            timeout=args.timeout,
            start_timeout=args.start_timeout,
            retry_when_provider_missing=not args.no_retry_start,
        )
    except ValueError as exc:
        logger.error("error: {0}".format(exc))
        return 1, None

    parsed_result = result.parsed_result
    if parsed_result is not None:
        if parsed_result["status"] == "success":
            return 0, parsed_result["data"]
        return 1, parsed_result["error"]
    else:
        return 1, None


if __name__ == "__main__":
    result, data = main()
    logger.info(json.dumps(data))
    SystemExit(result)
    # try:
    #     result = call_data_provider(
    #         load_options("./call_data_provider_options.json"),
    #         adb="adb",
    #         serial="11038643AT000055"
    #     )
    #     parsed_result = result.parsed_result
    #     if parsed_result is not None:
    #         if parsed_result["status"] == "success":
    #             logger.info(json.dumps(parsed_result["data"]))
    #         else:
    #             logger.error(json.dumps(parsed_result["error"]))
    #     elif result.stderr:
    #         logger.error(result.stderr)
    # except ValueError as exc:
    #     logger.error("error: {0}".format(exc))


# python3 call_data_provider.py --options ./call_data_provider_options.json