# -*- coding: utf-8 -*-
import os
import re
import random
import argparse


def find_matching_brace(text, start_index, open_char, close_char):
    """
    从 start_index 开始查找匹配的闭合符号。
    start_index 必须指向 open_char。
    """
    depth = 0
    i = start_index

    while i < len(text):
        ch = text[i]

        if ch == open_char:
            depth += 1
        elif ch == close_char:
            depth -= 1
            if depth == 0:
                return i

        i += 1

    return -1


def split_top_level_items(body):
    """
    按顶层逗号拆分字段，避免误拆函数调用、Map、List 内部的逗号。
    """
    items = []
    start = 0
    depth_round = 0
    depth_square = 0
    depth_curly = 0
    in_string = False
    string_char = ''
    escape = False

    for i, ch in enumerate(body):
        if in_string:
            if escape:
                escape = False
            elif ch == '\\':
                escape = True
            elif ch == string_char:
                in_string = False
            continue

        if ch in ('"', "'"):
            in_string = True
            string_char = ch
            continue

        if ch == '(':
            depth_round += 1
        elif ch == ')':
            depth_round -= 1
        elif ch == '[':
            depth_square += 1
        elif ch == ']':
            depth_square -= 1
        elif ch == '{':
            depth_curly += 1
        elif ch == '}':
            depth_curly -= 1
        elif ch == ',':
            if depth_round == 0 and depth_square == 0 and depth_curly == 0:
                item = body[start:i]
                if item.strip():
                    items.append(item)
                start = i + 1

    last = body[start:]
    if last.strip():
        items.append(last)

    return items


def get_indent(item):
    """
    获取字段前面的缩进。
    """
    m = re.match(r'^(\s*)', item)
    if m:
        return m.group(1)
    return ''


def rebuild_items_randomly(items):
    """
    打乱字段顺序，并随机调整部分缩进，让输出更像“随机重组”。
    """
    if len(items) <= 1:
        return items

    clean_items = [item.strip() for item in items if item.strip()]
    random.shuffle(clean_items)

    base_indents = [
        '      ',
        '     ',
        '       ',
        '        ',
        ' ',
        '',
    ]

    result = []
    for item in clean_items:
        indent = random.choice(base_indents)
        result.append(indent + item)

    return result


def shuffle_return_map_in_function(func_text):
    """
    处理 toJson 中的 return { ... };
    """
    pattern = re.compile(r'return\s*\{')
    m = pattern.search(func_text)
    if not m:
        return func_text, False

    open_brace_index = func_text.find('{', m.start())
    close_brace_index = find_matching_brace(func_text, open_brace_index, '{', '}')
    if close_brace_index == -1:
        return func_text, False

    body = func_text[open_brace_index + 1:close_brace_index]
    items = split_top_level_items(body)

    if len(items) <= 1:
        return func_text, False

    new_items = rebuild_items_randomly(items)
    new_body = '\n' + ',\n'.join(new_items) + ',\n    '

    new_func_text = (
        func_text[:open_brace_index + 1]
        + new_body
        + func_text[close_brace_index:]
    )

    return new_func_text, True


def shuffle_constructor_args_in_from_json(func_text):
    """
    处理 fromJson 中的 return ClassName( ... );
    """
    pattern = re.compile(r'return\s+[A-Za-z_][A-Za-z0-9_]*\s*\(')
    m = pattern.search(func_text)
    if not m:
        return func_text, False

    open_paren_index = func_text.find('(', m.start())
    close_paren_index = find_matching_brace(func_text, open_paren_index, '(', ')')
    if close_paren_index == -1:
        return func_text, False

    body = func_text[open_paren_index + 1:close_paren_index]
    items = split_top_level_items(body)

    if len(items) <= 1:
        return func_text, False

    new_items = rebuild_items_randomly(items)
    new_body = '\n' + ',\n'.join(new_items) + ',\n    '

    new_func_text = (
        func_text[:open_paren_index + 1]
        + new_body
        + func_text[close_paren_index:]
    )

    return new_func_text, True


def find_function_block(text, function_name, start_pos=0):
    """
    查找指定函数名对应的函数体完整文本。
    返回: (func_start, func_end)
    """
    pattern = re.compile(r'\b' + re.escape(function_name) + r'\s*\([^)]*\)\s*\{')
    m = pattern.search(text, start_pos)
    if not m:
        return None

    open_brace_index = text.find('{', m.start())
    close_brace_index = find_matching_brace(text, open_brace_index, '{', '}')
    if close_brace_index == -1:
        return None

    return m.start(), close_brace_index + 1


def process_dart_content(content):
    """
    处理单个 Dart 文件内容。
    """
    changed = False

    for function_name in ('toJson', 'fromJson'):
        offset = 0

        while True:
            block = find_function_block(content, function_name, offset)
            if not block:
                break

            start, end = block
            func_text = content[start:end]

            if function_name == 'toJson':
                new_func_text, ok = shuffle_return_map_in_function(func_text)
            else:
                new_func_text, ok = shuffle_constructor_args_in_from_json(func_text)

            if ok:
                content = content[:start] + new_func_text + content[end:]
                changed = True
                offset = start + len(new_func_text)
            else:
                offset = end

    return content, changed


def process_dart_file(file_path, dry_run=False, backup=True):
    with open(file_path, 'r', encoding='utf-8') as f:
        old_content = f.read()

    new_content, changed = process_dart_content(old_content)

    if not changed:
        return False

    if dry_run:
        print('[DRY-RUN] would change:', file_path)
        return True

    if backup:
        backup_path = file_path + '.bak'
        with open(backup_path, 'w', encoding='utf-8') as f:
            f.write(old_content)

    with open(file_path, 'w', encoding='utf-8') as f:
        f.write(new_content)

    print('[CHANGED]', file_path)
    return True


def process_directory(root_dir, dry_run=False, backup=True):
    total = 0
    changed_count = 0

    for current_dir, _, files in os.walk(root_dir):
        for filename in files:
            if not filename.endswith('.dart'):
                continue

            total += 1
            file_path = os.path.join(current_dir, filename)

            try:
                if process_dart_file(file_path, dry_run=dry_run, backup=backup):
                    changed_count += 1
            except Exception as e:
                print('[ERROR]', file_path, e)

    print('Done. dart files:', total, 'changed:', changed_count)


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument('dir', help='Dart source root directory')
    parser.add_argument('--dry-run', action='store_true', help='Only preview changed files')
    parser.add_argument('--no-backup', action='store_true', help='Do not create .bak backup files')
    args = parser.parse_args()

    process_directory(
        args.dir,
        dry_run=args.dry_run,
        backup=not args.no_backup,
    )


if __name__ == '__main__':
    main()