# -*- coding: UTF-8 -*-

import os
import platform
import shutil
import subprocess
import sys
import json
import logging
import re
import shlex
import importlib
import tarfile
import tempfile
import zipfile
from pathlib import Path
from typing import Any, Optional
from urllib.parse import urlsplit, urlunsplit, parse_qsl, urlencode, unquote_plus
import requests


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



# ==================== 配置区域 ====================
SDK_PACKAGES = (
    "platform-tools",
    "platforms;android-36",
    "build-tools;36.0.0",
)

ANDROID_SDK_ROOT_UNIX = Path(os.path.expanduser("/data/app/android_sdk"))
ANDROID_SDK_ROOT_WINDOWS = Path(os.environ.get("LOCALAPPDATA", Path.home() / "AppData" / "Local")) / "Android" / "Sdk"

CONFIG_HOST = "https://app.xcreditech.com"
ANDROID_COMMAND_LINE_TOOLS_LINUX_ZIP_URL = CONFIG_HOST + "/build_tool/tool/commandlinetools-linux-latest.zip"
ANDROID_COMMAND_LINE_TOOLS_WIN_ZIP_URL = CONFIG_HOST + "/build_tool/tool/commandlinetools-windows-latest.zip"
ANDROID_COMMAND_LINE_TOOLS_MAC_ARM_ZIP_URL = CONFIG_HOST + "/build_tool/tool/commandlinetools-mac_arm64-latest.zip"
ANDROID_COMMAND_LINE_TOOLS_MAC_X86_64_ZIP_URL = CONFIG_HOST + "/build_tool/tool/commandlinetools-mac_x86_64-latest.zip"
OPENJDK_LINUX_X86_64_URL = CONFIG_HOST + "/build_tool/tool/openjdk-17.0.1_linux-x64_bin.tar.gz"
OPENJDK_MAC_ARM_URL = CONFIG_HOST + "/build_tool/tool/openjdk-17.0.1_macos-aarch64_bin.tar.gz"
OPENJDK_MAC_X86_64_URL = CONFIG_HOST + "/build_tool/tool/openjdk-17.0.1_macos-x64_bin.tar.gz"
OPENJDK_WINDOWS_X86_64_URL = CONFIG_HOST + "/build_tool/tool/openjdk-17.0.1_windows-x64_bin.zip"
FLUTTER_LINUX_X86_64_URL = os.environ.get(
    "FLUTTER_LINUX_X86_64_URL",
    CONFIG_HOST + "/build_tool/tool/flutter-linux-x64-latest.tar.xz",
)
FLUTTER_MAC_ARM_URL = os.environ.get(
    "FLUTTER_MAC_ARM_URL",
    CONFIG_HOST + "/build_tool/tool/flutter-macos-arm64-latest.zip",
)
FLUTTER_MAC_X86_64_URL = os.environ.get(
    "FLUTTER_MAC_X86_64_URL",
    CONFIG_HOST + "/build_tool/tool/flutter-macos-x64-latest.zip",
)
FLUTTER_WINDOWS_X86_64_URL = os.environ.get(
    "FLUTTER_WINDOWS_X86_64_URL",
    CONFIG_HOST + "/build_tool/tool/flutter-windows-x64-latest.zip",
)
OPENJDK_DIR_UNIX = Path("/data/app")
OPENJDK_DIR_WINDOWS = Path(os.environ.get("LOCALAPPDATA", Path.home() / "AppData" / "Local")) / "openjdk"
FLUTTER_DIR_UNIX = Path("/data/app")
FLUTTER_DIR_WINDOWS = Path(os.environ.get("LOCALAPPDATA", Path.home() / "AppData" / "Local")) / "flutter"
ANDROID_SDK_ROOT = ANDROID_SDK_ROOT_WINDOWS if platform.system().lower() == "windows" else ANDROID_SDK_ROOT_UNIX
OPENJDK_DIR = OPENJDK_DIR_WINDOWS if platform.system().lower() == "windows" else OPENJDK_DIR_UNIX
OPENJDK_INSTALL_DIR = OPENJDK_DIR / "openjdk-17.0.1"
FLUTTER_DIR = FLUTTER_DIR_WINDOWS if platform.system().lower() == "windows" else FLUTTER_DIR_UNIX
FLUTTER_INSTALL_DIR = FLUTTER_DIR / "flutter-sdk"
if platform.system().lower() == "windows":
    OPENJDK_SYMLINK = OPENJDK_INSTALL_DIR
    FLUTTER_SYMLINK = FLUTTER_INSTALL_DIR
else:
    OPENJDK_SYMLINK = OPENJDK_DIR / "jdk-17"
    FLUTTER_SYMLINK = FLUTTER_DIR / "flutter-3"


# =================================================


def get_system_info():
    system = platform.system().lower()
    machine = platform.machine().lower()

    if system == "linux":
        if machine in ("x86_64", "amd64"):
            return "linux", "linux_x86_64"
        else:
            raise RuntimeError(f"不支持的 Linux 架构: {machine}")
    elif system == "darwin":
        if machine in ("arm64", "aarch64"):
            return "macos", "darwin_arm64"
        else:
            return "macos", "darwin_x86_64"
    elif system == "windows":
        return "windows", "windows_x86_64"
    else:
        raise RuntimeError(f"不支持的操作系统: {system}")


