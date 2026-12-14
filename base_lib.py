import os,sys,shutil
import requests
import json
import logging
import re
from datetime import datetime
import urllib.parse
import hashlib
from git import Repo
import copy
import platform
import subprocess
import codecs
import chardet
import time
import shlex
from io import BytesIO
from urllib.parse import urlparse, unquote

logger = logging.getLogger(__name__)
logger.setLevel(logging.DEBUG)
ch = logging.StreamHandler()
ch.setLevel(logging.DEBUG)
ch.setFormatter(logging.Formatter('%(asctime)s - %(filename)s:%(lineno)d - %(levelname)s - %(message)s'))
logger.addHandler(ch)

#编译Lib地址，如果没有安装则会下载到当前地址进行解压
COMPILE_LIB_DIR=os.path.normpath("/data/app/")
if os.environ.get("COMPILE_LIB_DIR"):
    COMPILE_LIB_DIR = os.environ.get("COMPILE_LIB_DIR")

#环境配置参数
# COMPILE_LIB_DIR="/Users/kendly/Documents/tool/xxl-job/apk_build/depend_build_tool/"
#JDK安装地址，不同版本软链到这个地址上
COMPILE_JDK_DIR=os.path.join(COMPILE_LIB_DIR, "jdk-17")
#android SDK的地址，不同版本软链到这个地址上
ANDROID_ADK_DIR=os.path.join(COMPILE_LIB_DIR, "android_sdk")
#flutter 的地址，不疼版本软链到这个地址上
COMPILE_FLUTTER_DIR = os.path.join(COMPILE_LIB_DIR, "flutter-3")

#BUILD APK配置文件主机地址
BUILD_APK_CONFIG_HOST = "https://app.xcreditech.com"

APKTOOL_JAR_DOWNLOAD_URL = BUILD_APK_CONFIG_HOST + "/build_tool/tool/apktool.jar"
APKTOOL_DOWNLOAD_URL = BUILD_APK_CONFIG_HOST + "/build_tool/tool/apktool"

JOB_LOG_INFO_URL = BUILD_APK_CONFIG_HOST + "/xxl-job-admin/joblog/internalLogInfo"
JOB_LOG_LIST_BY_JOB_URL = BUILD_APK_CONFIG_HOST + "/xxl-job-admin/joblog/internalGetJobLogById"
JOB_LIST_BY_GROUP_URL = BUILD_APK_CONFIG_HOST + "/xxl-job-admin/joblog/internalGetJobsByGroup"
JOB_LOG_LIST_BY_GROUP_URL = BUILD_APK_CONFIG_HOST + "/xxl-job-admin/joblog/internalGetJobLogListByGroup"
PLATFORM_GET_APK_GITLAB_URL=BUILD_APK_CONFIG_HOST + "/xxl-job-admin/apk/internalApkGitlab"
JOB_GROUP_LIST_URL = BUILD_APK_CONFIG_HOST + "/xxl-job-admin/jobgroup/internalJobGroupList"
JOB_ACCOUNT_LIST_URL = BUILD_APK_CONFIG_HOST + "/xxl-job-admin/jobaccount/satelliteJobAccountList"
APK_JOBG_LOG_LIST = BUILD_APK_CONFIG_HOST + "/xxl-job-admin/apk/apkBuildSuccList"
UPLOAD_APK_ADDITIONAL = BUILD_APK_CONFIG_HOST + "/xxl-job-admin/apk/uploadApkAdditional"
DOWNLOAD_APK_ADDITIONAL = BUILD_APK_CONFIG_HOST + "/xxl-job-admin/apk/internalDownloadApkAdditional"
UPLOAD_JOB_FILE = BUILD_APK_CONFIG_HOST + "/xxl-job-admin/joblog/uploadJobFile"
UPLOAD_JOB_FILE_APPEND_UPLOAD_URL = BUILD_APK_CONFIG_HOST + "/xxl-job-admin/joblog/uploadJobFileAppendUploadUrl"
JOB_LOG_SET_RUNTIME_DATA_URL = BUILD_APK_CONFIG_HOST + "/xxl-job-admin/joblog/internalSetRuntimeData"

# 检查特定网络是否不通
DENIED_HOSTNAMES = [
    "google.hk",
    "google.com",
    "android.com",
    "googleapis.com",
    "play.google.com",
    "firebase.com",
    "facebook.com",
#    "gcdsdk.appsflyer.com",
    "appsflyer.com"
]

# 检查是否断网了，这里选取国内大厂的域名
CHECK_NO_NETWORK_HOSTNAMES = [
    "baidu.com",
    "163.com",
    "qq.com",
    "223.5.5.5",
    "180.76.76.76"
]

# 通用业务参数
ENV_PARAM=""
USER_NAME=""
# 这里兼容打包平台buildscript的参数替换
JOB_WEBHOOK= r'{WEBHOOK}' if r'{WEBHOOK}' != urllib.parse.unquote("%7BWEBHOOK%7D") else ''
JOB_LOG_ID = r'{JOB_LOG_ID}' if r'{JOB_LOG_ID}' != urllib.parse.unquote("%7BJOB_LOG_ID%7D") else ''
ACCESS_PLATFORM_API_HEADERS = {}
JOB_GROUP=""

ANDROID_AAPT_TOOL=""
ANDROID_AAPT2_TOOL=""

APK_TOOL= "" if not os.environ.get("APK_TOOL") else os.environ.get("APK_TOOL")

ADB_TOOL= "" if not os.environ.get("ADB_TOOL") else os.environ.get("ADB_TOOL")
ADB_IPS =""
ADB_SERVER_HOST = ""

MUMU_MAIN_PATH=""
MUMU_MANAGER = ""
MUMU_MULTIPLAYER=""

VIRTUAL_BOX_PATH=r"C:\Program Files\Oracle\VirtualBox"
VIRTUAL_BOX_MANAGER = os.path.join(VIRTUAL_BOX_PATH, "VBoxManage.exe")
VIRTUAL_BOX = os.path.join(VIRTUAL_BOX_PATH, "VirtualBox.exe")

EXECUTOR_ADDR = ""
EXECUTOR_IP = ""

# 调试功能模式
DEBUG_MODE=False
CURRENT_PID=os.getpid()
CURRENT_PPID=os.getppid()

# 中台网关
GATEWAY_URL = "https://api-hk.xcreditech.com/cash-web-proxy_gateway_asia"

# 存储需要解析的参数
HAS_INIT=False
PARSED_PARAMETER={}
def get_requeired_param(key):
    global PARSED_PARAMETER
    if key not in PARSED_PARAMETER:
        logger.error("Required Param %s Not In Parameter"%(key))
        raise Exception("Required Param %s Not In Parameter"%(key))
    return PARSED_PARAMETER[ key ]
def get_optional_param(key):
    global PARSED_PARAMETER
    if key in PARSED_PARAMETER:
        return PARSED_PARAMETER[ key ]
    return None

def init_env_param(env_parameter=None):
    global ENV_PARAM
    global USER_NAME
    global JOB_WEBHOOK
    global JOB_LOG_ID
    global JOB_GROUP
    global ACCESS_PLATFORM_API_HEADERS
    global ANDROID_AAPT_TOOL
    global ANDROID_AAPT2_TOOL
    global DEBUG_MODE
    global PARSED_PARAMETER
    global HAS_INIT
    global ADB_TOOL
    global ADB_IPS
    global MUMU_MAIN_PATH
    global MUMU_MANAGER
    global MUMU_MULTIPLAYER
    global EXECUTOR_ADDR
    global EXECUTOR_IP
    ENV_PARAM = env_parameter if env_parameter else (os.environ.get("ENV_PARAM") if len(sys.argv) != 2 else sys.argv[1])
    logger.debug("BaseLib Env:%s"%(ENV_PARAM))
    if ENV_PARAM and len(ENV_PARAM.strip()) > 0:
        ENV_PARAM = ENV_PARAM.strip()
        ENV_PARAM = re.sub(r'( |\n)+', ' ', ENV_PARAM)
        params = ENV_PARAM.split(" ")
        for param in params:
            if param.startswith("#"):
                continue
            pair = param.split("=")
            if len(pair) != 2:
                logger.error(f"Invalid Parameter:{param}")
                exit(-1)
            if len(pair[1].strip()) == 0:
                continue
            pair[1] = pair[1].strip()
            if pair[0] == "--compile_lib_dir":
                COMPILE_LIB_DIR = pair[1]
            elif pair[0] == "--job_log_id":
                JOB_LOG_ID = pair[1]
                ACCESS_PLATFORM_API_HEADERS[ "XXL_JOB_LOG_ID" ] = JOB_LOG_ID
            elif pair[0] == "--job_group":
                JOB_GROUP = pair[1]
            elif pair[0] == "--user_name":
                USER_NAME = pair[1]
            elif pair[0] == '--webhook':
                JOB_WEBHOOK = urllib.parse.unquote(pair[1])
            elif pair[0] == "--aapt_tool":
                ANDROID_AAPT_TOOL = pair[1]
            elif pair[0] == "--aapt2_tool":
                ANDROID_AAPT2_TOOL = pair[1]
            elif pair[0] == "--apk_tool":
                APK_TOOL = pair[1]
            elif pair[0] == "--adb_tool":
                ADB_TOOL = urllib.parse.unquote(pair[1])
            elif pair[0] == "--adb_ips":
                ADB_IPS = pair[1]
            elif pair[0] == "--executor_addr":
                EXECUTOR_ADDR = pair[1]
                ip_pattern = r'(?:[0-9]{1,3}\.){3}[0-9]{1,3}'
                EXECUTOR_IP = re.findall(ip_pattern, EXECUTOR_ADDR)
                EXECUTOR_IP = "" if len(EXECUTOR_IP) == 0 else EXECUTOR_IP[0]
                logger.debug("EXECUTOR_ADDR Found executor ip:%s"%(EXECUTOR_IP))
            elif pair[0] == "--mumu_main_path":
                MUMU_MAIN_PATH = urllib.parse.unquote(pair[1])
                MUMU_MANAGER = os.path.join(MUMU_MAIN_PATH, "shell","MuMuManager.exe")
                MUMU_MULTIPLAYER = os.path.join(MUMU_MAIN_PATH, "shell","MuMuMultiPlayer.exe")
            elif pair[0] == "--virtual_box_path":
                VIRTUAL_BOX_PATH = urllib.parse.unquote(pair[1])
                VIRTUAL_BOX_MANAGER = os.path.join(VIRTUAL_BOX_PATH, "VBoxManage.exe")
            elif pair[0] == "--debug":
                DEBUG_MODE = True if pair[1].lower() != "false" else False
            else:
                PARSED_PARAMETER[ pair[0] ] = pair[1]

    if not ADB_TOOL and MUMU_MAIN_PATH:
        ADB_TOOL = os.path.join(MUMU_MAIN_PATH, "shell","adb.exe")
        logger.debug("ADB_TOOL Not in Parameter, Set to Mumu ADB:%s"%(ADB_TOOL))

    logger.debug("BaseLib DEBUG_MODE:%s USER_NAME:%s WebHook:%s JOB_LOG_ID:%s JOB_GROUP:%s AAPT_TOOl:%s AAPT2_TOOl:%s total Parameter:%s"%(
                DEBUG_MODE, USER_NAME, JOB_WEBHOOK, JOB_LOG_ID, JOB_GROUP, ANDROID_AAPT_TOOL, ANDROID_AAPT2_TOOL, json.dumps(PARSED_PARAMETER)))
    HAS_INIT = True
    return PARSED_PARAMETER

def download_py_script(pylib_url, save_path, headers=None):
    global JOB_LOG_ID
    if not pylib_url.endswith(".py"):
        raise Exception("Download PyLib Lib Not End With .py. %s"%(pylib_url))
    if JOB_LOG_ID and not headers:
        headers = {
            "XXL_JOB_LOG_ID": JOB_LOG_ID
        }
    elif JOB_LOG_ID and headers and "XXL_JOB_LOG_ID" not in headers:
        headers["XXL_JOB_LOG_ID"] = JOB_LOG_ID

    basename = os.path.basename(pylib_url)
    resp = requests.get(pylib_url, headers=headers, stream=False, timeout=600)
    if resp.status_code != 200:
        logger.error("Download Remote PyLib Fail. URL:%s code:%d res:%s"%(pylib_url, resp.status_code, resp.text))
        raise Exception("Download Remote PyLib Fail. URL:%s"%(pylib_url))
    with open (os.path.join(save_path, basename), 'wb') as f:
        f.write(resp.text.encode())
    logger.debug("download Remote PyLib:%s Success. save:%s cwd:%s"%(pylib_url, os.path.dirname(__file__), os.getcwd()))
    
    return os.path.join(save_path, basename)

def script_add_sys_path(script_file):
    if not os.path.exists(script_file) or not script_file.endswith(".py"):
        logger.warning(f"Local Script:{script_file} is Not Exists or Invalid, cannot Import")
        return None
    script_dir = os.path.dirname(os.path.normpath(os.path.abspath(script_file)))
    script_file = os.path.basename(script_file)
    script_module = script_file[0:-3]
    if not script_module:
        logger.warning(f"Local Script:{script_file} filename Invalid, cannot Import")
        return None
    if os.path.normpath(os.path.dirname(__file__)) != script_dir and script_dir not in sys.path:
        sys.path.insert(0, script_dir)
    return script_module

def import_script(script_file):
    script_module = script_add_sys_path(script_file)
    if not script_module:
        return None
    import importlib
    return importlib.import_module(script_module)

def import_module_getattr(import_module, var_name):
    return getattr(import_module, var_name)

# 这个函数是外部引入py使用的，直接拷贝到目的py进行实验
def download_and_add_sys_path(pylib_url, save_path, cur_job_log_id, base_lib_env_param=None, skip_download_interval=-1):
    if not cur_job_log_id:
        raise Exception("Download PyLib Lib Not found Cur JOB_LOG_ID")
    if not pylib_url.endswith(".py"):
        raise Exception("Download PyLib Lib Not End With .py. %s"%(pylib_url))
    # 判断是否新下载的
    script_file = ''
    if skip_download_interval > 0:
        try:
            file_path = os.path.join(save_path, os.path.basename(pylib_url))
            mtime = os.path.getmtime(file_path)
            if time.time() - mtime < skip_download_interval:
                script_file = file_path
                logger.info(f"Download PyLib Lib{file_path} modify time:{mtime} now:{time.time()} in download skip_download_interval:{skip_download_interval}")
        except FileNotFoundError:
            pass
        except Exception:
            pass
    # 下载基础库，import
    if not script_file:
        HEADERS = {
            "XXL_JOB_LOG_ID" : cur_job_log_id
        }
        script_file = download_py_script(pylib_url, save_path, headers=HEADERS)
        if not script_file:
            return False
    script_module = script_add_sys_path(script_file)
    if not script_module:
        raise Exception("Download PyLib Lib Found Error")

    if base_lib_env_param and os.path.basename(pylib_url)[0:-3] == "base_lib":
        os.environ["ENV_PARAM"] = base_lib_env_param
    return script_module

def decode_stdout(stdout):
    if type(stdout) != bytes:
        raise Exception("decode stdout not bytes type")
    try:
        return stdout.decode()
    except UnicodeDecodeError as e:
        detected = chardet.detect(stdout)
        logger.debug("detected encoding:%s"%(json.dumps(detected)))
        return stdout.decode(detected['encoding'])

# 判断是不是特定格式的命令行启动脚本，如果是进行import
PPID_CMD_REGX = r"(\d+)\s+sh\s+-c +(.+)"
def try_to_import(pylib_name):
    global CURRENT_PPID
    try:
        check_parent_cmd = "ps -o pid,command -p %d"%(CURRENT_PPID)
        response = subprocess.run(check_parent_cmd, stdout=subprocess.PIPE, stderr=subprocess.PIPE, shell=True)
        if response.returncode == 0:
            result = re.search(PPID_CMD_REGX, decode_stdout(response.stdout))
            if result:
                if result.group(1) == str(CURRENT_PPID):
                    module = __import__(pylib_name)
                    logger.debug("PyLib:%s is Run On Script:%s PPID:%d"%(pylib_name, result.group(2), CURRENT_PPID))
                    return True
    except Exception as e:
        logger.warning("Check Is PPID:%d is Shell Exec Exp:%s"%(CURRENT_PPID, e))
    return False

# 记录历史上的动态下载的PYLIB
HAD_LOADED_PY_LIB=["base_lib"]
# 使用Base Lib直接下载引用py
def download_and_import_pylib(pylib_url, save_path, skip_download_interval=5):
    global JOB_LOG_ID
    global HAD_LOADED_PY_LIB
    if isinstance(pylib_url, list):
        for sub_url in pylib_url:
            download_and_import_pylib(sub_url, save_path)
        return
    pylib_name = os.path.basename(pylib_url)[0:-3]
    # 同进程是否下载过
    if pylib_name in HAD_LOADED_PY_LIB:
        logger.debug("PyLib:%s Is Loaded Before, Can Import Skip Download"%(pylib_name))
        return
    # 通过父进程是否是固定命令启动的脚本判断是否下载过
    if os.path.exists(os.path.join(save_path, os.path.basename(pylib_url))) and try_to_import(pylib_name):
        logger.debug("PyLib:%s is Download Before, Skip Download"%(pylib_name))
        return
    download_and_add_sys_path(pylib_url, save_path, JOB_LOG_ID, skip_download_interval=skip_download_interval)
    HAD_LOADED_PY_LIB.append( pylib_name )

    # 记录下载的父进程ID
    logger.debug("Add Download PyLib:%s to HAD_LOADED_PY_LIB:%s Success"%(pylib_name, json.dumps(HAD_LOADED_PY_LIB)))

NOTICE_PROXY ={
    'http': 'http://18.143.237.183:80',
    'https': 'http://18.143.237.183:80',
}
JOB_STATUS_SUCCESS      =   0
JOB_STATUS_PROCESSING   =   1
JOB_STATUS_FAIL         =   -1


def notice_webhook(insance_of_template):
    global NOTICE_PROXY
    global JOB_WEBHOOK
    if JOB_WEBHOOK and len(JOB_WEBHOOK) > 0:
        headers = {
                "Content-Type" : 'application/json'
            }
        webhook_list = JOB_WEBHOOK.split(",")
        for webhook in webhook_list:
            try:
                resp = requests.post(webhook, data=insance_of_template.encode("utf-8"), headers=headers, proxies=NOTICE_PROXY)

                if resp.status_code != 200:
                    logger.warning("Notice to WebHook Fail. WebHook:%s data:%s resp:%s"%(webhook, insance_of_template, str(resp)));
                else:
                    RESPONSE_JSON=json.loads(resp.text)
                    if RESPONSE_JSON['code'] == 0:
                        logger.debug("Notice to WebHook:%s Success:%s"%(webhook, json.dumps(RESPONSE_JSON)))
                    else:
                        logger.warning("Notice to WebHook:%s Process Fail:%s"%(webhook, json.dumps(RESPONSE_JSON)))
            except Exception as e:
                logger.warning("Notice to WebHook:%s Fail， Skip It. res:%s"%(webhook, e))
    else:
        logger.debug("Job No Config WebHook, Skip to Notice WebHook")
    
def notice_feishu_machine(code , username, title, content, tips, url):
    headers = {
        "Content-Type":'application/json'
        }
    data = json.dumps({
        "username":username,
        "title":title,
        "content":content,
        "tips":tips,
        "url":url,
        "color": "green" if code == 0 else "red"
        })
    status, retJson = call_platform_api(BUILD_APK_CONFIG_HOST+"/xxl-job-admin/apk/internalSendNotice", data=data, headers=headers)
    if status == True:
        logger.debug("Call Send Feishu Notice Success. username:%s"%(username))
    else:
        logger.warning("Call Send Feishu Notice Fail. username:%s reson:%s"%(username, retJson))
    return status

