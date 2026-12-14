"""Versioned, package-owned UI stacks. Design inputs cannot select technology."""

import hashlib
import json
import re
from pathlib import Path


RESOURCE_ROOT = Path(__file__).parent / 'resources/technical_baselines'


def technical_baseline(platform):
    registry = json.loads((RESOURCE_ROOT / 'registry.json').read_text(encoding='utf-8'))
    if platform not in registry['platforms']:
        raise ValueError(f'Unsupported UI platform: {platform}')
    profile = dict(registry['platforms'][platform], schemaVersion=registry['schemaVersion'],
                   version=registry['version'], platform=platform)
    profile['toolchain'] = {'agp': '9.5.1', 'gradle': '9.9.2', 'kotlin': '2.4.21',
                            'jdk': 21, 'jvmTarget': 17}
    if platform == 'compose':
        profile['toolchain']['composeBom'] = '2026.11.01'
    prompt = (RESOURCE_ROOT / profile.pop('promptFile')).read_text(encoding='utf-8')
    profile['promptSha256'] = hashlib.sha256(prompt.encode()).hexdigest()
    # Changes to the implementation or templates invalidate previously verified code.
    digest = hashlib.sha256(Path(__file__).read_bytes())
    template = Path(__file__).parent / 'template'
    for path in sorted(template.rglob('*')):
        if path.is_file():
            digest.update(path.relative_to(template).as_posix().encode())
            digest.update(path.read_bytes())
    profile['implementationSha256'] = digest.hexdigest()
    return profile


def platform_requirements(platform):
    registry = json.loads((RESOURCE_ROOT / 'registry.json').read_text(encoding='utf-8'))
    profile = technical_baseline(platform)
    prompt = (RESOURCE_ROOT / registry['platforms'][platform]['promptFile']).read_text(encoding='utf-8')
    return f"TECHNICAL BASELINE: {profile['id']}\n" + prompt


def require_mvvm(architecture):
    if str(architecture or 'MVVM').strip().upper() != 'MVVM':
        raise ValueError('Framework 2 UI baselines support MVVM only; choose a platform, not an architecture')
    return 'MVVM'


def validate_baseline_files(platform, files):
    """Reject competing stacks and changed pinned dependencies before publication."""
    from .agp9_kotlin import validate_agp9_files
    validate_agp9_files(files)
    profile = technical_baseline(platform)
    issues = []
    for item in files:
        path, source = item['path'].replace('\\', '/'), item['content']
        if path.endswith('gradle/libs.versions.toml') and platform != 'flutter':
            import tomllib
            actual = tomllib.loads(source)
            expected = tomllib.loads((Path(__file__).parent / 'template' / platform /
                                     'gradle/libs.versions.toml').read_text(encoding='utf-8'))
            for name, version in expected['versions'].items():
                if actual.get('versions', {}).get(name) != version:
                    issues.append(f'{path}: template version {name} must be {version}')
            for library in actual.get('libraries', {}).values():
                name = library.get('module') or f"{library.get('group')}:{library.get('name')}"
                if platform == 'compose' and name.startswith('androidx.navigation:'):
                    issues.append(f'{path}: Navigation 2 conflicts with the Nav3 baseline')
                if name in profile['dependencies']:
                    version = library.get('version')
                    if isinstance(version, dict):
                        version = actual.get('versions', {}).get(version.get('ref'))
                    if version != profile['dependencies'][name]:
                        issues.append(f'{path}: {name} must be {profile["dependencies"][name]}')
        if path.endswith('gradle-wrapper.properties'):
            for match in re.finditer(r'gradle-([^/\s]+)-(?:bin|all)\.zip', source):
                if match[1] != profile['toolchain']['gradle']:
                    issues.append(f'{path}: Gradle must be {profile["toolchain"]["gradle"]}')
        if path.endswith(('.kts', '.gradle')):
            for plugin, version in profile.get('plugins', {}).items():
                for match in re.finditer(rf'id\(["\']{re.escape(plugin)}["\']\)\s+version\s+["\']([^"\']+)["\']', source):
                    if match[1] != version:
                        issues.append(f'{path}: {plugin} must be {version}')
        if path.endswith(('.kt', '.java', '.dart', '.kts', '.gradle', '.toml', '.yaml')):
            # Ignore prose comments, but keep imports and dependency literals.
            source = re.sub(r'/\*[\s\S]*?\*/|(?m:^\s*//[^\n]*$)', '', source)
            prohibited = [r'\b(?:dagger\.hilt|org\.koin|com\.arkivanov)\b']
            prohibited += [r'(?:com\.google\.dagger|io\.insert-koin)',
                           r'\b(?:hilt|koin)\s*[-.]']
            if platform == 'compose':
                prohibited += [r'\bandroidx\.navigation\b', r'androidx-navigation(?:-|\.)',
                               r'\bandroidx\.lifecycle\.(?:MutableLiveData|LiveData)\b',
                               r'\b(?:MutableStateFlow|StateFlow)\s*[<(]']
            elif platform == 'android':
                prohibited += [r'\bandroidx\.(?:navigation|compose)\b', r'androidx-(?:navigation|compose)']
            else:
                prohibited += [r'package:(?:flutter_riverpod|riverpod|riverpod_annotation|hooks_riverpod|flutter_bloc|bloc|get|get_it|provider|mobx|flutter_mobx|auto_route|flutter_modular|beamer)/',
                               r'(?m:^\s*(?:flutter_riverpod|riverpod|riverpod_annotation|hooks_riverpod|flutter_bloc|bloc|get|get_it|provider|mobx|flutter_mobx|riverpod_generator|auto_route|flutter_modular|beamer)\s*:)',
                               r'(?m:^dependency_overrides\s*:)']
            if any(re.search(pattern, source) for pattern in prohibited):
                issues.append(f'{path}: technology conflicts with {profile["id"]}')
            if platform != 'flutter' and path.endswith('.java') and not path.endswith('/builder2/Builder2WheelScrollView.java'):
                issues.append(f'{path}: application source must use Kotlin')
            for dependency, version in profile['dependencies'].items():
                if platform == 'flutter' and path.endswith('.yaml'):
                    match = re.search(rf'(?m:^\s*{re.escape(dependency)}\s*:\s*([^\n#]+))', source)
                    if match and match[1].strip().strip('\"\'') != version:
                        issues.append(f'{path}: {dependency} must be {version}')
                elif path.endswith(('.kts', '.gradle', '.toml')):
                    for match in re.finditer(rf'{re.escape(dependency)}:([^\"\'\s)]+)', source):
                        if match[1] != version:
                            issues.append(f'{path}: {dependency} must be {version}')
    if issues:
        raise ValueError('UI technical baseline violation: ' + '; '.join(issues))


