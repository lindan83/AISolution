#!/bin/bash
set -o pipefail

echo "xxl-job: Start To Schedule"

mask_public_check_param() {
    printf '%s' "$1" | sed -E 's#(--gitlab=https?://[^:/[:space:]]+:)[^@[:space:]]+@#\1***@#g'
}

if [ -n "$1" ];then
  echo "存在自定义参数,设置到环境变量 $(mask_public_check_param "$1")"
  export PUBLIC_CHECK_PARAM="$1"
fi

extract_public_check_param() {
    printf '%s' "${PUBLIC_CHECK_PARAM}" | tr ' ' '\n' | awk -F= -v key="$1" '$1 == key {print $2; exit}'
}

callback_public_check_fail() {
    public_job_log_id=$(extract_public_check_param "--publicJobLogId")
    check_job_log_id=$(extract_public_check_param "--job_log_id")
    if [ -n "${public_job_log_id}" ] && [ -n "${check_job_log_id}" ];then
        curl -sS -X POST "https://app.xcreditech.com/xxl-job-admin/apk/publicApkCheckFail" \
            -H "XXL_JOB_LOG_ID: ${check_job_log_id}" \
            --data-urlencode "publicJobLogId=${public_job_log_id}" >/dev/null || true
    fi
}

on_exit() {
    code=$?
    if [ ${code} -ne 0 ];then
        callback_public_check_fail
    fi
    exit ${code}
}

trap on_exit EXIT

SCRIPT_DIR="$(cd "$(dirname "$0")" && pwd)"
cd "${SCRIPT_DIR}"

if [[ "${PUBLIC_CHECK_PARAM}" == *"--play_store_info="* ]];then
    curl -fsSL "https://app.xcreditech.com/build_tool/tool/ai_solution/openhands_utils.py" -o "openhands_utils.py"
    if [[ $? -ne 0 ]];then
        echo "Download scripts to Check Google Play Fail"
        exit 1
    fi
    curl -fsSL "https://app.xcreditech.com/build_tool/tool/check_google_play.py" -o "check_google_play.py"
    if [[ $? -ne 0 ]];then
        echo "Download scripts to Check Google Play Fail"
        exit 1
    fi
    export LLM_API_KEY="sk-rkEEbSQJzcN18HkylfSa4A"
    export LLM_MODEL="mib-gpt-6.2-sol"
    export LLM_PROVIDER="openai"
    export LLM_BASE_URL="https://aiproxy.xcreditech.com/v1"
fi

curl -fsSL "https://app.xcreditech.com/build_tool/tool/check_public_apk.py" -o "check_public_apk.py"
if [[ $? -ne 0 ]];then
    echo "Download Check Public APK Script Fail"
    exit 1
fi

python3 "check_public_apk.py"
if [[ $? -ne 0 ]];then
    echo "Check Public APK Fail"
    exit 1
fi
echo "Check Public APK Job Success"
exit 0