def download_file(download_url, save_path, headers={}, chunk_size=1024*20, default_filename=None):
    # 如果是本地文件，直接拷贝
    if not download_url.startswith("http://") and not download_url.startswith("https://"):
        if os.path.exists(download_url) and os.path.isfile(download_url):
            if not os.path.exists(save_path):
                os.makedirs(save_path)
            save_file = os.path.join(save_path, os.path.basename(download_url))
            logger.debug("Download file:%s is local file, Copy to Direct Path:%s"%(download_url, save_file))
            shutil.copy(download_url, save_file)
            return save_file
    if not headers and JOB_LOG_ID:
        headers = { "XXL_JOB_LOG_ID" : JOB_LOG_ID }
    resp = requests.get(download_url, headers=headers, stream=True, timeout=600)
    if resp.status_code != 200:
        logger.error("Download Remote Data Fail. URL:%s headers:%s code:%d res:%s"%(download_url, json.dumps(headers), resp.status_code, resp.text))
        return ""
    logger.debug("Downloading Remote Data:%s to %s..."%(download_url, save_path))
    basename=os.path.basename(download_url) if not default_filename else default_filename
    if "Content-Disposition" in resp.headers and len(resp.headers["Content-Disposition"].split("filename=")) == 2:
        basename = resp.headers["Content-Disposition"].split("filename=")[1]
    
    if not os.path.exists(save_path):
        os.makedirs(save_path)
    save_file = os.path.join(save_path, basename)
    with open (save_file, 'wb') as f:
        for chunk in resp.iter_content(chunk_size=chunk_size, decode_unicode=False):
            if chunk:
                f.write(chunk)
    logger.debug("Download Remote Data:%s Success, Save:%s Size:%d"%(download_url, save_file, os.stat(save_file).st_size))

    return save_file

def decompress_file(filename, save_path=None):
    save_path = os.path.dirname(filename) if not save_path else save_path
    file_type = "file"
    if filename.endswith("tar.gz"):
        file_type = "gz"
    elif filename.endswith("tar"):
        file_type = "tar"
    elif filename.endswith(".zip"):
        file_type = "zip"

    if file_type == "gz":
        ret = os.system("tar -zxvf %s --directory %s"%(filename, save_path))
        if ret != 0:
            logger.error("Decompress File Fail, file:%s"%(filename))
            return False
        logger.debug("Download URL is tar.gz file, decompress success. file:%s"%(filename))
    elif file_type == "zip":
        ret = os.system("unzip %s -d %s"%(filename, save_path))
        if ret != 0:
            logger.error("Decompress File Fail. file:%s"%(filename))
            return False
        logger.debug("Download URL is zip file, decompress success. file:%s"%(filename))
    elif file_type == "tar":
        ret = os.system("tar -xvf %s --directory %s"%(filename, save_path))
        if ret != 0:
            logger.error("Un Tar File Fail, file:%s"%(filename))
            return False
        logger.debug("Download URL is .tar file, Untar success. file:%s"%(filename))
    else:
        logger.debug("Download URL is not zip/tar.gz/tar file. SKip decompress. file:%s"%(filename))
    return True

# 检查BaseLib环境是否存在apktool或者曾经下载过，没有的话自己下载，并且会赋值BaseLib中的APK_TOOL
def check_or_download_apktool(apktool_download_path, force_download=False):
    global APK_TOOL
    if APK_TOOL and os.path.exists(APK_TOOL):
        logger.debug("found apktool in env param or job paramter, use it:%s"%(APK_TOOL))
        return APK_TOOL
    if not force_download and os.path.isdir(apktool_download_path) and os.path.isfile(os.path.join(apktool_download_path, "apktool")):
        APK_TOOL = os.path.join(apktool_download_path, "apktool")
        logger.debug("found apktool in download_path:%s skip download."%(apktool_download_path))
        return APK_TOOL

    logger.debug("apktool not found in env param or paramter, download it [force_download:%s]"%(force_download))

    apktool_jar = download_file(APKTOOL_JAR_DOWNLOAD_URL, apktool_download_path)
    if not apktool_jar:
        logger.warning("download default apktool jar fail. %s"%(APKTOOL_JAR_DOWNLOAD_URL))
        return ""
    apktool = download_file(APKTOOL_DOWNLOAD_URL, apktool_download_path)
    if not apktool:
        logger.warning("download default apktool script fail. %s"%(APKTOOL_DOWNLOAD_URL))
        return ""
    os.system("chmod +x %s"%(apktool))
    logger.info("Download APK Tool Success, Use to BaseLib Default APK TOOL:%s"%(apktool))
    APK_TOOL = apktool

    return APK_TOOL

def download_apk(download_url, save_path, headers={}, chunk_size=1024*20):
    # 1.下载到特定目录
    apk_file = download_file(download_url, save_path, headers=headers, chunk_size=chunk_size)
    if not apk_file:
        logger.error("Download APK Build JOB File Fail. url:%s"%(download_url))
        return ""
    if not decompress_file(apk_file):
        logger.error("Download APK Do Decompress Fail. url:%s file:%s"%(download_url, apk_file))
        return ""
    # 2.查找APK
    APK_FILE = find_filename(save_path, r".*\.apk")
    if not APK_FILE:
        logger.error("Download APK Build JOB File Not Found Apk. path:%s"%(save_path))
        return ""
    logger.info("Found Apk File:%s"%(APK_FILE))
    return APK_FILE

def extract_apk(apk_file, extract_suffix="_extract"):
    if not APK_TOOL or not os.path.exists(APK_TOOL):
        logger.error("Not Found APKTool in Parameter For Extract APK:%s"%(APK_TOOL))
        return  ""
    if not apk_file or not apk_file.endswith(".apk"):
        logger.warning("apk file:%s is Empty or Not Endswith .apk"%(apk_file))
        return ""
    extract_path = apk_file[0: -4] + extract_suffix
    # if not os.path.exists(extract_path):
    #     os.makedirs(extract_path)
    with subprocess.Popen([APK_TOOL, "d", apk_file, "-o", extract_path], stdin=subprocess.PIPE,
                              stdout=subprocess.PIPE, stderr=subprocess.PIPE, universal_newlines=True) as process:
        stdout, stderr = process.communicate(input="\n")
        if process.returncode != 0:
            logger.error("apktool:%s Extract APK:%s save:%s Error:%s"%(APK_TOOL, apk_file, extract_path, stderr))
            return ""
    logger.debug("Extract APK:%s to dir:%s"%(apk_file, extract_path))
    return extract_path

def download_apk_and_extract(download_url, save_path, headers={}, chunk_size=1024*20):
    if not APK_TOOL or not os.path.exists(APK_TOOL):
        logger.error("Not Found APKTool in Parameter:%s"%(APK_TOOL))
        return ""
    apk_file = download_apk(download_url, save_path, headers=headers, chunk_size=chunk_size)
    if not apk_file:
        return ""
    return extract_apk(apk_file)

# 后续废弃掉
def download_and_decompress(download_url, save_path, headers={}, chunk_size=1024*20):
    if not headers and JOB_LOG_ID:
        headers = { "XXL_JOB_LOG_ID" : JOB_LOG_ID }
    resp = requests.get(download_url, headers=headers, stream=True, timeout=600)
    if resp.status_code != 200:
        logger.error("Download Remote Data Fail. URL:%s headers:%s code:%d res:%s"%(download_url, json.dumps(headers), resp.status_code, resp.text))
        return -1

    basename=""
    if download_url.endswith(".apk"):
        basename = os.path.basename(download_url)
    elif "Content-Disposition" in resp.headers and len(resp.headers["Content-Disposition"].split("filename=")) == 2:
        basename = resp.headers["Content-Disposition"].split("filename=")[1]
    else:
        basename = datetime.now().strftime("%Y%m%d_%H:%M:%S_%f.apk")
    download_file = os.path.join(save_path, basename)
    logger.debug("Downloading URL:%s basename:%s save:%s"%(download_url, basename, save_path))

    file_type = "file"
    if basename.endswith("tar.gz"):
        file_type = "gz"
    elif basename.endswith("tar"):
        file_type = "tar"
    elif basename.endswith(".zip"):
        file_type = "zip"
    
    if not os.path.exists(save_path):
        os.makedirs(save_path)
    save_file = os.path.join(save_path, basename)
    with open (save_file, 'wb') as f:
        for chunk in resp.iter_content(chunk_size=chunk_size, decode_unicode=False):
            if chunk:
                f.write(chunk)
    logger.debug("Download Remote Data Success, Save:%s Size:%d"%(save_file, os.stat(save_file).st_size))
    #解压
    if file_type == "gz":
        ret = os.system("tar -zxvf %s --directory %s"%(save_file, save_path))
        if ret != 0:
            logger.error("Decompress File Fail, file:%s"%(save_file))
            return -1
        logger.debug("Download URL is tar.gz file, decompress success. file:%s"%(basename))
    elif file_type == "zip":
        ret = os.system("unzip %s -d %s"%(save_file, save_path))
        if ret != 0:
            logger.error("Decompress File Fail. file:%s"%(save_file))
            return -1
        logger.debug("Download URL is zip file, decompress success. file:%s"%(basename))
    else:
        logger.debug("Download URL is not zip/tar.gz/tar file. SKip decompress. file:%s"%(basename))
    return 0


def child_thread(cmd, queue, stdout, stderr):
    sys.stdout = stdout
    sys.stderr = stderr
    queue.put( os.system(cmd) )

def exec_remote_py_for_stdout(url, argvs=[]):
    headers={}
    if JOB_LOG_ID:
        headers = { "XXL_JOB_LOG_ID" : JOB_LOG_ID }
    resp = requests.get(url, headers=headers, timeout=600)
    if resp.status_code != 200:
        logger.error("Accesss Remote Script Data Fail. URL:%s"%(url))
        return False,"http status:%d, res:%s"%(resp.status_code,resp.text)

    now = datetime.now()
    filename = now.strftime("%Y%m%d-%H_%M_%S")+".py"
    cmd = "%s %s"%(sys.executable, filename)
    for argv in argvs:
        cmd += " '%s' "%(argv)
    with open(filename, 'w', encoding="utf-8") as file:
        file.write(resp.text)

    # result = subprocess.run(cmd, shell=True, stdout=subprocess.PIPE, stderr=subprocess.PIPE);
    lock = threading.Lock()
    queue = Queue()
    t = threading.Thread(target=child_thread, args=(cmd, queue, sys.stdout, sys.stderr))
    t.start()
    t.join()  # 等待子线程执行完成
    result = queue.get()  # 获取子线程的返回值

    if result != 0:
        logger.error("download python script run fail. cmdline:%s ret:%d "%(cmd, result))
        return False
    os.remove(filename)
    return True

# 如果ret=True，第二个参数为json格式内容
# 如果ret=False，第二个参数为字符串格式返回
def exec_remote_py_for_json(url, argv=[]):
    ret, stdout = exec_remote_py_for_stdout(url, argv=argv)
    if not ret:
        return ret,stdout
    try:
        return True,json.loads(stdout)
    except Exception as jsonE:
        logger.error("URL:%s Response Not Json Format. res:%s"%(url, stdout))
        return False,stdout

def download_include_remote_python(url, save_path, headers={}):
    if not url.endswith(".py"):
        logger.error("Download Remote Base Lib Not Python"%(url))
        return False
    basename = os.path.basename(url)
    resp = requests.get(url, headers=headers, stream=False, timeout=600)
    if resp.status_code != 200:
        logger.error("Download Remote Base Lib Fail. URL:%s code:%d res:%s"%(BASE_LIB_URL, resp.status_code, resp.text))
        return False

    with open (os.path.join(save_path, basename), 'wb') as f:
        f.write(resp.text.encode())
    logger.debug("download Remote Base Lib Success. save:%s filename:%s cwd:%s"%(save_path, basename, os.getcwd()))
    sys.path.append(save_path)
    return True

def call_platform_api(url, data=None, headers={}):
    global JOB_LOG_ID
    if JOB_LOG_ID:
        headers["XXL_JOB_LOG_ID"] = JOB_LOG_ID
    if data:
        resp = requests.post(url, data=data, headers=headers)
    else:
        resp = requests.get(url, headers=headers, timeout=600)
    if resp.status_code != 200:
        logger.error("Accesss Platform Fail. URL:%s res:%s"%(url, resp.text))
        return False,"http status:%d, res:%s"%(resp.status_code,resp.text)
    try:
        retJson = json.loads(resp.text)
        logger.debug("Access Platform Success. URL:%s data:%s res:%s"%(url, json.dumps(data) if data else "null", json.dumps(retJson)))
        return True, retJson
    except Exception as jsonE:
        logger.error("URL:%s Response Not Json Format. res:%s"%(url, resp.text))
        return False,resp.text

def call_platform_api_for_content(url, data=None, headers={}):
    ret, json = call_platform_api(url, data=data, headers=headers)
    if ret:
        if json['code'] != 200:
            return False, json['msg']
        return ret, json['content']
    else:
        return ret, json


SYSTEM_OS_WINDOWS = "windows"
SYSTEM_OS_MACOS   = "macos"
SYSTEM_OS_LINUX   = "linux"
SYSTEM_OS_UNKNOW  = "unknow"
def get_os():
    if os.name == 'nt':
        return SYSTEM_OS_WINDOWS
    elif os.name == 'posix':
        if 'darwin' in platform.system().lower():
            return SYSTEM_OS_MACOS
        else:
            return SYSTEM_OS_LINUX
    else:
        return SYSTEM_OS_UNKNOW

def ping_batch(ip_list, package_num=3):
    results = {}
    if get_os() == SYSTEM_OS_WINDOWS:
        cmds = ['ping', '-n', str(package_num), '']
        for ip in ip_list:
            cmds[3] = ip
            response = subprocess.run(cmds, stdout=subprocess.PIPE, text=True, shell=True)
            results[ ip ] = response.stdout
    else:
        cmds = ['ping', '-c', str(package_num), '']
        for ip in ip_list:
            cmds[3] = ip
            response = subprocess.run(cmds, stdout=subprocess.PIPE, shell=True)
            results[ ip ] = decode_stdout(response.stdout)
    return results

def check_host_notreachable(hostnames, ping_time=2):
    results = ping_batch(hostnames, package_num=ping_time)
    logger.info("ping results:%s"%(json.dumps(results)))
    for host, ping_str in results.items():
        # linux mac
        if ping_str.find(" 0 packets received") >= 0:
            logger.debug("host: %s is NotReachable"%(host))
            continue
        # windows
        if ping_str.find("已接收 = 0") >= 0 or ping_str.find("Received = 0,") >= 0:
            logger.debug("host: %s is NotReachable"%(host))
            continue

        if ping_str.find(" packets received") > 0 or ping_str.find("已接收 = ") >= 0 or ping_str.find("Received =") >= 0:
            logger.warning("host:%s is Reachable! Please Check "%(host))
            return False

        logger.debug("Host:%s Ping Had No Response, In Safe Network"%(host))
    logger.info("Check Network is NotReachable! check hosts:%s"%(json.dumps(hostnames)))
    return True

def machine_no_network():
    global CHECK_NO_NETWORK_HOSTNAMES
    return check_host_notreachable(CHECK_NO_NETWORK_HOSTNAMES)

def fill_adb_is_in_env():
    global ADB_TOOL
    if not ADB_TOOL:
        adb_path = shutil.which('adb')
        if adb_path:
            cmds = ['adb', 'help']
            response = subprocess.run(cmds, stdout=subprocess.PIPE)
            if response.returncode == 0:
                logger.info("Found Adb In Env, Use It For ADB_TOOL")
                ADB_TOOL = "adb"
            else:
                logger.warning(f"Not Found Adb in Env. code:{response.returncode} output:{response.stdout} stderr:{response.stderr}")

def remove_dir_files(directory):
    for filename in os.listdir(directory):
        if filename.startswith("."):
            continue
        
        file_path = os.path.join(directory, filename)
        if os.path.isfile(file_path):
            os.remove(file_path)
        elif os.path.isdir(file_path):
            try:
                shutil.rmtree(file_path)
            except Exception as rmE:
                logger.warning("rm dir exception. %s, file:%s"%(rmE, filename))
                return False
        else:
            pass
    logger.debug("remove dir file or subdir success. %s"%(directory))
    return True

def clean_or_create_workspace(directory):
    if not os.path.exists(directory):
        os.makedirs(directory)
        return True
    platform_os = get_os()
    if platform_os == SYSTEM_OS_WINDOWS:
        return remove_dir_files(directory)
    else:
        ret = os.system("rm -rf %s/*"%(directory))
        return True if ret == 0 else False


CLEAN_WORKSPACE_HISTORY = {}
def clean_workspace_if_not_clean_before(directory):
    global CURRENT_PPID
    global CURRENT_PID
    # 标准化路径
    norm_directory = os.path.normpath(directory)
    clean_flag_ppid_file = os.path.join(norm_directory, "__CLEAN_PPID__")
    if not os.path.exists(norm_directory):
        os.makedirs(norm_directory)
        CLEAN_WORKSPACE_HISTORY[ os.path.normpath(norm_directory) ] = CURRENT_PID
        try:
            with open(clean_flag_ppid_file, 'w') as f:
                f.write(str(CURRENT_PPID))
            logger.debug("Workspace Is Not Found, Add Clean Workspace Flag File:%s CURRENT_PPID:%d CURRENT_PID:%d"%(
                            clean_flag_ppid_file, CURRENT_PPID, CURRENT_PID))
        except Exception as e:
            logger.warning("Workspace Is Not Found, Add Clean Workspace Flag File:%s write Fail"%(clean_flag_ppid_file))
        return True
    # 同进程已经清理过
    if norm_directory in CLEAN_WORKSPACE_HISTORY and CLEAN_WORKSPACE_HISTORY[ norm_directory ] == CURRENT_PID:
        logger.debug("Directory:%s is Clean Before By CURRENT_PID:%d"%(norm_directory, CURRENT_PID))
        return True
    # 其他都处理过了
    if os.path.isfile(clean_flag_ppid_file):
        logger.debug("Directory:%s is Clean Before By ppid file:%s CURRENT_PPID:%d CURRENT_PID:%d"%(
                            norm_directory, clean_flag_ppid_file, CURRENT_PPID, CURRENT_PID))
        return True

    if not clean_or_create_workspace(norm_directory):
        logger.warning("Clean Workspace Path:%s Fail. path:%s"%(norm_directory))
        return False
    logger.info("Clean Workspace Success. path:%s CURRENT_PID:%d"%(norm_directory, CURRENT_PID))

    CLEAN_WORKSPACE_HISTORY[ norm_directory ] = CURRENT_PID
    try:
        with open(clean_flag_ppid_file, 'w') as f:
            f.write(str(CURRENT_PPID))
    except Exception as e:
        logger.warning("Clean Workspace Flag File:%s write Fail"%(clean_flag_ppid_file))
    return True

def check_process_run(executable, unique_key=None):
    process_name = os.path.basename(executable)
    if get_os() == SYSTEM_OS_WINDOWS:
        cmd = 'tasklist /nh /fi "imagename eq  %s"'%(process_name)
    else:
        cmd = 'ps aux|grep "%s" %s'%(process_name, " | grep %s "%(unique_key) if unique_key else "" )
    response = subprocess.run(cmd, stdout=subprocess.PIPE, shell=True)
    if decode_stdout(response.stdout).find(process_name) >= 0:
        logger.debug("Check Process Running Success. process_name:%s cmd:%s stdout:%s"%(process_name, cmd, re.sub(r'(\n|\r)+', ' ', decode_stdout(response.stdout))))
        return True
    return False

def kill_process(executable, unique_key=None):
    process_name = os.path.basename(executable)
    if get_os() == SYSTEM_OS_WINDOWS:
        cmd = 'taskkill /F /IM "%s"'%(process_name)
    else:
        cmd = 'ps -ef|grep "%s" %s | awk \'{print $2}\' | xargs kill -9'%(process_name, " | grep %s "%(unique_key) if unique_key else "" )
    response = subprocess.run(cmd, stdout=subprocess.PIPE, shell=True)
    if decode_stdout(response.stdout).find(process_name) >= 0:
        logger.debug("Kill Process Success. process_name:%s cmd:%s stdout:%s"%(process_name, cmd, re.sub(r'(\n|\r)+', ' ', decode_stdout(response.stdout))))
        return True
    return False

def add_portproxy(listen_ip, listen_port, connect_ip, connect_port):
    if get_os() == SYSTEM_OS_WINDOWS:
        cmd = 'netsh interface portproxy add v4tov4 listenaddress=%s listenport=%d connectaddress=%s connectport=%d'%(listen_ip, listen_port, connect_ip, connect_port)
    else:
        cmd = ''
    response = subprocess.run(cmd, stdout=subprocess.PIPE, stderr=subprocess.PIPE, shell=True)
    if response.returncode != 0:
        logger.warning("add portproxy Fail. listenaddress:%s listenport:%d stdout:%s stderr:%s"%(listen_ip, listen_port, decode_stdout(response.stdout), decode_stdout(response.stderr)))
        return False
    logger.debug("add portproxy success. listenaddress:%s listenport:%d to connectaddress:%s connectport:%s"%(listen_ip, listen_port, connect_ip, connect_port))
    return True

