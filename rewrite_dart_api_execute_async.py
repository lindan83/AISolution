# -*- coding: utf-8 -*-

from __future__ import print_function

import argparse
import os
import re


def read_text(file_path):
    with open(file_path, "r", encoding="utf-8") as file:
        return file.read()


def write_text(file_path, content):
    with open(file_path, "w", encoding="utf-8") as file:
        file.write(content)


def find_matching_brace(text, open_brace_index):
    if open_brace_index < 0 or open_brace_index >= len(text):
        return -1
    if text[open_brace_index] != "{":
        return -1

    depth = 0
    index = open_brace_index

    while index < len(text):
        char = text[index]
        if char == "{":
            depth += 1
        elif char == "}":
            depth -= 1
            if depth == 0:
                return index
        index += 1

    return -1


def find_call_end(text, call_start_index):
    paren_start = text.find("(", call_start_index)
    if paren_start == -1:
        return -1

    depth = 0
    index = paren_start

    while index < len(text):
        char = text[index]
        if char == "(":
            depth += 1
        elif char == ")":
            depth -= 1
            if depth == 0:
                semicolon_index = index + 1
                while semicolon_index < len(text) and text[semicolon_index].isspace():
                    semicolon_index += 1
                if semicolon_index < len(text) and text[semicolon_index] == ";":
                    return semicolon_index + 1
                return -1
        index += 1

    return -1


def find_api_class_ranges(content):
    class_pattern = re.compile(r"\bclass\s+([A-Za-z_][A-Za-z0-9_]*)\b[^\{]*\{", re.MULTILINE)
    ranges = []

    for match in class_pattern.finditer(content):
        class_name = match.group(1)
        if not class_name.endswith("Api"):
            continue

        body_start = content.find("{", match.start())
        body_end = find_matching_brace(content, body_start)
        if body_start == -1 or body_end == -1:
            continue

        ranges.append({
            "start": match.start(),
            "end": body_end,
        })

    return ranges


def get_line_indent(text, index):
    line_start = text.rfind("\n", 0, index) + 1
    line = text[line_start:index]
    return re.match(r"\s*", line).group(0)


def split_arguments(argument_text):
    arguments = []
    start = 0
    depth = 0
    index = 0

    while index < len(argument_text):
        char = argument_text[index]
        if char in "(<[{":
            depth += 1
        elif char in ")>]}":
            depth -= 1
        elif char == "," and depth == 0:
            arguments.append(argument_text[start:index].strip())
            start = index + 1
        index += 1

    tail = argument_text[start:].strip()
    if tail:
        arguments.append(tail)

    return arguments


def parse_named_arguments(argument_text):
    named_arguments = {}

    for argument in split_arguments(argument_text):
        match = re.match(r"([A-Za-z_][A-Za-z0-9_]*)\s*:\s*(.+)\Z", argument, re.DOTALL)
        if match:
            named_arguments[match.group(1)] = match.group(2).strip()

    return named_arguments


def parse_client_call(call_text):
    call_pattern = re.compile(
        r"\A\s*return\s+client\.call\s*<\s*(?P<request_type>[^,>]+)\s*,\s*(?P<response_type>[^>]+)\s*>\s*\((?P<args>.*)\)\s*;\s*\Z",
        re.DOTALL,
    )
    match = call_pattern.match(call_text)
    if not match:
        return None

    named_arguments = parse_named_arguments(match.group("args"))
    required_names = ["api", "request", "requestEncoder", "responseDecoder"]
    if not all(name in named_arguments for name in required_names):
        return None

    return {
        "request_type": match.group("request_type").strip(),
        "response_type": match.group("response_type").strip(),
        "api": named_arguments["api"],
        "request": named_arguments["request"],
        "request_encoder": named_arguments["requestEncoder"],
        "response_decoder": named_arguments["responseDecoder"],
    }


