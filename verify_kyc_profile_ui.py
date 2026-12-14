"""Exercise generated KYC controls with a synthetic profile in a temporary project."""

import argparse
import json
import os
from pathlib import Path
import re
import shutil
import subprocess
import tempfile
import xml.etree.ElementTree as ET

from app_framework_2.kotlin_source import functions
from app_framework_2.native_business_ports import native_business_file
from app_framework_2.native_navigation import android_page_activities
from app_framework_2.ui_render_evidence import kyc_profile_render_report

_IGNORE = {'.git', '.gradle', '.kotlin', '.dart_tool', '.idea', 'build', '.flutter-plugins-dependencies'}
_ANDROID = 'http://schemas.android.com/apk/res/android'
_TOOLS = 'http://schemas.android.com/tools'
_PACKAGE = 'builder2.probe'


def _literal(value, *, dollar=False):
    quoted = json.dumps(value, ensure_ascii=True)
    return quoted.replace('$', r'\$') if dollar else quoted


def _write(project, name, content):
    target = project / name
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_text(content, encoding='utf-8')
    return target


def _samples(check):
    for key in ('textFixture', 'enumFixture'):
        if sample := check[key]:
            yield sample


def _flutter_case(project, manifest, check):
    package = next(line.partition(':')[2].strip()
                   for line in (project / 'pubspec.yaml').read_text().splitlines()
                   if line.startswith('name:'))
    if not re.fullmatch(r'[a-z_]\w*', package):
        raise ValueError('Invalid Dart package name')
    screen = _literal(check['screen'], dollar=True)
    samples = list(_samples(check))
    mapping = ', '.join(f"{_literal(item['field'], dollar=True)}: {_literal(item['value'], dollar=True)}"
                        for item in samples)
    checks = []
    for item in samples:
        if 'label' in item:
            label = _literal(item['label'], dollar=True)
            locator = _literal(item['elementId'], dollar=True)
            checks.append(f'''    final picker = find.byKey(const ValueKey({locator}));
    expect(find.descendant(of: picker, matching: find.text({label})), findsOneWidget);''')
        else:
            field = _literal(item['field'], dollar=True)
            value = _literal(item['value'], dollar=True)
            checks.append(f'''    final input = tester.widget<EditableText>(find.descendant(
      of: find.byKey(const ValueKey({field})), matching: find.byType(EditableText), matchRoot: true,
    ));
    expect(input.controller.text, {value});''')
    prefs = 'shared_preferences:' in (project / 'pubspec.yaml').read_text(encoding='utf-8')
    prefs_imports = ("""import 'package:shared_preferences_platform_interface/in_memory_shared_preferences_async.dart';
import 'package:shared_preferences_platform_interface/shared_preferences_async_platform_interface.dart';
""" if prefs else '')
    prefs_setup = ('    SharedPreferencesAsyncPlatform.instance = InMemorySharedPreferencesAsync.empty();\n'
                   if prefs else '')
    return f"""import 'dart:async';
import 'package:flutter/material.dart';
import 'package:flutter_test/flutter_test.dart';
import 'package:{package}/app/app_host.dart';
import 'package:{package}/core/router/builder2_prototype_navigation.dart';
import 'package:{package}/shared/contracts/root_ui_bindings.dart';
{prefs_imports}

void main() {{
  testWidgets('KYC profile reaches visible values and enum labels', (tester) async {{
{prefs_setup}    final profile = Completer<Map<String, String>>();
    var calls = 0;
    Future<Map<String, String>> load() {{
      calls++;
      return profile.future;
    }}
    await tester.runAsync(() => runBuilder2App(RootUiBindings(
      kyc: KycBindings(loadProfile: load, loadCachedProfile: load),
    )));
    await tester.pump();
    final index = tester.widget<Builder2PrototypeNavigation>(find.byType(Builder2PrototypeNavigation));
    expect(index.pages.containsKey({screen}), isTrue);
    index.pages[{screen}]!();
    await tester.pump();
    await tester.pump(const Duration(milliseconds: 400));
    expect(calls, 1);
    profile.complete(<String, String>{{{mapping}}});
    await tester.pumpAndSettle();
{chr(10).join(checks)}
    expect(tester.takeException(), isNull);
  }});
}}
"""


