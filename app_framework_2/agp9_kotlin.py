"""Deterministic AGP 9 built-in Kotlin compatibility for generated build files."""

import re
import tomllib
from pathlib import Path


RULES = '''
AGP 9 BUILT-IN KOTLIN:
- Kotlin support is built into com.android.application. Never apply org.jetbrains.kotlin.android,
  kotlin-android, kotlin("android"), or a version-catalog alias for that plugin.
- Keep Compose and serialization compiler plugins; they are separate supported plugins.
- Use kotlin { compilerOptions { jvmTarget = org.jetbrains.kotlin.gradle.dsl.JvmTarget.JVM_17 } }.
  Do not generate the removed android.kotlinOptions DSL or disable built-in Kotlin/new DSL.
'''


def _aliases(files):
    aliases = {'kotlin.android', 'kotlinAndroid'}
    for item in files:
        if isinstance(item, list):
            aliases.update(_aliases(item))
            continue
        if item['path'].endswith('libs.versions.toml'):
            data = tomllib.loads(item['content'])
            aliases.update(re.sub(r'[-_]', '.', name) for name, plugin in data.get('plugins', {}).items()
                           if plugin.get('id') in {'org.jetbrains.kotlin.android', 'kotlin-android'})
    return aliases


def _obsolete_requests(source, aliases):
    from .compose_utils import _compose_vm_mask, _compose_vm_close
    mask = _compose_vm_mask(source)
    plugin = r'(?:org\.jetbrains\.kotlin\.android|kotlin-android)'
    patterns = [rf'\bid\s*(?:\(\s*["\']{plugin}["\']\s*\)|["\']{plugin}["\'])',
                r'\bkotlin\s*\(\s*["\']android["\']\s*\)',
                rf'\bapply\s*(?:\(\s*plugin\s*=\s*["\']{plugin}["\']\s*\)|plugin\s*:\s*["\']{plugin}["\'])']
    patterns += [rf'\balias\s*\(\s*libs\.plugins\.{re.escape(alias)}\s*\)' for alias in aliases]
    spans = []
    for pattern in patterns:
        for match in re.finditer(pattern, source):
            if not mask[match.start():match.start() + 1].strip():
                continue  # A matching comment/string is not a plugin request.
            end = match.end()
            # Plugin DSL version/apply suffixes belong to the removed request.
            while suffix := re.match(r'\s*(?:version\s*(["\'][^"\']+["\']|\()|apply\s+(?:false|true))', source[end:]):
                end += suffix.end()
                if suffix[1] == '(':
                    end = _compose_vm_close(mask, end - 1) + 1
            spans.append((match.start(), end))
    return sorted(set(spans))


def normalize_agp9_files(files, *, aliases=None):
    from .compose_utils import _compose_vm_mask, _compose_vm_close
    aliases = _aliases(files) if aliases is None else aliases
    result = []
    for item in files:
        if isinstance(item, list):
            result.append(normalize_agp9_files(item, aliases=aliases))
            continue
        source = item['content']
        if item['path'].endswith(('.gradle.kts', '.gradle')):
            for start, end in reversed(_obsolete_requests(source, aliases)):
                source = source[:start] + source[end:]
            mask = _compose_vm_mask(source)
            sections = list(re.finditer(r'\bkotlinOptions\s*\{', mask))
            if sections and not item['path'].endswith('.kts'):
                raise ValueError('AGP 9 baseline requires Kotlin DSL for kotlinOptions migration: ' + item['path'])
            for section in reversed(sections):
                end = _compose_vm_close(mask, section.end() - 1)
                body = source[section.end():end].strip()
                if not re.fullmatch(r'jvmTarget\s*=\s*(?:["\']17["\']|JavaVersion\.VERSION_17\.toString\(\))\s*;?', body):
                    raise ValueError('AGP 9 baseline cannot migrate unsupported kotlinOptions: ' + item['path'])
                source = source[:section.start()] + source[end + 1:]
            if sections and 'JvmTarget.JVM_17' not in source:
                source += '\nkotlin {\n    compilerOptions {\n        jvmTarget = org.jetbrains.kotlin.gradle.dsl.JvmTarget.JVM_17\n    }\n}\n'
        result.append(dict(item, content=source))
    return result


def validate_agp9_files(files):
    from .compose_utils import _compose_vm_mask
    aliases = _aliases(files)
    for item in files:
        if item['path'].endswith(('.gradle.kts', '.gradle')):
            if _obsolete_requests(item['content'], aliases) or re.search(r'\bkotlinOptions\s*\{', _compose_vm_mask(item['content'])):
                raise ValueError('AGP 9 built-in Kotlin contract violated: ' + item['path'])
        if item['path'].endswith('gradle.properties') and re.search(
            r'(?m)^\s*android\.(?:builtInKotlin|newDsl)\s*=\s*false\s*$', item['content']):
            raise ValueError('AGP 9 built-in Kotlin/new DSL must remain enabled: ' + item['path'])


def normalize_agp9_project(config):
    root = Path(config.project_dir)
    if config.platform == 'flutter':
        root = root / 'android'
    paths = sorted({*root.glob('*.gradle.kts'), *root.glob('*.gradle'),
                    *root.glob('app/*.gradle.kts'), *root.glob('app/*.gradle'),
                    *root.glob('gradle/libs.versions.toml'), *root.glob('gradle.properties')})
    files = [{'path': p.relative_to(root).as_posix(), 'content': p.read_text(encoding='utf-8')} for p in paths]
    normalized = normalize_agp9_files(files)
    validate_agp9_files(normalized)
    for before, after, path in zip(files, normalized, paths):
        if before['content'] != after['content']:
            path.write_text(after['content'], encoding='utf-8')