def check_is_portproxy(listen_ip, listen_port):
    if get_os() == SYSTEM_OS_WINDOWS:
        cmd = 'netsh interface portproxy show v4tov4 |findstr "%s "|findstr " %d "'%(listen_ip, listen_port)
    else:
        cmd = ''
    response = subprocess.run(cmd, stdout=subprocess.PIPE, stderr=subprocess.PIPE, shell=True)
    if response.returncode != 0:
        logger.warning("Check portproxy Fail. listenaddress:%s listenport:%d stdout:%s stderr:%s"%(listen_ip, listen_port, decode_stdout(response.stdout), decode_stdout(response.stderr)))
        return False
    elif not re.search(r'%s\s%d\s'%(listen_ip, listen_port), decode_stdout(response.stdout)):
        logger.debug("Check portproxy Not Found. listenaddress:%s listenport:%d"%(listen_ip, listen_port))
        return False
    logger.debug("Check portproxy Exists. listenaddress:%s listenport:%d"%(listen_ip, listen_port))
    return True

def del_portproxy(listen_ip, listen_port):
    if get_os() == SYSTEM_OS_WINDOWS:
        cmd = 'netsh interface portproxy delete v4tov4 listenaddress=%s listenport=%d'%(listen_ip, listen_port)
    else:
        cmd = ''
    response = subprocess.run(cmd, stdout=subprocess.PIPE, stderr=subprocess.PIPE, shell=True)
    if response.returncode != 0:
        logger.warning("delete portproxy Fail. listenaddress:%s listenport:%d stdout:%s stderr:%s"%(listen_ip, listen_port, decode_stdout(response.stdout), decode_stdout(response.stderr)))
        return False
    logger.debug("delete portproxy success. listenaddress:%s listenport:%d"%(listen_ip, listen_port))
    return True

def start_process(executable, args=None):
    if get_os() == SYSTEM_OS_WINDOWS:
        cmd = 'start "" "%s" %s'%(executable, args if args else "")
    else:
        cmd = 'nohup %s %s >/dev/null 2>&1 &'%(executable, args if args else "")
    return os.system(cmd)

def get_file_encoding(file_path):
    with codecs.open(file_path, 'r', encoding='utf-8', errors='ignore') as file:
        encoding = file.encoding
        return encoding

def file_md5(filename):
    with open(filename, 'rb') as file:
        data = file.read()
        md5_hash = hashlib.md5()
        md5_hash.update(data)
        return md5_hash.hexdigest()

def string_md5(string):
    md5_hash = hashlib.md5()
    md5_hash.update(string.encode())
    return md5_hash.hexdigest()

def find_all_filenames(path, path_regx):
    filenames = []
    all_files = os.listdir(path)
    for sub_file in all_files:
        sub_path = os.path.join(path, sub_file)
        if os.path.isdir(sub_path):
            files = find_all_filenames(sub_path, path_regx)
            filenames.extend( files )
        elif os.path.isfile(sub_path) and re.search(path_regx, sub_path):
            filenames.append( sub_path )
    return filenames

def find_filename(path, filename):
    all_files = os.listdir(path)
    for sub_file in all_files:
        sub_path = os.path.join(path, sub_file)
        if os.path.isdir(sub_path):
            find_file = find_filename(sub_path, filename)
            if find_file:
                return find_file
        elif os.path.isfile(sub_path) and len(re.findall(filename, sub_file)) > 0:
            return sub_path
    return ""

def find_aapt(android_sdk=ANDROID_ADK_DIR):
    global ANDROID_AAPT_TOOL
    global ANDROID_AAPT2_TOOL
    AAPT_TOOL_NAME="aapt"
    AAPT_TOOL2_NAME="aapt2"
    ANDROID_AAPT_TOOL = find_filename(android_sdk, AAPT_TOOL_NAME) if not ANDROID_AAPT_TOOL else ANDROID_AAPT_TOOL
    ANDROID_AAPT2_TOOL = find_filename(android_sdk, AAPT_TOOL2_NAME) if not ANDROID_AAPT2_TOOL else ANDROID_AAPT2_TOOL
    if not ANDROID_AAPT_TOOL or not ANDROID_AAPT2_TOOL:
        logger.error("Get AAPT Tool Fail. ANDROID_ADK_DIR:%s ANDROID_AAPT_TOOL:%s ANDROID_AAPT2_TOOL:%s"%(ANDROID_ADK_DIR, ANDROID_AAPT_TOOL, ANDROID_AAPT2_TOOL))
        return "",""
    logger.info("APK Check AAPT Tool. ANDROID_AAPT_TOOL:%s ANDROID_AAPT2_TOOL:%s"%(ANDROID_AAPT_TOOL, ANDROID_AAPT2_TOOL))
    return ANDROID_AAPT_TOOL, ANDROID_AAPT2_TOOL

def exec_adb_cmd(cmd, connect_debug=False):
    global ADB_TOOL
    global ADB_IPS
    global ADB_SERVER_HOST
    if not ADB_TOOL:
        logger.error("Execute Adb Command:%s Not Found Adb Tool"%(cmd))
        return False, "Not Found Adb Tool", "Not Found Adb Tool"
    try:
        result = subprocess.run('"%s" %s devices'%(ADB_TOOL, f"-H {ADB_SERVER_HOST} " if ADB_SERVER_HOST else ''), shell=True, stdout=subprocess.PIPE, stderr=subprocess.PIPE, timeout=10)
    except Exception as e:
        logger.error("Adb Command check device Fail. ADB_TOOL:%s ADB_SERVER_HOST:%s"%(ADB_TOOL, ADB_SERVER_HOST))
        return False, "Run Adb Device Command Fail"
    # 是否offline，需要disconnect再connect
    adb_is_disconnect = False
    offline_regx =  r"%s\s+offline"%ADB_IPS
    if re.search(decode_stdout(result.stdout), offline_regx):
        adb_is_disconnect = True
    if result.returncode != 0 or adb_is_disconnect or decode_stdout(result.stdout).find(ADB_IPS) < 0:
        if adb_is_disconnect:
            try:
                if connect_debug:
                    logger.debug("Check Device Is Offline, DisConnect First! stdout:%s stderr:%s"%(re.sub(r'(\n|\r)+', ' ', decode_stdout(result.stdout)), decode_stdout(result.stderr)))
                subprocess.run('"%s" %s disconnect "%s"'%(ADB_TOOL, f"-H {ADB_SERVER_HOST} " if ADB_SERVER_HOST else '', ADB_IPS), shell=True, stdout=subprocess.PIPE, stderr=subprocess.PIPE, timeout=10)
            except Exception as e:
                logger.warning("Adb Command disconnect device for ReConnect Fail. ADB_TOOL:%s ADB_SERVER_HOST:%s ADB_IPS:%s"%(ADB_TOOL, ADB_SERVER_HOST, ADB_IPS))
        if connect_debug:
            logger.debug("Check Device Is Not Connect! stdout:%s stderr:%s"%(re.sub(r'(\n|\r)+', ' ', decode_stdout(result.stdout)), decode_stdout(result.stderr)))
        pre_cmd = '"%s" %s connect "%s" '%(ADB_TOOL, f"-H {ADB_SERVER_HOST} " if ADB_SERVER_HOST else '', ADB_IPS)
        try:
            result = subprocess.run(pre_cmd, shell=True, stdout=subprocess.PIPE, stderr=subprocess.PIPE, timeout=10)
        except Exception as e:
            logger.error("Adb Command connect device Fail. ADB_TOOL:%s ADB_SERVER_HOST:%s"%(ADB_TOOL, ADB_SERVER_HOST))
            return False, "Run Adb Device Command Fail", "Connect Adb Fail"
        if result.returncode != 0:
            logger.error("ReConnect Android With ADB:%s ADB_SERVER_HOST:%s TO Connect %s Fail. cmdline:%s"%(ADB_TOOL, ADB_SERVER_HOST, ADB_IPS, pre_cmd))
            return False, "Connect Adb Fail", "Connect Adb Fail"
        else:
            logger.info("ReConnect Android Device With ADB:%s ADB_SERVER_HOST:%s Not Alive, Reconnect SUCC %s."%(ADB_TOOL, ADB_SERVER_HOST, ADB_IPS))
    else:
        if connect_debug:
            logger.debug("Connect Android Device is Alive. %s Skip ReConnect. adb_is_disconnect:%s info:%s"%(ADB_IPS, adb_is_disconnect, re.sub(r'(\n|\r)+', ' ', decode_stdout(result.stdout))))

    try:
        result = subprocess.run('"%s" %s -s "%s" '%(ADB_TOOL, f"-H {ADB_SERVER_HOST} " if ADB_SERVER_HOST else '', ADB_IPS) + cmd, shell=True, stdout=subprocess.PIPE, stderr=subprocess.PIPE, timeout=30)
    except Exception as e:
        logger.exception("Adb Exec Command:%s check device Fail. ADB_TOOL:%s ADB_SERVER_HOST:%s ADB_IPS:%s"%(cmd, ADB_TOOL, ADB_SERVER_HOST, ADB_IPS))
        return False, "Run Adb Command Fail"
    if result.returncode != 0:
        logger.error("Exec adb Command Fail. cmdline:%s ret:%d stdout:%s stderr:%s"%(cmd, result.returncode, decode_stdout(result.stdout), decode_stdout(result.stderr)))
        return False, "Adb Command Exec Fail", "Adb Command Exec Fail"
    logger.debug("Exec adb Command Succ. cmdline:%s"%(cmd))
    return True, decode_stdout(result.stdout), decode_stdout(result.stderr)

# 获取adb连接的所有的设备
# 返回False，出现错误
# 返回[]表示空
def get_adb_devices():
    global ADB_TOOL
    global ADB_SERVER_HOST
    if not ADB_TOOL:
        logger.error("Get Adb Devices Not Found Adb Tool")
        return False
    try:
        result = subprocess.run('"%s" %s devices'%(ADB_TOOL, f"-H {ADB_SERVER_HOST} " if ADB_SERVER_HOST else ''), shell=True, stdout=subprocess.PIPE, stderr=subprocess.PIPE, timeout=10)
    except Exception as e:
        logger.error("Adb Command exec adb devices Fail. ADB_TOOL:%s ADB_SERVER_HOST:%s"%(ADB_TOOL, ADB_SERVER_HOST))
        return False
    devices_output = decode_stdout(result.stdout)
    device_regx =  r"[\n\r]([\w\.:]+)\s+(device|offline)"
    results = re.findall(device_regx, devices_output)
    if not results:
        logger.debug(f"adb devices output:{devices_output}")
        return []
    devices = []
    for items in results:
        if len(items) != 2:
            continue
        devices.append({
            "device": items[0],
            "status": items[1]
            })
    return devices

# 获取adb连接的所有有效设备
# 返回Fase表示出现错误
# 返回[]表示空
def get_adb_active_devices():
    all_devices = get_adb_devices()
    if not all_devices:
        return all_devices
    active_devices = []
    for device in all_devices:
        if device['status'] == 'device':
            active_devices.append( device['device'] )
    return active_devices

def adb_forward(pc_port, device_port):
    cmd = f'forward tcp:{pc_port} tcp:{device_port}'
    ret, stdout, stderr = exec_adb_cmd(cmd)
    if not ret:
        return False
    return True

def adb_server_export_port():
    global ADB_TOOL
    cmd = f'{ADB_TOOL} kill-server'
    try:
        subprocess.run(cmd, shell=True, stdout=subprocess.PIPE, stderr=subprocess.PIPE, timeout=10)
    except Exception as e:
        logger.error("Adb Command exec adb kill-server Fail. ADB_TOOL:%s"%(ADB_TOOL))
        return False

    if get_os() != SYSTEM_OS_WINDOWS:
        # 启动Adb监听所有网卡，让其他机器能够通过网络连接操作androd，而不是仅本机
        cmd = f'nohup {ADB_TOOL} -a nodaemon server start > /tmp/adb.log 2>&1 &'
    else:
        cmd = f'start /b {ADB_TOOL} -a nodaemon server start'
    try:
        result = subprocess.run(cmd, shell=True, stdout=subprocess.PIPE, stderr=subprocess.PIPE, timeout=10)
    except Exception as e:
        logger.error("Adb Command exec adb -a nodaemon server start Fail. ADB_TOOL:%s"%(ADB_TOOL))
        return False
    return True

def adb_device_alive():
    global ADB_IPS
    logger.debug(f"Start To Test Device:{ADB_IPS} is Alive")
    cmd = 'shell echo alive'
    ret, stdout, stderr = exec_adb_cmd(cmd)
    if not ret:
        return False
    return True

def unstall_package(package):
    global ADB_TOOL
    global ADB_IPS
    logger.debug("Start To UnInstall Package:%s"%(package))
    cmd = 'shell pm list packages --user 0 -f %s'%(package)
    ret, stdout, stderr = exec_adb_cmd(cmd)
    if not ret:
        return False
    if stdout:
        logger.info("Connect Android Device Check APK HadInstall, To UnInstall APK:%s"%(package))
        cmd = 'uninstall %s'%(package)
        exec_adb_cmd(cmd)
        logger.info("Connect Android Device:%s UnInstall APK:%s SUCC"%(ADB_IPS, package))
    else:
        logger.info("Connect Android Device Check APK Not Install:%s"%(package))
    return True
def install_package(install_apk_file):
    local_apk_file = install_apk_file
    if install_apk_file.startswith("http://") or install_apk_file.startswith("https://"):
        download_temp_dir = os.path.join(os.path.dirname(__file__), "install_download_temp" + (JOB_LOG_ID if JOB_LOG_ID else ""))
        clean_or_create_workspace(download_temp_dir)
        local_apk_file = download_apk(install_apk_file, download_temp_dir)
    cmd = 'install --user 0 -r %s'%(local_apk_file)
    ret, stdout, stderr = exec_adb_cmd(cmd)
    if not ret:
        return False
    try:
        shutil.rmtree(download_temp_dir)
    except Exception:
        pass
    return True

def adb_get_screen_size():
    global ADB_IPS
    logger.debug("Device:%s Get Screen Size"%(ADB_IPS))
    cmd = "shell wm size"
    ret, stdout, stderr = exec_adb_cmd(cmd)
    if not ret:
        return False
    result = re.search(r'(\d+)\D(\d+)', stdout)
    if not result:
        logger.error("Parse Screen Size Fail. output:%s"%(stdout))
        return False
    return [result.group(1), result.group(2)]

def adb_dump_package(package):
    global ADB_IPS
    logger.debug("Device %s Dump Package %s"%(ADB_IPS, package))
    cmd = "shell dumpsys package %s"%(package)
    ret, stdout, stderr = exec_adb_cmd(cmd)
    if not ret:
        return False, {}

    package_info = {'pkg_name': package}
    main_flag = False
    package_flag = False
    lines = stdout.split("\n")
    for line in lines:
        # 获取Main
        if re.search(r'\s+android.intent.action.MAIN:\s*', line):
            main_flag = True
            continue
        elif main_flag:
            main_flag = False
            result = re.search(r' %s/([\w\.-_]+) '%(package.replace(".", "\\.")), line)
            if not result:
                logger.error("Found Main Activity Not Match Format. %s"%(line))
                return False, {}
            package_info['main_activity'] = result.group(1)
            if package_info['main_activity'].startswith("."):
                package_info['main_activity'] = package + package_info['main_activity']
        if line.startswith("Packages:"):
            package_flag = True
            continue
        elif package_flag:
            if not line.strip():
                package_flag = False
                continue
            kv = line.strip().split("=")
            if len(kv) == 2:
                package_info[ kv[0] ] = kv[1]
            elif len(kv) > 2 and kv[0] == 'versionCode':
                package_info['versionCode'] = kv[1].split(' ')[0]
                package_info[ kv[1].split(' ')[1] ] = kv[2].split(' ')[0]
                package_info[ kv[2].split(' ')[1] ] = kv[3]
    return True, package_info

def adb_app_is_running(package):
    global ADB_IPS
    cmd = 'shell pidof %s'%(package)
    ret, stdout, stderr = exec_adb_cmd(cmd)
    if not ret:
        return False
    return int(stdout)

def adb_start_app(package, main_activity, action_desc=''):
    global ADB_IPS
    logger.debug("Device %s Start APP:%s/%s"%(ADB_IPS, package, main_activity))
    cmd = "shell am start -n %s/%s"%(package, main_activity)
    ret, stdout, stderr = exec_adb_cmd(cmd)
    if not ret:
        return False
    time.sleep(3)
    pid = adb_app_is_running(package)
    logger.info("Device %s Start APP:%s/%s Success. pid:%s For Description:%s"%(ADB_IPS, package, main_activity, pid, action_desc))
    return pid

def adb_stop_app(package, action_desc=''):
    global ADB_IPS
    logger.debug("Device %s Stop APP:%s"%(ADB_IPS, package))
    pid = adb_app_is_running(package)
    try_time = 0
    while(pid):
        ret, stdout, stderr = exec_adb_cmd('shell kill %s'%(pid))
        if not ret:
            return False
        time.sleep(3)
        try_time += 1
        pid = adb_app_is_running(package)
        if not pid:
            logger.info("Device %s Stop APP:%s Succcess For Description:%s"%(ADB_IPS, package, action_desc))
            return True
        if try_time > 3:
            break;
    return False

def adb_force_stop_system_package(package, action_desc=''):
    global ADB_IPS
    logger.debug("Device %s Stop APP:%s"%(ADB_IPS, package))
    pid = adb_app_is_running(package)
    try_time = 0
    while(pid):
        ret, stdout, stderr = exec_adb_cmd('shell am force-stop %s'%(package))
        if not ret:
            return False
        time.sleep(3)
        try_time += 1
        pid = adb_app_is_running(package)
        if not pid:
            logger.info("Device %s Stop System Package:%s Pid:%s Succcess For Description:%s"%(ADB_IPS, package, pid, action_desc))
            return True
        if try_time > 3:
            break;
    return False

def adb_restart_system_package(package, main_activity, action_desc=''):
    adb_force_stop_system_package(package, action_desc)
    time.sleep(5)
    return adb_start_app(package, main_activity, action_desc=action_desc)

def adb_restart_app(package, main_activity, action_desc=''):
    adb_stop_app(package, action_desc=action_desc)
    time.sleep(5)
    return adb_start_app(package, main_activity, action_desc=action_desc)

def adb_clear_app(package, action_desc=''):
    global ADB_IPS
    logger.debug("Device %s Clear APP Cache:%s"%(ADB_IPS, package))
    cmd = "shell pm clear %s"%(package)
    ret, stdout, stderr = exec_adb_cmd(cmd)
    if not ret:
        return False
    return True

def adb_tap(x, y, action_desc=''):
    global ADB_IPS
    logger.debug("Device %s Tab Position:%s %s For Description:%s"%(ADB_IPS, x, y, action_desc))
    cmd = "shell input tap %s %s"%(x, y)
    ret, stdout, stderr = exec_adb_cmd(cmd)
    return ret

def adb_swipe_down(x, y1, y2, time=50, action_desc=''):
    global ADB_IPS
    logger.debug("Device %s Tab Swip Down, x=%s y from %s to %s For Description:%s"%(ADB_IPS, x, y1, y2, action_desc))
    cmd = 'shell input swipe %s %s %s %s %s'%(x, y1, x, y2, time)
    ret, stdout, stderr = exec_adb_cmd(cmd)
    return ret

def adb_input_text(text, action_desc=''):
    global ADB_IPS
    logger.debug("Device %s Input Text %s For Description:%s"%(ADB_IPS, text, action_desc))
    cmd = 'shell input text "%s" '%(text)
    ret, stdout, stderr = exec_adb_cmd(cmd)
    return ret

def adb_input_event(event, action_desc=''):
    global ADB_IPS
    logger.debug("Device %s Input Event %s For Description:%s"%(ADB_IPS, event, action_desc))
    cmd = 'shell input keyevent %s'
    ret, stdout, stderr = exec_adb_cmd(cmd)
    return ret

def adb_wait(time_ms, action_desc=''):
    global ADB_IPS
    logger.debug("Device %s Wait %s For Description:%s"%(ADB_IPS, time_ms, action_desc))
    time.sleep(time_ms / 1000.0)
    return True

