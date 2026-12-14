import os,sys
import requests
import json
import logging
import re
import subprocess
DESIRED_PYTHON = "/usr/local/bin/python3.12"

if sys.executable != DESIRED_PYTHON:
    # 用目标版本的 Python 重新运行当前脚本，并传递原来的所有参数
    os.execv(DESIRED_PYTHON, [DESIRED_PYTHON] + sys.argv)
    # os.execv 会替换当前进程，下面的代码不会被执行
    sys.exit(1)  # 保险措施，通常执行不到这里

logger = logging.getLogger(__name__)
logger.setLevel(logging.DEBUG)
ch = logging.StreamHandler()
ch.setLevel(logging.DEBUG)
ch.setFormatter(logging.Formatter('%(asctime)s - %(filename)s:%(lineno)d - %(levelname)s - %(message)s'))
logger.addHandler(ch)

def download_and_add_sys_path(pylib_url, save_path, cur_job_log_id, base_lib_env_param=None):
    if not cur_job_log_id:
        raise Exception("Download PyLib Lib Not found Cur JOB_LOG_ID")
    if not pylib_url.endswith(".py"):
        raise Exception("Download PyLib Lib Not End With .py. %s"%(pylib_url))

    basename = os.path.basename(pylib_url)
    # 下载基础库，import
    HEADERS = {
        "XXL_JOB_LOG_ID" : cur_job_log_id
    }
    resp = requests.get(pylib_url, headers=HEADERS, stream=False, timeout=600)
    if resp.status_code != 200:
        logger.error("Download Remote PyLib Fail. URL:%s code:%d res:%s"%(BASE_LIB_URL, resp.status_code, resp.text))
        exit(-1)
    with open (os.path.join(save_path, basename), 'wb') as f:
        f.write(resp.text.encode())
    logger.debug("download Remote PyLib Success. save:%s cwd:%s"%(os.path.dirname(__file__), os.getcwd()))
    if save_path not in sys.path:
        sys.path.append(save_path)
    if base_lib_env_param and os.path.basename(pylib_url)[0:-3] == "base_lib":
        os.environ["ENV_PARAM"] = base_lib_env_param

BASE_LIB_URL = "https://app.xcreditech.com/build_tool/tool/base_lib.py"
WEBHOOK_TEMPLATE_URL = "https://app.xcreditech.com/build_tool/tool/webhook_template_lib.py"
SMALI_LIB_URL = "https://app.xcreditech.com/build_tool/tool/smali_lib.py"
# 参数
SAVE_PATH=os.path.join(os.path.dirname(__file__), "check_public_apk/")
APKTOOL_PATH=os.path.join(os.path.dirname(__file__), "apktool/")
JOB_LOG_ID=""
PUBLIC_JOB_LOG_ID=""
APP_HOSTS=""
APP_COUNTRY=""

JOB_APPID=""
BUILD_APK_VERSION=""
VERSION_CODE=""
TARGET_SDK=""
APK_CHANNEL=""


ENV_PARAM = os.environ.get("PUBLIC_CHECK_PARAM") if len(sys.argv) != 2 else sys.argv[1]
# 让BaseLib也初始化的环境变量
if ENV_PARAM and len(ENV_PARAM.strip()) > 0:
    ENV_PARAM = ENV_PARAM.strip()
    ENV_PARAM = re.sub(r'( |\n)+', ' ', ENV_PARAM)
    params = ENV_PARAM.split(" ")
    for param in params:
        if param.startswith("#"):
            logger.debug("Skip Desc:%s"%(param))
            continue
        pair = param.split("=")
        if len(pair) != 2:
            logger.error("Check Public APP Param Format Error. must --xxx=yyy. params:%s ENV_PARAM:%s"%(param, ENV_PARAM))
            exit(-1)
        if len(pair[1].strip()) == 0:
            logger.info("build apk job BUILD_APK_PARAM param value is Empty:%s"%(pair[0]))
            continue
        pair[1] = pair[1].strip()
        if pair[0] == "--publicJobLogId":
            PUBLIC_JOB_LOG_ID = pair[1]
        elif pair[0] == "--job_log_id":
            JOB_LOG_ID = pair[1]
        elif pair[0] == "--appid":
            JOB_APPID = pair[1]
        elif pair[0] == "--version":
            BUILD_APK_VERSION = pair[1]
        elif pair[0] == "--appHosts":
            APP_HOSTS = pair[1]
        elif pair[0] == "--country":
            APP_COUNTRY = pair[1]
        elif pair[0] == "--apk_channel":
            APK_CHANNEL = pair[1]