def configure_install_paths(os_name):
    """根据系统配置 SDK/JDK/Flutter 安装路径"""
    global ANDROID_SDK_ROOT, OPENJDK_DIR, OPENJDK_INSTALL_DIR, OPENJDK_SYMLINK
    global FLUTTER_DIR, FLUTTER_INSTALL_DIR, FLUTTER_SYMLINK

    if os_name == "windows":
        ANDROID_SDK_ROOT = ANDROID_SDK_ROOT_WINDOWS
        OPENJDK_DIR = OPENJDK_DIR_WINDOWS
        FLUTTER_DIR = FLUTTER_DIR_WINDOWS
    else:
        ANDROID_SDK_ROOT = ANDROID_SDK_ROOT_UNIX
        OPENJDK_DIR = OPENJDK_DIR_UNIX
        FLUTTER_DIR = FLUTTER_DIR_UNIX

    OPENJDK_INSTALL_DIR = OPENJDK_DIR / "openjdk-17.0.1"
    FLUTTER_INSTALL_DIR = FLUTTER_DIR / "flutter-sdk"
    if os_name == "windows":
        OPENJDK_SYMLINK = OPENJDK_INSTALL_DIR
        FLUTTER_SYMLINK = FLUTTER_INSTALL_DIR
    else:
        OPENJDK_SYMLINK = OPENJDK_DIR / "jdk-17"
        FLUTTER_SYMLINK = FLUTTER_DIR / "flutter-3"

    logger.info(f"Android SDK 安装目录: {ANDROID_SDK_ROOT}")
    logger.info(f"OpenJDK 安装目录: {OPENJDK_INSTALL_DIR}")
    logger.info(f"Flutter SDK 解压安装目录: {FLUTTER_INSTALL_DIR}")
    if os_name == "windows":
        logger.info("Windows 平台不创建 OpenJDK/Flutter SDK 软链接")
    else:
        logger.info(f"OpenJDK 软链接目录: {OPENJDK_SYMLINK}")
        logger.info(f"Flutter SDK 软链接目录: {FLUTTER_SYMLINK}")


def download_file(url, dest_path):
    logger.info(f"正在下载: {url}")
    response = requests.get(url, stream=True, verify=False)
    response.raise_for_status()
    total_size = int(response.headers.get('content-length', 0))
    downloaded = 0
    with open(dest_path, 'wb') as f:
        for chunk in response.iter_content(chunk_size=8192):
            if chunk:
                f.write(chunk)
                downloaded += len(chunk)
                if total_size:
                    percent = min(100, downloaded * 100 / total_size)
                    sys.stdout.write(f"\r  进度: {percent:.1f}% ({downloaded // 1024} KB / {total_size // 1024} KB)")
                    sys.stdout.flush()
    logger.info("\n  下载完成!")


def _get_openjdk_archive_info(os_name, platform_tag):
    """根据系统获取 OpenJDK 下载地址和压缩包类型"""
    if os_name == "linux" and platform_tag == "linux_x86_64":
        return OPENJDK_LINUX_X86_64_URL, ".tar.gz"
    if os_name == "macos" and platform_tag == "darwin_arm64":
        return OPENJDK_MAC_ARM_URL, ".tar.gz"
    if os_name == "macos" and platform_tag == "darwin_x86_64":
        return OPENJDK_MAC_X86_64_URL, ".tar.gz"
    if os_name == "windows" and platform_tag == "windows_x86_64":
        return OPENJDK_WINDOWS_X86_64_URL, ".zip"
    raise RuntimeError(f"不支持的 OpenJDK 安装平台: {os_name} {platform_tag}")


def _archive_suffix_from_url(url):
    """根据下载 URL 推断压缩包类型"""
    url_path = url.split("?", 1)[0].lower()
    for suffix in (".tar.xz", ".tar.gz", ".zip"):
        if url_path.endswith(suffix):
            return suffix
    raise RuntimeError(f"不支持的压缩包类型: {url}")


def _get_flutter_archive_info(os_name, platform_tag):
    """根据系统获取 Flutter SDK 下载地址和压缩包类型"""
    override_url = os.environ.get("FLUTTER_SDK_URL")
    if override_url:
        return override_url, _archive_suffix_from_url(override_url)

    if os_name == "linux" and platform_tag == "linux_x86_64":
        archive_url = FLUTTER_LINUX_X86_64_URL
    elif os_name == "macos" and platform_tag == "darwin_arm64":
        archive_url = FLUTTER_MAC_ARM_URL
    elif os_name == "macos" and platform_tag == "darwin_x86_64":
        archive_url = FLUTTER_MAC_X86_64_URL
    elif os_name == "windows" and platform_tag == "windows_x86_64":
        archive_url = FLUTTER_WINDOWS_X86_64_URL
    else:
        raise RuntimeError(f"不支持的 Flutter SDK 安装平台: {os_name} {platform_tag}")

    return archive_url, _archive_suffix_from_url(archive_url)


