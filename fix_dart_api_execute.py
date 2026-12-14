# -*- coding: utf-8 -*-

from __future__ import print_function

import os
import re
import argparse


def read_text(file_path):
    with open(file_path, "r", encoding="utf-8") as f:
        return f.read()


def write_text(file_path, content):
    with open(file_path, "w", encoding="utf-8") as f:
        f.write(content)


def find_matching_brace(text, open_brace_index):
    """
    从 open_brace_index 位置开始，找到与之匹配的右大括号。
    open_brace_index 必须指向 '{'
    """
    if open_brace_index < 0 or open_brace_index >= len(text):
        return -1

    if text[open_brace_index] != "{":
        return -1

    depth = 0
    i = open_brace_index

    while i < len(text):
        ch = text[i]

        if ch == "{":
            depth += 1
        elif ch == "}":
            depth -= 1
            if depth == 0:
                return i

        i += 1

    return -1


def find_api_class_ranges(content):
    """
    找到所有 class，并返回 Api 结尾类的范围：
    [
        {
            "class_name": "UserAddLivenessCountApi",
            "start": class_start_index,
            "body_start": left_brace_index,
            "end": right_brace_index
        }
    ]
    """
    result = []

    class_pattern = re.compile(r"\bclass\s+([A-Za-z_][A-Za-z0-9_]*)\b[^{]*\{", re.MULTILINE)

    for match in class_pattern.finditer(content):
        class_name = match.group(1)

        if not class_name.endswith("Api"):
            continue

        body_start = content.find("{", match.start())
        if body_start == -1:
            continue

        body_end = find_matching_brace(content, body_start)
        if body_end == -1:
            continue

        result.append({
            "class_name": class_name,
            "start": match.start(),
            "body_start": body_start,
            "end": body_end
        })

    return result


def build_execute_pattern():
    """
    匹配类似：

    Future<UserAddLivenessCountResponse> execute([UserAddLivenessCountRequest? request]) {
    Future<Response> execute([Request? request]) async {
    Future<Response> execute([Request request]) {
    Future<Response> execute({Request? request}) {

    注意：
    - 这里只处理 execute 只有一个可选参数的情况
    - 支持 [] 和 {} 两种 Dart 可选参数写法
    """
    return re.compile(
        r"""
        (?P<prefix>
            \b
            (?:Future\s*<[^>]+>|[A-Za-z_][A-Za-z0-9_<>,\s?]*)
            \s+
            execute
            \s*
        )
        \(
            \s*
            (?P<bracket>[\[\{])
            \s*
            (?P<param_type>[A-Za-z_][A-Za-z0-9_<>,\s]*)
            (?P<nullable>\?)?
            \s+
            (?P<param_name>[A-Za-z_][A-Za-z0-9_]*)
            \s*
            (?P<default_value>=\s*[^,\]\}]+)?
            \s*
            (?P=bracket_close)
            \s*
        \)
        """.replace("(?P=bracket_close)", r"(?P<bracket_close>[\]\}])"),
        re.MULTILINE | re.VERBOSE
    )


def replace_execute_signature(class_content):
    """
    将 execute([Request? request]) 改成 execute(Request request)
    返回：new_class_content, changed, param_type, param_name
    """
    pattern = build_execute_pattern()

    match = pattern.search(class_content)
    if not match:
        return class_content, False, None, None

    bracket = match.group("bracket")
    bracket_close = match.group("bracket_close")

    if bracket == "[" and bracket_close != "]":
        return class_content, False, None, None

    if bracket == "{" and bracket_close != "}":
        return class_content, False, None, None

    param_type = match.group("param_type").strip()
    param_name = match.group("param_name").strip()

    # 去掉可空标记 ?
    new_signature = "%s(%s %s)" % (
        match.group("prefix"),
        param_type,
        param_name
    )

    new_class_content = (
        class_content[:match.start()]
        + new_signature
        + class_content[match.end():]
    )

    return new_class_content, True, param_type, param_name


def replace_request_fallback(class_content, param_type, param_name):
    """
    将：
        request: request ?? const XxxRequest(),
    改成：
        request: request,

    param_name 通常是 request，但这里不写死。
    """
    # 匹配：
    # request: request ?? const UserAddLivenessCountRequest(),
    # request: request ?? UserAddLivenessCountRequest(),
    # request: request ?? const UserAddLivenessCountRequest(foo: bar),
    escaped_param = re.escape(param_name)

    pattern = re.compile(
        r"request\s*:\s*%s\s*\?\?\s*(?:const\s+)?[A-Za-z_][A-Za-z0-9_<>,\s]*\([^;]*?\)" % escaped_param,
        re.MULTILINE | re.DOTALL
    )

    return pattern.sub("request: %s" % param_name, class_content)


def process_dart_content(content):
    """
    处理单个 dart 文件内容。
    """
    class_ranges = find_api_class_ranges(content)

    if not class_ranges:
        return content, False

    changed = False

    # 从后往前替换，避免索引偏移
    for cls in reversed(class_ranges):
        class_content = content[cls["start"]:cls["end"] + 1]

        new_class_content, signature_changed, param_type, param_name = replace_execute_signature(class_content)

        if signature_changed:
            new_class_content = replace_request_fallback(
                new_class_content,
                param_type,
                param_name
            )

            content = (
                content[:cls["start"]]
                + new_class_content
                + content[cls["end"] + 1:]
            )

            changed = True

    return content, changed


def is_api_dart_file(file_name):
    return file_name.endswith("_api.dart")


def scan_and_process(root_dir, dry_run=False):
    changed_files = []
    skipped_files = []
    total_files = 0

    for current_dir, _, files in os.walk(root_dir):
        for file_name in files:
            if not is_api_dart_file(file_name):
                continue

            total_files += 1
            file_path = os.path.join(current_dir, file_name)

            try:
                old_content = read_text(file_path)
                new_content, changed = process_dart_content(old_content)

                if changed:
                    changed_files.append(file_path)

                    if not dry_run:
                        write_text(file_path, new_content)
                else:
                    skipped_files.append(file_path)

            except Exception as e:
                print("[ERROR] %s: %s" % (file_path, e))

    print("扫描完成")
    print("总 _api.dart 文件数: %d" % total_files)
    print("已修改文件数: %d" % len(changed_files))
    print("未修改文件数: %d" % len(skipped_files))

    if changed_files:
        print("")
        print("已修改文件:")
        for path in changed_files:
            print(" - %s" % path)

    if dry_run:
        print("")
        print("当前是 dry-run 模式，没有真正写入文件。")


def main():
    parser = argparse.ArgumentParser(
        description="扫描并修改 Dart API 文件，将 Api 类中的 execute 可选参数改成必填参数。"
    )

    parser.add_argument(
        "root_dir",
        help="需要扫描的根目录"
    )

    parser.add_argument(
        "--dry-run",
        action="store_true",
        help="只预览哪些文件会被修改，不真正写入"
    )

    args = parser.parse_args()

    if not os.path.isdir(args.root_dir):
        print("目录不存在: %s" % args.root_dir)
        return

    scan_and_process(args.root_dir, dry_run=args.dry_run)


if __name__ == "__main__":
    main()