def get_current_activity():
    global ADB_IPS
    cmd = 'shell dumpsys window'
    ret, stdout, stderr = exec_adb_cmd(cmd)
    if not ret:
        return False, stdout, stderr
    null_activity = "mCurrentFocus=null"
    while stdout.find(null_activity) >= 0:
        logger.debug("Device %s Get Current Activity is Null, Wait"%(ADB_IPS))
        time.sleep(3)
        ret, stdout, stderr = exec_adb_cmd(cmd)
        if not ret:
            return False, stdout, stderr
    activity_reg = r'mCurrentFocus=Window\{\w+ \w+ ([a-zA-Z_][a-zA-Z0-9_]*(\.[a-zA-Z_][a-zA-Z0-9_]*)+)/([\.a-zA-Z0-9_]+)\}'
    result = re.search(activity_reg, stdout)
    if not result:
        logger.warning("Device:%s Get Current Activity Parse Regx Fail. stdout:%s stderr:%s"%(ADB_IPS, stdout, stderr))
        return False, stdout, stderr
    logger.debug("Device %s Current Package:%s Activity:%s"%(ADB_IPS, result.group(1), result.group(3)))
    return True, result.group(1), result.group(3)

def get_current_activity_fulltext(text):
    global ADB_IPS
    cmd = 'shell uiautomator dump'
    ret, stdout, stderr = exec_adb_cmd(cmd)
    if not ret:
        return False, stderr

    if get_os() == SYSTEM_OS_WINDOWS:
        cmd = 'shell cat /sdcard/window_dump.xml | findstr "text="'
    else:
        cmd = 'shell cat /sdcard/window_dump.xml | grep "text="'
    ret, stdout, stderr = exec_adb_cmd(cmd)
    if not ret:
        return False, stderr
    
    regx = r'text="([^"]*%s[^"]*)"'%text
    result = re.search(regx, stdout)
    if not result:
        logger.warning("Device %s Check Current Activity Text:%s Not Found. stdout:%s"%(ADB_IPS, text, stdout))
        return False, stdout
    logger.debug("current activity found:%s fulltext:%s"%(text, result.group(1)))
    return True, result.group(1)

def adb_get_window_dump():
    import xmltodict
    global ADB_IPS
    cmd = 'shell uiautomator dump'
    ret, stdout, stderr = exec_adb_cmd(cmd)
    if not ret:
        return False, stderr

    if get_os() == SYSTEM_OS_WINDOWS:
        cmd = 'shell cat /sdcard/window_dump.xml'
    else:
        cmd = 'shell cat /sdcard/window_dump.xml'
    ret, stdout, stderr = exec_adb_cmd(cmd)
    if not ret:
        return False, stderr

    try:
        return True, xmltodict.parse(stdout)
    except Exception as e:
        log.error("Convert Dump Uiautomator Data To Json Error", e)
        return False, str(e)

# 检查当前的activity
def check_current_activity(package, activity_reg, action_desc=''):
    logger.debug("Device %s Check Current Activity(package:%s activity:%s) For Description:%s"%(ADB_IPS, package, activity, action_desc))
    ret, current_package, current_activity = get_current_activity()
    if not ret:
        return False
    if package and current_package != package:
        logger.warning("Device %s Check Current Activity Package:%s Not Equals, need:%s"%(ADB_IPS, current_activity, package))
        return False
    
    if current_activity.find(activity_reg) >= 0 or  re.search(activity_reg, current_activity):
        logger.debug("Device %s Check Current Package And Activity Is Same. package:%s activity:%s"%(ADB_IPS, package, current_activity))
        return True
    logger.warning("Device %s Check Current Activity Package Activity:%s Not Equals, need:%s"%(ADB_IPS, current_activity, activity_reg))
    return False

# 等待当前的activity改变，如果有package必须是相同的package下的acvitity
def wait_for_activity_change(current_package, current_activity, wait_time=3, retry_max=3):
    retry = 0
    activity_change = False
    while retry < retry_max:
        ret, new_package, new_activity  = get_current_activity()
        if not ret:
            return False, "", ""
        if current_package and new_package != current_package:
            logger.warning("Wait Record Activity Change Package Is Not Same. cur:%s last_package:%s"%(cur_package, current_package))
            return False, "", ""
        if new_activity != current_activity and new_package.find(current_activity) < 0 and not re.search(current_activity, new_activity):
            activity_change = True
            break
        retry += 1
        time.sleep(wait_time)
    if not activity_change:
        logger.debug("wait record activity change Fail: last_package:%s last_activity:%s cur_package:%s cur_activity:%s"%(current_package, current_activity, new_package, new_activity))
        return False, "", ""
    logger.debug("wait record activity change Success, update last package,activity. last_package:%s last_activity:%s cur_package:%s cur_activity:%s"%(
                    current_package, current_activity, new_package, new_activity))
    return True, new_package, new_activity

# 等待特定的activity，可以跨Package
def wait_activity(package, activity, wait_time=3, retry_max=3):
    retry = 0
    found_activity = False
    while retry < retry_max:
        ret, cur_package, cur_activity  = get_current_activity()
        if not ret:
            return False
        if not package or package == cur_package:
            if cur_activity.find(activity) >= 0 or  re.search(activity, cur_activity):
                found_activity = True
                break
        retry += 1
        time.sleep(wait_time)
    if not found_activity:
        logger.warning("Wait Next Activity(package:%s activity:%s) Fail. try_time:%s"%( package, activity, retry))
        return False
    return True

ACTION_CLEAR_CACHE = "CLEAR"
ACTION_FORCE_STOP = "FORCE_STOP"
ACTION_START_SYS_PACKAGE = "START_SYS"
ACTION_START = "START"
ACTION_WAIT  = "WAIT"
ACTION_TAP   = "TAP"
ACTION_SWIPE = "SWIPE"
ACTION_INPUT = "INPUT"
ACTION_EVENT = "EVENT"
# 等待Activity的页面，可能有文案关键词
ACTION_SHOW_ACTIVITY = "SHOW_ACTIVITY"
ACTION_WAIT_ACTIVITY = "WAIT_ACTIVITY"
ACTION_CHECK_CUR_TEXT = "CHECK_TEXT"
# 下面两个是Package内的页面跳转检查
ACTION_STEP_START_RECORD_ACTIVITY = "RECORD_ACTIVITY"
ACTION_STEP_WAIT_RECORD_ACTIVITY_CHANGE = "WAIT_RECORD_ACTIVITY_CHANGE"

# 高级封装函数
# 点击按钮到下一个页面
ACTION_TAP_FOR_NEXT_ACTIVITY = "TAP_FOR_NEXT_ACTIVITY"
# 点击按钮到系统权限弹窗
ACTION_TAP_FOR_SYS_PERMISSION = "TAP_FOR_SYS_PERMISSION"
# 系统权限同意授权
ACTION_ACCEPT_SYSTEM_PERMISSION = "TAP_ACCEPT_SYS_PERMISSION"
ACTION_ACCEPT_SYSTEM_PERMISSION_POSITIONS = [500, 710]
# 系统权限拒绝授权
ACTION_DENY_SYSTEM_PERMISSION = "TAP_DENY_SYS_PERMISSION"
ACTION_DENY_SYSTEM_PERMISSION_POSITIONS = [400, 710]
# 滚动长页面
ACTION_SWIPE_LONG_PAGE = "SWIPE_LONG_PAGE"
ACTION_SWIPE_LONG_PAGE_POSITIONS = [350, 500, 200]
def adb_do_actions(actions):
    global ACTION_CLEAR_CACHE
    global ACTION_FORCE_STOP
    global ACTION_START_SYS_PACKAGE
    global ACTION_START
    global ACTION_WAIT
    global ACTION_TAP
    global ACTION_SWIPE
    global ACTION_INPUT
    global ACTION_EVENT
    global ACTION_SHOW_ACTIVITY
    global ACTION_WAIT_ACTIVITY
    global ACTION_CHECK_CUR_TEXT
    global ACTION_STEP_START_RECORD_ACTIVITY
    global ACTION_STEP_WAIT_RECORD_ACTIVITY_CHANGE
    global ACTION_TAP_FOR_NEXT_ACTIVITY
    global ACTION_TAP_FOR_SYS_PERMISSION
    global ACTION_ACCEPT_SYSTEM_PERMISSION
    global ACTION_ACCEPT_SYSTEM_PERMISSION_POSITIONS
    global ACTION_DENY_SYSTEM_PERMISSION
    global ACTION_DENY_SYSTEM_PERMISSION_POSITIONS
    global ACTION_SWIPE_LONG_PAGE
    global ACTION_SWIPE_LONG_PAGE_POSITIONS
    record_package = ''
    record_activity = ''
    for action in actions:
        exec_adb_cmd("shell log -t ADB_CONTROL '%s'"%(json.dumps(action)))
        if action['action'] == ACTION_START or action['action'] == ACTION_START_SYS_PACKAGE:
            if action['action'] == ACTION_START_SYS_PACKAGE:
                ret = adb_restart_system_package(action['pkg_name'], action['main_activity'], action_desc=(action['action_desc'] if 'action_desc' in action else 'START_SYS_PACKAGE'))
            else:
                ret = adb_restart_app(action['pkg_name'], action['main_activity'], action_desc=(action['action_desc'] if 'action_desc' in action else 'START_APP'))
            if not ret:
                return False, "ReStart App Fail. action:%s"%(json.dumps(action))
            time.sleep(5)
            retry = 0
            max_try = 3
            start_success = False
            while retry < max_try:
                ret, package, activity = get_current_activity()
                if not ret:
                    return False, "Restart Get Current Activity Fail. action:%s"%(json.dumps(action))
                # 有可能入口函数是空的或者就是第一个页面
                if (action['index_activity'] and package == action['pkg_name'] and activity.find(action['index_activity']) >= 0 ) or (package == action['pkg_name'] and action['main_activity'] != activity):
                    logger.debug("Start/ReStart App:%s/%s(index:%s) Success, Now Current Activity:%s"%(action['pkg_name'], action['main_activity'], action['index_activity'], activity))
                    start_success = True
                    break
                time.sleep(5)
                retry += 1
            if not start_success:
                logger.debug("Start/ReStart App:%s/%s(index:%s) Fail. Current Package:%s Activity:%s"%(action['pkg_name'], action['main_activity'], action['index_activity'], package, activity))
                return False, "Start/ReStart App:%s/%s(index:%s) Fail. Current Package:%s Activity:%s"%(action['pkg_name'], action['main_activity'], action['index_activity'], package, activity)
        elif action['action'] == ACTION_WAIT:
            ret = adb_wait(action['time'], action_desc=(action['action_desc'] if 'action_desc' in action else 'WAIT_TIME'))
            if not ret:
                return False, "Wait Fail. action:%s"%(json.dumps(action))
        elif action['action'] == ACTION_CLEAR_CACHE:
            ret = adb_clear_app(action['pkg_name'], action_desc=(action['action_desc'] if 'action_desc' in action else 'CLEAR_APP_CACHE'))
            if not ret:
                return False, "Clean Cache Fail. action:%s"%(json.dumps(action))
        elif action['action'] == ACTION_FORCE_STOP:
            ret = adb_force_stop_system_package(action['pkg_name'], action_desc=(action['action_desc'] if 'action_desc' in action else 'FORCE_STOP'))
            if not ret:
                return False, "Force Stop Package Fail. action:%s"%(json.dumps(action))
        elif action['action'] == ACTION_TAP:
            ret = adb_tap(action['x'], action['y'], action_desc=(action['action_desc'] if 'action_desc' in action else 'None'))
            if not ret:
                return False, "Tap Fail. action:%s"%(json.dumps(action))
        elif action['action'] == ACTION_SWIPE:
            ret = adb_swipe_down(action['x'], action['y1'], action['y2'], action_desc=(action['action_desc'] if 'action_desc' in action else 'None'))
            if not ret:
                return False, "Swipe Fail. action:%s"%(json.dumps(action))
        elif action['action'] == ACTION_INPUT:
            ret = adb_input_text(action['text'], action_desc=(action['action_desc'] if 'action_desc' in action else 'None'))
            if not ret:
                return False, "Input Text Fail. action:%s"%(json.dumps(action))
        elif action['action'] == ACTION_EVENT:
            ret = adb_input_event(action['event'], action_desc=(action['action_desc'] if 'action_desc' in action else 'None'))
            if not ret:
                return False, "Input Event Fail. action:%s"%(json.dumps(action))
        elif action['action'] == ACTION_SHOW_ACTIVITY:
            ret, current_package, current_activity  = get_current_activity()
            if not ret:
                return False, "Show Activity Fail. action:%s"%(json.dumps(action))
            logger.info("Current Activity Package:%s Activity:%s"%(current_package, current_activity))
        elif action['action'] == ACTION_WAIT_ACTIVITY:
            ret = wait_activity(action['package'], action['activity'], 
                                                retry_max = (3 if 'retry_max' not in action else action['retry_max']),
                                                wait_time = (3 if 'wait_time' not in action else action['wait_time']))
            if not ret:
                cur_ret, now_package, now_activity  = get_current_activity()
                return False, "Wait Activity Fail. Current (%s->%s) action:%s"%(now_package if cur_ret else "UNKNOW", now_activity if cur_ret else "UNKNOW", json.dumps(action))

            # 需要检查一下activity的字符串？
            if 'text' in action and action['text']:
                ret, fulltext = get_current_activity_fulltext(action['text'])
                if not ret:
                    return False, "Wait Activity And Text Fail. action:%s"%(json.dumps(action))
            logger.debug("Wait Activity(package:%s activity:%s) Success. try_time:%s"%( (action['package'] if 'package' in action else ''), action['activity'], retry))
        elif action['action'] == ACTION_CHECK_CUR_TEXT:
            ret, fulltext = get_current_activity_fulltext(action['text'])
            if not ret:
                return False, "Check Current Activity Text Fail. action:%s"%(json.dumps(action))

        elif action['action'] == ACTION_STEP_START_RECORD_ACTIVITY:
            ret, record_package, record_activity  = get_current_activity()
            if not ret:
                return False, "Record Activity Fail. action:%s"%(json.dumps(action))
            log.debug("Start Record Activity. package:%s activity:%s"%(record_package, record_activity))
        elif action['action'] == ACTION_STEP_WAIT_RECORD_ACTIVITY_CHANGE:
            ret, new_package, new_activity = wait_for_activity_change(record_package, record_activity, 
                                                retry_max = (3 if 'retry_max' not in action else action['retry_max']),
                                                wait_time = (3 if 'wait_time' not in action else action['wait_time']))
            if not ret:
                return False, "Wait Activity(%s->%s) Change Fail. action:%s"%(record_package, record_activity, json.dumps(action))
            record_package = new_package
            record_activity = new_activity
        elif action['action'] == ACTION_TAP_FOR_NEXT_ACTIVITY:
            # 记录当前的Activity
            ret, last_package, last_activity  = get_current_activity()
            if not ret:
                return False, "Tab For Next Activity Get Current Activity Fail. action:%s"%(json.dumps(action))
            # 点击按钮
            ret = adb_tap(action['x'], action['y'], action_desc=(action['action_desc'] if 'action_desc' in action else 'ACTION_TAP_FOR_NEXT_ACTIVITY'))
            if not ret:
                return False, "Tab For Next Activity Fail. action:%s"%(json.dumps(action))
            # 检查到下一页了
            ret, new_package, new_activity = wait_for_activity_change(last_package, last_activity,
                                                retry_max = (3 if 'retry_max' not in action else action['retry_max']),
                                                wait_time = (3 if 'wait_time' not in action else action['wait_time']))
            if not ret:
                return False, "Tab For Next Activity Fail. last_package:%s last_activity:%s action:%s"%(last_package, last_activity, json.dumps(action))
            last_package = new_package
            last_activity = new_activity
        elif action['action'] == ACTION_TAP_FOR_SYS_PERMISSION:
            # 点击按钮
            ret = adb_tap(action['x'], action['y'], action_desc=(action['action_desc'] if 'action_desc' in action else 'ACTION_TAP_FOR_SYS_PERMISSION'))
            if not ret:
                return False, "Tab Fail. action:%s"%(json.dumps(action))
            ret = wait_activity("com.google.android.packageinstaller","GrantPermissionsActivity",
                                                retry_max = (3 if 'retry_max' not in action else action['retry_max']),
                                                wait_time = (3 if 'wait_time' not in action else action['wait_time']))
            if not ret:
                cur_ret, now_package, now_activity  = get_current_activity()
                return False, "Wait System Permission Activity Fail.Current Activity(%s->%s). action:%s"%(now_package if cur_ret else "UNKNOW", now_activity if cur_ret else "UNKNOW", json.dumps(action))
        elif action['action'] == ACTION_ACCEPT_SYSTEM_PERMISSION:
            repeat = action['repeat'] if ( 'repeat' in action and action['repeat']) else 1
            for i in range(repeat):
                ret, now_package, now_activity  = get_current_activity()
                if not ret:
                    return False, "Get Current Activity Fail. action:%s"%(json.dumps(action))
                if now_package.find("com.google.android.packageinstaller") < 0 or now_activity.find("GrantPermissionsActivity") < 0:
                    logger.error("Current Activity(%s->%s) Is Not System Permission Activity", now_package, now_activity)
                    return False, "Current Activity(%s->%s) Is Not System Permission Activity. action:%s"%(now_package, now_activity, json.dumps(action))

                # 点击按钮
                ret = adb_tap(ACTION_ACCEPT_SYSTEM_PERMISSION_POSITIONS[0], ACTION_ACCEPT_SYSTEM_PERMISSION_POSITIONS[1], action_desc=(action['action_desc'] if 'action_desc' in action else 'ACTION_ACCEPT_SYSTEM_PERMISSION'))
                if not ret:
                    return False, "Tab Accept System Permission Fail. action:%s"%json.dumps(action)
                time.sleep(3)
        elif action['action'] == ACTION_DENY_SYSTEM_PERMISSION:
            repeat = action['repeat'] if ( 'repeat' in action and action['repeat']) else 1
            for i in range(repeat):
                ret, now_package, now_activity  = get_current_activity()
                if not ret:
                    return False, "Get Current Activity Fail. action:%s"%(json.dumps(action))
                if now_package.find("com.google.android.packageinstaller") < 0 or now_activity.find("GrantPermissionsActivity") < 0:
                    logger.error("Current Activity(%s->%s) Is Not System Permission Activity", now_package, now_activity)
                    return False, "Current Activity(%s->%s) Is Not System Permission Activity. action:%s"%(now_package, now_activity, json.dumps(action))

                # 点击按钮
                ret = adb_tap(ACTION_DENY_SYSTEM_PERMISSION_POSITIONS[0], ACTION_ACCEPT_SYSTEM_PERMISSION_POSITIONS[1], action_desc=(action['action_desc'] if 'action_desc' in action else 'ACTION_DENY_SYSTEM_PERMISSION'))
                if not ret:
                    return False, "Tab Deny System Permission Fail. action:%s"%(json.dumps(action))
                time.sleep(3)
        elif action['action'] == ACTION_SWIPE_LONG_PAGE:
            if action['repeat']:
                for i in range(action['repeat']):
                    # 滑动
                    ret = adb_swipe_down(ACTION_SWIPE_LONG_PAGE_POSITIONS[0], ACTION_SWIPE_LONG_PAGE_POSITIONS[1], ACTION_SWIPE_LONG_PAGE_POSITIONS[2], action_desc=(action['action_desc'] if 'action_desc' in action else 'ACTION_SWIPE_LONG_PAGE_POSITIONS'))
                    if not ret:
                        return False, "Swipe Fail. action:%s"%(json.dumps(action))
                    time.sleep(1)
            else:
                ret = adb_swipe_down(ACTION_SWIPE_LONG_PAGE_POSITIONS[0], ACTION_SWIPE_LONG_PAGE_POSITIONS[1], ACTION_SWIPE_LONG_PAGE_POSITIONS[2], action_desc=(action['action_desc'] if 'action_desc' in action else 'ACTION_SWIPE_LONG_PAGE_POSITIONS'))
                if not ret:
                    return False, "Swipe Fail. action:%s"%(json.dumps(action))
        time.sleep(1)
    return True, "success"