def _get_java_path(jdk_home):
    """获取当前系统的 java 可执行文件路径"""
    java_name = "java.exe" if platform.system().lower() == "windows" else "java"
    return Path(jdk_home) / "bin" / java_name


def _get_flutter_path(flutter_home):
    """获取当前系统的 flutter 可执行文件路径"""
    flutter_name = "flutter.bat" if platform.system().lower() == "windows" else "flutter"
    return Path(flutter_home) / "bin" / flutter_name


def _is_openjdk_installed():
    """检测 OpenJDK 是否已安装"""
    java_path = _get_java_path(OPENJDK_SYMLINK)
    return OPENJDK_SYMLINK.exists() and java_path.exists()


def _is_flutter_sdk_installed():
    """检测 Flutter SDK 是否已安装"""
    flutter_path = _get_flutter_path(FLUTTER_SYMLINK)
    return FLUTTER_SYMLINK.exists() and flutter_path.exists()


def _safe_extract_tar(tar_ref, extract_dir):
    """安全解压 tar，避免路径穿越"""
    extract_dir = Path(extract_dir).resolve()
    for member in tar_ref.getmembers():
        target_path = (extract_dir / member.name).resolve()
        if target_path != extract_dir and not str(target_path).startswith(str(extract_dir) + os.sep):
            raise RuntimeError(f"压缩包包含非法路径: {member.name}")
    tar_ref.extractall(extract_dir)


def _safe_extract_zip(zip_ref, extract_dir):
    """安全解压 zip，避免路径穿越"""
    extract_dir = Path(extract_dir).resolve()
    for member in zip_ref.infolist():
        target_path = (extract_dir / member.filename).resolve()
        if target_path != extract_dir and not str(target_path).startswith(str(extract_dir) + os.sep):
            raise RuntimeError(f"压缩包包含非法路径: {member.filename}")
    zip_ref.extractall(extract_dir)


def _extract_openjdk_archive(archive_path, archive_suffix, extract_dir):
    """解压 OpenJDK 压缩包"""
    if archive_suffix == ".tar.gz":
        with tarfile.open(archive_path, 'r:gz') as tar_ref:
            _safe_extract_tar(tar_ref, extract_dir)
    elif archive_suffix == ".zip":
        with zipfile.ZipFile(archive_path, 'r') as zip_ref:
            _safe_extract_zip(zip_ref, extract_dir)
    else:
        raise RuntimeError(f"不支持的 OpenJDK 压缩包类型: {archive_suffix}")


def _extract_flutter_archive(archive_path, archive_suffix, extract_dir):
    """解压 Flutter SDK 压缩包"""
    if archive_suffix == ".tar.xz":
        with tarfile.open(archive_path, 'r:xz') as tar_ref:
            _safe_extract_tar(tar_ref, extract_dir)
    elif archive_suffix == ".tar.gz":
        with tarfile.open(archive_path, 'r:gz') as tar_ref:
            _safe_extract_tar(tar_ref, extract_dir)
    elif archive_suffix == ".zip":
        with zipfile.ZipFile(archive_path, 'r') as zip_ref:
            _safe_extract_zip(zip_ref, extract_dir)
    else:
        raise RuntimeError(f"不支持的 Flutter SDK 压缩包类型: {archive_suffix}")


def _find_openjdk_home(extract_dir):
    """从解压目录中查找 JDK HOME 目录"""
    java_name = "java.exe" if platform.system().lower() == "windows" else "java"
    java_paths = [path for path in Path(extract_dir).rglob(java_name) if path.parent.name == "bin"]
    if not java_paths:
        raise RuntimeError(f"OpenJDK 压缩包中未找到 bin/{java_name}")
    return min((path.parent.parent for path in java_paths), key=lambda path: len(path.parts))


def _find_flutter_home(extract_dir):
    """从解压目录中查找 Flutter HOME 目录"""
    flutter_name = "flutter.bat" if platform.system().lower() == "windows" else "flutter"
    flutter_paths = [path for path in Path(extract_dir).rglob(flutter_name) if path.parent.name == "bin"]
    if not flutter_paths:
        raise RuntimeError(f"Flutter SDK 压缩包中未找到 bin/{flutter_name}")
    return min((path.parent.parent for path in flutter_paths), key=lambda path: len(path.parts))


def _remove_path(path):
    """删除已存在的文件、目录或链接"""
    if not path.exists() and not path.is_symlink():
        return
    if path.is_dir() and not path.is_symlink():
        shutil.rmtree(path)
    else:
        path.unlink()


def _link_openjdk_install():
    """创建 OpenJDK 固定入口链接"""
    if OPENJDK_SYMLINK == OPENJDK_INSTALL_DIR:
        logger.info(f"OpenJDK 固定入口即安装目录，跳过软链接: {OPENJDK_INSTALL_DIR}")
        return
    _remove_path(OPENJDK_SYMLINK)
    try:
        OPENJDK_SYMLINK.symlink_to(OPENJDK_INSTALL_DIR, target_is_directory=True)
    except OSError:
        if platform.system().lower() != "windows":
            raise
        result = subprocess.run(
            ["cmd", "/c", "mklink", "/J", str(OPENJDK_SYMLINK), str(OPENJDK_INSTALL_DIR)],
            capture_output=True,
            text=True,
            check=False,
        )
        if result.returncode != 0:
            raise RuntimeError(f"创建 OpenJDK 链接失败: {result.stderr or result.stdout}")


