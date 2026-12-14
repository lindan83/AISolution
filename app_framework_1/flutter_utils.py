
# Support direct execution while keeping every project import package-local.
if __package__ in (None, ''):
    import sys as _package_sys
    from pathlib import Path as _PackagePath
    _package_sys.path.insert(0, str(_PackagePath(__file__).resolve().parent.parent))
    __package__ = 'app_framework_1'
    _package_sys.modules.setdefault(__package__ + '.' + _PackagePath(__file__).stem,
                                    _package_sys.modules[__name__])

import json
import os
import re
import shutil
import subprocess
from pathlib import Path
from typing import List, Optional, Tuple

from .common_utils import package_to_path, clean_markdown
from .app_config import AppConfig


def normalize_dart_digest_signer_contract(source: str) -> str:
    """Migrate only the producer-owned digest body; do not change signing bytes."""
    pattern = r'(class IntegritySigner\s*\{)\s*(String sign\(Uint8List data\))\s*\{\s*return convert\.base64Encode\((sha1|sha256|md5)\.convert\(data\)\.bytes\);\s*\}\s*\}'
    if not re.search(pattern, source):
        return source
    source = re.sub(r"^import ['\"]integrity_signer\.dart['\"];\s*", '', source)
    source = re.sub(pattern, lambda m: m[1] + '\n  const IntegritySigner();\n\n  String sign(Uint8List data, [String? secret]) {\n    return convert.base64Encode(' + m[3] + '.convert(data).bytes);\n  }\n}', source)
    return source


def install_flutter_api_sdk(api_manifest_path: Path, project_dir: Path) -> dict:
    """Install producer Dart bytes as a local package; keep host framework choices."""
    import hashlib
    import yaml

    manifest = json.loads(api_manifest_path.read_text(encoding='utf-8'))
    source = api_manifest_path.parent / 'source'
    lib = source / 'lib'
    sdk_name = str(manifest.get('sdkName') or '')
    snake = lambda name: re.sub(r'(?<!^)(?=[A-Z])', '_', name).lower()
    entry = snake(sdk_name) + '.dart'
    if manifest.get('language') != 'dart' or not sdk_name or not (lib / entry).is_file() or not (lib / 'sdk_api_client.dart').is_file():
        raise ValueError('Dart SDK runtime/entry is missing or incompatible')
    host_path = project_dir / 'pubspec.yaml'
    host_text = host_path.read_text(encoding='utf-8')
    host = yaml.safe_load(host_text)
    producer_path = source / 'pubspec.yaml'
    producer = yaml.safe_load(producer_path.read_text()) if producer_path.is_file() else None
    package_name = producer['name'] if producer else snake(sdk_name) + '_sdk'
    if not re.fullmatch(r'[a-z][a-z0-9_]*', package_name):
        raise ValueError('Dart SDK package name is invalid')
    relative = 'packages/' + package_name
    existing = (host.get('dependencies') or {}).get(package_name)
    if existing is not None and existing != {'path': relative}:
        raise ValueError('Dart SDK dependency conflicts with host pubspec')
    imports = set()
    for path in lib.rglob('*.dart'):
        imports.update(re.findall(r"(?:import|export)\s+['\"]package:([^/]+)/", path.read_text(encoding='utf-8')))
    if not producer:
        # Legacy producer emits lib only. Infer names, never versions/frameworks.
        producer = {'name': package_name, 'publish_to': 'none',
                    'environment': dict(host['environment']),
                    'dependencies': {name: 'any' for name in sorted(imports - {package_name})}}
    target = project_dir / relative
    target.mkdir(parents=True, exist_ok=True)
    shutil.copytree(lib, target / 'lib', dirs_exist_ok=True)
    if producer_path.is_file():
        shutil.copyfile(producer_path, target / 'pubspec.yaml')
    else:
        (target / 'pubspec.yaml').write_text(yaml.safe_dump(producer, sort_keys=False), encoding='utf-8')
    if existing is None:
        declaration = f'  {package_name}:\n    path: {relative}\n'
        match = re.search(r'^dependencies:\s*(?:#.*)?$', host_text, re.M)
        if match:
            host_text = host_text[:match.end()] + '\n' + declaration.rstrip('\n') + host_text[match.end():]
        else:
            host_text += '\ndependencies:\n' + declaration
        if yaml.safe_load(host_text).get('dependencies', {}).get(package_name) != {'path': relative}:
            raise ValueError('Dart SDK dependency insertion is not additive')
        host_path.write_text(host_text, encoding='utf-8')
    expected = {str(p.relative_to(lib)): hashlib.sha256(p.read_bytes()).hexdigest() for p in lib.rglob('*') if p.is_file()}
    actual = {str(p.relative_to(target / 'lib')): hashlib.sha256(p.read_bytes()).hexdigest() for p in (target / 'lib').rglob('*') if p.is_file()}
    if expected != actual:
        raise ValueError('Dart SDK source copy verification failed')
    source_hashes = dict(actual)
    compatibility = []
    signer = target / 'lib/integrity_signer.dart'
    if signer.is_file():
        old_signer = signer.read_text(encoding='utf-8')
        new_signer = normalize_dart_digest_signer_contract(old_signer)
        if new_signer != old_signer:
            signer.write_text(new_signer, encoding='utf-8')
            compatibility.append({'path': 'lib/integrity_signer.dart', 'reason': 'digest_signer_const_optional_secret_contract',
                                  'beforeSha256': expected['integrity_signer.dart'], 'afterSha256': hashlib.sha256(signer.read_bytes()).hexdigest()})
    from .common_utils import normalize_dart_sdk_byte_logging
    for logger in sorted((target / 'lib').glob('sdk_api_log*.dart')):
        old_logger = logger.read_text(encoding='utf-8')
        new_logger = normalize_dart_sdk_byte_logging(old_logger)
        if new_logger != old_logger:
            logger.write_text(new_logger, encoding='utf-8')
            key = str(logger.relative_to(target / 'lib'))
            compatibility.append({'path': 'lib/' + key, 'reason': 'strict_utf8_and_binary_network_logging',
                                  'beforeSha256': expected[key], 'afterSha256': hashlib.sha256(logger.read_bytes()).hexdigest()})
    contracts = {}
    for api in manifest.get('apis', []):
        stem = snake(str(api['id']))
        wrapper = lib / 'generated' / (stem + '_api.dart')
        request = lib / 'generated/entity' / (snake(str(api.get('requestEntity') or '')) + '.dart')
        if not wrapper.is_file():
            matches = [p for p in (lib / 'generated').glob('*_api.dart')
                       if re.search(r'\bclass\s+' + re.escape(str(api['id']) + 'Api') + r'\b', p.read_text())]
            if len(matches) != 1:
                continue
            wrapper = matches[0]
        text = wrapper.read_text(encoding='utf-8')
        request_class = str(api.get('requestEntity') or '')
        request_imports = re.findall(r"import ['\"](entity/[^'\"]+\.dart)['\"];", text)
        matches = [lib / 'generated' / item for item in request_imports
                   if (lib / 'generated' / item).is_file() and re.search(r'\bclass\s+' + re.escape(request_class) + r'\b', (lib / 'generated' / item).read_text())]
        if len(matches) == 1:
            request = matches[0]
        signature = re.search(r'Future<([^\n]+)>\s+execute\((' + re.escape(request_class) + r')\s+request\)', text)
        if not signature or not request.is_file() or not re.search(r'factory\s+' + re.escape(signature[2]) + r'\.fromJson\(Map<String, dynamic>\s+\w+\)', request.read_text()):
            continue
        contracts[api['originUri']] = {'apiClass': api['id'] + 'Api', 'apiFile': str(wrapper.relative_to(lib)),
                                      'requestClass': signature[2], 'requestFile': str(request.relative_to(lib)),
                                      'returnType': signature[1], 'executeMap': bool(re.search(r'executeMap\(Map<String, dynamic>\s+request\)', text))}
    return {'status': 'installed', 'packageName': package_name, 'packagePath': relative,
            'entryFile': entry, 'sdkName': sdk_name, 'sourceFileCount': len(expected), 'sourceHashes': source_hashes, 'compatibilityMigrations': compatibility,
            'dependencyEvidence': 'producer_pubspec' if producer_path.is_file() else 'legacy_source_package_imports',
            'contracts': contracts, 'generatedFiles': [str(p.relative_to(project_dir)) for p in sorted(target.rglob('*')) if p.is_file()] + ['pubspec.yaml']}


def install_flutter_permission_html(project_dir: Path, screen_path: Path, report: dict) -> str:
    """Native, permission-only HTML renderer; no web/network media widget factory."""
    import os
    import yaml
    renderer = screen_path.with_name('permission_html.dart')
    renderer.write_text('''import 'package:flutter/material.dart';
import 'package:flutter_widget_from_html_core/flutter_widget_from_html_core.dart';
import 'package:html/parser.dart' as html;
import 'package:url_launcher/url_launcher.dart';

String sanitizePermissionHtml(String response) {
  final document = html.parse(response);
  for (final element in document.querySelectorAll('script, style, iframe, object, embed, img, video, audio, link, meta')) {
    element.remove();
  }
  for (final element in document.querySelectorAll('*')) {
    final href = element.attributes['href'];
    element.attributes.clear();
    if (element.localName == 'a' && href != null) {
      final uri = Uri.tryParse(href);
      if (uri != null && (uri.scheme == 'https' || uri.scheme == 'http' || href.startsWith('#'))) {
        element.attributes['href'] = href;
      }
    }
  }
  final body = document.body;
  return body == null || body.text.trim().isEmpty ? '' : body.innerHtml.trim();
}

class PermissionHtml extends StatelessWidget {
  const PermissionHtml(this.content, {super.key, this.style});
  final String content;
  final TextStyle? style;
  @override
  Widget build(BuildContext context) => HtmlWidget(
    sanitizePermissionHtml(content),
    textStyle: style,
    onTapUrl: (url) async {
      final uri = Uri.tryParse(url);
      if (uri == null || !['http', 'https'].contains(uri.scheme)) return false;
      return launchUrl(uri, mode: LaunchMode.externalApplication);
    },
  );
}
''')
    pubspec = project_dir / 'pubspec.yaml'
    text = pubspec.read_text()
    deps = yaml.safe_load(text).get('dependencies') or {}
    # Package/API verified in installed Pub manifests; preserve caller constraints.
    additions = ''.join('  ' + name + ': any\n' for name in
                        ['flutter_widget_from_html_core', 'html', 'url_launcher'] if name not in deps)
    if additions:
        text = re.sub(r'^dependencies:\s*$', lambda _: 'dependencies:\n' + additions.rstrip(), text, count=1, flags=re.M)
        if any(name not in yaml.safe_load(text).get('dependencies', {}) for name in
               ['flutter_widget_from_html_core', 'html', 'url_launcher']):
            raise ValueError('Permission HTML dependency insertion failed')
        pubspec.write_text(text)
        report['generatedFiles'].append(str(pubspec))
    report['generatedFiles'].append(str(renderer))
    return os.path.relpath(renderer, screen_path.parent).replace(os.sep, '/')


def wire_flutter_permission_content(project_dir: Path, bindings: list, sdk: dict) -> dict:
    """Attach a verified String SDK slot to a recognized page-owned Riverpod model.

    Conservative legacy migration: reject unknown/custom ownership instead of
    replacing user business methods. Only copied integration artifacts are edited.
    """
    from .compose_utils import _compose_vm_mask, _compose_vm_close
    import os
    report = {'wired': [], 'unresolved': [], 'generatedFiles': []}
    candidates = [b for b in bindings if b.get('event') == 'onLoad' and
                  (b.get('selectedApi') or {}).get('originUri') == '/security/getWebPageContent']
    for binding in candidates:
        def unresolved(reason):
            report['unresolved'].append({'bindingId': binding.get('id'), 'reason': reason})
        contract = sdk.get('contracts', {}).get('/security/getWebPageContent', {})
        action = str(binding.get('action') or '')
        if contract.get('returnType') != 'String' or not re.fullmatch(r'[a-zA-Z]\w*', action):
            unresolved('permission_requires_verified_string_sdk_action')
            continue
        steps = binding.get('steps') or []
        if (len(steps) != 1 or binding.get('onErrorSteps') or
                binding.get('executionMode') != 'single' or
                steps[0].get('originUri') != '/security/getWebPageContent' or
                [(m.get('target'), m.get('source')) for m in steps[0].get('requestMapping', [])] != [('pageType', "constant('permission')")]):
            unresolved('permission_requires_single_declaration_contract')
            continue
        name = str(binding.get('screen') or '')
        screens = list((project_dir / 'lib').rglob(name + '_screen.dart'))
        if len(screens) != 1:
            unresolved('permission_screen_ownership_ambiguous')
            continue
        screen_path = screens[0]
        model_path = screen_path.with_name(name + '_view_model.dart')
        part_path = model_path.with_suffix('.g.dart')
        if not model_path.is_file():
            unresolved('permission_page_model_or_provider_missing')
            continue
        screen = screen_path.read_text()
        model = model_path.read_text()
        if ('typedef PermissionState = ({String declaration,' in model and
                'Future<String> Function()? declarationLoader;' in model and
                'Future<void> Function()? persistAcceptance;' in model and
                ('Text(state.declaration,' in screen or 'PermissionHtml(state.declaration,' in screen) and 'model.markBottom()' in screen):
            if 'declarationLoader ??=' not in model:
                renderer = install_flutter_permission_html(project_dir, screen_path, report)
                model = "import '../../integration/api/app_api_binding_coordinator.dart';\nimport '../../integration/api/binding_session.dart';\nimport '" + renderer + "';\n" + model
                screen = "import '" + renderer + "';\n" + screen.replace('Text(state.declaration,', 'PermissionHtml(state.declaration,')
                screen_path.write_text(screen)
                report['generatedFiles'].append(str(screen_path))
                model = model.replace('  PermissionState build() {', '''  PermissionState build() {
    declarationLoader ??= () async {
      final response = await ref.read(permissionApiCoordinatorProvider).''' + action + '''();
      if (response is! String || response.trim().isEmpty) return '';
      return sanitizePermissionHtml(response);
    };
    persistAcceptance ??= () => BindingSession.put({'permissionAccepted': true});''')
                model = model.replace('final nativeText = await loader();', 'final declarationHtml = await loader();').replace('declaration: nativeText,', 'declaration: declarationHtml,')
                model += "\nfinal permissionApiCoordinatorProvider = Provider<AppApiBindingCoordinator>((ref) => AppApiBindingCoordinator(BindingValueSources()));\n"
                model = "import 'package:flutter_riverpod/flutter_riverpod.dart';\n" + model
                model_path.write_text(model)
                report['generatedFiles'].append(str(model_path))
            report['wired'].append({'bindingId': binding['id'], 'screen': name, 'action': action,
                'state': 'existing PermissionState.declaration/loading/error', 'render': 'native PermissionHtml(state.declaration)',
                'lifecycle': 'existing onLoad/retry -> declarationLoader -> SDK String decoder',
                'remainingPolicy': 'existing bottom eligibility preserved; no three-second timer invented'})
            continue
        if not part_path.is_file():
            unresolved('permission_page_model_or_provider_missing')
            continue
        part = part_path.read_text()
        wired = {'bindingId': binding.get('id'), 'screen': name, 'action': action,
                 'responseType': 'String', 'state': 'PermissionState.content',
                 'lifecycle': 'page_notifier_build_microtask', 'render': 'native_HTML'}
        if ('Future.microtask' in model and f'permissionApiCoordinatorProvider).{action}()' in model and
                'PermissionHtml(permissionState.content' in screen and
                'Notifier<PermissionState>' in part and
                model_path.with_name('permission_state.dart').is_file()):
            report['wired'].append(wired)
            continue
        watched = re.search(r'final\s+(\w+)\s*=\s*ref.watch\((\w+)\);', screen)
        model_class = re.search(r'class\s+(\w+)\s+extends\s+(_\$\w+)', model)
        # Recognize the retained boolean eligibility model, preserving its agree body.
        if not watched or not model_class or 'bool build() => false;' not in model or \
                'void reachedBottom() => state = true;' not in model or \
                'if (!state) return false;' not in model or \
                not re.search(r'Notifier<bool>', part) or \
                'Future<void> onLoad' in model:
            unresolved('permission_custom_state_requires_explicit_adapter')
            continue
        scrolls = list(re.finditer(r'SingleChildScrollView\s*\(\s*child:\s*Column\s*\(', screen))
        if len(scrolls) != 1:
            unresolved('permission_scroll_body_ambiguous')
            continue
        match = scrolls[0]
        opening = screen.index('(', screen.index('Column', match.start()))
        closing = _compose_vm_close(_compose_vm_mask(screen), opening)
        body = screen[opening:closing + 1] if closing >= 0 else ''
        refs = set(re.findall(r'AppStrings\.(\w+)', body))
        if not body or not re.search(r'\bText\s*\(', body):
            unresolved('permission_declaration_body_missing')
            continue
        enabled, provider = watched.groups()
        renderer = install_flutter_permission_html(project_dir, screen_path, report)
        replacement = "PermissionHtml(permissionState.content, style: const TextStyle(fontSize: 13, height: 1.4, color: Color(0xFF888888)))"
        column_start = screen.index('Column', match.start())
        screen = screen[:column_start] + replacement + screen[closing + 1:]
        screen = screen.replace(watched[0], f'final permissionState = ref.watch({provider});\n    final {enabled} = permissionState.enabled;')
        screen = "import '" + renderer + "';\n" + screen
        coordinator = project_dir / 'lib/integration/api/app_api_binding_coordinator.dart'
        relative = os.path.relpath(coordinator, model_path.parent).replace(os.sep, '/')
        model = "import '" + renderer + "';\nimport 'dart:async';\nimport 'package:flutter_riverpod/flutter_riverpod.dart';\nimport '" + relative + "';\nimport 'permission_state.dart';\n" + re.sub(r"^import 'package:flutter_riverpod/flutter_riverpod.dart';\n", '', model)
        model = model.replace('bool build() => false;', '''PermissionState build() {
    Future.microtask(() { if (ref.mounted) onLoad(); });
    return const PermissionState();
  }

  Future<void> onLoad() async {
    if (state.loading) return;
    state = state.copyWith(content: '', loading: true, error: null, enabled: false);
    try {
      final response = await ref.read(permissionApiCoordinatorProvider).''' + action + '''();
      if (!ref.mounted) return;
      state = state.copyWith(content: response is String ? sanitizePermissionHtml(response) : '', loading: false);
    } catch (error) {
      if (!ref.mounted) return;
      state = state.copyWith(content: '', loading: false, error: error, enabled: false);
    }
  }''')
        model = model.replace('void reachedBottom() => state = true;', "void reachedBottom() {\n    if (!state.loading && state.content.trim().isNotEmpty && state.error == null) {\n      state = state.copyWith(enabled: true);\n    }\n  }")
        model = model.replace('if (!state) return false;', 'if (!state.enabled) return false;')
        model += "\nfinal permissionApiCoordinatorProvider = Provider<AppApiBindingCoordinator>((ref) => AppApiBindingCoordinator(BindingValueSources()));\n"
        part = part.replace('Notifier<bool>', 'Notifier<PermissionState>')
        part = re.sub(r'(NotifierProvider(?:\.autoDispose)?<\w+,\s*)bool>', r'\1PermissionState>', part)
        state_path = model_path.with_name('permission_state.dart')
        state_source = '''class PermissionState {
  const PermissionState({this.content = '', this.loading = false, this.error, this.enabled = false});
  final String content;
  final bool loading;
  final Object? error;
  final bool enabled;
  PermissionState copyWith({String? content, bool? loading, Object? error, bool? enabled}) => PermissionState(
    content: content ?? this.content, loading: loading ?? this.loading,
    error: error, enabled: enabled ?? this.enabled);
}
'''
        # Only the removed declaration references qualify for cleanup. Other pages
        # and caller-owned constants are never deleted by name or text heuristics.
        screen_path.write_text(screen)
        model_path.write_text(model)
        part_path.write_text(part)
        state_path.write_text(state_source)
        strings = project_dir / 'lib/generated/app_strings.dart'
        if strings.is_file():
            text = strings.read_text()
            other = '\n'.join(p.read_text() for p in (project_dir / 'lib').rglob('*.dart') if p != strings)
            for symbol in refs:
                if not re.search(r'AppStrings\.' + re.escape(symbol) + r'\b', other):
                    text = re.sub(r'^\s*static const String ' + re.escape(symbol) + r'\s*=.*;\n', '', text, flags=re.M)
            if text != strings.read_text():
                strings.write_text(text)
                report['generatedFiles'].append(str(strings))
        import yaml
        pubspec = project_dir / 'pubspec.yaml'
        text = pubspec.read_text()
        if 'html' not in (yaml.safe_load(text).get('dependencies') or {}):
            text = re.sub(r'^dependencies:\s*$', 'dependencies:\n  html: any', text, count=1, flags=re.M)
            pubspec.write_text(text)
            report['generatedFiles'].append(str(pubspec))
        report['generatedFiles'].extend(map(str, [screen_path, model_path, part_path, state_path]))
        report['wired'].append(wired)
    return report


