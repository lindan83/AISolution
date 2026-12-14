#!/usr/bin/env python3
"""Python 3.10+: list only referenced Python modules inside this project.

No target module is imported or executed. All functions and conditional branches
are included; generated source strings and non-Python build tools are excluded.
Only project .py files are counted; standard-library and third-party imports are ignored.

Usage:
    python analyze_external_dependencies.py
    python analyze_external_dependencies.py --output reports/python_dependencies.txt \
        --json-output reports/python_dependencies.json
    python analyze_external_dependencies.py app_framework_1/app_builder.py --direct-only
"""
import argparse
import ast
import json
import tokenize
from collections import deque
from dataclasses import asdict, dataclass
from pathlib import Path


DEFAULT_TARGETS = (
    'app_framework_1/app_builder.py', 'app_framework_2/app_builder2.py', 'api_sdk/api_sdk_generator.py',
    'app_modules_integration_1/app_binding_assistant.py', 'app_modules_integration_1/app_binding_code_generator.py',
    'app_modules_integration_2/app_binding_assistant.py', 'app_modules_integration_2/app_binding_code_generator.py',
)


@dataclass(frozen=True)
class ImportReference:
    module: str
    members: tuple
    line: int
    kind: str
    scope: str
    conditional: bool


class ImportCollector(ast.NodeVisitor):
    def __init__(self, package):
        self.package = package
        self.references = []
        self.unresolved_dynamic_imports = []
        self.scopes = []
        self.conditional_depth = 0
        self.importlib_aliases = {'importlib'}
        self.import_function_aliases = set()

    def add(self, module, members, node, kind):
        self.references.append(ImportReference(module, tuple(members), node.lineno, kind,
            '.'.join(self.scopes) or '<module>', self.conditional_depth > 0))

    def visit_Import(self, node):
        for alias in node.names:
            self.add(alias.name, (), node, 'import')
            if alias.name == 'importlib':
                self.importlib_aliases.add(alias.asname or alias.name)

    def absolute_name(self, module, level):
        if not level:
            return module or ''
        parts = self.package.split('.') if self.package else []
        if level > len(parts):
            raise ValueError('relative import goes beyond the project package')
        return '.'.join(parts[:len(parts) - level + 1] + ([module] if module else []))

    def visit_ImportFrom(self, node):
        module = self.absolute_name(node.module, node.level)
        self.add(module, [alias.name for alias in node.names], node, 'from')
        if module == 'importlib':
            for alias in node.names:
                if alias.name == 'import_module':
                    self.import_function_aliases.add(alias.asname or alias.name)

    def scoped(self, node):
        self.scopes.append(node.name)
        self.generic_visit(node)
        self.scopes.pop()

    visit_FunctionDef = scoped
    visit_AsyncFunctionDef = scoped
    visit_ClassDef = scoped

    def conditional(self, node):
        self.conditional_depth += 1
        self.generic_visit(node)
        self.conditional_depth -= 1

    visit_If = conditional
    visit_IfExp = conditional
    visit_Try = conditional
    visit_TryStar = conditional
    visit_Match = conditional

    def visit_Call(self, node):
        func = node.func
        is_builtin = isinstance(func, ast.Name) and func.id == '__import__'
        is_importlib = ((isinstance(func, ast.Name) and func.id in self.import_function_aliases) or
            (isinstance(func, ast.Attribute) and func.attr == 'import_module' and
             isinstance(func.value, ast.Name) and func.value.id in self.importlib_aliases))
        if is_builtin or is_importlib:
            argument = node.args[0] if node.args else next(
                (item.value for item in node.keywords if item.arg == 'name'), None)
            if isinstance(argument, ast.Constant) and isinstance(argument.value, str):
                name = argument.value
                if name.startswith('.') and is_importlib:
                    package_arg = node.args[1] if len(node.args) > 1 else next(
                        (item.value for item in node.keywords if item.arg == 'package'), None)
                    if isinstance(package_arg, ast.Constant) and isinstance(package_arg.value, str):
                        parts = package_arg.value.split('.')
                        level = len(name) - len(name.lstrip('.'))
                        name = '.'.join(parts[:len(parts) - level + 1] + [name.lstrip('.')])
                    else:
                        name = ''
                if name:
                    self.add(name, (), node, 'dynamic_literal')
                else:
                    self.unresolved_dynamic_imports.append({'line': node.lineno, 'scope': '.'.join(self.scopes)})
            else:
                self.unresolved_dynamic_imports.append({'line': node.lineno, 'scope': '.'.join(self.scopes)})
        self.generic_visit(node)