def _create_directory_link(link_path, target_path, display_name):
    """创建目录软链接，Windows 下失败时降级为 junction"""
    if link_path == target_path:
        logger.info(f"{display_name} 固定入口即安装目录，跳过软链接: {target_path}")
        return
    _remove_path(link_path)
    try:
        link_path.symlink_to(target_path, target_is_directory=True)
    except OSError:
        if platform.system().lower() != "windows":
            raise
        result = subprocess.run(
            ["cmd", "/c", "mklink", "/J", str(link_path), str(target_path)],
            capture_output=True,
            text=True,
            check=False,
        )
        if result.returncode != 0:
            raise RuntimeError(f"创建 {display_name} 链接失败: {result.stderr or result.stdout}")


def _link_flutter_install():
    """创建 Flutter SDK 固定入口链接"""
    _create_directory_link(FLUTTER_SYMLINK, FLUTTER_INSTALL_DIR, "Flutter SDK")


def _install_openjdk(os_name, platform_tag):
    """下载并安装 OpenJDK 17"""
    if _is_openjdk_installed():
        logger.info(f"OpenJDK 已安装: {OPENJDK_SYMLINK}")
        return True

    archive_url, archive_suffix = _get_openjdk_archive_info(os_name, platform_tag)

    logger.info("开始安装 OpenJDK 17...")
    OPENJDK_DIR.mkdir(parents=True, exist_ok=True)

    with tempfile.NamedTemporaryFile(suffix=archive_suffix, delete=False) as tmp:
        archive_path = tmp.name

    extract_dir = Path(tempfile.mkdtemp())
    try:
        download_file(archive_url, archive_path)
        _extract_openjdk_archive(archive_path, archive_suffix, extract_dir)

        source_dir = _find_openjdk_home(extract_dir)
        _remove_path(OPENJDK_INSTALL_DIR)
        shutil.move(str(source_dir), str(OPENJDK_INSTALL_DIR))
        _link_openjdk_install()

        logger.info(f"OpenJDK 安装完成: {OPENJDK_INSTALL_DIR}")
        if OPENJDK_SYMLINK != OPENJDK_INSTALL_DIR:
            logger.info(f"OpenJDK 软链接: {OPENJDK_SYMLINK} -> {OPENJDK_INSTALL_DIR}")
        return True
    finally:
        if os.path.exists(archive_path):
            os.unlink(archive_path)
        if extract_dir.exists():
            shutil.rmtree(extract_dir)


def _install_flutter_sdk(os_name, platform_tag):
    """下载并安装 Flutter SDK"""
    if _is_flutter_sdk_installed():
        logger.info(f"Flutter SDK 已安装: {FLUTTER_SYMLINK}")
        return True

    archive_url, archive_suffix = _get_flutter_archive_info(os_name, platform_tag)

    logger.info("开始安装 Flutter SDK...")
    FLUTTER_DIR.mkdir(parents=True, exist_ok=True)

    with tempfile.NamedTemporaryFile(suffix=archive_suffix, delete=False) as tmp:
        archive_path = tmp.name

    extract_dir = Path(tempfile.mkdtemp())
    try:
        download_file(archive_url, archive_path)
        _extract_flutter_archive(archive_path, archive_suffix, extract_dir)

        source_dir = _find_flutter_home(extract_dir)
        _remove_path(FLUTTER_INSTALL_DIR)
        shutil.move(str(source_dir), str(FLUTTER_INSTALL_DIR))
        _link_flutter_install()

        logger.info(f"Flutter SDK 安装完成: {FLUTTER_INSTALL_DIR}")
        if FLUTTER_SYMLINK != FLUTTER_INSTALL_DIR:
            logger.info(f"Flutter SDK 软链接: {FLUTTER_SYMLINK} -> {FLUTTER_INSTALL_DIR}")
        return True
    finally:
        if os.path.exists(archive_path):
            os.unlink(archive_path)
        if extract_dir.exists():
            shutil.rmtree(extract_dir)


def _configure_openjdk_environment():
    """配置当前进程的 OpenJDK 环境变量"""
    os.environ["JAVA_HOME"] = str(OPENJDK_SYMLINK)
    java_bin = str(OPENJDK_SYMLINK / "bin")
    current_path = os.environ.get("PATH", "")
    path_items = current_path.split(os.pathsep) if current_path else []
    if java_bin not in path_items:
        os.environ["PATH"] = java_bin + (os.pathsep + current_path if current_path else "")


def _configure_flutter_environment():
    """配置当前进程的 Flutter SDK 环境变量"""
    os.environ["FLUTTER_HOME"] = str(FLUTTER_SYMLINK)
    flutter_bin = str(FLUTTER_SYMLINK / "bin")
    current_path = os.environ.get("PATH", "")
    path_items = current_path.split(os.pathsep) if current_path else []
    if flutter_bin not in path_items:
        os.environ["PATH"] = flutter_bin + (os.pathsep + current_path if current_path else "")