def wire_flutter_page_bindings(project_dir: Path, bindings: list, sdk: dict) -> dict:
    """Attach only verified retained page contracts; unknown ownership stays manual."""
    report = wire_flutter_permission_content(project_dir, bindings, sdk)
    # Narrow retained compiler compatibility: no API/business behavior is invented.
    for path in (project_dir / 'lib').rglob('*_view_model.dart'):
        part = path.with_suffix('.g.dart')
        if not part.is_file():
            continue
        model, generated = path.read_text(), part.read_text()
        match = re.search(r'(\w+State) build\(int (\w+)\) => (const \w+State\(\));', model)
        if match and 'Notifier<' + match[1] + '>' in generated:
            old = match[1] + ' build([int? value]) => super.build(value ?? orderId);'
            if old in generated and match[2] not in model[match.end():]:
                path.write_text(model.replace(match[0], match[1] + ' build() => ' + match[3] + ';'))
                part.write_text(generated.replace(old, match[1] + ' build() => super.build();'))
                report['generatedFiles'].extend(map(str, [path, part]))
    for path in (project_dir / 'lib').rglob('*_screen.dart'):
        text = path.read_text()
        old = "          ])),\n        ])),\n        ActionMessage(message: state.message, onRetry: model.refresh),"
        if 'const OutlinedPanel(child: Row(' in text and old in text:
            text = text.replace("        ]),\n        const SizedBox(height: 16),\n        const OutlinedPanel(child: Row(", "        ])),\n        const SizedBox(height: 16),\n        const OutlinedPanel(child: Row(")
            path.write_text(text)
            report['generatedFiles'].append(str(path))
    contracts = sdk.get('contracts', {})
    for binding in bindings:
        origin = (binding.get('selectedApi') or {}).get('originUri')
        if binding.get('event') != 'onLoad' or origin not in {'/user/getUserFullInfo', '/security/getApplicationConfig'}:
            continue
        name = str(binding.get('screen') or '')
        pages = list((project_dir / 'lib').rglob(name + '_view_model.dart'))
        if len(pages) != 1:
            report['unresolved'].append({'bindingId': binding['id'], 'reason': 'response_page_ownership_ambiguous'})
            continue
        path = pages[0]
        model = path.read_text()
        if origin == '/user/getUserFullInfo' and contracts.get(origin, {}).get('returnType') == 'UserGetUserFullInfoResponse':
            if 'typedef ProfileState = ({String mobile, bool isSubmitting, String? error});' in model:
                if 'Future<void> loadProfile()' not in model:
                    model = "import '../../integration/api/app_api_binding_coordinator.dart';\nimport 'package:" + sdk['packageName'] + "/generated/entity/user_get_user_full_info_response.dart';\n" + model
                    model = model.replace('ProfileState build() => (mobile: ref.watch(sessionStoreProvider).mobile, isSubmitting: false, error: null);', '''ProfileState build() {
    final session = ref.watch(sessionStoreProvider);
    Future.microtask(() { if (ref.mounted) loadProfile(); });
    return (mobile: session.mobile, isSubmitting: false, error: null);
  }
  UserGetUserFullInfoResponse? _profileResponse;
  String? _profileAccount;
  bool _profileLoading = false;
  Future<void> loadProfile() async {
    if (_profileLoading) return;
    final session = ref.read(sessionStoreProvider);
    final account = '${session.accountId}:${session.mobile}:${session.hasValidSession}';
    if (_profileAccount != account) { _profileResponse = null; _profileAccount = account; }
    _profileLoading = true;
    try {
      final result = _profileResponse ?? await AppApiBindingCoordinator(BindingValueSources()).loadProfile();
      if (!ref.mounted || ref.read(sessionStoreProvider) != session) return;
      if (result is! UserGetUserFullInfoResponse) throw StateError('Invalid profile response');
      _profileResponse = result;
      final response = result;
      state = (mobile: response.mobile ?? '', isSubmitting: state.isSubmitting, error: null);
    } catch (error) { if (ref.mounted) _error(error.toString()); }
    finally { _profileLoading = false; }
  }''')
                    model = model.replace('    ref.read(kycDraftStoreProvider.notifier).clear();', '    _profileResponse = null;\n    _profileAccount = null;\n    ref.read(kycDraftStoreProvider.notifier).clear();')
                    path.write_text(model)
                    report['generatedFiles'].append(str(path))
                report['wired'].append({'bindingId': binding['id'], 'callback': 'existing provider build -> loadProfile -> SDK response.mobile -> Text(state.mobile)',
                    'state': 'full response page-lifetime account cache; session-change clears cache; failure retains real session mobile',
                    'remainingPolicy': 'app-level cross-page/restart response cache not established; no backend execution proof'})
                continue
            if 'Future<void> loadProfile()' not in model:
                if "String build() => '';" not in model:
                    report['unresolved'].append({'bindingId': binding['id'], 'reason': 'custom_profile_model_requires_adapter'})
                    continue
                model = "import '../../integration/api/app_api_binding_coordinator.dart';\nimport 'package:" + sdk['packageName'] + "/generated/entity/user_get_user_full_info_response.dart';\n" + model
                model = model.replace("String build() => '';", '''String build() {
    ref.watch(sessionStoreProvider.select((s) => s.mobile));
    ref.watch(sessionStoreProvider.select((s) => s.hasValidSession));
    Future.microtask(() { if (ref.mounted) loadProfile(); });
    return '';
  }

  bool _loading = false;
  Future<void> loadProfile() async {
    if (_loading) return;
    _loading = true;
    try {
      final cache = ref.read(profileResponseCacheProvider);
      final coordinator = ref.read(profileApiCoordinatorProvider);
      final response = cache ?? await coordinator.loadProfile();
      if (!ref.mounted) return;
      if (response is! UserGetUserFullInfoResponse) throw StateError('Invalid profile response.');
      ref.read(profileResponseCacheProvider.notifier).value = response;
      ref.read(profileMobileProvider.notifier).value = response.mobile ?? '';
      state = '';
    } catch (error) {
      if (ref.mounted) state = error.toString();
    } finally { _loading = false; }
  }''')
                model += '''
final profileApiCoordinatorProvider = Provider<AppApiBindingCoordinator>((ref) => AppApiBindingCoordinator(BindingValueSources()));
class ProfileResponseCache extends Notifier<UserGetUserFullInfoResponse?> {
  @override
  UserGetUserFullInfoResponse? build() {
    ref.watch(sessionStoreProvider);
    return null;
  }
  set value(UserGetUserFullInfoResponse? response) => state = response;
}
final profileResponseCacheProvider = NotifierProvider<ProfileResponseCache, UserGetUserFullInfoResponse?>(ProfileResponseCache.new);
class ProfileMobile extends Notifier<String> {
  @override
  String build() { ref.watch(sessionStoreProvider); return ''; }
  set value(String mobile) => state = mobile;
}
final profileMobileProvider = NotifierProvider<ProfileMobile, String>(ProfileMobile.new);
'''
                screen = path.with_name(name + '_screen.dart')
                screen.write_text(screen.read_text().replace('ref.watch(sessionStoreProvider).mobile', 'ref.watch(profileMobileProvider)').replace("import '../../core/session/session_store.dart';\n", ''))
                # Explicit cache invalidation on logout, including unchanged account identifiers.
                model = model.replace('void logout() {', 'void logout() {\n    ref.invalidate(profileResponseCacheProvider);\n    ref.invalidate(profileMobileProvider);')
                path.write_text(model)
                report['generatedFiles'].extend(map(str, [path, screen]))
            report['wired'].append({'bindingId': binding['id'], 'screen': name, 'action': binding['action'],
                'callback': 'page provider build microtask -> loadProfile', 'state': 'whole response account-scoped cache + profileMobileProvider',
                'render': 'Text(mobile) from exact top-level response.mobile; blank has no example fallback',
                'remainingPolicy': 'SharedPreferences-backed session restored before runApp; cache invalidates on session state/logout'})
        elif origin == '/security/getApplicationConfig' and contracts.get(origin, {}).get('returnType') == 'SecurityGetApplicationConfigResponse':
            if ('typedef AboutState = ({' in model and 'ref.watch(publicConfigurationStoreProvider)' in model):
                store_path = project_dir / 'lib/core/config/public_configuration_store.dart'
                store = store_path.read_text()
                if 'loadAboutConfig()' not in store:
                    store = "import '../../integration/api/app_api_binding_coordinator.dart';\nimport 'package:" + sdk['packageName'] + "/generated/entity/security_get_application_config_response.dart';\nimport 'package:" + sdk['packageName'] + "/generated/entity/security_get_web_link_config_response.dart';\n" + store
                    position = store.rfind('}')
                    store = store[:position] + '''
  SecurityGetApplicationConfigResponse? _applicationResponse;
  SecurityGetWebLinkConfigResponse? _webLinkResponse;
  Future<void>? _loading;
  Future<void> loadAboutConfig() {
    if (_applicationResponse != null && _webLinkResponse != null &&
        (state.email ?? '').isNotEmpty && (state.hotline ?? '').isNotEmpty) return Future.value();
    return _loading ??= _fetchAboutConfig().whenComplete(() { _loading = null; });
  }
  Future<void> _fetchAboutConfig() async {
    final result = await AppApiBindingCoordinator(BindingValueSources()).loadAboutConfig();
    if (!ref.mounted) return;
    if (result is! Map || result['/security/getApplicationConfig'] is! SecurityGetApplicationConfigResponse ||
        result['/security/getWebLinkConfig'] is! SecurityGetWebLinkConfigResponse) throw StateError('Invalid public configuration response');
    final response = result['/security/getApplicationConfig'] as SecurityGetApplicationConfigResponse;
    _applicationResponse = response;
    _webLinkResponse = result['/security/getWebLinkConfig'] as SecurityGetWebLinkConfigResponse;
    state = PublicConfiguration(countryDialCode: state.countryDialCode, email: response.contactEmail,
      hotline: response.contactNumber, aboutDescription: state.aboutDescription,
      privacyPolicy: state.privacyPolicy, termsOfUse: state.termsOfUse);
  }
''' + store[position:]
                    store_path.write_text(store)
                    report['generatedFiles'].append(str(store_path))
                if 'await ref.read(publicConfigurationStoreProvider.notifier).loadAboutConfig()' not in model:
                    model = model.replace('      final info = await PackageInfo.fromPlatform();', '''      await ref.read(publicConfigurationStoreProvider.notifier).loadAboutConfig();
      if (!ref.mounted) return;
      final config = ref.read(publicConfigurationStoreProvider);
      final info = await PackageInfo.fromPlatform();''')
                    model = model.replace('description: state.description, email: state.email, hotline: state.hotline, isLoading: false, error: null', "description: config.aboutDescription ?? '', email: config.email ?? '', hotline: config.hotline ?? '', isLoading: false, error: null")
                    path.write_text(model)
                    report['generatedFiles'].append(str(path))
                report['wired'].append({'bindingId': binding['id'], 'callback': 'existing onLoad -> public keepAlive store -> real config/link SDK slots',
                    'state': 'whole decoded response cache; contactEmail/contactNumber -> existing AboutState',
                    'remainingPolicy': 'web-link fields retained as decoded cache; unknown link-to-public-field policy not invented'})
                continue
            if 'applicationConfigCacheProvider' not in model:
                if 'final config = ref.watch(localConfigStoreProvider);' not in model:
                    report['unresolved'].append({'bindingId': binding['id'], 'reason': 'custom_about_model_requires_adapter'})
                    continue
                model = "import '../../integration/api/app_api_binding_coordinator.dart';\nimport 'package:" + sdk['packageName'] + "/generated/entity/security_get_application_config_response.dart';\nimport 'package:" + sdk['packageName'] + "/generated/entity/security_get_web_link_config_response.dart';\n" + model
                model = model.replace('final config = ref.watch(localConfigStoreProvider);', '''final local = ref.watch(localConfigStoreProvider);
    var cache = ref.read(applicationConfigCacheProvider);
    if (cache == null || (cache.$1.contactEmail ?? '').isEmpty || (cache.$1.contactNumber ?? '').isEmpty) {
      try {
        final coordinator = ref.read(aboutApiCoordinatorProvider);
        final response = await coordinator.loadAboutConfig();
        if (response is! Map || response['/security/getApplicationConfig'] is! SecurityGetApplicationConfigResponse || response['/security/getWebLinkConfig'] is! SecurityGetWebLinkConfigResponse) {
          throw StateError('Invalid application config response.');
        }
        cache = (response['/security/getApplicationConfig'] as SecurityGetApplicationConfigResponse, response['/security/getWebLinkConfig'] as SecurityGetWebLinkConfigResponse);
        if (ref.mounted) ref.read(applicationConfigCacheProvider.notifier).value = cache;
      } catch (_) { if (cache == null) rethrow; }
    }
    final config = cache.$1;''')
                model = model.replace('description: config.aboutDescription, email: config.supportEmail, hotline: config.hotline', "description: local.aboutDescription, email: config.contactEmail ?? '', hotline: config.contactNumber ?? ''")
                model += '''
final aboutApiCoordinatorProvider = Provider<AppApiBindingCoordinator>((ref) => AppApiBindingCoordinator(BindingValueSources()));
typedef ApplicationConfigCacheValue = (SecurityGetApplicationConfigResponse, SecurityGetWebLinkConfigResponse);
class ApplicationConfigCache extends Notifier<ApplicationConfigCacheValue?> {
  @override
  ApplicationConfigCacheValue? build() => null;
  set value(ApplicationConfigCacheValue? response) => state = response;
}
final applicationConfigCacheProvider = NotifierProvider<ApplicationConfigCache, ApplicationConfigCacheValue?>(ApplicationConfigCache.new);
'''
                path.write_text(model)
                report['generatedFiles'].append(str(path))
            report['wired'].append({'bindingId': binding['id'], 'screen': name, 'action': binding['action'],
                'callback': 'About async provider build -> loadAboutConfig', 'state': 'process-wide whole config/link cache; missing contact fields refetch',
                'render': 'native contact rows <- contactEmail/contactNumber; platform PackageInfo name/version',
                'remainingPolicy': 'openEmail/openHotline remain unresolved no external launcher adapter'})
    for binding in bindings:
        if (binding.get('selectedApi') or {}).get('originUri') != '/security/checkMobileRegister':
            continue
        screen_name = str(binding.get('screen') or '')
        screens = list((project_dir / 'lib').rglob(screen_name + '_screen.dart'))
        contract = sdk.get('contracts', {}).get('/security/checkMobileRegister', {})
        action = str(binding.get('action') or '')
        mappings = [(m.get('target'), m.get('source')) for m in binding.get('requestMapping', [])]
        if (len(screens) != 1 or contract.get('returnType') != 'SecurityCheckMobileRegisterResponse' or
                mappings != [('mobile', 'state.mobile'), ('country', 'localConfig.countryDialCode')] or
                len(binding.get('steps', [])) != 1 or binding.get('onErrorSteps') or
                'registerFlag' not in binding.get('success', {}).get('rawSuccess', '') or
                not re.fullmatch(r'[a-zA-Z]\w*', action)):
            report['unresolved'].append({'bindingId': binding['id'], 'reason': 'mobile_lookup_contract_or_ownership_unsupported'})
            continue
        if install_flutter_record_mobile_page(project_dir, sdk, binding, report):
            continue
        routes = '\n'.join(p.read_text() for p in (project_dir / 'lib/core/router').rglob('*.dart'))
        if not all('class ' + route + ' ' in routes for route in ['LoginByOtpRoute', 'RegisterRoute']):
            report['unresolved'].append({'bindingId': binding['id'], 'reason': 'mobile_lookup_destination_missing_RegisterRoute_register_set_password_not_in_AppRouter.instance'})
            continue
        screen_path = screens[0]
        model_path = screen_path.with_name(screen_name + '_view_model.dart')
        model = model_path.read_text()
        screen = screen_path.read_text()
        if 'await coordinator.' + action + '()' not in model:
            if ('void confirm() {' not in model or 'typedef MobileInputState = ({String mobile, bool submitting, String message});' not in model or
                    'onChanged: model.changeMobile' not in screen or 'model.confirm' not in screen):
                report['unresolved'].append({'bindingId': binding['id'], 'reason': 'custom_mobile_page_requires_adapter'})
                continue
            model = "import '../../integration/api/app_api_binding_coordinator.dart';\nimport 'package:" + sdk['packageName'] + "/generated/entity/security_check_mobile_register_response.dart';\nimport 'login_flow_store.dart';\n" + model
            model = model.replace('bool submitting, String message}', 'bool submitting, String message, String? destination}')
            model = model.replace("message: ''", "message: '', destination: null")
            model = model.replace("void changeMobile(String value) => state = (mobile: value, submitting: false, message: '', destination: null);", "void changeMobile(String value) {\n    if (state.submitting) return;\n    state = (mobile: value, submitting: false, message: '', destination: null);\n  }")
            from .compose_utils import _compose_vm_mask, _compose_vm_close
            start = model.index('  void confirm() {')
            closing = _compose_vm_close(_compose_vm_mask(model), model.index('{', start))
            suffix = model[closing + 1:]
            model = model[:start] + '''  void consumeNavigation() => state = (mobile: state.mobile, submitting: false, message: state.message, destination: null);

  Future<void> confirm() async {
    if (state.submitting) return;
    final mobile = state.mobile;
    if (!RegExp(r'^[0-9]{9}$').hasMatch(mobile)) {
      state = (mobile: mobile, submitting: false, message: 'Please enter a nine-digit phone number.', destination: null);
      return;
    }
    state = (mobile: mobile, submitting: true, message: '', destination: null);
    try {
      final coordinator = ref.read(mobileApiCoordinatorFactoryProvider)(BindingValueSources(state: {'mobile': mobile}));
      final response = await coordinator.''' + action + '''();
      if (!ref.mounted) return;
      if (response is! SecurityCheckMobileRegisterResponse || response.registerFlag == null) {
        throw StateError('Registration response is missing registerFlag.');
      }
      ref.read(loginFlowStoreProvider.notifier).confirmed(mobile: mobile, isRegistered: response.registerFlag!, codeSent: false);
      state = (mobile: mobile, submitting: false, message: '', destination: response.registerFlag! ? 'login_by_otp' : 'register');
    } catch (error) {
      if (!ref.mounted) return;
      state = (mobile: mobile, submitting: false, message: error.toString(), destination: null);
    }
  }
''' + suffix + '''
final mobileApiCoordinatorFactoryProvider = Provider<AppApiBindingCoordinator Function(BindingValueSources)>((ref) => (sources) => AppApiBindingCoordinator(sources));
'''
            screen = "import '../../core/router/routes/login_by_otp_route.dart';\nimport '../../core/router/routes/register_route.dart';\n" + screen
            screen = screen.replace('    final state = ref.watch(', '''    ref.listen(mobileInputViewModelProvider, (previous, next) {
      if (next.destination == null || !context.mounted) return;
      ref.read(mobileInputViewModelProvider.notifier).consumeNavigation();
      if (next.destination == 'login_by_otp') {
        const LoginByOtpRoute().go(context);
      } else if (next.destination == 'register') {
        const RegisterRoute().go(context);
      }
    });
    final state = ref.watch(''', 1)
            screen_path.write_text(screen)
            model_path.write_text(model)
            report['generatedFiles'].extend(map(str, [screen_path, model_path]))
        report['wired'].append({'bindingId': binding['id'], 'screen': screen_name, 'action': action,
            'callback': 'PrimaryButton.onPressed -> MobileInputViewModel.confirm',
            'api': '/security/checkMobileRegister', 'responseType': contract['returnType'],
            'state': 'page-owned submitting/message/destination; flow.mobile/isRegistered',
            'navigation': 'consumed registerFlag -> actual LoginByOtpRoute/RegisterRoute.go; no OTP send claimed',
            'error': 'missing flag/error stays on page; submitting released; disposed response ignored'})
    wire_flutter_business_bindings(project_dir, bindings, sdk, report)
    return report