def parse_adb_action_string(pkg_name, action_string):
    global ACTION_CLEAR_CACHE
    global ACTION_FORCE_STOP
    global ACTION_START_SYS_PACKAGE
    global ACTION_START
    global ACTION_WAIT
    global ACTION_TAP
    global ACTION_SWIPE
    global ACTION_INPUT
    global ACTION_EVENT
    global ACTION_SHOW_ACTIVITY
    global ACTION_WAIT_ACTIVITY
    global ACTION_CHECK_CUR_TEXT
    global ACTION_STEP_START_RECORD_ACTIVITY
    global ACTION_STEP_WAIT_RECORD_ACTIVITY_CHANGE
    global ACTION_TAP_FOR_NEXT_ACTIVITY
    global ACTION_TAP_FOR_SYS_PERMISSION
    global ACTION_ACCEPT_SYSTEM_PERMISSION
    global ACTION_DENY_SYSTEM_PERMISSION
    global ACTION_SWIPE_LONG_PAGE
    DO_ACTIONS = []
    ret, package_info = adb_dump_package(pkg_name)
    if not ret:
        logger.error("Dump Device Package:%s Fail"%(pkg_name))
        return False,[]
    actions = action_string.strip().split(";")
    for action in actions:
        if not action.strip():
            continue
        action_item = action.strip().split(":")
        # 高级函数
        if action_item[0].strip().lower() == ACTION_SHOW_ACTIVITY.lower():
            DO_ACTIONS.append({
                "action":ACTION_SHOW_ACTIVITY,
                "action_desc": action_item[1] if len(action_item) > 1 else ""
                })
            continue
        if action_item[0].strip().lower() == ACTION_SWIPE_LONG_PAGE.lower():
            DO_ACTIONS.append({
                'action': ACTION_SWIPE_LONG_PAGE,
                "repeat": int(action_item[1]) if len(action_item) > 1 else ""
                })
            continue
        if action_item[0].strip().lower() == ACTION_STEP_START_RECORD_ACTIVITY.lower():
            DO_ACTIONS.append({
                "action": ACTION_STEP_START_RECORD_ACTIVITY,
                "action_desc": action_item[1] if len(action_item) > 1 else ""
                })
            continue
        if action_item[0].strip().lower() == ACTION_STEP_WAIT_RECORD_ACTIVITY_CHANGE.lower():
            DO_ACTIONS.append({
                "action": ACTION_STEP_WAIT_RECORD_ACTIVITY_CHANGE,
                "action_desc": action_item[1] if len(action_item) > 1 else ""
                })
            continue
        if action_item[0].strip().lower() == ACTION_ACCEPT_SYSTEM_PERMISSION.lower():
            DO_ACTIONS.append({
                "action": ACTION_ACCEPT_SYSTEM_PERMISSION,
                "repeat": int(action_item[1]) if len(action_item) > 1 else ""
                })
            continue
        if action_item[0].strip().lower() == ACTION_DENY_SYSTEM_PERMISSION.lower():
            DO_ACTIONS.append({
                "action": ACTION_DENY_SYSTEM_PERMISSION,
                "repeat": int(action_item[1]) if len(action_item) > 1 else ""
                })
            continue

        # 系统控制APP函数
        if action_item[0].strip().lower() == ACTION_START.lower() or action_item[0].strip().lower() == ACTION_START_SYS_PACKAGE.lower():
            DO_ACTIONS.append({
                "action": ACTION_START if action_item[0].strip().lower() == ACTION_START.lower() else ACTION_START_SYS_PACKAGE,
                "main_activity": package_info['main_activity'],
                "pkg_name": pkg_name,
                "index_activity": action_item[1] if len(action_item) > 1 else ""
                })
            continue
        if action_item[0].strip().lower() == ACTION_CLEAR_CACHE.lower():
            DO_ACTIONS.append({
                "action":ACTION_CLEAR_CACHE,
                "pkg_name": pkg_name
                })
            continue
        if action_item[0].strip().lower() == ACTION_FORCE_STOP.lower():
            DO_ACTIONS.append({
                "action":ACTION_FORCE_STOP,
                "pkg_name": pkg_name
                })
            continue

        # 操作APP函数
        parameters = action_item[1].split(',') if len(action_item) > 1 else []
        action_desc = action_item[2] if len(action_item) > 2 else None
        if action_item[0].lower() == ACTION_WAIT.lower() and len(parameters) == 1:
            DO_ACTIONS.append({
                "action":ACTION_WAIT,
                "time": int(parameters[0]),
                "action_desc": action_desc
                })
        elif action_item[0].lower() == ACTION_TAP.lower() and len(parameters) == 2:
            DO_ACTIONS.append({
                "action": ACTION_TAP,
                "x": int(parameters[0]),
                "y": int(parameters[1]),
                "action_desc": action_desc
                })
        elif action_item[0].lower() == ACTION_TAP_FOR_NEXT_ACTIVITY.lower() and len(parameters) == 2:
             DO_ACTIONS.append({
                "action": ACTION_TAP_FOR_NEXT_ACTIVITY,
                "x": int(parameters[0]),
                "y": int(parameters[1]),
                "action_desc": action_desc
                })
        elif action_item[0].lower() == ACTION_TAP_FOR_SYS_PERMISSION.lower() and len(parameters) == 2:
            DO_ACTIONS.append({
                "action": ACTION_TAP_FOR_SYS_PERMISSION,
                "x": int(parameters[0]),
                "y": int(parameters[1]),
                "action_desc": action_desc
                })
        elif action_item[0].lower() == ACTION_SWIPE.lower() and len(parameters) == 3:
            DO_ACTIONS.append({
                'action': ACTION_SWIPE,
                'x': int(parameters[0]),
                'y1': int(parameters[1]),
                'y2': int(parameters[2]),
                "action_desc": action_desc
                })
        elif action_item[0].lower() == ACTION_INPUT.lower() and len(parameters) == 1:
            DO_ACTIONS.append({
                "action": ACTION_INPUT,
                "text": parameters[0],
                "action_desc": action_desc
                })
        elif action_item[0].lower() == ACTION_WAIT_ACTIVITY.lower() and len(parameters) > 1:
            DO_ACTIONS.append({
                "action": ACTION_WAIT_ACTIVITY,
                "package": parameters[0],
                "activity": parameters[1],
                'try_max': 3 if len(parameters) <= 2 else int(parameters[2]),
                'text': '' if len(parameters) <= 3 else parameters[3],
                "action_desc": action_desc
                })
        elif action_item[0].lower() == ACTION_CHECK_CUR_TEXT.lower() and len(parameters) == 1:
             DO_ACTIONS.append({
                "action": ACTION_CHECK_CUR_TEXT,
                "text": parameters[0],
                "action_desc": action_desc
                })
        else:
            logger.error("Apk Actions Has Item Invalid. action:%s items:%s"%(action, json.dumps(action_item)))
            return False,[]
    return True,DO_ACTIONS

def adb_insert_sms(sms_list:list):
    for sms in sms_list:
        _address = sms['address'] if 'address' in sms else (sms['phone'] if 'phone' in sms else '')
        _body = sms['body'] if 'body' in sms else (sms['msg'] if 'msg' in sms else '')
        _date = sms['date'] if 'date' in sms else (sms['msgTimeStamp'] if 'msgTimeStamp' in sms else '')
        _type = sms['type'] if 'type' in sms else '' # type=1 Receive， type=2 Send， type=3 draft，type=4 outbox，type=5 fail，type=6 queue
        _read = sms['read'] if 'read' in sms else 1

        if not _address or not _body or not _date or not _type:
            logger.error("Invalid Sms Format. item: address:%s body:%s date:%s type:%s"%(_address, _body, _date, _type))
            return False
        if _type != "1" and _type != "2" and _type != 1 and _type != 2:
            logger.error("Invalid Sms Type Not in/out. item: address:%s body:%s date:%s type:%s"%(_address, _body, _date, _type))
            return False

        # insert_cmd = 'shell content insert --uri content://sms/%s --bind address:s:"%s" --bind body:s:"%s" --bind date:l:%s --bind type:i:%s'%(
        #     "inbox" if ( _type == "1" or _type == 1) else "sent",
        #     _address,
        #     _body,
        #     _date,
        #     _type
        #     )
        # 这个insert是适配virtualbox的andorid 9原生
        _address = _address.replace("'","''")
        _body = _body.replace("'","''")
        sql = f"INSERT INTO sms (address, body, date, type, read) VALUES ('{_address}', '{_body}', {_date}, {_type}, {_read});"
        insert_cmd = "shell sqlite3 /data/user_de/0/com.android.providers.telephony/databases/mmssms.db \\\"" + sql + "\\\""
        ret, stdout, stderr = exec_adb_cmd(insert_cmd)
        if not ret:
            return False
    return True

def adb_clean_all_sms():
    ret, stdout, stderr = exec_adb_cmd("shell sqlite3 /data/user_de/0/com.android.providers.telephony/databases/mmssms.db \\\"delete from sms;\\\"")
    if not ret:
        logger.warning("Delete All Sms Fail")
        return False
    logger.debug("Delete All Sms Success.")
    return True

# 因为body里可能有特殊字符，可能对解析sms库带来问题,需要把body放到最后尽量避免出问题
def adb_get_all_sms(keylist=["address", "date", "type", "read", "body"], where=None, sort=None, limit=None):
    query_sms_cmd = 'shell content query --uri content://sms --projection ' + ",".join(keylist) + \
                                ((' --where "\'' + where+'\'"') if where else "") + \
                                ((' --sort "\'' + sort +'\'"') if sort else "") + \
                                ((' --limit "\'' + str(limit) +'\'"' ) if limit else "")
    ret, stdout, stderr = exec_adb_cmd(query_sms_cmd)
    if not ret:
        logger.warning("Content Query All Sms Fail")
        return False
    sms_list = []
    lines = stdout.splitlines()
    for line in lines:
        # 空行
        if not line.strip() or not line.startswith("Row:"):
            continue
        line = line.strip()
        sms_item = {'src': line}
        last_idx = 0
        i=0
        while i < len(keylist):
            key = keylist[i]
            found_key = key+"="
            begin_idx = line.find(found_key, last_idx)
            if begin_idx < 0:
                logger.error("Parse Sms to Json Error. contact Admin. found_key:%s keylist:%s line:%s", found_key, json.dumps(keylist), line)
                return False
            # 到结束了
            if i + 1 == len(keylist):
                value = line[begin_idx + len(found_key):]
            else:
                # 还没结束
                next_key = ", " + keylist[ i+1 ] + "="
                end_idx = line.find(next_key, begin_idx + len(found_key))
                # 检查后续有没出现跟key一样的内容
                if line.find(next_key, end_idx + len(next_key) ) >= 0:
                    logger.error("Parse Sms Found Same Key in Value Error. contact Admin. key:%s line:%s", next_key, line)
                    return False
                value = line[begin_idx+len(found_key) : end_idx]
                last_idx = end_idx
            sms_item[ key ] = value
            i += 1
        sms_list.append( sms_item )
    logger.debug("Query All Sms Success. size:%s"%(len(sms_list)))
    return sms_list

def adb_insert_call_log(call_log_list:list):
    for call_log in call_log_list:
        _number = call_log['phone'] if 'phone' in call_log else ''
        _type = call_log['type'] if 'type' in call_log else ''
        _date = call_log['date'] if 'date' in call_log else (call_log['callTime'] if 'callTime' in call_log else '')
        _duration = call_log['duration'] if 'duration' in call_log else ''
        _name = call_log['name'] if 'name' in call_log else ''

        if not _number or not _duration or not _date or not _type:
            logger.error("Invalid Calllog Format. item: number:%s date:%s type:%s duration:%s name:%s"%(_number, _date, _type, _duration, _name))
            return False
        if _type not in [-1,1,2,3,4,5,6, "-1","1","2","3","4","5","6"]:
            logger.error("Invalid Calllog Type Not in/out. item: number:%s date:%s type:%s duration:%s name:%s"%(_number, _date, _type, _duration, _name))
            return False

        insert_cmd = 'shell content insert --uri content://call_log/calls --bind number:s:\\"%s\\" --bind date:l:%s --bind type:i:%s --bind duration:i:%s --bind name:s:\\"%s\\"'%(
            _number,
            _date,
            _type,
            _duration,
            _name
            )
        ret, stdout, stderr = exec_adb_cmd(insert_cmd)
        if not ret or stdout.strip():
            return False
    return True

def adb_clean_all_call_log():
    ret, stdout, stderr = exec_adb_cmd("shell content delete --uri content://call_log/calls")
    if not ret:
        return False
    logger.debug("Delete All Call Logs Success")
    return True

def adb_get_all_call_log():
    """查询全部call logs"""
    ret, stdout, stderr = exec_adb_cmd("shell content query --uri content://call_log/calls")
    if not ret:
        logger.error(f"Query all Call Logs Error:{stderr}")
        return None
    calls = []
    if stdout:
        lines = stdout.splitlines()
        for line in lines:
            line = line.strip()
            if not line or not line.startswith("Row:"):
                continue

            fields = dict(re.findall(r'(\w+)=([^,]*)', line))
            phone = fields.get('number', '')
            name = fields.get('name', '')
            call_time = fields.get('date')
            duration = fields.get('duration', 0)
            call_type = fields.get('type')

            # 替换NULL为""
            phone = "" if phone == "NULL" else phone
            name = "" if name == "NULL" else name
            call_time = "" if call_time == "NULL" else call_time
            duration = "" if duration == "NULL" else duration
            call_type = "" if call_type == "NULL" else call_type

            calls.append({
                "phone": phone,
                "callTime": call_time,
                "name": name,
                "type": call_type,
                "duration": duration
            })

    logger.debug("Query All Call Logs Success. size:%s"%(len(calls)))
    return calls


def adb_insert_contact(name, phone):
    """插入联系人信息"""
    # 先插入空的联系人记录id
    ret, stdout, stderr = exec_adb_cmd(
        "shell content insert --uri content://com.android.contacts/raw_contacts --bind account_type:s:null --bind account_name:s:null")
    if not ret:
        logger.error(f"Insert Contact id error:{stderr}")
        return False

    # 获取插入插入的自增id
    ret, stdout, stderr = exec_adb_cmd(
        "shell content query --uri content://com.android.contacts/raw_contacts --projection _id")
    if not ret and not stdout:
        logger.error(f"Insert Contact not found Contact id")
        return False
    # 提取最大id
    ids = []
    for line in stdout.splitlines():
        if line.startswith("Row:"):
            match = re.search(r"_id=(\d+)", line)
            if match:
                ids.append(match.group(1))
    if not ids:
        logger.error("Insert Contact id not exists")
        return False
    raw_contact_id = max(ids)

    # 插入姓名和号码
    ret, stdout, stderr = exec_adb_cmd(f'shell content insert --uri content://com.android.contacts/data '
                                       f'--bind raw_contact_id:i:{raw_contact_id} '
                                       f'--bind mimetype:s:vnd.android.cursor.item/name '
                                       f'--bind data1:s:{shlex.quote(name)}')
    if not ret:
        logger.error(f"Insert Contact name error:{stderr}")
        return False
    ret, stdout, stderr = exec_adb_cmd(f'shell content insert --uri content://com.android.contacts/data '
                                       f'--bind raw_contact_id:i:{raw_contact_id} '
                                       f'--bind mimetype:s:vnd.android.cursor.item/phone_v2 '
                                       f'--bind data1:s:{shlex.quote(phone)} '
                                       f'--bind data2:i:2')  # 2=TYPE_MOBILE
    if not ret:
        logger.error(f"Insert Contact phone error:{stderr}")
        return False

    return True


def adb_clean_contacts():
    """删除所有联系人"""
    ret, stdout, stderr = exec_adb_cmd(f'shell content delete --uri content://com.android.contacts/raw_contacts')
    if not ret:
        logger.error(f"Clean Contacts error:{stderr}")
        return False
    return True


def adb_insert_contacts_from_call_logs(call_logs):
    """从通话记录中提取name&phone不为空的记录，并创建对应的联系人信息并插入到联系人数据库"""
    if not call_logs:
        return
    # 收集所有联系人
    unique_contacts = set()
    for call in call_logs:
        name = call.get("name", "").strip()
        phone = call.get("phone", "").strip()
        if name and phone:
            unique_contacts.add((name, phone))

    # 插入联系人
    for name, phone in unique_contacts:
        adb_insert_contact(name, phone)

def clean_logcat():
    global ADB_IPS
    logger.debug("Start To Clean Logcat of %s"%(ADB_IPS))
    cmd = "logcat -c"
    ret, stdout, stderr = exec_adb_cmd(cmd)
    if not ret:
        return False
    return True

def dump_logcat():
    global ADB_IPS
    logger.debug("Start To Dump Logcat of %s"%(ADB_IPS))
    cmd = "logcat -d"
    ret, stdout, stderr = exec_adb_cmd(cmd, connect_debug=True)
    if not ret:
        return False, ""
    return True, stdout

# 查看当前进程里包名的进程号
def check_apk_pid(pkg_name):
    if not re.search(r'^[A-Za-z0-9_\\-\\.]+$', pkg_name):
        logger.error("Get Apk Pid Package:%s Is Not Valid"%(pkg_name))
        return None
    cmd = "shell ps | grep %s"%(pkg_name)
    ret, stdout, stderr = exec_adb_cmd(cmd)
    if not ret or not stdout:
        return None
    if stdout.count("\n") != 0:
        logger.warning("Get Apk Pid Package Not Found Or Not Only One:%s"%(stdout))
        return None

    outArr = re.sub(r'( |\n)+', ' ', stdout).split()
    if pkg_name != outArr[ -1 ]:
        logger.error("Get Apk Pid Package Not Unique need:%s != found:%s"%(pkg_name, outArr[ -1 ]))
        return None
    return outArr[ 1 ]

# 分析logcat查看启动APP的PID信息
def parse_logcat_get_pids(logcat, pkg_name):
    if not re.search(r'^[A-Za-z0-9_\\-\\.]+$', pkg_name):
        logger.error("Package:%s Is Not Valid"%(pkg_name))
        return None
    regx = r'[\n^][\d -]+ \d{2}:\d{2}:\d{2}.\d+ .+ Start proc \d+:%s/.+'%(pkg_name)
    result = re.findall(regx, logcat)
    if not result:
        logger.debug("Package:%s Not Found Start Process Log"%(pkg_name))
        return []
    pids = []
    for start_proc_line in result:
        line_result = re.search(r'([\d -]+-\d{2} \d{2}:\d{2}:\d{2}).+Start proc (\d+):%s/'%(pkg_name), start_proc_line)
        if not line_result:
            logger.warning("Package:%s Start Proc Line:%s Format Error"%(pkg_name, start_proc_line))
            return None
        pids.append({
            'logcat_time': line_result.group(1),
            'pid': int(line_result.group(2))
            })
    logger.debug("Package:%s Found Start Proc List:%s"%(pkg_name, json.dumps(pids)))
    return pids

# 分析logcat查看PID的所有af埋点信息
def parse_logcat_get_pid_appsflyer_event(logcat, pid):
    regx = r'[^\n\r].* %s .+ AppsFlyer.+ preparing data:.*[$\n\r]'%(pid)
    result = re.findall(regx, logcat)
    if not result:
        logger.debug("Not Found Pid:%s AppsFlyer Event Log"%(pid))
        return []
    events = []
    for event_line in result:
        line_result = re.search(r'([\d -]+-\d{2} \d{2}:\d{2}:\d{2}).+ preparing data:(.*)[$\n\r]', event_line)
        if not line_result:
            logger.warning("Pid:%s AppsFlyer Event Line:%s Format Error"%(pid, event_line))
            return None
        try:
            event_info = json.loads(line_result.group(2))
            event_info['logcat_time'] = line_result.group(1)
            events.append(event_info)
        except Exception as jsonE:
            logger.error("Pid:%s Parse AppsFlyer Event Info:%s Format Error %s"%(pid, line_result.group(2), jsonE))
            return None

    logger.debug("Found Pid:%s AppsFlyer Event Size:%s"%(pid, len(events)))
    return events

def parse_logcat_get_appsflyer_event(logcat, pkg_name):
    pids_info = parse_logcat_get_pids(logcat, pkg_name)
    if not pids_info:
        return []
    events = []
    for pid_info in pids_info:
        pid_events = parse_logcat_get_pid_appsflyer_event(logcat, pid_info['pid'])
        if pid_events == None:
            logger.error("Parse AppsFlyer Pid:%s Events Fail."%(pid_info['pid']))
            return None
        for pid_event in pid_events:
            pid_event['logcat_pid'] = pid_info['pid']
            pid_event['logcat_pid_start_time'] = pid_info['logcat_time']
            events.append(pid_event)
    return events