def _compose_case(project, manifest, check):
    sidecar = manifest.get('uiBindingContract') or {}
    pages = [(page, event) for page in sidecar.get('pages', []) for event in page.get('events', [])
             if event.get('interactionId') == check['interactionId']]
    if len(pages) != 1:
        raise ValueError('A unique Compose page/event contract is required for the probe')
    page, event = pages[0]
    source = page['source']
    actions = [action for action in event.get('success', {}).get('actions', [])
               if action.get('owner', 'model') == 'model' and len(action.get('arguments', [])) == 1
               and action['arguments'][0].get('source') == 'response']
    if len(actions) != 1:
        raise ValueError('A unique Compose profile response receiver is required')
    receiver = actions[0]['method']
    model_type, symbol, model_arg = (source[key] for key in ('modelType', 'symbol', 'modelParameter'))
    if not all(re.fullmatch(r'[A-Za-z_]\w*', value) for value in (receiver, model_type, symbol, model_arg)):
        raise ValueError('Unsupported Compose probe identifiers')
    source_path = (project / source['path']).resolve()
    if not source_path.is_relative_to(project.resolve()):
        raise ValueError('Compose source path escapes project')
    code = source_path.read_text(encoding='utf-8')
    package = re.search(r'(?m)^\s*package\s+([\w.]+)', code)
    imports = re.search(r'(?m)^\s*import\s+([\w.]+\.' + model_type + r')\s*$', code)
    if package is None:
        raise ValueError('Compose package is unavailable')
    model = imports[1] if imports else f'{package[1]}.{model_type}'
    entry, = [fn for fn in functions(code) if fn['name'] == symbol]
    if any('=' not in parameter and parameter.split(':', 1)[0].strip() != model_arg
           for parameter in entry['parameters']):
        raise ValueError('Compose probe requires the model as its only mandatory entry parameter')
    samples = list(_samples(check))
    mapping = ', '.join(f"{_literal(item['field'], dollar=True)} to {_literal(item['value'], dollar=True)}"
                        for item in samples)
    assertions = '\n'.join(
        f'        compose.onNodeWithText({_literal(item.get("label", item["value"]), dollar=True)}).assertExists()'
        for item in samples
    )
    return f"""package {_PACKAGE}

import androidx.activity.ComponentActivity
import androidx.compose.runtime.LaunchedEffect
import androidx.compose.ui.test.junit4.createAndroidComposeRule
import androidx.compose.ui.test.onNodeWithText
import androidx.lifecycle.viewmodel.compose.viewModel
import {package[1]}.{symbol}
import {model}
import org.junit.Rule
import org.junit.Test

class KycProfileProbe {{
    @get:Rule val compose = createAndroidComposeRule<ComponentActivity>()

    @Test fun hydratedControls() {{
        compose.setContent {{
            val model: {model_type} = viewModel()
            LaunchedEffect(model) {{ model.{receiver}(mapOf({mapping})) }}
            {symbol}({model_arg} = model)
        }}
{assertions}
    }}
}}
"""


def _android_case(project, manifest, check):
    language = manifest['language']
    fixture = native_business_file(manifest['namespace'], language)
    target = project / fixture['path']
    if not target.is_file():
        raise ValueError('The framework Android business port is required for the probe')
    if check['interactionId'] not in (manifest.get('nativeBusinessContract') or {}).get('calls', {}):
        raise ValueError('The KYC profile has no recorded Android call')
    literal = lambda value: _literal(value, dollar=language == 'kotlin')
    samples = list(_samples(check))
    action = literal(check['interactionId'])
    if language == 'java':
        rows = '\n'.join(f'            profile.put({literal(item["field"])}, {literal(item["value"])});'
                         for item in samples)
        fake = f"""        if ({action}.equals(interactionId)) {{
            Map<String, Object> profile = new java.util.LinkedHashMap<>();
{rows}
            new android.os.Handler(android.os.Looper.getMainLooper()).post(() -> result.onSuccess(profile));
            return;
        }}
        result.onFailure("");"""
        original = '        result.onFailure("");'
    else:
        rows = ', '.join(f'{literal(item["field"])} to {literal(item["value"])}' for item in samples)
        fake = f"""        if (interactionId == {action}) {{
            android.os.Handler(android.os.Looper.getMainLooper()).post {{
                result.onSuccess(mapOf({rows}))
            }}
            return
        }}
        result.onFailure("")"""
        original = '        result.onFailure("")'
    if fixture['content'].count(original) != 1:
        raise ValueError('The deterministic Android business port has changed')
    files = [{'path': path.as_posix(), 'content': path.read_text(encoding='utf-8')}
             for path in (project / 'app/src/main').rglob('*') if path.suffix in {'.kt', '.java'}]
    activity = android_page_activities(files, {'pages': [check['screen']]})[check['screen']]
    target.write_text(fixture['content'].replace(original, fake), encoding='utf-8')
    assertions = '\n'.join(
        f'            onView(withText({_literal(item.get("label", item["value"]))})).check(matches(withText({_literal(item.get("label", item["value"]))})));'
        for item in samples
    )
    return f"""package {_PACKAGE};

import static androidx.test.espresso.Espresso.onView;
import static androidx.test.espresso.assertion.ViewAssertions.matches;
import static androidx.test.espresso.matcher.ViewMatchers.withText;
import androidx.test.core.app.ActivityScenario;
import {activity};
import org.junit.Test;

public class KycProfileProbe {{
    @Test public void hydratedControls() {{
        try (ActivityScenario<{activity.rsplit('.', 1)[-1]}> scenario = ActivityScenario.launch({activity.rsplit('.', 1)[-1]}.class)) {{
{assertions}
        }}
    }}
}}
"""


