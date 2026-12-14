"""Framework helpers for UI generation, source contracts and build repair."""

# Support direct execution while keeping every project import package-local.
if __package__ in (None, ''):
    import sys as _package_sys
    from pathlib import Path as _PackagePath
    _package_sys.path.insert(0, str(_PackagePath(__file__).resolve().parent.parent))
    __package__ = 'app_framework_2'
    _package_sys.modules.setdefault(__package__ + '.' + _PackagePath(__file__).stem,
                                    _package_sys.modules[__name__])

import copy
import hashlib
import json
import logging
from .log_utils import log_error
import math
import random
import re
import threading
import time
import uuid
from concurrent.futures import ThreadPoolExecutor, as_completed
from datetime import datetime, timezone
from email.utils import parsedate_to_datetime
from html.parser import HTMLParser
from pathlib import Path, PurePosixPath
from queue import Empty, Queue

from .kotlin_source import (
    await_evidence,
    callback_references,
    functions as kotlin_functions,
    model_receiver_writes,
    otp_scene_source_type,
    require_writable_operation_member,
    reachable_model_methods as builder2_reachable_model_methods,
    typed_receiver_overloads,
    validate_kyc_submit_receivers,
)

builder2_kotlin_functions = kotlin_functions
from .compose_lifecycle_contracts import RULES as COMPOSE_CONTENT_ENTRY_RULES


# Builder2 编译修复策略：共享事务入口显式启用，其他调用方保持原策略。

def _repair_without_comments(source, *, mask_literals=False, dart=False):
    """Blank comments, preserving literals and line positions for the lexical guard."""
    result = list(source)
    pos = 0
    while pos < len(source):
        start = pos
        if source.startswith('//', pos):
            end = source.find('\n', pos)
            pos = len(source) if end < 0 else end
        elif source.startswith('/*', pos):
            depth = 1
            pos += 2
            while pos < len(source) and depth:
                if source.startswith('/*', pos):
                    depth += 1
                    pos += 2
                elif source.startswith('*/', pos):
                    depth -= 1
                    pos += 2
                else:
                    pos += 1
        elif source[pos] in ('"', "'"):
            quote = source[pos]
            delimiter = quote * 3 if source.startswith(quote * 3, pos) else quote
            raw = dart and pos > 0 and source[pos - 1] == 'r' and (pos < 2 or not re.match(r'\w', source[pos - 2]))
            pos += len(delimiter)
            while pos < len(source):
                if not raw and len(delimiter) == 1 and source[pos] == '\\':
                    pos += 2
                elif source.startswith(delimiter, pos):
                    pos += len(delimiter)
                    break
                else:
                    pos += 1
            if not mask_literals:
                continue
        else:
            pos += 1
            continue
        for index in range(start, pos):
            if source[index] != '\n':
                result[index] = ' '
    return ''.join(result)


def builder2_without_kotlin_comments(source):
    """Keep nested string-template literals while removing actual Kotlin comments."""
    spans=[];length=len(source)
    def comment_end(start):
        if source.startswith('//',start):
            end=source.find('\n',start+2)
            end=length if end<0 else end
        else:
            depth,pos=1,start+2
            while pos<length and depth:
                if source.startswith('/*',pos):depth+=1;pos+=2
                elif source.startswith('*/',pos):depth-=1;pos+=2
                else:pos+=1
            end=pos
        spans.append((start,end));return end
    def literal_end(start):
        raw=source.startswith('"""',start);quote='"""' if raw else source[start]
        pos=start+len(quote)
        while pos<length:
            if not raw and source[pos]=='\\':pos+=2
            elif quote!="'" and source.startswith('${',pos):pos=template_end(pos+1)
            elif source.startswith(quote,pos):return pos+len(quote)
            else:pos+=1
        return length
    def template_end(start):
        depth,pos=1,start+1
        while pos<length:
            if source.startswith(('//','/*'),pos):pos=comment_end(pos)
            elif source[pos] in ('"',"'"):pos=literal_end(pos)
            elif source[pos]=='`':
                end=source.find('`',pos+1);pos=length if end<0 else end+1
            else:
                depth+=(source[pos]=='{')-(source[pos]=='}');pos+=1
                if not depth:return pos
        return length
    pos=0
    while pos<length:
        if source.startswith(('//','/*'),pos):pos=comment_end(pos)
        elif source[pos] in ('"',"'"):pos=literal_end(pos)
        else:pos+=1
    result=list(source)
    for start,end in spans:
        for index in range(start,min(end,length)):
            if result[index] not in '\r\n':result[index]=' '
    return ''.join(result)








def builder2_safe_source_files(files):
    """Remove identical duplicate imports only; no guessed fields, routes or defaults."""
    result = []
    for item in files:
        item = dict(item)
        if (str(item.get('path', '')).endswith(('.kt', '.java', '.dart'))
                and not str(item['path']).endswith('.g.dart')):
            source = item['content']
            dart = str(item['path']).endswith('.dart')
            visible = _repair_without_comments(source, mask_literals=True, dart=dart)
            seen = set()
            spans = []
            # Dart keys must include the original URI/prefix/show/hide/conditional parts.
            pattern = (r'(?m)^[ \t]*import[ \t]+[^\n;]+;[ \t]*$' if dart else
                       r'(?m)^[ \t]*import[ \t]+[^\n;]+;?[ \t]*$')
            for match in re.finditer(pattern, visible):
                key = source[match.start():match.end()].strip()
                if key in seen:
                    spans.append(match.span())
                seen.add(key)
            for start, end in reversed(spans):
                source = source[:start] + source[end:]
            item['content'] = source
        result.append(item)
    return result


def builder2_compile_imports(files, errors):
    """Remove the known inaccessible Compose import only when diagnosed by Kotlin."""
    affected = {Path(e.get('file', '')).resolve() for e in errors
                if 'internal' in str(e.get('message', '')) and 'weight' in str(e.get('message', ''))}
    result = builder2_safe_source_files(files)
    for item in result:
        if Path(item['path']).resolve() in affected:
            item['content'] = re.sub(r'(?m)^[ \t]*import[ \t]+androidx\.compose\.foundation\.layout\.weight[ \t]*\n?', '', item['content'])
    return result


def write_builder2_android_files(config, files):
    """Write canonical paths; never nest resource/build files under java/."""
    if getattr(config, 'platform', None) == 'android':
        from .android_phone_input import normalize_android_phone_files
        files = normalize_android_phone_files(files)
    from .agp9_kotlin import normalize_agp9_files
    files = normalize_agp9_files(files)
    from .common_utils import clean_markdown
    from .compose_utils import resolve_android_code_path
    from .native_kyc_catalog import is_native_kyc_file
    from .native_business_ports import is_native_business_file
    pending = {}
    def collect(items):
        for item in items:
            if isinstance(item, list):
                collect(item)
                continue
            name, content = safe_path(item['path']), item['content']
            if not (is_native_kyc_file(name, content) or is_native_business_file(name, content)):
                content = clean_markdown(content)
            if name in {'ui_binding_manifest.json', 'screens_manifest.json'}:
                path = Path(config.app_output_dir) / name
            elif name.startswith('res/'):
                path = Path(config.project_dir) / 'app/src/main' / name
            elif name.startswith('src/main/'):
                path = Path(config.project_dir) / 'app' / name
            elif name.endswith(('.kt', '.java')) and not name.startswith('app/src/main/'):
                path = resolve_android_code_path(config, name, content)
            else:
                path = Path(config.project_dir) / name
            # app_name belongs to the requested config and base strings.xml.
            base_strings = Path(config.project_dir) / 'app/src/main/res/values/strings.xml'
            if (path.parent == base_strings.parent and path.suffix == '.xml' and path.name != 'strings.xml'
                    and base_strings.is_file() and re.search(r'<string\b[^>]*\bname=["\x27]app_name["\x27]', base_strings.read_text(encoding='utf-8'))):
                content = re.sub(r'<string\b(?=[^>]*\bname=["\x27]app_name["\x27])[^>]*>[\s\S]*?</string>', '', content)
            if path in pending and pending[path] != content:
                raise ValueError(f'Conflicting generated output paths: {path}')
            pending[path] = content
    collect(files)
    for path, content in pending.items():
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(content, encoding='utf-8')
    if getattr(config, 'appname', None) is not None:
        from .android_app_identity import ensure_android_app_name
        ensure_android_app_name(config)


def _gradle_identity_source(source, config):
    """Set the two Android identities in their Gradle DSL scopes."""
    from .compose_utils import _compose_vm_close

    masked = _repair_without_comments(source, mask_literals=True)

    def direct_matches(pattern, start, end):
        scope = masked[start:end]
        return [match for match in re.finditer(pattern, scope)
                if scope.count('{', 0, match.start()) == scope.count('}', 0, match.start())]

    def named_block(name, start, end, *, spelling=None):
        matches = direct_matches(r'(?<![\w.])' + (spelling or name) + r'\s*\{', start, end)
        if len(matches) != 1:
            raise ValueError(f'Expected one Gradle {name} block')
        opening = start + matches[0].end() - 1
        return opening + 1, _compose_vm_close(masked, opening)

    android = named_block(
        'android', 0, len(masked),
        spelling=r'(?:android|extensions\s*\.\s*configure\s*<\s*(?:com\.android\.build\.api\.dsl\.)?ApplicationExtension\s*>)',
    )
    defaults = named_block('defaultConfig', *android)
    changes = []
    for field, value, (start, end), indent in (
            ('namespace', config.namespace, android, '    '),
            ('applicationId', config.packagename, defaults, '        ')):
        declarations = direct_matches(r'(?m)(?:^|(?<=[;{]))[ \t]*' + field + r'\b', start, end)
        if not declarations:
            changes.append((start, start, f'\n{indent}{field} = {json.dumps(value)}\n'))
            continue
        if len(declarations) != 1:
            raise ValueError(f'Expected only one Gradle {field} declaration in its scope')
        tail = start + declarations[0].end()
        literal_or_ref = r'(?P<value>"[^"\\\r\n]*"|\'[^\'\\\r\n]*\'|[A-Za-z_]\w*(?:\.\w+)*)'
        expression = re.match(r'[ \t]*(?:(?P<assign>=)\s*|(?P<call>\()\s*|[ \t]+)' + literal_or_ref, source[tail:end])
        if not expression:
            raise ValueError(f'Unsupported Gradle {field} declaration')
        remainder = source[tail + expression.end():end]
        if expression['call']:
            closing = re.match(r'\s*\)', remainder)
            if not closing:
                raise ValueError(f'Unsupported Gradle {field} expression')
            remainder = remainder[closing.end():]
        if not re.match(r'[ \t]*(?:[;\r\n]|//|/\*|$)', remainder):
            raise ValueError(f'Unsupported Gradle {field} expression')
        current = expression['value']
        if current not in {f'"{value}"', f"'{value}'"}:
            changes.append((tail + expression.start('value'), tail + expression.end('value'), json.dumps(value)))
    for start, end, value in sorted(changes, reverse=True):
        source = source[:start] + value + source[end:]
    return source


def _app_gradle_paths(platform):
    prefix = 'android/app' if platform == 'flutter' else 'app'
    return [f'{prefix}/build.gradle.kts', f'{prefix}/build.gradle']


def enforce_builder2_gradle_identity(config, *, validate_only=False):
    """Reapply CLI configuration after generated or cached files replace the skeleton."""
    project = Path(config.project_dir)
    scripts = [project / path for path in _app_gradle_paths(config.platform) if (project / path).is_file()]
    if not scripts:
        raise ValueError(f'Android app Gradle script is missing in {project}')
    changes = []
    for script in scripts:
        source = script.read_text(encoding='utf-8')
        try:
            normalized = _gradle_identity_source(source, config)
            if config.platform == 'flutter' and script.suffix == '.kts':
                from .flutter_utils import normalize_flutter_android_namespace_block
                normalized = normalize_flutter_android_namespace_block(normalized)
        except ValueError as error:
            raise ValueError(f'{script}: {error}') from error
        if normalized != source:
            changes.append((script, normalized))
    if changes and validate_only:
        raise ValueError(f'Android Gradle identity or Flutter launcher configuration differs in {changes[0][0]}: '
                         f'expected namespace={config.namespace}, applicationId={config.packagename}')
    for script, normalized in changes:
        script.write_text(normalized, encoding='utf-8')


def ensure_android_refresh_dependency(config, navigation):
    """Supply the official Android Views dependency when the UI uses SwipeRefreshLayout."""
    if config.platform != 'android' or not navigation.get('refreshPages'):
        return
    for relative in _app_gradle_paths(config.platform):
        script = Path(config.project_dir) / relative
        if not script.is_file():
            continue
        source = script.read_text(encoding='utf-8')
        if not re.search(r'swiperefreshlayout|libs\.[\w.]*swipe[.\w]*refresh', source, re.IGNORECASE):
            script.write_text(source.rstrip() + '''

dependencies {
    implementation("androidx.swiperefreshlayout:swiperefreshlayout:1.1.0")
}
''', encoding='utf-8')




class Builder2BuildRepairPolicy:
    """Repair project inputs and validate candidates with the actual build gates."""
    name = 'builder2-project-wide-build-repair-v2'
    allow_all_project_files = True

    def __init__(self, config=None):
        self.config = config

    def main_container_navigation(self):
        design = getattr(self.config, 'interaction_design', None)
        if not design or not design.get('mainContainer'):
            return {}
        return {'mainContainer': design['mainContainer']}

    def extra_instructions(self):
        from .main_container import main_container_prompt
        if self.config is None:
            return ''
        instructions = main_container_prompt(self.main_container_navigation(), self.config.platform)
        from .agp9_kotlin import RULES
        instructions += RULES
        from .kyc_exit_navigation import RULES as KYC_EXIT_RULES
        instructions += KYC_EXIT_RULES
        instructions += '\nPreserve framework-owned @string/app_name with the configured appname. Keep other UI strings when editing resources.'
        if getattr(self.config, 'technical_baseline', None):
            from .technical_baselines import platform_requirements
            instructions += '\n' + platform_requirements(self.config.platform)
        if self.config.platform == 'android':
            from .android_ui_rules import ANDROID_THEME_RULES
            from .android_runtime_wiring import ANDROID_RUNTIME_RULES
            instructions += ANDROID_THEME_RULES + ANDROID_RUNTIME_RULES
            from .android_phone_input import ANDROID_PHONE_INPUT_RULES
            instructions += ANDROID_PHONE_INPUT_RULES
            if namespace := getattr(self.config, 'namespace', None):
                from .android_wheel import wheel_prompt
                instructions += wheel_prompt(namespace)
        return instructions

    def candidate_diagnostics(self, candidate, source_root, errors):
        source_root, candidate = Path(source_root).resolve(), Path(candidate).resolve()
        result = []
        for error in errors:
            item = dict(error)
            if item.get('file'):
                path = Path(item['file'])
                path = path if path.is_absolute() else source_root / path
                try:
                    relative = path.resolve().relative_to(source_root)
                except ValueError:
                    continue  # Never repair an external source by a matching basename.
                item['file'] = str(candidate / relative)
            result.append(item)
        return result

    def normalize_diagnostics(self, errors, root):
        root = Path(root).resolve()
        aliases = {str(root), str(root).replace('/private/var/', '/var/')}
        if str(root).startswith('/var/'):
            aliases.add('/private' + str(root))
        result = []
        for error in errors:
            item = dict(error)
            filename = item.get('file')
            if filename:
                path = Path(filename)
                path = path if path.is_absolute() else root / path
                try:
                    item['file'] = '<project>/' + path.resolve().relative_to(root).as_posix()
                except ValueError:
                    item['file'] = str(path.resolve())
            for key, value in list(item.items()):
                if isinstance(value, str):
                    for alias in sorted(aliases, key=len, reverse=True):
                        value = value.replace(alias, '<project>')
                    item[key] = value
            result.append(item)
        return sorted(result, key=lambda item: json.dumps(item, sort_keys=True))

    def prepare(self, candidate, package_name, errors):
        files = [{'path': str(path), 'content': path.read_text(encoding='utf-8')}
                 for root in ('app/src/main/java', 'app/src/main/kotlin', 'lib')
                 for path in (Path(candidate) / root).rglob('*')
                 if path.is_file() and path.suffix in {'.kt', '.java', '.dart'} and not path.name.endswith('.g.dart')]
        fixes = []
        for old, new in zip(files, builder2_compile_imports(files, errors)):
            if old['content'] != new['content']:
                Path(new['path']).write_text(new['content'], encoding='utf-8')
                fixes.append({'level': 1, 'file': new['path'], 'category': 'compiler_proven_imports'})
        return fixes

    def can_prepare(self, errors):
        return any(error.get('file') for error in errors)

    def patch_rejections(self, before, after):
        from .flutter_business_ports import is_business_port_file
        from .native_business_ports import is_native_business_file
        from .flutter_local_catalogs import CATALOG_PATH, CONTRACT_PATH, authored_kyc_conflicts, is_framework_kyc_file
        from .native_kyc_catalog import is_native_kyc_file, native_kyc_conflicts
        from pathlib import PurePosixPath
        issues = []
        for name in set(before) | set(after):
            normalized = name.replace('\\', '/')
            path = PurePosixPath(normalized)
            if path.is_absolute() or '..' in path.parts or not path.parts or re.match(r'^[A-Za-z]:', normalized):
                issues.append('path outside project: ' + name)
            original = before.get(name)
            if original is not None and original != after.get(name):
                source = original.decode('utf-8', errors='replace')
                if is_business_port_file(name, source) or is_native_business_file(name, source):
                    issues.append('repair changed builder-owned business port: ' + name)
        native = {name for name, data in before.items()
                  if name.endswith(('.kt', '.java')) and is_native_kyc_file(name, data.decode('utf-8', errors='replace'))}
        for name in sorted(native):
            if before[name] != after.get(name):
                issues.append('repair changed builder-owned native KYC source: ' + name)
        if native:
            edited = [{'path': path, 'content': source.decode('utf-8', errors='replace')}
                      for path, source in after.items() if path.endswith(('.kt', '.java'))
                      and path not in native and source != before.get(path)]
            issues.extend(f'repair {reason}: {path}' for path, reason in native_kyc_conflicts(edited).items())
        for path in (CONTRACT_PATH, CATALOG_PATH):
            original = before.get(path)
            if (original is not None and original != after.get(path)
                    and is_framework_kyc_file(path, original.decode('utf-8', errors='replace'))):
                issues.append('repair changed builder-owned Flutter KYC source: ' + path)
        if CONTRACT_PATH in before and is_framework_kyc_file(
            CONTRACT_PATH, before[CONTRACT_PATH].decode('utf-8', errors='replace')
        ):
            edited = [{'path': path, 'content': source.decode('utf-8', errors='replace')}
                      for path, source in after.items() if path.endswith('.dart')
                      and path not in (CONTRACT_PATH, CATALOG_PATH) and source != before.get(path)]
            issues.extend(f'repair {reason}: {path}' for path, reason in authored_kyc_conflicts(edited).items())
        if self.config is not None:
            if self.config.platform == 'android':
                from .kyc_exit_navigation import validate_kyc_exit_navigation
                design = getattr(self.config, 'interaction_design', None)
                if design:
                    from .interaction_inputs import navigation_from_document
                    kyc_navigation = navigation_from_document(design)
                    triggers = {trigger for action in kyc_navigation.get('actions', []) if action.get('kycExit')
                                for trigger in action.get('triggerElementIds', [])}
                    has_kyc_source = any(any(trigger in data.decode('utf-8', errors='replace') for trigger in triggers)
                                         or '@builder2-local-navigation' in data.decode('utf-8', errors='replace')
                                         for data in before.values())
                    try:
                        if has_kyc_source:
                            validate_kyc_exit_navigation([{'path': path, 'content': data.decode('utf-8', errors='replace')}
                                                         for path, data in after.items()],
                                                        kyc_navigation, self.config.platform)
                    except ValueError as error:
                        issues.append(str(error))
                from .fragment_lifecycle import validate_fragment_lifecycle, attachment_file
                try:
                    validate_fragment_lifecycle([{'path': path, 'content': data.decode('utf-8', errors='replace')}
                                                 for path, data in after.items() if path.endswith('.kt')])
                except ValueError as error:
                    issues.append(str(error))
                if namespace := getattr(self.config, 'namespace', None):
                    owned = attachment_file(namespace)
                    if owned['path'] in before and after.get(owned['path']) != before[owned['path']]:
                        issues.append('repair changed framework-owned Fragment attachment helper')
            from .agp9_kotlin import validate_agp9_files
            try:
                validate_agp9_files([{'path': path, 'content': data.decode('utf-8', errors='replace')}
                                    for path, data in after.items()])
            except ValueError as error:
                issues.append(str(error))
            if self.config.platform in ('android', 'compose') and getattr(self.config, 'appname', None) is not None:
                from .android_app_identity import validate_app_name_files
                import xml.etree.ElementTree as ET
                try:
                    validate_app_name_files([{'path': path, 'content': data.decode('utf-8', errors='replace')}
                                             for path, data in after.items() if path.endswith('.xml')], self.config.appname)
                except (ValueError, ET.ParseError) as error:
                    issues.append(str(error))
            if getattr(self.config, 'technical_baseline', None):
                from .technical_baselines import validate_baseline_files
                try:
                    validate_baseline_files(self.config.platform,
                        [{'path': path, 'content': data.decode('utf-8', errors='replace')}
                         for path, data in after.items()])
                except ValueError as error:
                    issues.append(str(error))
            if self.config.platform == 'android':
                from .android_ui_rules import validate_android_theme_sources
                from .android_runtime_wiring import validate_android_runtime_application
                from .android_wheel import same_wheel_source
                xml = [{'path': path, 'content': data.decode('utf-8', errors='replace')}
                       for path, data in after.items() if path.endswith('.xml')]
                had_themes = any(path.endswith('/themes.xml') for path in before)
                try:
                    validate_android_theme_sources(xml, require_theme=had_themes)
                except ValueError as error:
                    issues.append('repair violated Android theme contract: ' + str(error))
                sources = [{'path': path, 'content': data.decode('utf-8', errors='replace')}
                           for path, data in after.items() if path.endswith(('.kt', '.java', '.xml'))]
                from .android_phone_input import validate_android_phone_lifecycle
                for source in sources:
                    if source['path'].endswith('.kt'):
                        try:
                            validate_android_phone_lifecycle(source['content'])
                        except ValueError as error:
                            issues.append('repair broke Android phone lifecycle: ' + source['path'] + ': ' + str(error))
                try:
                    validate_android_runtime_application(sources)
                except ValueError as error:
                    issues.append('repair removed active Android navigation wiring: ' + str(error))
                for path in before:
                    if (path.endswith('/builder2/Builder2WheelScrollView.java')
                            and not same_wheel_source(before[path], after.get(path))):
                        issues.append('repair changed builder-owned wheel selector: ' + path)
                if namespace := getattr(self.config, 'namespace', None):
                    from .android_wheel import validate_wheel_sources
                    kyc = (getattr(self.config, 'interaction_design', None) or {}).get('kycFormData', {})
                    try:
                        validate_wheel_sources(sources, namespace,
                                               required=bool(kyc.get('choiceFields') or kyc.get('birthYearFields')))
                    except ValueError as error:
                        issues.append('repair violated KYC wheel contract: ' + str(error))
            from .main_container import validate_main_container_sources
            try:
                validate_main_container_sources(
                    [{'path': path, 'content': data.decode('utf-8', errors='replace')}
                     for path, data in after.items() if path.endswith(('.kt', '.java', '.dart', '.xml'))],
                    self.main_container_navigation(), self.config.platform,
                )
            except ValueError as error:
                issues.append('repair violated shared main container: ' + str(error))
            for path in _app_gradle_paths(self.config.platform):
                if path in before and path not in after:
                    issues.append('repair removed Android app Gradle script: ' + path)
                elif path in after and before.get(path) != after[path]:
                    try:
                        source = after[path].decode('utf-8')
                        if _gradle_identity_source(source, self.config) != source:
                            issues.append('repair changed CLI-configured Android Gradle identity: ' + path)
                    except (UnicodeError, ValueError) as error:
                        issues.append(f'{path}: {error}')
        return issues


# 请求调度、Compose 导航与路由常量

# 并行请求与重试