# 下载基础库，import
download_and_add_sys_path(BASE_LIB_URL, os.path.dirname(__file__), JOB_LOG_ID, base_lib_env_param=ENV_PARAM)
import base_lib
base_lib.init_env_param()

base_lib.download_and_import_pylib(WEBHOOK_TEMPLATE_URL, os.path.dirname(__file__))
import webhook_template_lib

base_lib.download_and_import_pylib(SMALI_LIB_URL, os.path.dirname(__file__))
import smali_lib

def exit_with_msg(code, msg):
    if code != base_lib.JOB_STATUS_SUCCESS and PUBLIC_JOB_LOG_ID and JOB_LOG_ID:
        try:
            fail_callback_url = base_lib.BUILD_APK_CONFIG_HOST + "/xxl-job-admin/apk/publicApkCheckFail"
            resp = requests.post(fail_callback_url, data={"publicJobLogId": PUBLIC_JOB_LOG_ID}, headers=base_lib.ACCESS_PLATFORM_API_HEADERS)
            logger.info("Callback Public APK Fail. URL:%s status:%s res:%s"%(fail_callback_url, resp.status_code, resp.text))
        except Exception:
            logger.error("Callback Public APK Fail Exception.", exc_info=True)
    data = webhook_template_lib.public_apk_template(code, JOB_APPID, BUILD_APK_VERSION, VERSION_CODE, msg)
    base_lib.notice_webhook(data)
    if base_lib.USER_NAME:
        base_lib.notice_feishu_machine(code, base_lib.USER_NAME, "检查发布APP是否合规通知", 
                                    "**appid：**"+ JOB_APPID + "<br>**appVersion：**" + BUILD_APK_VERSION + 
                                    "<br>**发布状态：**" + ('<font color="green">成功</font>' if code == 0 else '<font color="red">失败</font>') + 
                                    "<br>**详情：**" + msg,
                                    "待发布APP链接："+base_lib.BUILD_APK_CONFIG_HOST + "/xxl-job-admin/joblog/logDetailPage?id="+JOB_LOG_ID,
                                    base_lib.BUILD_APK_CONFIG_HOST + "/xxl-job-admin/joblog/logDetailPage?id="+PUBLIC_JOB_LOG_ID,
                                    )
    exit(code)

if not PUBLIC_JOB_LOG_ID or not JOB_LOG_ID:
    logger.error("Check Public APP Not Found Public Job Log Id")
    exit_with_msg(base_lib.JOB_STATUS_FAIL, "<font color='red'>Check Public APP Not Found Public Job Log Id</font>")


if os.path.exists(SAVE_PATH):
    ret = os.system("rm -rf %s/*"%(SAVE_PATH))
    if ret:
        logger.error("Init Check Public APK Fail. Clean Download Path Fail. path:%s"%(SAVE_PATH))
        exit_with_msg(base_lib.JOB_STATUS_FAIL, "<font color='red'>Init Check Public APK Fail. Clean Download Path Fail. </font>")
    logger.info("Clean Path Data Success. path:%s"%(SAVE_PATH))

PROCESS_INFO = ""

# 启动检查
# 1.下载APK
# 下载远程包
ret = base_lib.download_and_decompress(base_lib.BUILD_APK_CONFIG_HOST+"/xxl-job-admin/apk/internalDownloadApk?jobLogId=%s"%(PUBLIC_JOB_LOG_ID), SAVE_PATH)
if ret:
    logger.error("Check Public APK Download APK Build JOB File Fail.")
    exit_with_msg(base_lib.JOB_STATUS_FAIL, "<font color='red'>Check Public APK Download APK Build JOB File Fail.</font>")

# 2.查找APK
APK_FILE = base_lib.find_filename(SAVE_PATH, r".*\.apk")
if not APK_FILE:
    logger.error("Check Public APK Download Build JOB File Not Found Apk. path:%s"%(SAVE_PATH))
    exit_with_msg(base_lib.JOB_STATUS_FAIL,"<font color='red'>Check Public APK Download Build JOB File Not Found Apk. </font>")
logger.info("Found Apk File:%s"%(APK_FILE))
PROCESS_INFO += "*Download Check APK File Success<br>"