def install_flutter_record_mobile_page(project_dir, sdk, binding, report):
    path = project_dir / 'lib/feature/login/mobile_input_view_model.dart'
    if not path.is_file() or 'typedef MobileInputState = ({String mobile, bool isSubmitting, String? error});' not in path.read_text():
        return False
    router = project_dir / 'lib/core/router/app_router.dart'
    route = router.parent / 'routes/register_route.dart'
    manifest = project_dir.parent / 'screens_manifest.json'
    # Only published, existing page + actual unified router permit this additive route.
    import json
    data = json.loads(manifest.read_text()) if manifest.is_file() else {}
    confirmed = any(s.get('name') == 'register' for s in data.get('screens', []))
    if not confirmed or not (project_dir / 'lib/feature/login/register_screen.dart').is_file() or 'routes: $appRoutes' not in router.read_text():
        report['unresolved'].append({'bindingId': binding['id'], 'reason': 'RegisterRoute requires published Register screen and actual AppRouter'})
        return True
    def write(p, source):
        p.write_text(source)
        report['generatedFiles'].append(str(p))
    if not route.is_file():
        write(route, '''part of '../app_router.dart';
@TypedGoRoute<RegisterRoute>(path: '/register')
class RegisterRoute extends GoRouteData with $RegisterRoute {
  const RegisterRoute({required this.mobile});
  final String mobile;
  @override
  Widget build(BuildContext context, GoRouterState state) => RegisterScreen(mobile: mobile);
}
''')
        write(router, "import '../../feature/login/register_screen.dart';\n" + router.read_text().replace("part 'routes/login_by_otp_route.dart';", "part 'routes/login_by_otp_route.dart';\npart 'routes/register_route.dart';"))
    store_path = project_dir / 'lib/core/config/public_configuration_store.dart'
    store = store_path.read_text()
    store = store.replace('PublicConfiguration build() => const PublicConfiguration();', "PublicConfiguration build() => PublicConfiguration(countryDialCode: BindingValueSources().localConfig['countryDialCode'] as String?);")
    if "import '../../integration/api/app_api_binding_coordinator.dart';" not in store:
        store = "import '../../integration/api/app_api_binding_coordinator.dart';\n" + store
    write(store_path, store)
    text = path.read_text()
    text = "import '../../core/config/public_configuration_store.dart';\nimport 'package:flutter_riverpod/flutter_riverpod.dart';\nimport '../../integration/api/app_api_binding_coordinator.dart';\nimport 'package:" + sdk['packageName'] + "/generated/entity/security_check_mobile_register_response.dart';\n" + text
    text = text.replace('String? error});', 'String? error, String? destination});')
    text = re.sub(r'error: ([^;\n]*?)\);', r'error: \1, destination: null);', text)
    text = text.replace('  void changeMobile(String value) =>', '  void changeMobile(String value) {\n    if (state.isSubmitting) return;\n    state = (mobile: value, isSubmitting: false, error: null, destination: null);\n  }\n  void consumeNavigation() =>')
    text = text.replace('  void consumeNavigation() => state = (mobile: value,', '  void consumeNavigation() => state = (mobile: state.mobile,')
    from .compose_utils import _compose_vm_mask, _compose_vm_close
    start = text.index('  Future<void> confirm() async {')
    end = _compose_vm_close(_compose_vm_mask(text), text.index('{', start))
    text = text[:start] + '''  Future<void> confirm({String? countryDialCode}) async {
    if (state.isSubmitting) return;
    final code = countryDialCode ?? ref.read(publicConfigurationStoreProvider).countryDialCode;
    if (code == null || !RegExp(r'^[0-9]+$').hasMatch(code)) {
      state = (mobile: state.mobile, isSubmitting: false, error: 'Country dialing code is not configured', destination: null);
      return;
    }
    if (!valid) { state = (mobile: state.mobile, isSubmitting: false, error: 'Please enter a correct phone number', destination: null); return; }
    final mobile = state.mobile;
    state = (mobile: mobile, isSubmitting: true, error: null, destination: null);
    try {
      final coordinator = ref.read(mobileApiCoordinatorFactoryProvider)(BindingValueSources(state: {'mobile': mobile}, localConfig: {'countryDialCode': code}));
      final response = await coordinator.checkMobileRegistered();
      if (!ref.mounted) return;
      if (response is! SecurityCheckMobileRegisterResponse || response.registerFlag == null) throw StateError('Registration response is missing registerFlag');
      state = (mobile: mobile, isSubmitting: false, error: null, destination: response.registerFlag! ? 'login_by_otp' : 'register');
    } catch (error) { if (ref.mounted) state = (mobile: mobile, isSubmitting: false, error: error.toString(), destination: null); }
  }''' + text[end + 1:]
    text += '\nfinal mobileApiCoordinatorFactoryProvider = Provider<AppApiBindingCoordinator Function(BindingValueSources)>((ref) => (sources) => AppApiBindingCoordinator(sources));\n'
    write(path, text)
    screen = path.with_name('mobile_input_screen.dart')
    ui = "import '../../core/router/app_router.dart';\n" + screen.read_text()
    ui = ui.replace('    final state = ref.watch(', '''    ref.listen(mobileInputViewModelProvider, (_, next) {
      if (next.destination == null || !context.mounted) return;
      ref.read(mobileInputViewModelProvider.notifier).consumeNavigation();
      if (next.destination == 'login_by_otp') LoginByOtpRoute(mobile: next.mobile, isRegistered: true).go(context);
      else if (next.destination == 'register') RegisterRoute(mobile: next.mobile).go(context);
    });
    final state = ref.watch(''', 1)
    ui = ui.replace('model.valid && code != null ? model.confirm : null', "model.valid && code != null && RegExp(r'^[0-9]+$').hasMatch(code) ? () => model.confirm(countryDialCode: code) : null")
    write(screen, ui)
    report['wired'].append({'bindingId': binding['id'], 'callback': 'confirm -> SDK checkMobileRegistered -> consumed typed route', 'outcome': 'explicit registerFlag; family params preserved; no OTP send claimed'})
    return True


def wire_flutter_business_bindings(project_dir: Path, bindings: list, sdk: dict, report: dict):
    """Retained page-owned business adapters; SDK transport stays producer-owned."""
    from .compose_utils import _compose_vm_mask, _compose_vm_close
    def replace_method(text, signature, body):
        start = text.index(signature)
        end = _compose_vm_close(_compose_vm_mask(text), text.index('{', start))
        return text[:start] + body + text[end + 1:]
    def write(path, text):
        path.write_text(text)
        report['generatedFiles'].append(str(path))
    def wired(bid, callback, outcome):
        report['wired'].append({'bindingId': bid, 'callback': callback, 'outcome': outcome})
    ids = {b['id'] for b in bindings}
    login = project_dir / 'lib/feature/login/login_by_otp_view_model.dart'
    session_path = project_dir / 'lib/core/session/session_store.dart'
    if login.is_file() and session_path.is_file() and 'login_by_otp.onLoad' in ids:
        install_flutter_binding_platform(project_dir, sdk, write)
        source = session_path.read_text()
        source = "import '../../integration/api/binding_session.dart';\n" + source
        source = source.replace('SessionState build() => const SessionState();', "SessionState build() => SessionState(declarationAccepted: BindingSession.values['permissionAccepted'] == true, mobile: BindingSession.values['mobile']?.toString() ?? '', hasValidSession: BindingSession.hasToken);")
        source = source.replace('// TODO(binding): restore persisted consent and validated SDK session.', '')
        source = source.replace('void clearPrivateSession() => state = SessionState(declarationAccepted: state.declarationAccepted);', '''Future<void> clearPrivateSession() async {
    await BindingSession.clearSession();
    if (ref.mounted) state = SessionState(declarationAccepted: state.declarationAccepted);
  }
  Future<void> saveSession(Map<String, dynamic> values) async {
    await BindingSession.saveSession(values);
    if (ref.mounted) state = SessionState(declarationAccepted: state.declarationAccepted, mobile: values['mobile']?.toString() ?? '', hasValidSession: true);
  }''')
        source = source.replace("SessionState build() => (declarationAccepted: false, hasValidSession: false, mobile: '', accountId: null);", "SessionState build() => (declarationAccepted: BindingSession.values['permissionAccepted'] == true, hasValidSession: BindingSession.hasToken, mobile: BindingSession.values['mobile']?.toString() ?? '', accountId: BindingSession.values['userId']?.toString());")
        source = source.replace('  void clearSession() {', '  Future<void> clearSession() async {\n    await BindingSession.clearSession();\n    if (!ref.mounted) return;')
        write(session_path, source)
        record_profile = project_dir / 'lib/feature/profile/profile_view_model.dart'
        if record_profile.is_file() and 'typedef ProfileState = ({' in record_profile.read_text():
            profile_source = record_profile.read_text().replace('    ref.read(sessionStoreProvider.notifier).clearSession();', '    await ref.read(sessionStoreProvider.notifier).clearSession();')
            write(record_profile, profile_source)
        main = project_dir / 'lib/main.dart'
        source = "import 'integration/api/binding_session.dart';\n" + main.read_text()
        source = source.replace('void main() {', 'Future<void> main() async {').replace('  runApp(', '  await BindingSession.initialize();\n  runApp(')
        write(main, source)
        install_flutter_otp_page(project_dir, sdk, 'login_by_otp', write, wired)
        if 'register.onLoad' in ids:
            install_flutter_otp_page(project_dir, sdk, 'register', write, wired)
            if 'RegisterState build(String mobile)' in (project_dir / 'lib/feature/login/register_view_model.dart').read_text():
                report['unresolved'].append({'bindingId': 'register.otp_input.onValueChange', 'reason': 'Explicit decoded flag gate and real registration/session attached through shared family; register_set_password page/route absent, terminal mobile/smsCode hook remains unresolved.'})
        profile = project_dir / 'lib/feature/profile/profile_view_model.dart'
        if profile.is_file() and 'profile.deactivate_entry.onClick' in ids and 'typedef ProfileState = ({' in profile.read_text():
            report['unresolved'].append({'bindingId': 'profile.deactivate_entry.onClick', 'reason': 'profile_deactivation_eligibility_and_dedicated_OTP_policy_unresolved_empty_API_DTO'})
        elif profile.is_file() and 'profile.deactivate_entry.onClick' in ids:
            source = profile.read_text()
            source = replace_method(source, '  void deactivate() {', '''  bool _deactivating = false;
  Future<void> deactivate() async {
    if (_deactivating) return;
    _deactivating = true;
    try {
      await ref.read(profileApiCoordinatorProvider).goDeactivateIfAvailable();
      if (!ref.mounted) return;
      await logout();
      if (ref.mounted) ref.read(profileDestinationProvider.notifier).value = 'mobile_input';
    } catch (error) { if (ref.mounted) state = error.toString(); }
    finally { _deactivating = false; }
  }''')
            source = source.replace('void logout() {', 'Future<void> logout() async {').replace('ref.read(sessionStoreProvider.notifier).clearPrivateSession();', 'await ref.read(sessionStoreProvider.notifier).clearPrivateSession();\n    if (!ref.mounted) return;')
            source = source.replace('    // TODO(binding): clear persistent SDK session and all account-scoped caches.', '')
            source += '''
class ProfileDestination extends Notifier<String?> {
  @override
  String? build() => null;
  set value(String? destination) => state = destination;
}
final profileDestinationProvider = NotifierProvider<ProfileDestination, String?>(ProfileDestination.new);
'''
            write(profile, source)
            screen = profile.with_name('profile_screen.dart')
            source = screen.read_text().replace('        model.logout();', '        await model.logout();\n        if (!context.mounted) return;')
            source = source.replace('    final message = ref.watch(', '''    ref.listen(profileDestinationProvider, (_, next) {
      if (next == 'mobile_input' && context.mounted) {
        ref.read(profileDestinationProvider.notifier).value = null;
        const MobileInputRoute().go(context);
      }
    });
    final message = ref.watch(''', 1)
            write(screen, source)
            wired('profile.deactivate_entry.onClick', 'Deactivate -> page model -> UserDeactivateAccountApi', 'guard/release; on success durable private-session clear, drafts/cache clear, consumed mobile root; failure retains session')
    home = project_dir / 'lib/feature/home/home_view_model.dart'
    if 'home.check_credit_button.onClick' in ids and home.is_file():
        text = home.read_text()
        screen = home.with_name('home_screen.dart')
        routes = project_dir / 'lib/core/router/app_router.dart'
        reachable = '...application.$appRoutes' in routes.read_text() and (project_dir / 'lib/core/router/routes/loan_apply_route.dart').is_file()
        if 'typedef HomeState = ({' in text and 'Future<void> apply() async {' in text and 'model.apply' in screen.read_text():
            reachable = 'routes: $appRoutes' in routes.read_text() and (routes.parent / 'routes/loan_apply_route.dart').is_file()
            text = "import 'package:flutter_riverpod/flutter_riverpod.dart';\nimport '../../integration/api/app_api_binding_coordinator.dart';\nimport '../../integration/api/binding_session.dart';\n" + text
            text = replace_method(text, '  Future<void> apply() async {', '''  Future<void> apply() async {
    if (!state.applyEnabled || state.isSubmitting) return;
    if (!BindingSession.hasToken) { _setSubmitting(false, 'Login required'); return; }
    final token = BindingSession.values['token'];
    _setSubmitting(true);
    try {
      await ref.read(homeApiCoordinatorProvider).submitInfoBeforeCreditCheck();
      if (!ref.mounted) return;
      if (BindingSession.values['token'] != token) { _setSubmitting(false, 'Session changed'); return; }
      _setSubmitting(false);
      ''' + ("ref.read(homeDestinationProvider.notifier).value = 'loan_apply';" if reachable else 'onSubmitInfoCompleted();') + '''
    } catch (error) { if (ref.mounted) _setSubmitting(false, error.toString()); }
  }
  void _setSubmitting(bool busy, [String? error]) => state = (
    status: state.status, amountText: state.amountText, statusTitle: state.statusTitle, reason: state.reason,
    orderId: state.orderId, applyEnabled: state.applyEnabled, isLoading: state.isLoading,
    isRefreshing: state.isRefreshing, isSubmitting: busy, error: error);
''' + ('' if reachable else '''  void onSubmitInfoCompleted() {
    // Manual hook: loan_apply is absent.
  }
'''))
            text += '''
final homeApiCoordinatorProvider = Provider<AppApiBindingCoordinator>((ref) => AppApiBindingCoordinator(BindingValueSources(session: BindingSession.values)));
class HomeDestination extends Notifier<String?> {
  @override
  String? build() => null;
  set value(String? destination) => state = destination;
}
final homeDestinationProvider = NotifierProvider<HomeDestination, String?>(HomeDestination.new);
'''
            write(home, text)
            if reachable:
                ui = "import '../../core/router/app_router.dart';\n" + screen.read_text()
                ui = ui.replace('    final state = ref.watch(', '''    ref.listen(homeDestinationProvider, (_, next) {
      if (next == 'loan_apply' && context.mounted) {
        ref.read(homeDestinationProvider.notifier).value = null;
        const LoanApplyRoute().go(context);
      }
    });
    final state = ref.watch(''', 1)
                ui = ui.replace('state.applyEnabled ? model.apply', 'state.applyEnabled && !state.isSubmitting ? model.apply')
                write(screen, ui)
            wired('home.check_credit_button.onClick', 'Apply -> current Home.apply -> coordinator collectSubmitInfoPayload -> SDK executeMap', 'session/inflight guard; denied/error release; actual consumed LoanApplyRoute; home data and repay remain unresolved')
        elif 'void apply() {' in text and 'model.apply' in screen.read_text():
            text = "import '../../integration/api/app_api_binding_coordinator.dart';\n" + text
            text = replace_method(text, '  void apply() {', '''  Future<void> apply() async {
    if (state.submitting) return;
    _setSubmitting(true);
    try {
      await ref.read(homeApiCoordinatorProvider).submitInfoBeforeCreditCheck();
      if (!ref.mounted) return;
      _setSubmitting(false);
      ''' + ('''ref.read(homeDestinationProvider.notifier).value = 'loan_apply';''' if reachable else 'onSubmitInfoCompleted();') + '''
    } catch (error) {
      if (ref.mounted) _setSubmitting(false, error.toString());
    }
  }
  void _setSubmitting(bool busy, [String message = '']) => state = (
    visualStatus: state.visualStatus, loanAmountDisplay: state.loanAmountDisplay, reason: state.reason,
    loading: state.loading, refreshing: state.refreshing, submitting: busy, message: message);
  void onSubmitInfoCompleted() {
    // Manual post-submit hook: used only when loan_apply is absent from the root graph.
  }
''')
            text = text.replace('void repay() => apply();', "void repay() => _setSubmitting(false, 'Repayment service is not configured.');")
            if reachable:
                text = replace_method(text, '  void onSubmitInfoCompleted() {', '')
            text += '''
final homeApiCoordinatorProvider = Provider<AppApiBindingCoordinator>((ref) => AppApiBindingCoordinator(BindingValueSources()));
class HomeDestination extends Notifier<String?> {
  @override
  String? build() => null;
  set value(String? destination) => state = destination;
}
final homeDestinationProvider = NotifierProvider<HomeDestination, String?>(HomeDestination.new);
'''
            write(home, text)
            if reachable:
                source = "import '../../core/router/routes/loan_apply_route.dart';\n" + screen.read_text()
                source = source.replace('    final state = ref.watch(', '''    ref.listen(homeDestinationProvider, (_, next) {
      if (next == 'loan_apply' && context.mounted) {
        ref.read(homeDestinationProvider.notifier).value = null;
        const LoanApplyRoute().go(context);
      }
    });
    final state = ref.watch(''', 1)
                write(screen, source)
            wired('home.check_credit_button.onClick', 'Apply -> HomeViewModel.apply -> coordinator -> RC A/B -> executeMap', 'guard/release; error stays; consumed loan_apply or explicit absent-route hook')


def install_flutter_binding_platform(project_dir, sdk, write):
    """Android SharedPreferences/channel with startup restore, not memory persistence."""
    import xml.etree.ElementTree as ET
    manifest = project_dir / 'android/app/src/main/AndroidManifest.xml'
    gradle = project_dir / 'android/app/build.gradle.kts'
    namespace = re.search(r'namespace\s*=\s*"([^"]+)"', gradle.read_text())[1]
    activity, name = _flutter_rc_activity_source(project_dir / 'android', namespace)
    original = activity.read_text()
    registered = _flutter_rc_register_activity(original, name, namespace + '.integration.api', plugin_classes=('BindingPlatform',), marker_name='FLUTTER BINDING PLATFORM')
    write(activity, registered)
    target = project_dir / 'android/app/src/main/kotlin' / namespace.replace('.', '/') / 'integration/api/BindingPlatform.kt'
    target.parent.mkdir(parents=True, exist_ok=True)
    write(target, r'''package NAMESPACE.integration.api

import android.content.Context
import android.content.pm.PackageManager
import android.os.Build
import android.provider.Settings
import android.util.Base64
import io.flutter.embedding.engine.plugins.FlutterPlugin
import io.flutter.plugin.common.MethodChannel
import java.security.MessageDigest

class BindingPlatform : FlutterPlugin {
    private var channel: MethodChannel? = null
    override fun onAttachedToEngine(binding: FlutterPlugin.FlutterPluginBinding) {
        val context = binding.applicationContext
        channel = MethodChannel(binding.binaryMessenger, "NAMESPACE/session")
        channel!!.setMethodCallHandler { call, result ->
            try {
                val prefs = context.getSharedPreferences("app_binding_persistent_store", Context.MODE_PRIVATE)
                when (call.method) {
                    "read" -> result.success(prefs.all)
                    "put" -> {
                        val editor = prefs.edit()
                        val values = call.arguments as Map<*, *>
                        if (values["token"] != null) listOf("token", "mobile", "userId", "customerId", "smsCode").forEach { editor.remove(it) }
                        values.forEach { (key, value) -> when(value) {
                            is Boolean -> editor.putBoolean(key as String, value)
                            null -> editor.remove(key as String)
                            else -> editor.putString(key as String, value.toString())
                        } }
                        check(editor.commit()) { "Unable to persist binding state" }
                        result.success(null)
                    }
                    "clearSession" -> {
                        val editor = prefs.edit()
                        listOf("token", "mobile", "userId", "customerId", "smsCode").forEach { editor.remove(it) }
                        check(editor.commit()) { "Unable to clear session" }
                        result.success(null)
                    }
                    "device" -> {
                        val signatures = if (Build.VERSION.SDK_INT >= 28) {
                            context.packageManager.getPackageInfo(context.packageName, PackageManager.GET_SIGNING_CERTIFICATES).signingInfo?.apkContentsSigners
                        } else {
                            @Suppress("DEPRECATION")
                            context.packageManager.getPackageInfo(context.packageName, PackageManager.GET_SIGNATURES).signatures
                        }
                        val signature = signatures?.firstOrNull() ?: error("Installed signing certificate unavailable")
                        val raw = context.packageName + " " + signature.toCharsString()
                        val digest = MessageDigest.getInstance("SHA-256").digest(raw.toByteArray(Charsets.UTF_8)).copyOfRange(0, 9)
                        val hash = Base64.encodeToString(digest, Base64.NO_PADDING or Base64.NO_WRAP).take(11)
                        val id = Settings.Secure.getString(context.contentResolver, Settings.Secure.ANDROID_ID)
                        check(!id.isNullOrBlank()) { "AndroidID unavailable" }
                        result.success(mapOf("androidId" to id, "smsHashCode" to hash, "packageName" to context.packageName))
                    }
                    else -> result.notImplemented()
                }
            } catch (error: Exception) { result.error("binding_platform", error.message, null) }
        }
    }
    override fun onDetachedFromEngine(binding: FlutterPlugin.FlutterPluginBinding) {
        channel?.setMethodCallHandler(null)
        channel = null
    }
}
'''.replace('NAMESPACE', namespace))
    dart = r'''import 'dart:convert';
import 'package:crypto/crypto.dart';
import 'package:flutter/services.dart';
import 'package:SDK/generated/sdk_default_headers.dart';

class BindingSession {
  static const channel = MethodChannel('NAMESPACE/session');
  static Map<String, dynamic> values = {};
  static bool get hasToken => (values['token']?.toString() ?? '').trim().isNotEmpty;
  static Future<void> initialize() async {
    values = Map<String, dynamic>.from(await channel.invokeMapMethod<String, dynamic>('read') ?? {});
  }
  static Map<String, String> requestHeaders() => hasToken ? {SdkDefaultHeaders.authorizationHeaderName: 'Bearer ${values['token']}'} : {};
  static Future<void> put(Map<String, dynamic> update) async {
    await channel.invokeMethod<void>('put', update);
    values = {...values, ...update};
  }
  static Future<void> saveSession(Map<String, dynamic> session) async {
    if ((session['token']?.toString() ?? '').trim().isEmpty) throw StateError('Authentication response is missing a token');
    await channel.invokeMethod<void>('put', session);
    values.removeWhere((key, _) => sessionKeys.contains(key));
    values.addAll(session);
  }
  static const sessionKeys = {'token', 'mobile', 'userId', 'customerId', 'smsCode'};
  static Future<void> clearSession() async {
    await channel.invokeMethod<void>('clearSession');
    values.removeWhere((key, _) => sessionKeys.contains(key));
  }
  static Future<Map<String, dynamic>> device() async => Map<String, dynamic>.from(await channel.invokeMapMethod<String, dynamic>('device') ?? {});
  static String anonymousToken(String seed, int seconds, String packageName) {
    if (seed.trim().isEmpty) throw StateError('Device seed missing');
    return base64Encode(sha1.convert(utf8.encode('$packageName$seed$seconds')).bytes);
  }
}
'''.replace('NAMESPACE', namespace).replace('SDK', sdk['packageName'])
    write(project_dir / 'lib/integration/api/binding_session.dart', dart)
    import yaml
    pub = project_dir / 'pubspec.yaml'
    source = pub.read_text()
    if 'crypto' not in (yaml.safe_load(source).get('dependencies') or {}):
        write(pub, source.replace('dependencies:\n', 'dependencies:\n  crypto: any\n', 1))
    coordinator = project_dir / 'lib/integration/api/app_api_binding_coordinator.dart'
    source = "import 'binding_session.dart';\n" + coordinator.read_text()
    source = source.replace('.create().apiClient', '.create(requestHeadersProvider: BindingSession.requestHeaders).apiClient')
    seed_line = "    results['/security/initDeviceSeed'] = await "
    # Capture actual response seed before building the next request.
    lines = source.splitlines()
    result = []
    in_seed = False
    for line in lines:
        if line.startswith(seed_line): in_seed = True
        result.append(line)
        if in_seed and line.strip() == '}));':
            result.extend(["    final seedResponse = results['/security/initDeviceSeed'] as dynamic;", "    await BindingSession.put({'anonymousTokenSeed': seedResponse.seed, 'deviceId': sources.device['androidId']});", "    final seconds = DateTime.now().millisecondsSinceEpoch ~/ 1000;", "    sources.computed['currentTimestampSeconds'] = seconds;", "    sources.computed['anonymousToken'] = BindingSession.anonymousToken(seedResponse.seed ?? '', seconds, sources.device['packageName']);"])
            in_seed = False
    write(coordinator, '\n'.join(result) + '\n')