def retry_details(error):
    response = getattr(error, 'response', None)
    status = getattr(error, 'status_code', None) or getattr(response, 'status_code', None) or getattr(error, 'code', None)
    message = str(error).lower()
    limited = status == 429 or bool(re.search(r'\b429\b|rate.?limit|too many requests|quota', message))
    transient = status in {408, 500, 502, 503, 504} or any(term in message for term in (
        'timeout', 'timed out', 'connection reset', 'connection error', 'temporarily unavailable', '502', '503', '504'))
    headers = getattr(response, 'headers', None) or getattr(error, 'headers', None) or {}
    raw = headers.get('retry-after') or headers.get('Retry-After') or getattr(error, 'retry_after', None)
    delay = None
    if raw is not None:
        try:
            delay = max(0.0, float(raw))
        except (ValueError, TypeError):
            try:
                date = parsedate_to_datetime(str(raw))
                if date.tzinfo is None:
                    date = date.replace(tzinfo=timezone.utc)
                delay = max(0.0, (date - datetime.now(timezone.utc)).total_seconds())
            except (ValueError, TypeError, OverflowError):
                pass
    return limited, limited or transient, delay


class Builder2ObservedProvider:
    """Observe only builder2-marked requests; delegate transport and retry policy unchanged."""
    def __init__(self, provider):
        self.provider = provider

    def __getattr__(self, name):
        return getattr(self.provider, name)

    def generate(self, req):
        metrics = getattr(req, 'builder2_metrics', None)
        if metrics is None:
            return self.provider.generate(req)
        started = time.monotonic()
        previous = metrics['attempts'][-1]['endedAt'] if metrics['attempts'] else metrics['submittedAt']
        attempt = {'startedAt': started, 'startedAtTime': datetime.now().astimezone().isoformat(),
                   'waitSeconds': started-previous, 'status': 'running'}
        metrics['attempts'].append(attempt)
        try:
            result = self.provider.generate(req)
            attempt.update(status='passed', outputChars=len(result) if isinstance(result, str) else 0)
            return result
        except Exception as error:
            limited, _, _ = retry_details(error)
            attempt.update(status='failed', errorType=type(error).__name__, rateLimited=limited)
            raise
        finally:
            attempt.update(endedAt=time.monotonic(), endedAtTime=datetime.now().astimezone().isoformat(),
                           durationSeconds=time.monotonic()-started)


class Builder2ParallelScheduler:
    """Bounded workers with a shared request-start gate and rate-limit cooldown."""
    def __init__(self, provider, workers=3, qps=0.5, max_attempts=8, timeout_seconds=600):
        from .log_utils import log
        if workers < 1 or not math.isfinite(qps) or qps <= 0 or max_attempts < 1 or timeout_seconds <= 0:
            raise ValueError('workers, qps, attempts and timeout must be positive')
        self.provider = provider if isinstance(provider, Builder2ObservedProvider) else Builder2ObservedProvider(provider)
        self.workers = workers
        self.interval = 1 / qps
        self.max_attempts = max_attempts
        self.timeout_seconds = timeout_seconds
        self.queue = Queue()
        self.closed = threading.Event()
        self.lock = threading.RLock()
        self.next_start = 0.0
        self.cooldown_until = 0.0
        self.active = set()
        self.threads = [threading.Thread(target=self._worker, daemon=True, name=f'builder2-llm-{i+1}')
                        for i in range(workers)]
        for thread in self.threads:
            thread.start()
        log(f'Builder2 parallel requests: workers={workers} qps={qps} max_attempts={max_attempts}')

    def submit(self, req, cb, name=''):
        with self.lock:
            if self.closed.is_set():
                raise RuntimeError('Builder2 request scheduler is closed')
            self.queue.put((req, cb, name))

    def _acquire(self, req):
        while not self.closed.is_set() and not req.is_inactive():
            with self.lock:
                now = time.monotonic()
                delay = max(self.next_start, self.cooldown_until) - now
                if delay <= 0:
                    self.next_start = now + self.interval
                    return True
            remaining = req.remaining_timeout()
            self.closed.wait(min(delay, 0.1, remaining if remaining is not None else delay))
        return False

    def _pause(self, req, seconds):
        end = time.monotonic() + seconds
        while not self.closed.is_set() and not req.is_inactive():
            delay = end - time.monotonic()
            if delay <= 0:
                return
            remaining = req.remaining_timeout()
            self.closed.wait(min(delay, 0.1, remaining if remaining is not None else delay))

    def _execute(self, req, name):
        # Analysis requests previously had no transport deadline. In parallel mode,
        # start their deadline when a worker takes ownership, not while queued.
        from .log_utils import log
        if req.deadline is None:
            req.deadline = time.monotonic() + self.timeout_seconds
        for attempt in range(self.max_attempts):
            if not self._acquire(req):
                req.error = TimeoutError(f'Request cancelled/deadline expired: {name}')
                return None
            try:
                result = self.provider.generate(req)
                if req.is_inactive():
                    req.error = TimeoutError(f'Request deadline expired: {name}')
                    return None
                req.error = None
                return result
            except Exception as error:
                req.error = error
                limited, retryable, retry_after = retry_details(error)
                if not retryable or attempt + 1 == self.max_attempts or req.is_inactive():
                    return None
                delay = max(min(30, 2 ** attempt) + random.random(), retry_after or 0)
                if limited:
                    with self.lock:
                        self.cooldown_until = max(self.cooldown_until, time.monotonic() + delay)
                log(f'Builder2 retry: task={name} attempt={attempt+1}/{self.max_attempts} '
                    f'rate_limited={limited} wait_s={delay:.2f} error={error}', logging.WARNING)
                self._pause(req, delay)
        return None

    def _worker(self):
        from .log_utils import log
        while not self.closed.is_set():
            try:
                req, cb, name = self.queue.get(timeout=0.1)
            except Empty:
                continue
            with self.lock:
                self.active.add(req)
                if self.closed.is_set():
                    req.cancelled.set()
            try:
                result = self._execute(req, name)
                try:
                    cb(result)
                except Exception as error:
                    log(f'Builder2 callback failed: task={name} error={error}', logging.ERROR)
            finally:
                with self.lock:
                    self.active.discard(req)
                self.queue.task_done()

    def close(self):
        from .log_utils import log
        with self.lock:
            self.closed.set()
            for req in self.active:
                req.cancelled.set()
        while True:
            try:
                req, cb, name = self.queue.get_nowait()
            except Empty:
                break
            req.cancelled.set()
            req.error = TimeoutError(f'Request scheduler closed: {name}')
            try:
                cb(None)
            except Exception as error:
                log(f'Builder2 callback failed: task={name} error={error}', logging.ERROR)
            finally:
                self.queue.task_done()


# Compose 导航校验与宿主生成

def _navigation_classes(code):
    from .compose_utils import _compose_vm_close, _compose_vm_mask
    masked = _compose_vm_mask(code)
    result = []
    for match in re.finditer(r'\bclass\s+([A-Za-z_]\w*)', masked):
        pos = match.end()
        while pos < len(masked) and masked[pos].isspace():
            pos += 1
        constructor = ''
        if pos < len(masked) and masked[pos] == '(':
            end = _compose_vm_close(masked, pos)
            constructor = code[pos+1:end]
            pos = end + 1
        # A bodyless class ends before the next declaration.
        body = re.match(r'\s*(?::[^\n{]+)?\s*(\{)', masked[pos:])
        if body:
            opening = pos + body.start(1)
            closing = _compose_vm_close(masked, opening)
            result.append(dict(name=match[1], start=opening, end=closing,
                depth=masked[:opening].count('{')-masked[:opening].count('}'),
                constructor=constructor, body=code[opening+1:closing]))
        else:
            result.append(dict(name=match[1], start=None, end=None, constructor=constructor, body=''))
    return result


def _functions(files):
    from .compose_utils import _compose_vm_arguments, _compose_vm_close, _compose_vm_mask
    functions = []
    for item in files:
        code = item.get('content', '')
        if not item.get('path', '').endswith('.kt'):
            continue
        masked = _compose_vm_mask(code)
        package = re.search(r'(?m)^\s*package\s+([\w.]+)', masked)
        package = package[1] if package else ''
        imports = {alias or target.rsplit('.', 1)[-1]: target for target, alias in
                   re.findall(r'(?m)^\s*import\s+([\w.]+)(?:\s+as\s+(\w+))?\s*$', masked)}
        classes = _navigation_classes(code)
        for match in re.finditer(r'@(?:androidx\.compose\.runtime\.)?Composable\s+(?:(public|internal|private)\s+)?fun\s+(\w+)\s*\(', masked):
            prefix = masked[:match.start()]
            containers = [c for c in classes if c['start'] is not None and c['start'] < match.start() < c['end']]
            container = max(containers, key=lambda c:c['start']) if containers else None
            expected_depth = container['depth'] + 1 if container else 0
            if prefix.count('{') - prefix.count('}') != expected_depth:
                continue
            opening = masked.index('(', match.start())
            closing = _compose_vm_close(masked, opening)
            block = re.match(r'\s*(?::\s*(?:kotlin\.)?Unit\s*)?(\{)', masked[closing + 1:])
            if not block:
                continue
            start = closing + 1 + block.start(1)
            end = _compose_vm_close(masked, start)
            parameters = []
            parameter_types = {}
            for text in _compose_vm_arguments(code, opening, closing):
                declaration = _compose_vm_mask(text)
                name = declaration.split(':', 1)[0].strip()
                parameters.append((name, '=' in declaration))
                parameter_types[name] = declaration.split(':', 1)[1] if ':' in declaration else ''
            class_name = container['name'] if container else None
            functions.append(dict(name=match[2], qualified=package+'.'+(class_name+'.' if class_name else '')+match[2], package=package,
                owner_class=class_name, class_body=container['body'] if container else '',
                private=match[1]=='private', path=item['path'], imports=imports, parameters=parameters, parameter_types=parameter_types,
                body=code[start+1:end], masked=masked[start+1:end]))
    return functions


def _call_targets(callee, owner, functions):
    root, dot, suffix = callee.partition('.')
    qualified = owner['imports'].get(root)
    keys = {qualified + (dot + suffix if dot else '')} if qualified else set()
    keys.add(callee if dot else owner['package']+'.'+callee)
    if owner.get('owner_class'):
        if not dot:
            keys.add(owner['package']+'.'+owner['owner_class']+'.'+callee)
        elif root == 'this':
            keys.add(owner['package']+'.'+owner['owner_class']+'.'+suffix)
    return [f for f in functions if f['qualified'] in keys and
            (not f['private'] or (f['path']==owner['path'] and
             (not f.get('owner_class') or f.get('owner_class')==owner.get('owner_class'))))]


def _compatible(target, arguments):
    names = [name for name, default in target['parameters']]
    required = {name for name, default in target['parameters'] if not default}
    supplied = set()
    positional = 0
    for argument in arguments:
        named = re.match(r'^\s*(\w+)\s*=(?!=)([\s\S]+)$', argument)
        if named:
            name = named[1]
            if not named[2].strip():
                return False
        else:
            if supplied - set(names[:positional]) or positional >= len(names) or not argument.strip():
                return False
            name = names[positional]
            positional += 1
        if name not in names or name in supplied:
            return False
        supplied.add(name)
    return required <= supplied


def _composable_calls(owner, functions):
    """Resolve callable helpers inside wrappers and trailing content lambdas."""
    from .compose_utils import _compose_vm_arguments, _compose_vm_close
    masked = owner['masked']
    for match in re.finditer(r'\b([A-Za-z_]\w*(?:\.[A-Za-z_]\w*)*)\s*([({])', masked):
        targets = _call_targets(match[1], owner, functions)
        if not targets:
            continue
        opening = match.start(2)
        if match[2] == '(':
            closing = _compose_vm_close(masked, opening)
            arguments = _compose_vm_arguments(owner['body'], opening, closing)
            after = re.match(r'\s*\{', masked[closing + 1:])
            lambda_start = closing + 1 + after.end() - 1 if after else None
        else:
            arguments, lambda_start = [], opening
        compatible = []
        for target in targets:
            supplied = list(arguments)
            if lambda_start is not None:
                if not target['parameters']:
                    continue
                name = target['parameters'][-1][0]
                if '->' not in target['parameter_types'].get(name, ''):
                    continue
                end = _compose_vm_close(masked, lambda_start)
                supplied.append(name + ' = ' + owner['body'][lambda_start:end+1])
            if _compatible(target, supplied):
                compatible.append(target)
        yield match[1], targets, compatible


def _has_navigation3_display(owner):
    """Recognize Navigation 3 through its imported/qualified API, including aliases."""
    from .compose_utils import ComposeNavigationContractError, _compose_vm_arguments, _compose_vm_close
    for match in re.finditer(r'\b([A-Za-z_]\w*(?:\.[A-Za-z_]\w*)*)\s*\(', owner['masked']):
        callee = match[1]
        if owner['imports'].get(callee, callee) != 'androidx.navigation3.ui.NavDisplay':
            continue
        opening = owner['masked'].index('(', match.start())
        closing = _compose_vm_close(owner['masked'], opening)
        arguments = _compose_vm_arguments(owner['body'], opening, closing)
        named = {m[1]: m[2].strip() for argument in arguments
                 if (m := re.match(r'^\s*(\w+)\s*=(?!=)([\s\S]+)$', argument))}
        first_positional = bool(arguments and not re.match(r'^\s*\w+\s*=(?!=)', arguments[0]))
        has_stack = bool(named.get('backStack')) or first_positional
        # NavDisplay also has an overload taking a list of prepared NavEntry objects.
        has_entries = bool(named.get('entries'))
        if not has_entries and not (has_stack and named.get('entryProvider')):
            raise ComposeNavigationContractError(
                'Navigation 3 NavDisplay requires backStack and entryProvider, or prepared entries')
        return True
    return False


def _source_symbols(item):
    from .compose_utils import _compose_vm_mask
    masked = _compose_vm_mask(item['content'])
    package = re.search(r'(?m)^\s*package\s+([\w.]+)', masked)
    imports = {alias or target.rsplit('.', 1)[-1]: target for target, alias in
               re.findall(r'(?m)^\s*import\s+([\w.]+)(?:\s+as\s+(\w+))?\s*$', masked)}
    return package[1] if package else '', imports


def _qualified_symbol(name, package, imports):
    root, dot, suffix = name.partition('.')
    if root in imports:
        return imports[root] + (dot + suffix if dot else '')
    return name if dot else package + '.' + name


def _property_expression(body, name):
    """Read an initializer or simple getter, retaining balanced lambda bodies."""
    from .compose_utils import _compose_vm_mask, _compose_vm_close
    masked = _compose_vm_mask(body)
    match = re.search(r'\b(?:val|var)\s+'+re.escape(name)+r'\b\s*(?::[^=\n]+)?\s*(?:get\s*\(\)\s*)?=\s*', masked)
    if not match:
        return None
    start, pos = match.end(), match.end()
    while pos < len(masked):
        if masked[pos] in '({[':
            pos = _compose_vm_close(masked, pos) + 1
        elif masked[pos] in '\n;':
            break
        else:
            pos += 1
    return body[start:pos].strip()


def _instance_class(scope, variable, package, imports, classes, seen=None):
    from .compose_utils import _compose_vm_mask
    seen = set() if seen is None else seen
    if variable in seen:
        return None
    seen = seen | {variable}
    masked = _compose_vm_mask(scope)
    typed = re.search(r'\b(?:val|var)\s+'+re.escape(variable)+r'\s*:\s*([\w.]+)', masked)
    candidates = []
    if typed:
        candidates.append(typed[1])
    expression = _property_expression(scope, variable)
    if expression:
        text = _compose_vm_mask(expression)
        constructor = re.match(r'([\w.]+)\s*\(', text)
        if constructor:
            candidates.append(constructor[1])
        candidates += re.findall(r'([\w.]+)::class\b', text)
        candidates += re.findall(r'\b(?:viewModel|viewModels)\s*<\s*([\w.]+)\s*>', text)
        if re.fullmatch(r'[A-Za-z_]\w*', text.strip()):
            inherited = _instance_class(scope, text.strip(), package, imports, classes, seen)
            if inherited:
                return inherited
    matches = {name for candidate in candidates if
               (name := _qualified_symbol(candidate, package, imports)) in classes}
    return next(iter(matches)) if len(matches) == 1 else None


def _provider_scopes(files, owner):
    """Composition providers must occur in the current render or Activity setContent."""
    from .compose_utils import _compose_vm_mask, _compose_vm_close
    yield owner['body'] + '\n' + owner.get('class_body', ''), owner['body'], owner['package'], owner['imports']
    for item in files:
        if not item.get('path', '').endswith('MainActivity.kt'):
            continue
        package, imports = _source_symbols(item)
        for cls in _navigation_classes(item['content']):
            if cls['name'] != 'MainActivity' or cls['start'] is None:
                continue
            masked = _compose_vm_mask(cls['body'])
            for method in re.finditer(r'\boverride\s+fun\s+onCreate\s*\(', masked):
                end = _compose_vm_close(masked, masked.index('(', method.start()))
                block = re.match(r'\s*\{', masked[end+1:])
                if not block:
                    continue
                opening = end + 1 + block.end() - 1
                closing = _compose_vm_close(masked, opening)
                method_body = cls['body'][opening+1:closing]
                method_mask = masked[opening+1:closing]
                for call in re.finditer(r'\bsetContent\s*\{', method_mask):
                    start = method_mask.index('{', call.start())
                    stop = _compose_vm_close(method_mask, start)
                    yield method_body + '\n' + cls['body'], method_body[start+1:stop], package, imports


def _navigation_callback_owners(owner, files):
    """Trace typed CompositionLocal render slots to their bound class lambdas."""
    from .compose_utils import ComposeNavigationContractError, _compose_vm_mask, _compose_vm_close, _compose_vm_arguments
    if not re.search(r'\bval\s+\w+(?:\s*:\s*[\w.]+)?\s*=\s*[\w.]+\.current\b', owner['masked']):
        return
    classes = {}
    for item in files:
        if not item.get('path', '').endswith('.kt'):
            continue
        package, imports = _source_symbols(item)
        for cls in _navigation_classes(item['content']):
            classes[package+'.'+cls['name']] = dict(cls, package=package, imports=imports, path=item['path'])
    for call in re.finditer(r'\b(\w+)\.(\w+)\s*\(', owner['masked']):
        receiver, member = call[1], call[2]
        origin = re.search(r'\bval\s+'+re.escape(receiver)+r'(?:\s*:\s*[\w.]+)?\s*=\s*([\w.]+)\.current\b', owner['masked'])
        if not origin:
            continue
        local = _qualified_symbol(origin[1], owner['package'], owner['imports'])
        graph_class = None
        for item in files:
            if not item.get('path', '').endswith('.kt'):
                continue
            package, imports = _source_symbols(item)
            if not local.startswith(package+'.'):
                continue
            match = re.search(r'\bval\s+'+re.escape(local.rsplit('.',1)[-1])+r'\s*=\s*(?:staticCompositionLocalOf|compositionLocalOf)\s*<\s*([\w.]+)\s*>', _compose_vm_mask(item['content']))
            if match:
                graph_class = classes.get(_qualified_symbol(match[1], package, imports))
        if not graph_class:
            continue
        parameters = '(' + graph_class['constructor'] + ')'
        callback_type = next((text.split(':',1)[1] for text in
            _compose_vm_arguments(parameters, 0, len(parameters)-1)
            if re.match(r'\s*(?:val|var)\s+'+re.escape(member)+r'\s*:', text)), None)
        if not callback_type or '@Composable' not in callback_type or '->' not in callback_type:
            continue
        type_mask = _compose_vm_mask(callback_type)
        type_start = type_mask.index('(')
        type_end = _compose_vm_close(type_mask, type_start)
        slots = _compose_vm_arguments(callback_type, type_start, type_end)
        signature = [(text.split(':',1)[0].strip() if ':' in text else 'arg'+str(n), False) for n,text in enumerate(slots)]
        opening = owner['masked'].index('(', call.start())
        closing = _compose_vm_close(owner['masked'], opening)
        arguments = _compose_vm_arguments(owner['body'], opening, closing)
        if not _compatible({'parameters':signature}, arguments):
            raise ComposeNavigationContractError(f'Navigation callback {receiver}.{member} omits required inputs')
        bound = []
        for scope, render_body, package, imports in _provider_scopes(files, owner):
            for provider in re.finditer(r'\b([\w.]+)\s+provides\s+(\w+)\.(\w+)\b', _compose_vm_mask(render_body)):
                if _qualified_symbol(provider[1], package, imports) != local:
                    continue
                instance = _instance_class(scope, provider[2], package, imports, classes)
                if not instance:
                    continue
                cls = classes[instance]
                prop, seen = provider[3], set()
                expression = None
                while prop not in seen:
                    seen.add(prop)
                    expression = _property_expression(cls['body'], prop)
                    if not expression or not re.fullmatch(r'[A-Za-z_]\w*', expression.strip()):
                        break
                    prop = expression.strip()
                if not expression:
                    continue
                mask = _compose_vm_mask(expression)
                constructor = re.match(r'([\w.]+)\s*\(', mask)
                if not constructor or _qualified_symbol(constructor[1], cls['package'], cls['imports']) != graph_class['package']+'.'+graph_class['name']:
                    continue
                start = mask.index('(', constructor.start())
                end = _compose_vm_close(mask, start)
                expression_arg = next((m[1] for arg in _compose_vm_arguments(expression,start,end)
                    if (m := re.match(r'\s*'+re.escape(member)+r'\s*=\s*([\s\S]+)$', arg))), None)
                if not expression_arg:
                    continue
                reference = re.fullmatch(r'\s*(this)?::([A-Za-z_]\w*)\s*', expression_arg)
                if reference:
                    body = (('this.' if reference[1] else '') + reference[2] +
                            '(' + ', '.join(name for name, default in signature) + ')')
                elif expression_arg.lstrip().startswith('{'):
                    body = expression_arg.strip()[1:-1]
                else:
                    continue
                bound.append(dict(owner, name=cls['name']+'.'+prop+'.'+member,
                    qualified=instance+'.'+prop+'.'+member, owner_class=cls['name'], class_body=cls['body'],
                    package=cls['package'], imports=cls['imports'], path=cls['path'],
                    parameters=[], parameter_types={}, body=body, masked=_compose_vm_mask(body)))
        if not bound:
            raise ComposeNavigationContractError(f'Navigation render callback {local}.{member} has no proven provider binding')
        yield from bound


def _reaches_graph(owner, functions, visited, reachable=None, files=None):
    from .compose_utils import ComposeNavigationContractError
    identity = (owner['path'], owner['qualified'], tuple(owner['parameters']))
    if identity in visited:
        return False
    visited = visited | {identity}
    if reachable is not None:
        reachable[identity] = owner
    if owner['name'].endswith('Screen'):
        return False  # The caller supplies the page contract; UI internals are a separate check.
    has_graph = bool(re.search(r'\bNavHost\s*\(', owner['masked']) or _has_navigation3_display(owner))
    for callee, targets, compatible in _composable_calls(owner, functions):
        if not compatible:
            raise ComposeNavigationContractError(f'Navigation call to {callee} does not supply its required page inputs or helper inputs')
        if len(compatible) > 1:
            raise ComposeNavigationContractError(f'Ambiguous navigation helper call: {callee}')
        child_graph = _reaches_graph(compatible[0], functions, visited, reachable, files)
        has_graph = has_graph or child_graph
    for callback in _navigation_callback_owners(owner, files or []):
        child_graph = _reaches_graph(callback, functions, visited, reachable, files)
        has_graph = has_graph or child_graph
    return has_graph