# 检查工具读取
ANDROID_AAPT_TOOL,ANDROID_AAPT2_TOOL = base_lib.find_aapt()
if not ANDROID_AAPT_TOOL or not ANDROID_AAPT2_TOOL:
    logger.error("Check PackageName Get AAPT Tool Fail. ANDROID_ADK_DIR:%s ANDROID_AAPT_TOOL:%s ANDROID_AAPT2_TOOL:%s"%(ANDROID_ADK_DIR, ANDROID_AAPT_TOOL, ANDROID_AAPT2_TOOL))
    exit_with_msg(base_lib.JOB_STATUS_FAIL, PROCESS_INFO + "<font color='red'>Check PackageName Get AAPT Tool Fail. ANDROID_ADK_DIR:%s ANDROID_AAPT_TOOL:%s ANDROID_AAPT2_TOOL:%s</font>"%(ANDROID_ADK_DIR, ANDROID_AAPT_TOOL, ANDROID_AAPT2_TOOL))
logger.info("APK Check AAPT Tool. ANDROID_AAPT_TOOL:%s ANDROID_AAPT2_TOOL:%s"%(ANDROID_AAPT_TOOL, ANDROID_AAPT2_TOOL))

# 3.执行检查，需要比已发布的APK版本号大
# 获取版本versionName、versionCode、targetSdkVersion
badging_result = None
try:
    badging_result = subprocess.run([ANDROID_AAPT2_TOOL, "dump", "badging", APK_FILE], stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True)
except Exception as badgingE:
    logger.error("Check APK Run AAPT Badging Fail.", exc_info=True)
    exit_with_msg(base_lib.JOB_STATUS_FAIL, PROCESS_INFO + "<font color='red'>Check APK Run AAPT Badging Fail(%s).</font>"%(str(badgingE)))
if not badging_result or badging_result.returncode != 0:
    logger.error("Check APK Run AAPT Badging Fail. code:%s stderr:%s"%(badging_result.returncode, badging_result.stderr))
    exit_with_msg(base_lib.JOB_STATUS_FAIL, PROCESS_INFO + "<font color='red'>Check APK Run AAPT Badging Fail.</font>")
res_str = badging_result.stdout

# 3.1 获取包名、VersionCode、VersionName
search_result = re.search(r'package: name=\'([\w.]+)\'', res_str)
if not search_result:
    logger.error("Check APK Get PackageName Fail. info:%s"%(res_str))
    exit_with_msg(base_lib.JOB_STATUS_FAIL, PROCESS_INFO + "<font color='red'>Check Package Get PackageName Fail.</font>")
PACKAGE_NAME = search_result.group(1)

search_result = re.search(r'versionCode=\'(\d+)\'', res_str)
if not search_result:
    logger.error("Check APK Get VersionCode Fail. info:%s"%(res_str))
    exit_with_msg(base_lib.JOB_STATUS_FAIL, PROCESS_INFO + "<font color='red'>Check Package Get VersionCode Fail.</font>")
VERSION_CODE = search_result.group(1)

search_result = re.search(r'versionName=\'([\w\.]+)\'', res_str)
if not search_result:
    logger.error("Check APK Get VersionName Fail. info:%s"%(res_str))
    exit_with_msg(base_lib.JOB_STATUS_FAIL, PROCESS_INFO + "<font color='red'>Check Package Get VersionName Fail.</font>")
VERSION_NAME = search_result.group(1)
logger.info("Get APK PackageName:%s Version Code:%s VersionName:%s"%(PACKAGE_NAME, VERSION_CODE, VERSION_NAME))

search_result = re.search(r"targetSdkVersion:'(\d+)'", res_str)
if search_result:
    TARGET_SDK = search_result.group(1)
    logger.info("Get APK TargetSdkVersion:%s"%(TARGET_SDK))
else:
    logger.warning("Check APK Get TargetSdkVersion Fail. info:%s"%(res_str))

# 3.2 对比检查
if BUILD_APK_VERSION != VERSION_NAME:
    logger.error("Check APK Get VersionName APP_VERSION Not Equal. verison:%s VERSION_NAME:%s"%(BUILD_APK_VERSION, VERSION_NAME))
    exit_with_msg(base_lib.JOB_STATUS_FAIL, PROCESS_INFO + "<font color='red'>Check Package VersionName APP_VERSION Not Equals.</font>")
PROCESS_INFO += "*Check PackageName、Version、VersionCode Success<br>"