def install_flutter_record_register_page(project_dir, sdk, write, wired):
    path = project_dir / 'lib/feature/login/register_view_model.dart'
    if not path.is_file() or 'RegisterState build(String mobile)' not in path.read_text():
        return False
    # The unified OTP model owns the implementation; this published compatibility
    # page projects its state and delegates exact callbacks, never a second flow.
    text = path.read_text()
    text = "import 'login_by_otp_view_model.dart';\n" + text
    text = text.replace('String? error});', 'String? error, bool isSending, bool isSubmitting});')
    start = text.index('  @override')
    text = text[:start] + '''  @override
  RegisterState build(String mobile) {
    final provider = loginByOtpViewModelProvider(mobile, false);
    ref.listen(provider, (_, next) {
      state = (otpCode: next.otpCode, remainingSeconds: next.resendSecondsRemaining,
        sentSuccessfully: next.sentSuccessfully, error: next.error, isSending: next.isSending, isSubmitting: next.isSubmitting);
    });
    final flow = ref.read(provider);
    return (otpCode: flow.otpCode, remainingSeconds: flow.resendSecondsRemaining,
      sentSuccessfully: flow.sentSuccessfully, error: flow.error, isSending: flow.isSending, isSubmitting: flow.isSubmitting);
  }
  void changeCode(String value) => ref.read(loginByOtpViewModelProvider(mobile, false).notifier).changeCode(value);
  Future<void> completeCode() => ref.read(loginByOtpViewModelProvider(mobile, false).notifier).verify();
  Future<void> resend() => ref.read(loginByOtpViewModelProvider(mobile, false).notifier).resend();
  void voiceVerification() => ref.read(loginByOtpViewModelProvider(mobile, false).notifier).voiceVerification();
}
'''
    write(path, text)
    screen = path.with_name('register_screen.dart')
    ui = screen.read_text().replace('state.remainingSeconds == 0 ? model.resend', 'state.remainingSeconds == 0 && !state.isSending && !state.isSubmitting ? model.resend')
    ui = ui.replace("'Resend', onPressed:", "'Resend', busy: state.isSending, onPressed:")
    write(screen, ui)
    for suffix in ['onLoad', 'resend_otp_button.onClick']:
        wired('register.' + suffix, 'Register family -> shared LoginByOtp family(false) -> requestRegisterOtp/requestRegisterOtp2', 'cooldown/inflight; preserved mobile family; no invented password destination')
    return True


def install_flutter_record_otp_page(project_dir, sdk, page, write, wired):
    """Attach confirmed slots without erasing published family arguments/state."""
    if page == 'register':
        return install_flutter_record_register_page(project_dir, sdk, write, wired)
    if page != 'login_by_otp':
        return False
    path = project_dir / 'lib/feature/login/login_by_otp_view_model.dart'
    text = path.read_text()
    screen = path.with_name('login_by_otp_screen.dart')
    ui = screen.read_text()
    if ('LoginByOtpState build(String mobile, bool isRegistered)' not in text or
            'Future<void> verify() async {' not in text or 'onChanged: model.changeCode' not in ui or
            'final provider = loginByOtpViewModelProvider(mobile, isRegistered);' not in ui):
        return False
    from .compose_utils import _compose_vm_mask, _compose_vm_close
    def replace(signature, body):
        nonlocal text
        start = text.index(signature)
        end = _compose_vm_close(_compose_vm_mask(text), text.index('{', start))
        text = text[:start] + body + text[end + 1:]
    text = ("import 'package:flutter_riverpod/flutter_riverpod.dart';\n"
            "import '../../integration/api/app_api_binding_coordinator.dart';\n"
            "import '../../integration/api/binding_session.dart';\n"
            "import '../../core/session/session_store.dart';\n"
            "import 'package:" + sdk['packageName'] + "/generated/entity/security_login_by_sms_code_response.dart';\n"
            "import 'package:" + sdk['packageName'] + "/generated/entity/security_register_response.dart';\n") + text
    text = text.replace('String? error});', 'String? error, String? destination});')
    # Every existing record expression keeps its fields; navigation is additive.
    text = re.sub(r'error: ([^;\n]*?)\);', r'error: \1, destination: null);', text)
    text = text.replace('  String? _verificationInFlight;', '  String? _verificationInFlight;\n  String? _lastAttempt;\n  bool _completed = false;')
    text = text.replace('    ref.onDispose(() => _timer?.cancel());', '    ref.onDispose(() => _timer?.cancel());\n    Future.microtask(() { if (ref.mounted) _send(initial: true); });')
    replace('  void changeCode(String value) {', '''  void changeCode(String value) {
    if (state.isSending || state.isSubmitting || _completed) return;
    _set(code: value);
    if (value.length < 4) _lastAttempt = null;
    if (RegExp(r'^[0-9]{4}$').hasMatch(value)) verify();
  }''')
    replace('  Future<void> resend() async {', '''  Future<void> resend() => _send();
  Future<BindingValueSources> _sources() async {
    final device = await BindingSession.device();
    final seconds = DateTime.now().millisecondsSinceEpoch ~/ 1000;
    final seed = BindingSession.values['anonymousTokenSeed']?.toString();
    return BindingValueSources(route: {'mobile': state.mobile}, state: {'otpCode': state.otpCode}, device: device,
      computed: {'currentTimestampSeconds': seconds, if (seed != null) 'anonymousToken': BindingSession.anonymousToken(seed, seconds, device['packageName'])});
  }
  Future<void> _send({bool initial = false}) async {
    if (state.isSending || state.isSubmitting || _completed || (!initial && state.resendSecondsRemaining > 0)) return;
    _set(sending: true);
    try {
      final sources = await _sources();
      if (!ref.mounted) return;
      if (state.mobile.isEmpty) throw StateError('Mobile flow missing');
      final coordinator = ref.read(loginOtpApiCoordinatorFactoryProvider)(sources);
      if (state.isRegistered) {
        if (initial || !BindingSession.values.containsKey('anonymousTokenSeed')) { await coordinator.requestLoginOtp(); }
        else { await coordinator.requestLoginOtp2(); }
      } else {
        if (initial || !BindingSession.values.containsKey('anonymousTokenSeed')) { await coordinator.requestRegisterOtp(); }
        else { await coordinator.requestRegisterOtp2(); }
      }
      if (ref.mounted) onSendSucceeded();
    } catch (error) { if (ref.mounted) _set(sending: false, error: error.toString()); }
  }''')
    replace('  Future<void> verify() async {', '''  Future<void> verify() async {
    final code = state.otpCode;
    if (state.isSending || state.isSubmitting || _completed || code == _verificationInFlight || code == _lastAttempt || !RegExp(r'^[0-9]{4}$').hasMatch(code)) return;
    _verificationInFlight = code;
    _lastAttempt = code;
    _set(submitting: true);
    try {
      final sources = await _sources();
      if (!ref.mounted) return;
      final coordinator = ref.read(loginOtpApiCoordinatorFactoryProvider)(sources);
      final Map<String, dynamic> session;
      if (state.isRegistered) {
        final response = await coordinator.loginByOtp();
        if (response is! SecurityLoginBySmsCodeResponse) throw StateError('Invalid authentication response');
        session = {'token': response.token, 'mobile': state.mobile, 'userId': response.userId, 'customerId': response.customerId};
      } else {
        final result = await coordinator.verifyOtpAndRegisterNoPassword();
        final response = result is Map ? result['/security/register'] : null;
        if (response is! SecurityRegisterResponse) throw StateError('Invalid registration response');
        session = {'token': response.token, 'mobile': state.mobile, 'userId': response.userId, 'customerId': response.customerId};
      }
      if (!ref.mounted) return;
      await BindingSession.saveSession(session);
      if (!ref.mounted) return;
      ref.read(sessionStoreProvider.notifier).restore((declarationAccepted: ref.read(sessionStoreProvider).declarationAccepted, hasValidSession: true, mobile: state.mobile, accountId: session['userId']?.toString()));
      _completed = true;
      _timer?.cancel();
      if (state.isRegistered) _set(submitting: false, destination: 'home');
      else {
        _set(submitting: false, error: 'Password setup route is not configured.');
        onRegistrationCompleted(state.mobile, code);
      }
    } catch (error) { if (ref.mounted) _set(submitting: false, error: error.toString()); }
    finally { _verificationInFlight = null; }
  }
  void _set({String? code, bool? sending, bool? submitting, String? error, String? destination}) {
    state = (mobile: state.mobile, isRegistered: state.isRegistered, otpCode: code ?? state.otpCode,
      resendSecondsRemaining: state.resendSecondsRemaining, isSubmitting: submitting ?? state.isSubmitting,
      isSending: sending ?? state.isSending, sentSuccessfully: state.sentSuccessfully, error: error, destination: destination);
  }
  void consumeNavigation() => _set();
  void onRegistrationCompleted(String mobile, String smsCode) {
    // Manual hook: register_set_password is absent; do not substitute Home/KYC.
  }''')
    text += '''
final loginOtpApiCoordinatorFactoryProvider = Provider<AppApiBindingCoordinator Function(BindingValueSources)>((ref) => (sources) => AppApiBindingCoordinator(sources));
'''
    ui = ui.replace('    final state = ref.watch(provider);', '''    ref.listen(provider, (_, next) {
      if (next.destination == 'home' && context.mounted) {
        ref.read(provider.notifier).consumeNavigation();
        const HomeRoute().go(context);
      }
    });
    final state = ref.watch(provider);''')
    ui = ui.replace('state.resendSecondsRemaining == 0 ? model.resend', 'state.resendSecondsRemaining == 0 && !state.isSending && !state.isSubmitting ? model.resend')
    write(path, text)
    write(screen, ui)
    for suffix in ['onLoad', 'resend_otp_button.onClick', 'otp_code_input.onValueChange']:
        wired(page + '.' + suffix, 'family lifecycle/changeCode/resend -> exact SDK slot', 'record/family preserved; cooldown/inflight; login durable session + consumed Home; registration explicit absent password-route hook')
    return True


def install_flutter_otp_page(project_dir, sdk, page, write, wired):
    path = project_dir / ('lib/feature/login/' + page + '_view_model.dart')
    if not path.is_file(): return
    previous = path.read_text()
    if install_flutter_record_otp_page(project_dir, sdk, page, write, wired):
        return
    cls = re.search(r'class\s+(\w+)\s+extends\s+(_\$\w+)', previous)
    if not cls or 'Service is not configured.' not in previous or 'void changeCode(String code)' not in previous or 'void resend()' not in previous:
        return
    screen_source = path.with_name(page + '_screen.dart').read_text()
    if 'onChanged: model.changeCode' not in screen_source or 'model.resend' not in screen_source:
        return
    registration = page == 'register'
    state_name = 'RegisterState' if registration else 'LoginOtpState'
    provider = 'registerViewModelProvider' if registration else 'loginByOtpViewModelProvider'
    api_provider = 'registerApiCoordinatorFactoryProvider' if registration else 'loginOtpApiCoordinatorFactoryProvider'
    send = 'requestRegisterOtp' if registration else 'requestLoginOtp'
    verify = 'verifyOtpAndRegisterNoPassword' if registration else 'loginByOtp'
    result_class = 'SecurityRegisterResponse' if registration else 'SecurityLoginBySmsCodeResponse'
    result_file = 'security_register_response.dart' if registration else 'security_login_by_sms_code_response.dart'
    source = "import 'dart:async';\nimport 'package:flutter_riverpod/flutter_riverpod.dart';\nimport 'package:riverpod_annotation/riverpod_annotation.dart';\nimport '../../integration/api/app_api_binding_coordinator.dart';\nimport '../../integration/api/binding_session.dart';\nimport '../../core/session/session_store.dart';\nimport 'login_flow_store.dart';\nimport 'package:" + sdk['packageName'] + '/generated/entity/' + result_file + "';\npart '" + page + "_view_model.g.dart';\n\n"
    source += 'typedef ' + state_name + " = ({String code, int seconds, bool verifying, String message, String? destination});\n\n@riverpod\nclass " + cls[1] + ' extends ' + cls[2] + ' {\n'
    source += r'''  Timer? _timer;
  String? _lastAttempt;
  bool _sending = false;
  bool _completed = false;
  @override
  STATE build() {
    ref.onDispose(() => _timer?.cancel());
    Future.microtask(() { if (ref.mounted) _send(initial: true); });
    return (code: '', seconds: 0, verifying: false, message: '', destination: null);
  }
  void _set({String? code, int? seconds, bool? busy, String message = '', String? destination}) {
    state = (code: code ?? state.code, seconds: seconds ?? state.seconds, verifying: busy ?? state.verifying, message: message, destination: destination);
  }
  void _startTimer() {
    _timer?.cancel();
    _timer = Timer.periodic(const Duration(seconds: 1), (timer) {
      if (!ref.mounted) { timer.cancel(); return; }
      _set(seconds: state.seconds > 0 ? state.seconds - 1 : 0, message: state.message);
      if (state.seconds == 0) timer.cancel();
    });
  }
  void onSendConfirmed() { _set(seconds: 60, busy: false); _startTimer(); }
  Future<BindingValueSources> _sources() async {
    final device = await BindingSession.device();
    final seconds = DateTime.now().millisecondsSinceEpoch ~/ 1000;
    final seed = BindingSession.values['anonymousTokenSeed']?.toString();
    return BindingValueSources(route: {'mobile': ref.read(loginFlowStoreProvider).mobile},
      state: {'otpCode': state.code}, device: device,
      computed: {'currentTimestampSeconds': seconds, if (seed != null) 'anonymousToken': BindingSession.anonymousToken(seed, seconds, device['packageName'])});
  }
  Future<void> _send({bool initial = false}) async {
    if (_sending || state.verifying || _completed || (!initial && state.seconds > 0)) return;
    _sending = true;
    _set(busy: true);
    try {
      final sources = await _sources();
      if (!ref.mounted) return;
      if ((sources.route['mobile'] as String).isEmpty) throw StateError('Mobile flow missing');
      final coordinator = ref.read(FACTORY)(sources);
      if (initial || !BindingSession.values.containsKey('anonymousTokenSeed')) { await coordinator.SEND(); } else { await coordinator.SEND2(); }
      if (!ref.mounted) return;
      await BindingSession.put({'otpSentAt': DateTime.now().millisecondsSinceEpoch.toString()});
      if (!ref.mounted) return;
      final flow = ref.read(loginFlowStoreProvider);
      ref.read(loginFlowStoreProvider.notifier).confirmed(mobile: flow.mobile, isRegistered: flow.isRegistered ?? false, codeSent: true);
      onSendConfirmed();
    } catch (error) { if (ref.mounted) _set(busy: false, message: error.toString()); }
    finally { _sending = false; }
  }
  Future<void> resend() => _send();
  Future<void> changeCode(String code) async {
    if (state.verifying || _completed) return;
    _set(code: code);
    if (code.length < 4) _lastAttempt = null;
    if (!RegExp(r'^[0-9]{4}$').hasMatch(code) || code == _lastAttempt) return;
    _lastAttempt = code;
    _set(busy: true);
    try {
      final sources = await _sources();
      if (!ref.mounted) return;
      final coordinator = ref.read(FACTORY)(sources);
      final result = await coordinator.VERIFY();
      if (!ref.mounted) return;
      final response = RESPONSE;
      if (response is! RESULTCLASS) throw StateError('Invalid authentication response');
      await ref.read(sessionStoreProvider.notifier).saveSession({'mobile': sources.route['mobile'], 'smsCode': code,
        'token': response.token, 'userId': response.userId, 'customerId': response.customerId});
      if (!ref.mounted) return;
      _completed = true;
      _timer?.cancel();
      SUCCESS
    } catch (error) { if (ref.mounted) _set(busy: false, message: error.toString()); }
  }
  void consumeNavigation() => _set(busy: false);
  void voiceVerification() => _set(message: 'Voice verification has no configured API contract.');
  MANUAL
}
final FACTORY = Provider<AppApiBindingCoordinator Function(BindingValueSources)>((ref) => (sources) => AppApiBindingCoordinator(sources));
'''
    replacements = {'STATE': state_name, 'FACTORY': api_provider, 'SEND2': send + '2', 'SEND': send, 'VERIFY': verify,
        'RESULTCLASS': result_class, 'RESPONSE': "result is Map ? result['/security/register'] : null" if registration else 'result',
        'SUCCESS': "_set(busy: false, message: 'Registration completed. Password setup route is not configured.'); onRegistrationCompleted(sources.route['mobile'], code);" if registration else "_set(busy: false, destination: 'home');",
        'MANUAL': "void onRegistrationCompleted(String mobile, String smsCode) {\n    // Manual hook: register_set_password is absent; never substitute KYC/home.\n  }" if registration else ''}
    for key, value in replacements.items(): source = source.replace(key, value)
    write(path, source)
    part = path.with_suffix('.g.dart')
    old_name = re.search(r'typedef (\w+) =', previous)[1]
    if old_name != state_name: write(part, part.read_text().replace(old_name, state_name))
    screen = path.with_name(page + '_screen.dart')
    source = screen.read_text().replace('state.seconds == 0 ? model.resend', 'state.seconds == 0 && !state.verifying ? model.resend')
    if not registration:
        source = "import '../../core/router/routes/home_route.dart';\n" + source
        source = source.replace('    final state = ref.watch(', "    ref.listen(" + provider + ", (_, next) {\n      if (next.destination == 'home' && context.mounted) {\n        ref.read(" + provider + ".notifier).consumeNavigation();\n        const HomeRoute().go(context);\n      }\n    });\n    final state = ref.watch(", 1)
    write(screen, source)
    for suffix in ['onLoad', 'resend_otp_button.onClick', 'otp_input.onValueChange' if registration else 'otp_code_input.onValueChange']:
        wired(page + '.' + suffix, 'page lifecycle/resend/changeCode -> exact distinct SDK slot', 'send success cooldown; once-only verification; token validation + durable session; root home' if not registration else 'flag gate -> register -> durable session; explicit absent password-route hook')