def _isolate_android(project, platform):
    """Install a separate debug ID and remove network permission in the probe copy."""
    gradle = project / 'app/build.gradle.kts'
    if not gradle.is_file():
        raise ValueError('The Android probe requires the generated Kotlin Gradle DSL')
    with gradle.open('a', encoding='utf-8') as file:
        file.write('\nandroid { buildTypes.named("debug") { applicationIdSuffix = ".kycprobe" } }\n')
    manifest = project / 'app/src/debug/AndroidManifest.xml'
    root = ET.parse(manifest).getroot() if manifest.is_file() else ET.Element('manifest')
    ET.register_namespace('android', _ANDROID)
    ET.register_namespace('tools', _TOOLS)
    for perm in list(root.findall('uses-permission')):
        if perm.get(f'{{{_ANDROID}}}name') == 'android.permission.INTERNET':
            root.remove(perm)
    ET.SubElement(root, 'uses-permission', {
        f'{{{_ANDROID}}}name': 'android.permission.INTERNET',
        f'{{{_TOOLS}}}node': 'remove',
    })
    if platform == 'compose':
        application = root.find('application')
        if application is None:
            application = ET.SubElement(root, 'application')
        name = f'{{{_ANDROID}}}name'
        if not any(item.get(name) == 'androidx.activity.ComponentActivity' for item in application.findall('activity')):
            ET.SubElement(application, 'activity', {
                name: 'androidx.activity.ComponentActivity', f'{{{_ANDROID}}}exported': 'false',
            })
    _write(project, 'app/src/debug/AndroidManifest.xml', ET.tostring(root, encoding='unicode'))


def verify(artifact, *, flutter, device=None, timeout=300):
    manifest = json.loads((artifact / 'screens_manifest.json').read_text(encoding='utf-8'))
    report = kyc_profile_render_report(manifest)
    platform = report['platform']
    for check in report['checks']:
        if not list(_samples(check)):
            check['runtimeReason'] = 'No text or enum fixture can be derived from the delivered field inventory'
            continue
        if platform in {'compose', 'android'} and not device:
            check['runtimeReason'] = 'Pass an Android emulator serial with --device'
            continue
        with tempfile.TemporaryDirectory(prefix='builder2-kyc-ui-') as directory:
            project = Path(directory) / 'project'
            started = False
            try:
                shutil.copytree(artifact / 'project', project, ignore=shutil.ignore_patterns(*_IGNORE))
                if platform == 'flutter':
                    probe = _write(project, 'test/builder2_kyc_profile_probe_test.dart',
                                   _flutter_case(project, manifest, check))
                    _run([flutter, 'pub', 'get', '--offline'], project, timeout)
                    started = True
                    _run([flutter, 'test', '--no-pub', str(probe)], project, timeout)
                elif platform in {'compose', 'android'}:
                    _isolate_android(project, platform)
                    code = (_compose_case if platform == 'compose' else _android_case)(project, manifest, check)
                    extension = 'kt' if platform == 'compose' else 'java'
                    _write(project, f'app/src/androidTest/java/builder2/probe/KycProfileProbe.{extension}', code)
                    gradle = ['./gradlew', '--offline']
                    _run([*gradle, ':app:assembleDebugAndroidTest', ':app:assembleDebug'], project, timeout)
                    started = True
                    _run([*gradle, ':app:connectedDebugAndroidTest',
                          f'-Pandroid.testInstrumentationRunnerArguments.class={_PACKAGE}.KycProfileProbe'],
                         project, timeout, environment={**os.environ, 'ANDROID_SERIAL': device})
                else:
                    raise ValueError(f'Unsupported platform: {platform}')
            except (OSError, ValueError, KeyError, subprocess.SubprocessError) as error:
                check['runtimeStatus'] = 'failed' if started else 'not_run'
                check['runtimeReason'] = str(error)
            else:
                check['runtimeStatus'] = 'passed'
    return report


def _run(command, project, timeout, *, environment=None):
    import sys
    subprocess.run(command, cwd=project, env=environment, timeout=timeout, check=True,
                   stdout=sys.stderr, stderr=sys.stderr)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('artifact', type=Path)
    parser.add_argument('--flutter', default='flutter')
    parser.add_argument('--device', help='Serial of the Android test emulator')
    parser.add_argument('--timeout', type=int, default=300)
    args = parser.parse_args()
    report = verify(args.artifact.resolve(), flutter=args.flutter, device=args.device, timeout=args.timeout)
    print(json.dumps(report, ensure_ascii=False, indent=2))
    return 0 if report['checks'] and all(row['runtimeStatus'] == 'passed' for row in report['checks']) else 1


if __name__ == '__main__':
    raise SystemExit(main())
