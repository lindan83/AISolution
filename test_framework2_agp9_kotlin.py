from types import SimpleNamespace

import pytest

from app_framework_2.agp9_kotlin import normalize_agp9_files, normalize_agp9_project, validate_agp9_files
from app_framework_2.builder2_utils import write_builder2_android_files, Builder2BuildRepairPolicy


@pytest.mark.parametrize('plugin_request', [
    'id("org.jetbrains.kotlin.android")',
    'id("org.jetbrains.kotlin.android") version "2.4.21" apply false',
    'id("kotlin-android")',
    'kotlin("android")',
    'alias(libs.plugins.kotlin.android)',
    'alias(libs.plugins.kotlinAndroid)',
    'apply(plugin = "org.jetbrains.kotlin.android")',
])
def test_generated_and_cached_plugin_is_removed_without_dropping_valid_plugins(plugin_request):
    source = 'plugins {\n id("com.android.application")\n ' + plugin_request + '\n id("org.jetbrains.kotlin.plugin.compose")\n id("org.jetbrains.kotlin.plugin.serialization")\n}\n'
    files = [{'path': 'app/build.gradle.kts', 'content': source}]
    with pytest.raises(ValueError, match='AGP 9'):
        validate_agp9_files(files)
    result = normalize_agp9_files(files)
    assert plugin_request not in result[0]['content']
    assert 'id("com.android.application")' in result[0]['content']
    assert 'id("org.jetbrains.kotlin.plugin.compose")' in result[0]['content']
    assert 'id("org.jetbrains.kotlin.plugin.serialization")' in result[0]['content']
    validate_agp9_files(result)
    assert normalize_agp9_files(result) == result


def test_custom_catalog_alias_and_comments_are_handled():
    files = [{'path': 'gradle/libs.versions.toml', 'content': '[plugins]\nold-stack = { id="org.jetbrains.kotlin.android", version="2.4.21" }\n'},
             {'path': 'app/build.gradle.kts', 'content': '// id("org.jetbrains.kotlin.android")\nplugins { alias(libs.plugins.old.stack) }\n'}]
    result = normalize_agp9_files(files)
    assert '// id("org.jetbrains.kotlin.android")' in result[1]['content']
    assert 'alias(libs.plugins.old.stack)' not in result[1]['content']
    validate_agp9_files(result)


def test_generated_jvm17_options_are_migrated_and_dependencies_preserved(tmp_path):
    source = '''plugins { id("com.android.application"); id("org.jetbrains.kotlin.android") }
android { namespace = "sample.app"; kotlinOptions { jvmTarget = "17" } }
dependencies { implementation("sample:ui:1.0") }
'''
    files = [{'path': 'app/build.gradle.kts', 'content': source}]
    config = SimpleNamespace(project_dir=tmp_path, platform='compose')
    write_builder2_android_files(config, files)
    path = tmp_path / 'app/build.gradle.kts'
    result = path.read_text()
    assert 'org.jetbrains.kotlin.android' not in result
    assert 'kotlinOptions' not in result
    assert 'JvmTarget.JVM_17' in result
    assert 'implementation("sample:ui:1.0")' in result
    normalize_agp9_project(config)
    assert path.read_text() == result
    policy = Builder2BuildRepairPolicy(config)
    issues = policy.patch_rejections({'app/build.gradle.kts': result.encode()}, {'app/build.gradle.kts': source.encode()})
    assert any('AGP 9' in issue for issue in issues)


def test_unknown_kotlin_options_are_not_silently_discarded():
    with pytest.raises(ValueError, match='unsupported kotlinOptions'):
        normalize_agp9_files([{'path': 'app/build.gradle.kts',
                              'content': 'android { kotlinOptions { customSetting = true } }'}])


@pytest.mark.parametrize('name', ['android.builtInKotlin', 'android.newDsl'])
def test_repair_cannot_disable_agp9_builtin_kotlin(name):
    with pytest.raises(ValueError, match='must remain enabled'):
        validate_agp9_files([{'path': 'gradle.properties', 'content': name + '=false\n'}])