def _compose_destination_contents(owner):
    """Yield destination content from the graph rendered by this composable."""
    from .compose_utils import _compose_vm_arguments, _compose_vm_close, _compose_vm_mask

    body, masked = owner['body'], owner['masked']
    for graph in re.finditer(r'\b([\w.]+)\s*\(', masked):
        name = owner['imports'].get(graph[1], graph[1])
        opening = graph.end() - 1
        if name in {'NavHost', 'androidx.navigation.compose.NavHost'}:
            closing = _compose_vm_close(masked, opening)
            trailing = re.match(r'\s*\{', masked[closing + 1:])
            if not trailing:
                continue
            start = closing + trailing.end()
            graph_body = body[start + 1:_compose_vm_close(masked, start)]
            names = {'composable', 'androidx.navigation.compose.composable'}
            pattern = r'\b([\w.]+)\s*(?:<[^>{}]+>)?\s*\('
        elif name == 'androidx.navigation3.ui.NavDisplay':
            closing = _compose_vm_close(masked, opening)
            provider = next((m[1] for arg in _compose_vm_arguments(body, opening, closing)
                             if (m := re.fullmatch(r'entryProvider\s*=\s*(.+)', arg, re.S))), '')
            if re.fullmatch(r'\w+', provider):
                provider = _property_expression(body, provider) or ''
            match = re.fullmatch(r'\s*([\w.]+)\s*\{(.*)\}\s*', provider, re.S)
            if not match or owner['imports'].get(match[1], match[1]) != 'androidx.navigation3.runtime.entryProvider':
                continue
            graph_body = match[2]
            names = {'entry', 'androidx.navigation3.runtime.entry'}
            pattern = r'\b([\w.]+)\s*(?:<[^>{}]+>)?\s*([({])'
        else:
            continue

        graph_mask = _compose_vm_mask(graph_body)
        for destination in re.finditer(pattern, graph_mask):
            if owner['imports'].get(destination[1], destination[1]) not in names:
                continue
            start = destination.end() - 1
            key = graph_mask[destination.start(1) + len(destination[1]):start].strip()
            if graph_mask[start] == '(':
                closing = _compose_vm_close(graph_mask, start)
                arguments = _compose_vm_arguments(graph_body, start, closing)
                if not key and arguments:
                    key = next((match[1] for arg in arguments
                                if (match := re.fullmatch(r'route\s*=\s*(.+)', arg, re.S))), arguments[0])
                trailing = re.match(r'\s*\{', graph_mask[closing + 1:])
                if not trailing:
                    continue
                start = closing + trailing.end()
            end = _compose_vm_close(graph_mask, start)
            yield key, dict(owner, body=graph_body[start + 1:end], masked=graph_mask[start + 1:end])


BUILDER2_PROTOTYPE_NAVIGATION_RULES = """
COMPOSE NAVIGATION 3 PROTOTYPE PAGE INDEX:
- Surround the actual NavDisplay with the builder-owned Builder2PrototypeNavigation in the application
  namespace. Import it when needed. Do not generate the helper implementation.
- Use this exact shape in the composable that owns the back stack:
  val backStack = rememberNavBackStack(StartRoute)
  Builder2PrototypeNavigation(pages = mapOf(
      "exact-upstream-page-id" to { backStack.add(PageRoute) }
  )) { NavDisplay(backStack = backStack, entryProvider = entryProvider {
      entry<StartRoute> { StartScreen(...) }
      entry<PageRoute> { PageScreen(...) }
  }, entryDecorators = listOf(rememberSaveableStateHolderNavEntryDecorator(),
                             rememberViewModelStoreNavEntryDecorator())) }
- Use @Serializable data object routes implementing NavKey. Provide one typed entry for EVERY
  standalone page, and use that exact route object in its index callback. Omit components.
- Optional backStack.clear() before backStack.add(PageRoute) opens an independent preview root.
  No extra statements or business conditions in index callbacks. Use the actual display stack.
- Direct entry must render safe empty/initial UI state without required business parameters.
- The helper shows the page index in debuggable builds and does not add product navigation edges.
"""


def _compose_prototype_destinations(owner):
    from .compose_utils import ComposeNavigationContractError, _compose_vm_close

    code, mask = owner['body'], owner['masked']
    match = re.search(r'\bBuilder2PrototypeNavigation\s*\(\s*pages\s*=\s*mapOf\s*\(', mask)
    if not match:
        return {}
    start = match.end() - 1
    end = _compose_vm_close(mask, start)
    wrapper = _compose_vm_close(mask, mask.index('(', match.start()))
    trailing = re.match(r'\s*\{', mask[wrapper + 1:])
    if not trailing:
        return {}
    opening = wrapper + trailing.end()
    closing = _compose_vm_close(mask, opening)
    graph = dict(owner, body=code[opening + 1:closing], masked=mask[opening + 1:closing])
    if _has_navigation3_display(graph):
        from .compose_utils import _compose_vm_arguments
        display = next(m for m in re.finditer(r'\b([\w.]+)\s*\(', graph['masked'])
                       if owner['imports'].get(m[1], m[1]) == 'androidx.navigation3.ui.NavDisplay')
        display_start = display.end() - 1
        display_end = _compose_vm_close(graph['masked'], display_start)
        arguments = _compose_vm_arguments(graph['body'], display_start, display_end)
        stack = next((m[1] for arg in arguments
                      if (m := re.fullmatch(r'backStack\s*=\s*(\w+)', arg.strip()))), None)
        if not stack:
            raise ComposeNavigationContractError('Nav3 preview requires a named backStack on the actual NavDisplay')
        initializer = re.search(rf'\bval\s+{re.escape(stack)}\s*=\s*([\w.]+)\s*\(', mask)
        if not initializer or owner['imports'].get(initializer[1], initializer[1]) != 'androidx.navigation3.runtime.rememberNavBackStack':
            raise ComposeNavigationContractError('Nav3 preview stack must be initialized with rememberNavBackStack')
        initial_start = initializer.end() - 1
        initial_end = _compose_vm_close(mask, initial_start)
        initial = _compose_vm_arguments(code, initial_start, initial_end)
        if len(initial) != 1 or not re.fullmatch(r'[\w.]+', initial[0].strip()):
            raise ComposeNavigationContractError('Nav3 preview needs one explicit initial NavKey object')
        graph['prototypeStartDestination'] = initial[0].strip()
        graph['prototypeNavigation3'] = True
        jumps = {}
        for item in _compose_vm_arguments(code, start, end):
            jump = re.fullmatch(r'\s*"([^"\n]+)"\s+to\s+\{\s*'
                                rf'(?:{re.escape(stack)}\.clear\(\)\s*;?\s*)?'
                                r'(\w+)\.add\(\s*([\w.]+)\s*\)\s*\}\s*', item, re.S)
            if not jump or jump[2] != stack or jump[1] in jumps:
                raise ComposeNavigationContractError('Nav3 prototype index must add one NavKey per page to the actual display backStack')
            jumps[jump[1]] = '<' + jump[3] + '>'
        return {page: (route, graph) for page, route in jumps.items()}
    host = re.match(r'\s*(?:[\w.]+\.)?NavHost\s*\(\s*(?:navController\s*=\s*)?(\w+)\s*,', graph['masked'])
    if not host:
        return {}
    from .compose_utils import _compose_vm_arguments
    host_start = graph['masked'].index('(', host.start())
    host_end = _compose_vm_close(graph['masked'], host_start)
    arguments = _compose_vm_arguments(graph['body'], host_start, host_end)
    graph['prototypeStartDestination'] = next(
        (value[1] for arg in arguments if (value := re.fullmatch(r'startDestination\s*=\s*(.+)', arg, re.S))),
        arguments[1] if len(arguments) > 1 and '=' not in arguments[1] else None,
    )
    jumps = {}
    for entry in _compose_vm_arguments(code, start, end):
        jump = re.fullmatch(r'\s*"([^"\n]+)"\s+to\s+\{\s*(\w+)\.navigate\(\s*([^()]+?)\s*\)\s*\}\s*', entry, re.S)
        if not jump or jump[2] != host[1] or jump[1] in jumps or '{' in jump[3]:
            raise ComposeNavigationContractError('Prototype index needs one direct navigate call per page on the NavHost controller')
        jumps[jump[1]] = jump[3].strip()
    return {page: (route, graph) for page, route in jumps.items()}


def _compose_literal_route_keys(files):
    from .compose_utils import _compose_vm_close, _compose_vm_mask

    values = {}
    for item in files:
        if not item['path'].endswith('.kt'):
            continue
        code = item['content']
        mask = _compose_vm_mask(code)
        package, _ = _source_symbols(item)
        objects = [(match[1], match.end() - 1, _compose_vm_close(mask, match.end() - 1))
                   for match in re.finditer(r'\bobject\s+(\w+)\s*\{', mask)]
        for match in re.finditer(r'\bconst\s+val\s+(\w+)\s*(?::\s*String\s*)?=', mask):
            literal = re.match(r'[ \t]*"([^"\\$\r\n]+)"[ \t]*(?:\n|\r|;|}|//|$)', code[match.end():])
            if literal:
                scope = [name for name, start, end in objects if start < match.start() < end]
                values['.'.join([package, *scope, match[1]])] = literal[1]
    return values


def _validate_compose_destination_coverage(navigation, files, functions, reachable, registry):
    from .compose_utils import ComposeNavigationContractError

    manifest = next((json.loads(f['content']) for f in files if f['path'] == 'ui_binding_manifest.json'), {})
    aliases = {p['pageId']: set(p.get('aliases', [])) for p in (registry or {}).get('pages', [])}
    expected = {}
    for page in navigation['pages']:
        sources = [p['source'] for p in manifest.get('pages', []) if
                   page in aliases.get(p['pageId'], set()).union(p.get('aliases', []), [p.get('name')])]
        if len(sources) != 1:
            raise ComposeNavigationContractError(f'Page {page} needs one UI binding source for route validation')
        expected[page] = (sources[0]['path'], sources[0]['symbol'].rsplit('.', 1)[-1])
    if len(set(expected.values())) != len(expected):
        raise ComposeNavigationContractError('Standalone pages must have distinct callable screen entries')

    registered = set()
    accessible = set()
    product_entries = set()
    route_values = _compose_literal_route_keys(files) if navigation.get('prototypePageIndex') else {}
    for owner in reachable.values():
        index = _compose_prototype_destinations(owner) if navigation.get('prototypePageIndex') else {}
        wrapped_graph = next(iter(index.values()))[1] if index else None
        wrapped_routes = {route for route, _ in _compose_destination_contents(wrapped_graph)} if wrapped_graph else set()
        keys = set()
        for key, content in _compose_destination_contents(owner):
            literal = re.fullmatch(r'"([^"\\$\r\n]+)"', key)
            resolved_key = literal[1] if literal else route_values.get(
                _qualified_symbol(key, owner['package'], owner['imports']))
            if not resolved_key and re.fullmatch(r'\w+\.\w+', key):
                resolved_key = route_values.get(owner['package'] + '.' + key)
            destination = resolved_key or key
            if destination and destination in keys:
                raise ComposeNavigationContractError(f'Duplicate destination key in {owner["name"]}: {key}')
            keys.add(destination)
            rendered = {}
            _reaches_graph(content, functions, set(), rendered, files)
            screens = {(callee['path'], callee['name']) for callee in rendered.values() if callee is not content}
            pages = {page for page, source in expected.items() if source in screens}
            if len(pages) == 1:
                registered.update(pages)
                page = next(iter(pages))
                nav3 = bool(wrapped_graph and wrapped_graph.get('prototypeNavigation3'))
                if (page in index and index[page][0] == key and key in wrapped_routes
                        and (nav3 or (resolved_key and '{' not in resolved_key))):
                    accessible.add(page)
                    initial = wrapped_graph['prototypeStartDestination']
                    if key == ('<' + initial + '>' if nav3 else initial):
                        product_entries.add(page)
    missing = sorted(set(expected) - registered)
    if missing:
        raise ComposeNavigationContractError(
            'App navigation has no distinct destination rendering these standalone pages: ' + ', '.join(missing))
    if navigation.get('prototypePageIndex') and (missing_index := sorted(set(expected) - accessible)):
        raise ComposeNavigationContractError(
            'Prototype page index cannot open these registered destinations: ' + ', '.join(missing_index))
    if navigation.get('prototypePageIndex') and product_entries != {navigation['start_screen']}:
        raise ComposeNavigationContractError(
            'Navigation initial destination must render the declared start page: ' + navigation['start_screen'])


def validate_builder2_compose_navigation_inputs(config, navigation, files):
    """Validate the callable graph and its standalone page destinations."""
    from .compose_utils import ComposeNavigationContractError, validate_compose_navigation_inputs
    entry = None
    previous = None
    try:
        entry = validate_compose_navigation_inputs(config, navigation, files)
        if entry and 'pages' not in navigation:
            return entry
    except ComposeNavigationContractError as error:
        previous = error
    functions = _functions(files)
    roots = [f for f in functions if f['name']=='AppNavHost' and all(default for _, default in f['parameters'])
             and not f['private'] and not f.get('owner_class')]
    if 'pages' in navigation:
        entry_name = entry.split('(', 1)[0] if entry else None
        if entry_name:
            roots = [f for f in functions if f['qualified'] == entry_name and
                     not f['private'] and not f.get('owner_class')]
        canonical = [f for f in roots if f['package'] == config.namespace]
        roots = canonical or roots
        if len(roots) != 1:
            raise ComposeNavigationContractError('Register all standalone pages in one callable AppNavHost')
        reachable = {}
        if not _reaches_graph(roots[0], functions, set(), reachable, files):
            raise ComposeNavigationContractError('AppNavHost must render a native navigation graph')
        _validate_compose_destination_coverage(navigation, files, functions, reachable,
                                               getattr(config, 'ui_binding_registry', None))
        return entry or roots[0]['qualified'] + '()'
    proven = []
    for root in roots:
        reachable = {}
        if _reaches_graph(root, functions, set(), reachable, files):
            from .compose_utils import discover_compose_screens, resolve_compose_screen
            discovered = discover_compose_screens(files, config.namespace)
            names = [navigation.get('start_screen')] + [r.get('to') for r in navigation.get('routes', []) if isinstance(r, dict)]
            invoked = {f['qualified'] for f in reachable.values()}
            for name in filter(None, names):
                page = resolve_compose_screen(name, discovered, config.namespace)
                if page.get('requiredParameters'):
                    symbol = page['package'] + '.' + page['function']
                    if symbol not in invoked:
                        raise ComposeNavigationContractError(f'Navigation entry does not reach required screen {name}: {symbol}')
            proven.append(root)
    canonical = [f for f in proven if f['package']==config.namespace]
    choices = canonical or proven
    if len(choices)==1:
        return choices[0]['qualified']+'()'
    if len(choices)>1:
        raise ComposeNavigationContractError('Multiple proven no-argument AppNavHost wrappers; select one application entry')
    if previous:
        raise previous
    return None


def validate_written_builder2_compose_navigation(config, navigation):
    from .compose_utils import ComposeNavigationContractError, _compose_vm_mask

    project = Path(config.project_dir)
    manifest = Path(config.app_output_dir) / 'ui_binding_manifest.json'
    if not manifest.is_file():
        raise ValueError('Missing written UI binding manifest for navigation verification')
    files = [{'path': p.relative_to(project).as_posix(), 'content': p.read_text(encoding='utf-8')}
             for source in ('java', 'kotlin') for p in (project / 'app/src/main' / source).rglob('*.kt')]
    files.append({'path': manifest.name, 'content': manifest.read_text(encoding='utf-8')})
    validate_builder2_compose_navigation_inputs(config, navigation, files)
    if navigation.get('prototypePageIndex'):
        roots = _provider_scopes(files, {'body': '', 'package': '', 'imports': {}})
        if not any(re.search(r'\bAppNavHost\s*\(', _compose_vm_mask(body))
                   for _, body, package, _ in roots if package == config.namespace):
            raise ComposeNavigationContractError('MainActivity setContent must render AppNavHost to expose the prototype index')


def _write_compose_prototype_navigation(config):
    main = Path(config.project_dir) / 'app/src/main'
    path = main / 'java' / config.namespace.replace('.', '/') / 'Builder2PrototypeNavigation.kt'
    path.parent.mkdir(parents=True, exist_ok=True)
    source = """package __NAMESPACE__

import android.content.pm.ApplicationInfo
import androidx.compose.foundation.background
import androidx.compose.foundation.clickable
import androidx.compose.foundation.layout.Box
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.fillMaxSize
import androidx.compose.foundation.layout.heightIn
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.layout.safeDrawingPadding
import androidx.compose.foundation.rememberScrollState
import androidx.compose.foundation.text.BasicText
import androidx.compose.foundation.verticalScroll
import androidx.compose.runtime.Composable
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.remember
import androidx.compose.runtime.setValue
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.graphics.Color
import androidx.compose.ui.platform.LocalContext
import androidx.compose.ui.res.stringResource
import androidx.compose.ui.text.TextStyle
import androidx.compose.ui.unit.dp
import androidx.compose.ui.window.Popup
import androidx.compose.ui.window.PopupProperties

typealias Builder2PrototypePages = Map<String, () -> Unit>

@Composable
fun Builder2PrototypeNavigation(pages: Builder2PrototypePages, content: @Composable () -> Unit) {
    val flags = LocalContext.current.applicationInfo.flags
    if ((flags and ApplicationInfo.FLAG_DEBUGGABLE) == 0) {
        content()
        return
    }
    var expanded by remember { mutableStateOf(false) }
    Box(Modifier.fillMaxSize()) {
        content()
        Box(Modifier.align(Alignment.TopEnd).safeDrawingPadding()) {
            BasicText(
                text = stringResource(R.string.builder2_prototype_pages),
                modifier = Modifier.background(Color.White).clickable { expanded = true }.padding(12.dp),
                style = TextStyle(color = Color.Black),
            )
            if (expanded) {
                Popup(alignment = Alignment.TopEnd, onDismissRequest = { expanded = false },
                    properties = PopupProperties(focusable = true)) {
                    Column(Modifier.heightIn(max = 440.dp).background(Color.White)
                        .verticalScroll(rememberScrollState())) {
                        pages.forEach { (name, open) ->
                            BasicText(
                                text = name,
                                modifier = Modifier.clickable { expanded = false; open() }.padding(16.dp),
                                style = TextStyle(color = Color.Black),
                            )
                        }
                    }
                }
            }
        }
    }
}
"""
    path.write_text(source.replace('__NAMESPACE__', config.namespace), encoding='utf-8')
    resources = main / 'res/values/builder2_prototype.xml'
    resources.parent.mkdir(parents=True, exist_ok=True)
    resources.write_text('<resources><string name="builder2_prototype_pages">Prototype pages</string></resources>\n',
                         encoding='utf-8')


def create_builder2_compose_extra_components(config, navigation, files):
    """Preserve generated activity host setup for both direct graphs and wrappers."""
    from .compose_utils import ComposeNavigationContractError, create_compose_nav_host, create_compose_main_activity, validate_compose_navigation_inputs
    if getattr(config, 'technical_baseline', {}).get('navigation') == 'Navigation 3':
        direct = None  # Never materialize the legacy Nav2 fallback for the Nav3 baseline.
    else:
        try:
            direct = validate_compose_navigation_inputs(config, navigation, files)
        except ComposeNavigationContractError:
            direct = None
    validated = validate_builder2_compose_navigation_inputs(config, navigation, files)
    if navigation.get('prototypePageIndex'):
        _write_compose_prototype_navigation(config)
    entry = None if direct else validated
    if direct or entry is None:
        create_compose_nav_host(config, navigation, files)
    if entry is not None and entry != config.namespace+'.AppNavHost()':
        target = Path(config.project_dir)/'app/src/main/java'/config.namespace.replace('.', '/')/'AppNavHost.kt'
        if target.exists():
            target = target.with_name('GeneratedAppNavHost.kt')
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text('package '+config.namespace+'\nimport androidx.compose.runtime.Composable\n'
                          '@Composable\nfun AppNavHost() { '+entry+' }\n', encoding='utf-8')
    activity = Path(config.project_dir)/'app/src/main/java'/config.namespace.replace('.', '/')/'MainActivity.kt'
    for item in files:
        code = item.get('content', '')
        package = re.search(r'(?m)^\s*package\s+([\w.]+)', code)
        if (item.get('path', '').endswith('MainActivity.kt') and package and package[1]==config.namespace and
                re.search(r'\bclass\s+MainActivity\b', code) and re.search(r'\bsetContent\s*\{', code) and
                activity.is_file()):
            # An application wrapper can live beside MainActivity. Recreating that
            # file would delete the proven entry (and the generated theme/host setup).
            return
    create_compose_main_activity(config)



BUILDER2_ARCHIVE_CACHE_DIRS = frozenset({
    '.kotlin', '.cxx', '.externalNativeBuild', '.pub-cache', 'node_modules',
})
BUILDER2_ARCHIVE_GENERATED_FILES = frozenset({
    '.flutter-plugins', '.flutter-plugins-dependencies', '.packages',
})
BUILDER2_ARCHIVE_BUILD_SUFFIXES = frozenset({
    '.apk', '.aab', '.apks', '.dex', '.class', '.pyc', '.pyo', '.hprof', '.dill',
})


def package_builder2_source_artifact(root):
    """Package source/dependencies and integration metadata, excluding build output.

    Keep the existing archive root layout. Rehash the archived publication manifest
    so integration verifies exactly the bytes actually delivered, not removed caches.
    Neither the source project nor shared/app_builder packaging behavior is changed.
    """
    import io
    import os
    import zipfile
    from .common_utils import APP_ARTIFACT_MANIFEST, _artifact_path_excluded
    root=Path(root)
    if not root.is_dir():raise FileNotFoundError(root)
    marker_path=root/APP_ARTIFACT_MANIFEST
    marker=None
    if marker_path.is_file():
        marker=json.loads(marker_path.read_text(encoding='utf-8'))
        if marker.get('status')!='finalized':
            raise ValueError('Cannot package unfinished builder2 artifact')
    def excluded(relative):
        return (_artifact_path_excluded(relative) or
                any(part in BUILDER2_ARCHIVE_CACHE_DIRS for part in relative.parts) or
                relative.name in BUILDER2_ARCHIVE_GENERATED_FILES or
                relative.suffix.lower() in BUILDER2_ARCHIVE_BUILD_SUFFIXES)
    buffer=io.BytesIO();hashes={};source_bytes=0
    with zipfile.ZipFile(buffer,'w',zipfile.ZIP_DEFLATED) as archive:
        for directory,names,files in os.walk(root,followlinks=False):
            base=Path(directory).relative_to(root)
            names[:]=sorted(name for name in names if not excluded(base/name))
            for name in names:
                if (Path(directory)/name).is_symlink():
                    raise ValueError('Cannot archive project symlink: '+str(base/name))
            for name in sorted(files):
                relative=base/name
                if excluded(relative):continue
                path=root/relative
                if path.is_symlink():raise ValueError('Cannot archive project symlink: '+str(relative))
                content=path.read_bytes()
                digest=hashlib.sha256(content).hexdigest()
                if marker is not None and marker.get('files',{}).get(relative.as_posix())!=digest:
                    raise ValueError('Source changed since artifact finalization: '+str(relative))
                info=zipfile.ZipInfo.from_file(path,arcname=(Path(root.name)/relative).as_posix())
                info.compress_type=zipfile.ZIP_DEFLATED
                archive.writestr(info,content)
                hashes[relative.as_posix()]=digest
                source_bytes+=len(content)
        if marker is not None:
            expected={name:digest for name,digest in marker.get('files',{}).items()
                      if not excluded(Path(name))}
            if expected!=hashes:
                raise ValueError('Archived source differs from finalized artifact file inventory')
            publication=dict(marker,files=dict(sorted(hashes.items())))
            archive.writestr(root.name+'/'+APP_ARTIFACT_MANIFEST,
                             json.dumps(publication,ensure_ascii=False,indent=2,sort_keys=True))
    data=buffer.getvalue()
    return data,{'fileCount':len(hashes)+(1 if marker is not None else 0),
                 'sourceBytes':source_bytes,'zipBytes':len(data)}

VERIFIED_CODE_CACHE_VERSION = 1


def save_builder2_verified_code(config, fingerprint):
    """Cache finalized project bytes, never a pre-repair model response."""
    import base64
    from .common_utils import app_artifact_hashes, _assert_app_artifact_hashes
    root=Path(config.app_output_dir)
    marker=json.loads((root/'app_artifact_manifest.json').read_text())
    if marker.get('status')!='finalized' or marker.get('buildStatus')!='passed':
        return False
    hashes=app_artifact_hashes(root)
    _assert_app_artifact_hashes(marker,hashes)
    entries=[]
    for name,digest in hashes.items():
        if not name.startswith('project/') and name!='ui_binding_manifest.json':continue
        path=root/name
        entries.append({'path':name,'sha256':digest,'mode':path.stat().st_mode&0o777,
                        'data':base64.b64encode(path.read_bytes()).decode('ascii')})
    payload={'schemaVersion':VERIFIED_CODE_CACHE_VERSION,'fingerprint':fingerprint,
             'buildStatus':'passed','files':entries}
    path=Path('result')/config.appid/'verified_code.json'
    path.parent.mkdir(parents=True,exist_ok=True)
    temporary=path.with_suffix('.json.tmp')
    temporary.write_text(json.dumps(payload,ensure_ascii=False),encoding='utf-8')
    temporary.replace(path)
    return True