def _initialize_flutter_sdk():
    """执行 Flutter SDK 首次初始化配置"""
    flutter_path = _get_flutter_path(FLUTTER_SYMLINK)
    env = os.environ.copy()
    env["FLUTTER_HOME"] = str(FLUTTER_SYMLINK)

    init_commands = [[str(flutter_path), "config", "--no-analytics"]]
    if ANDROID_SDK_ROOT.exists():
        env["ANDROID_HOME"] = str(ANDROID_SDK_ROOT)
        env["ANDROID_SDK_ROOT"] = str(ANDROID_SDK_ROOT)
        init_commands.append([str(flutter_path), "config", "--android-sdk", str(ANDROID_SDK_ROOT)])

    for cmd in init_commands:
        logger.info("执行 Flutter 初始化命令: %s", " ".join(cmd))
        result = subprocess.run(cmd, env=env, capture_output=True, text=True, check=False)
        if result.stdout:
            logger.info(result.stdout.strip())
        if result.returncode != 0:
            raise RuntimeError(f"Flutter 初始化命令失败: {result.stderr or result.stdout}")


def _verify_openjdk():
    """验证 OpenJDK 是否正确安装"""
    logger.info("\n" + "=" * 60)
    logger.info("验证 OpenJDK 安装")
    logger.info("=" * 60)

    if not _is_openjdk_installed():
        logger.error(f"✗ OpenJDK 未找到 (期望路径: {OPENJDK_SYMLINK})")
        return False

    _configure_openjdk_environment()
    java_path = _get_java_path(OPENJDK_SYMLINK)
    logger.info(f"✓ OpenJDK 已安装: {OPENJDK_SYMLINK}")
    logger.info(f"   JAVA_HOME={os.environ['JAVA_HOME']}")

    try:
        result = subprocess.run([str(java_path), "-version"], capture_output=True, text=True)
        version_output = result.stderr.strip().splitlines() or result.stdout.strip().splitlines()
        if result.returncode == 0 and version_output:
            logger.info(f"   Java 版本: {version_output[0]}")
            return True
        logger.error("  ⚠ java -version 执行失败")
    except Exception as e:
        logger.error(f"  ⚠ 无法执行 java: {e}")
    return False


def _verify_flutter_sdk():
    """验证 Flutter SDK 是否正确安装"""
    logger.info("\n" + "=" * 60)
    logger.info("验证 Flutter SDK 安装")
    logger.info("=" * 60)

    if not _is_flutter_sdk_installed():
        logger.error(f"✗ Flutter SDK 未找到 (期望路径: {FLUTTER_SYMLINK})")
        return False

    _configure_flutter_environment()
    flutter_path = _get_flutter_path(FLUTTER_SYMLINK)
    logger.info(f"✓ Flutter SDK 已安装: {FLUTTER_SYMLINK}")
    logger.info(f"   FLUTTER_HOME={os.environ['FLUTTER_HOME']}")

    try:
        result = subprocess.run([str(flutter_path), "--version"], capture_output=True, text=True)
        version_output = result.stdout.strip().splitlines() or result.stderr.strip().splitlines()
        if result.returncode == 0 and version_output:
            logger.info(f"   Flutter 版本: {version_output[0]}")
            return True
        logger.error("  ⚠ flutter --version 执行失败")
    except Exception as e:
        logger.error(f"  ⚠ 无法执行 flutter: {e}")
    return False


def _install_android_sdk(os_name, platform_tag):
    """通过 zip 包安装"""
    if os_name == "linux":
        zip_url = ANDROID_COMMAND_LINE_TOOLS_LINUX_ZIP_URL
    elif os_name == "macos":
        if platform_tag == "darwin_arm64":
            zip_url = ANDROID_COMMAND_LINE_TOOLS_MAC_ARM_ZIP_URL
        elif platform_tag == "darwin_x86_64":
            zip_url = ANDROID_COMMAND_LINE_TOOLS_MAC_X86_64_ZIP_URL
        else:
            raise RuntimeError(f"不支持的操作系统: {os_name} {platform_tag}")
    elif os_name == "windows":
        zip_url = ANDROID_COMMAND_LINE_TOOLS_WIN_ZIP_URL
    else:
        raise RuntimeError(f"不支持的操作系统: {os_name} {platform_tag}")

    cmdline_tools_dir = Path(ANDROID_SDK_ROOT) / "cmdline-tools" / "latest"
    cmdline_tools_dir.mkdir(parents=True, exist_ok=True)

    with tempfile.NamedTemporaryFile(suffix='.zip', delete=False) as tmp:
        zip_path = tmp.name

    try:
        download_file(zip_url, zip_path)

        with zipfile.ZipFile(zip_path, 'r') as zip_ref:
            extract_dir = Path(tempfile.mkdtemp())
            zip_ref.extractall(extract_dir)

            src_cmdline = extract_dir / "cmdline-tools"
            if src_cmdline.exists():
                for item in src_cmdline.iterdir():
                    dest = cmdline_tools_dir / item.name
                    if dest.exists():
                        if dest.is_dir():
                            shutil.rmtree(dest)
                        else:
                            dest.unlink()
                    shutil.move(str(item), str(dest))
            else:
                for item in extract_dir.iterdir():
                    dest = cmdline_tools_dir / item.name
                    if dest.exists():
                        if dest.is_dir():
                            shutil.rmtree(dest)
                        else:
                            dest.unlink()
                    shutil.move(str(item), str(dest))

            shutil.rmtree(extract_dir)
        logger.info("解压完成!")
    finally:
        if os.path.exists(zip_path):
            os.unlink(zip_path)