# 分析logcat查看PID的所有埋点信息
def parse_logcat_get_firebase_event(logcat, pkg_name):
    regx = r'[^\n\r].+ FA-SVC .+Event recorded: Event.*[$\n\r]'
    result = re.findall(regx, logcat)
    if not result:
        logger.debug("Not Found Package:%s FireBase Event Log"%(pkg_name))
        return []
    events = []
    for event_line in result:
        line_result = re.search(r'([\d -]+-\d{2} \d{2}:\d{2}:\d{2}).+ Event recorded: Event{(.*)}.*[$\n\r]', event_line)
        if not line_result:
            logger.warning("Package:%s FireBase Event Line:%s Format Error"%(pkg_name, event_line))
            return None
        time = line_result.group(1)
        event_param = line_result.group(2)
        params = event_param.split(",")
        if len(params) == 0:
            logger.warning("Package:%s FireBase Event Line:%s Format Error"%(pkg_name, event_line))
            return None
        event_info = { "logcat_time": time }
        param_flag = False
        for param in params:
            kv = param.strip().split("=")
            if kv[0] == 'params' and kv[1].startswith("Bundle[{"):
                param_flag = True
                kv = [ kv[1][len("Bundle[{") : ], kv[2] ]

            if param_flag and kv[1].endswith("]"):
                param_flag = False
            if len(kv) != 2:
                logger.warning("Package:%s FireBase Event Param:%s Format Error. Line:%s"%(pkg_name, param, event_line))
                return None
            v = kv[1]
            if v and ( (v[0] == "'" and v[-1] == "'") or (v[0] == '"' and v[-1] == '"') ):
                v = v[1:-1]
            if param_flag:
                if "params" not in event_info:
                    event_info['params'] = {}
                event_info['params'][ kv[0] ] = v
            else:
                event_info[ kv[0] ] = v
        if 'appId' not in event_info or event_info['appId'] != pkg_name:
            continue

        events.append(event_info)

    logger.debug("Package:%s Found FireBase Event Size:%s"%(pkg_name, len(events)))
    return events

# 分析logcat查看所有自定义埋点
def parse_logcat_get_pid_customer_event(logcat, pid):
    regx = r'[^\n\r].* %s .+ customer event:.*[$\n\r]'%(pid)
    result = re.findall(regx, logcat)
    if not result:
        logger.debug("Not Found Pid:%s Customer Event Log"%(pid))
        return []
    events = []
    for event_line in result:
        line_result = re.search(r'([\d -]+-\d{2} \d{2}:\d{2}:\d{2}).+ customer event:(.*)[$\n\r]', event_line)
        if not line_result:
            logger.warning("Pid:%s Customer Event Line:%s Format Error"%(pid, event_line))
            return None
        try:
            event_info = json.loads(line_result.group(2))
            event_info['logcat_time'] = line_result.group(1)
            events.append(event_info)
        except Exception as jsonE:
            logger.error("Pid:%s Parse Customer Event Info:%s Format Error %s"%(pid, line_result.group(2), jsonE))
            return None

    logger.debug("Pid Found Customer Event Size:%s"%(len(events)))
    return events

def parse_logcat_get_customer_event(logcat, pkg_name):
    pids_info = parse_logcat_get_pids(logcat, pkg_name)
    if not pids_info:
        return []
    events = []
    for pid_info in pids_info:
        pid_events = parse_logcat_get_pid_customer_event(logcat, pid_info['pid'])
        if pid_events == None:
            logger.error("Parse Customer Pid:%s Events Fail."%(pid_info['pid']))
            return None
        for pid_event in pid_events:
            pid_event['logcat_pid'] = pid_info['pid']
            pid_event['logcat_pid_start_time'] = pid_info['logcat_time']
            events.append(pid_event)
    return events

def parse_logcat_get_pid_submitinfo_sms(logcat, pid):
    regx = r'[^\n\r].* %s .+submit sms completed:.*[$\n\r]'%(pid)
    result = re.findall(regx, logcat)
    if not result:
        logger.debug("Not Found Pid:%s SubmitInfo Sms Log"%(pid))
        return []
    events = []
    sms_size = 0
    for event_line in result:
        line_result = re.search(r'([\d -]+-\d{2} \d{2}:\d{2}:\d{2}).+submit sms completed:(.*)[$\n\r]', event_line)
        if not line_result:
            logger.warning("Pid:%s SubmitInfo Sms Line:%s Format Error"%(pid, event_line))
            return None
        try:
            sms_list = json.loads(line_result.group(2))
            sms_size += len(sms_list)
            event_info = {
                "sms_list" : sms_list,
                "logcat_time" : line_result.group(1)
            }
            events.append(event_info)
        except Exception as jsonE:
            logger.error("Pid:%s Parse SubmitInfo Sms Info:%s Format Error e:%s"%(pid, line_result.group(2), jsonE))
            return None

    logger.debug("Pid Found SubmitInfo Sms Log Size:%s total sms size:%d"%(len(events), sms_size))
    return events

def parse_logcat_get_submitinfo_sms(logcat, pkg_name):
    pids_info = parse_logcat_get_pids(logcat, pkg_name)
    if not pids_info:
        return []
    events = []
    for pid_info in pids_info:
        pid_events = parse_logcat_get_pid_submitinfo_sms(logcat, pid_info['pid'])
        if pid_events == None:
            logger.error("Parse Pid:%s SubmitInfo sms Fail."%(pid_info['pid']))
            return None
        for pid_event in pid_events:
            pid_event['logcat_pid'] = pid_info['pid']
            pid_event['logcat_pid_start_time'] = pid_info['logcat_time']
            events.append(pid_event)
    return events

def parse_logcat_get_pid_submitinfo_calllog(logcat, pid):
    regx = r'[^\n\r].* %s .+submit calllog .* completed.*[$\n\r]'%(pid)
    result = re.findall(regx, logcat)
    if not result:
        logger.debug("Not Found Pid:%s SubmitInfo Calllog Log"%(pid))
        return []
    events = []
    ori_events = {}
    for event_line in result:
        line_result = re.search(r'([\d -]+-\d{2} \d{2}:\d{2}:\d{2}).+submit calllog (\w+) (\d+) completed(\d*):(.*)[$\n\r]', event_line)
        if not line_result:
            logger.warning("Pid:%s SubmitInfo Calllog Line:%s Format Error"%(pid, event_line))
            return None
        try:
            # 这里可能会调用多次SubmitInfo，每次submitInfo的timestamp是一样的，需要用timestamp进行聚合
            timestamp = line_result.group(3)
            if timestamp not in ori_events:
                ori_events[ timestamp ] = []
            ori_events[ timestamp ].append({
                "logcat_time": line_result.group(1),
                "country": line_result.group(2),
                "timestamp": int(line_result.group(3)),
                "logIdx": int(line_result.group(4)),
                "calllog": line_result.group(5)
                })
        except Exception as e:
            logger.error("Pid:%s Parse SubmitInfo Calllog Line:%s Format Error e:%s"%(pid, event_line, e))
            return None
    logger.debug("Pid:%s Parse Calllog:%s"%(pid, json.dumps(ori_events)))

    for timestamp in ori_events:
        ori_event = ori_events[ timestamp ]
        # 先排序，再按照序号拼
        sort_evnt_parts = ori_event.sort(key=lambda x: x['logIdx'])
        logcat_time = ''
        country = ''

        calllog_list = []
        calllog_json_str = ''
        line_idx = 1 #日志编号从1开始
        while line_idx < len(ori_event) +1:
            event_part = ori_event[ line_idx-1 ]
            if event_part['logIdx'] != line_idx:
                logger.error("Pid:%s Parse SubmitInfo Calllog PartLine:%d Format Error e:%s"%(pid, line_idx))
                return None
            logcat_time = event_part['logcat_time']
            country = event_part['country']
            # 先看json是否能解析
            try:
                calllog_list_part = json.loads(event_part['calllog'])
                calllog_list.extend( calllog_list_part )
            except Exception as jsonE:
                # 再进行拼接
                calllog_json_str += event_part['calllog'].strip()
            line_idx += 1
        if calllog_json_str:
            try:
                calllog_list = json.loads(calllog_json_str)
            except Exception as jsonE:
                logger.error("Pid:%s Parse SubmitInfo Calllog Json:%s Format Error e:%s"%(pid, calllog_json_str, jsonE))
                return None

        event_info = {
            "calllog_list" : calllog_list,
            "logcat_time" : logcat_time,
            "country": country,
            "timestamp": timestamp,
        }
        events.append(event_info)
        

    logger.debug("Pid Found SubmitInfo Calllog Log Size:%s total Calllo size:%d"%(len(events), len(calllog_list)))
    return events

def parse_logcat_get_submitinfo_calllog(logcat, pkg_name):
    pids_info = parse_logcat_get_pids(logcat, pkg_name)
    if not pids_info:
        return []
    events = []
    for pid_info in pids_info:
        pid_events = parse_logcat_get_pid_submitinfo_calllog(logcat, pid_info['pid'])
        if pid_events == None:
            logger.error("Parse Pid:%s SubmitInfo Calllog Fail."%(pid_info['pid']))
            return None
        for pid_event in pid_events:
            pid_event['logcat_pid'] = pid_info['pid'] 
            pid_event['logcat_pid_start_time'] = pid_info['logcat_time'] 
            events.append(pid_event) 
    return  events

def disconnect_adb():
    global ADB_TOOL
    global ADB_IPS
    result = subprocess.run('"%s" disconnect %s'%(ADB_TOOL, ADB_IPS), shell=True)
    if result.returncode != 0:
        logger.warning("Device DisConnect Fail. %s"%(ADB_IPS))
    else:
        logger.debug("DisConnect Device :%s"%(ADB_IPS))

# True 成功
# False adb连接失败或者执行Test Cmd失败
# None adb基本命令都失败了，是个异常
def adb_check_simulator_can_connect():
    global ADB_TOOL
    global ADB_IPS
    global ADB_SERVER_HOST
    if not ADB_TOOL or not ADB_IPS:
        logger.error("ADB Tool Is Not Set or ADB IPS is Empty")
        return False
    adb_devices_cmd = '"%s" %s devices'%(ADB_TOOL, f"-H {ADB_SERVER_HOST} " if ADB_SERVER_HOST else '')
    result = subprocess.run(adb_devices_cmd, shell=True, stdout=subprocess.PIPE, stderr=subprocess.PIPE)
    if result.returncode == 0:
        msg = decode_stdout(result.stdout)
        regx = r'%s(\t| )+\w+'%(ADB_IPS.replace(".",r"\."))
        adb_status = re.search(regx, msg)
        # 没有找到ADB链接，尝试链接
        is_connected = False
        if not adb_status:
            logger.debug("Android Simulator ADB Not Connect, Check Connecting")
            connect_ret = subprocess.run('"%s" %s connect %s'%(ADB_TOOL, f"-H {ADB_SERVER_HOST} " if ADB_SERVER_HOST else '', ADB_IPS), shell=True, stdout=subprocess.PIPE, stderr=subprocess.PIPE)
            if connect_ret.returncode == 0 and decode_stdout(connect_ret.stdout).find("connected") >= 0:
                logger.debug("Android Simulator ADB Connected. stdout:%s"%(decode_stdout(connect_ret.stdout)))
                is_connected = True
            else:
                logger.debug("Android Simulator ADB Connect Fail. retcode:%d stdout:%s stderr:%s"%(connect_ret.returncode, decode_stdout(connect_ret.stdout), decode_stdout(connect_ret.stderr)))
                return False
        elif adb_status.group().find("device") >= 0:
            logger.debug("Android Simulator Is Started. ADB Connected:%s"%(adb_status.group()))
            is_connected = True
        if is_connected:
            result = subprocess.run('"%s" %s -s %s shell echo "Im Connected"'%(ADB_TOOL, f"-H {ADB_SERVER_HOST} " if ADB_SERVER_HOST else '', ADB_IPS), shell=True)
            if result.returncode == 0:
                logger.debug("Android Simulator Check Cmd Success")
                return True
            else:
                logger.debug("Android Simulator Is Started. Test Cmd Fail")
                return False
        else:
            logger.debug("Android Simulator:%s Adb Connect Check Fail. cmd:%s msg:%s"%(ADB_IPS, adb_devices_cmd, re.sub(r'(\n|\r)+', ' ', msg)))
            return False
    else:
        logger.warning("ADB Check Devices Fail. cmd:%s stdout:%s stderr:%s"%(adb_devices_cmd, re.sub(r'(\n|\r)+', ' ', decode_stdout(result.stdout)), decode_stdout(result.stderr)))
        return None

    logger.debug("Android Simulator:%s Adb Connect Check Fail. cmd:%s"%(ADB_IPS, adb_devices_cmd))
    return False

def mumu_get_all_players():
    global MUMU_MANAGER
    global EXECUTOR_IP
    if not MUMU_MANAGER:
        logger.error("Mumu Manager Program Not Set")
        return False, "Mumu Manager Program Not Set"
    mumu_players_info = subprocess.run('"%s" info --vmindex all'%(MUMU_MANAGER), shell=True, stdout=subprocess.PIPE, stderr=subprocess.PIPE)
    if mumu_players_info.returncode != 0:
        logger.error("Mumu Player Get Vm List Fail. stdout:%s stderr:%s"%(decode_stdout(mumu_players_info.stdout), decode_stdout(mumu_players_info.stderr)))
        return False, "Internal Error: Android Simulator Get Info Fail"
    players = json.loads(decode_stdout(mumu_players_info.stdout))
    logger.debug("All players:%s"%(json.dumps(players)))
    ips_players = {}
    for player_idx, player_info in players.items():
        if "adb_host_ip" in player_info:
            adb_ips = (player_info["adb_host_ip"] if player_info["adb_host_ip"] != "127.0.0.1" else EXECUTOR_IP) + ":" + str(player_info["adb_port"])
            ips_players[ adb_ips ] = player_info
        else:
            adb_ips = EXECUTOR_IP + ":" + player_info["name"]
            ips_players[ adb_ips ] = player_info
    logger.info("Get All Player Info:%s"%(json.dumps(ips_players)))
    return True, ips_players

def mumu_get_player(all_players, adb_ips):
    if adb_ips in all_players:
        return all_players[ adb_ips ]
    return None

def mumu_get_player_info(adb_ips):
    ret, all_players = mumu_get_all_players()
    if not ret or not all_players:
        logger.error("Get All Player Fail.");
        return None
    player_info = mumu_get_player(all_players, adb_ips)
    if not player_info:
        logger.warning("Cannot Found mumu player:%s in list:%s"%(adb_ips, json.dumps(all_players)))
        return None
    return player_info

def mumu_get_player_idx(adb_ips):
    player_info = mumu_get_player_info(adb_ips)
    return player_info['index'] if player_info else None

def mumu_manager_player_cmd(cmd, player_idx):
    global MUMU_MANAGER
    manager_cmd = '"%s" %s -v %s'%(MUMU_MANAGER, cmd, player_idx)
    result = subprocess.run(manager_cmd, shell=True, stdout=subprocess.PIPE, stderr=subprocess.PIPE)
    if result.returncode != 0:
        logger.error("Mumu Player Exec CMD Fail. cmd:%s stdout:%s stderr:%s"%(manager_cmd, decode_stdout(result.stdout), decode_stdout(result.stderr)))
        return False, "Internal Error: Android Simulator Exec Manager CMD Fail"
    logger.debug("MuMu Player Exec Cmd Succ. cmd:%s"%(manager_cmd))
    return True, json.loads(decode_stdout(result.stdout))

def mumu_start_player(player_idx):
    return mumu_manager_player_cmd("control launch", player_idx)
def mumu_stop_player(player_idx):
    return mumu_manager_player_cmd("control shutdown", player_idx)
def mumu_restart_player(player_idx):
    return mumu_manager_player_cmd("control restart", player_idx)

def check_player_is_started(player_info):
    started = False
    if player_info["is_android_started"] and player_info["is_process_started"]:
        logger.debug("Android Simulator Is Started. Check ADB Connect. info:%s"%(json.dumps(player_info)))
        started = True
    elif player_info["is_process_started"] and "player_state" in player_info and player_info["player_state"] == "start_finished":
        logger.debug("Android Simulator Is Started Of Player State. check ADB Connect. info:%s"%(json.dumps(player_info)))
        started = True
    if started:
        adb_test_connect = adb_check_simulator_can_connect()
        if adb_test_connect:
            return True 
        return False
    logger.debug("Android Simulator Is Not Started")
    return None

def mumu_check_player_is_started(player_idx):
    ret, PLAYER_INFO = mumu_manager_player_cmd("info", player_idx)
    if ret:
        return check_player_is_started(PLAYER_INFO)
    logger.warning("Android Simulator Get Info Fail, Not Started")
    return None

def mumu_wait_for_player_started(player_idx):
    if mumu_check_player_is_started(player_idx):
        return True
    logger.info("Wait For Android Simulator Start...")
    for wait_idx in range(20):
        if mumu_check_player_is_started(player_idx):
            return True
        logger.debug("Check Android Is Not Start, Wait... ")
        if wait_idx > 0 and wait_idx % 3 == 0:
            logger.debug("Check Android Fail,Try DisConnect And Check")
            disconnect_adb()
        time.sleep(15)
    
    logger.warning("Android Simulator Started Fail. ")
    return False

def mumu_reset_android_room(player_idx):
    global MUMU_MAIN_PATH
    reset_room_path = os.path.join(MUMU_MAIN_PATH, "root_base_room")
    player_room_path = os.path.join(MUMU_MAIN_PATH, "vms", "MuMuPlayer-12.0-%s"%(str(player_idx) if type(player_idx) == int else player_idx))
    if not os.path.exists(reset_room_path):
        logger.info("Reset Android Simulator Room Path:%s Is Not Exists, Download It"%(reset_room_path))
        os.makedirs(reset_room_path)
        download_file("https://app.xcreditech.com/build_tool/tool/data.vdi", reset_room_path)
        download_file("https://app.xcreditech.com/build_tool/tool/ota.vdi", reset_room_path)

    # 还原模拟器的room
    logger.info("Start To Reset Android Simulator Room:%s..."%(player_room_path))
    for filename in os.listdir(player_room_path):
        if filename == "configs":
            continue
        file_path = os.path.join(player_room_path, filename)
        if os.path.isfile(file_path):
            os.remove(file_path)
        elif os.path.isdir(file_path):
            try:
                shutil.rmtree(file_path)
            except Exception as rmE:
                logger.warning("Reset Android Simulator Remove Path:%s Fail"%(file_path))
    download_file(os.path.join(reset_room_path, "data.vdi"), player_room_path)
    download_file(os.path.join(reset_room_path, "ota.vdi"), player_room_path)
    logger.info("Finish Reset Android Simulator Room:%s"%(player_room_path))

def mumu_start_manager_if_norunning():
    global MUMU_MULTIPLAYER
    if not check_process_run(MUMU_MULTIPLAYER):
        logger.info("MuMuMultiPlayer Not Start, Start It. %s"%(MUMU_MULTIPLAYER))
        start_process(MUMU_MULTIPLAYER)
    else:
        logger.info("MuMuMultiPlayer Is Started. %s"%(MUMU_MULTIPLAYER))

def virtualbox_manager_player_cmd(player_idx, main_cmd, sub_cmd=""):
    global VIRTUAL_BOX_MANAGER
    if not VIRTUAL_BOX_MANAGER:
        logger.error("VirtualBox Manager Program Not Set")
        return None
    manager_cmd = '"%s" %s "%s" %s'%(VIRTUAL_BOX_MANAGER, main_cmd, player_idx, sub_cmd)
    result = subprocess.run(manager_cmd, shell=True, stdout=subprocess.PIPE, stderr=subprocess.PIPE)
    if result.returncode != 0:
        logger.error("VirtualBox Player Exec CMD Fail. cmd:%s stdout:%s stderr:%s"%(manager_cmd, decode_stdout(result.stdout), decode_stdout(result.stderr)))
        return False, "Internal Error: VirtualBox Exec Manager CMD Fail"
    logger.debug("VirtualBox Player Exec Cmd Succ. cmd:%s"%(manager_cmd))
    return True, decode_stdout(result.stdout)