def load_builder2_verified_code(config, fingerprint):
    """Reject stale, corrupt or escaping cache entries before any disk writes."""
    import base64
    path=Path('result')/config.appid/'verified_code.json'
    if not path.is_file():return None
    try:
        payload=json.loads(path.read_text())
        if not isinstance(payload, dict):return None
        if (payload.get('schemaVersion')!=VERIFIED_CODE_CACHE_VERSION or
                payload.get('fingerprint')!=fingerprint or payload.get('buildStatus')!='passed'):
            return None
        _validate_builder2_verified_snapshot(payload)
        return payload
    except (ValueError,KeyError,TypeError,OSError):
        return None


def _validate_builder2_verified_snapshot(payload):
    import base64
    from .common_utils import _artifact_path_excluded
    if not isinstance(payload, dict):
        raise ValueError('Invalid verified project cache')
    if payload.get('schemaVersion') != VERIFIED_CODE_CACHE_VERSION or payload.get('buildStatus') != 'passed':
        raise ValueError('Unverified project cache')
    seen = set()
    for entry in payload['files']:
        name = safe_path(entry['path'])
        if (name in seen or name == 'project' or
                (not name.startswith('project/') and name != 'ui_binding_manifest.json') or
                _artifact_path_excluded(Path(name))):
            raise ValueError('Invalid verified cache path')
        seen.add(name)
        value = base64.b64decode(entry['data'], validate=True)
        if hashlib.sha256(value).hexdigest() != entry['sha256']:
            raise ValueError('Corrupt verified cache')
        if type(entry['mode']) is not int or not 0 <= entry['mode'] <= 0o777:
            raise ValueError('Invalid verified cache mode')
    if not any(name.startswith('project/') for name in seen):
        raise ValueError('Empty verified project cache')


def builder2_verified_source_files(snapshot):
    import base64
    files=[]
    for entry in snapshot['files']:
        try:content=base64.b64decode(entry['data'],validate=True).decode('utf-8')
        except UnicodeDecodeError:continue
        if not content.strip() or '\x00' in content:continue
        path=entry['path'].removeprefix('project/')
        files.append({'path':path,'content':content})
    return files


def restore_builder2_verified_code(config, snapshot):
    """Restore the owned project exactly, including assets and executable modes."""
    import base64
    from .common_utils import clear_folder
    root=Path(config.app_output_dir).resolve()
    if Path(config.project_dir).resolve()!=root/'project':
        raise ValueError('Verified cache requires the owned app output project directory')
    _validate_builder2_verified_snapshot(snapshot)
    for entry in snapshot['files']:
        target = root / entry['path']
        if not target.resolve().is_relative_to(root):
            raise ValueError('Verified cache target escapes app output')
    clear_folder(root/'project')
    for entry in snapshot['files']:
        name=safe_path(entry['path'])
        if not name.startswith('project/') and name!='ui_binding_manifest.json':
            raise ValueError('Verified cache path outside project ownership')
        target=root/name
        target.parent.mkdir(parents=True,exist_ok=True)
        target.write_bytes(base64.b64decode(entry['data'],validate=True))
        target.chmod(entry['mode'])


# 路由常量归一化

def _visible_code(source):
    """Hide literals/comments but expose Kotlin/Dart ${...} expression code."""
    from .compose_utils import _compose_vm_close, _compose_vm_mask
    masked = list(_compose_vm_mask(source))
    pos = 0
    while pos < len(source):
        if source.startswith('//', pos):
            end = source.find('\n', pos)
            pos = len(source) if end < 0 else end
        elif source.startswith('/*', pos):
            depth = 1; pos += 2
            while pos < len(source) and depth:
                if source.startswith('/*', pos):depth += 1; pos += 2
                elif source.startswith('*/', pos):depth -= 1; pos += 2
                else:pos += 1
        elif source[pos] in ('"', "'"):
            quote = source[pos]
            raw = source.startswith(quote*3, pos)
            delimiter = quote*3 if raw else quote
            pos += len(delimiter)
            while pos < len(source):
                if not raw and source[pos]=='\\':
                    pos += 2
                elif quote=='"' and source.startswith('${', pos):
                    opening = pos+1
                    closing = opening + _compose_vm_close(_compose_vm_mask(source[opening:]), 0)
                    expression = _visible_code(source[opening+1:closing])
                    masked[opening+1:closing] = expression
                    pos = closing+1
                elif source.startswith(delimiter, pos):
                    pos += len(delimiter); break
                else:pos += 1
        else:
            pos += 1
    return ''.join(masked)


def normalize_route_constants(project_dir: Path) -> list:
    from .compose_utils import _compose_vm_close
    from .common_utils import route_constant_name
    roots = [project_dir/'app/src/main/java', project_dir/'app/src/main/kotlin', project_dir/'lib']
    files = sorted({path for root in roots if root.exists() for path in root.rglob('*')
                    if path.suffix in {'.kt', '.java', '.dart'}})
    sources = {path:path.read_text(encoding='utf-8') for path in files}
    masks = {path:_visible_code(source) for path,source in sources.items()}
    edits = {path:{} for path in files}
    rules = []
    for path,source in sources.items():
        if path.stem not in {'Routes','AppRoutes','routes','app_routes'}:
            continue
        language = {'.kt':'kotlin','.java':'java','.dart':'dart'}[path.suffix]
        masked = masks[path]
        package = re.search(r'(?m)^\s*package\s+([\w.]+)', masked)
        package = package[1] if package else ''
        containers = []
        for match in re.finditer(r'\b(?:object|class)\s+(\w+)\b[^{};]*\{', masked):
            opening = masked.index('{', match.start())
            closing = _compose_vm_close(masked, opening)
            containers.append((opening,closing,match[1]))
        pattern = {'kotlin':r'\bconst\s+val\s+(\w+)',
                   'java':r'\bstatic\s+final\s+String\s+(\w+)',
                   'dart':r'\b(?:static\s+)?const\s+(?:String\s+)?(\w+)\s*='}[language]
        owners = {}
        for match in re.finditer(pattern,masked):
            enclosing = sorted((c for c in containers if c[0]<match.start()<c[1]),key=lambda c:c[1]-c[0])
            owner = enclosing[0] if enclosing else (0,len(source),'')
            # Metadata objects (e.g. PageIds) have separate contracts and names.
            if owner[2] and owner[2] not in {'Routes','AppRoutes'}:
                continue
            owners.setdefault(owner,[]).append((match[1],match.span(1)))
        for owner,constants in owners.items():
            normalized = [route_constant_name(name,language) for name,span in constants]
            if len(set(normalized))!=len(normalized):
                raise ValueError(f'Route constant normalization collision in {owner[2] or "top-level scope"}: {path}')
            for (old,span),new in zip(constants,normalized):
                if old==new:
                    continue
                edits[path][span] = new
                rules.append((path,package,owner[2],old,new))
                # Constant uses within the same owner share its lexical namespace.
                for match in re.finditer(r'\b'+re.escape(old)+r'\b',masked[owner[0]:owner[1]]):
                    edits[path][(owner[0]+match.start(),owner[0]+match.end())] = new
    for declaring,package,owner,old,new in rules:
        if not owner:
            continue
        for path,masked in masks.items():
            current_package = re.search(r'(?m)^\s*package\s+([\w.]+)',masked)
            current_package = current_package[1] if current_package else ''
            imports = {alias or target.rsplit('.',1)[-1]:target for target,alias in
                       re.findall(r'(?m)^\s*import\s+([\w.]+)(?:\s+as\s+(\w+))?\s*;?\s*$',masked)}
            pattern = r'\b([A-Za-z_]\w*(?:\s*\.\s*[A-Za-z_]\w*)*)\s*\.\s*('+re.escape(old)+r')\b'
            for match in re.finditer(pattern,masked):
                qualifier = re.sub(r'\s+','',match[1])
                target = package+'.'+owner if package else owner
                resolved = imports.get(qualifier) or (current_package+'.'+qualifier if current_package else qualifier)
                if qualifier!=target and resolved!=target:
                    continue
                span = match.span(2)
                previous = edits[path].get(span)
                if previous is not None and previous!=new:
                    raise ValueError(f'Ambiguous route constant reference: {path}:{old}')
                edits[path][span] = new
                # Preserve the local spelling of explicit member imports.
                line_start = masked.rfind('\n',0,match.start())+1
                line_end = masked.find('\n',match.end())
                if line_end < 0:line_end=len(masked)
                line = masked[line_start:line_end]
                if re.match(r'\s*import\b',line) and path.suffix=='.kt' and not re.search(r'\bas\b',line):
                    edits[path][(match.end(),match.end())] = ' as '+old
    changed = []
    for path,source in sources.items():
        updated = source
        for (start,end),replacement in sorted(edits[path].items(),reverse=True):
            updated = updated[:start]+replacement+updated[end:]
        if updated!=source:
            path.write_text(updated,encoding='utf-8')
            changed.append(str(path))
    return changed


# 页面状态归属校验

def validate_page_state_ownership(files, platform, architecture):
    if str(architecture).upper() != 'MVVM':
        return
    owners = {}
    for item in files:
        path = item['path'].replace('\\', '/')
        code = item['content']
        if platform == 'flutter':
            is_page = bool(re.search(r'class\s+\w+(?:Screen|Page)\b', code))
        else:
            is_page = bool(re.search(r'class\s+\w+(?:Activity|Fragment)\b|fun\s+\w+Screen\(', code))
        if not is_page:
            continue
        # Explicit universal models are never page-local, irrespective of
        # whether callers create separate instances of the same class.
        for name in set(re.findall(r'\b(?:App|Global|Shared)(?:ViewModel|Controller|Notifier)\b', code)):
            owners.setdefault(name, set()).add(path)
    violations = {name: sorted(paths) for name, paths in owners.items() if len(paths) > 1}
    if violations:
        raise ValueError('MVVM pages must own separate ViewModel/Controller/Notifier types; '
                         'move explicit session/flow state into dedicated stores, not a universal page model: '
                         + repr(violations))


# UI 绑定契约

UI_BINDING_VERSION = 1
UI_BINDING_MANIFEST = 'ui_binding_manifest.json'
UI_BINDING_IDENTITIES = 'ui_binding_identities.json'


def normalized_name(value):
    return re.sub(r'[-_\s]+', '-', str(value).strip().lower())


def load_contract(path):
    data = json.loads(Path(path).read_text(encoding='utf-8'))
    if data.get('schemaVersion') != UI_BINDING_VERSION or data.get('kind') != 'ui_binding_manifest':
        raise ValueError('Unsupported UI binding manifest schema')
    pages, events = set(), set()
    for page in data.get('pages', []):
        if not page.get('pageId') or page['pageId'] in pages:
            raise ValueError('Missing or duplicated stable pageId')
        pages.add(page['pageId'])
        for event in page.get('events', []):
            if not event.get('eventId') or event['eventId'] in events:
                raise ValueError('Missing or duplicated stable eventId')
            events.add(event['eventId'])
    return data


def prepare_identities(design_root, screens):
    """Persist identity separately from labels. Explicit pageId wins on rename.

    Keep the registry under version control; rename by keeping pageId and adding
    aliases there, or by retaining pageId in the source analysis. Unknown pages
    get new identities rather than unsafe semantic guesses.
    """
    path = Path(design_root) / UI_BINDING_IDENTITIES
    data = json.loads(path.read_text()) if path.exists() else {'schemaVersion': 1, 'pages': []}
    if data.get('schemaVersion') != 1:
        raise ValueError('Unsupported UI identity registry')
    for screen in screens:
        name = str(screen.get('screen_name') or screen.get('name') or '')
        if not name:
            continue
        explicit = screen.get('pageId')
        candidates = [p for p in data['pages'] if (p['pageId'] == explicit if explicit else
                      normalized_name(name) in {normalized_name(x) for x in p.get('aliases', [])})]
        if len(candidates) > 1:
            raise ValueError(f'Ambiguous UI identity: {name}')
        page = candidates[0] if candidates else {'pageId': explicit or str(uuid.uuid4()), 'aliases': [], 'events': {}}
        if not candidates:
            data['pages'].append(page)
        if name not in page['aliases']:
            page['aliases'].append(name)
        screen['pageId'] = page['pageId']
        page['requiredApiEvents'] = []
        for event_alias in re.findall(r"(?m)^\s*(?:-\s*)?事件[：:]\s*([^\n]+)", str(screen.get('bindingHints') or '')):
            event_alias = event_alias.strip()
            if event_alias not in page['events']:
                # Retain page-qualified event identity when only its page label changes.
                suffix = event_alias.split('.', 1)[1] if '.' in event_alias and event_alias.split('.', 1)[0] in page['aliases'] else None
                previous = {eid for alias, eid in page['events'].items() if suffix and
                            alias.split('.', 1)[0] in page['aliases'] and alias.partition('.')[2] == suffix}
                page['events'][event_alias] = next(iter(previous)) if len(previous) == 1 else str(uuid.uuid4())
        blocks = re.split(r'(?m)^\s*(?:-\s*)?事件[：:]\s*', str(screen.get('bindingHints') or ''))[1:]
        for block in blocks:
            alias = block.splitlines()[0].strip()
            if re.search(r'候选\s*originUri[：:]\s*/[^\s]+', block):
                eid = page['events'][alias]
                if eid not in page['requiredApiEvents']:
                    page['requiredApiEvents'].append(eid)
    data['activePageIds'] = list(dict.fromkeys(s['pageId'] for s in screens if s.get('pageId')))
    if len(data['activePageIds']) != len([s for s in screens if s.get('pageId')]):
        raise ValueError('Multiple logical pages share one pageId; new copies need new identities')
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding='utf-8')
    return data


def prepare_source_identities(design_root, groups):
    """HTML identity sidecars move with folders; screenshot sidecars move with images."""
    screens, sidecars = [], {}
    for name, states in groups.items():
        paths = []
        for state in states:
            if state.get('sourceHtml'):
                path = Path(state['sourceHtml']).parent / '.ui_page_identity.json'
            else:
                image = Path(state['sourceImage'])
                path = image.with_suffix('.ui_page_identity.json')
            paths.append(path)
        identities = {json.loads(p.read_text())['pageId'] for p in paths if p.exists()}
        if len(identities) > 1:
            raise ValueError(f'Conflicting page identities across states: {name}')
        screen = {'name': name, 'bindingHints': '\n'.join(str(x.get('bindingHints') or '') for x in states)}
        if identities:
            screen['pageId'] = next(iter(identities))
        screens.append(screen)
        sidecars[name] = paths
    registry = prepare_identities(design_root, screens)
    for screen in screens:
        for path in sidecars[screen['name']]:
            path.write_text(json.dumps({'schemaVersion': UI_BINDING_VERSION, 'pageId': screen['pageId']}, indent=2), encoding='utf-8')
    return registry



def attach_builder2_request_sources(registry, screens, navigation=None):
    """Register UI hooks from documented interactions and explicit request sources."""
    registry=copy.deepcopy(registry)
    navigation = navigation or {}
    owners = {component['id']: {owner.get('pageId') for owner in component.get('owners', [])}
              for component in navigation.get('components', [])}
    for page in registry.get('pages',[]):
        matches=[s for s in screens if s.get('pageId')==page['pageId'] or s.get('name') in page.get('aliases',[])]
        if len(matches)!=1:continue
        home_back = navigation.get('homeBack') or {}
        if home_back and home_back['screenId'] in {matches[0].get('name'), matches[0].get('designItemId')}:
            page['homeBack'] = home_back
        if refresh_role := (navigation.get('refreshPages') or {}).get(matches[0].get('name')):
            page['refreshRole'] = refresh_role
        page['requiredRequestSources']={}
        page['businessEvents'] = {}
        for action in navigation.get('actions', []):
            unclassified_host_event = (
                action.get('execution') == 'host_callback' and not action.get('definitionStatus')
                and action.get('actionKind') != 'external' and not action.get('platformPermission')
            )
            content_load = action.get('contentRole') in {'permission_notice', 'kyc_profile', 'personal_profile', 'home_profile'}
            if ((action.get('requiresBusinessWiring') or unclassified_host_event or content_load
                 or action.get('dependentOptionField') or action.get('authenticationRole') or action.get('kycSubmitStage'))
                    and action.get('mode') != 'ui-walkthrough'
                    and action.get('definitionStatus') != 'out_of_scope'
                    and matches[0]['name'] in owners.get(action['screen'], {action['screen']})):
                event_id = str(uuid.uuid5(uuid.NAMESPACE_URL, page['pageId'] + '/' + action['id']))
                business_event = {'interactionId': action['id']}
                if action.get('refreshRole'):
                    business_event['refreshRole'] = action['refreshRole']
                    page.setdefault('requiredApiEvents', []).append(event_id)
                if action.get('kycSubmitStage'):
                    business_event.update(kycSubmitStage=action['kycSubmitStage'], kycFields=action['kycFields'])
                    page.setdefault('requiredApiEvents', []).append(event_id)
                role = action.get('authenticationRole')
                if role:
                    business_event['authenticationRole'] = role
                    business_event['awaitedRegistrationCheck'] = role == 'registrationCheck'
                    business_event['awaitedOtpEntry'] = role == 'otpDelivery' and action.get('entryDelivery') is True
                    required_events = page.setdefault('requiredApiEvents', [])
                    if event_id not in required_events:
                        required_events.append(event_id)
                if action.get('dependentOptionField'):
                    business_event['dependentOptionField'] = action['dependentOptionField']
                if content_load:
                    business_event['contentRole'] = action['contentRole']
                    if action['contentRole'] == 'kyc_profile':
                        business_event['profileFields'] = action['contentEvidence']
                    if action.get('profileGreetingField'):
                        business_event['profileGreetingField'] = action['profileGreetingField']
                    if action.get('profilePhoneMask'):
                        business_event['profilePhoneMask'] = action['profilePhoneMask']
                    required_events = page.setdefault('requiredApiEvents', [])
                    if event_id not in required_events:
                        required_events.append(event_id)
                page['businessEvents'][event_id] = business_event
        for block in re.split(r'(?m)^\s*(?:-\s*)?事件[：:]\s*',str(matches[0].get('bindingHints') or ''))[1:]:
            alias=block.splitlines()[0].strip();event=page.get('events',{}).get(alias)
            if not event:continue
            keys=set(re.findall(r'<-\s*((?:state|route|form|paging)\.\w+)',block))
            if keys:page['requiredRequestSources'][event]=sorted(keys)
    return registry

def coverage_issues(contract, registry):
    pages = {p['pageId']: p for p in contract.get('pages', [])}
    issues = []
    for expected in registry.get('pages', []):
        if expected['pageId'] not in registry.get('activePageIds', pages):
            continue
        actual = pages.get(expected['pageId'])
        if actual is None:
            issues.append({'pageId': expected['pageId'], 'reason': 'Generated page contract is missing'})
            continue
        event_ids = {e['eventId'] for e in actual.get('events', [])}
        for eid in expected.get('requiredApiEvents', []):
            if eid not in event_ids:
                issues.append({'pageId': expected['pageId'], 'eventId': eid, 'reason': 'Required API event contract is missing'})
    return issues


def attach_screen_identities(manifest, registry):
    for screen in manifest.get('screens', []):
        candidates = [p for p in registry.get('pages', []) if normalized_name(screen.get('name')) in
                      {normalized_name(x) for x in p.get('aliases', [])}]
        if len(candidates) == 1:
            screen['pageId'] = candidates[0]['pageId']
    return manifest


def contract_prompt(registry):
    return '''
UI BINDING CONTRACT (required for Compose):
Emit ui_binding_manifest.json in the files array together with Kotlin source.
It is generation metadata, never runtime assets or visible UI copy.
Schema: {"schemaVersion":1,"kind":"ui_binding_manifest","pages":[
 {"pageId":"registry UUID","name":"current label","aliases":[],
  "source":{"path":"project-relative Kotlin path","symbol":"actual composable",
            "modelParameter":"actual parameter","modelType":"actual ViewModel"},
  "events":[{"eventId":"exact UUID from registry events map","interactionId":"exact upstream interaction ID when known","aliases":["current binding event ID"],
   "trigger":{"kind":"onLoad|callback|onValueChange","method":"actual model method for callback","argumentType":"String"},
   "sources":{"state.inputKey":{"kind":"member|mapEntry","member":"actual field","key":"map key if needed","type":"String"}},
   "success":{"required":true,"actions":[{"kind":"call","owner":"model|screen","method":"existing typed receiver",
     "arguments":[{"source":"response","type":"String","field":null}],"effect":"state|navigation","writes":["actualRenderedField"]}]},
   "failure":{"required":true,"actions":[{"kind":"call","owner":"model","method":"existing error receiver",
     "arguments":[{"source":"errorMessage","type":"String"}],"writes":["loading","errorMessage"]}]}}]}]}
Use persistent IDs from the supplied registry; do not derive IDs from page/class names.
Record actual project-relative paths, symbols and method signatures after generating source.
Generate typed result/error receiving methods in the UI ViewModel; they update the
actual rendered fields and end loading. Rendering owns render-complete state.
For navigation, record a screen callback already supplied by the host, with effect="navigation".
UI code must call the recorded trigger method. Prototype-only continuation stays separate from
real success receivers and must not fabricate a business result.
Missing/ambiguous business rules must be recorded as unresolved; never invent payload fields,
selection enum keys or thresholds. Do not place free-form Kotlin expressions in this manifest.
Explicit sources are required for state, route, form, computed, flow and paging inputs; computed values must have a real UI model property, not a guessed expression.
An operation requiring response state or navigation must declare typed receivers,
not an empty success block. Result source="response" means SDK-decoded return value.
For a documented entry-time app version check, publish trigger.kind="onLoad" and the actual
zero-argument ViewModel method. Invoke it at the existing lifecycle site through a single
model::method reference; this local callback starts the deadline and owns fallback navigation.
Publish a model receiver with arguments {"source":"appUpdateVersion","type":"String?"} and
{"source":"appUpdateRequired","type":"Boolean"}. Null means no update. A non-null version is already
confirmed newer by integration. Render the documented overlay and apply the force flag without
comparing an internal numeric versionCode. Publish a failure receiver and keep the local deadline
active on failure. Ignore results after the deadline or after leaving the entry flow.
The platform supplies the locally installed versionName. This event does not declare a ViewModel
property as its installed-version source.
For a registry event with contentRole="permission_notice", publish an onLoad event and a
real no-argument ViewModel callback. In the composable, assign that callback to a local val
with model::method, then invoke that val exactly once in LaunchedEffect(model) for page entry.
The callback initializes loading and clears the current scroll position only.
Declare one model success receiver with {"source":"response","field":"data","type":"String"} and
one failure receiver with {"source":"errorMessage","type":"String"}. The UI renders the returned
HTML as native rich text (Compose AnnotatedString.fromHtml or an equivalent native converter)
in the existing scrollable explanation region. Never render the design's skeleton as real text.
For this event also record "permissionAgreeGate":{"unlockedProperty":"actual Boolean model
property","unlockMethod":"actual public zero-argument model method"}. Use an observable Boolean
initialized to false with a private setter. The unlock method sets it to true. Leave it true
when the user scrolls back up, when content changes, and on loading or error. Observe the real
scroll-end predicate in LaunchedEffect, and call the unlock method only on genuine scroll-end.
Use the same unlocked property to gate the rendered Agree button and its click handler, with
the existing in-flight permission and navigation guards. Never gate Agree on HTML or loading
after the unlock. The framework adds the independent three-second page-entry timer to this
composable. Preserve Disagree and the distinct system permission trigger.
Registry (allocate event IDs persistently; aliases may change, IDs must not):
''' + COMPOSE_CONTENT_ENTRY_RULES + json.dumps(registry, ensure_ascii=False, indent=2)


def _identifier(value):
    if not re.fullmatch(r'[A-Za-z_]\w*', str(value)):
        raise ValueError(f'Invalid Kotlin symbol in UI contract: {value}')
    return str(value)


def _source_path(project, relative):
    project = Path(project).resolve()
    path = (project / str(relative)).resolve()
    if project not in path.parents or not path.is_file() or path.suffix != '.kt':
        raise ValueError(f'Invalid UI contract source path: {relative}')
    return path


def _member_declarations(code):
    from .compose_utils import _compose_vm_mask, _compose_vm_close
    masked = _compose_vm_mask(code)
    declaration = re.search(r"\bclass\s+\w+", masked)
    if not declaration:
        return set()
    opening = masked.find("{", declaration.end())
    if opening < 0:
        return set()
    closing = _compose_vm_close(masked, opening)
    depth, members = 0, set()
    for line in masked[opening+1:closing].splitlines():
        if depth == 0:
            match = re.match(r"\s*(?:(?:private|protected|public|internal|override|lateinit)\s+)*(?:var|val)\s+(\w+)", line)
            if match:
                members.add(match[1])
        depth += line.count("{") - line.count("}")
    return members