class DependencyAnalyzer:
    def __init__(self, root):
        self.root = Path(root).resolve()
        self.cache = {}

    def local_path(self, module):
        if not module or any(not part.isidentifier() for part in module.split('.')):
            return None
        base = self.root.joinpath(*module.split('.'))
        for candidate in (base.with_suffix('.py'), base / '__init__.py', base):
            path = candidate.resolve()
            if not path.is_relative_to(self.root):
                continue
            if path.is_file() and path.suffix == '.py':
                return path
            if candidate == base and path.is_dir():
                return path  # Namespace directories resolve imports but are not counted.
        return None

    def scan(self, path):
        if path not in self.cache:
            relative = path.relative_to(self.root)
            package = '.'.join(relative.parent.parts)
            with tokenize.open(path) as source:
                tree = ast.parse(source.read(), filename=str(path))
            collector = ImportCollector(package)
            collector.visit(tree)
            self.cache[path] = collector
        return self.cache[path]

    def analyze(self, target, recursive=True):
        target = Path(target)
        target = (self.root / target).resolve() if not target.is_absolute() else target.resolve()
        if not target.is_relative_to(self.root) or not target.is_file() or target.suffix != '.py':
            raise ValueError(f'入口必须是项目根目录内存在的 Python 文件: {target}')
        pending = deque([target])
        visited = set()
        dependencies = {}
        warnings = []
        unresolved = []
        while pending:
            source = pending.popleft()
            if source in visited:
                continue
            visited.add(source)
            try:
                collector = self.scan(source)
            except (SyntaxError, ValueError, OSError, UnicodeError) as error:
                warnings.append({'file': str(source.relative_to(self.root)), 'error': str(error)})
                continue
            source_name = source.relative_to(self.root).as_posix()
            unresolved.extend(dict(item, file=source_name) for item in collector.unresolved_dynamic_imports)
            for ref in collector.references:
                local = self.local_path(ref.module)
                if local is None:
                    continue
                paths = [local]
                parts = ref.module.split('.')
                for i in range(1, len(parts)):
                    parent = self.local_path('.'.join(parts[:i]))
                    if parent is not None:
                        paths.append(parent)
                if local.is_dir() or local.name == '__init__.py':
                    paths.extend(path for member in ref.members if member != '*'
                                 for path in [self.local_path(ref.module + '.' + member)] if path is not None)
                for path in dict.fromkeys(paths):
                    if not path.is_file() or path == target:
                        continue
                    name = path.relative_to(self.root).as_posix()
                    info = dependencies.setdefault(name, {'path': name, 'direct': False, 'evidence': []})
                    info['direct'] |= source == target
                    info['evidence'].append(dict(asdict(ref), file=source_name, direct=source == target))
                    if recursive:
                        pending.append(path)
        modules = sorted(dependencies)
        direct = sorted(name for name, info in dependencies.items() if info['direct'])
        return {'target': target.relative_to(self.root).as_posix(),
                'directLocalModules': direct, 'directLocalModuleCount': len(direct),
                'localModules': modules, 'localModuleCount': len(modules),
                'dependencies': [dependencies[name] for name in modules],
                'scannedFiles': sorted(path.relative_to(self.root).as_posix() for path in visited),
                'unresolvedDynamicImports': unresolved, 'warnings': warnings}


def make_report(root, targets=DEFAULT_TARGETS, recursive=True):
    analyzer = DependencyAnalyzer(root)
    entries = [analyzer.analyze(target, recursive) for target in targets]
    modules = sorted({module for entry in entries for module in entry['localModules']})
    return {'schemaVersion': 2, 'projectRoot': str(analyzer.root),
            'recursive': recursive,
            'scope': 'Only referenced project .py files; all functions/branches; exclude each entry itself.',
            'entries': entries, 'allLocalModules': modules, 'allLocalModuleCount': len(modules)}


def format_report(report):
    mode = '递归扫描项目内模块' if report['recursive'] else '仅扫描入口文件'
    lines = ['项目内 Python 模块引用统计', '项目目录: ' + report['projectRoot'],
             '范围: ' + mode + '；包含函数内和条件分支的导入，不执行被分析脚本。',
             '仅统计项目内实际存在的 .py 文件，按路径去重，各入口不统计自身。']
    for entry in report['entries']:
        lines += ['', '[' + entry['target'] + ']',
                  f"直接引用 ({entry['directLocalModuleCount']}): " + (', '.join(entry['directLocalModules']) or '(无)'),
                  f"项目内引用合计 ({entry['localModuleCount']}):"]
        lines.extend('  ' + module for module in entry['localModules'])
        if not entry['localModules']:
            lines.append('  (无)')
        if entry['warnings']:
            lines.append('扫描警告: ' + json.dumps(entry['warnings'], ensure_ascii=False))
        if entry['unresolvedDynamicImports']:
            lines.append('无法静态确定的动态导入: ' + json.dumps(entry['unresolvedDynamicImports'], ensure_ascii=False))
    lines += ['', f"全部入口的项目内引用合集 ({report['allLocalModuleCount']}):"]
    lines.extend('  ' + module for module in report['allLocalModules'])
    return '\n'.join(lines) + '\n'


def write_output(path, content):
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(content, encoding='utf-8')


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument('targets', nargs='*', help='要分析的 Python 文件；默认分析五个生成入口')
    parser.add_argument('--root', type=Path, default=Path(__file__).resolve().parent, help='项目模块搜索根目录')
    parser.add_argument('--direct-only', action='store_true', help='只扫描入口，不递归项目内依赖')
    parser.add_argument('--output', type=Path, help='另存可读文本报告')
    parser.add_argument('--json-output', type=Path, help='另存完整 JSON 报告，包括来源文件/行号')
    args = parser.parse_args(argv)
    try:
        report = make_report(args.root, args.targets or DEFAULT_TARGETS,
                             not args.direct_only)
    except (ValueError, OSError) as error:
        parser.error(str(error))
    formatted = format_report(report)
    print(formatted, end='')
    if args.output:
        write_output(args.output, formatted)
    if args.json_output:
        write_output(args.json_output, json.dumps(report, ensure_ascii=False, indent=2) + '\n')
    return 1 if any(entry['warnings'] for entry in report['entries']) else 0


if __name__ == '__main__':
    raise SystemExit(main())