def virtualbox_clone_player(from_player_idx, to_player_idx):
    global VIRTUAL_BOX_MANAGER
    if not VIRTUAL_BOX_MANAGER:
        logger.error("VirtualBox Manager Program Not Set")
        return None
    manager_cmd = '"%s" clonevm "%s" --name "%s" --mode=all --register'%(VIRTUAL_BOX_MANAGER, from_player_idx, to_player_idx)
    result = subprocess.run(manager_cmd, shell=True, stdout=subprocess.PIPE, stderr=subprocess.PIPE)
    if result.returncode != 0:
        logger.error("VirtualBox Player Clone CMD Fail. cmd:%s stdout:%s stderr:%s"%(manager_cmd, decode_stdout(result.stdout), decode_stdout(result.stderr)))
        return False, "Internal Error: VirtualBox Clone VM Fail"
    logger.debug("VirtualBox Clone VM:%s From VM:%s Success"%(to_player_idx, from_player_idx))
    return True, "VirtualBox Clone Vm Success"

def virtualbox_init_player_port_forward(player_idx):
    return virtualbox_manager_player_cmd(player_idx, "modifyvm", "--nat-pf1 %s,tcp,,%s,,5555"%(player_idx, player_idx))

def virtualbox_delete_android_room(player_idx):
    return virtualbox_manager_player_cmd(player_idx, "unregistervm", "--delete-all")

def virtualbox_reset_android_room(player_idx, init_player_idx="0"):
    global VIRTUAL_BOX_MANAGER
    if not VIRTUAL_BOX_MANAGER:
        logger.error("VirtualBox Manager Program Not Set")
        return None
    vm_info = subprocess.run('"%s" showvminfo %s'%(VIRTUAL_BOX_MANAGER, player_idx), stdout=subprocess.PIPE, stderr=subprocess.PIPE)
    if vm_info.returncode == 0:
        # 没有删除的先删除
        logger.debug("VirtualBox Found VM:%s Delete It."%(player_idx))
        del_ret,del_msg = virtualbox_delete_android_room(player_idx)
        if not del_ret:
            logger.error("VirtualBox Manager Delete Vm:%s Fail. msg:%s"%(player_idx, del_msg))
            return False
    else:
        logger.debug("VirtualBox Found VM:%s, Clone New One."%(player_idx))
    clone_ret, clone_msg = virtualbox_clone_player(init_player_idx, player_idx)
    if not clone_ret:
        logger.error("VirtualBox Manager Clone VM:%s From vm:%s Fail. msg:%s"%(player_idx, init_player_idx, clone_msg))
        return False
    port_forward_ret, port_forward_msg = virtualbox_init_player_port_forward(player_idx)
    if not port_forward_ret:
        logger.error("VirtualBox Manager Set Port Porward:%s to 5555 VM:%s From vm:%s Fail. msg:%s"%(player_idx, player_idx, init_player_idx, port_forward_msg))
        return False
    return True

def virtualbox_start_player(player_idx):
    return virtualbox_manager_player_cmd(player_idx, "startvm")

def virtualbox_stop_player(player_idx):
    return virtualbox_manager_player_cmd(player_idx, "controlvm", "poweroff")

def virtualbox_shutdown_player(player_idx):
    return virtualbox_manager_player_cmd(player_idx, "controlvm", "shutdown --force")

def virtualbox_restart_player(player_idx):
    virtualbox_stop_player(player_idx)
    time.sleep(3)
    return virtualbox_start_player(player_idx)

def virtualbox_add_resolution(player_idx, width, height, color=32):
    # android 启动参数 nomodeset xforcevesa UVESA_MODE=720x1280 DPI=320
    # VBoxManage.exe setextradata xxxx CustomVideoMode1 720x1280x32
    # shell settings put system screen_off_timeout 2147483647
    return virtualbox_manager_player_cmd(player_idx, "setextradata", "CustomVideoMode1", "%sx%sx%s"%(
                    width if type(width) == str else str(width), height if type(height) == str else str(height), color if type(color) == str else str(color)))

def virtualbox_get_player(player_idx):
    global VIRTUAL_BOX_MANAGER
    if not VIRTUAL_BOX_MANAGER:
        logger.error("VirtualBox Manager Program Not Set")
        return None
    vm_info = subprocess.run('"%s" showvminfo %s'%(VIRTUAL_BOX_MANAGER, player_idx), stdout=subprocess.PIPE, stderr=subprocess.PIPE)
    if vm_info.returncode != 0:
        logger.error("VirtualBox Get Vm:%s Info Fail. stdout:%s stderr:%s"%(player_idx, decode_stdout(vm_info.stdout), decode_stdout(vm_info.stderr)))
        return None
    vm_text = decode_stdout(vm_info.stdout)
    items = vm_text.strip().split("\n")
    player_info = {}
    for item in items:
        kv = item.split(":")
        if len(kv) < 2:
            continue
        player_info[ kv[0].strip() ] = kv[1].strip()
    if "Name" not in player_info:
        logger.error("VirtualBox Get Vm:%s Info Fail. vm_text:%s"%(player_idx, vm_text))
        return False
    return player_info

def virtualbox_player_is_started(player_idx):
    player_info = virtualbox_get_player(player_idx)
    if not player_info or "State" not in player_info:
        logger.warning("VirtualBox Android Simulator:%s is Not Started. vminfo:%s"%(player_idx, player_info if type(player_info) == bool else json.dumps(player_info)))
        return False
    logger.debug("VirtualBox Player:%s State:%s"%(player_idx, player_info["State"]))
    return player_info["State"].find("running") >=0

# True 启动并且成功连接ADB
# False 启动但是连接ADB不成功
# None 没有启动
def virtualbox_player_is_ready(player_idx):
    if virtualbox_player_is_started(player_idx):
        logger.warning("VirtualBox Android Simulator:%s is Started, Check Adb Connect"%(player_idx))
        adb_test_connect = adb_check_simulator_can_connect()
        if adb_test_connect:
            return True 
        return False
    return None

def virtualbox_wait_for_player_started(player_idx):
    is_running = virtualbox_player_is_ready(player_idx)
    if is_running:
        return True
    # None标识没有启动
    if is_running == None:
        logger.debug("VirtualBox Android Simulator:%s Not Start, Start It"%(player_idx))
        virtualbox_start_player(player_idx)
    else:
        logger.info("VirtualBox Player is_running:%s Wait For Android Simulator Start..."%(is_running))
    TRY_MAX = 20
    for wait_idx in range(TRY_MAX):
        time.sleep(15)
        is_running = virtualbox_player_is_ready(player_idx)
        if is_running:
            return True
        if wait_idx == 0:
            continue
        
        if wait_idx % 8 == 0 or wait_idx == TRY_MAX -2:
            logger.debug("VirtualBox Try to Reset Manager and Player:%s Room and Retry"%(player_idx))
            kill_process(VIRTUAL_BOX)
            time.sleep(3)
            start_process(VIRTUAL_BOX)
            # 停止player
            virtualbox_stop_player(player_idx)
            time.sleep(2)
            # 重置
            virtualbox_reset_android_room(player_idx)
            time.sleep(2)
            virtualbox_start_player(player_idx)
        elif wait_idx % 4 == 0:
            logger.debug("Check VirtualBox Android Fail,Try DisConnect And Restart Manager/Player and Check")
            disconnect_adb()
            # 重启Manager、重启，因为可能被干掉了
            virtualbox_start_manager_if_norunning()
            time.sleep(3)
            # 需要特殊处理一下

            if is_running == None:
                virtualbox_start_player(player_idx)
            else:
                virtualbox_restart_player(player_idx)

        logger.debug("VirtualBox Player is_running:%s Android Is Not Ready, Wait... "%(is_running))
    logger.warning("VirtualBox Android Simulator Finally Start Fail. ")
    return False


def virtualbox_get_all_players():
    global VIRTUAL_BOX_MANAGER
    global EXECUTOR_IP
    if not VIRTUAL_BOX_MANAGER or not EXECUTOR_IP:
        logger.error("VirtualBox Manager Program:%s Or Executor Ip:%s Not Set"%(VIRTUAL_BOX_MANAGER, EXECUTOR_IP))
        return None,"VirtualBox Manager Program Or Executor Ip Not Set"
    try:
        vms_ret = subprocess.run('"%s" list vms'%(VIRTUAL_BOX_MANAGER), shell=True, stdout=subprocess.PIPE, stderr=subprocess.PIPE, timeout=10)
    except Exception as e:
        logger.error("VirtualBox Manager List VMS Timeout, Must Be Stuck，Restart It")
        kill_process(VIRTUAL_BOX)
        time.sleep(3)
        start_process(VIRTUAL_BOX)
        logger.debug("VirtualBox Start Success")
    if vms_ret.returncode != 0:
        logger.error("VirtualBox Get Vms Players Fail. stdout:%s stderr:%s"%(decode_stdout(vms_ret.stdout), decode_stdout(vms_ret.stderr)))
        return False, "Internal Error: Android Simulator Get Info Fail"
    vms_text = decode_stdout(vms_ret.stdout)
    if not vms_text.strip():
        return True, {}
    logger.debug("VirtualBox All vms players:%s"%(vms_text))
    vm_items = vms_text.strip().split("\n")
    ips_players = {}
    for vm_item in vm_items:
        regx = r'"(\d+)"\s\{(\S+)\}'
        result = re.match(regx, vm_item.strip())
        if not result:
            logger.error("Parse Vm Player Fail. vm item:%s"%(vm_item))
            return False, "Internal Error: VirtualBox Get VMS Info Fail"
        port = result.group(1)
        uuid = result.group(2)
        ips_players[ EXECUTOR_IP + ":" + port ] = {"uuid": uuid, "index": port, "adb_port": port}

    logger.info("Get VirtualBox All VMS Player Info:%s"%(json.dumps(ips_players)))
    return True, ips_players

def virtualbox_get_player_info(adb_ips):
    ret, all_players = virtualbox_get_all_players()
    if not ret:
        logger.warning("Get VirtualBox All VMS Fail")
        return None
    if adb_ips not in all_players:
        logger.warning("Cannot Found VirtualBox player:%s in list:%s"%(adb_ips, json.dumps(all_players)))
        return None
    return all_players[ adb_ips ]

def virtualbox_get_player_idx(adb_ips):
    player_info = virtualbox_get_player_info(adb_ips)
    return player_info['index'] if player_info else None

def virtualbox_start_manager_if_norunning():
    global VIRTUAL_BOX
    if not check_process_run(VIRTUAL_BOX):
        logger.info("VirtualBox Manager Not Start, Start It. %s"%(VIRTUAL_BOX))
        start_process(VIRTUAL_BOX)
    else:
        logger.info("VirtualBox Manager Is Started. %s"%(VIRTUAL_BOX))

def clone_source_code(GIT_ROOT, git_url, target_branch, commit_id=None, default_local_branch="master"):
    if not (git_url.startswith("http://") or git_url.startswith("https://")) or not git_url.endswith(".git"):
        logger.error("clone source found not git url. %s"%(git_url))
        return "","clone source found not git url"
    project = os.path.basename(git_url).split(".git")[0]
    project_path = os.path.join(GIT_ROOT, project)
    repo = None
    if not os.path.exists(project_path):
        logger.debug("Project Dir Not Found, Create and Checkout code. code_dir:%s"%(project_path))
        repo = Repo.clone_from(git_url, project_path)
    else:
        logger.debug("Project Dir Exists, do pull & checkout branch. code_dir:%s"%(project_path))
        repo = Repo(project_path)

        logger.debug("delete git code dir for init repo. %s"%(project_path))
        ret = os.system("rm -rf %s/*"%(project_path))
        if ret != 0:
            logger.error("DEL Git Code Path Fail:%s"%(project_path))
            return "","clone source found not git url"

    #清理掉所有的分支
    repo.git.reset('--hard')
    repo.git.checkout(default_local_branch)
    repo.git.reset('--hard')

    # 获取所有的本地分支列表
    branches = repo.heads

    # 遍历每个分支并判断是否需要删除
    for branch in branches:
        if not branch.name == default_local_branch:
            # 如果不是当前分支且不是主分支则进行删除操作
            logger.debug('Deleting local branch:%s'%(branch.name))
            repo.git.branch("-D", branch.name)

    repo.git.pull()
    remote = repo.remotes['origin']
    remote.fetch()


    found_branch = False
    remote_branches = remote.refs
    for branch in remote_branches:
        # logger.debug("Git Remote Branch:%s"%(branch))
        if branch.name == target_branch:
            found_branch=True
            break
    if not found_branch:
        logger.error("Not Found Remote Branch:%s"%(target_branch))
        return "", "Not Found Remote Branch:%s"%(target_branch)

    local_branch = target_branch.split('/')[-1]
    if local_branch != default_local_branch:
        # 切换到新创建的本地分支
        logger.debug("Create Local Branch:%s, Bind Remote Branch:%s"%(local_branch, target_branch))
        repo.git.checkout("-b", local_branch ,target_branch)

    # 更新工作区文件
    repo.git.pull()
    if commit_id:
        repo.git.checkout(commit_id)
    BRANCH_COMMIT_ID = repo.head.commit.hexsha
    logger.info("Success Switch Remote Branch:%s commit: %s"%(target_branch, BRANCH_COMMIT_ID))

    return project_path, BRANCH_COMMIT_ID


# 下载源码，支持上传代码压缩包和git方式(git需要指定git_target_branch)
def download_source_code(GIT_ROOT, download_url, git_target_branch="", commit_id=None, default_local_branch="master", chunk_size=1024*20):
    if download_url.startswith("http://") or download_url.startswith("https://"):
        if download_url.endswith(".git"):
            code_path, unique_id = clone_source_code(GIT_ROOT, download_url, git_target_branch, commit_id=commit_id, default_local_branch=default_local_branch)
        else:
            code_path, unique_id = download_and_decompress(download_url, GIT_ROOT, chunk_size=chunk_size, xxl_job_id=JOB_LOG_ID)
    elif os.path.isdir(download_url):
        code_path = download_url
        unique_id = "NO_UNIQUE_ID"
    else:
        logger.error("download source path Invalid. download_url:%s"%(download_url))
        return "", "download source path Invalid"

        logger.debug("Source Code Is Local Path:%s"%(download_url))
    if not code_path:
        logger.error("download source path Fail. download_url:%s"%(download_url))
        return "", "download source path Fail."
    return code_path, unique_id

PYTHON_EXE = sys.executable
PYTHON_EXE_PATH = os.path.dirname(PYTHON_EXE)
if PYTHON_EXE_PATH.endswith("bin"):
    PYTHON_ROOT = os.path.dirname(PYTHON_EXE_PATH)
else:
    PYTHON_ROOT = PYTHON_EXE_PATH
def get_pip3_script_exe():
    global PYTHON_EXE_PATH
    global PYTHON_ROOT
    """Check if pip3 is on the path and return the executable name."""
    if shutil.which("pip3"):
        return "pip3"
    if os.path.exists(os.path.join(PYTHON_EXE_PATH, "pip3")):
        return os.path.join(PYTHON_EXE_PATH, "pip3")
    elif os.path.exists(os.path.join(PYTHON_ROOT, "pip3.exe")):
        return os.path.join(PYTHON_ROOT, "pip3.exe")
    elif os.path.exists(os.path.join(PYTHON_ROOT, "Scripts", "pip3.exe")):
        return os.path.join(PYTHON_ROOT, "Scripts", "pip3.exe")
    else:
        return None

PIP3_EXE = get_pip3_script_exe()
def install_package_with_pip(package_name):
    global PIP3_EXE
    if not PIP3_EXE:
        logger.warning("PIP3 Executable Not Found")
        return False
    ret = os.system(PIP3_EXE + " show "+package_name)
    if ret == 0:
        logger.debug("Env Has Installed %s, skip Install"%(package_name))
        return True

    logger.debug("Env Not Install %s, installing "%(package_name))
    try:
        subprocess.check_call([PIP3_EXE, "install", package_name])
        return True
    except subprocess.CalledProcessError as e:
        logger.error(f"Error occurred while installing {package_name}: {e}")
        return False

def png_to_jpg(png, jpg=None, quality=75, background=(255, 255, 255), optimize=True, skip_exif=True):
    if not os.path.exists(png) or not os.path.isfile(png) or not png.lower().endswith(".png"):
        logger.warning(f"png file:{png} is not exists or not endswith .png")
        return None
    jpg_file = jpg or png[0 : 0-len("png")] + "jpg"
    if os.path.exists(jpg_file):
        logger.warning(f"png file:{png} convert to jpg has exists file:{jpg_file}")
        return None
    from PIL import Image
    img = Image.open(png)
    # 创建白底
    background = Image.new("RGB", img.size, background if background else (255, 255, 255))
    # 用 alpha 作为 mask 合成
    if img.mode == "RGBA":
        background.paste(img, mask=img.split()[3])
    else:
        background.paste(img)
    background.save(jpg_file, "JPEG", quality=quality, optimize=optimize, exif=b"" if skip_exif else img.info.get("exif"))
    if not os.path.exists(jpg_file):
        logger.warning(f"png file:{png} converted to jpg:{jpg_file} not exists")
        return None
    logger.debug(f"png_to_jpg succ. png:{png}(size:{os.path.getsize(png)}) jpg:{jpg_file}(size:{os.path.getsize(jpg_file)})")
    return jpg_file

def png_to_webp(png, save_file=None, quality=80, method=6):
    if not os.path.exists(png) or not os.path.isfile(png) or not png.lower().endswith(".png"):
        logger.warning(f"png file:{png} is not exists or not endswith .png")
        return None

    webp_file = save_file or png[0 : 0-len("png")] + "webp"
    if os.path.exists(webp_file):
        logger.warning(f"png file:{png} convert to jpg has exists file:{webp_file}")
        return None

    from PIL import Image
    with Image.open(png) as img:
        if img.mode == "RGBA":
            bg = Image.new("RGB", img.size, (255, 255, 255))
            bg.paste(img, mask=img.getchannel("A"))
        else:
            bg = img.convert("RGB")

        bg.save(
            webp_file,
            format="WEBP",
            quality=quality,
            method=method,
        )
    if not os.path.exists(webp_file):
        logger.warning(f"png file:{png} converted to webp:{webp_file} not exists")
        return None
    logger.debug(f"png_to_webp succ. png:{png}(size:{os.path.getsize(png)}) webp:{webp_file}(size:{os.path.getsize(webp_file)})")
    return webp_file


# image转换成base64的 data:image格式
def encode_image_data_url(path: str) -> str:
    with open(path, "rb") as f:
        data = f.read()
        if path.lower().endswith(".webp"):
            return "data:image/webp;base64," + base64.b64encode(data).decode("utf-8")
        elif path.lower().endswith(".jpg") or path.lower().endswith(".jpeg"):
            return "data:image/jpeg;base64," + base64.b64encode(data).decode("utf-8")
        else:
            return "data:image/png;base64," + base64.b64encode(data).decode("utf-8")

def parse_datetime(date_str):
    """尝试多种格式解析日期字符串"""
    formats = [
        "%Y-%m-%d %H:%M:%S",
        "%Y/%m/%d %H:%M:%S",
        "%d-%m-%Y %H:%M:%S",
        "%Y%m%d%H%M%S",
        "%Y-%m-%d",
        "%d/%m/%Y",
        "%B %d, %Y",
    ]
    for fmt in formats:
        try:
            return datetime.strptime(date_str, fmt)
        except ValueError:
            continue
    
    return False

# 获取飞书链接内容类型
FEISHU_LINK_TYPE_DOC = "doc"
FEISHU_LINK_TYPE_DOCX = "docx"
FEISHU_LINK_TYPE_SHEET = "sheet"
FEISHU_LINK_TYPE_SPACE = "wiki"
FEISHU_LINK_TYPE_UNKNOW = "unknow"
FEISHU_LINK_TYPE_INVALID = "invalid"

def get_feishu_open_api_auth_code():
    get_token_api_url = 'https://whitelist.xcreditech.com/get_token_from_api'
    res = requests.get(get_token_api_url)
    if res.status_code != 200:
        logger.error("Accesss Get Feishu OpenAPI Token Fail. url:%s code:%d res:%s"%(get_token_api_url, res.status_code, res.text))
        return None
    res_json = json.loads(res.text)
    if res_json['code'] != 200:
        logger.error("Accesss Get Feishu OpenAPI Token Process Fail. url:%s code:%d res:%s"%(get_token_api_url, res.status_code, res.text))
        return None
    return "Bearer " + res_json['message']

def access_feishu_openapi(auth_code, url):
    headers = {'Authorization': auth_code}
    res = requests.get(url, headers=headers)
    if res.status_code != 200:
        logger.error("Access Feishu API:%s Fail. code:%d res:%s"%(url, res.status_code, res.text))
        return False
    res_json = json.loads(res.text)
    if res_json['code'] != 0:
        logger.error("Access Feishu API:%s Response Fail. code:%d res:%s"%(url, res.status_code, res.text))
        return False
    return res_json['data']