def _accept_licenses(sdkmanager_path, env):
    """
    自动接受所有 SDK 许可证
    通过监视输出提示并自动输入 'y' 实现
    """
    logger.info("自动接受 Android SDK 许可证...")
    is_windows = platform.system().lower() == "windows"

    # Windows 使用 shell=True 并传递字符串命令
    if is_windows:
        cmd = f'"{sdkmanager_path}" --licenses'
    else:
        cmd = [sdkmanager_path, "--licenses"]

    process = subprocess.Popen(
        cmd,
        stdin=subprocess.PIPE,
        stdout=subprocess.PIPE,
        stderr=subprocess.STDOUT,
        env=env,
        text=True,
        bufsize=1,
        shell=is_windows
    )

    # 循环读取输出，遇到提示时发送 'y'
    try:
        while True:
            line = process.stdout.readline()
            if not line:
                break
            sys.stdout.write(line)
            sys.stdout.flush()
            # 检测是否提示用户输入（常见关键词）
            if "Accept?" in line or "[y/N]" in line or "yes/no" in line or "Do you accept" in line:
                try:
                    process.stdin.write("y\n")
                    process.stdin.flush()
                except (BrokenPipeError, OSError):
                    break
    finally:
        process.stdin.close()
        process.wait()
    logger.info("许可证接受完成。")


def _install_sdk_packages(os_name):
    """使用 sdkmanager 安装 SDK 组件"""
    logger.info("\n使用 sdkmanager 安装 SDK 组件...")

    sdkmanager_path = Path(ANDROID_SDK_ROOT) / "cmdline-tools" / "latest" / "bin" / "sdkmanager"

    if os_name == "windows":
        sdkmanager_path = sdkmanager_path.with_suffix(".bat")

    sdkmanager = None
    if sdkmanager_path.exists():
        sdkmanager = str(sdkmanager_path)

    if not sdkmanager:
        logger.warning("警告: 未找到 sdkmanager，跳过组件安装")
        return

    env = os.environ.copy()
    env["ANDROID_HOME"] = str(ANDROID_SDK_ROOT)
    env["ANDROID_SDK_ROOT"] = str(ANDROID_SDK_ROOT)

    logger.info("更新 sdkmanager...")
    subprocess.run([sdkmanager, "--update"], env=env, check=False)

    for pkg in SDK_PACKAGES:
        logger.info(f"安装: {pkg}")
        cmd = [sdkmanager, "--install", pkg]
        result = subprocess.run(cmd, env=env, capture_output=False, check=False)
        if result.returncode != 0:
            logger.info(f"  安装 {pkg} 失败，尝试不带 --install 参数...")
            subprocess.run([sdkmanager, pkg], env=env, check=False)

    logger.info("接受 Android SDK 许可证...")
    # 自动接受计可证
    _accept_licenses(sdkmanager, env)


