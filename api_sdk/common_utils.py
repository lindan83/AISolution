"""SDK 专用工具；仅保留生成器使用的校验、归一化和打包功能。"""

import io
import re
import zipfile
from pathlib import Path


def normalize_dart_sdk_byte_logging(source: str) -> str:
    """Migrate only the known producer byte formatter, never SDK wire code."""
    legacy = """  String _stringifyBytes(Uint8List bytes) {
    final utf8 = String.fromCharCodes(bytes).replaceAll('\\n', '\\\\n').replaceAll('\\r', '\\\\r');
    final preview = utf8.length > 4096 ? '${utf8.substring(0, 4096)}...' : utf8;
    return 'Uint8List(size=${bytes.length}, utf8=$preview)';
  }"""
    if legacy not in source or 'class SdkApiLogger {' not in source:
        return source
    formatter = """  String _stringifyBytes(Uint8List bytes) {
    if (bytes.any((byte) => (byte < 32 && byte != 9 && byte != 10 && byte != 13) || byte == 127)) {
      return _stringifyBinaryBytes(bytes);
    }
    try {
      final text = utf8.decode(bytes, allowMalformed: false).replaceAll('\\n', '\\\\n').replaceAll('\\r', '\\\\r');
      final preview = text.length > 4096 ? '${text.substring(0, 4096)}...' : text;
      return 'Uint8List(size=${bytes.length}, utf8=$preview)';
    } on FormatException {
      return _stringifyBinaryBytes(bytes);
    }
  }

  String _stringifyBinaryBytes(Uint8List bytes) {
    final encoded = base64Encode(bytes);
    final preview = encoded.length > 4096 ? '${encoded.substring(0, 4096)}...' : encoded;
    return 'Uint8List(size=${bytes.length}, base64=$preview)';
  }"""
    source = source.replace(legacy, formatter)
    source = "import 'dart:convert';\n" + source
    lines = source.splitlines(keepends=True)
    for index, line in enumerate(lines):
        if ('[ApiSdk] request.body.network ' in line or '[ApiSdk] response.body.network ' in line):
            lines[index] = line.replace('${_stringify(body)}', '${_stringifyBinaryBytes(body)}')
        elif '[ApiSdk] request.rawBody.$stage ' in line:
            lines[index] = line.replace('${_stringify(body)}', "${stage == 'beforeCrypto' ? _stringifyBytes(body) : _stringifyBinaryBytes(body)}")
    return ''.join(lines)