def get_feishu_url_info(auth_code, url):
    # 知识库wiki格式：https://mib.feishu.cn/wiki/xxxx
    # 个人多维表格格式：https://mib.feishu.cn/sheets/xxxx
    # 个人文档格式：https://mib.feishu.cn/docx/xxxx
    # 个人文档旧格式：https://mib.feishu.cn/doc/xxxx
    regx = r'^https://mib\.feishu\.cn/(\w+)/(\w+)'
    result = re.match(regx, url)
    if not result:
        return True, FEISHU_LINK_TYPE_INVALID, FEISHU_LINK_TYPE_INVALID
    if result.group(1) in [ FEISHU_LINK_TYPE_DOC, FEISHU_LINK_TYPE_DOCX, FEISHU_LINK_TYPE_SHEET ]:
        return True, result.group(1), result.group(2)
    # 知识库的需要再查一次知识库的节点类型
    if result.group(1) == FEISHU_LINK_TYPE_SPACE:
        feishu_space_node_url = "https://open.feishu.cn/open-apis/wiki/v2/spaces/get_node?token=%s"%(result.group(2))
        res = access_feishu_openapi(auth_code, feishu_space_node_url)
        if not res:
            logger.error("Accesss Feishu Get Space Node Brief:%s Fail."%(feishu_space_node_url))
            return False, FEISHU_LINK_TYPE_INVALID, FEISHU_LINK_TYPE_INVALID
        obj_type = res["node"]['obj_type']
        obj_token = res["node"]['obj_token']

        if obj_type in [ FEISHU_LINK_TYPE_DOC, FEISHU_LINK_TYPE_DOCX, FEISHU_LINK_TYPE_SHEET ]:
            return True, obj_type, obj_token
        return True, FEISHU_LINK_TYPE_UNKNOW, obj_token

    return True, FEISHU_LINK_TYPE_UNKNOW, result.group(2)

def get_feishu_sheet_config(auth_code, url):
    ret, link_type, link_token = get_feishu_url_info(auth_code, url)
    if not ret:
        return None
    if link_type != FEISHU_LINK_TYPE_SHEET:
        logger.error("Feishu Link:%s is Not Type:[%s:%s] of Sheet"%(url, link_type, link_token))
        return None
    feishu_sheet_config_url = "https://open.feishu.cn/open-apis/sheets/v3/spreadsheets/%s/sheets/query"%(link_token)
    res = access_feishu_openapi(auth_code, feishu_sheet_config_url)
    if not res:
        return None
    sheets = []
    for sheet_info in res['sheets']:
        sheets.append({
            "index": sheet_info['index'],
            "resource_type": sheet_info['resource_type'],
            "sheet_id": sheet_info['sheet_id'],
            "title": sheet_info['title'],
            "merges": sheet_info['merges'] if "merges" in sheet_info else []
            })
    return {
            "sheet_token": link_token,
            "sheets": sheets
            }

def batch_get_feishu_sheet_data(auth_code, sheet_token, sheet_id, top_left_grid, bottom_right_grid):
    ranges = "%s!%s:%s"%(sheet_id, top_left_grid, bottom_right_grid)
    batch_get_values_url = 'https://open.feishu.cn/open-apis/sheets/v2/spreadsheets/%s/values_batch_get?ranges=%s'%(sheet_token, ranges)
    res = access_feishu_openapi(auth_code, batch_get_values_url)
    if not res:
        logger.error("Batch Get Feishu Sheet Data Fail. %s"%(batch_get_values_url))
        return None
    if "valueRanges" not in res:
        return []
    # 查询语句支持多个的，这里需要拿一下第一个
    ranges_data = res['valueRanges'] 
    if len(ranges_data) != 1:
        return []
    return ranges_data[0]['values']

def get_feishu_sheet_data(auth_code, url, sheet_id, top_left_grid, bottom_right_grid):
    sheets_config = get_feishu_sheet_config(auth_code, url)
    if not sheets_config:
        logger.error("Feishu Link:%s Not Sheet or Parse Config Fail")
        return None
    sheet_config_brief = []
    for sheet_info in sheets_config['sheets']:
        sheet_config_brief.append({
                "index": sheet_info["index"],
                "resource_type": sheet_info['resource_type'],
                "sheet_id": sheet_info['sheet_id'],
                "title": sheet_info['title'],
            })
        if sheet_info['index'] == sheet_id:
            return batch_get_feishu_sheet_data(auth_code, sheets_config['sheet_token'], sheet_info['sheet_id'], top_left_grid, bottom_right_grid)
    logger.error("Not Found Sheet Idx in Sheet:%s sheet brief:%s"%(url, json.dumps(sheet_config_brief)))
    return None

def download_apk_additional_file(package_job_log_id, filename, save_path):
    download_url = DOWNLOAD_APK_ADDITIONAL + "?jobLogId=%s&filename=%s"%(package_job_log_id, filename)
    save_file = download_file(download_url, save_path)

    return decompress_file(save_file)

def upload_apk_additional_file(package_job_log_id, appid, filename, content=None):
    file_basename = os.path.basename(filename)
    query_params = {
        'jobLogId': package_job_log_id,
        'appid': appid,
        'needUploadFileName':file_basename
    }
    
    if content == None:
        if not os.path.isfile(filename):
            logger.error("upload apk additional file:{} Not Found or Filename Not Exists".format(filename))
            return False
        with open(filename, 'rb') as f:
            content = f.read()
    files = {
        "addition_file":(file_basename, content)
    }
    headers = {
        "XXL_JOB_LOG_ID": JOB_LOG_ID
    }
    res = requests.post(UPLOAD_APK_ADDITIONAL + "?" + urllib.parse.urlencode(query_params), files=files, headers=headers)
    if res.status_code != 200:
        logger.error("upload apk additional file:{} Fail. http_code:{} msg:{}".format(filename, res.status_code, res.text))
        return False
    try:
        retJson = json.loads(res.text)
        if retJson['code'] != 200:
            logger.error("upload apk additional file:{} Fail. process code:{} msg:{}".format(filename, retJson['code'], res.text))
            return False
        logger.info("upload apk additional file:%s Success. URL:%s res:%s"%(filename, UPLOAD_APK_ADDITIONAL, json.dumps(retJson)))
        return True
    except Exception as jsonE:
        logger.error("Upload Apk Additional File:%s Fail. URL:%s Response Not Json Format. res:%s"%(filename, UPLOAD_APK_ADDITIONAL, resp.text))
        return False

def jobgroup_file_append_upload_next_url(url):
    headers = {
        "XXL_JOB_LOG_ID": JOB_LOG_ID
    }
    res = requests.post(url, headers=headers)
    if res.status_code != 200:
        logger.error(
            "append jobgroup file of obs for upload url fail. url:{} http_code:{} msg:{}".format(url, res.status_code,
                                                                                            res.text))
        return False, res.text
    # logger.debug("append apk file get obs upload url succ. url:{} res={}".format(url, res.text))
    data = json.loads(res.text)
    if data["code"] != 200:
        logger.error("append jobgroup file of obs for upload url response fail. url:{} http_code:{} msg:{}".format(url,
                                                                                                              res.status_code,
                                                                                                              res.text))
        return False, res.text
    upload_obs_url = data["content"]["uploadUrl"]
    if not upload_obs_url.startswith("http://") and not upload_obs_url.startswith("https://"):
        logger.error(
            "append jobgroup file of obs upload url invalid. url:{} http_code:{} msg:{}".format(url, res.status_code,
                                                                                           res.text))
        return False, res.text
    return True, data['content']


# append模式上传jobgroup的文件，在jobgroup的app_name目录下
def upload_jobgroup_file_append_mode(jobgroup, filename, rewrite_filename=None, content=None, ttlDay=-1):
    file_basename = os.path.basename(filename)
    query_params = {
        'jobgroup': jobgroup,
        'forceFileName': file_basename if not rewrite_filename else rewrite_filename,
        'ttlDay': ttlDay,
        'position': 0
    }

    if content == None:
        if not os.path.isfile(filename):
            logger.error("upload job additional file:{} Not Found or Filename Not Exists".format(filename))
            return False, "upload job additional file:{} Not Found or Filename Not Exists".format(filename)
        with open(filename, 'rb') as f:
            content = f.read()

    url_for_obs_url = UPLOAD_JOB_FILE_APPEND_UPLOAD_URL + "?" + urllib.parse.urlencode(query_params)
    ret, obs_append_upload_info = jobgroup_file_append_upload_next_url(url_for_obs_url)
    if not ret:
        return False, obs_append_upload_info
    upload_obs_url = obs_append_upload_info["uploadUrl"]
    headers = obs_append_upload_info["headers"]
    objectKey = obs_append_upload_info["objectKey"]

    batch_num = 1024 * 1024 * 3

    start = 0
    file_len = len(content)
    while start < file_len:
        end = start + batch_num
        if end > file_len:
            end = file_len
        logger.debug("append upload jobgroup file to obs part, url:%s start:%d end:%s file_len:%d" % (upload_obs_url, start, end, file_len))
        res = requests.post(upload_obs_url, data=content[start:end], headers=headers)
        if res.status_code != 200:
            logger.error(
                "append upload jobgroup file to obs fail. url:{} http_code:{} msg:{}".format(upload_obs_url, res.status_code,
                                                                                        res.text))
            return False, res.text
        start = end
        # 获取下一个batch的url
        query_params["position"] = start
        ret, obs_append_upload_info = jobgroup_file_append_upload_next_url(
            UPLOAD_JOB_FILE_APPEND_UPLOAD_URL + "?" + urllib.parse.urlencode(query_params))
        if not ret:
            return False, obs_append_upload_info
        upload_obs_url = obs_append_upload_info["uploadUrl"]
        headers = obs_append_upload_info["headers"]
        objectKey = obs_append_upload_info["objectKey"]
    return True, objectKey

# 上传jobgroup的文件，在jobgroup的app_name目录下
def upload_jobgroup_file(jobgroup, filename, rewrite_filename=None, content=None, ttlDay=-1):
    file_basename = os.path.basename(filename)
    query_params = {
        'jobgroup': jobgroup,
        'forceFileName':file_basename if not rewrite_filename else rewrite_filename,
        'ttlDay':ttlDay
    }
    
    if content == None:
        if not os.path.isfile(filename):
            logger.error("upload job additional file:{} Not Found or Filename Not Exists".format(filename))
            return False, "upload job additional file:{} Not Found or Filename Not Exists".format(filename)
        with open(filename, 'rb') as f:
            content = f.read()
    files = {
        "addition_file":(file_basename, content)
    }
    headers = {
        "XXL_JOB_LOG_ID": JOB_LOG_ID
    }
    res = requests.post(UPLOAD_JOB_FILE + "?" + urllib.parse.urlencode(query_params), files=files, headers=headers)
    if res.status_code != 200:
        logger.error("upload job additional file:{} Fail. http_code:{} msg:{}".format(filename, res.status_code, res.text))
        return False, "upload job additional file:{} Fail. http_code:{} msg:{}".format(filename, res.status_code, res.text)
    try:
        retJson = json.loads(res.text)
        if retJson['code'] != 200:
            logger.error("upload job additional file:{} forceFileName:{} Fail. process code:{} msg:{}".format(filename, query_params.get('forceFileName', ""), retJson['code'], res.text))
            return False, "upload job additional file:{} forceFileName:{} Fail. process code:{} msg:{}".format(filename, query_params.get('forceFileName', ""), retJson['code'], res.text)
        logger.info("upload job additional file:%s forceFileName:%s Success. URL:%s res:%s"%(filename, query_params.get('forceFileName', ""), UPLOAD_JOB_FILE, json.dumps(retJson)))
        return True, retJson.get("content").get("objectKey","")
    except Exception as jsonE:
        logger.error(f"Upload job Additional File:{filename} Fail. URL:{UPLOAD_JOB_FILE} Response Not Json Format. exception:{e}")
        return False, "Upload job Additional File:%s Fail. URL:%s Response Not Json Format. "%(filename, UPLOAD_JOB_FILE)

# 上传单个job的文件，在jobgroup的app_name + / + job_log_id下
def upload_job_file(filename, rewrite_filename=None, content=None, ttlDay=-1):
    global JOB_GROUP
    global JOB_LOG_ID
    if not JOB_GROUP or not JOB_LOG_ID:
        logger.warning(f"JOB_GROUP:{JOB_GROUP} XXL_JOB_ID:{JOB_LOG_ID} Is Not Set In Parameter, Cannot Upload Job File")
        return False, f"JOB_GROUP:{JOB_GROUP} XXL_JOB_ID:{JOB_LOG_ID} Is Not Set In Parameter, Cannot Upload Job File"
    if not os.path.isfile(filename) and not content:
        logger.warning(f"upload job file filename{filename} not exists and content is Empty, Cannot Upload Job File")
        return False, f"upload job file filename{filename} not exists and content is Empty, Cannot Upload Job File"
    return upload_jobgroup_file(JOB_GROUP, filename, rewrite_filename=JOB_LOG_ID +"/"+ (rewrite_filename if rewrite_filename else os.path.basename(filename)), content=content, ttlDay=ttlDay)

# 上传单个job的文件，在jobgroup的app_name + / + job_log_id下
def upload_job_file_append_mode(filename, rewrite_filename=None, content=None, ttlDay=-1):
    global JOB_GROUP
    global JOB_LOG_ID
    if not JOB_GROUP or not JOB_LOG_ID:
        logger.warning(f"JOB_GROUP:{JOB_GROUP} XXL_JOB_ID:{JOB_LOG_ID} Is Not Set In Parameter, Cannot Upload Job File")
        return False, f"JOB_GROUP:{JOB_GROUP} XXL_JOB_ID:{JOB_LOG_ID} Is Not Set In Parameter, Cannot Upload Job File"
    if not os.path.isfile(filename) and not content:
        logger.warning(f"upload job file filename{filename} not exists and content is Empty, Cannot Upload Job File")
        return False, f"upload job file filename{filename} not exists and content is Empty, Cannot Upload Job File"
    return upload_jobgroup_file_append_mode(JOB_GROUP, filename, rewrite_filename=JOB_LOG_ID +"/"+ (rewrite_filename if rewrite_filename else os.path.basename(filename)), content=content, ttlDay=ttlDay)

# 获取package job的gitlab
def get_package_gitlab(package_job_log_id):
    return call_platform_api_for_content(PLATFORM_GET_APK_GITLAB_URL+"?jobLogId="+package_job_log_id)

# 获取job log执行的信息
def get_job_log_info(job_log_id):
    return call_platform_api_for_content(JOB_LOG_INFO_URL + "?id="+( str(job_log_id) if type(job_log_id) == int else job_log_id ) )

# 设置job log的runtime 参数,如果有 latest runtime参数则执行更新校验
def set_job_log_runtime_data(job_log_id, runtime_data, latest_runtime_data=None):
    return call_platform_api_for_content(JOB_LOG_SET_RUNTIME_DATA_URL + "?id="+( str(job_log_id) if type(job_log_id) == int else job_log_id ) + "&runtimeData=" + urllib.parse.quote(runtime_data) +
                                    "&latestRuntimeData=" + (urllib.parse.quote(latest_runtime_data) if latest_runtime_data else ''))

# 获取job list信息
def get_job_list_by_jobgroup(jobgroup):
    return call_platform_api_for_content(JOB_LIST_BY_GROUP_URL + "?jobGroup="+( str(jobgroup) if type(jobgroup) == int else jobgroup ) )

# 获取job log 信息
# log_status=1 成功
# log_status=2 失败
# log_status=3 进行中
JOB_LOG_STATUS_DONE = 1
JOB_LOG_STATUS_FAIL = 2
JOB_LOG_STATUS_DOING = 3
def get_job_log_list(job_id, log_status=0, start=0, length=10):
    return call_platform_api_for_content(JOB_LOG_LIST_BY_JOB_URL + "?jobId="+ ( str(job_id) if type(job_id) == int else job_id) +
                                                                    "&logStatus="+ (str(log_status) if type(log_status) == int else log_status) +
                                                                    "&start=" + str(start) +
                                                                    "&length=" + str(length) )
# 获取jobgroup的所有job log信息
def get_job_log_by_jobgroup(jobgroup, log_status=0, start=0, length=10):
    return call_platform_api_for_content(JOB_LOG_LIST_BY_GROUP_URL +"?jobGroup="+(str(jobgroup) if type(jobgroup) == int else jobgroup) +
                                                                    "&logStatus="+ (str(log_status) if type(log_status) == int else log_status) +
                                                                    "&start=" + str(start) +
                                                                    "&length=" + str(length) )

# 获取执行器列表
def get_job_group_list(agent_like='', title_like='', satellite_account_id=0):
    return call_platform_api_for_content(JOB_GROUP_LIST_URL + "?start=0&length=10000000&appname=%s&title=%s&satelliteAccountId=%s"%(
                                                            agent_like, title_like, str(satellite_account_id) if str(satellite_account_id) == int else satellite_account_id))

# 获取卫星组账号列表
def get_satellite_account_list(satellite_id=0):
    return call_platform_api_for_content(JOB_ACCOUNT_LIST_URL + "?start=0&length=10000000&satelliteId="+(satellite_id if type(satellite_id) != int else str(satellite_id)))

def get_apk_job_log_list(install_status=-1, public_status=-1, start=0, length=10, jobgroup=0):
    return call_platform_api_for_content(APK_JOBG_LOG_LIST + "?start=%d&length=%d&publicStatus=%d&installStatus=%d&jobGroup=%d"%(start, length, public_status, install_status, jobgroup))

# 从obs链接中解析出object_key
def parse_object_key_from_obs_url(url):
    if not url.startswith("obs://"):
        raise ValueError(f"invalid obs url: {url}")
    parsed = urlparse(url)
    raw_path = f"{parsed.netloc}{parsed.path}"
    return unquote(raw_path).lstrip("/")

# 通过中台网关从obs下载图片
def fetch_image_file(token=None, headers=None, url=None, timeout=30):
    if not token:
        raise ValueError("empty token")
    object_key = parse_object_key_from_obs_url(url)
    json_body = {
        "functionParameters": {
            "objectKey": object_key,
            "token": token
        }
    }
    resp = requests.post(
        url=GATEWAY_URL + "/common_read_obs/get_obs_data/cash_middle_hk",
        headers=headers or {},
        json=json_body,
        timeout=timeout,
    )
    resp.raise_for_status()
    content_type = resp.headers.get("Content-Type", "").lower()

    if content_type and "application/json" in content_type:
        raise ValueError(f"response Content-Type is not image or binary: {object_key} {resp.json()}")

    content = resp.content
    if not content:
        raise ValueError(f"response is empty: {object_key}")
    if content_type and "image/" not in content_type and "application/octet-stream" not in content_type:
        raise ValueError(f"response Content-Type is not image or binary: {object_key} {content_type}")

    file_obj = BytesIO(content)
    file_obj.name = object_key.split("/")[-1]
    return file_obj

# 通过中台网关从obs批量下载图片
def fetch_image_files(urls, token, timeout=30):
    files = []
    for url in urls:
        file_obj = fetch_image_file(
            token=token,
            headers={
                "Content-Type": "application/json"
            },
            url=url,
            timeout=timeout
        )
        files.append(file_obj)
    return files

# 通过中台网关从obs获取临时图片url
def get_obs_image_url(token=None, headers=None, url=None, expire_seconds=30, timeout=30):
    if not token:
        raise ValueError("empty token")
    object_key = parse_object_key_from_obs_url(url)
    json_body = {
        "functionName": "getObsUrl",
        "functionParameters": {
            "objectKey": object_key,
            "token": token,
            "expireSeconds": expire_seconds
        }
    }
    resp = requests.post(
        url=GATEWAY_URL + "/common_read_obs/get_obs_url/cash_middle_hk",
        headers=headers or {},
        json=json_body,
        timeout=timeout,
    )
    resp.raise_for_status()
    data = resp.json()
    if data["code"]!=200:
        raise Exception(f"get obs image url error. [msg={data['msg']}")
    return data["data"]["url"]

# 通过中台网关批量从obs获取临时图片url
def get_obs_image_urls(token, urls, expire_seconds=30, timeout=30):
    obs_image_urls = []
    for url in urls:
        image_url = get_obs_image_url(
            token=token,
            headers={
                "Content-Type": "application/json"
            },
            url=url,
            expire_seconds=expire_seconds,
            timeout=timeout
        )
        obs_image_urls.append(image_url)
    return obs_image_urls