def parse_request_fallback(request_expression, param_name):
    pattern = re.compile(
        r"\A\s*%s\s*\?\?\s*(?P<fallback>.+?)\s*\Z" % re.escape(param_name),
        re.DOTALL,
    )
    match = pattern.match(request_expression)
    if not match:
        return None
    return match.group("fallback").strip()


def build_execute_method(signature, call_info, fallback_expression, method_indent):
    body_indent = method_indent + "  "
    return "\n".join([
        "%s async {" % signature.rstrip(),
        "%sfinal req = request ?? %s;" % (body_indent, fallback_expression),
        "%sfinal requestEncoder = %s;" % (body_indent, call_info["request_encoder"]),
        "%sfinal responseDecoder = %s;" % (body_indent, call_info["response_decoder"]),
        "%sreturn await client.call<%s, %s>(" % (body_indent, call_info["request_type"], call_info["response_type"]),
        "%s  api: %s," % (body_indent, call_info["api"]),
        "%s  request: req," % body_indent,
        "%s  requestEncoder: requestEncoder," % body_indent,
        "%s  responseDecoder: responseDecoder," % body_indent,
        "%s);" % body_indent,
        "%s}" % method_indent,
    ])


def replace_execute_methods(class_content):
    execute_pattern = re.compile(
        r"(?P<signature>Future\s*<[^>]+>\s+execute\s*\(\s*\[\s*(?P<request_type>[A-Za-z_][A-Za-z0-9_<>,\s]*)\?\s+(?P<param_name>[A-Za-z_][A-Za-z0-9_]*)\s*\]\s*\)\s*)(?:async\s*)?\{",
        re.MULTILINE,
    )
    replacements = []

    for match in execute_pattern.finditer(class_content):
        body_start = class_content.find("{", match.start())
        body_end = find_matching_brace(class_content, body_start)
        if body_start == -1 or body_end == -1:
            continue

        method_body = class_content[body_start + 1:body_end]
        call_start = method_body.find("return client.call")
        if call_start == -1:
            continue

        call_end = find_call_end(method_body, call_start)
        if call_end == -1:
            continue

        if method_body[:call_start].strip() or method_body[call_end:].strip():
            continue

        call_text = method_body[call_start:call_end]
        call_info = parse_client_call(call_text)
        if not call_info:
            continue

        fallback_expression = parse_request_fallback(call_info["request"], match.group("param_name"))
        if not fallback_expression:
            continue

        method_indent = get_line_indent(class_content, match.start())
        replacements.append((
            match.start(),
            body_end + 1,
            build_execute_method(match.group("signature"), call_info, fallback_expression, method_indent),
        ))

    if not replacements:
        return class_content, False

    for start, end, replacement in reversed(replacements):
        class_content = class_content[:start] + replacement + class_content[end:]

    return class_content, True


def process_dart_content(content):
    changed = False

    for class_range in reversed(find_api_class_ranges(content)):
        class_content = content[class_range["start"]:class_range["end"] + 1]
        new_class_content, class_changed = replace_execute_methods(class_content)
        if not class_changed:
            continue

        content = content[:class_range["start"]] + new_class_content + content[class_range["end"] + 1:]
        changed = True

    return content, changed


def scan_and_process(root_dir, dry_run=False):
    changed_files = []
    skipped_files = []
    total_files = 0

    for current_dir, _, files in os.walk(root_dir):
        for file_name in files:
            if not file_name.endswith("_api.dart"):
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
            except Exception as error:
                print("[ERROR] %s: %s" % (file_path, error))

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
        description="扫描 *_api.dart，将 XxxApi.execute 改成 async 变量拆分写法。"
    )
    parser.add_argument("root_dir", help="需要扫描的根目录")
    parser.add_argument("--dry-run", action="store_true", help="只预览哪些文件会被修改，不真正写入")
    args = parser.parse_args()

    if not os.path.isdir(args.root_dir):
        print("目录不存在: %s" % args.root_dir)
        return

    scan_and_process(args.root_dir, dry_run=args.dry_run)


if __name__ == "__main__":
    main()