def _verify_android_sdk():
    """验证 Android SDK 是否正确安装"""
    logger.info("\n" + "=" * 60)
    logger.info("验证 Android SDK 安装")
    logger.info("=" * 60)

    logger.info(f"查询：{ANDROID_SDK_ROOT}")
    if ANDROID_SDK_ROOT.exists():
        for item in ANDROID_SDK_ROOT.iterdir():
            logger.info(item)

    all_passed = True

    adb_path = ANDROID_SDK_ROOT / "platform-tools" / "adb"
    if platform.system().lower() == "windows":
        adb_path = adb_path.with_suffix(".exe")

    if adb_path.exists():
        logger.info(f"✓ adb 已安装: {adb_path}")
        try:
            result = subprocess.run([str(adb_path), "version"], capture_output=True, text=True)
            if result.returncode == 0:
                logger.info(f"  adb 版本: {result.stdout.strip().splitlines()[0]}")
            else:
                logger.error("  ⚠ adb 命令执行失败")
                all_passed = False
        except Exception as e:
            logger.error(f"  ⚠ 无法执行 adb: {e}")
            all_passed = False
    else:
        logger.error(f"✗ adb 未找到 (期望路径: {adb_path})")
        all_passed = False

    sdkmanager_path = ANDROID_SDK_ROOT / "cmdline-tools" / "latest" / "bin" / "sdkmanager"
    if platform.system().lower() == "windows":
        sdkmanager_path = sdkmanager_path.with_suffix(".bat")

    if sdkmanager_path.exists():
        logger.info(f"✓ sdkmanager 已安装: {sdkmanager_path}")
    else:
        logger.error(f"✗ sdkmanager 未找到 (期望路径: {sdkmanager_path})")
        all_passed = False

    platform_tools_dir = Path(ANDROID_SDK_ROOT) / "platform-tools"
    if platform_tools_dir.exists():
        logger.info(f"✓ platform-tools 目录存在: {platform_tools_dir}")
    else:
        logger.error(f"✗ platform-tools 目录不存在")
        all_passed = False

    logger.info("\n" + "-" * 60)
    if all_passed:
        logger.info("✅ Android SDK 安装验证通过!")
        logger.info(f"   SDK 根目录: {ANDROID_SDK_ROOT}")

        os.environ["ANDROID_HOME"] = str(ANDROID_SDK_ROOT)
        os.environ["ANDROID_SDK_ROOT"] = str(ANDROID_SDK_ROOT)
        path_append = [ANDROID_SDK_ROOT / "platform-tools", ANDROID_SDK_ROOT / "cmdline-tools" / "latest" / "bin"]
        current_path = os.environ.get("PATH", "")
        path_items = current_path.split(os.pathsep) if current_path else []
        for path_item in path_append:
            path_item = str(path_item)
            if path_item not in path_items:
                path_items.append(path_item)
        os.environ["PATH"] = os.pathsep.join(path_items)

        logger.info("\n环境变量配置:")
        logger.info(f"   $ANDROID_HOME={os.environ['ANDROID_HOME']}")
        logger.info(f"   $ANDROID_SDK_ROOT={os.environ['ANDROID_SDK_ROOT']}")
        logger.info(f"   $PATH={os.environ['PATH']}")
    else:
        logger.error("❌ Android SDK 安装验证未完全通过，请检查上述错误")

    return all_passed


def setup_openjdk(os_name, platform_tag):
    """
    OpenJDK 安装流程
    返回 True 表示已安装并验证成功，False 表示失败
    """
    logger.info("=" * 60)
    logger.info("OpenJDK 自动安装脚本")
    logger.info("=" * 60)
    configure_install_paths(os_name)

    if _verify_openjdk():
        logger.info("OpenJDK 已安装，跳过安装")
        return True

    try:
        _install_openjdk(os_name, platform_tag)
        return _verify_openjdk()
    except Exception as e:
        logger.error(f"\n❌ OpenJDK 安装过程中发生错误: {e}")
        import traceback
        traceback.print_exc()
        return False


def setup_android_sdk(os_name, platform_tag):
    """
    Android SDK 安装流程
    返回 True 表示已安装并验证成功，False 表示失败
    """
    logger.info("=" * 60)
    logger.info("Android SDK 自动安装脚本")
    logger.info("=" * 60)
    configure_install_paths(os_name)

    if _verify_android_sdk():
        logger.info("Android SDK 已安装，跳过安装")
        return True

    try:
        # 安装Android SDK
        _install_android_sdk(os_name, platform_tag)

        # 安装 SDK 组件
        _install_sdk_packages(os_name)

        # 验证安装
        return _verify_android_sdk()

    except Exception as e:
        logger.error(f"\n❌ Android SDK 安装过程中发生错误: {e}")
        import traceback
        traceback.print_exc()
        return False


def setup_flutter_sdk(os_name, platform_tag):
    """
    Flutter SDK 安装流程
    返回 True 表示已安装并验证成功，False 表示失败
    """
    logger.info("=" * 60)
    logger.info("Flutter SDK 自动安装脚本")
    logger.info("=" * 60)
    configure_install_paths(os_name)

    try:
        if _verify_flutter_sdk():
            logger.info("Flutter SDK 已安装，跳过安装，仅执行初始化配置")
        else:
            _install_flutter_sdk(os_name, platform_tag)
        _configure_flutter_environment()
        _initialize_flutter_sdk()
        return _verify_flutter_sdk()
    except Exception as e:
        logger.error(f"\n❌ Flutter SDK 安装过程中发生错误: {e}")
        import traceback
        traceback.print_exc()
        return False


def _log_final_result(openjdk_ready, android_sdk_ready):
    """输出最终验证结果"""
    logger.info("\n" + "=" * 60)
    logger.info("最终安装结果")
    logger.info("=" * 60)
    logger.info(f"OpenJDK: {'通过' if openjdk_ready else '失败'}")
    logger.info(f"Android SDK: {'通过' if android_sdk_ready else '失败'}")

    if openjdk_ready and android_sdk_ready:
        logger.info("✅ OpenJDK 和 Android SDK 均验证通过")
        return True

    logger.error("❌ OpenJDK 或 Android SDK 验证失败")
    return False


def _log_jdk_final_result(openjdk_ready):
    """输出OpenJDK验证结果"""
    logger.info("\n" + "=" * 60)
    logger.info("最终安装结果")
    logger.info("=" * 60)
    logger.info(f"OpenJDK: {'通过' if openjdk_ready else '失败'}")

    if openjdk_ready:
        logger.info("✅ OpenJDK均验证通过")
        return True

    logger.error("❌ OpenJDK验证失败")
    return False