def validate_page_source(project, page, *, include_model_path=False):
    source = page['source']
    path = _source_path(project, source['path'])
    code = path.read_text(encoding='utf-8')
    functions = [f for f in kotlin_functions(code) if f['name'] == source['symbol']]
    if len(functions) != 1:
        raise ValueError('UI composable symbol missing or ambiguous')
    function = functions[0]
    model = _identifier(source['modelParameter'])
    model_type = _identifier(source['modelType'])
    if not any(re.match(rf'{model}\s*:\s*{model_type}\b', p) for p in function['parameters']):
        raise ValueError('UI model parameter/type differs from contract')
    package = re.search(r'(?m)^\s*package\s+([\w.]+)', code)[1]
    imported = re.search(rf'(?m)^\s*import\s+([\w.]+\.{model_type})\s*$', code)
    qualified = imported[1] if imported else package + '.' + model_type
    from .compose_utils import _compose_vm_mask

    model_package = qualified.rsplit('.', 1)[0]

    def declares_model(candidate_code):
        masked = _compose_vm_mask(candidate_code)
        if not re.search(rf'(?m)^\s*package\s+{re.escape(model_package)}[ \t]*$', masked):
            return False
        declarations = re.finditer(rf'\bclass\s+{re.escape(model_type)}\b', masked)
        return sum(masked.count('{', 0, match.start()) == masked.count('}', 0, match.start())
                   for match in declarations) == 1

    if 'modelPath' in source:
        candidate = _source_path(project, source['modelPath'])
        vm = code if candidate == path else candidate.read_text(encoding='utf-8')
        if not declares_model(vm):
            raise ValueError(f'UI ViewModel modelPath {source["modelPath"]} does not declare {qualified}')
    else:
        paths = {path}
        for root in ('java', 'kotlin'):
            paths.update(p.resolve() for p in (Path(project) / 'app/src/main' / root).rglob(model_type + '.kt'))
        candidates = []
        for candidate in sorted(paths):
            candidate_code = code if candidate == path else candidate.read_text(encoding='utf-8')
            if declares_model(candidate_code):
                candidates.append((candidate, candidate_code))
        if len(candidates) != 1:
            raise ValueError(f'UI ViewModel {qualified} missing or ambiguous; record the declaring file in source.modelPath')
        candidate, vm = candidates[0]
    return (path, code, function, vm, candidate) if include_model_path else (path, code, function, vm)



def install_contract_manifest(app_config, manifest):
    """Finalize the model-emitted sidecar after source normalization."""
    target=Path(app_config.app_output_dir)/UI_BINDING_MANIFEST
    candidates=[target,Path(app_config.project_dir)/UI_BINDING_MANIFEST]
    candidate=next((p for p in candidates if p.exists()),None)
    if app_config.platform!='compose':
        return None
    if candidate is None:
        data={'schemaVersion':UI_BINDING_VERSION,'kind':'ui_binding_manifest','status':'unresolved','pages':[],
              'issues':['UI generator did not emit explicit binding locations/receivers']}
    else:
        data=load_contract(candidate)
        issues=coverage_issues(data, getattr(app_config, 'ui_binding_registry', {}))
        recorded = {(page['pageId'], event['eventId']) for page in data['pages'] for event in page.get('events', [])}
        unresolved = data.setdefault('unresolved', [])
        for page in getattr(app_config, 'ui_binding_registry', {}).get('pages', []):
            for event_id, action in page.get('businessEvents', {}).items():
                if (page['pageId'], event_id) not in recorded:
                    item = dict(action, pageId=page['pageId'], eventId=event_id,
                                reason='Business action does not have a source-backed typed UI event')
                    if not any(row.get('eventId') == event_id for row in unresolved if isinstance(row, dict)):
                        unresolved.append(item)
        data['requiredEvents'] = [{'pageId': p['pageId'], 'eventId': eid} for p in getattr(app_config, 'ui_binding_registry', {}).get('pages', []) if p['pageId'] in getattr(app_config, 'ui_binding_registry', {}).get('activePageIds', []) for eid in p.get('requiredApiEvents', [])]
        for page in data.get('pages',[]):
            try:validate_page_source(app_config.project_dir,page)
            except (ValueError,KeyError) as error:issues.append({'pageId':page['pageId'],'reason':str(error)})
        data.update(status='passed' if not issues else 'unresolved',issues=issues)
    target.write_text(json.dumps(data,ensure_ascii=False,indent=2),encoding='utf-8')
    return data


# HTML 设计清单

HTML_MANIFEST_FILE = 'html.json'
HTML_MANIFEST_VERSION = 1


def relative_file(root, value, suffixes=None):
    if not isinstance(value, str) or not value or '\\' in value or Path(value).is_absolute():
        raise ValueError(f'Design path must be a nonempty relative path: {value!r}')
    root = Path(root).resolve()
    path = (root / value).resolve()
    if root not in path.parents or not path.is_file():
        raise ValueError(f'Design path missing or escapes its base: {value}')
    if suffixes and path.suffix.lower() not in suffixes:
        raise ValueError(f'Unexpected design file type: {value}')
    return path


class SemanticHtml(HTMLParser):
    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.hidden = 0
        self.text = []
        self.elements = []
        self.screen_ids = []
        self.roles = []

    def handle_starttag(self, tag, attrs):
        attrs = dict(attrs)
        if tag in ('script', 'style'):
            self.hidden += 1
        if attrs.get('data-screen-id'):
            self.screen_ids.append(attrs['data-screen-id'])
        if attrs.get('role'):
            self.roles.append(attrs['role'])
        if any(key in attrs for key in ('data-element-id', 'id', 'data-intent', 'role')) or tag in ('input', 'button', 'select', 'textarea', 'details', 'summary', 'a'):
            self.elements.append({'tag': tag, 'attributes': {key: value for key, value in attrs.items()
                if key in {'id', 'data-element-id', 'data-intent', 'role', 'type', 'disabled', 'checked',
                           'hidden', 'aria-label', 'aria-modal', 'aria-expanded', 'value', 'placeholder', 'href'}}})

    def handle_startendtag(self, tag, attrs):
        self.handle_starttag(tag, attrs)
        self.handle_endtag(tag)

    def handle_endtag(self, tag):
        if tag in ('script', 'style'):
            self.hidden = max(0, self.hidden - 1)

    def handle_data(self, data):
        if not self.hidden and data.strip():
            self.text.append(data.strip())


def html_evidence(path):
    code = Path(path).read_text(encoding='utf-8')
    parsed = SemanticHtml()
    parsed.feed(code)
    return {'screenIds': list(dict.fromkeys(parsed.screen_ids)), 'roles': list(dict.fromkeys(parsed.roles)),
            'text': '\n'.join(parsed.text), 'elements': parsed.elements,
            'interactionEvidence': [script[max(0,m.start()-180):min(len(script),m.end()+220)]
                for script in re.findall(r'<script\b[^>]*>(.*?)</script>',code,re.I|re.S)
                for m in re.finditer(r'CustomEvent\s*\(|(?:emit|dispatch)\s*\(|data-intent',script)]}




def validate_manifest(data, root):
    """Normalize structural fields; validate coverage and real owner element IDs."""
    data = copy.deepcopy(data)
    if not isinstance(data, dict) or data.get('schemaVersion') != HTML_MANIFEST_VERSION or not isinstance(data.get('items'), list):
        raise ValueError('html.json requires schemaVersion=1 and an items array')
    root = Path(root).resolve()
    if data.get('pathBase', '.') != '.':
        raise ValueError('html.json paths must be relative to the design directory (pathBase=".")')
    base = root
    ids, assigned, evidence = {}, set(), {}
    for item in data['items']:
        if not isinstance(item, dict) or not isinstance(item.get('id'), str) or not re.fullmatch(r'[A-Za-z0-9][A-Za-z0-9_-]*', item['id']):
            raise ValueError('Each html.json item needs a safe, nonempty semantic id')
        if item['id'] in ids:
            raise ValueError(f'Duplicated design item id: {item["id"]}')
        ids[item['id']] = item
        if item.get('type') not in ('page', 'component'):
            raise ValueError(f'Unknown design type: {item.get("type")}')
        if not isinstance(item.get('common', False), bool) or (item.get('common') and item['type'] != 'component'):
            raise ValueError('common applies only to components and must be boolean')
        if not isinstance(item.get('states'), list) or not item['states']:
            raise ValueError(f'No design states for {item["id"]}')
        if item.get('commonDescriptionPath'):
            relative_file(base, item['commonDescriptionPath'], {'.txt'})
        states = set()
        for state in item['states']:
            name = state.get('name', 'default') if isinstance(state, dict) else None
            if not isinstance(name, str) or not name.strip() or name in states:
                raise ValueError(f'Missing or duplicated state for {item["id"]}: {name}')
            state['name'] = name
            states.add(name)
            if state.get('descriptionPath'):
                relative_file(base, state['descriptionPath'], {'.txt'})
            path = relative_file(base, state.get('relativeHtmlPath'), {'.html', '.htm'})
            if (root/'html').resolve() not in path.parents:
                raise ValueError('Design HTML must be inside the input html directory')
            if path in assigned:
                raise ValueError(f'HTML assigned more than once: {state["relativeHtmlPath"]}')
            assigned.add(path)
            evidence[path] = html_evidence(path)
        for field in ('prdSections',):
            if field in item and not isinstance(item[field], list):
                raise ValueError(f'{field} must be an array')
    if not any(item['type'] == 'page' for item in ids.values()):
        raise ValueError('html.json contains no page designs')
    for item in ids.values():
        if item['type'] != 'component':
            continue
        owners = item.setdefault('owners', [])
        if not isinstance(owners, list):
            raise ValueError('Component owners must be an array')
        if not owners and not item.get('common') and not (item.get('ownershipStatus') == 'unresolved' and item.get('pendingConfirmation')):
            raise ValueError(f'Component needs owners, common, or explicit unresolved ownership: {item["id"]}')
        for owner in owners:
            page = ids.get(owner.get('pageId'))
            if not page or page['type'] != 'page':
                raise ValueError(f'Unknown component owner page: {owner.get("pageId")}')
            states = {state['name']: state for state in page['states']}
            selected = owner.setdefault('pageStates', list(states))
            if not isinstance(selected, list) or not selected or len(set(selected)) != len(selected) or not set(selected) <= set(states):
                raise ValueError(f'Invalid owner states for component {item["id"]}')
            trigger = owner.get('trigger')
            if not isinstance(trigger, dict) or trigger.get('status') not in ('confirmed', 'inferred', 'needsConfirmation'):
                raise ValueError(f'Component needs an explicit trigger/status: {item["id"]}')
            element = trigger.get('elementId')
            if not element and trigger.get('kind') != 'businessEvent':
                raise ValueError(f'Component trigger lacks elementId/businessEvent: {item["id"]}')
            for name in selected:
                if element:
                    path = relative_file(base, states[name]['relativeHtmlPath'])
                    keys = {e['attributes'].get('data-element-id') for e in evidence[path]['elements']}
                    if element not in keys:
                        raise ValueError(f'Owner trigger {element} does not exist in {states[name]["relativeHtmlPath"]}')
    excluded = data.get('excludedDesigns', [])
    if not isinstance(excluded, list):
        raise ValueError('excludedDesigns must be an array')
    ignored = set()
    for record in excluded:
        if not isinstance(record, dict) or not record.get('reason'):
            raise ValueError('Excluded HTML needs relativeHtmlPath and a reason')
        path = relative_file(base, record.get('relativeHtmlPath'), {'.html', '.htm'})
        if path in assigned or path in ignored:
            raise ValueError('Excluded HTML duplicated or already assigned')
        ignored.add(path)
    actual = {p.resolve() for p in (root/'html').rglob('*') if p.is_file() and p.suffix.lower() in {'.html', '.htm'}}
    if actual != assigned | ignored:
        missing = sorted(p.relative_to(root).as_posix() for p in actual - assigned - ignored)
        raise ValueError(f'html.json does not cover all HTML designs: {missing}')
    data.update(kind='html_design_manifest', pathBase='.')
    data['statistics'] = {'htmlFileCount': len(actual), 'pageCount': sum(i['type']=='page' for i in ids.values()),
        'componentCount': sum(i['type']=='component' for i in ids.values()),
        'pageDesignCount': sum(len(i['states']) for i in ids.values() if i['type']=='page'),
        'componentDesignCount': sum(len(i['states']) for i in ids.values() if i['type']=='component'),
        'commonComponentCount': sum(bool(i.get('common')) for i in ids.values()), 'excludedDesignCount': len(ignored)}
    return data


def load_manifest(root):
    root = Path(root)
    if (root / 'interaction_document.json').is_file():
        from .interaction_inputs import load_interaction_design
        return load_interaction_design(root)['manifest']
    path = root / HTML_MANIFEST_FILE
    if not path.is_file():
        raise ValueError(f'{path} missing; supply an upstream design manifest')
    return validate_manifest(json.loads(path.read_text(encoding='utf-8')), root)


# 分批代码生成

CODEGEN_BATCH_VERSION = 'html-batches-v1'
MAX_SINGLE_INPUT_CHARS = 140_000


def compact_screen(screen):
    # Design descriptions, PRD context and component sources are provided separately.
    return {k:v for k,v in screen.items() if k not in {
        'design_references','component_references','common_description','prd_context'}}


def estimate_input_chars(config, screens):
    from . import app_builder2 as b
    sources = b._config_html_groups(config)
    components = b._config_html_components(config)
    return (len(json.dumps(screens,ensure_ascii=False)) + len(config.description) +
        sum(len(s['htmlContent']) + len(s['desc']) for states in sources.values() for s in states) +
        sum(len(s['htmlContent']) + len(s['desc']) for c in components for s in c['inputs']))


def partition_screens(config, screens, size):
    from . import app_builder2 as b
    groups=b._config_html_groups(config)
    result=[];current=[];chars=0
    for screen in screens:
        cost=len(json.dumps(screen,ensure_ascii=False))+sum(len(s['htmlContent'])+len(s['desc']) for s in groups.get(screen['screen_name'],[]))
        if current and (len(current)>=size or chars+cost>70_000):
            result.append(current);current=[];chars=0
        current.append(screen);chars+=cost
    if current:result.append(current)
    return result


def safe_path(value):
    if not isinstance(value,str) or '\\' in value or not value:
        raise ValueError(f'Invalid generated path: {value!r}')
    path=PurePosixPath(value)
    if path.is_absolute() or '..' in path.parts or value != path.as_posix():
        raise ValueError(f'Generated path must be canonical and project-relative: {value}')
    return value


def validate_plan(plan, groups, platform):
    from .generation_protocol import validate, PLAN, ProtocolError, PlanMetadataError
    validate(plan, PLAN)
    try:
        paths = [safe_path(item['path']) for item in plan['sharedFiles']]
        if len(paths) != len(set(paths)) or 'ui_binding_manifest.json' in paths:
            raise ValueError('duplicated/reserved shared source path')
        if platform == 'compose' and any('/res/layout/' in '/' + path for path in paths):
            raise ValueError('Compose shared source cannot own XML layouts')
    except ValueError as error:
        raise ProtocolError(PLAN, str(error), payload=plan) from error
    try:
        _validate_plan_impl(plan, groups, platform)
    except ValueError as error:
        raise PlanMetadataError(str(error)) from error
    # Source errors must never be classified as metadata errors, even when a
    # source validator cannot locate an individual file.
    from . import app_builder2 as b
    shared = plan['sharedFiles']
    forbidden = b.find_forbidden_network_code(shared) + b.find_prompt_text_leakage(shared)
    if forbidden:
        raise_located_file_error(f'Invalid shared implementation: {forbidden}', forbidden,
                                 [f['path'] for f in shared])
    return plan


def _validate_plan_impl(plan, groups, platform):
    if not isinstance(plan,dict) or not isinstance(plan.get('sharedFiles'),list) or not isinstance(plan.get('batches'),list):
        raise ValueError('Code generation plan needs sharedFiles and batches arrays')
    if len(plan['batches']) != len(groups):raise ValueError('Plan changed the batch count')
    owned=set()
    def own(paths):
        if not isinstance(paths,list) or not paths:raise ValueError('Each generation phase needs owned files')
        for path in paths:
            path=safe_path(path)
            if path=='ui_binding_manifest.json' or path in owned:raise ValueError(f'Duplicated/reserved planned path: {path}')
            owned.add(path)
    shared=plan['sharedFiles']
    if not shared or any(not isinstance(f,dict) or not isinstance(f.get('content'),str) for f in shared):
        raise ValueError('sharedFiles must include actual shared implementation, not placeholders')
    own([f.get('path') for f in shared])
    for n,(batch,screens) in enumerate(zip(plan['batches'],groups)):
        expected=[s['screen_name'] for s in screens]
        if not isinstance(batch, dict):
            raise ValueError('Each planned batch must be an object')
        if batch.get('id')!=f'batch-{n+1}' or batch.get('screens')!=expected:
            raise ValueError(f'Plan must preserve batch-{n+1} screen assignment {expected}')
        own(batch.get('files'))
        entries=batch.get('entryPoints')
        if not isinstance(entries,list) or {e.get('screen') for e in entries if isinstance(e, dict)}!=set(expected) or len(entries)!=len(expected):
            raise ValueError('Each page needs exactly one planned entry point')
        for entry in entries:
            if not isinstance(entry, dict):raise ValueError('Entry points must be objects')
            if entry.get('path') not in batch['files'] or not entry.get('symbol') or not isinstance(entry.get('parameters'),list):
                raise ValueError('Entry point needs owned path, symbol and exact typed parameters')
            if platform == 'compose':
                symbol = entry['symbol']
                if not isinstance(symbol, str) or not re.fullmatch(r'[A-Za-z_]\w*(?:\.[A-Za-z_]\w*)*', symbol):
                    raise ValueError('Compose entry must name a top-level function, optionally package-qualified')
                parent = PurePosixPath(entry['path']).parent.as_posix()
                for prefix in ('app/src/main/java/', 'app/src/main/kotlin/'):
                    if parent.startswith(prefix) and '.' in symbol:
                        package = parent[len(prefix):].replace('/', '.')
                        if symbol.rsplit('.', 1)[0] != package:
                            raise ValueError(f'Compose entry package must match its source path: {symbol}')
            for param in entry['parameters']:
                if not isinstance(param, dict) or not isinstance(param.get('name'), str) or not isinstance(param.get('type'), str) or (param.get('default') is not None and not isinstance(param['default'], str)):
                    raise ValueError('Entry parameters need names and exact types')
    own(plan.get('assemblyFiles'))
    if platform == 'compose':
        if 'app/build.gradle.kts' not in plan['assemblyFiles']:
            raise ValueError('Compose assembly must own app/build.gradle.kts and its navigation dependencies')
        if any('/res/layout/' in '/' + path for path in owned):
            raise ValueError('Compose plan must use Composable pages, not XML/ViewBinding layouts')
    if platform == 'flutter' and 'pubspec.yaml' not in plan['assemblyFiles']:
        raise ValueError('Flutter assembly must own root pubspec.yaml and matching runtime/generator dependencies')
    if platform == 'flutter':
        from .native_navigation import FLUTTER_PROTOTYPE_ROUTES
        if FLUTTER_PROTOTYPE_ROUTES in owned:
            raise ValueError(f'{FLUTTER_PROTOTYPE_ROUTES} is generated by the Flutter builder')
    return plan


def analysis_screen_inventory(screens):
    """Keep business/navigation semantics; omit visual geometry and repeated design input."""
    ignored = {'design_references', 'component_references', 'common_description', 'prd_context',
               'layout', 'style', 'styles', 'bounds', 'position', 'size', 'screenSize', 'colors',
               'typography', 'spacing', 'padding', 'margin', 'design', 'html', 'css', 'assets',
               'base_layout', 'screen_size', 'safe_area', 'layoutIntent', 'visualRole',
               'textLayoutIntent', 'contentWidthIntent', 'relativeBounds', 'visual_reference'}
    def compact(value):
        if isinstance(value, dict):
            return {key: compact(item) for key, item in value.items() if key not in ignored}
        if isinstance(value, list):
            return [compact(item) for item in value]
        return value
    return [compact(s) for s in screens]


def source_contract_index(files):
    """Preserve declaration structure, defaults, constants and resources without Kotlin function bodies.

    Unsupported source languages stay complete rather than guessing their API.
    Planning metadata is not an importable runtime contract.
    """
    from .compose_utils import _compose_vm_mask, _compose_vm_close
    result = []
    for item in files:
        path, code = item['path'], item['content']
        if path.startswith('planning/'):
            result.append({'path': path, 'role': 'planning metadata; not a runtime import'})
            continue
        if path.endswith('.kt'):
            masked = _compose_vm_mask(code)
            edits = []
            try:
                for match in re.finditer(r'\bfun\s+(?:<[^\n]+?>\s*)?(?:[\w<>?,. ]+\.)?\w+\s*\(', masked):
                    opening = masked.index('(', match.start())
                    closing = _compose_vm_close(masked, opening)
                    cursor = closing + 1
                    while cursor < len(masked) and masked[cursor] not in '{=;':
                        # An abstract/interface declaration has no implementation body.
                        if masked[cursor] == '\n' and re.match(r'\s*(?:[} @]|(?:fun|val|var|override|private|public|class|interface)\b)', masked[cursor+1:]):
                            break
                        cursor += 1
                    if cursor < len(masked) and masked[cursor] == '{':
                        end = _compose_vm_close(masked, cursor)
                        if not edits or cursor > edits[-1][1]:
                            edits.append((cursor, end))
                for start, end in reversed(edits):
                    code = code[:start] + '{ /* implementation omitted; use this exact API */ }' + code[end+1:]
            except ValueError:
                code = item['content']  # Incomplete syntax retains all evidence for repair.
        result.append({'path': path, 'declarationsSource': code})
    return result


class PhaseValidationError(ValueError):
    def __init__(self, message, repair_paths):
        super().__init__(message)
        self.repair_paths = list(repair_paths)


BUILDER2_ASYNC_RULES = """Asynchronous UI operations must catch transport/host exceptions, render actual error information,
clear the busy flag owned by that operation, and preserve valid user data. Propagate cancellation
(CancellationException on Kotlin; the platform equivalent elsewhere) after clearing that operation's
busy state. Keep prototype continuation separate from real business success. Preserve generated
startup UI and permission launcher setup when assembling the entry."""