def project_baseline_files(project):
    root = Path(project)
    excluded = {'build', '.gradle', '.dart_tool', '.git'}
    return [{'path': path.relative_to(root).as_posix(), 'content': path.read_text(encoding='utf-8')}
            for path in root.rglob('*') if path.is_file() and not excluded.intersection(path.relative_to(root).parts)
            and path.suffix in {'.kt', '.java', '.dart', '.kts', '.gradle', '.toml', '.yaml', '.properties'}
            and not path.name.endswith('.g.dart')]


def enforce_project_baseline(config, *, validate_only=False):
    """Materialize mandatory pinned libraries, then verify repaired source on disk."""
    profile = technical_baseline(config.platform)
    require_mvvm(config.architecture)
    root = Path(config.project_dir)
    validate_baseline_files(config.platform, project_baseline_files(root))
    if config.platform == 'flutter':
        import yaml
        path = root / 'pubspec.yaml'
        data = yaml.safe_load(path.read_text(encoding='utf-8'))
        changed = False
        for name, version in profile['dependencies'].items():
            section = 'dependencies' if name == 'go_router' else 'dev_dependencies'
            actual = data.setdefault(section, {}).get(name)
            if actual != version:
                if validate_only:
                    raise ValueError(f'UI baseline requires {name}: {version}')
                data[section][name] = version
                changed = True
        if changed:
            path.write_text(yaml.safe_dump(data, sort_keys=False, allow_unicode=True), encoding='utf-8')
    else:
        path = root / 'app/build.gradle.kts'
        source = path.read_text(encoding='utf-8')
        for plugin, version in profile.get('plugins', {}).items():
            declared = (f'id("{plugin}") version "{version}"' in source or
                        'alias(libs.plugins.kotlin.serialization)' in source)
            if not declared:
                if validate_only:
                    raise ValueError(f'UI baseline plugin missing: {plugin}')
                source, count = re.subn(r'\bplugins\s*\{',
                    lambda m: m[0] + f'\n    id("{plugin}") version "{version}"\n', source, count=1)
                if count != 1:
                    raise ValueError('UI baseline requires an explicit Gradle plugins block')
                path.write_text(source, encoding='utf-8')
        missing = [f'    implementation("{name}:{version}")' for name, version in profile['dependencies'].items()
                   if f'{name}:{version}' not in source]
        if missing:
            if validate_only:
                raise ValueError('UI baseline dependencies missing: ' + ', '.join(missing))
            source += '\n// Framework-owned UI baseline dependencies\ndependencies {\n' + '\n'.join(missing) + '\n}\n'
            path.write_text(source, encoding='utf-8')
        constraints = '\n'.join(
            f'        implementation("{name}:{version}") {{ version {{ strictly("{version}") }} }}'
            for name, version in profile['dependencies'].items())
        block = '\n// Framework-owned UI baseline version constraints\ndependencies {\n    constraints {\n' + constraints + '\n    }\n}\n'
        if block not in source:
            if validate_only:
                raise ValueError('UI baseline version constraints missing')
            path.write_text(source + block, encoding='utf-8')
    return profile