def _log_android_sdk_final_result(android_sdk_ready):
    """输出Android SDK最终验证结果"""
    logger.info("\n" + "=" * 60)
    logger.info("最终安装结果")
    logger.info("=" * 60)
    logger.info(f"Android SDK: {'通过' if android_sdk_ready else '失败'}")

    if android_sdk_ready:
        logger.info("✅ Android SDK 均验证通过")
        return True

    logger.error("❌ Android SDK 验证失败")
    return False


def _log_flutter_sdk_final_result(flutter_sdk_ready):
    """输出Flutter SDK最终验证结果"""
    logger.info("\n" + "=" * 60)
    logger.info("最终安装结果")
    logger.info("=" * 60)
    logger.info(f"Flutter SDK: {'通过' if flutter_sdk_ready else '失败'}")

    if flutter_sdk_ready:
        logger.info("✅ Flutter SDK 验证通过")
        return True

    logger.error("❌ Flutter SDK 验证失败")
    return False


def setup(jdk:bool=True, android_sdk:bool=True, flutter_sdk:bool=False):
    logger.info("=" * 60)
    logger.info("环境初始化脚本")
    logger.info("=" * 60)

    all_success = True
    try:
        os_name, platform_tag = get_system_info()
        logger.info(f"检测到系统: {os_name} ({platform_tag})")
        configure_install_paths(os_name)

        if jdk:
            openjdk_ready = setup_openjdk(os_name, platform_tag)
            all_success &= _log_jdk_final_result(openjdk_ready)
        if android_sdk:
            android_sdk_ready = setup_android_sdk(os_name, platform_tag)
            all_success &= _log_android_sdk_final_result(android_sdk_ready)
        if flutter_sdk:
            flutter_sdk_ready = setup_flutter_sdk(os_name, platform_tag)
            all_success &= _log_flutter_sdk_final_result(flutter_sdk_ready)
    except Exception as e:
        logger.error(f"\n❌ 初始化过程中发生错误: {e}")
        import traceback
        traceback.print_exc()
        all_success = False

    sys.exit(0 if all_success else 1)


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

    resp = requests.get(download_url, headers=headers, stream=False, timeout=600)
    if resp.status_code != 200:
        logger.error(
            "Download Remote PyLib Fail. URL:%s code:%d res:%s",
            download_url,
            resp.status_code,
            resp.text[:1000],
        )
        exit(-1)

    with open(local_file, "wb") as f:
        f.write(resp.content)

    if str(save_dir) not in sys.path:
        sys.path.insert(0, str(save_dir))

    importlib.invalidate_caches()
    return module_name


def download_and_add_sys_path(pylib_url: str, save_dir: Path, cur_job_log_id: str, base_lib_env_param: Optional[str] = None) -> str:
    module_name = download_python_file(pylib_url, save_dir, cur_job_log_id)

    if base_lib_env_param and module_name == "base_lib":
        os.environ["ENV_PARAM"] = base_lib_env_param

    return module_name


def parse_xxl_job_params(raw_param: str) -> dict:
    raw_param = raw_param or ""
    logger.info("Raw executor param: %s", raw_param)

    result = {}
    for token in shlex.split(raw_param.strip()):
        if not token.startswith("--"):
            continue

        key_value = token.split("=", 1)
        if len(key_value) != 2:
            result[key_value[0]] = ""
            continue

        key, value = key_value
        result[key] = unquote_plus(value)

    logger.info("Parsed executor params: %s", json.dumps(result, ensure_ascii=False, indent=2))
    return result


def optional_param(params: dict, key: str, default: str = "") -> str:
    value = params.get(key, default)
    if value is None:
        return default
    return str(value).strip()


def parse_bool_arg(value: Any) -> bool:
    if value is None:
        return False
    if isinstance(value, bool):
        return value

    text = str(value).strip().lower()
    if text == "":
        return False
    if text in {"1", "true", "t", "yes", "y", "on"}:
        return True
    if text in {"0", "false", "f", "no", "n", "off"}:
        return False
    return False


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
        sys.exit(-1)

    script_dir = Path(os.path.dirname(__file__)).resolve()

    base_lib_url = "https://app.xcreditech.com/build_tool/tool/base_lib.py"
    download_and_add_sys_path(
        base_lib_url,
        script_dir,
        job_log_id,
        base_lib_env_param=env_param,
    )

    import base_lib
    base_lib.init_env_param(env_parameter=env_param)

    install_open_jdk = parse_bool_arg(optional_param(params, "--install_open_jdk"))
    install_android_sdk = parse_bool_arg(optional_param(params, "--install_android_sdk"))
    install_flutter_sdk = parse_bool_arg(optional_param(params, "--install_flutter_sdk"))

    logger.info("job_log_id: %s", job_log_id)
    logger.info("install_open_jdk: %s", install_open_jdk)
    logger.info("install_android_sdk: %s", install_android_sdk)
    logger.info("install_flutter_sdk: %s", install_flutter_sdk)

    setup(install_open_jdk, install_android_sdk, install_flutter_sdk)


if __name__ == "__main__":
    try:
        main()
    except Exception as exc:
        logger.exception("Environment initialized failed: %s", exc)
        sys.exit(-1)