BUILDER2_UI_CONTRACT_RULES = '''
BUILDER2 UPSTREAM UI CONTRACT VALIDATION:
- For Compose, each planned public screen entry must accept an explicitly named concrete
  UI model/ViewModel parameter. Use its simple imported class name in both Kotlin and
  source.modelType. source.modelParameter must name THAT parameter, not a StateFlow,
  immutable State, event callback, or a model local to the navigation host.
- Keep StateFlow and typed event rendering internally where appropriate. The actual
  model entry must render its own page; do not delegate to another page's Screen.
- Record the exact callable source symbol/path and model source, not guessed names.
- Binding callback methods must exist on this model and be referenced by model::method
  in the recorded composable: callback takes no arguments, onValueChange takes String.
- Use block bodies for recorded composables, binding callbacks and result/error methods
  so the existing source contract reader can verify them. Own page UI models in the
  assigned page batch; shared files provide reusable types rather than page-specific models.
- Result/error receiver signatures must match recorded argument types. Record real,
  simple top-level rendered model properties in writes/sources, never dotted expressions.
  Receivers must assign the stated properties; do not create empty methods or fake success.
- Business response mappings not supplied here remain explicitly unresolved. No API
  invocation or SDK wiring is performed in this stage. Validate UI source facts only.
- For a declared dependentOptionCatalogs action use the builder-owned KycFormOptions
  directly in the form with the confirmed values. Publish dependentOptions={field:
  child field from the document} on its real local callback. Do not declare
  catalogMember or optionType, use a mutable catalog slot, or gate a local lookup
  on a prototype business stub. Only confirmation commits a choice.
- For each registry businessEvents entry, use its eventId and interactionId to publish the
  actual UI trigger, sources and success/error receivers. Record unresolved entries when
  there is no actual UI hook. The product does not supply API rule identifiers. Derive
  each callback from the documented action, controls, and page flows. For auth or loan
  routes that use a KYC decision, expose an
  existing typed UI receiver with an argument {"source":"requiresKyc","type":"Boolean"}.
  Connect true to the documented KYC route and false to the documented existing-user or
  loan continuation. Do not compute the decision in the framework. Implement each declared
  kycExit as a local navigation callback outside the business-event registry. Keep both the KYC
  pages and the Home fallback in the graph.
- For a kyc_profile business event, publish an onLoad trigger bound to a real zero-argument
  page-entry callback and a result receiver argument {"source":"response","type":"Map<String, String>"}.
  On Compose reference model::method in a local val and invoke that val once in LaunchedEffect(model).
  The receiver consumes the decoded current page fields listed in profileFields. Write the same
  form state read by the UI and submission, preserve local edits and expose a separate error receiver.
- For kycSubmitStage, publish a callback with a nullable suspend () -> Unit operationMember,
  awaited after validation with duplicate-submit protection. Publish form.kycDraft as a member
  of type Map<String, String>, keyed by all declared kycFields. Export enum and region IDs,
  not presentation labels, and format dates per documented request requirements. Publish a
  completed Unit success receiver that alone performs the declared forward navigation and
  an error receiver that retains all inputs. No success navigation with a missing operation.
- For home_profile, publish a real onLoad callback using model::method once in LaunchedEffect(model).
  Publish a nullable suspend () -> Unit operationMember and call it when installed. An
  unbound port may return immediately. Publish completed Unit and error receivers for cache
  warmup. Do not block Home rendering on this operation.
- For refreshRole, connect the official refresh control to a single model::method callback.
  Expose a nullable suspend operationMember returning Map<String, String> for loan_home or
  List<Map<String, String>> for repayment_list. Await it in the model, publish a typed response
  receiver that updates the real displayed data and an error receiver that keeps previous data.
  Use a guarded adapter invocation with a direct success receiver call after awaiting it.
  Keep the refresh control active with empty content. Load initial data through the same
  operation where the page does not have another production loader.
- For a personal_profile business event, use a real zero-argument onLoad callback. Reference
  model::method in a local val and invoke it once in LaunchedEffect(model), outside inspection mode.
  Publish one success receiver with two nullable String response arguments: the greeting field
  specified by profileGreetingField or by the interaction document (default firstName), then mobile. Use type "String" with
  nullable true and implement String? parameters. Declare both UI state writes. Render the greeting
  with the approved wording and the returned name, and apply the interaction document's phone
  masking rule if supplied. Otherwise show mobile unchanged. Keep sample values in previews only.
  If profilePhoneMask is structured, integration supplies the masked mobile to the receiver.
  Supply a separate error receiver and clear prior profile display when starting a new load.
- For a documented mobile-confirmation action before OTP, expose the mobile input and await a
  nullable suspend () -> Boolean operationMember. Set trigger.operationMember to its actual
  property name and the success argument to {"source":"response","field":"registerFlag","type":"Boolean"}.
  Carry registerFlag unchanged into the OTP destination. Use the builder-supplied
  otpSceneForRegistration for scene selection: true selects login, false selects registration,
  and absent is unknown. It is
  not a KYC decision. For OTP delivery use awaited Unit operations with state.mobile,
  state.otpScene ("login" or "register"), and state.otpChannel ("sms", "voice",
  "whatsapp_link", or "whatsapp_sms"). Record the exact Kotlin type of state.otpScene (String? if the
  route scene can be absent). Share the countdown guard between resend and switching. Use source
  "completed" for the Unit success argument. Page entry, resend and channel change must reuse
  the model's delivery path without firing duplicate requests. Use distinct operationMember
  properties for events with separate bindings, even when they call the same shared coroutine.
  If a delivery event also serves first entry, declare trigger.entryMethod for the actual
  model lifecycle callback. Call it once in LaunchedEffect(model), and await the same delivery
  property from that path. Wait for the route input and adapter before marking the first send
  as started. Use platform OTP autofill when documented.
  After a successful send record the send time and restart the 60-second cooldown. On send
  failure show the error receiver's actual message as a Toast and retain any running cooldown.
  Once the cooldown expires, the user can retry without a separate host approval.
  For complete OTP input use an awaited Boolean operation with state.mobile, state.otpScene and
  state.otpCode. Its result receiver uses requiresKyc and owns the documented product navigation.
  Block code submission while a delivery is in progress and report a rejected navigation.
  For the separate wrong-code state, optionally publish failure.otpRejected as
  {exceptionType: qualified UI exception with a public zero-arg constructor, action: usual typed
  model error receiver}. Catch that exception before the generic failure handler. Integration
  maps only an explicit SDK verification rejection to that outcome.
  Bind synthetic or unavailable actions separately: never gate an installed operation behind a
  prototype method. Use (operationMember ?: throw AdapterNotConfiguredException()).invoke()
  inside the existing guarded coroutine and explicitly invoke the published error receiver.
- Compose operationMember declarations are generated from the event's success type. Reference
  the declared member by name from the real model callback. Include a custom property only when
  its storage or setter owns behavior such as retrying OTP entry after attachment. Keep that
  behavior in the model. Regular UI state properties may retain private setters.
'''


def raise_located_file_error(message, findings, owned):
    paths = [path for path in owned if any(str(f).startswith(path+':') for f in findings)]
    if paths and all(any(str(f).startswith(path+':') for path in paths) for f in findings):
        raise PhaseValidationError(message, sorted(set(paths)))
    raise ValueError(message)


def validate_auth_operation_contract(vm, event, registration_check, otp_entry=False, otp_verification=False):
    """Catch a generated callback that would compile but cannot be connected by integration."""
    sources = event.get('sources', {})
    result_type = 'Boolean' if registration_check or otp_verification or 'state.otpCode' in sources else 'Unit'
    argument = ({'source': 'response', 'field': 'registerFlag'} if registration_check else
                {'source': 'requiresKyc' if result_type == 'Boolean' else 'completed'})
    success = event.get('success', {}).get('actions', [])
    failure = event.get('failure', {}).get('actions', [])
    expected = dict(argument, type=result_type)
    trigger = event.get('trigger', {})
    if not trigger.get('operationMember'):
        raise ValueError('Authentication needs a declared trigger.operationMember')
    member = _identifier(trigger.get('operationMember'))
    result = success[0].get('arguments', []) if len(success) == 1 else []
    if (len(result) != 1 or result[0].get('nullable')
            or any(result[0].get(key) != value for key, value in expected.items()) or not failure):
        raise ValueError(f'Awaited authentication requires success {expected!r} and an error receiver')
    method = _identifier(trigger.get('method'))
    require_writable_operation_member(vm, method, member, result_type)
    awaited, calls = await_evidence(vm, method, member, result_type)
    if not awaited or any(name.startswith(('prototypeBusiness', 'prototypeRequestPermission')) for name in calls):
        raise ValueError('Authentication callback must await its declared operation without a prototype branch')
    if otp_entry:
        entry = trigger.get('entryMethod') or (trigger.get('method') if trigger.get('kind') == 'onLoad' else None)
        entry_awaited, entry_calls = await_evidence(vm, _identifier(entry), member, result_type) if entry else (False, ())
        if not entry_awaited or any(name.startswith(('prototypeBusiness', 'prototypeRequestPermission')) for name in entry_calls):
            raise ValueError('OTP first send needs a model lifecycle callback using the same awaited operation')
    if any(_identifier(action.get('method')) not in calls for action in success + failure):
        raise ValueError('Authentication callback must dispatch the declared result and error receivers')







def builder2_coalesce_trigger_references(code, function, model, method):
    """Share one exact method reference across controls, preserving callback semantics."""
    from .compose_utils import _compose_vm_mask
    body=code[function['open']+1:function['end']]
    matches=callback_references(body, model, method)
    if len(matches)<=1:return code
    used=set(re.findall(r'\b\w+\b',_compose_vm_mask(code)))
    index=1
    while 'uiBindingTrigger'+str(index) in used:index+=1
    alias='uiBindingTrigger'+str(index)
    for start, end in reversed(matches):body=body[:start]+alias+body[end:]
    body='\n    val '+alias+' = '+model+'::'+method+'\n'+body
    return code[:function['open']+1]+body+code[function['end']:]


def install_permission_agree_timer(code, function, vm, model, gate):
    from .compose_utils import _compose_vm_mask
    from .interaction_inputs import PERMISSION_NOTICE_AGREE_TIMEOUT_MS

    if not isinstance(gate, dict):
        raise ValueError('Permission notice needs a declared Agree unlock gate')
    prop = _identifier(gate.get('unlockedProperty'))
    unlock = _identifier(gate.get('unlockMethod'))
    source = _compose_vm_mask(vm)
    methods = [fn for fn in builder2_kotlin_functions(vm) if fn['name'] == unlock]
    model_property = re.escape(prop)
    writes = rf'\b{model_property}\s*=(?!=)\s*'
    if (len(methods) != 1 or methods[0]['parameters']
            or not re.search(writes + r'true\b', source[methods[0]['open']+1:methods[0]['end']])
            or re.search(writes + r'(?!\s*true\b)', source)
            or not re.search(rf'\bvar\s+{model_property}\s*(?::\s*Boolean)?\s+by\s+mutableStateOf\(\s*false\s*\)', source)):
        raise ValueError('Permission Agree unlock must be an observable Boolean latch with a zero-argument unlock method')
    start = function['open'] + 1
    body = code[start:function['end']]
    if not re.search(rf'\b{re.escape(model)}\s*\.\s*{model_property}\b', _compose_vm_mask(body)):
        raise ValueError('Permission page must read the recorded Agree unlock state')
    marker = '// BUILDER2_PERMISSION_AGREE_TIMER'
    timer = (f'\n    {marker}\n'
             f'    androidx.compose.runtime.LaunchedEffect({model}) {{\n'
             f'        kotlinx.coroutines.delay({PERMISSION_NOTICE_AGREE_TIMEOUT_MS}L)\n'
             f'        {model}.{unlock}()\n'
             '    }\n')
    if marker in body:
        if body.count(marker) != 1 or timer not in body:
            raise ValueError('Generated permission Agree timer changed unexpectedly')
        return code
    return code[:start] + timer + code[start:]


def pull_refresh_callback_connected(body, model, method):
    """Verify that the Material3 control invokes the same recorded model callback."""
    from .kotlin_source import callee, child, children, parse, text, walk

    nodes = list(walk(parse('fun verifyRefresh() {' + body + '}')))
    render_callback = f'{model}::{method}'
    aliases = {text(child(variable, 'identifier')) for node in nodes if node.type == 'property_declaration'
               and (variable := child(node, 'variable_declaration'))
               and re.sub(r'\s+', '', text(node.named_children[-1])) == render_callback}
    for node in nodes:
        if node.type != 'call_expression' or text(callee(node)).rsplit('.', 1)[-1] != 'PullToRefreshBox':
            continue
        arguments = child(node, 'value_arguments')
        if not arguments:
            continue
        for argument in children(arguments, 'value_argument'):
            if len(argument.named_children) != 2 or text(argument.named_children[0]) != 'onRefresh':
                continue
            handler = argument.named_children[-1]
            if re.sub(r'\s+', '', text(handler)) in aliases | {render_callback}:
                return True
            calls = {re.sub(r'\s+', '', text(callee(item))) for item in walk(handler)
                     if item.type == 'call_expression'}
            if calls.intersection(aliases | {f'{model}.{method}'}):
                return True
    return False


def validate_builder2_ui_contract(files, registry=None):
    """Validate builder2 source metadata before caching; never run API wiring.

    The legacy consumer requires a concrete model parameter. Keep that schema and
    validate against the same source reader instead of silently accepting stateless
    entries or changing shared/integration validation behavior.
    """
    import tempfile
    from .compose_utils import _compose_vm_mask
    from .operation_members import materialize_operation_members
    files = copy.deepcopy(files)
    sidecar = next((f for f in files if f['path']=='ui_binding_manifest.json'), None)
    if sidecar is None:
        raise PhaseValidationError('Missing UI source contract', ['ui_binding_manifest.json'])
    try:
        contract = json.loads(sidecar['content'])
    except (ValueError, TypeError) as error:
        raise PhaseValidationError('Invalid UI source contract JSON', ['ui_binding_manifest.json']) from error
    if not isinstance(contract,dict) or not isinstance(contract.get('pages'),list):
        raise PhaseValidationError('UI source contract needs pages', ['ui_binding_manifest.json'])
    known = {safe_path(f['path']):f for f in files}
    from .native_kyc_catalog import is_native_kyc_file, native_kyc_references
    from .ui_render_evidence import DISCONNECTED, compose_result_evidence, render_payload_fields
    native_catalog = any(is_native_kyc_file(path, item['content']) for path, item in known.items())
    problems, affected = [], {'ui_binding_manifest.json'}
    with tempfile.TemporaryDirectory(prefix='builder2-contract-') as folder:
        project = Path(folder)
        metadata=project/'ui_binding_manifest.json'
        metadata.write_text(sidecar['content'],encoding='utf-8')
        try:
            contract=load_contract(metadata)
        except (ValueError,TypeError,AttributeError,KeyError) as error:
            raise PhaseValidationError('Invalid UI contract identities/schema: '+str(error), ['ui_binding_manifest.json']) from error
        for path, item in known.items():
            if path.endswith('.kt'):
                target = project/path;target.parent.mkdir(parents=True,exist_ok=True)
                target.write_text(item['content'],encoding='utf-8')
        for page in contract['pages']:
            if not isinstance(page,dict):
                problems.append('UI contract page must be an object')
                continue
            source = page.get('source',{}) if isinstance(page,dict) else {}
            if not isinstance(source,dict):
                problems.append(str(page.get('pageId','?'))+': source must be an object')
                continue
            model_paths = []
            registry_page=next((p for p in (registry or {}).get('pages',[]) if p.get('pageId')==page.get('pageId')),None)
            try:
                declared_type = str(source.get('modelType',''))
                if re.fullmatch(r'[A-Za-z_]\w*(?:\.[A-Za-z_]\w*)*', declared_type):
                    simple = declared_type.rsplit('.',1)[-1]
                    model_paths = [path for path in known if PurePosixPath(path).name==simple+'.kt']
                    # Only shorten a qualified name with matching package/import evidence.
                    if '.' in declared_type:
                        screen_code=known.get(source.get('path'),{}).get('content','')
                        entry=[f for f in builder2_kotlin_functions(screen_code) if f['name']==source.get('symbol')]
                        parameter=source.get('modelParameter','')
                        params=[p.split('=',1)[0].strip() for f in entry for p in f['parameters'] if re.match(re.escape(parameter)+r'\s*:',p)]
                        expected=parameter+': '+declared_type
                        if len(params)!=1 or canonical_kotlin_signature(params[0],screen_code,expected)!=canonical_kotlin_signature(expected,screen_code,expected):
                            raise ValueError('Qualified UI model type differs from actual parameter/import')
                        source['modelType']=simple
                path, code, function, vm, model_path = validate_page_source(project, page, include_model_path=True)
                model_relative = model_path.relative_to(project.resolve()).as_posix()
                if model_relative not in model_paths:
                    model_paths.append(model_relative)
                from .compose_lifecycle_contracts import validate_metadata, validate_entry
                from .operation_members import validate_unit_completion
                for event in page.get('events', []):
                    business = (registry_page or {}).get('businessEvents', {}).get(event.get('eventId'), {})
                    try:
                        validate_metadata(event, business.get('contentRole'))
                        if business.get('kycSubmitStage'):
                            validate_unit_completion(event)
                    except ValueError as error:
                            detail = str(error)
                            raise ValueError(detail if detail.startswith('event=') else
                                             f'event={event.get("eventId")}: {detail}') from error
                normalized = materialize_operation_members(
                    vm, source['modelType'], page.get('events', []),
                    (item['content'] for relative, item in known.items() if relative.endswith('.kt')),
                )
                if normalized != vm:
                    model_path.write_text(normalized, encoding='utf-8')
                    known[model_relative]['content'] = vm = normalized
                    if model_path == path:
                        code = normalized
                function=next(f for f in builder2_kotlin_functions(code) if f['name']==source['symbol'])
                members = _member_declarations(vm)
                methods = builder2_kotlin_functions(vm)
                body = code[function['open']+1:function['end']]
                model = source['modelParameter']
                home_back = (registry_page or {}).get('homeBack', {}).get('mode') in {'exit', 'confirm_exit'}
                refresh_required = (registry_page or {}).get('refreshRole')
                if home_back or refresh_required:
                    from .kotlin_source import callee, parse, text, walk
                    calls = [text(callee(node)).rsplit('.', 1)[-1]
                             for node in walk(parse('fun verifyHomeBack() {' + body + '}'))
                             if node.type == 'call_expression' and node.named_children]
                    if home_back and (calls.count('HomeBackHandler') != 1 or 'BackHandler' in calls):
                        raise ValueError('Home requires one local HomeBackHandler for the declared exit policy')
                    if refresh_required and 'PullToRefreshBox' not in calls:
                        raise ValueError('Home and repayment list must wrap their scroll content in Material3 PullToRefreshBox')
                event_problems=[]
                permission_gate = None
                for event in page.get('events',[]):
                    try:
                        business = (registry_page or {}).get('businessEvents', {}).get(event.get('eventId'))
                        if business:
                            if event.get('interactionId') != business['interactionId']:
                                raise ValueError('Business event interactionId differs from the registry')
                            if business.get('dependentOptionField'):
                                catalog = event.get('dependentOptions') or {}
                                if native_catalog:
                                    if catalog != {'field': business['dependentOptionField']}:
                                        raise ValueError('Dependent options must declare only the child field')
                                    if not any(native_kyc_references(owner, 'options') for owner in (code, vm)):
                                        raise ValueError('Dependent picker must use the builder-owned KycFormOptions.options')
                                elif (catalog.get('field') != business['dependentOptionField']
                                        or catalog.get('catalogMember') not in members
                                        or not re.fullmatch(r'[A-Za-z_]\w*(?:\.[A-Za-z_]\w*)+',
                                                            str(catalog.get('optionType', '')))):
                                    raise ValueError('Dependent options need the declared field and a real model catalog slot')
                        api_required=registry_page is not None and event.get('eventId') in registry_page.get('requiredApiEvents',[])
                        # Only the caller-supplied identity registry can distinguish local UI
                        # events from operations requiring backend result/error receivers.
                        if registry_page is not None and event.get('eventId') in registry_page.get('events',{}).values():
                            for outcome in ('success','failure'):
                                if outcome not in event and not api_required:
                                    event[outcome]={'required':False,'actions':[]}
                                if api_required and not event.get(outcome,{}).get('actions'):
                                    raise ValueError('Required API '+outcome+' receiver missing: event='+str(event.get('eventId')))
                        if registry_page is not None:
                            required_sources=registry_page.get('requiredRequestSources',{}).get(event.get('eventId'),[])
                            missing=set(required_sources)-set(event.get('sources',{}))
                            if missing:raise ValueError('Missing declared request source contracts: '+str(sorted(missing)))
                        trigger = event.get('trigger',{})
                        if trigger.get('kind') not in {'onLoad','callback','onValueChange'}:
                            raise ValueError('Unsupported UI trigger kind')
                        if business and business.get('contentRole'):
                            validate_entry(body, model, _identifier(trigger.get('method')), vm,
                                           business['contentRole'], event)
                        registration_check = (business or {}).get('awaitedRegistrationCheck') is True
                        otp_entry = (business or {}).get('awaitedOtpEntry') is True
                        auth_role = (business or {}).get('authenticationRole')
                        if auth_role:
                            validate_auth_operation_contract(vm, event, registration_check, otp_entry,
                                                             auth_role == 'otpVerification')
                        if business and business.get('refreshRole'):
                            if not pull_refresh_callback_connected(body, model, _identifier(trigger.get('method'))):
                                raise ValueError('Material3 PullToRefreshBox onRefresh must invoke the recorded model callback')
                            success = event.get('success', {}).get('actions', [])
                            failure = event.get('failure', {}).get('actions', [])
                            args = success[0].get('arguments', []) if len(success) == 1 else []
                            expected = 'Map<String,String>' if business['refreshRole'] == 'loan_home' else 'List<Map<String,String>>'
                            if (trigger['kind'] != 'callback' or len(args) != 1 or args[0].get('source') != 'response'
                                    or re.sub(r'\s+', '', args[0].get('type', '')) != expected or not failure):
                                raise ValueError('Refresh needs one typed result receiver and a failure receiver')
                            awaited, calls = await_evidence(vm, _identifier(trigger.get('method')),
                                                            _identifier(trigger.get('operationMember')), args[0]['type'])
                            if not awaited or any(action.get('method') not in calls for action in success + failure):
                                raise ValueError('Refresh must await the page data operation and handle both outcomes')
                        if business and business.get('kycSubmitStage'):
                            draft = event.get('sources', {}).get('form.kycDraft', {})
                            if (trigger['kind'] != 'callback' or draft.get('kind') != 'member'
                                    or draft.get('member') not in members
                                    or re.sub(r'\s+', '', draft.get('type', '')) != 'Map<String,String>'):
                                raise ValueError('KYC submit needs a callback and an actual typed draft value map')
                            success, failure = validate_kyc_submit_receivers(event)
                            method = _identifier(trigger.get('method'))
                            member = _identifier(trigger.get('operationMember'))
                            awaited, calls = await_evidence(vm, method, member, 'Unit')
                            if not awaited or any(action.get('method') not in calls for action in success + failure):
                                raise ValueError('KYC submit must await the save chain and handle both outcomes')
                        if business and business.get('contentRole') == 'home_profile':
                            success = event.get('success', {}).get('actions', [])
                            failure = event.get('failure', {}).get('actions', [])
                            args = success[0].get('arguments', []) if len(success) == 1 else []
                            method = _identifier(trigger.get('method'))
                            member = _identifier(trigger.get('operationMember'))
                            awaited, calls = await_evidence(vm, method, member, 'Unit', allow_unbound_return=True)
                            if (trigger['kind'] != 'onLoad' or len(args) != 1
                                    or args[0].get('source') != 'completed' or args[0].get('type') != 'Unit'
                                    or not failure or not awaited
                                    or any(action.get('method') not in calls for action in success + failure)):
                                raise ValueError('Home profile must await its cache operation and handle both outcomes')
                        if business and business.get('contentRole') == 'kyc_profile':
                            method = _identifier(trigger.get('method'))
                            success = event.get('success', {}).get('actions', [])
                            failure = event.get('failure', {}).get('actions', [])
                            snapshots = [arg for action in success for arg in action.get('arguments', [])
                                         if arg.get('source') == 'response'
                                         and re.sub(r'\s+', '', arg.get('type', '')) == 'Map<String,String>']
                            if len(snapshots) != 1:
                                raise ValueError('KYC profile needs a typed form-data receiver')
                            if trigger.get('operationMember'):
                                member = _identifier(trigger['operationMember'])
                                awaited, calls = await_evidence(vm, method, member, snapshots[0]['type'])
                                if (not awaited or any(name.startswith('prototypeBusiness') for name in calls)
                                        or any(action.get('method') not in calls for action in success + failure)):
                                    raise ValueError('Awaited KYC page load must call its nullable suspend adapter and '
                                                     'declared result/error receivers without a prototype gate')
                        if business and business.get('contentRole') == 'personal_profile':
                            receivers = [action for action in event.get('success', {}).get('actions', [])
                                         if len(action.get('arguments', [])) == 2
                                         and len(action.get('writes', [])) >= 2
                                         and all(arg.get('source') == 'response' and arg.get('type') == 'String'
                                                 and arg.get('nullable') is True and arg.get('field')
                                                 for arg in action['arguments'])
                                         and action['arguments'][1]['field'] == 'mobile']
                            if len(receivers) != 1 or not event.get('failure', {}).get('actions'):
                                raise ValueError('Personal profile needs a typed name/mobile receiver and failure handler')
                            if (business.get('profileGreetingField') and
                                    receivers[0]['arguments'][0]['field'] != business['profileGreetingField']):
                                raise ValueError('Personal profile name field differs from the interaction document')
                        if business and business.get('contentRole') == 'permission_notice':
                            if not any(arg.get('source') == 'response' and arg.get('field') == 'data'
                                       and arg.get('type') == 'String' and not arg.get('nullable')
                                       for action in event.get('success', {}).get('actions', [])
                                       for arg in action.get('arguments', [])):
                                raise ValueError('Permission notice requires the HTML data receiver')
                            permission_gate = event.get('permissionAgreeGate')
                            if not isinstance(permission_gate, dict):
                                raise ValueError('Permission notice needs a declared Agree unlock gate')
                        if trigger['kind']!='onLoad':
                            method=_identifier(trigger.get('method'))
                            targets=[f for f in methods if f['name']==method]
                            count=1 if trigger['kind']=='onValueChange' else 0
                            if len(targets)!=1 or len(targets[0]['parameters'])!=count:
                                raise ValueError('UI trigger method/signature missing or ambiguous')
                            if count and (trigger.get('argumentType')!='String' or
                                          targets[0]['parameters'][0].split(':',1)[1].strip()!='String'):
                                raise ValueError('Input trigger must accept String')
                            code=builder2_coalesce_trigger_references(code,function,model,method)
                            function=next(f for f in builder2_kotlin_functions(code) if f['name']==source['symbol'])
                            body=code[function['open']+1:function['end']]
                            if len(callback_references(body, model, method)) != 1:
                                raise ValueError('UI trigger reference missing or ambiguous: event='+str(event.get('eventId'))+', method='+method+'. Provide the actual reference in the recorded composable; ownership/deferred metadata alone is not source evidence')
                        for source_key, spec in event.get('sources',{}).items():
                            member=_identifier(spec.get('member'))
                            if spec.get('kind') not in {'member','mapEntry'} or member not in members:
                                raise ValueError('UI input source member missing')
                            if source_key == 'state.otpScene':
                                spec['type'] = otp_scene_source_type(vm, source['modelType'], spec)
                        for outcome in ('success','failure'):
                            handling=event.get(outcome,{})
                            if handling.get('required',True) and not handling.get('actions'):
                                raise ValueError('Required UI result receiver missing')
                            for action in handling.get('actions',[]):
                                method=_identifier(action.get('method'))
                                types=[str(a.get('type','')) for a in action.get('arguments',[])]
                                if action.get('kind')!='call':raise ValueError('Unsupported UI receiver kind')
                                if action.get('owner','model')=='screen':
                                    expected=method+': ('+', '.join(types)+') -> Unit'
                                    params=[p for p in function['parameters'] if re.match(re.escape(method)+r'\s*:',p)]
                                    if len(params)!=1 or '=' in params[0] or canonical_kotlin_signature(params[0],code,expected)!=canonical_kotlin_signature(expected,code,expected):
                                        raise ValueError('UI host result callback type/default differs')
                                    continue
                                if action.get('owner','model')!='model':raise ValueError('Unknown UI receiver owner')
                                targets, declared = typed_receiver_overloads(methods, method, types, vm, source['modelType'])
                                if len(targets)!=1:
                                    unit_hint = ('; Unit completion needs a Unit-parameter receiver with actual state writes. '
                                                 'Preserve any inherited zero-argument override and add a typed overload; '
                                                 'repair its call sites together') if types == ['Unit'] else ''
                                    raise ValueError('UI result receiver missing or ambiguous: method='+method+
                                        ', expected argument types='+str(types)+', actual signatures='+str([f['parameters'] for f in declared])+
                                        unit_hint)
                                receiver_body=_compose_vm_mask(vm[targets[0]['open']+1:targets[0]['end']])
                                if not receiver_body.strip() or re.search(r'\b(?:TODO|NotImplementedError)\b',receiver_body):
                                    raise ValueError('Empty or disabled UI result receiver')
                                writes=action.get('writes',[])
                                if action.get('effect','state')=='state' and not writes:
                                    raise ValueError('UI state receiver needs actual writes')
                                written = model_receiver_writes(vm, method, targets[0]) if writes else set()
                                for field in writes:
                                    if _identifier(field) not in written:
                                        raise ValueError('UI receiver declared write missing: receiver='+method+', field='+field)
                        event.pop('renderEvidence', None)
                        for action in event.get('success', {}).get('actions', []):
                            if (action.get('owner', 'model') != 'model' or not action.get('writes')
                                    or not any(arg.get('source') in {'response', 'appUpdateVersion', 'appUpdateRequired'}
                                               for arg in action.get('arguments', []))):
                                continue
                            kyc_profile = (business or {}).get('contentRole', event.get('contentRole')) == 'kyc_profile'
                            fields = render_payload_fields(page, action['writes'], kyc_profile=kyc_profile)
                            sources = {name: item['content'] for name, item in known.items() if name.endswith('.kt')}
                            evidence = compose_result_evidence(sources, source, vm, fields, form_values=kyc_profile)
                            event.setdefault('renderEvidence', []).append(dict(evidence, receiver=action['method']))
                            if evidence['status'] == DISCONNECTED:
                                raise ValueError('UI result state is not referenced by the recorded composable: '
                                                 f"receiver={action['method']}, fields={fields}, controls={evidence['controls']}")
                    except (ValueError,KeyError,TypeError,IndexError,AttributeError) as error:
                        event_problems.append('event='+str(event.get('eventId','?'))+': '+str(error))
                if event_problems:
                    raise ValueError('; '.join(event_problems))
                if permission_gate is not None:
                    code = install_permission_agree_timer(code, function, vm, model, permission_gate)
                known[source['path']]['content']=code
                path.write_text(code, encoding='utf-8')
            except (ValueError,KeyError,TypeError,IndexError,AttributeError) as error:
                problems.append(str(page.get('pageId','?'))+': '+str(error))
                view_model=page.get('viewModel',{})
                affected.update(path for path in [source.get('path'), source.get('modelPath'),
                                view_model.get('path') if isinstance(view_model,dict) else None]+model_paths
                                if isinstance(path,str) and path in known)
    if problems:
        raise PhaseValidationError('Invalid upstream UI source contract: '+'; '.join(problems), sorted(affected))
    contract.pop('issues',None);contract.pop('status',None)
    sidecar['content']=json.dumps(contract,ensure_ascii=False)
    return files