# 3.3.下载apktool
apktool = base_lib.check_or_download_apktool(APKTOOL_PATH)
if not apktool:
    logger.error("check or download apktool fail")
    exit_with_msg(base_lib.JOB_STATUS_FAIL, PROCESS_INFO + "<font color='red'>*Check Or Download Apktool Fail.</font>")

# 3.4 分析APK源码
apk_extract_path = base_lib.extract_apk(APK_FILE)
if not apk_extract_path:
    logger.error("Check APK Extract APK Fail. apk_file:%s"%(APK_FILE))
    exit_with_msg(base_lib.JOB_STATUS_FAIL, PROCESS_INFO + "<font color='red'>*Extract APK Fail.</font>")
PROCESS_INFO += "*Extract APK Success.<br>"

SMALIS,whitelist_smalis,extract_path = smali_lib.load_smalis_from_extract_path(apk_extract_path)

# 读取mapping文件，找到native_class
mapping_file = os.path.join(os.path.dirname(APK_FILE), "mapping.txt")
if not os.path.exists(mapping_file):
    logger.error("Not Found Mapping File in %s"%(SAVE_PATH))
    exit_with_msg(base_lib.JOB_STATUS_FAIL, PROCESS_INFO + "<font color='red'>*Not Found Mapping File, Contact Admin.</font>")

package_mapping, method_mapping, field_mapping = smali_lib.parse_package_mapping(mapping_file)

# 应用mapping文件到smali上
mapping_whitelist_smalis = smali_lib.action_mapping(SMALIS, package_mapping, method_mapping, field_mapping)

for white_smali in whitelist_smalis:
    white_smali.action_package_mapping(package_mapping)
    white_smali.action_method_mapping(method_mapping)
if mapping_whitelist_smalis:
    whitelist_smalis.extend(mapping_whitelist_smalis)

# 执行检查是否有LOG文件
keyword_info = smali_lib.found_once_keywords_in_smalis(SMALIS, smali_lib.LOG_RESOURCE_KEYWORDS)
logger.debug("LOG Code keyword:%s match Size:%d"%(json.dumps(smali_lib.LOG_RESOURCE_KEYWORDS, default=smali_lib.SmaliMethod.toDict), len(keyword_info.keys())))

keyword_methods = []
if keyword_info:
    keyword_brief = ''
    for smali_file, class_info in keyword_info.items():
        keyword = class_info['keywords']
        for method_info in class_info['keyword_brief']:
            keyword_brief += ( smali_file + "->" + class_info['class'] +"(" + class_info['native_class'] + ");" )
            logger.warning("log keyword:%s in file:%s class:%s native_class:%s method:%s native_method:%s content:%s"%(
                    keyword, smali_file, class_info['class'], class_info['native_class'], method_info['method'], method_info['native_method'], method_info['smali_method'].content))

    exit_with_msg(base_lib.JOB_STATUS_FAIL, PROCESS_INFO + "<font color='red'>*Smali Cannot Use Log,Found In File:%s.</font>"%(keyword_brief))

logger.debug("Found Log Keyword Brief:%s Empty Or In Submit Info Method"%(json.dumps(keyword_methods)))
PROCESS_INFO += "*Check No Log in APK.<br>"


# PROCESS_INFO += "*Check Domain Name、DNS Provider、IP Success<br>"

# 3.4 更新版本信息
UPDATE_APP_FEATURE_URL = base_lib.BUILD_APK_CONFIG_HOST+"/xxl-job-admin/appfeatures/publicApkCheck"
data = {
    "appid": JOB_APPID,
    "appVersion": BUILD_APK_VERSION,
    "appVersionCode": VERSION_CODE,
    "packageName": PACKAGE_NAME,
    "appHosts": APP_HOSTS,
    "country": APP_COUNTRY,
    "apkChannel": APK_CHANNEL
}
resp = requests.post(UPDATE_APP_FEATURE_URL, data=data, headers=base_lib.ACCESS_PLATFORM_API_HEADERS)
err_msg = ''
if resp.status_code != 200:
    try:
        res = json.loads(resp.text)
        err_msg = res['msg']
    except Exception as rmE:
        err_msg = "not json"
    logger.error("Public APP Update App Features Fail. URL:%s data:%s"%(UPDATE_APP_FEATURE_URL, json.dumps(data)))
    exit_with_msg(base_lib.JOB_STATUS_FAIL, PROCESS_INFO + "<font color='red'>*Public APP Update App Features Fail(msg:%s.</font>"%(err_msg))