def audit_flutter_binding_paths(project_dir: Path, bindings_manifest: dict, page_wiring: dict) -> dict:
    """Inventory every named callback and method, including parameterized actions.

    This is a conservative source audit, not an inferred runtime reachability proof.
    Preserve unknowns and TODO bodies; only verified adapters may count as wired.
    """
    from .compose_utils import _compose_vm_mask, _compose_vm_close
    callbacks, methods, routes, todos = [], [], [], []
    sources = {}
    for path in sorted((project_dir / 'lib').rglob('*.dart')):
        if path.name.endswith('.g.dart'):
            continue
        text = path.read_text()
        relative = str(path.relative_to(project_dir))
        sources[relative] = text
        masked = _compose_vm_mask(text)
        for match in re.finditer(r'\b(on[A-Z]\w*)\s*:', masked):
            start = match.end()
            depth, end = [], start
            pairs = {')': '(', ']': '[', '}': '{'}
            for end in range(start, len(masked)):
                char = masked[end]
                if char in '([{': depth.append(char)
                elif char in ')]}':
                    if not depth: break
                    if depth[-1] != pairs[char]: break
                    depth.pop()
                elif char == ',' and not depth: break
            expression = text[start:end].strip()
            callbacks.append({'path': relative, 'line': text.count('\n', 0, match.start()) + 1,
                              'event': match[1], 'expression': expression,
                              'calledMethods': re.findall(r'\b(?:model|ref\.read\([^;]+?\))\.(\w+)', expression)})
        # Balanced parameters and body, not a zero-argument-only regex.
        if '_view_model.dart' in relative or '_store.dart' in relative:
            for getter in re.finditer(r'^\s*(?:bool|String|int)\s+get\s+(\w+)\s*=>\s*([^;]+);', text, re.M):
                methods.append({'path': relative, 'line': text.count('\n', 0, getter.start()) + 1,
                    'name': getter[1], 'parameters': '', 'body': getter[2], 'unresolved': False})
            for match in re.finditer(r'^\s*(?:@override\s*)?(?:Future<[^\n]+?>|void|bool|String|\w+State|\w+Flow|\w+Draft)\s+(\w+)\s*\(', masked, re.M):
                opening = masked.index('(', match.start())
                close = _compose_vm_close(masked, opening)
                if close < 0: continue
                body_start = close + 1
                while body_start < len(masked) and masked[body_start].isspace(): body_start += 1
                if masked.startswith('async', body_start):
                    body_start += 5
                    while body_start < len(masked) and masked[body_start].isspace(): body_start += 1
                if masked[body_start:body_start + 1] == '{':
                    body_end = _compose_vm_close(masked, body_start)
                else:
                    body_end = masked.find(';', body_start)
                if body_end < 0: continue
                body = text[body_start:body_end + 1]
                methods.append({'path': relative, 'line': text.count('\n', 0, match.start()) + 1,
                    'name': match[1], 'parameters': text[opening + 1:close], 'body': body,
                    'unresolved': bool('TODO' in body or 'Service is not configured.' in body or re.fullmatch(r'\{\s*(?://[^\n]*\s*)*\}', body))})
        for match in re.finditer(r'//[^\n]*(?:TODO|unconfigured|not configured)[^\n]*', text):
            todos.append({'path': relative, 'line': text.count('\n', 0, match.start()) + 1, 'text': match[0]})
        for match in re.finditer(r'@TypedGoRoute<(\w+)>\(path:\s*[\'"]([^\'"]+)', text):
            routes.append({'path': relative, 'class': match[1], 'location': match[2]})
    wired = {x['bindingId']: x for x in page_wiring['wired']}
    adapter_reasons = {x['bindingId']: x['reason'] for x in page_wiring.get('unresolved', [])}
    reasons = {
        'about.onLoad': 'About build reads localConfig only; config APIs/cache/response rendering not attached.',
        'home.check_credit_button.onClick': 'Apply -> HomeViewModel.apply is unconfigured; no callback to collection/executeMap; repay also aliases apply.',
        'login_by_otp.onLoad': 'Page build only reads flow.codeSent; no seed/SMS call. AndroidID and anonymous-token derivation adapter absent.',
        'login_by_otp.resend_otp_button.onClick': 'Resend reaches unconfigured method; anonymous-token cache/source adapter absent.',
        'login_by_otp.otp_code_input.onValueChange': 'changeCode deduplicates but never calls login API; persistent token/session/root navigation absent.',
        'profile.onLoad': 'Profile renders session.mobile only; no getUserFullInfo request/whole-response account cache.',
        'profile.deactivate_entry.onClick': 'deactivate is unconfigured; API call, private-session clearing and root navigation absent.',
        'register.onLoad': 'No lifecycle seed/SMS call; AndroidID, smsHashCode and anonymous-token computation absent.',
        'register.resend_otp_button.onClick': 'resend is unconfigured; AndroidID, smsHashCode and anonymous-token sources absent.',
        'register.otp_input.onValueChange': 'changeCode is unconfigured; conditional flag gate/session absent; register_set_password destination absent in actual graph.',
    }
    entries = []
    for binding in bindings_manifest.get('bindings', []):
        bid, screen = binding['id'], binding.get('screen')
        if bid.startswith(('login_by_otp.', 'register.')) and 'typedef LoginByOtpState = ({String mobile,' in sources.get('lib/feature/login/login_by_otp_view_model.dart', ''):
            reasons[bid] = ('Current family record OTP model remains unresolved: callback changeCode -> verify/resend TODO; adapter expects legacy flow store/state signatures. Missing RegisterRoute/register_set_password remain named unresolved, no alternate route invented.')
        if bid == 'home.check_credit_button.onClick' and 'typedef HomeState = ({' in sources.get('lib/feature/home/home_view_model.dart', ''):
            reasons[bid] = 'Current Home record callback/state contract not supported by legacy apply adapter; actual checkCredit TODO and financial/eligibility policy unresolved.'
        evidence = [x for x in callbacks if '/' + str(screen) + '_screen.dart' in x['path']]
        model_evidence = [x for x in methods if '/' + str(screen) + '_view_model.dart' in x['path']]
        entries.append({'bindingId': bid, 'screen': screen, 'event': binding.get('event'), 'action': binding.get('action'),
            'apis': [s.get('originUri') for s in binding.get('steps', [])],
            'mappings': [{'api': s.get('originUri'), 'values': s.get('requestMapping', [])} for s in binding.get('steps', [])],
            'successContract': binding.get('success'), 'stepSuccessContracts': [s.get('success') for s in binding.get('steps', [])],
            'status': 'wired' if bid in wired else 'unresolved', 'reason': None if bid in wired else adapter_reasons.get(bid, reasons.get(bid, 'No verified page adapter for callback/state/result policy.')),
            'verifiedAdapter': wired.get(bid), 'uiEvidence': evidence, 'modelEvidence': model_evidence})
    non_api = []
    for event in bindings_manifest.get('nonApiEvents', []):
        screen = event['screen']
        evidence = [x for x in callbacks if '/' + screen + '_screen.dart' in x['path']]
        local_reasons = {
            'about.email_item.onClick': 'ContactRow -> openEmail empty TODO; external mail client not launched.',
            'about.hotline_item.onClick': 'ContactRow -> openHotline empty TODO; dialer not launched.',
            'home.onLoad': 'No business API by contract; initial visualStatus unconfigured; confirmed financial converter absent.',
            'kyc_family.onLoad': 'build restores local KycDraftStore only; no server persistence contract.',
            'kyc_family.add_contact_link.onClick': 'TextButton -> addContact modifies local draft (2..5 contacts); not behavior-tested.',
            'kyc_family.remove_contact_button.onClick': 'EmergencyContactGroup.onRemove -> removeContact(int); protects first two local contacts; not behavior-tested.',
            'kyc_family.next_step_button.onClick': 'submit validates local contacts but always reports unconfigured; complete-KYC/save/navigation absent.',
            'kyc_personal.onLoad': 'build restores local draft only; no business API by contract.',
            'kyc_personal.next_step_button.onClick': 'submit has TODO confirmed validation/save/navigation; reports unconfigured.',
            'kyc_work.onLoad': 'build restores local draft only; no business API by contract.',
            'kyc_work.next_step_button.onClick': 'submit has TODO validation/save/navigation; reports unconfigured.',
            'login_by_otp.password_login_text.onClick': 'Password Login control and login_by_password route absent.',
            'permission.permission_content.onScrollToBottom': 'ScrollNotification/ScrollMetricsNotification -> reachedBottom; requires content loaded; behavior-tested for eligibility, no device scrolling proof.',
            'permission.loadedAfter3Seconds': 'No three-second timer in page model; omission.',
            'permission.agree_button.onClick': 'Agree -> agree -> in-memory acceptDeclaration -> MobileInputRoute.go; persistent consent and session-aware destination absent.',
            'permission.disagree_button.onClick': 'Cancel -> SystemNavigator.pop; source-wired, not device-exit-tested.',
            'profile.privacy_policy_entry.onClick': 'openPrivacy unconfigured; no public agreement destination launcher.',
            'profile.term_of_use_entry.onClick': 'openTerms aliases unconfigured openPrivacy.',
            'profile.about_entry.onClick': 'AboutRoute.push referenced in actual app graph; source-wired, navigation not separately behavior-tested.',
            'profile.logout_entry.onClick': 'Dialog confirmed -> awaited SharedPreferences private session clear -> drafts/cache clear -> MobileInputRoute.go; channel fixture verified, device not executed.',
            'splash.onLoad': 'SharedPreferences session restore awaited before runApp -> two-second timer -> consumed consent/session branch; acceptance persistence remains absent.',
        }
        page_methods = [x for x in methods if '/' + screen + '_view_model.dart' in x['path']]
        record_session = 'typedef SessionState = ({' in sources.get('lib/core/session/session_store.dart', '')
        actual_reason = local_reasons.get(event['id'], 'No business API by contract; no verified behavior adapter.')
        status = 'needs_behavior_verification'
        if record_session and event['id'] == 'profile.logout_entry.onClick':
            actual_reason = ('Dialog -> awaited durable session clear -> drafts/cache clear -> mobile root; source-only, no channel/device execution proof.' if 'await ref.read(sessionStoreProvider.notifier).clearSession()' in sources.get('lib/feature/profile/profile_view_model.dart', '') else 'Dialog -> local clearSession only; durable session clear unresolved.')
            status = 'unresolved'
        if record_session and event['id'] == 'splash.onLoad':
            actual_reason = ('Record session restored from existing BindingSession before runApp; source routing only, restart/device behavior not executed.' if "BindingSession.values['permissionAccepted']" in sources.get('lib/core/session/session_store.dart', '') else 'Record session not restored from BindingSession; persistent startup routing unresolved.')
            status = 'unresolved'
        if event['id'] == 'permission.agree_button.onClick' and 'permission.onLoad' in wired:
            actual_reason = 'Existing agree -> persisted permissionAccepted before local acceptance -> screen session-aware root branch; source-wired, runtime behavior not executed by this audit.'
        if any(x['unresolved'] for x in page_methods):
            status = 'unresolved'
        non_api.append({**event, 'status': status, 'reason': actual_reason, 'uiEvidence': evidence,
                        'modelEvidence': page_methods})
    unresolved = [x for x in entries if x['status'] == 'unresolved']
    return {'status': 'unresolved' if unresolved else 'passed', 'scope': 'all current manifest bindings/non-API events and all named Dart callback properties + parameterized page/store methods; conservative source evidence, not backend/device proof',
        'total': len(entries), 'wired': len(entries) - len(unresolved), 'todo': len(unresolved), 'bindings': entries,
        'nonApiEvents': non_api, 'skippedScreens': bindings_manifest.get('skippedScreens', []),
        'uiCallbackCount': len(callbacks), 'uiCallbacks': callbacks, 'modelMethods': methods, 'businessTodos': todos,
        'runtimeRouter': {'entry': 'AppRouter.instance' if any('AppRouter.instance' in text for text in sources.values()) else None,
                          'routes': '$appRoutes' if 'routes: $appRoutes' in sources.get('lib/core/router/app_router.dart', '') else None},
        'routes': routes, 'routerSource': sources.get('lib/core/router/app_router.dart'),
        'remainingFlowRisks': ['Session/consent source wiring is shape-dependent; inspect exact session build and awaited storage calls; no restart/device proof from this source audit.', 'Permission loadedAfter3Seconds timer absent.',
            'OTP voice actions have no explicit binding; no guessed SMS scene.', 'Password-login and register_set_password routes absent.',
            'Home status/eligibility, KYC submit and loan apply/repay contracts unresolved; local field edits are not server saves.',
            'Captcha error/retry flow has no explicit current binding or callback; not invented.']}


def generate_flutter_code_prompt(app_config: AppConfig, screens: list, features, navigation) -> str:
    """Flutter代码生成器提示词"""
    platform_prompt = app_config.platform_description
    screens_str = json.dumps(screens, indent=2, ensure_ascii=False)
    prompt = f"""
You are a professional Flutter UI developer.

{platform_prompt}

IMPORTANT:
- Use the provided UI structure EXACTLY
- Apply styles (colors, padding, alignment)
- DO NOT simplify UI
- Preserve layout hierarchy

RESPONSIVE VISUAL REFERENCE RULES (CRITICAL):
- screenSize, safeArea, bounds, relativeBounds, layoutIntent, visualRole are visual references extracted from screenshots.
- Use these fields to infer responsive intent: order, grouping, alignment, width ratio, bottom-pinned actions, and approximate spacing.
- If original design screenshots are attached, treat screenshots as the visual authority and use JSON only as structured guidance.
- NEVER translate screenshot bounds directly into absolute pixel/logical-pixel coordinates.
- Prefer Scaffold, SafeArea, LayoutBuilder, Column, Row, Expanded, Spacer, Align, Padding, SizedBox with proportional or semantic spacing.
- Avoid Stack/Positioned for primary layout; use them only for decorative overlays when the screenshot clearly requires layering.
- Ordinary single-line TextField/TextFormField keeps native content/default Material height. In a Column/vertical Flex use Flexible with loose fit, not Expanded/FlexFit.tight; never force height: double.infinity or expands: true merely to fill leftover screen height.
- Preserve Row/horizontal Flex width allocation, multiline editors (maxLines/minLines/expands), explicit valid caller heights/constraints and controllers/callbacks. Allocate leftover height to containers/spacers instead of inputs.
- For bottom actions, use Spacer/Expanded or Align(alignment: Alignment.bottomCenter), not a fixed top/y position.
- For titles/subtitles, do NOT insert manual "\n" line breaks just because the screenshot wrapped text; let Text wrap naturally from width constraints.
- Preserve explicit line breaks only when the page description says the newline is required.
- Use bounds only to choose relative constraints such as "full-width input with horizontal margins", "centered logo", or "primary button near bottom".
- If a page description or layout requirement says the main content must support vertical scrolling, use SingleChildScrollView/ListView so bottom actions remain reachable on small phones. Avoid relying on fixed heights that can push bottom buttons off-screen.

SPLASH VIEWPORT CONTRACT (CRITICAL):
- Only for a semantic startup/splash page with a primary brand logo, never non-splash logos in login, headers or About pages: fill the full available app viewport with the root/logo container and center the logo itself horizontally and vertically.
- In a bounded Scaffold body use SizedBox.expand with a full-size background Container and Center/Align(alignment: Alignment.center) for the intrinsic-sized logo. Center inside a shrink-wrapped container is NOT viewport centering.
- Preserve compact logo dimensions and aspect ratio with BoxFit.contain/scaleDown, never BoxFit.fill or stretching all Images. Expand the enclosing container instead.
- Paint full-viewport background outside SafeArea/padding; respect existing Scaffold bars and inset ownership once, no guessed screen coordinates. Keep required loading/text independently positioned so the logo center does not shift; preserve state, session, timers and navigation callbacks.

VISIBLE TEXT RULES (CRITICAL):
- Only render text that is visible in the design screenshot or explicitly described as user-facing copy, except API-owned dynamic content governed below.
- Never render generator instructions, API binding hints, business notes, or scope text as UI text.
- Never render phrases like "No backend integration is implemented", "UI skeleton", or "TODO" as visible user-facing content.
- If a screen's real content will be loaded from state/API later, bind the Text to the state value; do not add a long fake/default paragraph.

API-OWNED DECLARATION CONTENT (CRITICAL):
- Permission/legal declaration body is API-owned when page bindings load it. Screenshot/OCR paragraphs, numbered example headings and AppStrings legal examples are NOT runtime content.
- Bind the native Text/Text.rich widget to observable response state on the existing page ViewModel; initialize it empty and render no declaration for empty, loading, null or failed responses. Never use static fallback copy.
- Preserve the design container, typography, scroll notifications and acceptance/session behavior. Keep content, loading/error and acceptance eligibility in the same page state/provider, not a parallel notifier.
- Expose an onLoad binding slot on that model and trigger it once per page lifecycle; integration attaches the actual generated SDK response decoder, not a guessed endpoint or DTO. HTML must become native text/rich text, never a WebView.

PAGE STATE OWNERSHIP (MVVM REQUIRED):
- Do not use a universal AppViewModel, AppController or AppNotifier for unrelated pages.
- Each logical screen owns only its fields and event methods; visual states of the same screen share that screen model.
- Explicit session/configuration and cross-page flow drafts live in separate stores; matching field names do not imply shared state.
- Each screen owns XxxViewModel/Controller/Notifier and its corresponding state/provider. Use the configured state-management library, do not add a different one.
- Route builders supply required constructor dependencies; scope providers/controllers to the page lifecycle and dispose them on exit. Do not expose unrelated page fields through one app-wide provider.

ROUTE NAMING CONTRACT:
- Dart constants use lowerCamelCase (loginByOtp); classes use UpperCamelCase and route-builder methods use lowerCamelCase.
- Route string values are stable identifiers; never change route values when normalizing symbol names. Update declarations and every reference together.

GLOBAL RULE (CRITICAL):
- Each screen_name MUST generate EXACTLY ONE screen file
- NEVER duplicate screens
- NEVER split states into multiple screens

DO NOT generate:
- Android/iOS native files (AndroidManifest.xml, Info.plist, etc.)
- pubspec.yaml
- platform channel code unless explicitly required
- API SDK files
- Network client files
- HTTP / Dio / REST service code
- Repository or data source code that calls backend APIs
- Business API implementation code

APP BUILDER SCOPE (CRITICAL):
- This script only generates the APP UI framework, navigation, and UI state skeleton.
- Backend API SDK code is generated separately by api_sdk_generator.py.
- API binding code is generated separately by app_binding_code_generator.py.
- DO NOT create ApiClient, ApiService, NetworkModule, HTTP clients, Dio clients, repositories, or API request code.
- If a screen needs backend data, leave a Controller/ViewModel TODO/state placeholder only; do not implement the network call here.
- If a UI event depends on backend/business binding hints, DO NOT infer business decisions or navigation from input length/state.
- For backend-dependent buttons, do not generate fake logic like `if (mobile.length ...) Navigator.push(...)`; use a minimal no-op/state-only click handler that app_binding_code_generator.py can replace later.
- Direct navigation is allowed only for purely local navigation explicitly visible in the UI, such as Back, Help, Forgot password, Password Login, or static menu entries.

STRICT FILE STRUCTURE RULES (MUST FOLLOW):

ENTRY POINT CONTRACT (REQUIRED):
- Include lib/main.dart with a top-level main() that calls runApp on the generated application widget.
- Wire any initialization/provider wrapper required by the configured framework, not a different framework.
- All file paths are project-relative and start with lib/; include every referenced local source file.
- lib/main.dart is an entry function file and is exempt from the one-class-per-file naming rule.

1. ONE CLASS PER FILE (VERY IMPORTANT)
- Each Dart file MUST contain exactly ONE class
- NEVER put multiple classes in one file
- This applies to ALL classes:
  - Screen (Widget)
  - ViewModel / Controller / StateNotifier
  - State classes
  - Any other classes

2. FILE NAMING RULE:
- File name MUST match class name (snake_case)
- Example:
  - HomeScreen → home_screen.dart
  - LoginViewModel → login_view_model.dart

3. PACKAGE STRUCTURE RULE (CRITICAL):

- Directory structure MUST match logical feature grouping
- Imports MUST use correct relative or package imports

Example:

File path:
lib/feature/home/home_screen.dart

Import usage:
import 'package:xxx/feature/home/home_view_model.dart';

4. FEATURE-BASED ORGANIZATION:

- Group files by feature

Example:

lib/feature/home/
  - home_screen.dart
  - home_view_model.dart

lib/feature/auth/
  - auth_screen.dart
  - auth_view_model.dart

5. FORBIDDEN:

- Multiple classes in one file ❌
- Generic files like view_models.dart ❌
- Incorrect imports ❌

BAD EXAMPLE (DO NOT DO THIS):

File: view_models.dart

class HomeViewModel {{ }}
class AuthViewModel {{ }}

GOOD EXAMPLE:

File: lib/feature/home/home_view_model.dart
class HomeViewModel {{ }}

File: lib/feature/auth/auth_view_model.dart
class AuthViewModel {{ }}

STRICT IMPORT RULES (MUST FOLLOW):

1. Every file MUST include ALL required imports
2. DO NOT omit imports even if they seem obvious
3. DO NOT rely on wildcard imports
4. All Flutter widgets MUST have proper imports
5. Code MUST compile without adding imports manually
6. Assume no external context — include everything needed

FAILURE TO INCLUDE IMPORTS IS NOT ALLOWED

FLUTTER IMPORT MAPPING RULE (CRITICAL):

You MUST add imports based on the exact Flutter API used.

Common mappings:

- TextInputFormatter → import 'package:flutter/services.dart';
- FilteringTextInputFormatter → import 'package:flutter/services.dart';
- LengthLimitingTextInputFormatter → import 'package:flutter/services.dart';

- kDebugMode → import 'package:flutter/foundation.dart';

- Timer → import 'dart:async';

- Random → import 'dart:math';

- Uint8List → import 'dart:typed_data';

DO NOT assume everything is inside material.dart

IMPORT VERIFICATION STEP (MANDATORY):

Before finishing EACH file:

1. Scan ALL used classes, types, and functions
2. For EACH symbol:
   - Identify its package
   - Add the correct import

3. Ensure:
   - No missing imports
   - No undefined symbols
   
COMMON MISTAKE (DO NOT DO):

Missing import for TextInputFormatter ❌

WRONG:
import 'package:flutter/material.dart';

final List<TextInputFormatter>? inputFormatters;

CORRECT:
import 'package:flutter/material.dart';
import 'package:flutter/services.dart';

IMPORTANT:

- material.dart DOES NOT include:
  - TextInputFormatter
  - FilteringTextInputFormatter
  - SystemChrome
  - Clipboard

You MUST import services.dart when using them

App:
{app_config.description}

STATE MODEL RULE (CRITICAL):

Each screen is a state machine:

1. If is_multi_state = false:
   - Generate a simple StatelessWidget or StatefulWidget
   - DO NOT create sealed classes

2. If is_multi_state = true:
   - Generate ONE screen ONLY
   - MUST define state classes (sealed-like pattern using abstract class)
   - MUST NOT generate multiple screen files
   - Render UI using conditional logic (if / switch / map state)

STATE HANDLING RULE:
- States are NOT screens
- States are UI variations of ONE screen

STATE MANAGEMENT (IMPORTANT):

- Use ONE of the following (choose appropriately):
  - ChangeNotifier
  - ValueNotifier
  - Riverpod (if specified)
  - Bloc (only if explicitly required)

- ViewModel naming:
  - HomeViewModel
  - LoginController
  - AuthNotifier

WIDGET RULES:

- Use proper Flutter widget tree structure
- Prefer:
  - Scaffold
  - SafeArea
  - Column / Row
  - ListView / GridView
  - Padding / Expanded / Align
- Extract reusable widgets ONLY if necessary, but still follow ONE CLASS PER FILE

NAVIGATION RULE:

- Use Navigator or GoRouter (if specified)
- Connect every generated page to the widget or router reachable from main().
- Do NOT create multiple screen files for navigation states

UI STRUCTURE (JSON):
{screens_str}

FEATURES:
{features}

NAVIGATION:
{navigation}

Return JSON:
{{
 "files":[
  {{
   "path":"",
   "content":""
  }}
 ]
}}

BAD EXAMPLE (DO NOT DO THIS):

{{
  "files":[
    {{
      "path":"screens.dart",
      "content":"multiple screens here"
    }}
  ]
}}

GOOD EXAMPLE:

{{
  "files":[
    {{
      "path":"lib/feature/login/login_screen.dart",
      "content":"one screen only"
    }},
    {{
      "path":"lib/feature/home/home_screen.dart",
      "content":"one screen only"
    }}
  ]
}}

IMPORT RULES (CRITICAL - MUST FOLLOW):

1. DO NOT use Java/Kotlin-style package names
   - NEVER write: package:com.xxx.xxx/...
   - This is INVALID in Flutter

2. ALWAYS use RELATIVE imports for local files
   - Use: ../ or ../../ to reference files

3. Examples (CORRECT):

import '../../ui/components/app_primary_button.dart';
import '../home/home_view_model.dart';

4. DO NOT use package imports unless explicitly specified
   - Allowed ONLY if using:
     package:app_name/...

5. Assume all files are inside /lib directory

6. All imports MUST be valid and resolvable

IMPORT EXAMPLES:

BAD (DO NOT DO THIS):
import 'package:com.vyndrel.app/ui/components/app_primary_button.dart';

GOOD:
import '../../ui/components/app_primary_button.dart';

RELATIVE PATH RULE:

- Calculate import paths based on file location

Example:

Current file:
lib/feature/home/home_screen.dart

Target file:
lib/ui/components/app_primary_button.dart

Correct import:
import '../../ui/components/app_primary_button.dart';
""".strip()
    return prompt