def phase_repair_context(retained, repair_paths):
    """Missing value resources need reference usages and existing XML, not every method body."""
    files = retained.get('files', retained.get('sharedFiles', []))
    if all('/values' in '/' + path and path.endswith('.xml') for path in repair_paths):
        context = []
        for item in files:
            if item['path'].endswith('.xml'):
                context.append(item)
            else:
                lines = item['content'].splitlines()
                uses = [line for line in lines if re.search(r'\bR\.(?:string|plurals|array)\.', line)]
                if uses:
                    context.append({'path':item['path'],'resourceReferenceUsages':uses})
        return context
    return files


def merge_phase_file_patch(retained, patch, repair_paths):
    from . import app_builder2 as b
    from .generation_protocol import validate, FILES
    validate(patch, FILES, repair_paths)
    patch_files=b.validate_generated_files(patch.get('files'))
    paths=[safe_path(f['path']) for f in patch_files]
    unexpected = sorted(set(paths) - set(repair_paths))
    if not paths or len(paths)!=len(set(paths)) or unexpected:
        raise ValueError('File repair must emit exactly the requested paths or a nonempty subset; '
                         f'requested={sorted(repair_paths)}, returned={paths}, unexpected={unexpected}')
    preserved=b.validate_generated_files(retained.get('files'))
    replacement={f['path']:f for f in preserved}
    replacement.update({f['path']:f for f in patch_files})
    return {'files':list(replacement.values())}


def merge_phase_repair(retained, patch, repair_paths):
    """Repair shared plan sources without changing ownership or entry contracts."""
    from .generation_protocol import validate, FILES
    validate(patch, FILES, repair_paths)
    if 'sharedFiles' in retained:
        repaired = merge_phase_file_patch({'files': retained['sharedFiles']}, patch, repair_paths)
        return dict(retained, sharedFiles=repaired['files'])
    return merge_phase_file_patch(retained, patch, repair_paths)


def public_api_index(files, platform):
    """Keep exact signatures/imports, omitting implementation bodies from assembly input."""
    index=[]
    for item in files:
        path=item['path'];code=item['content']
        if not path.endswith(('.kt','.dart')):continue
        declarations=[]
        if path.endswith('.kt'):
            from .compose_utils import _compose_vm_mask, _compose_vm_close
            masked=_compose_vm_mask(code)
            for m in re.finditer(r'\b(?:fun\s+(?:[\w<>?,. ]+\.)?\w+|(?:data\s+|sealed\s+|enum\s+)?class\s+\w+)\s*\(',masked):
                opening=masked.index('(',m.start());closing=_compose_vm_close(masked,opening)
                end=closing+1
                while end<len(masked) and masked[end] not in '{=\n':end+=1
                declarations.append(code[m.start():end].strip())
            declarations+=re.findall(r'(?m)^\s*(?!private\b)(?:(?:public|internal|override|lateinit)\s+)*(?:val|var)\s+\w+\s*:\s*[^\n={]+',code)
            declarations+=re.findall(r'(?m)^\s*(?:data\s+|sealed\s+|enum\s+)?(?:object|interface|class)\s+[^\n{]+',code)
            declarations+=re.findall(r'(?m)^\s*(?:(?:public|internal)\s+)?const\s+val\s+[^\n]+',code)
            for match in re.finditer(r'\benum\s+class\s+\w+[^\n{]*\{', masked):
                opening=masked.index('{',match.start());closing=_compose_vm_close(masked,opening)
                # Keep enum identifiers/constructor values; methods remain in the signature index.
                end=masked.find(';',opening,closing)
                declarations.append(code[match.start():end if end>=0 else closing]+'}')
        else:
            # Dart methods/classes and annotated fields stay visible as interface evidence.
            declarations=re.findall(r'(?m)^\s*(?:class|enum|typedef|abstract class|final|static|[\w<>?,]+)\s+[^\n]+',code)
        index.append({'path':path,'imports':re.findall(r'(?m)^\s*(?:package|import|export)\s+[^\n]+',code),
                      'declarations':list(dict.fromkeys(declarations))})
    return index


def validate_phase_files(result, owned, page_ids=None):
    from . import app_builder2 as b
    if not isinstance(result, dict):raise ValueError('Phase result must be a files object')
    files=b.validate_generated_files(result.get('files'))
    seen=set();contract=None
    for f in files:
        path=safe_path(f['path'])
        if path in seen:raise ValueError(f'Duplicated output file: {path}')
        seen.add(path)
        if path=='ui_binding_manifest.json' and page_ids is not None:
            contract=json.loads(f['content'])
            if not isinstance(contract, dict):raise ValueError('Batch contract must be an object')
            if contract.get('schemaVersion')!=1 or contract.get('kind')!='ui_binding_manifest':raise ValueError('Invalid batch UI binding contract')
            pages=contract.get('pages',[])
            if not isinstance(pages, list) or any(not isinstance(p, dict) for p in pages):raise ValueError('Contract pages must be objects')
            if {p.get('pageId') for p in pages}!=set(page_ids) or len(pages)!=len(page_ids):
                raise ValueError('Batch binding contract must cover exactly its assigned page IDs')
        elif path not in owned:raise ValueError(f'Phase attempted to overwrite another owner: {path}')
    missing=sorted(set(owned)-seen)
    if missing:
        if page_ids is not None and contract is None:
            missing.append('ui_binding_manifest.json')
        raise PhaseValidationError(f'Missing planned files: {missing}', missing)
    if page_ids is not None and contract is None:raise PhaseValidationError('Batch missing ui_binding_manifest.json', ['ui_binding_manifest.json'])
    return files


def validate_entry_points(files, entries, platform):
    if platform != 'compose':
        return
    from .compose_utils import _compose_vm_mask, _compose_vm_close
    source={f['path']:f['content'] for f in files}
    for entry in entries:
        code=source[entry['path']];masked=_compose_vm_mask(code)
        symbol = entry['symbol']
        function = symbol.rsplit('.', 1)[-1]
        package_match = re.search(r'(?m)^\s*package\s+([\w.]+)', masked)
        package = package_match[1] if package_match else ''
        if '.' in symbol and symbol.rsplit('.', 1)[0] != package:
            raise ValueError(f'Planned screen entry package differs from source: {symbol}; actual package={package}')
        matches = []
        for match in re.finditer(r'\bfun\s+' + re.escape(function) + r'\s*\(', masked):
            # A screen must be top-level; a class/object method is not an equivalent entry.
            prefix = masked[:match.start()]
            if prefix.count('{') == prefix.count('}'):
                matches.append(match)
        if len(matches)!=1:raise ValueError(f"Planned screen entry is missing or ambiguous: {entry['symbol']}")
        opening=masked.index('(',matches[0].start());closing=_compose_vm_close(masked,opening)
        actual=code[opening+1:closing].strip().rstrip(',')
        expected=[p['name']+': '+p['type']+(' = '+p['default'] if p.get('default') is not None else '') for p in entry['parameters']]
        reference = ','.join(expected)
        if canonical_kotlin_signature(actual, code, reference) != canonical_kotlin_signature(reference, code, reference):
            raise ValueError(f"Screen signature differs from plan: {entry['symbol']}; expected {expected}, actual {actual}")


def canonical_kotlin_signature(signature, code, reference=''):
    """Resolve explicit imports while retaining parameter names, defaults and type arguments."""
    imports = {}
    for qualified, alias in re.findall(r'(?m)^\s*import\s+([\w.]+)(?:\s+as\s+(\w+))?\s*$', code):
        imports[alias or qualified.rsplit('.', 1)[-1]] = qualified
    wildcards = set(re.findall(r'(?m)^\s*import\s+([\w.]+)\.\*\s*$', code))
    package = re.search(r'(?m)^\s*package\s+([\w.]+)', code)
    reference_names = {}
    for qualified in re.findall(r'\b[a-z_]\w*(?:\.[A-Za-z_]\w*)+\b', reference):
        namespace, name = qualified.rsplit('.', 1)
        if namespace in wildcards or (package and namespace == package[1]):
            reference_names.setdefault(name, set()).add(qualified)
    builtins = {name: 'kotlin.' + name for name in (
        'Unit', 'String', 'Int', 'Long', 'Float', 'Double', 'Boolean', 'Char', 'Byte', 'Short',
        'Any', 'Nothing', 'Array', 'IntArray', 'LongArray', 'BooleanArray')}
    builtins.update({name: 'kotlin.collections.' + name for name in (
        'List', 'MutableList', 'Set', 'MutableSet', 'Map', 'MutableMap', 'Collection', 'MutableCollection', 'Iterable')})
    tokens = re.findall(r'"""[\s\S]*?"""|"(?:\\.|[^"\\])*"|\'(?:\\.|[^\'\\])*\'|/\*[\s\S]*?\*/|//[^\n]*|[A-Za-z_]\w*(?:\.[A-Za-z_]\w*)*|\S', signature)
    tokens = [token for token in tokens if not token.startswith(('/*', '//'))]
    result = []
    for index, token in enumerate(tokens):
        # Parameter identifiers precede ':' and must not be resolved as imported types.
        if index + 1 < len(tokens) and tokens[index + 1] == ':':
            result.append(token)
            continue
        root, dot, suffix = token.partition('.')
        resolved = imports.get(root) or builtins.get(root)
        candidates = reference_names.get(root, set())
        if resolved is None and len(candidates) == 1:
            resolved = next(iter(candidates))
        result.append(resolved + (dot + suffix if dot else '') if resolved else token)
    return ''.join(result)


def shared_component(component):
    definition=component['definition']
    return definition.get('common') or len({o.get('pageId') for o in definition.get('owners',[])}) > 1


def scoped_config(config, screens, registry):
    clone=copy.copy(config)
    names={s['screen_name'] for s in screens}
    ids={s.get('pageId') for s in screens}
    clone.codegen_screen_scope=names
    from . import app_builder2 as b
    clone.codegen_shared_component_ids={c['definition']['id'] for c in b._config_html_components(config) if shared_component(c)}
    clone.ui_binding_registry=copy.deepcopy(registry)
    clone.ui_binding_registry['pages']=[p for p in registry.get('pages',[]) if p['pageId'] in ids or names.intersection(p.get('aliases',[]))]
    clone.ui_binding_registry['activePageIds']=[p['pageId'] for p in clone.ui_binding_registry['pages']]
    return clone