try:
    res = json.loads(resp.text)
    err_msg = res['msg']
    if res["code"] != 200:
        logger.error("Public APP Update App Features Response Process Fail. %s"%(resp.text))
        exit_with_msg(base_lib.JOB_STATUS_FAIL, PROCESS_INFO + "<font color='red'>*Public APP Update App Features Response Fail(msg:%s)</font>"%(err_msg))
except Exception as rmE:
    logger.error("Public APP Update App Features Response Not Json. res:%s e:%s"%(resp.text, str(rmE)))
    exit_with_msg(base_lib.JOB_STATUS_FAIL, PROCESS_INFO + "<font color='red'>*Public APP Update App Features Response Fail(not json)</font>")
PROCESS_INFO += "*Record Newest Version Success<br>"


# 进行Google Play合规检查
GOOGLE_PLAY_CHECK_WHITELIST = ()
play_store_info = base_lib.get_optional_param("--play_store_info")
if play_store_info:
    if not TARGET_SDK:
        exit_with_msg(base_lib.JOB_STATUS_FAIL,
                      PROCESS_INFO + "<font color='red'>Check Package targetSdkVersion Fail.</font>")

    try:
        if JOB_APPID in GOOGLE_PLAY_CHECK_WHITELIST:
            logger.warning("Google Play Compliance Check Skip")
            PROCESS_INFO += "*Google Play Compliance Check Skip!<br>"
        else:
            import check_google_play
            google_play_checked = check_google_play.run_google_play_compliance_check(
                play_store_info,
                base_lib.get_optional_param("--gitlab"),
                base_lib.get_optional_param("--commit_id"),
                branch=base_lib.get_optional_param("--branch"),
                package_name=base_lib.get_optional_param("--pkgname") or PACKAGE_NAME,
                target_sdk=TARGET_SDK,
                job_log_id=JOB_LOG_ID,
                env_param=ENV_PARAM,
                base_lib_module=base_lib,
            )
            if google_play_checked:
                PROCESS_INFO += "*Google Play Compliance Check Success<br>"
    except Exception as googlePlayCheckE:
        logger.error("Google Play Compliance Check Fail.", exc_info=True)
        exit_with_msg(base_lib.JOB_STATUS_FAIL, PROCESS_INFO + "<font color='red'>*Google Play Compliance Check Fail(%s).</font>"%(str(googlePlayCheckE)))



# 4.检查全部合规，修改状态
CHECK_SUCC_CALLBACK_URL = base_lib.BUILD_APK_CONFIG_HOST+"/xxl-job-admin/apk/publicApkCheckSuccess"
data = {
    'publicJobLogId': PUBLIC_JOB_LOG_ID
}
resp = requests.post(CHECK_SUCC_CALLBACK_URL, data=data, headers=base_lib.ACCESS_PLATFORM_API_HEADERS)
if resp.status_code != 200:
    err_msg = ''
    try:
        res = json.loads(resp.text)
        err_msg = res['msg']
    except Exception as e:
        err_msg = "not json"
    logger.error("Callback Public APK Success Fail. URL:%s"%(CHECK_SUCC_CALLBACK_URL))
    exit_with_msg(base_lib.JOB_STATUS_FAIL, PROCESS_INFO + "<font color='red'>Check Public APK Callback Public APK Success Fail(msg:%s).</font>"%(err_msg))
logger.info("Callback Public APK Success. URL:%s res:%s"%(CHECK_SUCC_CALLBACK_URL, resp.text))

try:
    res = json.loads(resp.text)
    if res["code"] != 200:
        logger.error("Callback Public APP Response Process Fail. %s"%(resp.text))
        exit_with_msg(base_lib.JOB_STATUS_FAIL, PROCESS_INFO + "<font color='red'>*Callback Public Response Fail(" + (res["msg"] if "msg" in res else "__NOTHING__") + ")</font>")
except Exception as rmE:
    logger.error("Callback Public APK Response Not Json. %s"%(str(rmE)))
    exit_with_msg(base_lib.JOB_STATUS_FAIL,PROCESS_INFO +  "<font color='red'>*Callback Public APK Response Fail.</font>")

exit_with_msg(base_lib.JOB_STATUS_SUCCESS, PROCESS_INFO+"Finally:Public APP Success!")