def normalize_kotlin_sdk_logging_references(code: str) -> str:
    """Canonical Python-generated SDK logging ownership and legacy body call."""
    package = re.search(r"(?m)^package\s+([\w.]+)", code)
    if not package:
        return code
    root = package.group(1)
    for name in ("SdkApiLogger", "SdkApiLoggingConfig", "SdkApiLoggingLevel"):
        code = code.replace(f"import {root}.generated.{name}", f"import {root}.{name}")
    if "class SdkApiClient" in code:
        # Legacy three-argument logger carries logical data; retain it in the
        # canonical data logger when a network logger already follows.
        code = re.sub(
            r"(?m)^([ \t]*)logRequest\(api,\s*headers,\s*(\w+)\)(?=\s*\n\s*apiLogger\.logNetworkRequest\()",
            r"\1apiLogger.logRequestData(api, \2)", code)
        # Migrate the known exchange logger only when no custom implementation
        # remains. Preserve logical data and the exact final wire request.
        if not re.search(r"\bfun\s+logRequest\s*\(", code):
            legacy = re.search(r"(?m)^([ \t]*)logRequest\(api,\s*headers,\s*(decodeUtf8\(\w+\)|\w+)\)\s*$", code)
            request = re.search(r"transport\.execute\(HttpRequest\(([^,\n]+),\s*headers,\s*(\w+)\)\)", code)
            if legacy and request:
                indent, value = legacy[1], legacy[2]
                replacement = f"{indent}apiLogger.logRequestData(api, {value})"
                if "apiLogger.logNetworkRequest(" not in code:
                    replacement += f"\n{indent}apiLogger.logNetworkRequest(api, {request[1]}, headers, {request[2]})"
                code = code[:legacy.start()] + replacement + code[legacy.end():]
        # A previous unwrap patch inserted a premature return before the
        # existing business-code check. Preserve the later validated return.
        code = re.sub(
            r"(?m)^[ \t]*return responseDecoder\(dataValue\)\s*\n(?=[ \t]*val baseResponse = BaseResponse\(code, msg, dataValue\))",
            "", code)
        # Only migrate a decoded byte variable directly produced by decrypt.
        decoded = re.findall(r"\bval\s+(\w+)\s*=\s*cryptoPipeline\.decrypt\(", code)
        for variable in decoded:
            code = re.sub(rf"(?m)^(\s*)logResponseBody\(api,\s*{re.escape(variable)}\)",
                          rf"\1apiLogger.logDecodedResponseBody(api, {variable})", code)
        # This obsolete combined logger is equivalent only when DATA logging
        # already owns the same value immediately before preparation.
        code = re.sub(
            r"(?m)(^[ \t]*apiLogger\.logRequestData\(api,\s*(?P<value>\w+)\)\s*\n"
            r"[ \t]*val\s+(?P<prepared>\w+)\s*=\s*prepareRequest\(api,\s*(?P=value)\)\s*\n)"
            r"(?P<indent>[ \t]*)logRequest\(api,\s*(?P=prepared)\.headers,\s*(?P=value),\s*(?P=prepared)\.body\)",
            lambda match: match.group(1) + match.group('indent')
            + f"apiLogger.logNetworkRequest(api, resolveUrl(api.obfuscatedUri), {match.group('prepared')}.headers, {match.group('prepared')}.body)",
            code,
        )
    return code


def normalize_kotlin_sdk_request_headers_contract(code: str) -> str:
    """Keep the Python-owned linked-map helper compatible with SDK consumers."""
    if "class SdkApiClient" not in code or "sessionRequestHeadersProvider" not in code:
        return code
    return re.sub(
        r"(private\s+fun\s+mergeRequestHeaders\(defaults:\s*Map<String,\s*String>\):\s*)"
        r"MutableMap<String,\s*String>(\s*\{\s*val\s+headers\s*=\s*linkedMapOf<String,\s*String>\(\))",
        r"\1LinkedHashMap<String, String>\2", code,
    )


def is_valid_java_package_name(package_name: str) -> bool:
    """检测包名是否合法"""
    java_keywords = {
        "abstract", "assert", "boolean", "break", "byte", "case", "catch", "char", "class",
        "const", "continue", "default", "do", "double", "else", "enum", "extends", "final",
        "finally", "float", "for", "goto", "if", "implements", "import", "instanceof", "int",
        "interface", "long", "native", "new", "package", "private", "protected", "public",
        "return", "short", "static", "strictfp", "super", "switch", "synchronized", "this",
        "throw", "throws", "transient", "try", "void", "volatile", "while"
    }

    # 检查基本格式
    if not re.fullmatch(r"^[a-zA-Z_][a-zA-Z0-9_]*(\.[a-zA-Z_][a-zA-Z0-9_]*)*$", package_name):
        return False

    # 检查每一部分是否java关键字
    parts = package_name.split(".")
    for part in parts:
        if part in java_keywords:
            return False

    return True


def zip_dir_to_bytes(dir_path: Path) -> bytes:
    """打包压缩本地文件夹为zip，并返回文件的字节数组"""
    if not dir_path.exists() or not dir_path.is_dir():
        return b""

    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, "w", zipfile.ZIP_DEFLATED) as zf:
        for file_path in dir_path.rglob("*"):
            if file_path.is_file():
                # 保留原文件夹作为zip根目录
                arcname = file_path.relative_to(dir_path.parent)
                zf.write(file_path, arcname=arcname)

    return buffer.getvalue()