def generate_batched_code(config, screens, features, navigation, scheduler):
    from . import app_builder2 as b
    from .generation_protocol import VERSION as PROTOCOL_VERSION
    from .flutter_local_catalogs import (
        CATALOG_PATH, FlutterKycOwnershipError, flutter_kyc_files, flutter_kyc_prompt, flutter_kyc_screens,
        references_kyc_bindings, require_kyc_source_ownership,
    )
    from .native_navigation import NATIVE_PROTOTYPE_NAVIGATION_RULES, validate_native_prototype_navigation
    from .flutter_business_ports import (
        HOST as FLUTTER_APP_HOST, FlutterBusinessOwnershipError, business_port_files,
        business_port_prompt, require_business_port_ownership,
    )
    from .native_kyc_catalog import (
        NativeKycOwnershipError, missing_native_kyc_calls, native_kyc_conflicts, native_kyc_files,
        native_kyc_prompt, require_native_kyc_ownership,
    )

    prototype_navigation_rules = ''
    if navigation.get('prototypePageIndex'):
        prototype_navigation_rules = (BUILDER2_PROTOTYPE_NAVIGATION_RULES if config.platform == 'compose'
                                      else NATIVE_PROTOTYPE_NAVIGATION_RULES.get(config.platform, ''))
    if config.platform=='compose':
        contract_screens=b.build_screens_manifest(config,screens,features,navigation)['screens']
        registry=getattr(config,'ui_binding_registry',None) or prepare_identities(config.design_dir,contract_screens)
        attach_screen_identities({'screens':contract_screens},registry)
        registry=attach_builder2_request_sources(registry,contract_screens,navigation)
        config.ui_binding_registry=registry
        page_ids={s['name']:s['pageId'] for s in contract_screens}
        for s in screens:s['pageId']=page_ids[s['screen_name']]
    else:registry={}
    groups=partition_screens(config,screens,getattr(config,'codegen_batch_size',2))
    if not groups:raise ValueError('Batched generation requires at least one logical page')
    timeout=getattr(config,'llm_timeout_seconds',600)
    fingerprint=b.build_input_fingerprint(config)
    jobkey=hashlib.sha256(json.dumps({'version':CODEGEN_BATCH_VERSION,'fingerprint':fingerprint,'screens':screens,
        'features':features,'navigation':navigation,'registry':registry,'batchSize':getattr(config,'codegen_batch_size',2)},sort_keys=True,ensure_ascii=False).encode()).hexdigest()
    cache=Path('result')/config.appid/'codegen_batches'/jobkey
    cache.mkdir(parents=True,exist_ok=True)
    execution_mode=getattr(config,'execution_mode','parallel')
    workers=getattr(config,'llm_workers',3)
    progress={'version':CODEGEN_BATCH_VERSION,'protocolVersion':PROTOCOL_VERSION,'jobKey':jobkey,'completed':[],'status':'running',
              'executionMode':execution_mode,'workers':workers if execution_mode=='parallel' else 1}
    progress_lock=threading.RLock()
    def report():
        with progress_lock:
            temporary=cache/'progress.json.tmp'
            temporary.write_text(json.dumps(progress,ensure_ascii=False,indent=2))
            temporary.replace(cache/'progress.json')
    def completed(phase,prompt,cache_status,started=None,attempts=0):
        with progress_lock:
            progress['completed'].append({'phase':phase,'inputChars':len(prompt),'cache':cache_status,
                'protocolVersion':PROTOCOL_VERSION,
                'durationSeconds':round(time.monotonic()-started,3) if started is not None else 0,
                'validationAttempts':attempts})
            report()
    def failed(phase,error):
        log_error(f'Codegen phase={phase} failed', error)
        with progress_lock:
            progress['status']='failed'
            progress.setdefault('failedPhase',phase)
            progress.setdefault('error',str(error))
            progress.setdefault('failures',[]).append({'phase':phase,'error':str(error)})
            report()
    def request(phase,prompt,validator,owned_paths=None):
        from .generation_protocol import (phase_kind, cache_key, instructions, response_format,
                                          validate, ProtocolError, PlanMetadataError, PLAN_METADATA,
                                          FILES, MAX_RESPONSE_ATTEMPTS)
        base_kind = phase_kind(phase)
        def checked_validator(payload):
            validate(payload, base_kind, owned_paths if base_kind == FILES else None)
            return validator(payload)
        from .log_utils import log
        started = time.monotonic()
        key=cache_key(prompt, base_kind)
        legacy_key=hashlib.sha256(prompt.encode()).hexdigest()
        path=cache/(phase+'.json')
        last=None
        retained=None
        retained_issue=None
        if getattr(config,'use_cache',False):
            cached=b.read_cache(path,key)
            if cached is None:
                cached=b.read_cache(path,legacy_key)
            if cached is not None:
                try:
                    validated=checked_validator(cached)
                except ValueError as error:
                    last=error
                    if not isinstance(error, ProtocolError):
                        retained,retained_issue=cached,error
                    validated=None
                if validated is not None:
                    b.write_cache(path, key, cached)
                    completed(phase,prompt,'hit',started)
                    return validated
            # A validator fix can make a previously rejected response valid.
            # Promote only matching input fingerprints after ALL current checks.
            for rejected in sorted(cache.glob(phase+'.rejected-*.json')):
                candidate=b.read_cache(rejected,key)
                if candidate is None:
                    candidate=b.read_cache(rejected,legacy_key)
                if candidate is None:
                    continue
                try:
                    validated=checked_validator(candidate)
                except ValueError as error:
                    last=error
                    if not isinstance(error, ProtocolError):
                        retained,retained_issue=candidate,error
                    continue
                b.write_cache(path,key,candidate)
                completed(phase,prompt,'revalidated',started)
                return validated
            if phase == 'assembly' and config.platform == 'android':
                # The ownership API index changed, while this job's validated page
                # batches remain the same. Reconcile only a concrete rejected
                # assembly with duplicate operations, then run every current gate.
                from .android_business_ownership import reuse_page_business_callbacks
                for rejected in sorted(cache.glob('assembly.rejected-*.json'), reverse=True):
                    try:
                        candidate = json.loads(rejected.read_text(encoding='utf-8'))['data']
                        if (not isinstance(candidate, dict) or not isinstance(candidate.get('files'), list)
                                or {file['path'] for file in candidate['files']} != set(plan['assemblyFiles'])):
                            continue
                        validate(candidate, base_kind)
                        reconciled = reuse_page_business_callbacks(page_files, candidate['files'])
                        from .kyc_exit_navigation import reconcile_assembly_kyc_exit
                        reconciled = reconcile_assembly_kyc_exit(plan['sharedFiles'] + page_files, reconciled,
                                                                 navigation, config.platform)
                        if reconciled == candidate['files']:
                            continue
                        candidate = dict(candidate, files=reconciled)
                        validated = checked_validator(candidate)
                    except (KeyError, OSError, ValueError, TypeError):
                        continue
                    b.write_cache(path, key, candidate)
                    completed(phase, prompt, 'reconciled-page-ownership', started)
                    return validated
        for attempt in range(MAX_RESPONSE_ATTEMPTS):
            result=None
            raw_patch=None
            try:
                issue = retained_issue or last
                repair_paths = getattr(issue, 'repair_paths', None)
                request_kind = FILES if isinstance(retained,dict) and repair_paths else base_kind
                retry_prompt = prompt+('\nPrevious phase validation error:\n'+str(last) if last else '')
                if isinstance(retained,dict) and repair_paths:
                    retry_prompt += ('\nFILE REPAIR SCOPE: output ONLY these paths: '+json.dumps(repair_paths)+
                        '\nReturn complete replacements for the changed files within this scope. Unchanged paths may be omitted; every omitted file is retained. The scope overrides the original full-batch output instruction. Repair the actual source/resource references; do not emit placeholders.\n'+
                        'Connect recorded callbacks to their real controls or explicit host callback flow. Do not add unused method references, duplicate navigation UI, empty callbacks, or automatic confirmation merely to satisfy validation.\n'+
                        'Previously generated evidence:\n'+json.dumps(phase_repair_context(retained,repair_paths),ensure_ascii=False))
                elif isinstance(retained, dict) and phase == 'plan' and isinstance(issue, PlanMetadataError):
                    request_kind = PLAN_METADATA
                    retry_prompt += ('\nPLAN METADATA REPAIR: retain sharedFiles exactly. Output ONLY batches and assemblyFiles.\n'+
                        'Existing shared declaration/resource contracts:\n'+json.dumps(source_contract_index(retained['sharedFiles']),ensure_ascii=False)+
                        '\nPrevious metadata:\n'+json.dumps({k:v for k,v in retained.items() if k!='sharedFiles'},ensure_ascii=False))
                retry_prompt += instructions(request_kind)
                log(f'Codegen phase={phase} protocol={request_kind} attempt={attempt+1} input_chars={len(retry_prompt)} repair_paths={repair_paths or []}')
                result=b.ask_json(prompt=retry_prompt,
                    scheduler=scheduler,system='Generate native UI source according to the explicit phase ownership contract. Output strict JSON only.',
                    task_name=f'generate-code:{phase}',timeout_seconds=timeout,
                    response_format=response_format(request_kind, repair_paths or owned_paths if request_kind == FILES else None),parse_retries=0)
                validate(result, request_kind,
                         (repair_paths or owned_paths) if request_kind == FILES else None)
                if isinstance(retained,dict) and repair_paths:
                    raw_patch=result
                    result=None  # A malformed patch must never replace the complete retained batch.
                    result=merge_phase_repair(retained,raw_patch,repair_paths)
                elif request_kind == PLAN_METADATA:
                    result=dict(result,sharedFiles=retained['sharedFiles'])
                validate(result, base_kind)
                validated=checked_validator(result)
                b.write_cache(path,key,result)
                completed(phase,prompt,'written',started,attempt+1)
                log(f'Codegen phase={phase} status=passed duration_s={time.monotonic()-started:.1f} attempts={attempt+1}')
                return validated
            except TimeoutError as error:
                failed(phase,error)
                raise TimeoutError(f'{error}; completed phases retained at {cache}; rerun with --use-cache true') from error
            except ValueError as error:
                log_error(f'Codegen phase={phase} validation failed, attempt={attempt + 1}', error)
                if isinstance(error, ProtocolError) and error.payload is not None:
                    b.write_cache(cache/(phase+f'.protocol-rejected-{attempt+1}.json'), key,
                                  {'protocolKind': error.kind, 'response': error.payload})
                if raw_patch is not None:
                    b.write_cache(cache/(phase+f'.patch-rejected-{attempt+1}.json'),key,raw_patch)
                if result is not None and not isinstance(error, ProtocolError):
                    last=error
                    b.write_cache(cache/(phase+f'.rejected-{attempt+1}.json'),key,result)
                    retained=result
                    retained_issue=error
                elif raw_patch is None:
                    last=error
                else:
                    last=PhaseValidationError(str(error)+'; retained batch issue: '+str(last), repair_paths)
                # A rejected patch keeps the previous full evidence and scoped error.
                log(f'Codegen phase={phase} status=validation_failed error={error}',logging.WARNING)
            except Exception as error:
                failed(phase,error)
                raise
        failed(phase,last)
        raise ValueError(f'Codegen phase {phase} failed validation: {last}; completed phases retained at {cache}')

    assignments=[{'id':f'batch-{n+1}','screens':[s['screen_name'] for s in g]} for n,g in enumerate(groups)]
    compact=[{k:s.get(k) for k in ('screen_name','is_multi_state','pageId')} | {
        'states':[{'name':state.get('name'),'components':[{k:c.get(k) for k in ('id','type','events','stateField')} for c in state.get('components',[])]} for state in s.get('states',[])]} for s in screens]
    from .interaction_inputs import INTERACTION_GENERATION_RULES, UI_GENERATION_SCOPE, ui_navigation_context
    from .prototype_wiring import PROTOTYPE_WIRING_RULES, collect_prototype_wiring
    design = b._interaction_design(config)
    local = design['localConfig']
    owned_kyc = flutter_kyc_files(design, navigation) if config.platform == 'flutter' else []
    kyc_screens = flutter_kyc_screens(design, navigation) if owned_kyc else set()
    flutter_catalog_rules = flutter_kyc_prompt() if owned_kyc else ''
    owned_flutter_ports = business_port_files(config.namespace, design, navigation) if (
        config.platform == 'flutter' and (Path(config.design_dir) / 'interaction_document.json').is_file()
    ) else []
    flutter_host_rules = business_port_prompt(config.namespace, design, navigation) if owned_flutter_ports else ''
    owned_native_kyc = []
    owned_android_port = None
    native_catalog_rules = ''
    android_port_rules = ''
    if config.platform in ('compose', 'android'):
        language = b.android_source_language(config) if config.platform == 'android' else 'kotlin'
        if config.platform == 'android' and (Path(config.design_dir) / 'interaction_document.json').is_file():
            from .native_business_ports import native_business_file, native_business_prompt
            owned_android_port = native_business_file(config.namespace, language)
            android_port_rules = native_business_prompt(config.namespace, language, navigation)
        owned_native_kyc = native_kyc_files(config.namespace, language, design, navigation)
        if owned_native_kyc:
            native_catalog_rules = native_kyc_prompt(config.namespace, language)
    navigation_context = json.dumps(ui_navigation_context(navigation), ensure_ascii=False)
    from .main_container import main_container_prompt, validate_main_container_sources
    main_container_rules = main_container_prompt(navigation, config.platform)
    from .android_ui_rules import ANDROID_THEME_RULES, validate_android_theme_sources
    android_theme_rules = ANDROID_THEME_RULES if config.platform == 'android' else ''
    if config.platform == 'android':
        from .android_runtime_wiring import ANDROID_RUNTIME_RULES
        from .android_wheel import wheel_file, wheel_prompt, validate_wheel_sources
        android_theme_rules += ANDROID_RUNTIME_RULES + wheel_prompt(config.namespace)
        from .android_phone_input import ANDROID_PHONE_INPUT_RULES
        android_theme_rules += ANDROID_PHONE_INPUT_RULES
    android_wheel_pages = {row['screenId'] for key in ('choiceFields', 'birthYearFields')
                           for row in design.get('kycFormData', {}).get(key, [])}
    foundation=copy.copy(config)
    foundation.html_component_inputs=[c for c in b._config_html_components(config) if shared_component(c)]
    common_sources=b.code_generation_html_index([],foundation)
    plan_prompt=f'''Plan a complete native {config.platform}/{config.architecture} project in namespace {config.namespace}.
This is the shared foundation and interface planning phase; do not generate page implementations yet.
App requirements:\n{config.description}
Platform requirements (apply to all files in this phase):\n{config.platform_description}\n{BUILDER2_ASYNC_RULES}
{UI_GENERATION_SCOPE}
{INTERACTION_GENERATION_RULES}
{main_container_rules}
{android_theme_rules}
{PROTOTYPE_WIRING_RULES}
{prototype_navigation_rules}
{flutter_catalog_rules}
{flutter_host_rules}
{native_catalog_rules}
{android_port_rules}
Local configuration:\n{json.dumps(local,ensure_ascii=False)}
Exact assigned batches:\n{json.dumps(assignments,ensure_ascii=False)}
Compact page/state/event inventory:\n{json.dumps(compact,ensure_ascii=False)}
Navigation:\n{navigation_context}
Required upstream screen/model entry rules:\n{BUILDER2_UI_CONTRACT_RULES if config.platform=='compose' else ''}
{COMPOSE_CONTENT_ENTRY_RULES if config.platform=='compose' else ''}
Persistent UI identity registry:\n{json.dumps(registry,ensure_ascii=False)}
Shared component HTML sources:\n{common_sources}
Return an object:
{{"sharedFiles":[{{"path":"project-relative source path","content":"complete shared implementation"}}],
"batches":[{{"id":"batch-1","screens":["exact page IDs"],"files":["every page/model/local helper path owned by this batch"],
"entryPoints":[{{"screen":"page ID","path":"owned source path","symbol":"actual callable page symbol",
"parameters":[{{"name":"exact parameter name","type":"exact native type","default":"optional default or null"}}]}}]}}],
"assemblyFiles":["final application graph/host source paths"]}}
Preserve the supplied batch assignments and every page/state. Shared paths, batch paths and assembly paths must be disjoint.
Emit working shared UI components, theme, routes/constants and UI intent/result interfaces as sharedFiles.
Do not emit planning metadata or screens_manifest.json: the builder writes the reviewed screen inventory itself.
Keep sharedFiles focused on runtime code and resources; do not duplicate the supplied page inventory as generated JSON.
Assign prototype wiring methods to the page/action owner. Shared files may declare reusable UI types
but must not implement business services or action-specific wiring methods.
Define all callable screen interfaces now, including required callbacks, models and input types. Batches must implement these exact signatures.
For Compose, entryPoints.symbol is the simple top-level composable function name (e.g. PhoneScreen), not a class method.
Package-qualified function names are accepted only when the package matches the source file.
Compose pages and shared UI use Composable functions, not XML/ViewBinding/Fragment screens.
Compose assemblyFiles MUST include app/build.gradle.kts; page batches never own build files.
Use the fixed Navigation 3 baseline, serialization plugin and dependency versions from the platform requirements.
Compose assembly must implement a public callable AppNavHost() whose graph supplies every required page input.
Use real project-relative paths: Kotlin under app/src/main/java/{config.namespace.replace('.', '/')}/; Dart under lib/.
ui_binding_manifest.json is reserved for per-batch metadata, never include it in planned owned files.
Do not generate network clients/SDKs or runtime app_local_config.json.
Referenced bitmap resource files are owned by the builder, not sharedFiles/batches. Use the supplied
localResources native mapping: Compose painterResource(R.drawable), Android @drawable, Flutter Image.asset.
PNG/JPEG sources become WebP; preserve image layout/alpha and never substitute placeholder blocks.
Flutter assembly owns root pubspec.yaml, analysis_options.yaml and Android host files under android/;
only Dart application sources go under lib/. Declare mutually compatible runtime and generator versions.
Never force analyzer/build/source_gen/build_resolvers overrides to hide incompatible package constraints.
'''
    def validate_generation_plan(result):
        if config.platform == 'android':
            validate_android_theme_sources(result.get('sharedFiles', []), require_theme=True)
        if navigation.get('mainContainer'):
            validate_main_container_sources(result.get('sharedFiles', []), navigation, config.platform, phase='plan')
        plan = validate_plan(result, groups, config.platform)
        if config.platform == 'android':
            wheel = wheel_file(config.namespace)
            planned = {item['path'] for item in plan['sharedFiles']} | set(plan['assemblyFiles'])
            planned.update(path for batch in plan['batches'] for path in batch['files'])
            if wheel['path'] in planned:
                raise ValueError('The wheel source is owned by the builder, not by a generation phase')
            plan = dict(plan, sharedFiles=[*plan['sharedFiles'], wheel])
        if owned_native_kyc:
            require_native_kyc_ownership(plan['sharedFiles'])
            planned = set(plan['assemblyFiles']) | {path for batch in plan['batches'] for path in batch['files']}
            if owned_native_kyc[0]['path'] in planned:
                raise NativeKycOwnershipError('Plan claims builder-owned KycFormOptions')
            plan = dict(plan, sharedFiles=[*plan['sharedFiles'], *owned_native_kyc])
        if owned_android_port:
            planned = {file['path'] for file in plan['sharedFiles']} | set(plan['assemblyFiles'])
            planned.update(path for batch in plan['batches'] for path in batch['files'])
            if owned_android_port['path'] in planned:
                raise NativeKycOwnershipError('Plan claims builder-owned Android business port')
            plan = dict(plan, sharedFiles=[*plan['sharedFiles'], owned_android_port])
        if config.platform == 'flutter':
            from .native_navigation import validate_flutter_back_dispatch
            validate_flutter_back_dispatch(plan['sharedFiles'])
            if owned_flutter_ports:
                require_business_port_ownership(plan['sharedFiles'])
                planned = set(plan['assemblyFiles']) | {path for batch in plan['batches'] for path in batch['files']}
                if FLUTTER_APP_HOST not in plan['assemblyFiles']:
                    raise ValueError(f'Flutter assembly must provide {FLUTTER_APP_HOST}')
                if reserved := planned.intersection(item['path'] for item in owned_flutter_ports):
                    raise FlutterBusinessOwnershipError(f'Plan claims builder-owned business paths: {sorted(reserved)}')
                plan = dict(plan, sharedFiles=[*plan['sharedFiles'], *owned_flutter_ports])
            if owned_kyc:
                require_kyc_source_ownership(plan['sharedFiles'])
                planned = set(plan['assemblyFiles']) | {path for batch in plan['batches'] for path in batch['files']}
                if claimed := planned.intersection(item['path'] for item in owned_kyc):
                    raise FlutterKycOwnershipError('Flutter plan claims builder-owned paths: ' + ', '.join(sorted(claimed)))
                for batch in plan['batches']:
                    for entry in batch['entryPoints']:
                        if entry['screen'] in kyc_screens and not any(
                            item['type'].strip().rstrip('?').rsplit('.', 1)[-1] == 'KycBindings'
                            for item in entry['parameters']
                        ):
                            raise ValueError(f"Flutter KYC entry {entry['screen']} requires a KycBindings parameter")
                plan = dict(plan, sharedFiles=[*plan['sharedFiles'], *owned_kyc])
        return plan

    plan=request('plan',plan_prompt,validate_generation_plan)
    merged={f['path']:f for f in plan['sharedFiles']};contracts=[]
    catalog_data_paths = {CATALOG_PATH, *(file['path'] for file in owned_native_kyc)}
    shared_api = source_contract_index([file for file in plan['sharedFiles'] if file['path'] not in catalog_data_paths])
    shared_json=json.dumps(shared_api,ensure_ascii=False)
    def generate_batch(batch,group):
        clone=scoped_config(config,group,registry)
        subset=[compact_screen(s) for s in group]
        subset_features=[dict(f,screens=[name for name in f.get('screens',[]) if name in batch['screens']]) for f in features]
        subset_features=[f for f in subset_features if f['screens']]
        prompt=b.generate_code_prompt(clone,subset,subset_features,navigation)+f'''
BATCH OWNERSHIP CONTRACT (this partial-generation scope overrides full-project output instructions):
{json.dumps(batch,ensure_ascii=False)}
Shared declaration/resource contracts already generated; import their exact APIs, do not emit or modify them:
{shared_json}
Generate only this batch's owned files and, for Compose, ui_binding_manifest.json containing only this batch's persistent page IDs.
Implement every supplied state and HTML UI faithfully, including owned components, callbacks and typed UI receivers.
Do not implement application navigation/activities here; implement the planned screen signatures exactly and leave navigation to assembly.
No cross-batch screen delegation or invented source imports; only use planned shared files, builder-supplied APIs from the interaction rules, native dependencies and this batch's own files.
Raw HTML/state descriptions:\n{b.code_generation_html_index(group,clone)}
Binding event contracts:\n{b.code_generation_binding_screen_rules(clone)}
'''
        ids=clone.ui_binding_registry.get('activePageIds',[]) if config.platform=='compose' else None
        def validate_batch(result):
            files=validate_phase_files(result,batch['files'],ids)
            if config.platform == 'android':
                from .android_phone_input import normalize_android_phone_files
                files = normalize_android_phone_files(files)
                from .android_business_ownership import expose_page_business_callbacks
                files = expose_page_business_callbacks(files)
                validate_android_theme_sources(files)
                validate_wheel_sources([*plan['sharedFiles'], *files], config.namespace,
                                       required=bool(android_wheel_pages.intersection(batch['screens'])),
                                       owner_paths=batch['files'])
            validate_main_container_sources(files, navigation, config.platform, phase='batch')
            if owned_android_port is not None:
                from .native_business_ports import native_business_evidence
                try:
                    native_business_evidence(files, owned_android_port, navigation)
                except ValueError as error:
                    raise PhaseValidationError(str(error), [
                        file['path'] for file in files if file['path'].endswith(('.kt', '.java'))
                    ]) from error
            if owned_native_kyc and (conflicts := native_kyc_conflicts(files)):
                raise PhaseValidationError('Use the builder-owned KycFormOptions: ' + str(conflicts), list(conflicts))
            if owned_native_kyc:
                native_sources = {file['path']: file['content'] for file in files
                                  if file['path'].endswith(('.kt', '.java'))}
                if missing := missing_native_kyc_calls(design, native_sources.values(), batch['screens']):
                    raise PhaseValidationError(
                        'Native KYC pages must call the builder-owned KycFormOptions APIs: ' + ', '.join(missing),
                        list(native_sources),
                    )
            if config.platform == 'flutter':
                from .native_navigation import validate_flutter_back_dispatch
                validate_flutter_back_dispatch(files)
                if owned_flutter_ports:
                    require_business_port_ownership(files)
                if owned_kyc:
                    try:
                        require_kyc_source_ownership(files)
                    except FlutterKycOwnershipError as error:
                        raise PhaseValidationError(str(error), error.paths) from error
            collect_prototype_wiring(files, navigation)
            sources_by_path = {file['path']: file['content'] for file in files} if kyc_screens else {}
            for entry in batch['entryPoints']:
                if entry['screen'] in kyc_screens and not references_kyc_bindings(sources_by_path[entry['path']]):
                    raise PhaseValidationError('Flutter KYC page must use the builder-owned KycBindings', [entry['path']])
                try:
                    validate_entry_points(files,[entry],config.platform)
                except ValueError as error:
                    raise PhaseValidationError(str(error), [entry['path']]) from error
            if ids is not None:
                contract=next(json.loads(f['content']) for f in files if f['path']=='ui_binding_manifest.json')
                problems=coverage_issues(contract,clone.ui_binding_registry)
                if problems:raise PhaseValidationError(f'Incomplete batch event contracts: {problems}', ['ui_binding_manifest.json'])
                try:
                    checked=validate_builder2_ui_contract(plan['sharedFiles']+files,clone.ui_binding_registry)
                except PhaseValidationError as error:
                    scope={f['path'] for f in files}
                    raise PhaseValidationError(str(error), [path for path in error.repair_paths if path in scope]) from error
                owned_paths={f['path'] for f in files}
                files=[f for f in checked if f['path'] in owned_paths]
            # Detect forbidden backend code/leaked prompt text before caching the page batch.
            forbidden=b.find_forbidden_network_code(files)+b.find_prompt_text_leakage(files)
            if forbidden:raise_located_file_error(f'Invalid page implementation: {forbidden}',forbidden,[f['path'] for f in files])
            from .kyc_exit_navigation import validate_kyc_exit_navigation
            batch_navigation = dict(navigation, actions=[action for action in navigation.get('actions', [])
                if action.get('kycExit') and set(action['kycExit'].get('flowPages', [])) & set(batch['screens'])])
            validate_kyc_exit_navigation(plan['sharedFiles'] + files, batch_navigation, config.platform,
                                         require_effect=False)
            result['files'] = files
            return files
        response_paths = [*batch['files'], *(['ui_binding_manifest.json'] if ids is not None else [])]
        return request(batch['id'],prompt,validate_batch,response_paths)
    if execution_mode=='parallel':
        results={}
        error=None
        with ThreadPoolExecutor(max_workers=workers,thread_name_prefix='builder2-codegen') as executor:
            futures={executor.submit(generate_batch,batch,group):i for i,(batch,group) in enumerate(zip(plan['batches'],groups))}
            for future in as_completed(futures):
                if future.cancelled():
                    continue
                try:
                    results[futures[future]]=future.result()
                except Exception as failure:
                    if error is None:
                        error=failure
                        # Pending batches are skipped; running ones finish and keep their caches.
                        for pending in futures:
                            pending.cancel()
        if error is not None:
            raise error
        batch_files=[results[i] for i in range(len(groups))]
    elif execution_mode=='serial':
        batch_files=[generate_batch(batch,group) for batch,group in zip(plan['batches'],groups)]
    else:
        raise ValueError('execution_mode must be parallel or serial')
    for files in batch_files:
        for f in files:
            if f['path']=='ui_binding_manifest.json':contracts.append(json.loads(f['content']))
            else:merged[f['path']]=f
    shared_paths={f['path'] for f in plan['sharedFiles']}
    page_files=[f for f in merged.values() if f['path'] not in shared_paths]
    business_ownership_rules = ''
    if config.platform == 'android':
        from .android_business_ownership import expose_page_business_callbacks, business_ownership_prompt
        page_files = expose_page_business_callbacks(page_files)
        merged.update({file['path']: file for file in page_files})
        business_ownership_rules = business_ownership_prompt(page_files)
    api=(public_api_index(page_files,config.platform) if config.platform=='compose'
         else source_contract_index(page_files)) + shared_api
    assembly_prompt=f'''Generate the complete native application host/navigation assembly for namespace {config.namespace}.
Only output files owned by assembly: {json.dumps(plan['assemblyFiles'])}.
All page/model/shared files already exist. Do not replace or re-emit them. Use their exact public APIs below.
App requirements:\n{config.description}
Platform requirements (apply to all files in this phase):\n{config.platform_description}\n{BUILDER2_ASYNC_RULES}
{UI_GENERATION_SCOPE}
{INTERACTION_GENERATION_RULES}
{main_container_rules}
{android_theme_rules}
{PROTOTYPE_WIRING_RULES}
{prototype_navigation_rules}
{flutter_host_rules}
{native_catalog_rules}
{android_port_rules}
Local configuration:\n{json.dumps(local,ensure_ascii=False)}
Navigation:\n{navigation_context}
Exact page entry point plan:\n{json.dumps([x['entryPoints'] for x in plan['batches']],ensure_ascii=False)}
Actual generated interfaces/imports:\n{json.dumps(api,ensure_ascii=False)}
Compose: provide a public AppNavHost() in {config.namespace}. Connect every required callback/input without empty defaults,
removing inputs, inventing credentials/consent state, or navigating as if backend operations succeeded.
Render each planned screen in its own entry<XxxRoute> inside the NavDisplay entryProvider.
For callback-bearing host properties, declare the public interface type explicitly and use private typed backing fields for callbacks that reference the same port. Avoid recursive inferred property types.
Use page draft and platform state; preserve startup completion and caller context. Keep business
result handling as integration inputs and continue any declared prototype flow without a backend.
Do not emit ui_binding_manifest.json: per-page contracts are already collected.
Return strict {{"files":[{{"path":"owned path","content":"complete source"}}]}}.
'''
    if business_ownership_rules:
        assembly_prompt += business_ownership_rules
    if config.platform == 'android' and any(action.get('kycExit') for action in navigation.get('actions', [])):
        assembly_prompt += ("\nKYC LOCAL EXIT OWNERSHIP: the validated page batches already own their close methods and Dialog listeners. "
                            "Do not add a second @builder2-local-navigation marker, reflect private page/overlay fields, "
                            "or replace retentionClose listeners from assembly. Preserve the page's existing method; "
                            "assembly may provide ordinary public navigation receivers only.\n")
    original_pages=list(merged.values())
    def validate_assembly(result):
        emitted=validate_phase_files(result,plan['assemblyFiles'])
        if config.platform == 'android':
            from .kyc_exit_navigation import reconcile_assembly_kyc_exit
            emitted = reconcile_assembly_kyc_exit(original_pages, emitted, navigation, config.platform)
            result['files'] = emitted
            from .android_business_ownership import reuse_page_business_callbacks, reject_remaining_assembly_owners
            emitted = reuse_page_business_callbacks(page_files, emitted)
            reject_remaining_assembly_owners(page_files, emitted)
            result['files'] = emitted
        combined=list(merged.values())+emitted
        if config.platform=='compose':
            from .compose_utils import validate_compose_screen_contracts_preserved
            validate_compose_screen_contracts_preserved(original_pages,combined,config.namespace)
        if contracts:
            contract={'schemaVersion':1,'kind':'ui_binding_manifest','pages':[p for c in contracts for p in c['pages']],
                      'unresolved':[u for c in contracts for u in c.get('unresolved',[])]}
            problems=coverage_issues(contract,registry)
            if problems:raise ValueError(f'Incomplete merged UI binding contracts: {problems}')
            combined.append({'path':'ui_binding_manifest.json','content':json.dumps(contract,ensure_ascii=False)})
        try:
            validated = b.validate_generated_project_files(config,screens,combined,navigation=navigation)
            collect_prototype_wiring(validated, navigation)
            if config.platform == 'compose':
                validate_builder2_compose_navigation_inputs(config, navigation, validated)
            elif navigation.get('prototypePageIndex'):
                validate_native_prototype_navigation(config.platform, validated, navigation)
            return validated
        except PhaseValidationError as error:
            foreign = sorted(set(error.repair_paths) - set(plan['assemblyFiles']))
            if foreign:
                owners = {f['path']: 'plan/sharedFiles' for f in plan['sharedFiles']}
                owners.update({path: batch['id'] for batch in plan['batches'] for path in batch['files']})
                raise ValueError('Assembly validation found upstream source issues; repair in the owning phase: '
                                 + ', '.join(f'{path} ({owners.get(path, "builder")})' for path in foreign)
                                 + f'; original error: {error}') from error
            raise
    result=request('assembly',assembly_prompt,validate_assembly,plan['assemblyFiles'])
    progress['status']='complete';report()
    return result
