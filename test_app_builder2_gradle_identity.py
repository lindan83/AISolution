from pathlib import Path
from types import SimpleNamespace

import pytest

from app_framework_2.builder2_utils import Builder2BuildRepairPolicy, enforce_builder2_gradle_identity


CONFIG_IDENTITY = {"namespace": "com.example.source", "packagename": "example.installed"}
GENERATED = '''plugins { id("com.android.application") }
android {
    // namespace = "comment.example"
    namespace = "com.example.source"
    defaultConfig {
        applicationId = "com.example.source"
        versionCode = 2
    }
    buildTypes { debug { applicationIdSuffix = ".debug" } }
}
dependencies { implementation("sample:library:1.0") }
'''


def test_flutter_repairs_agp9_builtin_kotlin_plugin_conflict(tmp_path):
    from app_framework_2.flutter_utils import repair_flutter_android_build_script

    module = tmp_path / 'android/app/build.gradle.kts'
    module.parent.mkdir(parents=True)
    properties = tmp_path / 'android/gradle.properties'
    properties.write_text('android.builtInKotlin=true\nandroid.newDsl=true\n')
    module.write_text(GENERATED.replace('plugins { id("com.android.application") }', '''plugins {
    id("com.android.application")
    id("org.jetbrains.kotlin.android")
}''').replace('android {', '''android {
    kotlinOptions {
        jvmTarget = JavaVersion.VERSION_17.toString()
    }''', 1))
    diagnostic = "The 'org.jetbrains.kotlin.android' plugin is no longer required for Kotlin support since AGP 9.0."
    assert repair_flutter_android_build_script(tmp_path, diagnostic)['status'] == 'repaired'
    fixed = module.read_text()
    assert 'org.jetbrains.kotlin.android' not in fixed
    assert '\nandroid {' in fixed
    assert 'fun android(' not in fixed
    assert 'jvmTarget = org.jetbrains.kotlin.gradle.dsl.JvmTarget.JVM_17' in fixed
    assert 'implementation("sample:library:1.0")' in fixed
    assert 'applicationId = "com.example.source"' in fixed
    assert repair_flutter_android_build_script(tmp_path, diagnostic)['status'] == 'skipped'


@pytest.mark.parametrize('legacy_block', [
    'extensions.configure<ApplicationExtension> {',
    'fun android(configure: ApplicationExtension.() -> Unit) =\n'
    '    extensions.configure<ApplicationExtension>(configure)\n\n'
    'android {',
])
def test_legacy_flutter_dsl_normalizes_after_copy_and_identity_enforcement(tmp_path, legacy_block):
    from app_modules_integration_2.flutter_utils import ensure_flutter_android_launcher_dsl

    gradle = tmp_path / 'android/app/build.gradle.kts'
    gradle.parent.mkdir(parents=True)
    legacy = GENERATED.replace('android {', legacy_block, 1)
    gradle.write_text(legacy)
    config = SimpleNamespace(project_dir=tmp_path, platform='flutter', **CONFIG_IDENTITY)
    enforce_builder2_gradle_identity(config)
    expected = gradle.read_text()
    assert '\nandroid {\n' in expected
    assert 'fun android(' not in expected
    assert 'extensions.configure' not in expected
    assert 'applicationId = "example.installed"' in expected
    enforce_builder2_gradle_identity(config, validate_only=True)

    gradle.write_text(legacy.replace('applicationId = "com.example.source"', 'applicationId = "example.installed"'))
    assert ensure_flutter_android_launcher_dsl(tmp_path) == gradle
    assert gradle.read_text() == expected
    assert ensure_flutter_android_launcher_dsl(tmp_path) is None


@pytest.mark.parametrize(("platform", "module"), [
    ("compose", "app"), ("android", "app"), ("flutter", "android/app"),
])
def test_preserves_parameter_values_after_generated_gradle_replaces_template(tmp_path, platform, module):
    config = SimpleNamespace(project_dir=tmp_path, platform=platform, **CONFIG_IDENTITY)
    gradle = tmp_path / module / "build.gradle.kts"
    gradle.parent.mkdir(parents=True)
    gradle.write_text(GENERATED)
    enforce_builder2_gradle_identity(config)
    expected = GENERATED.replace('applicationId = "com.example.source"', 'applicationId = "example.installed"')
    assert gradle.read_text() == expected
    enforce_builder2_gradle_identity(config, validate_only=True)


@pytest.mark.parametrize(("template", "module", "platform"), [
    ("android/module_build.gradle.kts", "app", "android"),
    ("compose/module_build.gradle.kts", "app", "compose"),
    ("flutter/build.gradle.kts", "android/app", "flutter"),
])
def test_supports_existing_framework2_gradle_templates(tmp_path, template, module, platform):
    config = SimpleNamespace(project_dir=tmp_path, platform=platform, **CONFIG_IDENTITY)
    framework = Path(__file__).resolve().parent / "app_framework_2/template"
    original = (framework / template).read_text().replace("{NAMESPACE}", config.namespace)
    original = original.replace("{PACKAGE_NAME}", config.packagename)
    gradle = tmp_path / module / "build.gradle.kts"
    gradle.parent.mkdir(parents=True)
    gradle.write_text(original)
    enforce_builder2_gradle_identity(config, validate_only=True)
    assert gradle.read_text() == original


def test_supports_groovy_and_rejects_repair_that_reverts_application_id(tmp_path):
    config = SimpleNamespace(project_dir=tmp_path, platform="android", **CONFIG_IDENTITY)
    gradle = tmp_path / "app/build.gradle"
    gradle.parent.mkdir()
    original = "android { namespace('wrong.source'); defaultConfig { applicationId namespace } }\n"
    gradle.write_text(original)
    enforce_builder2_gradle_identity(config)
    updated = 'android { namespace("com.example.source"); defaultConfig { applicationId "example.installed" } }\n'
    assert gradle.read_text() == updated
    policy = Builder2BuildRepairPolicy(config)
    assert policy.patch_rejections({"app/build.gradle": updated.encode()}, {"app/build.gradle": original.encode()})
    gradle.write_text(original)
    with pytest.raises(ValueError, match="applicationId=example.installed"):
        enforce_builder2_gradle_identity(config, validate_only=True)