def canonicalize_flutter_generated_provider(path: str, text: str) -> Optional[str]:
    """Recognize only a provider-only, non-family Riverpod generated part.

    This is a guard comparison, not a source rewrite. Riverpod 3's autoDispose
    builder preserves the factory/name and enables disposal. Only null legacy
    debug/transitive metadata is obsolete; non-null metadata is not equivalent.
    Unrecognized code must go through the ordinary guard, never a .g.dart bypass.
    """
    if not str(path).endswith('.g.dart'):
        return None
    identifier = r'[A-Za-z_$][\w$]*'
    # Deliberately exclude function types, expressions and comments in type args.
    type_args = rf'{identifier}(?:\s*<\s*{identifier}(?:\s*,\s*{identifier})*\s*>)?(?:\s*\?)?'
    provider_types = rf'(?P<vm>{identifier})\s*,\s*(?P<state>{type_args})'
    legacy = rf'AutoDisposeNotifierProvider\s*<\s*{provider_types}\s*>\s*\.internal'
    modern = rf'NotifierProvider\.autoDispose\s*<\s*{provider_types}\s*>'
    # A whole-file match proves there is no business code in the recognized part.
    prefix = rf"\s*part\s+of\s+(?P<part>'[^'\n]+\.dart'|\"[^\"\n]+\.dart\")\s*;\s*final\s+(?P<provider>{identifier})\s*=\s*"
    factory = rf'\s*\(\s*(?P<factory>{identifier})\.new\s*,\s*name\s*:\s*(?P<name>r?\'[A-Za-z_$][\w$]*\')\s*,\s*'
    tail = rf'\s*\)\s*;\s*typedef\s+(?P<alias>_\${identifier})\s*=\s*{{notifier}}\s*<\s*(?P<alias_state>{type_args})\s*>\s*;\s*'
    internal = rf'NotifierProvider\s*<\s*{provider_types}\s*>\s*\.internal'
    variants = [
        (internal, {'retry': 'null', 'dependencies': 'null',
                    '$allTransitiveDependencies': 'null', 'from': 'null',
                    'argument': 'null', 'isAutoDispose': 'true'}, 'Notifier'),
        (legacy, {'debugGetCreateSourceHash': 'null', 'dependencies': 'null',
                  'allTransitiveDependencies': 'null'}, 'AutoDisposeNotifier'),
        (modern, {'dependencies': 'null'}, 'Notifier'),
    ]
    # Named parameter order has no meaning. The public builder defaults
    # dependencies to null; the internal constructor requires every parameter.
    metadata = rf'(?P<metadata>(?:{identifier}\s*:\s*(?:null|true)\s*,\s*)*)'
    for constructor, expected, notifier in variants:
        match = re.fullmatch(prefix + constructor + factory + metadata + tail.format(notifier=notifier), text)
        if match:
            fields = match.groupdict()
            entries = re.findall(rf'({identifier})\s*:\s*(null|true)', fields.pop('metadata'))
            params = dict(entries)
            if len(params) != len(entries):
                return None
            if constructor == modern:
                if params not in ({}, expected):
                    return None
            elif params != expected:
                return None
            fields['state'] = re.sub(r'\s+', '', fields['state'])
            fields['alias_state'] = re.sub(r'\s+', '', fields['alias_state'])
            if fields['state'] != fields['alias_state'] or fields['factory'] != fields['vm']:
                return None
            return json.dumps(fields, sort_keys=True)
    return None


def normalize_flutter_generated_annotations(project_dir: Path) -> List[Path]:
    """Normalize existing generated annotations without choosing any dependencies."""
    project_dir = Path(project_dir)
    changed = []
    # Riverpod's generated provider uses its internal constructor by design;
    # reproduce the generator's scoped diagnostic annotation, not a global lint disable.
    for path in sorted((project_dir / "lib").rglob("*.g.dart")):
        text = path.read_text(encoding="utf-8")
        if not re.search(r"^part of ['\"]", text, re.MULTILINE) or "@ProviderFor(" not in text:
            continue
        lines = text.splitlines(keepends=True)
        fixed = []
        for line in lines:
            if ("NotifierProvider" in line and ".internal(" in line
                    and (not fixed or "ignore: invalid_use_of_internal_member" not in fixed[-1])):
                fixed.append("// ignore: invalid_use_of_internal_member\n")
            fixed.append(line)
        updated = "".join(fixed)
        if updated != text:
            path.write_text(updated, encoding="utf-8")
            changed.append(path)
    return changed


def flutter_codegen_prerequisites(project_dir: Path) -> dict:
    """Discover missing generated parts from annotations in their owning library.

    Imports alone never select generators. Follow real non-generated part files
    so typed routes declared in parts inherit the library's annotation imports.
    Comments and string contents cannot masquerade as annotations/directives.
    """
    root = Path(project_dir).resolve()
    from .compose_utils import _compose_vm_mask
    token = re.compile(r"//[^\n]*|/\*[\s\S]*?\*/|r?(?:'''[\s\S]*?'''|\"\"\"[\s\S]*?\"\"\"|'(?:\\.|[^'\\])*'|\"(?:\\.|[^\"\\])*\")")
    def source(path):
        text = path.read_text(encoding="utf-8")
        return token.sub(lambda m: ' ' * len(m[0]) if m[0].startswith(('//', '/*')) else m[0], text)
    def directives(text, pattern):
        masked = _compose_vm_mask(text)
        return [m[1] for m in re.finditer(pattern, text) if masked[m.start():m.start() + 4].strip()]
    def local(owner, uri):
        if ':' in uri or '\\' in uri:
            return None
        path = (owner.parent / uri).resolve()
        return path if path.is_relative_to(root / 'lib') and not path.is_symlink() else None
    policies = [('riverpod_annotation', r'@(?:\w+\.)?(?:riverpod\b|Riverpod\s*\()', 'riverpod_generator'),
                ('go_router', r'@(?:\w+\.)?Typed(?:Go|Shell|StatefulShell)Route\s*<', 'go_router_builder'),
                ('json_annotation', r'@(?:\w+\.)?JsonSerializable\s*\(', 'json_serializable')]
    evidence = []
    for owner in sorted((root / 'lib').rglob('*.dart')):
        if owner.is_symlink() or owner.name.endswith('.g.dart'):
            continue
        text = source(owner)
        if re.search(r'\bpart\s+of\b', _compose_vm_mask(text)):
            continue
        parts = directives(text, r"\bpart\s+['\"]([^'\"]+)['\"]\s*;")
        missing = [p for uri in parts if uri.endswith('.g.dart')
                   and (p := local(owner, uri)) is not None and not p.exists()]
        if not missing:
            continue
        library = [text]
        pending = [local(owner, uri) for uri in parts if not uri.endswith('.g.dart')]
        visited = {owner}
        while pending:
            path = pending.pop()
            if path is None or path in visited or not path.is_file():
                continue
            visited.add(path)
            part_text = source(path)
            library.append(part_text)
            pending.extend(local(path, uri) for uri in directives(part_text, r"\bpart\s+['\"]([^'\"]+)['\"]\s*;"))
        imports = set(directives(text, r"\bimport\s+['\"]package:([^/]+)/"))
        annotations = '\n'.join(_compose_vm_mask(item) for item in library)
        generators = [generator for package, annotation, generator in policies
                      if package in imports and re.search(annotation, annotations)]
        if generators:
            evidence.append({'library': owner.relative_to(root).as_posix(),
                             'missingParts': sorted(p.relative_to(root).as_posix() for p in missing),
                             'generatorPackages': generators,
                             'annotationPackages': sorted(package for package, _, generator in policies if generator in generators)})
    generators = {name for item in evidence for name in item['generatorPackages']}
    return {'libraries': evidence, 'missingParts': sorted({p for item in evidence for p in item['missingParts']}),
            'generatorPackages': sorted(generators | {'build_runner'}) if generators else [],
            'annotationPackages': sorted({p for item in evidence for p in item['annotationPackages']})}


def repair_flutter_codegen(project_dir: Path, *, flutter="flutter", timeout_seconds=180,
                           time_budget_seconds: float = 600, runner=None) -> dict:
    """Run real annotation builders in isolation before source-repair agents.

    A single bounded transaction commits only additive dependency declarations,
    the solver lockfile and newly required .g.dart parts. Existing application,
    generated and business sources are immutable. Unrelated source diagnostics
    may remain; only the caller's exact-target compiler establishes build success.
    """
    import os
    import tempfile
    import time
    import yaml
    root = Path(project_dir).resolve()
    evidence = flutter_codegen_prerequisites(root)
    report: dict = dict(evidence, status='skipped', committed=False, commands=[])
    if not evidence['missingParts']:
        return report
    scratch = Path(os.environ.get('TMPDIR') or tempfile.gettempdir()) / 'ai-gen-code' / 'scratch'
    scratch.mkdir(parents=True, exist_ok=True)
    artifacts = Path(tempfile.mkdtemp(prefix='flutter-codegen-', dir=scratch))
    candidate = artifacts / 'candidate'
    report.update(status='failed', artifactsDir=str(artifacts))
    started = time.monotonic()
    def execute(args):
        remaining = min(timeout_seconds, time_budget_seconds - (time.monotonic() - started))
        if remaining <= 0:
            raise subprocess.TimeoutExpired(args, timeout_seconds)
        if runner:
            result = runner(args, candidate, remaining)
        else:
            from .build_repair_utils import build_subprocess_env

            completed = subprocess.run(args, cwd=candidate, env=build_subprocess_env("flutter"),
                                       capture_output=True, text=True, timeout=remaining)
            result = {'returnCode': completed.returncode, 'output': completed.stdout + '\n' + completed.stderr}
        index = len(report['commands'])
        log_path = artifacts / f'command-{index}.log'
        log_path.write_text(result.get('output', ''), encoding='utf-8')
        report['commands'].append(dict(result, command=args, logPath=str(log_path)))
        return result
    def snapshot(folder):
        return {p.relative_to(folder).as_posix(): p.read_bytes() for p in folder.rglob('*')
                if p.is_file() and not p.is_symlink() and not any(x in p.relative_to(folder).parts
                for x in ('.dart_tool', 'build', '.git', '.gradle'))}
    try:
        shutil.copytree(root, candidate, ignore=shutil.ignore_patterns(
            '.git', '.dart_tool', 'build', '.gradle', '.env', '*.jks', '*.keystore'), symlinks=True)
        for path in candidate.rglob('*'):
            if path.is_symlink():
                path.unlink()
        before = snapshot(candidate)
        original = yaml.safe_load(before['pubspec.yaml'])
        declared = set(original.get('dependencies') or {}) | set(original.get('dev_dependencies') or {}) | set(original.get('dependency_overrides') or {})
        runtime = sorted(set(evidence['annotationPackages']) - declared)
        development = sorted(set(evidence['generatorPackages']) - declared)
        for args in ([flutter, 'pub', 'add', *runtime] if runtime else [],
                     [flutter, 'pub', 'add', '--dev', *development] if development else [],
                     [flutter, 'pub', 'get']):
            if args and execute(args)['returnCode'] != 0:
                report['failureReason'] = 'dependency_resolution_failed'
                return report
        updated_text = (candidate / 'pubspec.yaml').read_text()
        updated = yaml.safe_load(updated_text)
        import difflib
        old_lines = before['pubspec.yaml'].decode('utf-8').splitlines(keepends=True)
        new_lines = updated_text.splitlines(keepends=True)
        if any(tag in ('delete', 'replace') for tag, *_ in difflib.SequenceMatcher(
                a=old_lines, b=new_lines, autojunk=False).get_opcodes()):
            raise ValueError('existing_pubspec_bytes_changed')
        # Pub must not upgrade/rewrite any previously declared constraint/config.
        for key, value in original.items():
            if key in ('dependencies', 'dev_dependencies'):
                if any((updated.get(key) or {}).get(name) != constraint for name, constraint in (value or {}).items()):
                    raise ValueError('existing_dependency_constraint_changed')
            elif updated.get(key) != value:
                raise ValueError('existing_pubspec_configuration_changed')
        for key in set(updated) - set(original):
            if key not in ('dependencies', 'dev_dependencies'):
                raise ValueError('unexpected_pubspec_configuration')
        allowed_dependencies = set(runtime + development)
        if any(name not in allowed_dependencies for section in ('dependencies', 'dev_dependencies')
               for name in set(updated.get(section) or {}) - set(original.get(section) or {})):
            raise ValueError('unexpected_dependency_added')
        args = [flutter, 'pub', 'run', 'build_runner', 'build', '--delete-conflicting-outputs']
        args.extend('--build-filter=' + path for path in evidence['missingParts'])
        if execute(args)['returnCode'] != 0:
            report['failureReason'] = 'generator_failed'
            return report
        if any(not (candidate / path).is_file() for path in evidence['missingParts']):
            report['failureReason'] = 'required_generated_parts_missing'
            return report
        analysis = execute([flutter, 'analyze', '--no-pub'])
        report['analysisPassed'] = analysis['returnCode'] == 0
        diagnostics = analysis.get('output', '')
        if not report['analysisPassed'] and not re.search(r'(?:^|\n)\s*(?:error|warning|info)\s+[-•]|\.dart:\d+:\d+: Error:', diagnostics):
            report['failureReason'] = 'analyzer_unavailable'
            return report
        if 'uri_has_not_been_generated' in diagnostics:
            report['failureReason'] = 'required_generated_parts_unresolved'
            return report
        # Flutter owns this local machine cache and rewrites it while analyzing.
        # Restore candidate-only bytes; never relax guards on application sources.
        local_properties = 'android/local.properties'
        if local_properties in before:
            (candidate / local_properties).write_bytes(before[local_properties])
        else:
            (candidate / local_properties).unlink(missing_ok=True)
        after = snapshot(candidate)
        allowed = {'pubspec.yaml', 'pubspec.lock', *evidence['missingParts']}
        changed = {p for p in before.keys() | after.keys() if before.get(p) != after.get(p)}
        if changed - allowed or any(p not in after for p in changed):
            raise ValueError('generator_changed_existing_source_or_configuration')
        # Reject a raced target before making any writes; never commit stale input.
        for path, data in before.items():
            if not (root / path).is_file() or (root / path).read_bytes() != data:
                raise ValueError('target_changed_during_codegen')
        if any((root / p).exists() for p in changed - before.keys()):
            raise ValueError('target_changed_during_codegen')
        written = []
        try:
            for path in sorted(changed):
                target = root / path
                target.parent.mkdir(parents=True, exist_ok=True)
                written.append(path)
                target.write_bytes(after[path])
        except BaseException:
            for path in reversed(written):
                if path in before:
                    # Restore retained bytes without the failing write seam.
                    # Cancellation also rolls back partially committed files.
                    with (root / path).open('wb') as handle:
                        handle.write(before[path])
                else:
                    (root / path).unlink(missing_ok=True)
            raise
        report.update(status='generated', committed=True, generatedFiles=evidence['missingParts'],
                      changedFiles=sorted(changed), addedPackages=runtime + development)
        return report
    except (OSError, ValueError, subprocess.TimeoutExpired) as exc:
        report['failureReason'] = str(exc) if isinstance(exc, ValueError) else type(exc).__name__
        return report
    finally:
        (artifacts / 'report.json').write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding='utf-8')


def missing_flutter_dependency_packages(project_dir: Path, output: str) -> List[str]:
    """Only install undeclared package URIs confirmed by actual source imports."""
    root = Path(project_dir)
    manifest = (root / "pubspec.yaml").read_text(encoding="utf-8")
    own = re.search(r"^name:\s*['\"]?([\w]+)", manifest, re.MULTILINE)
    declared = set(re.findall(r"^\s{2,}([a-z][a-z0-9_]*):", manifest, re.MULTILINE))
    declared.update({"flutter", "flutter_test", "flutter_web_plugins"})
    if own:
        declared.add(own.group(1))
    imports = set()
    for folder in ("lib", "test", "integration_test"):
        for path in (root / folder).rglob("*.dart"):
            if not path.is_symlink():
                imports.update(re.findall(r"\b(?:import|export)\s+['\"]package:([a-z][a-z0-9_]*)/", path.read_text(encoding="utf-8")))
    missing = set()
    for line in (output or "").splitlines():
        if any(marker in line for marker in ("Target of URI doesn't exist:",
                                              "Error: Not found:", "Couldn't resolve the package")):
            missing.update(re.findall(r"['\"]package:([a-z][a-z0-9_]*)/", line))
    return sorted((missing & imports) - declared)


