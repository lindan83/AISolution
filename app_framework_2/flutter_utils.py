
# Support direct execution while keeping every project import package-local.
if __package__ in (None, ''):
    import sys as _package_sys
    from pathlib import Path as _PackagePath
    _package_sys.path.insert(0, str(_PackagePath(__file__).resolve().parent.parent))
    __package__ = 'app_framework_2'
    _package_sys.modules.setdefault(__package__ + '.' + _PackagePath(__file__).stem,
                                    _package_sys.modules[__name__])

import json
import re
import shutil
import subprocess
from pathlib import Path
from typing import List, Optional, Tuple

from .common_utils import package_to_path, clean_markdown
from .app_config import AppConfig


_TYPED_ANDROID_BLOCK = re.compile(
    r'^extensions\.configure<(?:com\.android\.build\.api\.dsl\.)?ApplicationExtension>\s*\{',
    re.M,
)
_ANDROID_DSL_WRAPPER = re.compile(
    r'(?m)^(?:// Flutter reads the namespace from the android block before the APK exists\.\n)?'
    r'fun android\(configure: ((?:com\.android\.build\.api\.dsl\.)?ApplicationExtension)\.\(\) -> Unit\) =\n'
    r'    extensions\.configure<\1>\(configure\)\n\n(?=android \{)'
)


def normalize_flutter_android_namespace_block(source: str) -> str:
    """Restore the standard DSL so Flutter can locate the Android launcher."""
    source = _ANDROID_DSL_WRAPPER.sub('', source, count=1)
    return _TYPED_ANDROID_BLOCK.sub('android {', source, count=1)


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

LOAN HOME RENDERING:
- Preserve approved gradient stops. Convert a viewport-relative gradient end in
  logical pixels to a normalized stop using the actual gradient box height in
  LayoutBuilder, and keep the end color below that stop. Do not emit an identity
  GradientRotation or use whole-screen height when the gradient fills a smaller box.
- In a CustomScrollView, put sections that use LayoutBuilder in SliverToBoxAdapter.
  SliverFillRemaining(hasScrollBody: false) measures intrinsic height. Reserve
  it for the plain background filler when a content section needs LayoutBuilder.
- Keep loan eligibility and repayment presence independent. Expose
  bool? hasRepaymentOrders and int? totalDueKobo on HomeSnapshot when the home
  design includes a repayment summary. Render the approved empty state only
  for known absence, while preserving the loan or application state.
- A bound HomeBindings.loadHome is used both on entry and by pull-to-refresh.
  A prototype/unavailable branch is only valid when the actual callback is absent.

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
- API binding code is generated separately by app_modules_integration_2.
- DO NOT create ApiClient, ApiService, NetworkModule, HTTP clients, Dio clients, repositories, or API request code.
- If a screen needs backend data, leave a Controller/ViewModel TODO/state placeholder only; do not implement the network call here.
- If a UI event depends on backend/business binding hints, DO NOT infer business decisions or navigation from input length/state.
- For backend-dependent buttons, do not generate fake logic like `if (mobile.length ...) Navigator.push(...)`; use a minimal no-op/state-only click handler that app_modules_integration_2 can replace later.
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

- Each logical page owns one XxxViewModel extending ChangeNotifier.
- Observe it with ListenableBuilder/AnimatedBuilder and notifyListeners on changes.
- Keep State<T>'s lifecycle separate from ChangeNotifier. Dispose the owned model
  and call State.dispose() through super. Do not add other state frameworks.

WIDGET RULES:

- Use proper Flutter widget tree structure
- Prefer:
  - Scaffold
  - SafeArea
  - Column / Row
  - ListView / GridView
  - Padding / Expanded / Align
- Extract reusable widgets ONLY if necessary, but still follow ONE CLASS PER FILE
- For a segmented input backed by an invisible TextField, set all input
  decoration borders to InputBorder.none, including focusedBorder, so the
  global theme cannot draw an extra border over the visible cells.
  Give the invisible editor an inheriting TextStyle. If copying a display
  style, explicitly set inherit: true with color: Colors.transparent.
- For a declared combined KYC submit, expose KycBindings.submitCombined as a
  Future<KycSubmitOutcome> Function(KycDraft). KycDraft.fieldValues is the map of
  declared field IDs to confirmed values. The typed route passes RootUiBindings.kyc
  to the page model. After local validation, await the policy, navigate only on
  proceed, and keep the draft and display the failure on error.
