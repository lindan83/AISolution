```bash
#!/bin/bash

set -e

DOWNLOAD_URL="https://app.xcreditech.com/build_tool/tool/OpenJDK21U-jdk_x64_linux_hotspot_21.0.7_6.tar.gz"
INSTALL_DIR="/data/app"
ARCHIVE_NAME="OpenJDK21U-jdk_x64_linux_hotspot_21.0.7_6.tar.gz"
ARCHIVE_PATH="${INSTALL_DIR}/${ARCHIVE_NAME}"
JAVA_LINK="${INSTALL_DIR}/jdk-17"

echo "========================================"
echo "Installing OpenJDK 21"
echo "========================================"

# 1. 检查 /data/app
if [ ! -d "${INSTALL_DIR}" ]; then
    echo "ERROR: ${INSTALL_DIR} does not exist."
    exit 1
fi

# 2. 下载 JDK
echo "[1/5] Downloading JDK..."

rm -f "${ARCHIVE_PATH}"

if command -v curl >/dev/null 2>&1; then
    curl -fL --retry 3 --retry-delay 2 \
        -o "${ARCHIVE_PATH}" \
        "${DOWNLOAD_URL}"
elif command -v wget >/dev/null 2>&1; then
    wget -O "${ARCHIVE_PATH}" \
        "${DOWNLOAD_URL}"
else
    echo "ERROR: curl or wget is required."
    exit 1
fi

# 3. 检查文件
echo "[2/5] Checking downloaded file..."

if [ ! -s "${ARCHIVE_PATH}" ]; then
    echo "ERROR: JDK archive is empty or download failed."
    exit 1
fi

echo "Downloaded: ${ARCHIVE_PATH}"
ls -lh "${ARCHIVE_PATH}"

# 4. 解压
echo "[3/5] Extracting JDK..."

tar -xzf "${ARCHIVE_PATH}" -C "${INSTALL_DIR}"

# 获取 tar.gz 解压后的顶层目录
JDK_DIR=$(tar -tzf "${ARCHIVE_PATH}" | head -1 | cut -d/ -f1)

if [ -z "${JDK_DIR}" ]; then
    echo "ERROR: Cannot determine JDK directory."
    exit 1
fi

JDK_PATH="${INSTALL_DIR}/${JDK_DIR}"

if [ ! -x "${JDK_PATH}/bin/java" ]; then
    echo "ERROR: ${JDK_PATH}/bin/java does not exist."
    exit 1
fi

echo "JDK directory: ${JDK_PATH}"

# 5. 更新 jdk-17 软链接
echo "[4/5] Updating ${JAVA_LINK}..."

if [ -L "${JAVA_LINK}" ] || [ -e "${JAVA_LINK}" ]; then
    rm -rf "${JAVA_LINK}"
fi

ln -s "${JDK_PATH}" "${JAVA_LINK}"

# 6. 验证
echo "[5/5] Verifying Java..."

"${JAVA_LINK}/bin/java" -version

echo
echo "========================================"
echo "OpenJDK 21 installation completed."
echo "========================================"
echo "JDK path : ${JDK_PATH}"
echo "Symlink  : ${JAVA_LINK}"
echo
ls -l "${JAVA_LINK}"
```