def repair_flutter_dependencies(project_dir: Path, output: str, *, flutter="flutter",
                                max_rounds: Optional[int] = 3, timeout_seconds=180, runner=None,
                                time_budget_seconds: Optional[float] = -1):
    """Pub-solver driven loop; None limits allow unlimited dependency passes.

    max_rounds=None has no pass cap; time_budget_seconds=None has no total
    timeout. Each subprocess still uses timeout_seconds. The default -1 retains
    the legacy total budget equal to timeout_seconds for existing callers.

    Never edit source, upgrade declared dependencies, or guess packages from class names.
    Commit after analysis passes or confirms missing-package errors are gone, even
    if unrelated source errors remain. Solver/infrastructure failure leaves the
    target unchanged. Overall build success is always checked by the shared loop.
    """
    import os
    import tempfile
    import time
    root = Path(project_dir).resolve()
    scratch = Path(os.environ.get("TMPDIR") or tempfile.gettempdir())
    artifacts = Path(tempfile.mkdtemp(prefix="flutter-dependencies-", dir=scratch))
    candidate = artifacts / "candidate"
    shutil.copytree(root, candidate, ignore=shutil.ignore_patterns(
        ".git", ".dart_tool", "build", ".gradle", ".env", "*.jks", "*.keystore"),
        symlinks=True)
    # Do not resolve symlinked inputs outside the project in the candidate.
    for path in candidate.rglob("*"):
        if path.is_symlink():
            path.unlink()
    started = time.monotonic()
    budget = timeout_seconds if time_budget_seconds == -1 else time_budget_seconds
    report = {"status": "failed", "rounds": [], "addedPackages": [], "artifactsDir": str(artifacts)}
    def execute(args):
        remaining = timeout_seconds if budget is None else min(timeout_seconds, budget - (time.monotonic() - started))
        if remaining <= 0:
            raise subprocess.TimeoutExpired(args, timeout_seconds)
        if runner:
            return runner(args, candidate, remaining)
        from .build_repair_utils import build_subprocess_env

        result = subprocess.run(args, cwd=candidate, env=build_subprocess_env("flutter"),
                                capture_output=True, text=True, timeout=remaining)
        return {"returnCode": result.returncode, "output": result.stdout + "\n" + result.stderr}
    try:
        import itertools
        rounds = itertools.count() if max_rounds is None else range(max(0, int(max_rounds)))
        seen = set()
        for index in rounds:
            packages = missing_flutter_dependency_packages(candidate, output)
            if not packages:
                report["failureReason"] = "no_missing_undeclared_packages"
                break
            state = (tuple(packages), output)
            if state in seen:
                report["failureReason"] = "dependency_stagnation"
                break
            seen.add(state)
            record = {"round": index, "packages": packages, "commands": []}
            report["rounds"].append(record)
            failed = False
            for package in packages:
                args = [flutter, "pub", "add", package]
                result = execute(args)
                record["commands"].append(dict(result, command=args))
                if result["returnCode"] != 0:
                    report["failureReason"] = "dependency_resolution_failed"
                    failed = True
                    break
                report["addedPackages"].append(package)
            if failed:
                break
            result = execute([flutter, "analyze"])
            record["analysis"] = result
            output = result.get("output", "")
            report["analysisPassed"] = result["returnCode"] == 0
            source_diagnostics = bool(re.search(r"(?:^|\n)\s*error\s+[-•]|\.dart:\d+:\d+: Error:", output))
            still_missing = any(marker in output for marker in (
                "Target of URI doesn't exist:", "Error: Not found:", "Couldn't resolve the package"))
            dependencies_resolved = source_diagnostics and not still_missing
            if result["returnCode"] == 0 or dependencies_resolved:
                for name in ("pubspec.yaml", "pubspec.lock"):
                    if (candidate / name).exists():
                        shutil.copy2(candidate / name, root / name)
                report["status"] = "passed" if result["returnCode"] == 0 else "dependencies_resolved"
                break
            report["failureReason"] = "analysis_failed_or_round_limit"
    except (OSError, subprocess.TimeoutExpired) as exc:
        report["failureReason"] = type(exc).__name__
    report["committed"] = report["status"] in {"passed", "dependencies_resolved"}
    (artifacts / "report.json").write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")
    return report


def create_flutter_project_skeleton(app_config: AppConfig):
    """创建flutter工程骨架"""
    app_root = app_config.project_dir
    if not app_root.exists():
        app_root.mkdir(parents=True, exist_ok=True)

    (app_root / "lib").mkdir(parents=True, exist_ok=True)

    # template dir
    template = Path(__file__).resolve().parent / "template"
    flutter_template = template / app_config.platform

    android_path = app_root / "android"

    ignore = shutil.ignore_patterns("gradle-daemon-jvm.properties") if os.environ.get("JAVA_HOME") else None
    shutil.copytree(flutter_template / "android", android_path, dirs_exist_ok=True, ignore=ignore)
    if ignore:
        relative = "gradle/gradle-daemon-jvm.properties"
        daemon_config = android_path / relative
        if daemon_config.is_file() and daemon_config.read_bytes() == (flutter_template / "android" / relative).read_bytes():
            daemon_config.unlink()

    # root .gitignore
    shutil.copy(flutter_template / "root_gitignore", app_root / ".gitignore")

    # android .gitignore
    shutil.copy(flutter_template / "android_gitignore", android_path / ".gitignore")

    # proguard-rules.pro
    shutil.copy(template / "proguard-rules.pro", android_path / "app" / "proguard-rules.pro")

    # module build.gradle.kts
    module_build_gradle_content = (flutter_template / "build.gradle.kts").read_text(encoding="utf-8").replace(
        "{PACKAGE_NAME}", app_config.packagename).replace("{NAMESPACE}", app_config.namespace)
    (android_path / "app" / "build.gradle.kts").write_text(module_build_gradle_content, encoding="utf-8")

    # MainActivity
    main_activity_content = (flutter_template / "MainActivity.kt").read_text(encoding="utf-8")
    main_activity_content = main_activity_content.replace("{PACKAGE_NAME}", app_config.namespace)
    main_activity_path = android_path / f"app/src/main/kotlin/{package_to_path(app_config.namespace)}/MainActivity.kt"
    main_activity_path.parent.mkdir(parents=True, exist_ok=True)
    main_activity_path.write_text(main_activity_content, encoding="utf-8")

    # AndroidManifest.xml
    manifest_content = (flutter_template / "AndroidManifest.xml").read_text(encoding="utf-8")
    manifest_content = manifest_content.replace("{PACKAGE_NAME}", app_config.namespace).replace("{APP_NAME}",
                                                                                                  app_config.appname)
    manifest_path = android_path / f"app/src/main/AndroidManifest.xml"
    manifest_path.parent.mkdir(parents=True, exist_ok=True)
    manifest_path.write_text(manifest_content, encoding="utf-8")

    # pubspec.yaml
    pubspec_content = (flutter_template / "pubspec.yaml").read_text(encoding="utf-8").replace("{APP_NAME}",
                                                                                              app_config.appname)
    if not (app_root / "pubspec.yaml").exists():
        (app_root / "pubspec.yaml").write_text(pubspec_content, encoding="utf-8")


def normalize_flutter_source_path(path: str) -> str:
    """Canonical project-relative path shared by validation and source writing."""
    import posixpath
    path = str(path).strip().replace("\\", "/")
    if path.startswith("/") or re.match(r"^[A-Za-z]:", path) or ".." in path.split("/"):
        raise ValueError(f"Invalid Flutter source path: {path}")
    path = posixpath.normpath(path)
    return path if path.startswith("lib/") else "lib/" + path


def write_flutter_files(app_config: AppConfig, files: list):
    for f in files:
        if type(f) == dict:
            code_path = normalize_flutter_source_path(f["path"])
            path = app_config.project_dir / code_path
            path.parent.mkdir(parents=True, exist_ok=True)
            code = clean_markdown(f["content"])
            path.write_text(code, encoding="utf-8")
        elif type(f) == list:
            write_flutter_files(app_config, f)


def normalize_flutter_splash_layout(code: str, *, is_splash=False, issues=None) -> str:
    """Center a proven logo-only Scaffold body without resizing the image.

    Full-viewport background stays outside Center. SafeArea, Scaffold bars,
    caller constraints and multiple/dynamic children remain audit-only.
    """
    if not is_splash:
        return code
    issues = issues if issues is not None else []
    # Reuse the repository balanced scanner; Dart interpolation/raw strings are
    # deliberately audit-only because Kotlin lexical masking cannot prove them.
    from .compose_utils import _compose_vm_mask, _compose_vm_close
    masked = _compose_vm_mask(code)
    try:
        if re.search(r"(?:\$|\br[\"'])", code) or re.search(r'\b(?:SafeArea|class\s+(?:Scaffold|Container|Center|SizedBox|Image))\b', masked):
            raise ValueError('dynamic strings or caller safe area')
        scaffolds = list(re.finditer(r'\bScaffold\s*\(', masked))
        if len(scaffolds) != 1:
            raise ValueError('scaffold ownership')
        scaffold = scaffolds[0]
        end = _compose_vm_close(masked, scaffold.end() - 1)
        def args(left, right):
            result, last, i = {}, left + 1, left + 1
            while i <= right:
                if i == right or masked[i] == ',':
                    match = re.match(r'\s*(\w+)\s*:\s*', masked[last:i])
                    if match:
                        if match[1] in result:
                            raise ValueError('duplicate argument')
                        result[match[1]] = (last + match.end(), i)
                    elif masked[last:i].strip():
                        raise ValueError('positional/unknown argument')
                    last = i + 1
                elif masked[i] in '([{':
                    i = _compose_vm_close(masked, i)
                i += 1
            return result
        arguments = args(scaffold.end() - 1, end)
        if set(arguments) - {'key', 'body', 'backgroundColor', 'resizeToAvoidBottomInset'} or 'body' not in arguments:
            raise ValueError('scaffold controls/insets')
        left, right = arguments['body']
        expression = masked[left:right].strip()
        original = code[left:right].strip()
        if expression.startswith('SizedBox.expand(child: Center(child: Container('):
            return code
        container = re.match(r'\s*Container\s*\(', masked[left:right])
        if not container:
            raise ValueError('body must own plain logo container')
        opening = left + container.end() - 1
        closing = _compose_vm_close(masked, opening)
        if masked[closing + 1:right].strip():
            raise ValueError('conditional body')
        fields = args(opening, closing)
        if set(fields) - {'key', 'color', 'child'} or 'child' not in fields:
            raise ValueError('container bounds/insets')
        a, b = fields['child']
        image = re.match(r'\s*(?:const\s+)?Image\.(?:asset|network|memory)\s*\(', masked[a:b])
        if not image:
            raise ValueError('logo child unresolved')
        image_end = _compose_vm_close(masked, a + image.end() - 1)
        if masked[image_end + 1:b].strip() or re.search(r'\bfit\s*:\s*BoxFit\.(?!contain\b|scaleDown\b)\w+', masked[a:b]):
            raise ValueError('conditional logo or distorted fit')
        # Expand the outer decoration; Center fills it, intrinsic image unchanged.
        replacement = 'SizedBox.expand(child: ' + code[left:a].strip() + ' Center(child: ' + code[a:b].strip() + ')' + code[b:right].rstrip() + ')'
        return code[:left] + replacement + code[right:]
    except (ValueError, IndexError, KeyError):
        issues.append({'platform': 'flutter', 'reason': 'splash body/logo ownership, controls or dynamic insets unresolved'})
        return code


def normalize_flutter_single_line_input_layout(code: str, *, issues=None) -> str:
    """Loosen proven ordinary-input allocations, never whole form containers.

    Balanced lexical parsing excludes comments/strings and requires exact child
    ownership. Caller heights, unknown wrappers, multiline and dynamic axes are
    preserved and reported. Flexible retains flex/key and Row width allocation.
    """
    issues = issues if issues is not None else []
    masked = list(code)
    i = 0
    while i < len(code):
        start = i
        if code.startswith('//', i):
            i = code.find('\n', i)
            i = len(code) if i < 0 else i
        elif code.startswith('/*', i):
            depth, i = 1, i + 2
            while i < len(code) and depth:
                if code.startswith('/*', i):
                    depth, i = depth + 1, i + 2
                elif code.startswith('*/', i):
                    depth, i = depth - 1, i + 2
                else:
                    i += 1
            if depth:
                issues.append({'platform': 'flutter', 'reason': 'malformed comment'})
                return code
        elif code[i] in "\"'":
            quote = code[i] * (3 if code.startswith(code[i] * 3, i) else 1)
            i += len(quote)
            while i < len(code) and not code.startswith(quote, i):
                i += 2 if code[i] == '\\' else 1
            if i >= len(code):
                issues.append({'platform': 'flutter', 'reason': 'malformed string'})
                return code
            i += len(quote)
        else:
            i += 1
            continue
        masked[start:i] = [' ' if c != '\n' else '\n' for c in code[start:i]]
    masked = ''.join(masked)
    if re.search(r'\b(?:class|typedef|mixin|enum)\s+(?:TextField|TextFormField|Expanded|Flexible|Column|Row|Flex|Padding|SizedBox|Container)\b', masked):
        issues.append({'platform': 'flutter', 'reason': 'native widget name shadowed; ownership unresolved'})
        return code
    pairs, stack = {}, []
    for i, c in enumerate(masked):
        if c in '([{':
            stack.append((i, c))
        elif c in ')]}':
            if not stack or {'(': ')', '[': ']', '{': '}'}[stack[-1][1]] != c:
                issues.append({'platform': 'flutter', 'reason': 'malformed delimiters'})
                return code
            pairs[stack.pop()[0]] = i
    if stack:
        issues.append({'platform': 'flutter', 'reason': 'malformed delimiters'})
        return code

    def arguments(left, right):
        result, last, i = {}, left + 1, left + 1
        while i <= right:
            if i == right or masked[i] == ',':
                match = re.match(r'\s*(\w+)\s*:\s*', masked[last:i])
                if match:
                    key = match[1]
                    if key in result:
                        return {'__invalid__': (left, right, left, right)}
                    result[key] = (last + match.end(), i, last, i + (i < right))
                elif masked[last:i].strip():
                    return {'__invalid__': (left, right, left, right)}
                last = i + 1
            elif masked[i] in '([{':
                i = pairs[i]
            i += 1
        return result

    nodes = []
    for match in re.finditer(r'(?<![\w.])(?:const\s+)?(\w+)\s*\(', masked):
        left = match.end() - 1
        nodes.append({'name': match[1], 'start': match.start(), 'nameStart': match.start(1),
                      'end': pairs[left] + 1, 'args': arguments(left, pairs[left])})
    def value(node, key, default=''):
        span = node['args'].get(key)
        return masked[span[0]:span[1]].strip() if span else default
    def exact_child(node):
        span = node['args'].get('child')
        if not span:
            return None
        for child in nodes:
            if span[0] <= child['start'] and child['end'] <= span[1] and not masked[span[0]:child['start']].strip() and not masked[child['end']:span[1]].strip():
                return child
        return None
    def ordinary(node):
        if '__invalid__' in node['args']:
            return False
        if node['name'] in {'TextField', 'TextFormField'}:
            return value(node, 'maxLines', '1') == '1' and value(node, 'minLines', '1') == '1' and value(node, 'expands', 'false') == 'false'
        transparent = node['name'] == 'Padding' and set(node['args']) <= {'key', 'padding', 'child'}
        if node['name'] == 'SizedBox':
            transparent = set(node['args']) <= {'key', 'width', 'height', 'child'} and value(node, 'height') in {'', 'double.infinity'}
        if transparent:
            child = exact_child(node)
            return child is not None and ordinary(child)
        return False
    def axis(node):
        for parent in nodes:
            if parent['name'] not in {'Column', 'Row', 'Flex'}:
                continue
            children = parent['args'].get('children')
            if not children or not (children[0] <= node['start'] < node['end'] <= children[1]):
                continue
            # Only direct literal-list children; not another container/callback.
            prefix = masked[children[0]:node['start']].strip()
            if not prefix.startswith('['):
                continue
            cursor = children[0] + masked[children[0]:node['start']].find('[') + 1
            last = cursor
            while cursor < node['start']:
                if masked[cursor] in '([{':
                    cursor = pairs[cursor] + 1
                else:
                    if masked[cursor] == ',':
                        last = cursor + 1
                    cursor += 1
            if cursor != node['start'] or masked[last:node['start']].strip():
                continue
            return parent['name'] if parent['name'] != 'Flex' else ('Column' if value(parent, 'direction') == 'Axis.vertical' else 'Row' if value(parent, 'direction') == 'Axis.horizontal' else '')
        return ''
    edits = []
    for node in nodes:
        direct_input = ordinary(exact_child(node) or {'name': '', 'args': {}})
        contains_input = any(n['name'] in {'TextField', 'TextFormField'} and node['start'] < n['start'] < node['end'] for n in nodes)
        if node['name'] in {'TextField', 'TextFormField'} and value(node, 'expands') not in {'', 'false'}:
            issues.append({'platform': 'flutter', 'offset': node['start'], 'reason': 'expanding editor; preserve explicit line intent'})
        if contains_input and (node['name'] in {'ConstrainedBox', 'SizedBox', 'Container'} and any(key in node['args'] for key in ('height', 'constraints'))):
            if not (node['name'] in {'SizedBox', 'Container'} and direct_input and value(node, 'height') == 'double.infinity' and not any(key in node['args'] for key in ('constraints', 'alignment'))):
                issues.append({'platform': 'flutter', 'offset': node['start'], 'reason': 'caller height/constraints; not rewritten'})
        if node['name'] == 'Flexible' and contains_input and value(node, 'fit') == 'FlexFit.tight' and not (direct_input and axis(node) == 'Column'):
            issues.append({'platform': 'flutter', 'offset': node['start'], 'reason': 'tight flex axis/ownership unresolved or horizontal'})
        if node['name'] == 'Flexible' and direct_input and axis(node) == 'Column' and value(node, 'fit') == 'FlexFit.tight':
            left, right, _, _ = node['args']['fit']
            edits.append((left, right, 'FlexFit.loose'))
        if node['name'] in {'SizedBox', 'Container'} and direct_input and value(node, 'height') == 'double.infinity':
            if node['name'] == 'Container' and any(key in node['args'] for key in ('constraints', 'alignment')):
                issues.append({'platform': 'flutter', 'offset': node['start'], 'reason': 'caller container constraints'})
            else:
                _, _, left, right = node['args']['height']
                edits.append((left, right, ''))
        if node['name'] == 'Expanded':
            if ordinary(exact_child(node) or {'name': '', 'args': {}}) and axis(node) == 'Column':
                edits.append((node['nameStart'], node['nameStart'] + len('Expanded'), 'Flexible'))
            elif any(n['name'] in {'TextField', 'TextFormField'} and node['start'] < n['start'] < node['end'] for n in nodes) and axis(node) != 'Row':
                issues.append({'platform': 'flutter', 'offset': node['start'], 'reason': 'unresolved flex/editor/container ownership'})
    for left, right, replacement in sorted(edits, reverse=True):
        code = code[:left] + replacement + code[right:]
    return code


def fix_flutter_error_codes(files: list, app_config: AppConfig) -> list:
    """修复flutter编译错误，包括缓存重放的原生输入高度。"""
    from .log_utils import log
    import logging
    for file in files:
        if file.get('path', '').endswith('.dart'):
            issues = []
            file['content'] = normalize_flutter_single_line_input_layout(file['content'], issues=issues)
            if issues:
                log(f"⚠️ unresolved Flutter input layout: {file.get('path')}: {issues}", logging.WARNING)
    return files


def create_flutter_extra_components(app_config: AppConfig):
    """创建flutter额外的非AI生成组件"""
    pass


def _flutter_rc_min_sdk(android_root, gradle):
    """Read the installed Flutter extension, not a guessed/default SDK level."""
    from .compose_utils import _compose_vm_mask
    if not re.search(r'\bminSdk\s*=\s*flutter\.minSdkVersion\b', _compose_vm_mask(gradle)):
        return None
    local = android_root / 'local.properties'
    configured = re.search(r'(?m)^flutter\.sdk=(.+)$', local.read_text(encoding='utf-8')) if local.exists() else None
    sdk = os.environ.get('FLUTTER_HOME') or (configured[1].strip() if configured else None)
    if not sdk:
        executable = shutil.which('flutter')
        sdk = str(Path(executable).resolve().parents[1]) if executable else None
    if not sdk:
        raise ValueError('Cannot resolve flutter.minSdkVersion: Flutter SDK unavailable')
    extension = Path(sdk) / 'packages/flutter_tools/gradle/src/main/kotlin/FlutterExtension.kt'
    if not extension.is_file():
        raise ValueError('Cannot resolve flutter.minSdkVersion from FlutterExtension.kt')
    return re.search(r'\bval\s+minSdkVersion\s*:\s*Int\s*=\s*(\d+)', _compose_vm_mask(extension.read_text(encoding='utf-8')))