- Render sections present in the approved default design independently of
  unrelated collection size, unless the interaction document explicitly makes
  their visibility conditional.

NAVIGATION RULE:

- Use the baseline GoRouter typed route table; use Navigator only for local pop/dialog operations
- Do NOT create multiple screen files for navigation states
- Use a SliverToBoxAdapter for scroll content containing LayoutBuilder. Ancestors
  that query intrinsic dimensions, such as SliverFillRemaining(hasScrollBody: false)
  and IntrinsicHeight, cannot measure LayoutBuilder.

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


def flutter_codegen_prerequisites(project_dir: Path, *, include_existing=False) -> dict:
    """Discover annotated generated parts and optionally include existing output.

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
        required = [p for uri in parts if uri.endswith('.g.dart')
                    and (p := local(owner, uri)) is not None]
        missing = [p for p in required if not p.exists()]
        if not missing and not (include_existing and required):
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
                             'requiredParts': sorted(p.relative_to(root).as_posix() for p in required),
                             'generatorPackages': generators,
                             'annotationPackages': sorted(package for package, _, generator in policies if generator in generators)})
    generators = {name for item in evidence for name in item['generatorPackages']}
    return {'libraries': evidence, 'missingParts': sorted({p for item in evidence for p in item['missingParts']}),
            'requiredParts': sorted({p for item in evidence for p in item['requiredParts']}),
            'generatorPackages': sorted(generators | {'build_runner'}) if generators else [],
            'annotationPackages': sorted({p for item in evidence for p in item['annotationPackages']})}


def repair_flutter_codegen(project_dir: Path, *, flutter="flutter", timeout_seconds=180,
                           time_budget_seconds: float = 600, runner=None, refresh_existing=False) -> dict:
    """Run real annotation builders in isolation before source-repair agents.

    The transaction commits dependency additions, the solver lockfile and parts
    declared by annotated libraries. refresh_existing also rebuilds existing
    parts after dependency/API changes. Application and business sources are
    immutable inside the generator transaction. Source diagnostics may remain
    for the caller's compiler and source-repair stages.
    """
    import os
    import tempfile
    import time
    import yaml
    root = Path(project_dir).resolve()
    evidence = flutter_codegen_prerequisites(root, include_existing=refresh_existing)
    targets = evidence['requiredParts'] if refresh_existing else evidence['missingParts']
    report: dict = dict(evidence, status='skipped', committed=False, commands=[])
    if not targets:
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
            completed = subprocess.run(args, cwd=candidate, capture_output=True, text=True, timeout=remaining,
                                       env=build_subprocess_env('flutter'))
            result = {'returnCode': completed.returncode, 'output': completed.stdout + '\n' + completed.stderr}
        index = len(report['commands'])
        log_path = artifacts / f'command-{index}.log'
        log_path.write_text(result.get('output', ''), encoding='utf-8')
        report['commands'].append(dict(result, command=args, logPath=str(log_path)))
        return result
    def snapshot(folder):
        return {p.relative_to(folder).as_posix(): p.read_bytes() for p in folder.rglob('*')
                if p.is_file() and not p.is_symlink() and not any(x in p.relative_to(folder).parts
                for x in ('.dart_tool', 'build', '.git', '.gradle', '.kotlin', '.cxx', '.externalNativeBuild'))
                and p.name not in {'.flutter-plugins', '.flutter-plugins-dependencies', '.packages'}
                and p.relative_to(folder).as_posix() != 'android/app/src/main/java/io/flutter/plugins/GeneratedPluginRegistrant.java'}
    try:
        shutil.copytree(root, candidate, ignore=shutil.ignore_patterns(
            '.git', '.dart_tool', 'build', '.gradle', '.kotlin', '.cxx', '.externalNativeBuild', '.env', '*.jks', '*.keystore'), symlinks=True)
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
        args.extend('--build-filter=' + path for path in targets)
        if execute(args)['returnCode'] != 0:
            report['failureReason'] = 'generator_failed'
            return report
        if any(not (candidate / path).is_file() for path in targets):
            report['failureReason'] = 'required_generated_parts_missing'
            return report
        analysis = execute([flutter, 'analyze', '--no-pub', '--no-fatal-warnings', '--no-fatal-infos'])
        report['analysisPassed'] = analysis['returnCode'] == 0
        diagnostics = analysis.get('output', '')
        if not report['analysisPassed'] and not re.search(r'(?:^|\n)\s*(?:error|warning|info)\s+[-•]|\.dart:\d+:\d+: Error:', diagnostics):
            report['failureReason'] = 'analyzer_unavailable'
            return report
        if 'uri_has_not_been_generated' in diagnostics:
            report['failureReason'] = 'required_generated_parts_unresolved'
            return report
        # Flutter may migrate analysis exclusions and local SDK paths during
        # analysis. The caller's target analysis performs those migrations itself.
        for relative in ('android/local.properties', 'analysis_options.yaml'):
            if relative in before:
                (candidate / relative).write_bytes(before[relative])
            else:
                (candidate / relative).unlink(missing_ok=True)
        after = snapshot(candidate)
        allowed = {'pubspec.yaml', 'pubspec.lock', *targets}
        changed = {p for p in before.keys() | after.keys() if before.get(p) != after.get(p)}
        if changed - allowed or any(p not in after for p in changed):
            report['unexpectedChangedFiles'] = sorted(changed - allowed)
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
        report.update(status='generated', committed=True, generatedFiles=targets,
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
        result = subprocess.run(args, cwd=candidate, capture_output=True, text=True, timeout=remaining,
                                env=build_subprocess_env('flutter'))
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
            result = execute([flutter, "analyze", "--no-fatal-warnings", "--no-fatal-infos"])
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


def repair_flutter_android_toolchain(project_dir: Path, output: str) -> dict:
    """Repair diagnosed minimum-version failures using the installed SDK tuple."""
    import os
    report = {'status': 'skipped', 'changedFiles': []}
    if 'org.gradle.api.problems.internal.InternalProblems' in output and 'removed in Gradle 9.6.0' in output:
        root = Path(project_dir)
        settings = root / 'android/settings.gradle.kts'
        module = root / 'android/app/build.gradle.kts'
        properties = root / 'android/gradle.properties'
        template = Path(__file__).resolve().parent / 'template/flutter/android/settings.gradle.kts'
        wrapper = root / 'android/gradle/wrapper/gradle-wrapper.properties'
        paths = [settings, module, properties, wrapper, template]
        if any(not path.is_file() or path.is_symlink() for path in paths):
            return dict(report, failureReason='agp_migration_files_missing')
        agp_pattern = r'(id\("com\.android\.application"\)\s+version\s+")([0-9.]+)(")'
        old_agp = re.search(agp_pattern, settings.read_text())
        target_agp = re.search(agp_pattern, template.read_text())
        gradle = re.search(r'gradle-([0-9.]+)-(?:bin|all)\.zip', wrapper.read_text())
        if not (old_agp and target_agp and gradle and old_agp[2].startswith('8.')
                and target_agp[2].startswith('9.') and tuple(map(int, gradle[1].split('.'))) >= (9, 6)):
            return dict(report, failureReason='agp_migration_tuple_unrecognized')
        source = module.read_text()
        migrated = normalize_flutter_android_namespace_block(source)
        if not re.search(r'^android \{', migrated, re.M):
            return dict(report, failureReason='agp_migration_dsl_unrecognized')
        migrated = re.sub(r'^\s*id\("org\.jetbrains\.kotlin\.android"\)\s*\n', '\n', migrated, flags=re.M)
        new_settings = re.sub(agp_pattern, lambda match: match[1] + target_agp[2] + match[3], settings.read_text())
        new_settings = re.sub(r'^\s*id\("org\.jetbrains\.kotlin\.android"\)\s+version\s+"[^"]+"\s+apply\s+false\s*\n', '\n', new_settings, flags=re.M)
        text = properties.read_text()
        for name in ('android.newDsl', 'android.builtInKotlin'):
            pattern = r'^' + re.escape(name) + r'[ \t]*=[ \t]*(?:true|false)[ \t]*$'
            text = re.sub(pattern, name + '=true', text, flags=re.M) if re.search(pattern, text, re.M) else text.rstrip() + '\n' + name + '=true\n'
        for path, value in ((settings, new_settings), (module, migrated), (properties, text)):
            if value != path.read_text():
                path.write_text(value)
                report['changedFiles'].append(path.relative_to(root).as_posix())
        return dict(report, status='repaired', versions={'agp': target_agp[2], 'gradle': gradle[1]}, evidence='compiler InternalProblems removal; bundled Flutter AGP baseline')
    if not re.search(r"lower than Flutter.s minimum supported version", output):
        return report
    root = Path(project_dir)
    sdk = os.environ.get('FLUTTER_HOME')
    properties = root / 'android/local.properties'
    if not sdk and properties.is_file():
        match = re.search(r'^flutter\.sdk=(.+)$', properties.read_text(), re.M)
        sdk = match[1].strip() if match else None
    if not sdk:
        report['failureReason'] = 'flutter_sdk_not_found'
        return report
    definitions = Path(sdk) / 'packages/flutter_tools/lib/src/android/gradle_utils.dart'
    if not definitions.is_file():
        report['failureReason'] = 'flutter_sdk_version_definitions_missing'
        return report
    source = definitions.read_text()
    names = ('templateDefaultGradleVersion', 'templateAndroidGradlePluginVersion', 'templateKotlinGradlePluginVersion')
    versions = {}
    for name in names:
        match = re.search(r'const\s+' + name + r"\s*=\s*['\"]([0-9]+\.[0-9]+\.[0-9]+)['\"]", source)
        if not match:
            report['failureReason'] = 'flutter_sdk_version_definitions_unrecognized'
            return report
        versions[name] = match[1]
    wrapper = root / 'android/gradle/wrapper/gradle-wrapper.properties'
    settings = root / 'android/settings.gradle.kts'
    if not settings.is_file():
        settings = root / 'android/settings.gradle'
    if not wrapper.is_file() or not settings.is_file() or wrapper.is_symlink() or settings.is_symlink():
        report['failureReason'] = 'flutter_android_toolchain_files_missing'
        return report
    newer = lambda a, b: tuple(map(int, a.split('.'))) < tuple(map(int, b.split('.')))
    def replace(match, target):
        return match[1] + target + match[3] if newer(match[2], target) else match[0]
    old_wrapper, old_settings = wrapper.read_text(), settings.read_text()
    new_wrapper = re.sub(r'(gradle-)([0-9]+\.[0-9]+(?:\.[0-9]+)?)(-(?:all|bin)\.zip)',
        lambda m: replace(m, versions[names[0]]), old_wrapper)
    new_settings = old_settings
    for plugin, name in (('com.android.application', names[1]), ('org.jetbrains.kotlin.android', names[2])):
        pattern = r'(id\s*\(?\s*[\'\"]' + re.escape(plugin) + r'[\'\"]\s*\)?\s+version\s+[\'\"])([0-9]+\.[0-9]+(?:\.[0-9]+)?)([\'\"])'
        new_settings = re.sub(pattern, lambda m: replace(m, versions[name]), new_settings)
    for path, old, new in ((wrapper, old_wrapper, new_wrapper), (settings, old_settings, new_settings)):
        if old != new:
            path.write_text(new)
            report['changedFiles'].append(path.relative_to(root).as_posix())
    if report['changedFiles']:
        report.update(status='repaired', versions=versions, evidence=str(definitions))
    return report


def repair_flutter_android_build_script(project_dir: Path, output: str) -> dict:
    """Migrate specific compiler-diagnosed Gradle API spellings, retaining tasks."""
    root = Path(project_dir)
    script = root / 'android/app/build.gradle.kts'
    properties = root / 'android/gradle.properties'
    report = {'status': 'skipped', 'changedFiles': []}
    if not script.is_file() or script.is_symlink():
        return report
    old = script.read_text()
    new = old
    if re.search(r"Unresolved reference\s*['\"]util['\"]", output) and 'java.util.Properties()' in new:
        new = new.replace('java.util.Properties()', 'Properties()')
        if not re.search(r'^import java\.util\.Properties\s*$', new, re.M):
            new = 'import java.util.Properties\n' + new
    built_in_conflict = ('org.jetbrains.kotlin.android' in output
                         and 'no longer required for Kotlin support since AGP 9.0' in output)
    if built_in_conflict or ('kotlinOptions' in output and 'compilerOptions DSL' in output):
        pattern = r'\s*kotlinOptions\s*\{\s*jvmTarget\s*=\s*JavaVersion\.VERSION_17\.toString\(\)\s*\}'
        if re.search(pattern, new):
            new = re.sub(pattern, '', new, count=1)
            new += ('\n\nkotlin {\n    compilerOptions {\n'
                    '        jvmTarget = org.jetbrains.kotlin.gradle.dsl.JvmTarget.JVM_17\n    }\n}\n')
    modern_android = built_in_conflict or ('BaseAppModuleExtension' in output and 'ApplicationExtension' in output
                                           and 'deprecated' in output)
    if modern_android and properties.is_file() and not properties.is_symlink():
        # AGP's new DSL requires its built-in Kotlin; do not apply the external
        # Android Kotlin plugin simultaneously. Keep Kotlin sources and JVM target.
        candidate = normalize_flutter_android_namespace_block(new)
        if re.search(r'^android \{', candidate, re.M) or built_in_conflict:
            new = re.sub(r'(?m)^[ \t]*id\("org\.jetbrains\.kotlin\.android"\)[ \t]*\n', '', candidate)
            text = properties.read_text()
            for name in ('android.newDsl', 'android.builtInKotlin'):
                pattern = r'^' + re.escape(name) + r'[ \t]*=[ \t]*(?:true|false)[ \t]*$'
                text = re.sub(pattern, name + '=true', text, flags=re.M) if re.search(pattern, text, re.M) else text.rstrip() + '\n' + name + '=true\n'
            if text != properties.read_text():
                properties.write_text(text)
                report['changedFiles'].append('android/gradle.properties')
    if new != old:
        script.write_text(new)
        report['changedFiles'].append('android/app/build.gradle.kts')
    if report['changedFiles']:
        report['status'] = 'repaired'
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

    shutil.copytree(flutter_template / "android", android_path, dirs_exist_ok=True)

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
    # Older builder caches put project configuration and Android hosts under lib/.
    project_files = {'pubspec.yaml', 'pubspec.lock', 'analysis_options.yaml', 'build.yaml'}
    if path.startswith('lib/') and (path[4:] in project_files or path.startswith('lib/android/')):
        path = path[4:]
    if not path.endswith('.dart') or path.startswith(('lib/', 'test/', 'integration_test/', 'tool/', 'bin/')):
        return path
    return 'lib/' + path


def write_flutter_files(app_config: AppConfig, files: list):
    from .flutter_local_catalogs import is_framework_kyc_file
    from .flutter_business_ports import is_business_port_file

    for f in files:
        if type(f) == dict:
            code_path = normalize_flutter_source_path(f["path"])
            path = app_config.project_dir / code_path
            path.parent.mkdir(parents=True, exist_ok=True)
            content = f["content"]
            owned = is_framework_kyc_file(code_path, content) or is_business_port_file(code_path, content)
            code = content if owned else clean_markdown(content)
            path.write_text(code, encoding="utf-8")
        elif type(f) == list:
            write_flutter_files(app_config, f)


def validate_flutter_project_configuration(files: list):
    """Keep generated tooling constraints honest instead of forcing an invalid solver graph."""
    import yaml
    for file in files:
        if normalize_flutter_source_path(file.get('path', '')) != 'pubspec.yaml':
            continue
        config = yaml.safe_load(file['content'])
        if not isinstance(config, dict):
            raise ValueError('Flutter pubspec.yaml must be a mapping')
        overrides = config.get('dependency_overrides') or {}
        forced = set(overrides) & {'analyzer', 'build', 'source_gen', 'build_resolvers'}
        if forced:
            raise ValueError('Generated Flutter pubspec forcibly overrides code-generator dependencies: '
                             f'{sorted(forced)}; choose mutually compatible generator versions instead')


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
    if re.search(r'\b(?:class|typedef|mixin|enum)\s+(?:TextField|TextFormField|TextStyle|Expanded|Flexible|Column|Row|Flex|Padding|SizedBox|Container)\b', masked):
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
        if (node['name'] in {'TextField', 'TextFormField'} and value(node, 'showCursor') == 'false'
                and (style := node['args'].get('style'))):
            start, end = style[:2]
            constructor = re.match(r'(?:const\s+)?TextStyle\s*\(', masked[start:end])
            copy = re.match(r'[\w]+(?:\.[\w]+)*!?\.copyWith\s*\(', masked[start:end])
            match = constructor or copy
            if match:
                left = start + match.end() - 1
                right = pairs[left]
                args = arguments(left, right)
                color = args.get('color')
                if (right < end and not masked[right + 1:end].strip() and color
                        and masked[color[0]:color[1]].strip() == 'Colors.transparent'):
                    # The cells draw the visible text. Let this hidden editor inherit
                    # missing metrics even when its shared display style opts out.
                    inherit = args.get('inherit')
                    if inherit and masked[inherit[0]:inherit[1]].strip() == 'false':
                        value_end = len(masked[inherit[0]:inherit[1]].rstrip()) + inherit[0]
                        edits.append((inherit[0], value_end, 'true'))
                    elif copy and not inherit:
                        edits.append((left + 1, left + 1, 'inherit: true, '))
        if (node['name'] == 'SliverFillRemaining' and value(node, 'hasScrollBody') == 'false'
                and value(node, 'fillOverscroll', 'false') == 'false'
                and node['args'].keys() <= {'child', 'hasScrollBody', 'fillOverscroll', 'key'}
                and (child := node['args'].get('child'))):
            start, end = child[:2]
            child_code = masked[start:end].strip()
            # Lower-page helpers may contain the LayoutBuilder instead of inlining it.
            measured = re.search(r'\bLayoutBuilder\s*\(', child_code)
            helper = re.match(r'_[A-Za-z]\w*\s*\(', child_code)
            if measured or (helper and re.search(r'\bLayoutBuilder\s*\(', masked)):
                key = node['args'].get('key')
                key_argument = f'key: {code[key[0]:key[1]].strip()}, ' if key else ''
                wrapper = f'SliverLayoutBuilder({key_argument}builder: (_, _sliverConstraints) => '
                wrapper += ('SliverToBoxAdapter(child: ConstrainedBox(constraints: BoxConstraints('
                            'minHeight: (_sliverConstraints.viewportMainAxisExtent - '
                            '_sliverConstraints.precedingScrollExtent).clamp('
                            '0.0, _sliverConstraints.viewportMainAxisExtent).toDouble()), child: ')
                edits.extend(((node['start'], start, wrapper), (end, node['end'], ')))')))
        if node['name'] in {'TextField', 'TextFormField'} and (span := node['args'].get('decoration')):
            start, end = span[:2]
            decoration = re.match(r'(?:const\s+)?InputDecoration(\.collapsed)\s*\(', masked[start:end])
            if decoration:
                left = start + decoration.end() - 1
                right = pairs[left]
                args = arguments(left, right)
                border = args.get('border')
                hint = args.get('hintText')
                if (right < end and not masked[right + 1:end].strip() and '__invalid__' not in args
                        and hint and masked[hint[0]:hint[1]].strip() == 'null'
                        and (border is None or masked[border[0]:border[1]].strip() == 'InputBorder.none')):
                    # A hidden editor delegates its visuals to the surrounding cells.
                    # Explicit state borders prevent InputDecorationTheme from introducing an outer outline.
                    params = code[left + 1:right].rstrip().rstrip(',')
                    params += ', isCollapsed: true, contentPadding: EdgeInsets.zero'
                    if border is None:
                        params += ', border: InputBorder.none'
                    for state in ('enabled', 'focused', 'disabled', 'error', 'focusedError'):
                        params += f', {state}Border: InputBorder.none'
                    edits.append((start + decoration.start(1), right, '(' + params))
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
    from .flutter_local_catalogs import is_framework_kyc_file
    import logging
    for file in files:
        if (file.get('path', '').endswith('.dart')
                and not is_framework_kyc_file(file['path'], file['content'])):
            issues = []
            file['content'] = normalize_flutter_single_line_input_layout(file['content'], issues=issues)
            if issues:
                log(f"⚠️ unresolved Flutter input layout: {file.get('path')}: {issues}", logging.WARNING)
    return files


def create_flutter_extra_components(app_config: AppConfig):
    """创建flutter额外的非AI生成组件"""
    pass


def try_build_flutter(flutter: str, project_dir: Path) -> Tuple[bool, str]:
    """执行构建"""
    flutter = flutter if flutter else "flutter"
    result = subprocess.run(
        [flutter, "build", "apk"],
        cwd=project_dir,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        universal_newlines=True,
    )
    output = (result.stdout + "\n" + result.stderr).strip()
    success = "✓ Built" in output

    return success, output

