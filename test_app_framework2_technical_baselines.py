from pathlib import Path

import pytest

from app_framework_2.app_config import AppConfig
from app_framework_2 import app_builder2 as builder
from app_framework_2.builder2_utils import Builder2BuildRepairPolicy
from app_framework_2.technical_baselines import (
    enforce_project_baseline, platform_requirements, technical_baseline, validate_baseline_files,
)


def config(tmp_path, platform, **options):
    return AppConfig(appid='sample', app_version='1', appname='Sample',
                     packagename='sample.app', platform=platform, architecture='MVVM',
                     design_dir=tmp_path, try_build=False, use_cache=False, version='1',
                     output=tmp_path / 'out', llm_provider=None, description_override='UI', **options)


@pytest.mark.parametrize('platform', ['android', 'compose', 'flutter'])
def test_external_platform_prompt_is_never_read_or_used(tmp_path, monkeypatch, platform):
    prompt = tmp_path / f'platform_{platform}_prompt.txt'
    prompt.write_text('Use Java, MVI, Nav3, Bloc and GetX')
    original = Path.read_text

    def guarded(path, *args, **kwargs):
        if path == prompt:
            raise AssertionError('External technology prompt was read')
        return original(path, *args, **kwargs)

    monkeypatch.setattr(Path, 'read_text', guarded)
    actual = config(tmp_path, platform)
    assert actual.platform_description == builder.builder2_platform_description(tmp_path, platform)
    assert actual.technical_baseline['language'] == actual.language
    assert actual.technical_baseline['architecture'] == 'MVVM'


def test_unsupported_architecture_and_custom_prompt_cannot_bypass_baseline(tmp_path):
    with pytest.raises(ValueError, match='cannot override'):
        config(tmp_path, 'compose', platform_description_override='Nav3')
    for architecture in ('MVI', 'MVP'):
        with pytest.raises(ValueError, match='MVVM only'):
            builder.create(str(tmp_path), 'compose', 'sample', '1', 'Sample', 'sample.app', architecture)


@pytest.mark.parametrize('platform,path,source', [
    ('compose', 'Page.kt', 'import androidx.navigation.compose.NavHost'),
    ('compose', 'Page.kt', 'val state = MutableStateFlow("")'),
    ('android', 'Page.java', 'class Page {}'),
    ('android', 'Page.kt', 'import androidx.navigation.compose.NavHost'),
    ('flutter', 'lib/page.dart', "import 'package:flutter_bloc/flutter_bloc.dart';"),
    ('flutter', 'pubspec.yaml', 'dependencies:\n  get: 4.0.0\n'),
    ('flutter', 'pubspec.yaml', 'dependencies:\n  go_router: ^18.1.3\n'),
    ('compose', 'app/build.gradle.kts', 'implementation("androidx.navigation:navigation-compose:2.8.0")'),
])
def test_generated_and_repair_sources_reject_stack_drift(tmp_path, platform, path, source):
    with pytest.raises(ValueError, match='baseline violation'):
        validate_baseline_files(platform, [{'path': path, 'content': source}])
    actual = config(tmp_path, platform)
    assert Builder2BuildRepairPolicy(actual).patch_rejections({}, {path: source.encode()})
    assert technical_baseline(platform)['id'] in Builder2BuildRepairPolicy(actual).extra_instructions()


@pytest.mark.parametrize('platform', ['compose', 'android', 'flutter'])
def test_materialize_pinned_dependencies_and_verify_actual_project(tmp_path, platform):
    actual = config(tmp_path, platform)
    root = actual.project_dir
    root.mkdir(parents=True)
    if platform == 'flutter':
        target = root / 'pubspec.yaml'
        target.write_text('name: sample\ndependencies:\n  flutter:\n    sdk: flutter\nflutter:\n  uses-material-design: true\n')
    else:
        target = root / 'app/build.gradle.kts'
        target.parent.mkdir()
        target.write_text('plugins {}\nandroid {}\n')
    with pytest.raises(ValueError, match='baseline'):
        enforce_project_baseline(actual, validate_only=True)
    enforce_project_baseline(actual)
    first = target.read_bytes()
    enforce_project_baseline(actual)
    assert target.read_bytes() == first
    enforce_project_baseline(actual, validate_only=True)
    name, version = next(iter(actual.technical_baseline['dependencies'].items()))
    target.write_text(target.read_text().replace(version, '0.0.0'))
    with pytest.raises(ValueError, match='baseline'):
        enforce_project_baseline(actual, validate_only=True)


def test_external_prompt_changes_do_not_invalidate_ui_cache(tmp_path, monkeypatch):
    actual = config(tmp_path, 'compose')
    monkeypatch.setattr(builder, '_config_html_groups', lambda c: {})
    monkeypatch.setattr(builder, '_config_html_components', lambda c: [])
    before = builder.build_input_fingerprint(actual)
    (tmp_path / 'platform_compose_prompt.txt').write_text('Select Nav3')
    assert builder.build_input_fingerprint(actual) == before
    monkeypatch.setattr(builder, 'technical_baseline', lambda platform: {'id': 'next-baseline'})
    assert builder.build_input_fingerprint(actual) != before


def test_cli_does_not_require_technical_details(monkeypatch, tmp_path):
    captured = {}
    monkeypatch.setattr(builder, 'create', lambda **kwargs: captured.update(kwargs))
    monkeypatch.setattr('sys.argv', ['app_builder2', str(tmp_path), '--platform', 'flutter',
                                   '--appid', 'sample', '--appname', 'Sample', '--packagename', 'sample.app'])
    builder.main()
    assert captured['architecture'] == 'MVVM'
    assert captured['platform'] == 'flutter'


def test_catalog_alias_cannot_hide_wrong_navigation_version():
    template = Path('app_framework_2/template/compose/gradle/libs.versions.toml').read_text()
    wrong = template + '\n[libraries.hidden-router]\nmodule = "androidx.navigation3:navigation3-ui"\nversion = "1.0.1"\n'
    with pytest.raises(ValueError, match='navigation3-ui must be'):
        validate_baseline_files('compose', [{'path': 'gradle/libs.versions.toml', 'content': wrong}])
    with pytest.raises(ValueError, match='template version'):
        validate_baseline_files('compose', [{'path': 'gradle/libs.versions.toml',
                                             'content': template.replace('9.5.1', '8.0.0')}])
    with pytest.raises(ValueError, match='Gradle must be'):
        validate_baseline_files('compose', [{'path': 'gradle/wrapper/gradle-wrapper.properties',
                                             'content': 'distributionUrl=https://example/gradle-8.0-bin.zip'}])