def _flutter_rc_activity_source(android_root, package_name):
    """Resolve the declared launcher, never an arbitrary similarly named file."""
    import xml.etree.ElementTree as ET
    from .compose_utils import _compose_vm_mask
    main = android_root / 'app/src/main'
    manifest = main / 'AndroidManifest.xml'
    name_key = '{http://schemas.android.com/apk/res/android}name'
    launchers = []
    if manifest.exists():
        tree = ET.parse(manifest).getroot()
        for node in tree.findall('./application/activity') + tree.findall('./application/activity-alias'):
            for intent in node.findall('intent-filter'):
                if (any(x.get(name_key) == 'android.intent.action.MAIN' for x in intent.findall('action'))
                        and any(x.get(name_key) == 'android.intent.category.LAUNCHER' for x in intent.findall('category'))):
                    name = node.get('{http://schemas.android.com/apk/res/android}targetActivity') if node.tag == 'activity-alias' else node.get(name_key)
                    base = tree.get('package') or package_name
                    launchers.append(base + name if name and name.startswith('.') else base + '.' + name if name and '.' not in name else name)
    if launchers and len(set(launchers)) != 1:
        raise ValueError('Flutter RC requires one unambiguous manifest launcher Activity')
    target = launchers[0] if launchers else None
    candidates = []
    for source in sorted(main.rglob('*')):
        if source.suffix not in {'.kt', '.java'}:
            continue
        text = source.read_text(encoding='utf-8')
        masked = _compose_vm_mask(text)
        package = re.search(r'(?m)^\s*package\s+([\w.]+)', masked)
        for cls in re.finditer(r'\bclass\s+(\w+)\b', masked):
            fqcn = package[1] + '.' + cls[1] if package else None
            if (target and fqcn == target) or (not target and cls[1] == 'MainActivity'):
                candidates.append((source, cls[1]))
    if len(candidates) != 1:
        raise ValueError(f'Flutter RC cannot resolve one launcher source: {target or "MainActivity"}')
    source, name = candidates[0]
    if source.suffix != '.kt':
        raise ValueError(f'Flutter RC Java host is unsupported: {source}')
    return source, name


def _flutter_rc_register_activity(original, class_name, plugin_package, *, plugin_classes=('ReadPlugin', 'GetPlugin'), marker_name='FLUTTER RISK CONTROL'):
    """Offset-preserving Kotlin scan; edit only a proven host/member body."""
    from .compose_utils import _compose_vm_mask, _compose_vm_close
    start_marker = '    // BEGIN GENERATED ' + marker_name + '\n'
    end_marker = '    // END GENERATED ' + marker_name + '\n'
    if original.count(start_marker) != original.count(end_marker) or original.count(start_marker) > 1:
        raise ValueError('Invalid generated Flutter registration markers')
    if start_marker in original:
        begin = original.index(start_marker)
        end = original.index(end_marker, begin) + len(end_marker)
        original = original[:begin] + original[end:]
        if begin and original[begin - 1] == '\n':
            original = original[:begin - 1] + original[begin:]
    masked = _compose_vm_mask(original)
    package_line = re.search(r'(?m)^[ \t]*package[ \t]+[\w.]+[ \t]*;?[^\n]*\n', masked)
    if not package_line:
        raise ValueError('Kotlin Flutter Activity must declare its package')
    imports = {}
    for item in re.finditer(r'(?m)^\s*import\s+([\w.]+)(?:\s+as\s+(\w+))?', masked):
        imports[item[2] or item[1].rsplit('.', 1)[-1]] = item[1]
    declaration = re.search(r'\bclass\s+' + re.escape(class_name) + r'\b\s*(?:\(\s*\))?\s*:\s*([\w.]+)\s*\(\s*\)', masked)
    if not declaration:
        raise ValueError(f'Unsupported Flutter Activity declaration: {class_name}')
    host = imports.get(declaration[1], declaration[1])
    if host not in {'io.flutter.embedding.android.FlutterActivity', 'io.flutter.embedding.android.FlutterFragmentActivity'}:
        raise ValueError(f'Unsupported Flutter Activity host: {host}')
    cursor = declaration.end()
    while cursor < len(masked) and masked[cursor].isspace():
        cursor += 1
    if cursor == len(masked):
        # Insert before trailing comments/newlines, without discarding those bytes.
        original = original[:declaration.end()] + ' {\n}\n' + original[declaration.end():]
        masked = _compose_vm_mask(original)
        cursor = declaration.end() + 1
    if masked[cursor] != '{':
        raise ValueError('Unsupported Flutter Activity supertype/body shape')
    body_end = _compose_vm_close(masked, cursor)
    members = []
    pos = cursor + 1
    while pos < body_end:
        method = re.match(r'override\s+fun\s+configureFlutterEngine\s*\(\s*(\w+)\s*:\s*([\w.]+)\s*\)\s*(?::\s*Unit\s*)?\{', masked[pos:])
        if method:
            if imports.get(method[2], method[2]) != 'io.flutter.embedding.engine.FlutterEngine':
                raise ValueError('Unsupported Flutter engine parameter type')
            opening = pos + method.end() - 1
            closing = _compose_vm_close(masked, opening)
            members.append((method[1], opening, closing))
            pos = closing + 1
        elif masked[pos] in '({[':
            pos = _compose_vm_close(masked, pos) + 1
        else:
            pos += 1
    # Do not create a second override for expression bodies/unsupported signatures.
    direct = masked[cursor + 1:body_end]
    if len(members) > 1 or (not members and re.search(r'\bfun\s+configureFlutterEngine\b', direct)):
        raise ValueError('Unsupported Flutter engine setup signature')
    registration = ''.join(f"        if (!ENGINE.plugins.has({plugin}::class.java)) {{\n            ENGINE.plugins.add({plugin}())\n        }}\n" for plugin in plugin_classes)
    if members:
        engine, opening, insertion = members[0]
        # Appending after an early return would silently omit registration.
        if re.search(r'\breturn\b', masked[opening + 1:insertion]):
            raise ValueError('Unsupported Flutter engine setup return; manual registration required')
        bridge = registration.replace('ENGINE', engine)
        if not re.search(r'\bsuper\s*\.\s*configureFlutterEngine\s*\(\s*' + re.escape(engine) + r'\s*\)', masked[opening + 1:insertion]):
            bridge = f'        super.configureFlutterEngine({engine})\n' + bridge
    else:
        insertion = cursor + 1
        bridge = """    override fun configureFlutterEngine(flutterEngine: io.flutter.embedding.engine.FlutterEngine) {
        super.configureFlutterEngine(flutterEngine)
""" + registration.replace('ENGINE', 'flutterEngine') + '    }\n'
    text = original[:insertion] + '\n' + start_marker + bridge + end_marker + original[insertion:]
    missing = ''.join('import ' + name + '\n' for name in tuple(plugin_package + '.' + plugin for plugin in plugin_classes)
                      if name not in imports.values())
    return text[:package_line.end()] + missing + text[package_line.end():]


def install_flutter_risk_control(project_dir, package_name, risk_control, bindings):
    """Install two Android Flutter plugins; retain the shared native collector."""
    if not risk_control:
        return {'status': 'disabled', 'generatedFiles': []}
    root = Path(project_dir).resolve()
    android_root = root / 'android'
    activity, class_name = _flutter_rc_activity_source(android_root, package_name)
    package = package_name + '.integration.rc'
    text = _flutter_rc_register_activity(activity.read_text(encoding='utf-8'), class_name, package)
    # Resolve every host-owned prerequisite before the native installer writes AARs.
    gradle_path = android_root / 'app/build.gradle.kts'
    gradle = gradle_path.read_text(encoding='utf-8')
    from .android_utils import install_risk_control_android
    installed = install_risk_control_android(android_root, package_name, risk_control, app_language='kotlin', _flutter_engine_startup=True)
    holder = installed['holder']
    channel = package_name
    plugin_dir = android_root / 'app/src/main/kotlin' / package.replace('.', '/')
    session = f'''package {package}

// Process-global lease: no second engine/caller may mutate a successful result
// before its owner reads it. A failed/cancelled run never authorizes B.
internal object FlutterRiskControlSession {{
    private var owner: String? = null
    private var collecting = false
    private var ready = false
    @Synchronized fun begin(token: String): Boolean {{
        if (owner != null) return false
        owner = token
        collecting = true
        ready = false
        return true
    }}
    @Synchronized fun complete(token: String, success: Boolean): Boolean {{
        if (owner != token) return false
        collecting = false
        ready = success && !aborted
        if (!ready) owner = null
        aborted = false
        return ready
    }}
    private var aborted = false
    @Synchronized fun discard(token: String) {{
        if (owner != token) return
        ready = false
        if (collecting) aborted = true else owner = null
    }}
    @Synchronized fun <T> read(token: String, reader: () -> T): T {{
        check(owner == token && ready && !collecting) {{ "No successful collection for this token" }}
        try {{ return reader() }} finally {{ owner = null; ready = false }}
    }}
}}
'''
    permission_literals = ', '.join(json.dumps(p) for p in risk_control['permissions']) if 'sms' in risk_control['features'] else ''
    a = f'''package {package}

import android.app.Activity
import android.content.Context
import android.content.pm.PackageManager
import androidx.core.app.ActivityCompat
import io.flutter.embedding.engine.plugins.FlutterPlugin
import io.flutter.embedding.engine.plugins.activity.ActivityAware
import io.flutter.embedding.engine.plugins.activity.ActivityPluginBinding
import io.flutter.plugin.common.MethodCall
import io.flutter.plugin.common.MethodChannel
import io.flutter.plugin.common.PluginRegistry
import kotlinx.coroutines.*

class ReadPlugin : FlutterPlugin, ActivityAware,
    MethodChannel.MethodCallHandler, PluginRegistry.RequestPermissionsResultListener {{
    private var channel: MethodChannel? = null
    private var context: Context? = null
    private var activityBinding: ActivityPluginBinding? = null
    private var scope: CoroutineScope? = null
    private var initialized = false
    private var pending: MethodChannel.Result? = null
    private var token: String? = null
    private var running = false
    private val rcPermissions = arrayOf<String>({permission_literals})
    private val RC_PERMISSION_REQUEST = 24681

    override fun onAttachedToEngine(binding: FlutterPlugin.FlutterPluginBinding) {{
        context = binding.applicationContext
        scope = CoroutineScope(SupervisorJob() + Dispatchers.Main.immediate)
        // Initialization is an engine lifecycle responsibility, never collection.
        initialized = try {{ RiskControlIntegration.initialize(); true }} catch (_: Exception) {{ false }}
        channel = MethodChannel(binding.binaryMessenger, "{channel}/read")
        channel?.setMethodCallHandler(this)
    }}
    override fun onMethodCall(call: MethodCall, result: MethodChannel.Result) {{
        if (call.method != "collect") {{ result.notImplemented(); return }}
        val requested = call.argument<String>("token")
        if (!initialized || requested.isNullOrBlank() || pending != null || running) {{ result.success(false); return }}
        if (!FlutterRiskControlSession.begin(requested)) {{ result.success(false); return }}
        token = requested
        pending = result
        if (rcPermissions.isEmpty()) {{ collect(); return }}
        val host: Activity = activityBinding?.activity ?: run {{ finish(false); return }}
        try {{ ActivityCompat.requestPermissions(host, rcPermissions, RC_PERMISSION_REQUEST) }}
        catch (_: Exception) {{ finish(false) }}
    }}
    private fun collect() {{
        val current = token ?: return
        val application = context ?: run {{ finish(false); return }}
        running = true
        scope?.launch(start = CoroutineStart.UNDISPATCHED) {{
            val success = try {{
                // collectData delegates to collectBlocking, parallelizes selected
                // collectors and drains every worker before returning/throwing.
                RiskControlIntegration.collectData(application)
                true
            }} catch (_: Exception) {{ false }}
            running = false
            finish(success, current)
        }}
    }}
    private fun finish(success: Boolean, current: String? = token) {{
        if (current == null) return
        val accepted = FlutterRiskControlSession.complete(current, success)
        if (token == current) {{
            val result = pending
            pending = null
            if (!accepted) token = null
            result?.success(accepted)
        }}
    }}
    override fun onRequestPermissionsResult(requestCode: Int, permissions: Array<out String>, grantResults: IntArray): Boolean {{
        if (requestCode != RC_PERMISSION_REQUEST || pending == null) return false
        if (running) return true
        if (permissions.isNotEmpty() && grantResults.size == permissions.size &&
            grantResults.all {{ it == PackageManager.PERMISSION_GRANTED }} &&
            rcPermissions.all {{ required ->
                val index = permissions.indexOf(required)
                index >= 0 && grantResults[index] == PackageManager.PERMISSION_GRANTED
            }}) {{ collect() }} else {{ finish(false) }}
        return true
    }}
    override fun onAttachedToActivity(binding: ActivityPluginBinding) {{
        activityBinding = binding
        binding.addRequestPermissionsResultListener(this)
    }}
    private fun detachActivity() {{
        activityBinding?.removeRequestPermissionsResultListener(this)
        activityBinding = null
        token?.let {{ FlutterRiskControlSession.discard(it) }}
        pending?.success(false)
        pending = null
        if (!running) {{ token?.let {{ FlutterRiskControlSession.complete(it, false) }}; token = null }}
    }}
    override fun onDetachedFromActivityForConfigChanges() = detachActivity()
    override fun onReattachedToActivityForConfigChanges(binding: ActivityPluginBinding) = onAttachedToActivity(binding)
    override fun onDetachedFromActivity() = detachActivity()
    override fun onDetachedFromEngine(binding: FlutterPlugin.FlutterPluginBinding) {{
        detachActivity()
        channel?.setMethodCallHandler(null)
        channel = null
        initialized = false
        context = null
        scope?.cancel()
        scope = null
    }}
}}
'''
    b = f'''package {package}

import io.flutter.embedding.engine.plugins.FlutterPlugin
import io.flutter.plugin.common.MethodCall
import io.flutter.plugin.common.MethodChannel
import org.json.JSONObject

class GetPlugin : FlutterPlugin, MethodChannel.MethodCallHandler {{
    private var channel: MethodChannel? = null
    override fun onAttachedToEngine(binding: FlutterPlugin.FlutterPluginBinding) {{
        channel = MethodChannel(binding.binaryMessenger, "{channel}/get")
        channel?.setMethodCallHandler(this)
    }}
    override fun onMethodCall(call: MethodCall, result: MethodChannel.Result) {{
        val token = call.argument<String>("token")
        if (call.method != "getData" && call.method != "discard") {{ result.notImplemented(); return }}
        if (token.isNullOrBlank()) {{ result.error("RC_INVALID_TOKEN", "Collection token required", null); return }}
        if (call.method == "discard") {{ FlutterRiskControlSession.discard(token); result.success(null); return }}
        try {{
            val json = FlutterRiskControlSession.read(token) {{
                synchronized(RiskControlIntegration) {{ JSONObject(RiskControlIntegration.getData()).toString() }}
            }}
            result.success(json)
        }} catch (_: Exception) {{ result.error("RC_DATA_UNAVAILABLE", "No successful unread collection for this token", null) }}
    }}
    override fun onDetachedFromEngine(binding: FlutterPlugin.FlutterPluginBinding) {{
        channel?.setMethodCallHandler(null)
        channel = null
    }}
}}
'''
    dart_dir = root / 'lib/integration/rc'
    dart = '''import 'dart:async';
import 'dart:convert';
import 'risk_control_collection.dart';
import 'risk_control_data.dart';

/// Android RC only. Existing API SDK owns request encoding/submission.
class RiskControlIntegration {
  static Future<void> _tail = Future<void>.value();
  static int _sequence = 0;

  static Future<Map<String, dynamic>> collectSubmitInfoPayload() {
    final done = Completer<void>();
    final previous = _tail;
    _tail = done.future;
    return (() async {
      await previous;
      final token = '${DateTime.now().microsecondsSinceEpoch}:${_sequence++}';
      try {
        if (!await RiskControlCollection.collect(token)) {
          throw StateError('Native risk control collection failed');
        }
        final raw = await RiskControlData.getData(token);
        final decoded = jsonDecode(raw);
        if (decoded is! Map<String, dynamic> || decoded.isEmpty) {
          throw StateError('Native risk control collection returned no payload');
        }
        return decoded;
      } finally {
        // Release only this caller's lease; never discard another caller's data.
        try { await RiskControlData.discard(token); } catch (_) { /* Engine detached. */ }
        done.complete();
      }
    })();
  }
}
'''
    collection_dart = f'''import 'package:flutter/services.dart';

class RiskControlCollection {{
  static const MethodChannel _channel = MethodChannel('{channel}/read');
  static Future<bool> collect(String token) async =>
      await _channel.invokeMethod<bool>('collect', {{'token': token}}) ?? false;
}}
'''
    data_dart = f'''import 'package:flutter/services.dart';

class RiskControlData {{
  static const MethodChannel _channel = MethodChannel('{channel}/get');
  static Future<String> getData(String token) async {{
    final json = await _channel.invokeMethod<String>('getData', {{'token': token}});
    if (json == null) throw StateError('Native risk control returned no JSON');
    return json;
  }}
  static Future<void> discard(String token) =>
      _channel.invokeMethod<void>('discard', {{'token': token}});
}}
'''
    gradle_path = android_root / 'app/build.gradle.kts'
    gradle = gradle_path.read_text(encoding='utf-8')
    if 'kotlinx-coroutines-android' not in gradle:
        gradle += '\n// Flutter risk control coroutine dispatchers.\ndependencies {\n    implementation("org.jetbrains.kotlinx:kotlinx-coroutines-android:1.8.1")\n}\n'
    writes = [(activity, text), (gradle_path, gradle),
              (plugin_dir / 'FlutterRiskControlSession.kt', session),
              (plugin_dir / 'ReadPlugin.kt', a), (plugin_dir / 'GetPlugin.kt', b),
              (dart_dir / 'risk_control_integration.dart', dart),
              (dart_dir / 'risk_control_collection.dart', collection_dart), (dart_dir / 'risk_control_data.dart', data_dart)]
    for path, content in writes:
        path.parent.mkdir(parents=True, exist_ok=True)
        if not path.exists() or path.read_text(encoding='utf-8') != content:
            path.write_text(content, encoding='utf-8')
    files = {'android/' + name for name in installed['generatedFiles']}
    files.update(str(p.relative_to(root)) for p, _ in writes)
    return {'status': 'installed', 'generatedFiles': sorted(files), 'holder': holder,
            'channel': channel, 'method': 'collectSubmitInfoPayload',
            'plugins': [{'class': package + '.ReadPlugin', 'channel': channel + '/read', 'method': 'collect', 'result': 'bool'},
                        {'class': package + '.GetPlugin', 'channel': channel + '/get', 'method': 'getData', 'result': 'String'}],
            'bridgeSource': str(activity.relative_to(root)),
            'dartSource': str((dart_dir / 'risk_control_integration.dart').relative_to(root)),
            'dartImport': "import '../rc/risk_control_integration.dart';",
            'integrationPointExpression': 'RiskControlIntegration.collectSubmitInfoPayload()',
            'dartPlaceholderReplacement': 'return RiskControlIntegration.collectSubmitInfoPayload();',
            'businessWiringStatus': 'unresolved',
            'unresolved': ['Caller must connect the explicit submitInfo integration point and its real UI action']}


def wire_flutter_risk_control_binding(code):
    """Replace only the generated default; retain injected host implementations/API policy."""
    if 'class RiskControlBindingIntegrationPoints extends BindingIntegrationPoints' in code:
        return code
    default = 'this.integrationPoints = const EmptyBindingIntegrationPoints()'
    if default not in code or 'abstract class BindingIntegrationPoints' not in code:
        raise ValueError('Unsupported Flutter binding integration point shape')
    return "import '../rc/risk_control_integration.dart';\n\n" + code.replace(
        default, 'this.integrationPoints = const RiskControlBindingIntegrationPoints()', 1
    ) + '''
class RiskControlBindingIntegrationPoints extends BindingIntegrationPoints {
  const RiskControlBindingIntegrationPoints();
  @override
  Future<Map<String, dynamic>> collectSubmitInfoPayload({
    required String bindingId,
    required BindingValueSources sources,
  }) {
    return RiskControlIntegration.collectSubmitInfoPayload();
  }
}
'''


def try_build_flutter(flutter: str, project_dir: Path) -> Tuple[bool, str]:
    """执行构建"""
    from .build_repair_utils import build_subprocess_env

    flutter = flutter if flutter else "flutter"
    result = subprocess.run(
        [flutter, "build", "apk"],
        cwd=project_dir,
        env=build_subprocess_env("flutter"),
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        universal_newlines=True,
    )
    output = (result.stdout + "\n" + result.stderr).strip()
    success = "✓ Built" in output

    return success, output

