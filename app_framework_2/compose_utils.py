
# Support direct execution while keeping every project import package-local.
if __package__ in (None, ''):
    import sys as _package_sys
    from pathlib import Path as _PackagePath
    _package_sys.path.insert(0, str(_PackagePath(__file__).resolve().parent.parent))
    __package__ = 'app_framework_2'
    _package_sys.modules.setdefault(__package__ + '.' + _PackagePath(__file__).stem,
                                    _package_sys.modules[__name__])

import json
import logging
import re
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

from .common_utils import package_to_path, cleanup_kotlin_syntax, clean_markdown, escape_kotlin_string
from .app_config import AppConfig
from .log_utils import log

COMMON_COMPOSE_IMPORTS = [
    "import androidx.compose.foundation.*",
    "import androidx.compose.foundation.layout.*",
    "import androidx.compose.material3.*",
    "import androidx.compose.foundation.shape.*",
    "import androidx.compose.runtime.*",
    "import androidx.compose.ui.*",
    "import androidx.compose.ui.unit.*",
    "import androidx.compose.ui.text.*",
    "import androidx.compose.ui.text.input.*",
    "import androidx.compose.ui.text.style.*",
    "import androidx.compose.ui.graphics.*",
    "import androidx.compose.animation.*",
]


def generate_compose_code_prompt(app_config: AppConfig, screens: list, features, navigation) -> str:
    """Compose代码生成器提示词"""
    platform_prompt = app_config.platform_description
    from .builder2_utils import prepare_identities, contract_prompt
    registry = getattr(app_config, "ui_binding_registry", None) or prepare_identities(app_config.design_dir, screens)
    binding_contract_prompt = contract_prompt(registry)
    screens_str = json.dumps(screens, indent=2, ensure_ascii=False)
    prompt = f"""
You are a professional mobile UI developer.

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
- NEVER translate screenshot bounds directly into absolute dp coordinates.
- NEVER copy screenshot pixel sizes directly into dp/sp. Convert visually to Android units: common phone screenshots around 360-440 px wide usually represent about 360-412 dp wide.
- For normal phone screens, content horizontal margins are usually 24-32.dp. Do not use 56.dp, 60.dp, or 64.dp horizontal content padding unless the screenshot clearly shows an extremely narrow centered column.
- Typography must match mobile scale, not raw screenshot pixels: large page titles are usually 36-48.sp, body/caption/link/input label text is usually 14-18.sp, and buttons are usually 14-18.sp.
- DO NOT use Modifier.offset(...) for primary layout positioning.
- Prefer Box/Column/Row for semantic layout: fillMaxSize is for screen/content containers, fillMaxWidth for normal form controls, and weighted Spacer for remaining empty space.
- Native single-line TextField/OutlinedTextField/BasicTextField must keep content/default Material height. NEVER put fillMaxSize, fillMaxHeight, or Column weight on the input to occupy remaining page height; singleLine controls text wrapping, not measured height.
- Row weight may distribute horizontal width between fields; do not confuse it with Column weight, which distributes height. Put flexible vertical space on a sibling Spacer, not the input. Keep multiline editors and explicit control sizing separate.
- Use padding, Arrangement, Alignment, and insets-aware layout; do not impose screenshot-coordinate heights.
- For bottom actions, use Spacer(weight = 1f) in a Column or Box.align(Alignment.BottomCenter), not a fixed y position.
- For titles/subtitles, do NOT insert manual "\n" line breaks just because the screenshot wrapped text; let Text wrap naturally from max width and style.
- Preserve explicit line breaks only when the page description says the newline is required.
- Use bounds only to choose relative constraints such as "full-width input with horizontal margins", "centered logo", or "primary button near bottom".
- If a page description or layout requirement says the main content must support vertical scrolling, implement a vertical scroll container so bottom actions remain reachable on small phones. In Compose, use verticalScroll(rememberScrollState()) on the main content Column and avoid Spacer(weight = 1f) inside that scrollable Column.

SPLASH VIEWPORT CONTRACT (CRITICAL):
- Only for a semantic startup/splash page with a primary brand logo, never non-splash logos in login, headers or About pages: the screen root and logo's enclosing container must occupy the entire available app viewport; center the logo itself on both axes, not just a group containing text/loading.
- Use Box(Modifier.fillMaxSize(), contentAlignment = Alignment.Center). Alignment.Center in a wrap-content Box only centers inside the logo-sized box and is NOT screen centering.
- Keep the logo's intrinsic/explicit compact dimensions and aspect ratio; use ContentScale.Fit, never FillBounds or screen-sized distortion. Expand the container, not every Image/brand component.
- Paint full-viewport background outside inset/padded child regions. Respect the host viewport and existing Scaffold/insets ownership without double-padding; do not add screenshot-coordinate offsets. Position any required text/loading independently without moving the logo center; preserve callbacks, navigation and session timing.

TEXT LAYOUT FIDELITY RULES (CRITICAL):
- If the screenshot shows a short title on one line, generate a one-line-capable Text with enough width and a reasonable font size; do not make it wrap because of oversized font or excessive padding.
- If the screenshot shows a sentence with an inline colored link, keep it inline using AnnotatedString/ClickableText or a full-width Row/FlowRow. Do not split the link into a narrow vertical column.
- For bullet paragraphs, preserve the visual paragraph flow. A blue inline link after gray text should remain on the same baseline/paragraph when there is available width.
- Do not put Modifier.weight(1f) on small inline Text links or squeeze text containers unless the design clearly requires it.

VISIBLE TEXT RULES (CRITICAL):
- Only render text that is visible in the design screenshot or explicitly described as user-facing copy.
- Never render generator instructions, API binding hints, business notes, or scope text as UI text.
- Never render phrases like "No backend integration is implemented", "UI skeleton", or "TODO" as visible user-facing content.
- If a screen's real content will be loaded from state/API later, bind the Text to the state value; do not add a long fake/default paragraph.

ROUTE NAMING CONTRACT:
- Kotlin const val and Java static final route constants use UPPER_SNAKE_CASE (LOGIN_BY_OTP); classes use UpperCamelCase and route-builder functions use lowerCamelCase.
- Route string values are stable identifiers; never change route values when normalizing symbol names. Update declarations and every reference together.

GLOBAL RULE (CRITICAL):
- Requested platform is Compose and architecture is {app_config.architecture}; conflicting View/XML directions in page descriptions must not override the selected platform.
- In MVVM, each logical screen owns XxxViewModel in its feature package. Never put unrelated page fields in AppViewModel or a universal screen model.
- Home state variants share HomeViewModel only; distinct screens use distinct ViewModels scoped to their Navigation 3 entry.
- Screen signatures and every NavDisplay entry must match: pass the required viewModel using named arguments and androidx.lifecycle.viewmodel.compose.viewModel() inside the destination.
- Global session/configuration and explicit cross-page flow drafts belong in separate stores; same-named input fields or expansion flags are NOT automatically shared.
- Each screen_name MUST generate EXACTLY ONE screen file
- NEVER duplicate screens
- NEVER split states into multiple screens

DO NOT generate:
- AndroidManifest.xml
- build.gradle files
- resource XML files
- API SDK files
- Network client files
- Retrofit / OkHttp / HTTP service code
- Repository or data source code that calls backend APIs
- Business API implementation code

APP BUILDER SCOPE (CRITICAL):
- This script only generates the APP UI framework, navigation, and UI state skeleton.
- Backend API SDK code is generated separately by api_sdk_generator.py.
- API binding code is generated separately by app_modules_integration_2.
- DO NOT create ApiClient, ApiService, NetworkModule, Retrofit service interfaces, OkHttp clients, repositories, or API request code.
- If a screen needs backend data, leave a ViewModel TODO/state placeholder only; do not implement the network call here.
- If a UI event depends on backend/business binding hints, DO NOT infer business decisions or navigation from input length/state.
- For backend-dependent buttons, do not generate fake logic like `if (mobile.length ...) navController.navigate(...)`; use a minimal no-op/state-only click handler that app_modules_integration_2 can replace later.
- Direct navigation is allowed only for purely local navigation explicitly visible in the UI, such as Back, Help, Forgot password, Password Login, or static menu entries.

STRICT FILE STRUCTURE RULES (MUST FOLLOW):

1. SCREEN COMPOSABLE RULE (JETPACK COMPOSE CRITICAL)
- Each screen file MUST expose a top-level @Composable function named XxxScreen
- DO NOT wrap screen composables in class XxxScreen or object XxxScreen
- DO NOT generate class SplashScreen {{ @Composable fun Content(...) }}
- DO NOT generate object SplashScreen {{ @Composable fun Content(...) }}
- Correct form:
  @Composable
  fun SplashScreen(viewModel: SplashViewModel, onComplete: () -> Unit) {{ ... }}

2. ONE CLASS PER NON-SCREEN FILE (VERY IMPORTANT)
- ViewModel, UI state, and other non-screen classes MUST each be in their own Kotlin file
- NEVER put multiple classes in one file
- Screen files may contain the top-level XxxScreen composable and private helper composables, but no XxxScreen class/object wrapper

3. FILE NAMING RULE:
- Screen file name MUST match the top-level screen function name
- Non-screen class file name MUST match class name
- Example:
  - LoginScreen function → LoginScreen.kt
  - HomeViewModel → HomeViewModel.kt

4. PACKAGE STRUCTURE RULE (CRITICAL):

- Package MUST match file path exactly
- Example:

File path:
feature/home/HomeViewModel.kt

Package MUST be:
package com.xxx.feature.home

5. FEATURE-BASED ORGANIZATION:

- Group files by feature
- Example:

feature/home/
  - HomeScreen.kt
  - HomeViewModel.kt

feature/auth/
  - AuthScreen.kt
  - AuthViewModel.kt

6. FORBIDDEN:

- Multiple classes in one file ❌
- class XxxScreen / object XxxScreen wrappers ❌
- @Composable fun Content(...) as the public screen entry ❌
- Generic files like ViewModels.kt ❌
- Incorrect package names ❌

BAD EXAMPLE (DO NOT DO THIS):

File: ViewModels.kt

class HomeViewModel : ViewModel()
class AuthViewModel : ViewModel()

GOOD EXAMPLE:

File: feature/auth/LoginScreen.kt
@Composable
fun LoginScreen(viewModel: LoginViewModel, onContinue: () -> Unit) {{ ... }}

File: feature/home/HomeViewModel.kt
class HomeViewModel : ViewModel()

File: feature/auth/AuthViewModel.kt
class AuthViewModel : ViewModel()

STRICT IMPORT RULES (MUST FOLLOW):

1. Every file MUST include ALL required import statements
2. DO NOT omit imports even if they seem obvious
3. DO NOT rely on wildcard imports unless necessary
4. All Compose components MUST have explicit imports
5. The code MUST be directly compilable without adding any imports manually
6. Assume no external context — include everything needed

FAILURE TO INCLUDE IMPORTS IS NOT ALLOWED

Before output, verify:
- All used classes/functions have corresponding imports
- No unresolved references exist
- If a helper composable accepts a Column content receiver, use `content: @Composable ColumnScope.() -> Unit`; never use `Column.() -> Unit` because `Column` is a composable function, not a receiver type.

Package: {app_config.namespace}

App:
{app_config.description}

STATE MODEL RULE (CRITICAL):

Each screen is a state machine:

1. If is_multi_state = false:
   - Generate a simple composable screen
   - DO NOT create sealed classes

2. If is_multi_state = true:
   - Generate ONE screen ONLY
   - MUST define a sealed class for states
   - MUST NOT generate multiple screen files
   - Render UI using when(state)

STATE HANDLING RULE:
- States are NOT screens
- States are UI variations of ONE screen

PACKAGE RULE (CRITICAL):

- Package MUST match file path exactly
- NEVER invent package names
- ALWAYS derive package from file path

Example:
feature/home/HomeScreen.kt
→ package com.xxx.feature.home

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
      "path":"Screens.kt",
      "content":"multiple screens here"
    }}
  ]
}}

GOOD EXAMPLE:

{{
  "files":[
    {{
      "path":"feature/login/LoginScreen.kt",
      "content":"one screen only"
    }},
    {{
      "path":"feature/home/HomeScreen.kt",
      "content":"one screen only"
    }}
  ]
}}
""".strip()
    return prompt + binding_contract_prompt


def add_compose_common_imports(code: str) -> str:
    """为 Kotlin 文件添加通用 Compose import（避免重复）"""

    lines = code.split("\n")

    # 找 package 行
    package_index = -1
    for i, line in enumerate(lines):
        if line.startswith("package "):
            package_index = i
            break

    if package_index == -1:
        return code  # 非标准 Kotlin 文件

    # 收集已有 import
    existing_imports = set(
        line.strip() for line in lines if line.startswith("import")
    )

    # 过滤需要新增的 import
    new_imports = [
        imp for imp in COMMON_COMPOSE_IMPORTS
        if imp not in existing_imports
    ]

    if not new_imports:
        return code

    # 找 import 插入位置（package 后）
    insert_index = package_index + 1

    while insert_index < len(lines) and lines[insert_index].startswith("import"):
        insert_index += 1

    # 插入
    new_lines = (
            lines[:insert_index]
            + new_imports
            + lines[insert_index:]
    )

    return "\n".join(new_lines)










def add_import(code: str, import_line: str):
    if import_line in code:
        return code

    lines = code.split("\n")

    for i, line in enumerate(lines):
        if line.startswith("package"):
            insert_idx = i + 1
            break
    else:
        insert_idx = 0

    lines.insert(insert_idx, import_line)

    return "\n".join(lines)












def create_compose_main_activity(app_config: AppConfig):
    path = app_config.project_dir / \
           "app/src/main/java" / \
           app_config.namespace.replace(".", "/") / \
           "MainActivity.kt"

    path.parent.mkdir(parents=True, exist_ok=True)

    code = f"""
package {app_config.namespace}

import android.os.Bundle
import androidx.activity.ComponentActivity
import androidx.activity.compose.setContent

class MainActivity : ComponentActivity() {{
    override fun onCreate(savedInstanceState: Bundle?) {{
        super.onCreate(savedInstanceState)

        setContent {{
            AppNavHost()
        }}
    }}
}}
"""
    path.write_text(code.strip(), encoding="utf-8")


def normalize_route_name(name: str) -> str:
    return re.sub(r"[^a-z0-9]", "", str(name).lower())


def screen_name_to_function_name(name: str) -> str:
    words = re.split(r"[^A-Za-z0-9]+", str(name))
    return "".join(word[:1].upper() + word[1:] for word in words if word) + "Screen"


def discover_compose_screens(files: list, base_package: str) -> dict:
    """从生成文件中发现 screen_name -> composable 函数信息。"""
    discovered = {}
    for item in files:
        if not isinstance(item, dict) or not str(item.get("path", "")).endswith(".kt"):
            continue

        content = item.get("content", "")
        package_match = re.search(r"^\s*package\s+([\w.]+)", content, flags=re.MULTILINE)
        package_name = package_match.group(1) if package_match else base_package

        for class_match in re.finditer(r"\b(object|class)\s+(\w+Screen)\b", content):
            declaration_type = class_match.group(1)
            class_name = class_match.group(2)
            key = normalize_route_name(class_name[:-len("Screen")])
            content_match = re.search(r"@Composable[\s\S]*?fun\s+Content\s*\(([^)]*)\)", content)
            params = content_match.group(1) if content_match else ""
            if declaration_type == "object":
                call_target = class_name
            else:
                call_target = f"{class_name}()"
            discovered[key] = {
                "function": class_name,
                "package": package_name,
                "call": f"{call_target}.Content(navController)" if "navController" in params else f"{call_target}.Content()",
            }

        for match in re.finditer(r"@Composable[\s\S]*?fun\s+(\w+)\s*\(", content):
            function_name = match.group(1)
            if not function_name.endswith("Screen"):
                continue
            key = normalize_route_name(function_name[:-len("Screen")])
            opening = content.index("(", match.start())
            closing = _compose_vm_close(_compose_vm_mask(content), opening)
            params = content[opening + 1:closing]
            required = []
            for param in _compose_vm_arguments(content, opening, closing):
                if "=" not in _compose_vm_mask(param):
                    required.append(param.split(":", 1)[0].strip())
            discovered[key] = {
                "requiredParameters": required,
                "function": function_name,
                "package": package_name,
                "call": f"{function_name}(navController)" if "navController" in params else f"{function_name}()",
            }
    return discovered


def resolve_compose_screen(screen_name: str, discovered: dict, base_package: str) -> dict:
    key = normalize_route_name(screen_name)
    if key in discovered:
        return discovered[key]
    function_name = screen_name_to_function_name(screen_name)
    return {
        "function": function_name,
        "package": base_package,
        "call": f"{function_name}(navController)",
    }


def hoist_compose_semantics_resources(code: str, *, source_path=None, diagnostics=None) -> str:
    """Hoist safely; leave incomplete generated source for compiler repair."""
    try:
        return _hoist_compose_semantics_resources(code)
    except KotlinDelimiterError as error:
        diagnostic = {
            "stage": "compose_semantics_resources", "status": "deferred",
            "file": str(source_path) if source_path else None,
            "line": error.line, "column": error.column,
            "delimiter": error.delimiter, "reason": str(error),
            "nextStep": "compile_and_repair_generated_source",
        }
        if diagnostics is not None:
            diagnostics.append(diagnostic)
        log(f"⚠️ semantics 资源提升已延后: file={source_path or '<unknown>'} "
            f"line={error.line} column={error.column} delimiter={error.delimiter}; "
            "保留代码，交由后续编译诊断与修复", logging.WARNING)
        return code


def _hoist_compose_semantics_resources(code: str) -> str:
    """Resolve static accessibility resources in block-bodied composables."""
    masked = _compose_vm_mask(code)
    functions = []
    for match in re.finditer(r"@Composable\s+(?:private\s+|internal\s+)?fun\s+\w+\s*\(", masked):
        closing = _compose_vm_close(masked, masked.index("(", match.start()))
        opening = closing + 1
        while opening < len(masked) and masked[opening].isspace():
            opening += 1
        if opening < len(masked) and masked[opening] == ':':
            while opening < len(masked) and masked[opening] not in '{=\n':
                opening += 1
            while opening < len(masked) and masked[opening].isspace():
                opening += 1
        # Expression bodies must not capture a later function's first brace.
        if opening < len(masked) and masked[opening] == '{':
            functions.append((opening, _compose_vm_close(masked, opening)))
    edits, declarations = [], {}
    for match in re.finditer(r"\.semantics(?:\([^{}]*\))?\s*\{", masked):
        opening = masked.index("{", match.start())
        closing = _compose_vm_close(masked, opening)
        owner = next(((start, end) for start, end in functions if start < opening < closing < end), None)
        if owner is None:
            continue
        for resource in re.finditer(r"\bstringResource\(R\.string\.\w+\)", masked[opening:closing]):
            expression = resource.group()
            key = (owner[0], expression)
            if key not in declarations:
                number = len(declarations) + 1
                while re.search(rf"\bsemanticResource{number}\b", code) or f"semanticResource{number}" in declarations.values():
                    number += 1
                declarations[key] = f"semanticResource{number}"
            edits.append((opening + resource.start(), opening + resource.end(), declarations[key]))
    for (opening, expression), name in declarations.items():
        edits.append((opening + 1, opening + 1, f"\n    val {name} = {expression}\n"))
    for start, end, replacement in sorted(edits, reverse=True):
        code = code[:start] + replacement + code[end:]
    return code


class ComposeNavigationContractError(ValueError):
    """A generated navigation graph cannot be called by the application host."""


def existing_compose_navigation_entry(files: list, app_config, diagnostics=None) -> Optional[str]:
    """Reuse an unambiguous complete generated graph with supported inputs."""
    candidates = []
    canonical = []
    for item in files:
        code = str(item.get("content") or "")
        if not str(item.get("path", "")).endswith(".kt"):
            continue
        masked = _compose_vm_mask(code)
        if not re.search(r'\bNavHost\s*\(', masked):
            continue
        for match in re.finditer(r"@Composable\s+(?:(?:public|internal)\s+)?fun\s+(\w+)\s*\(", masked):
            name = match[1]
            if name.endswith("Screen"):
                continue
            opening = masked.index("(", match.start())
            closing = _compose_vm_close(masked, opening)
            block = re.match(r'\s*(?::\s*(?:kotlin\.)?Unit\s*)?(\{)', masked[closing + 1:])
            if not block:
                continue
            body = closing + 1 + block.start(1)
            if not re.search(r'\bNavHost\s*\(', masked[body:_compose_vm_close(masked, body)]):
                continue
            arguments = []
            supported = True
            missing = []
            for param in _compose_vm_arguments(code, opening, closing):
                if "=" in _compose_vm_mask(param):
                    continue
                if re.fullmatch(r"localConfig\s*:\s*LocalConfig", param):
                    config_import = re.search(r"(?m)^import\s+([\w.]+\.LocalConfig)\s*$", code)
                    if not config_import:
                        supported = False
                        break
                    from .interaction_inputs import read_interaction_local_config
                    values = read_interaction_local_config(app_config.design_dir, appid=app_config.appid,
                                                           required_country_dial_code=True)
                    literal = json.dumps(values["countryDialCode"])
                    arguments.append(f"localConfig = {config_import[1]}(countryDialCode = {literal})")
                elif re.fullmatch(r"onExit\s*:\s*\(\)\s*->\s*Unit", param):
                    arguments.append("onExit = { activity?.finish() }")
                else:
                    supported = False
                    missing.append(param.split(':', 1)[0].strip())
            if supported:
                call = f"{_compose_vm_package(code)}.{name}({', '.join(arguments)})"
                (canonical if name == 'AppNavHost' else candidates).append(call)
            elif diagnostics is not None:
                diagnostics.append(f"{_compose_vm_package(code)}.{name} requires host inputs {missing}")
    # An explicitly generated AppNavHost is the public entry; other graphs can
    # be its internal implementation and must not create competing hosts.
    if canonical:
        if len(canonical) != 1:
            raise ComposeNavigationContractError("Multiple callable AppNavHost entries; generate one public application entry")
        return canonical[0]
    if len(candidates) > 1:
        raise ComposeNavigationContractError("Multiple complete Compose navigation entries; select one explicitly")
    return candidates[0] if candidates else None


def validate_compose_navigation_inputs(app_config, navigation, files):
    """Preflight the same host contract used by disk generation, without writes."""
    diagnostics = []
    entry = existing_compose_navigation_entry(files, app_config, diagnostics)
    if entry:
        return entry
    discovered = discover_compose_screens(files, app_config.namespace)
    names = list(dict.fromkeys([navigation.get('start_screen')] +
        [r.get('to') for r in navigation.get('routes', []) if isinstance(r, dict)]))
    for screen in filter(None, names):
        info = resolve_compose_screen(screen, discovered, app_config.namespace)
        missing = [name for name in info.get('requiredParameters', [])
                   if name not in {'navController', 'viewModel', 'vm'}]
        if missing:
            detail = '; '.join(diagnostics)
            raise ComposeNavigationContractError(
                f"Screen {screen} requires callbacks/inputs {missing}; generate a complete navigation entry instead of dropping them" +
                (f". Existing graph rejected: {detail}" if detail else '') +
                ". Supply one callable @Composable AppNavHost() with a complete NavHost graph; "
                "preserve required screen callbacks and provide host-owned inputs explicitly. "
                "Do not add empty callback defaults, fake success, or guess session/consent state.")
    if diagnostics:
        raise ComposeNavigationContractError('Existing navigation graph has unresolved host inputs: ' + '; '.join(diagnostics))
    return None


def validate_compose_screen_contracts_preserved(previous, current, namespace):
    """Navigation repair may wire callbacks, never remove required screen inputs."""
    before = discover_compose_screens(previous, namespace)
    after = discover_compose_screens(current, namespace)
    for key, info in before.items():
        required = set(info.get('requiredParameters', []))
        if not required:
            continue
        missing = required - set(after.get(key, {}).get('requiredParameters', []))
        if missing:
            raise ComposeNavigationContractError(
                f"Navigation repair removed or defaulted required inputs of {info['function']}: {sorted(missing)}; preserve its original contract")


def create_compose_nav_host(app_config: AppConfig, navigation: dict, files: list = None):
    """生成导航代码"""
    entry = validate_compose_navigation_inputs(app_config, navigation, files or [])
    if entry:
        if entry == f'{app_config.namespace}.AppNavHost()':
            # Generated sources are already written by the builder. Rewriting
            # this entry as a wrapper would replace its graph with recursion.
            return
        target = app_config.project_dir / "app/src/main/java" / package_to_path(app_config.namespace) / "AppNavHost.kt"
        if target.is_file() and re.search(r'\bNavHost\s*\(', _compose_vm_mask(target.read_text(encoding='utf-8'))):
            # Keep a generated graph stored in AppNavHost.kt; the no-argument
            # host adapter must live in another file, including Kotlin overloads.
            target = target.with_name('GeneratedAppNavHost.kt')
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(f"""package {app_config.namespace}
import android.app.Activity
import android.content.ContextWrapper
import androidx.compose.runtime.Composable
import androidx.compose.ui.platform.LocalContext

@Composable
fun AppNavHost() {{
    var context = LocalContext.current
    while (context is ContextWrapper && context !is Activity) {{ context = context.baseContext }}
    val activity = context as? Activity
    {entry}
}}
""", encoding="utf-8")
        return
    start = navigation["start_screen"]
    routes = navigation["routes"]
    files = files or []
    discovered = discover_compose_screens(files, app_config.namespace)

    used_screens = []
    seen_screens = set()
    for screen_name in [start] + [r.get("to") for r in routes if isinstance(r, dict)]:
        if not screen_name or screen_name in seen_screens:
            continue
        seen_screens.add(screen_name)
        used_screens.append(screen_name)

    screen_defs = {
        screen: resolve_compose_screen(screen, discovered, app_config.namespace)
        for screen in used_screens
    }

    import_lines = []
    for info in screen_defs.values():
        if info["package"] != app_config.namespace:
            import_lines.append(f'import {info["package"]}.{info["function"]}')
    imports = "\n".join(sorted(set(import_lines)))

    route_defs = ""
    for screen_name in used_screens:
        if screen_name == start:
            continue
        target = screen_defs[screen_name]
        route_defs += f'''
composable("{screen_name}") {{
                {target["call"]}
            }}
'''
    start_target = screen_defs[start]
    code = f"""
package {app_config.namespace}

import androidx.compose.runtime.Composable
import androidx.navigation.compose.*
{imports}

@Composable
fun AppNavHost() {{
    val navController = rememberNavController()

    NavHost(navController, startDestination = "{start}") {{
        composable("{start}") {{
            {start_target["call"]}
        }}
        {route_defs}
    }}
}}
"""
    nav_host_file_path = app_config.project_dir / "app/src/main/java" / package_to_path(
        app_config.namespace)
    if not nav_host_file_path.exists():
        nav_host_file_path.mkdir(parents=True, exist_ok=True)
    (nav_host_file_path / "AppNavHost.kt").write_text(code, encoding="utf-8")


def fix_compose_error_codes(files: list) -> list:
    """修复Compose编译错误"""
    log("🧹 修复Compose代码错误...")
    # Referenced bitmaps and generated vectors are real native resources; preserve their use.
    files = apply_compose_material3_fix(files)
    files = apply_compose_common_imports(files)
    files = apply_compose_safety_fixes(files)
    for file in files:
        if file.get("path", "").endswith(".kt"):
            file["content"] = normalize_compose_single_line_input_layout(file["content"])
    return files


def normalize_compose_splash_layout(code: str, *, is_splash=False, issues=None) -> str:
    """Expand only a proven logo-only splash root; never resize the mark itself.

    Conservative recovery: Box with a literal Modifier and exactly one direct
    visual child. Scaffold/insets, multiple visuals and caller constraints need
    semantic review, not guessed geometry. Lifecycle code remains byte-identical.
    """
    if not is_splash:
        return code
    issues = issues if issues is not None else []
    masked = _compose_vm_mask(code)
    candidates = list(re.finditer(r'\b(Box)\s*\(', masked))
    try:
        stack = []
        for character in masked:
            if character in '({[':
                stack.append(character)
            elif character in ')}]':
                if not stack or {'(': ')', '{': '}', '[': ']'}[stack.pop()] != character:
                    raise ValueError('malformed delimiters')
        if stack:
            raise ValueError('malformed delimiters')
        if len(candidates) != 1 or re.search(r'\b(?:Scaffold|Column|Row|Surface|BoxWithConstraints)\s*\(', masked):
            raise ValueError('root ownership/insets or multiple containers unresolved')
        match = candidates[0]
        end = _compose_vm_close(masked, match.end() - 1)
        body = end + 1
        while body < len(masked) and masked[body].isspace():
            body += 1
        if masked[body] != '{':
            raise ValueError('root body unresolved')
        close = _compose_vm_close(masked, body)
        child = re.match(r'\s*(\w+)\s*\(', masked[body + 1:close])
        if not child or not (child[1] in {'Image', 'Icon'} or re.search(r'logo|brand.*mark', child[1], re.I)):
            raise ValueError('logo-only child unresolved')
        child_end = _compose_vm_close(masked, body + 1 + child.end() - 1)
        child_args = masked[body + 1 + child.end():child_end]
        if re.search(r'\.(?:offset|absoluteOffset|padding|align|fillMaxSize|fillMaxHeight|fillMaxWidth|weight)\s*\(|ContentScale\.(?:FillBounds|Crop|FillHeight|FillWidth)|\bmodifier\s*=\s*(?!Modifier\b)\w+', child_args):
            raise ValueError('logo sizing/alignment or aspect ratio unresolved')
        if masked[child_end + 1:close].strip():
            raise ValueError('additional visual children or dynamic body')
        args = masked[match.end():end]
        modifier = re.search(r'\bmodifier\s*=\s*Modifier\b', args)
        if not modifier:
            raise ValueError('caller-owned or absent modifier')
        # Only decoration and already-full sizing; no offset/padding/size/weight.
        cursor = match.end() + modifier.end()
        while cursor < end:
            method = re.match(r'\s*\.\s*(\w+)\s*\(', masked[cursor:end])
            if not method:
                break
            stop = _compose_vm_close(masked, cursor + method.end() - 1)
            if method[1] not in {'background', 'fillMaxSize'} or (method[1] == 'fillMaxSize' and masked[cursor + method.end():stop].strip()):
                raise ValueError('caller bounds/insets or dynamic sizing')
            cursor = stop + 1
        tail = masked[cursor:end].strip()
        if tail and not re.fullmatch(r',\s*contentAlignment\s*=\s*Alignment\.\w+\s*,?', tail):
            raise ValueError('root arguments unresolved')
        edits = []
        if not re.search(r'\.fillMaxSize\s*\(', masked[match.end():cursor]):
            at = match.end() + modifier.end()
            edits.append((at, at, '.fillMaxSize()'))
        alignment = re.search(r'contentAlignment\s*=\s*Alignment\.\w+', masked[match.end():end])
        if alignment:
            edits.append((match.end() + alignment.start(), match.end() + alignment.end(), 'contentAlignment = Alignment.Center'))
        else:
            edits.append((end, end, ', contentAlignment = Alignment.Center'))
        for left, right, text in sorted(reversed(edits), key=lambda edit: (edit[0], edit[1]), reverse=True):
            code = code[:left] + text + code[right:]
        code = add_kotlin_import_if_missing(code, 'import androidx.compose.foundation.layout.fillMaxSize')
        return add_kotlin_import_if_missing(code, 'import androidx.compose.ui.Alignment')
    except (ValueError, IndexError, TypeError):
        issues.append({'platform': 'compose', 'reason': 'splash root/logo ownership or caller constraints unresolved'})
        return code


def normalize_compose_single_line_input_layout(code: str) -> str:
    """Keep native single-line fields content-height; preserve Row width weights.

    Only repair direct Material text-field calls with explicit singleLine=true
    and a literal Modifier chain. Caller-owned modifiers and multiline editors
    are not inferred or rewritten.
    """
    masked = _compose_vm_mask(code)
    # Layout recovery must not abort generation ahead of syntax/compiler repair.
    stack = []
    for char in masked:
        if char in '({[':
            stack.append(char)
        elif char in ')}]':
            if not stack or {'(': ')', '{': '}', '[': ']'}[stack.pop()] != char:
                return code
    if stack:
        return code
    containers = []
    for match in re.finditer(r'\b(Column|Row|Box)\s*\(', masked):
        end = _compose_vm_close(masked, match.end() - 1)
        body = end + 1
        while body < len(masked) and masked[body].isspace():
            body += 1
        if body < len(masked) and masked[body] == '{':
            containers.append((body, _compose_vm_close(masked, body), match[1]))
    edits = []
    for match in re.finditer(r'\b(?:OutlinedTextField|TextField|BasicTextField)\s*\(', masked):
        start = match.end() - 1
        end = _compose_vm_close(masked, start)
        # Locate top-level named arguments without inspecting nested callbacks.
        arguments = []
        last = start + 1
        i = last
        while i < end:
            if masked[i] in '({[':
                i = _compose_vm_close(masked, i) + 1
                continue
            if masked[i] == ',':
                arguments.append((last, i))
                last = i + 1
            i += 1
        arguments.append((last, end))
        if not any(re.fullmatch(r'\s*singleLine\s*=\s*true\s*', masked[a:b]) for a, b in arguments):
            continue
        enclosing = [item for item in containers if item[0] < start < item[1]]
        axis = max(enclosing, default=(0, 0, ''), key=lambda item: item[0])[2]
        for a, b in arguments:
            arg = masked[a:b]
            literal = re.match(r'\s*modifier\s*=\s*Modifier\b', arg)
            if not literal:
                continue
            # Restrict to a complete fluent chain, not branches or modifier aliases.
            calls = []
            cursor = a + literal.end()
            while cursor < b:
                method = re.match(r'\s*\.\s*(\w+)\s*\(', masked[cursor:b])
                if not method:
                    break
                close = _compose_vm_close(masked, cursor + method.end() - 1)
                calls.append((cursor, close + 1, method[1]))
                cursor = close + 1
            if masked[cursor:b].strip():
                continue
            for left, right, name in calls:
                if name == 'fillMaxSize':
                    edits.append((left, right, code[left:right].replace('fillMaxSize', 'fillMaxWidth', 1)))
                elif name == 'fillMaxHeight' or (name == 'weight' and axis == 'Column'):
                    edits.append((left, right, ''))
    for start, end, replacement in sorted(edits, reverse=True):
        code = code[:start] + replacement + code[end:]
    if any(replacement for _, _, replacement in edits):
        code = add_kotlin_import_if_missing(code, 'import androidx.compose.foundation.layout.fillMaxWidth')
    return code


def add_kotlin_import_if_missing(code: str, import_line: str) -> str:
    """在 package 后补充 Kotlin import，避免重复插入。"""
    if import_line in code:
        return code
    package_match = re.search(r"^package\s+[^\n]+\n", code, flags=re.MULTILINE)
    if package_match:
        return code[:package_match.end()] + import_line + "\n" + code[package_match.end():]
    return import_line + "\n" + code






def apply_compose_common_imports(files: list) -> list:
    for f in files:
        path = f.get("path", "")

        if not path.endswith(".kt"):
            continue

        if "@Composable" not in f["content"]:
            continue

        try:
            f["content"] = add_compose_common_imports(f["content"])
        except Exception as e:
            log(f"⚠️ import 注入失败: {path}, {e}", logging.WARNING)

    return files






def apply_compose_material3_fix(files: list) -> list:
    """批量修复警告性API注解头"""
    for f in files:
        if not f["path"].endswith(".kt"):
            continue

        content = f.get("content", "")

        if "TopAppBar" in content:
            f["content"] = fix_compose_material3_optin(content)

    return files


EXPERIMENTAL_APIS = [
    "TopAppBar",
    "CenterAlignedTopAppBar",
    "SmallTopAppBar",
    "MediumTopAppBar",
    "LargeTopAppBar",
]


def fix_compose_material3_optin(code: str) -> str:
    """给“使用了 experimental API 的 Composable 函数”添加 @OptIn"""

    pattern = r"@Composable[\s\S]*?fun\s+\w+\s*\([\s\S]*?\)\s*\{"
    matches = list(re.finditer(pattern, code))

    offset = 0

    for match in matches:
        start = match.start() + offset
        brace_start = code.find("{", match.end() - 1 - offset)
        if brace_start < 0:
            continue

        count = 0
        end = brace_start

        for i in range(brace_start, len(code)):
            if code[i] == "{":
                count += 1
            elif code[i] == "}":
                count -= 1
                if count == 0:
                    end = i
                    break

        func_code = code[start:end + 1]

        # 判断是否用到experimental API
        if not any(api in func_code for api in EXPERIMENTAL_APIS):
            continue

        # 向前找最多5行，已足够覆盖注解区域
        lookback = code[max(0, start - 200):start]
        if "ExperimentalMaterial3Api" in lookback:
            # AI已输出注解，不需要修复
            continue

        # 插入 OptIn
        optin = "@OptIn(ExperimentalMaterial3Api::class)\n"
        code = code[:start] + optin + code[start:]
        offset += len(optin)

    return code


def apply_compose_safety_fixes(files: list) -> list:
    """移除常见的 Compose 不兼容代码片段。"""
    for f in files:
        if not f["path"].endswith(".kt"):
            continue

        content = f["content"]

        content = fix_compose_textfield_colors(content)
        content = fix_compose_mutable_state_usage(content)
        content = fix_compose_auth_field_optional_args(content)
        content = content.replace("import androidx.compose.foundation.layout.weight\n", "")

        f["content"] = content

    return files


def ensure_compose_screen_scrollable(code: str, function_name: str) -> str:
    """确保指定 Compose Screen 主布局可滚动，避免小屏无法点击底部按钮。"""
    function_name = str(function_name or "").strip()
    if not function_name or f"fun {function_name}(" not in code:
        return code
    code = add_kotlin_import_if_missing(code, "import androidx.compose.foundation.rememberScrollState")
    code = add_kotlin_import_if_missing(code, "import androidx.compose.foundation.verticalScroll")
    code = code.replace("Spacer(Modifier.weight(1f))", "Spacer(Modifier.height(32.dp))")
    code = code.replace("Spacer(modifier = Modifier.weight(1f))", "Spacer(modifier = Modifier.height(32.dp))")
    if "verticalScroll(rememberScrollState())" in code:
        return code

    function_start = code.find(f"fun {function_name}(")
    if function_start < 0:
        return code
    column_match = re.search(r"Column\(\s*Modifier", code[function_start:])
    if not column_match:
        return code
    column_start = function_start + column_match.start()
    paren_start = code.find("(", column_start)
    paren_end = _find_matching_delimiter(code, paren_start, "(", ")")
    if paren_start < 0 or paren_end < 0:
        return code
    args = code[paren_start + 1:paren_end]
    if "verticalScroll(" in args:
        return code
    modifier_match = re.search(r"Modifier[\s\S]*", args)
    if not modifier_match:
        return code
    insert_at = paren_start + 1 + modifier_match.end()
    return code[:insert_at] + ".verticalScroll(rememberScrollState())" + code[insert_at:]


def _find_matching_delimiter(text: str, start: int, open_char: str, close_char: str) -> int:
    """查找匹配分隔符位置。"""
    if start < 0 or start >= len(text) or text[start] != open_char:
        return -1
    depth = 0
    in_string = False
    escaped = False
    for index in range(start, len(text)):
        char = text[index]
        if in_string:
            if escaped:
                escaped = False
            elif char == "\\":
                escaped = True
            elif char == '"':
                in_string = False
            continue
        if char == '"':
            in_string = True
        elif char == open_char:
            depth += 1
        elif char == close_char:
            depth -= 1
            if depth == 0:
                return index
    return -1


def fix_compose_mutable_state_usage(code: str) -> str:
    """修复 AI 常见的 mutableStateOf 委托 import 与直接赋值问题。"""
    if "mutableStateOf" not in code:
        return code

    if re.search(r"\bby\s+mutableStateOf\s*\(", code):
        code = add_kotlin_import_if_missing(code, "import androidx.compose.runtime.mutableStateOf")
        code = add_kotlin_import_if_missing(code, "import androidx.compose.runtime.getValue")
        code = add_kotlin_import_if_missing(code, "import androidx.compose.runtime.setValue")

    state_names = set(re.findall(
        r"^[ \t]*(?:public\s+)?(?:private\s+)?val\s+([A-Za-z_][A-Za-z0-9_]*)\s*=\s*mutableStateOf\s*\(",
        code,
        flags=re.MULTILINE,
    ))
    if not state_names:
        return code

    for name in sorted(state_names):
        code = re.sub(
            rf"(^[ \t]*)(?<![.\w]){re.escape(name)}\s*=\s*([^\n]+)",
            lambda match: match.group(0) if match.group(2).lstrip().startswith("mutableStateOf(") else f"{match.group(1)}{name}.value = {match.group(2)}",
            code,
            flags=re.MULTILINE,
        )
    return code


def fix_compose_auth_field_optional_args(code: str) -> str:
    """修复 AuthField 可选参数被 AI 按位置传递导致的参数错位。"""
    return re.sub(
        r'(AuthField\([^\n]*?,\s*)true\s*,\s*([A-Za-z_][A-Za-z0-9_]*)\s*,\s*\{',
        r'\1isPassword = true, passwordVisible = \2, trailingIcon = {',
        code,
    )


def fix_compose_textfield_colors(code: str) -> str:
    """移除不兼容的 TextField colors 配置"""

    keyword = "colors = TextFieldDefaults."

    while True:
        start = code.find(keyword)
        if start == -1:
            break

        # 找到第一个 (
        paren_start = code.find("(", start)
        if paren_start == -1:
            break

        # 括号计数
        count = 0
        end = paren_start

        for i in range(paren_start, len(code)):
            if code[i] == "(":
                count += 1
            elif code[i] == ")":
                count -= 1

                if count == 0:
                    end = i
                    break

        # 吃掉后面的逗号和空白
        while end + 1 < len(code) and code[end + 1] in " \n\r\t,":
            end += 1

        # 删除整个块
        code = code[:start] + code[end + 1:]

    # 最后做语法清理
    code = cleanup_kotlin_syntax(code)

    return code




def strip_android_code_root(code_path: str) -> str:
    """去掉 AI 可能返回的 Android 源码根目录前缀。"""
    normalized = str(code_path or "").replace("\\", "/").lstrip("/")
    for prefix in ("app/src/main/java/", "src/main/java/"):
        if normalized.startswith(prefix):
            return normalized[len(prefix):]
    return normalized


def declared_package_path(code: str) -> str:
    """从 Kotlin/Java 源码 package 声明推导文件目录。"""
    match = re.search(r"^\s*package\s+([A-Za-z_][A-Za-z0-9_]*(?:\.[A-Za-z_][A-Za-z0-9_]*)*)", code, re.MULTILINE)
    return match.group(1).replace(".", "/") if match else ""


def resolve_android_code_path(app_config: AppConfig, code_path: str, code: str) -> Path:
    """根据 package 声明修正 Kotlin/Java 写入路径，防止丢失基础包路径。"""
    stripped_path = strip_android_code_root(code_path)
    package_path = declared_package_path(code)
    if package_path:
        stripped_path = f"{package_path}/{Path(stripped_path).name}"
    return app_config.project_dir / "app/src/main/java" / stripped_path


def fix_compose_column_scope_receiver(code: str) -> str:
    """修正 AI 偶发把 Column composable 当作 receiver 类型的问题。"""
    if "@Composable Column.() -> Unit" not in code:
        return code
    code = code.replace("@Composable Column.() -> Unit", "@Composable ColumnScope.() -> Unit")
    if "import androidx.compose.foundation.layout.ColumnScope" not in code:
        code = add_import(code, "import androidx.compose.foundation.layout.ColumnScope")
    return code


def write_android_files(app_config: AppConfig, files: list):
    """批量写入文件"""
    for f in files:
        if type(f) == dict:
            code_path = f["path"]
            code = clean_markdown(f["content"])
            if code_path == "ui_binding_manifest.json":
                path = app_config.app_output_dir / code_path
                path.parent.mkdir(parents=True, exist_ok=True)
                path.write_text(code, encoding="utf-8")
                continue
            if code_path.endswith((".kt", ".java")):
                code = fix_compose_column_scope_receiver(code)
            if code_path.startswith("res/") and not code_path.endswith(".kt") and not code_path.endswith(".java"):
                # 资源文件
                path = app_config.project_dir / "app/src/main" / code_path
            else:
                path = resolve_android_code_path(app_config, code_path, code)
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text(code, encoding="utf-8")
        elif type(f) == list:
            write_android_files(app_config, f)


def _compose_vm_mask(text):
    """Blank Kotlin literals/comments, including nested templates/comments."""
    length = len(text)

    def comment_end(start):
        if text.startswith('//', start):
            end = text.find('\n', start + 2)
            return length if end < 0 else end
        depth, pos = 1, start + 2
        while pos < length:
            if text.startswith('/*', pos):
                depth += 1
                pos += 2
            elif text.startswith('*/', pos):
                depth -= 1
                pos += 2
                if not depth:
                    return pos
            else:
                pos += 1
        return length

    def template_end(start):
        depth, pos = 1, start + 1
        while pos < length:
            if text.startswith(('//', '/*'), pos):
                pos = comment_end(pos)
            elif text[pos] in ('"', "'"):
                pos = literal_end(pos)
            elif text[pos] == '`':
                end = text.find('`', pos + 1)
                pos = length if end < 0 else end + 1
            else:
                depth += (text[pos] == '{') - (text[pos] == '}')
                pos += 1
                if not depth:
                    return pos
        return length

    def literal_end(start):
        raw = text.startswith('"""', start)
        quote = '"""' if raw else text[start]
        pos = start + len(quote)
        while pos < length:
            if not raw and text[pos] == '\\':
                pos += 2
            elif quote != "'" and text.startswith('${', pos):
                pos = template_end(pos + 1)
            elif text.startswith(quote, pos):
                return pos + len(quote)
            else:
                pos += 1
        return length

    masked, pos = list(text), 0
    while pos < length:
        if text.startswith(('//', '/*'), pos):
            end = comment_end(pos)
        elif text[pos] in ('"', "'"):
            end = literal_end(pos)
        else:
            pos += 1
            continue
        for index in range(pos, min(end, length)):
            if text[index] not in '\r\n':
                masked[index] = ' '
        pos = end
    return ''.join(masked)


class KotlinDelimiterError(ValueError):
    """A located parse failure; callers may defer optional source rewrites."""
    def __init__(self, masked, start):
        self.line = masked.count('\n', 0, start) + 1
        self.column = start - masked.rfind('\n', 0, start)
        self.delimiter = masked[start]
        super().__init__(f'Unbalanced Kotlin delimiter {self.delimiter!r} '
                         f'at line {self.line}, column {self.column}')


def _compose_vm_close(masked, start):
    pairs = {'(': ')', '{': '}', '[': ']'}
    opening = masked[start]
    closing = pairs[opening]
    depth = 0
    for i in range(start, len(masked)):
        if masked[i] == opening:
            depth += 1
        elif masked[i] == closing:
            depth -= 1
            if not depth:
                return i
    raise KotlinDelimiterError(masked, start)


def _compose_vm_package(text):
    match = re.search(r'^\s*package\s+([\w.]+)', text, re.M)
    if not match:
        raise ValueError('Kotlin file has no package')
    return match[1]


def _compose_vm_members(text):
    masked = _compose_vm_mask(text)
    declaration = re.search(r'\bclass\s+AppViewModel\b', masked)
    if not declaration:
        raise ValueError('Missing AppViewModel class')
    start = masked.index('{', declaration.end())
    end = _compose_vm_close(masked, start)
    body = text[start + 1:end]
    body_mask = masked[start + 1:end]
    depth = 0
    depths = []
    for char in body_mask:
        depths.append(depth)
        depth += (char == '{') - (char == '}')
    pattern = r'^[ \t]*(?:(?:private|public|internal|protected|override|open|final|suspend|inline|tailrec|lateinit|const)\s+)*(val|var|fun)\s+(\w+)'
    declarations = [m for m in re.finditer(pattern, body_mask, re.M) if depths[m.start()] == 0]
    if not declarations:
        raise ValueError('AppViewModel has no supported members')
    members = {}
    for index, match in enumerate(declarations):
        name = match[2]
        if name in members:
            raise ValueError(f'Overloaded AppViewModel member {name} is not supported')
        stop = declarations[index + 1].start() if index + 1 < len(declarations) else len(body)
        members[name] = {'kind': match[1], 'code': body[match.start():stop].rstrip()}
    # init/companion/nested declarations cannot be silently copied into one member.
    for match in re.finditer(r'^\s*(?:init\b|companion\s+object\b|(?:data\s+|sealed\s+)?class\b|object\b)', body_mask, re.M):
        if depths[match.start()] == 0:
            raise ValueError('Unsupported AppViewModel initializer/nested class')
    return members


def _compose_vm_closure(names, members):
    result = set(names)
    while True:
        dependencies = set()
        for name in result:
            dependencies.update(re.findall(r'\b\w+\b', _compose_vm_mask(members[name]['code'])))
        expanded = result | (dependencies & members.keys())
        if expanded == result:
            return result
        result = expanded


def _compose_vm_arguments(text, start, end):
    masked = _compose_vm_mask(text)
    parts = []
    last = start + 1
    i = last
    while i < end:
        if masked[i] in '({[':
            i = _compose_vm_close(masked, i) + 1
            continue
        if masked[i] == ',':
            parts.append(text[last:i].strip())
            last = i + 1
        i += 1
    if text[last:end].strip():
        parts.append(text[last:end].strip())
    return parts


def _compose_vm_import(text, qualified):
    line = f'import {qualified}'
    if re.search(r'^\s*' + re.escape(line) + r'\s*$', text, re.M):
        return text
    package = re.search(r'^\s*package\s+[\w.]+[^\n]*', text, re.M)
    return text[:package.end()] + '\n' + line + text[package.end():]


def normalize_compose_screen_viewmodels(project_dir):
    """Split legacy screen state, fix NavHosts, and return changed path metadata.

    Raises ValueError on unsupported/ambiguous Kotlin before writing. Does not
    touch Gradle or credentials. Calling twice is safe. Shared mutable state is
    stored in AppSharedScreenState so auth/KYC flow drafts are not disconnected.
    """
    project = Path(project_dir)
    paths = sorted({p for source in ('java', 'kotlin')
                    for p in (project / 'app/src/main' / source).rglob('*.kt')})
    originals = {p: p.read_text(encoding='utf-8') for p in paths}
    pending = dict(originals)
    reports = []
    for legacy, source in originals.items():
        if legacy.name != 'AppViewModel.kt' or not re.search(r'\bclass\s+AppViewModel\b', _compose_vm_mask(source)):
            continue
        package = _compose_vm_package(source)
        members = _compose_vm_members(source)
        screens = []
        for path, content in originals.items():
            if not re.search(r'\bAppViewModel\b', _compose_vm_mask(content)) or '@Composable' not in content:
                continue
            masked = _compose_vm_mask(content)
            for function in re.finditer(r'\bfun\s+(\w+Screen)\s*\(', masked):
                opening = masked.index('(', function.start())
                closing = _compose_vm_close(masked, opening)
                params = _compose_vm_arguments(content, opening, closing)
                vm_params = [(i, re.match(r'\s*(\w+)\s*:\s*AppViewModel\b', param)) for i, param in enumerate(params)]
                vm_params = [(i, m) for i, m in vm_params if m]
                if not vm_params:
                    continue
                if len(vm_params) != 1:
                    raise ValueError(f'Ambiguous ViewModel parameters: {path}')
                index, vm_param = vm_params[0]
                alias = vm_param[1]
                body_open = masked.find('{', closing)
                if body_open < 0:
                    raise ValueError(f'Screen has no block body: {path}')
                body_end = _compose_vm_close(masked, body_open)
                body = masked[body_open:body_end + 1]
                refs = set(re.findall(r'\b' + re.escape(alias) + r'\s*(?:\.|::)\s*(\w+)', body))
                missing = refs - members.keys()
                if missing:
                    raise ValueError(f'{path.name}: unknown AppViewModel members {sorted(missing)}')
                screens.append({'path': path, 'function': function[1], 'alias': alias,
                                'parameterIndex': index, 'members': _compose_vm_closure(refs, members),
                                'class': function[1][:-6] + 'ViewModel', 'package': _compose_vm_package(content)})
        if not screens:
            continue
        counts = {name: sum(name in screen['members'] for screen in screens) for name in members}
        # Only explicit authentication flow state is shared. Same-name layout
        # controls (e.g. repaymentPlanExpanded) belong to each destination.
        shared = {name for name, count in counts.items()
                  if count > 1 and name in {'mobile'} and members[name]['kind'] != 'fun'}
        shared_closure = _compose_vm_closure(shared, members) if shared else set()
        imports = '\n'.join(re.findall(r'^\s*import\s+[^\n]+', source, re.M))
        if shared:
            shared_code = '\n\n'.join(re.sub(r'\b(?:private|protected)\s+', '', members[name]['code'])
                                        for name in members if name in shared_closure)
            pending[legacy.with_name('AppSharedScreenState.kt')] = (
                f'package {package}\n{imports}\n\n'
                '// Shared backing state for cross-screen flow drafts.\n'
                f'object AppSharedScreenState {{\n{shared_code}\n}}\n')
        for screen in screens:
            vm_path = screen['path'].with_name(screen['class'] + '.kt')
            if vm_path in originals:
                raise ValueError(f'Refusing to overwrite existing per-screen ViewModel: {vm_path}')
            chunks = []
            for name, member in members.items():
                if name not in screen['members']:
                    continue
                if name in shared:
                    if member['kind'] == 'var':
                        typed = re.match(r'\s*(?:(?:private|public|internal|protected)\s+)*var\s+' + re.escape(name) + r'\s*:\s*([^=\n]+)', member['code'])
                        if not typed:
                            raise ValueError(f'Shared var {name} needs an explicit Kotlin type')
                        chunks.append(f'    var {name}: {typed[1].strip()}\n        get() = AppSharedScreenState.{name}\n        set(value) {{ AppSharedScreenState.{name} = value }}')
                    else:
                        chunks.append(f'    val {name} get() = AppSharedScreenState.{name}')
                else:
                    chunks.append(member['code'])
            vm_source = f'package {screen["package"]}\n{imports}\n'
            if shared:
                vm_source = _compose_vm_import(vm_source, package + '.AppSharedScreenState')
            vm_source += f'\nclass {screen["class"]} : ViewModel() {{\n' + '\n\n'.join(chunks) + '\n}\n'
            pending[vm_path] = vm_source
            content = pending[screen['path']]
            content = re.sub(r'\b' + re.escape(screen['alias']) + r'\s*:\s*AppViewModel\b', screen['alias'] + ': ' + screen['class'], content)
            # Screen files expose one public entry; preserve other imports.
            if not re.search(r'\bAppViewModel\b', _compose_vm_mask(re.sub(r'^\s*import[^\n]+', '', content, flags=re.M))):
                content = re.sub(r'^\s*import\s+' + re.escape(package) + r'\.AppViewModel\s*\n', '', content, flags=re.M)
            pending[screen['path']] = content
            reports.append(screen)
        other_consumers = [text for path, text in pending.items() if path != legacy
                           and re.search(r'\bAppViewModel\b', _compose_vm_mask(re.sub(r'^\s*import[^\n]+', '', text, flags=re.M)))]
        if not other_consumers:
            pending[legacy] = f'package {package}\n\n// Legacy universal ViewModel replaced by per-screen ViewModels.\n'
    # Discover current signatures independently of legacy state splitting.
    # Freshly generated page ViewModels also require deterministic NavHost wiring.
    discovered = {screen['function']: screen for screen in reports}
    for path, source in pending.items():
        if '@Composable' not in source:
            continue
        masked = _compose_vm_mask(source)
        for function in re.finditer(r'\bfun\s+(\w+Screen)\s*\(', masked):
            opening = masked.index('(', function.start())
            closing = _compose_vm_close(masked, opening)
            params = _compose_vm_arguments(source, opening, closing)
            for index, param in enumerate(params):
                vm = re.match(r'\s*(\w+)\s*:\s*((?:\w+\.)*\w*ViewModel)\b', param)
                if vm and function[1] not in discovered:
                    discovered[function[1]] = {'function': function[1], 'alias': vm[1],
                                              'parameterIndex': index, 'class': vm[2],
                                              'package': _compose_vm_package(source), 'members': set()}
    # Patch calls in both deterministic root NavHost and LLM navigation NavHost.
    for path, content in list(pending.items()):
        if 'NavHost(' not in content or not re.search(r'\bcomposable\s*\(', content):
            continue
        edits = []
        masked = _compose_vm_mask(content)
        for screen in discovered.values():
            for call in re.finditer(r'\b' + re.escape(screen['function']) + r'\s*\(', masked):
                if re.search(r'\bfun\s*$', masked[max(0, call.start() - 15):call.start()]):
                    continue
                opening = masked.index('(', call.start())
                closing = _compose_vm_close(masked, opening)
                args = _compose_vm_arguments(content, opening, closing)
                named = screen['alias'] + ' = viewModel()'
                existing = next((i for i, arg in enumerate(args) if re.match(re.escape(screen['alias']) + r'\s*=', arg)), None)
                if existing is not None:
                    continue  # Preserve caller-supplied factories and lifecycle owners.
                elif len(args) > screen['parameterIndex'] and all('=' not in _compose_vm_mask(arg) for arg in args[:screen['parameterIndex'] + 1]):
                    continue  # An explicit positional ViewModel was already supplied.
                else:
                    args.append(named)
                edits.append((opening + 1, closing, ', '.join(args)))
        for start, end, replacement in sorted(edits, reverse=True):
            content = content[:start] + replacement + content[end:]
        if edits:
            content = re.sub(r'^\s*val\s+\w+\s*:\s*AppViewModel\s*=\s*viewModel\(\)\s*\n', '', content, flags=re.M)
            content = re.sub(r'^\s*import\s+[\w.]+\.AppViewModel\s*\n', '', content, flags=re.M)
            content = _compose_vm_import(content, 'androidx.lifecycle.viewmodel.compose.viewModel')
            pending[path] = content
    changed = []
    for path, content in pending.items():
        if originals.get(path) != content:
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text(content, encoding='utf-8')
            changed.append(str(path))
    return {'normalizedScreens': len(reports), 'changedFiles': changed,
            'screens': [{'screen': s['function'], 'viewModel': s['package'] + '.' + s['class'],
                         'members': sorted(s['members'])} for s in reports]}


# Deterministic Kotlin/Compose compile-repair compatibility adapters.
def add_kotlin_import(code: str, import_line: str) -> str:
    """给 Kotlin 文件添加 import，保持幂等。"""
    if import_line in code:
        return code
    lines = code.splitlines()
    insert_index = 0
    for index, line in enumerate(lines):
        if line.startswith("import "):
            insert_index = index + 1
    if insert_index == 0:
        for index, line in enumerate(lines):
            if line.startswith("package "):
                insert_index = index + 1
                break
    lines.insert(insert_index, import_line)
    return "\n".join(lines) + ("\n" if code.endswith("\n") else "")



def fix_kotlin_mutable_state_usage(code: str) -> str:
    """修复集成阶段可能引入的 mutableStateOf 委托 import 与直接赋值问题。"""
    if "mutableStateOf" not in code:
        return code
    code = add_kotlin_import(code, "import androidx.compose.runtime.mutableStateOf")
    if re.search(r"\bby\s+mutableStateOf\s*\(", code):
        code = add_kotlin_import(code, "import androidx.compose.runtime.getValue")
        code = add_kotlin_import(code, "import androidx.compose.runtime.setValue")

    state_names = set(re.findall(
        r"^[ \t]*(?:public\s+)?(?:private\s+)?val\s+([A-Za-z_][A-Za-z0-9_]*)\s*=\s*mutableStateOf\s*\(",
        code,
        flags=re.MULTILINE,
    ))
    for name in sorted(state_names):
        code = re.sub(
            rf"(^[ \t]*)(?<![.\w]){re.escape(name)}\s*=\s*([^\n]+)",
            lambda match: match.group(0)
            if match.group(2).lstrip().startswith("mutableStateOf(")
            else f"{match.group(1)}{name}.value = {match.group(2)}",
            code,
            flags=re.MULTILINE,
        )
    return code



def fix_compose_auth_field_optional_args(code: str) -> str:
    """修复 AuthField 可选参数按位置传递导致的参数错位。"""
    code = re.sub(
        r'(AuthField\([^\n]*?,\s*)true\s*,\s*([A-Za-z_][A-Za-z0-9_]*)\s*,\s*\{',
        r'\1isPassword = true, passwordVisible = \2, trailingIcon = {',
        code,
    )
    # AppField(value, onValueChange, label, placeholder, true, visible)
    # 实际签名为 AppField(value, onValueChange, label, modifier, placeholder, isPassword, passwordVisible)。
    code = re.sub(
        r'''AppField\(\s*([^,\n]+),\s*([^,\n]+),\s*("(?:[^"\\]|\\.)*")\s*,\s*("(?:[^"\\]|\\.)*")\s*,\s*true\s*,\s*([^\n,)]+)\s*\)''',
        r'''AppField(\1, \2, \3, placeholder = \4, isPassword = true, passwordVisible = \5)''',
        code,
    )
    return code



def fix_broken_positional_button_onclick_strings(code: str) -> str:
    """修复上游 APP 代码中把按钮文案和 onClick 写进同一字符串的语法错误。"""
    button_calls = (
        "GreenPrimaryButton",
        "PrimaryPillButton",
        "PrimaryActionButton",
        "PrimaryButton",
        "PillAction",
    )
    pattern = r'''\b(''' + "|".join(map(re.escape, button_calls)) + r''')\(\s*"([^"\n]*?),\s*onClick\s*='''
    return re.sub(pattern, lambda match: f'{match.group(1)}("{match.group(2)}", onClick =', code)



def fix_missing_common_viewmodel_fields(code: str) -> str:
    """补齐绑定和列表分页常用的 AppViewModel 字段，避免引用不存在属性。"""
    if "class AppViewModel" not in code:
        return code
    insertions = []
    required_fields = {
        "pageNo": '    var pageNo by mutableStateOf(1)',
        "pageSize": '    var pageSize by mutableStateOf(20)',
    }
    for field, declaration in required_fields.items():
        if not re.search(rf"\b(?:var|val)\s+{re.escape(field)}\b", code):
            insertions.append(declaration)
    if not insertions:
        return code
    anchor_match = re.search(r"^[ \t]*var\s+toDate\b[^\n]*$", code, flags=re.MULTILINE)
    if not anchor_match:
        anchor_match = re.search(r"^[ \t]*var\s+fromDate\b[^\n]*$", code, flags=re.MULTILINE)
    if not anchor_match:
        anchor_match = re.search(r"^[ \t]*class\s+AppViewModel\b[^\{]*\{", code, flags=re.MULTILINE)
    if not anchor_match:
        return code
    insert_at = code.find("\n", anchor_match.end())
    if insert_at < 0:
        insert_at = anchor_match.end()
    snippet = "\n" + "\n".join(insertions)
    return code[:insert_at] + snippet + code[insert_at:]



def fix_direct_register_sms_code_reference(code: str) -> str:
    """修复旧 Confirm 按钮直接读取不存在 viewModel.smsCode 的问题。"""
    return code.replace("smsCode = viewModel.smsCode", "smsCode = viewModel.otp")



def fix_compose_modifier_chain_misplacement(code: str) -> str:
    """修复把 clickable 误写进 weight/padding 参数里的 Compose Modifier 链。"""
    code = re.sub(
        r"\.weight\(\s*([0-9.]+f?)\.clickable\s*\{([^{}]*)\}\s*\)",
        lambda match: f".weight({match.group(1)}).clickable {{{match.group(2)}}}",
        code,
    )
    code = re.sub(
        r"\.padding\(\s*vertical\s*=\s*([0-9.]+\.dp)\.clickable\s*\{([^{}]*)\}\s*\)",
        lambda match: f".padding(vertical = {match.group(1)}).clickable {{{match.group(2)}}}",
        code,
    )
    code = re.sub(
        r"\.padding\(\s*horizontal\s*=\s*([0-9.]+\.dp)\.clickable\s*\{([^{}]*)\}\s*\)",
        lambda match: f".padding(horizontal = {match.group(1)}).clickable {{{match.group(2)}}}",
        code,
    )
    return code



def kotlin_local_state_value_expr(code: str, key: str) -> Optional[str]:
    """识别 Screen 内通过 remember 定义的本地状态变量。"""
    aliases = {
        "otpCode": ["otpCode", "otp"],
        "mobile": ["mobile"],
        "password": ["password"],
        "confirmPassword": ["confirmPassword", "rePassword"],
        "captcha": ["captcha"],
    }.get(key, [key])
    for candidate in aliases:
        if re.search(rf"\b(?:var|val)\s+{re.escape(candidate)}\s+by\s+remember\s*\{{", code):
            return candidate
    return None



def apply_kotlin_generated_source_safety_fixes(project_dir: Path) -> List[str]:
    """对集成输出中的 Kotlin 源码做非业务性的编译安全清理。"""
    changed = []
    roots = [project_dir / "app/src/main/java", project_dir / "app/src/main/kotlin"]
    for root in roots:
        if not root.exists():
            continue
        for path in root.rglob("*.kt"):
            code = path.read_text(encoding="utf-8", errors="ignore")
            updated = code.replace("import androidx.compose.foundation.layout.weight\n", "")
            updated = updated.replace(
                "import androidx.compose.ui.text.input.KeyboardOptions\n",
                "import androidx.compose.foundation.text.KeyboardOptions\n",
            )
            updated = fix_kotlin_mutable_state_usage(updated)
            updated = fix_compose_auth_field_optional_args(updated)
            updated = fix_compose_modifier_chain_misplacement(updated)
            updated = updated.replace("@Composable Column.() -> Unit", "@Composable ColumnScope.() -> Unit")
            if updated != code and "ColumnScope" in updated and "import androidx.compose.foundation.layout.ColumnScope" not in updated:
                updated = add_kotlin_import(updated, "import androidx.compose.foundation.layout.ColumnScope")
            if updated != code:
                path.write_text(updated, encoding="utf-8")
                changed.append(str(path))
    return changed


def kotlin_source_roots(project_dir: Path) -> List[Path]:
    """返回 Android/Kotlin 源码根目录。"""
    return [root for root in [project_dir / "app/src/main/java", project_dir / "app/src/main/kotlin"] if root.exists()]



def iter_kotlin_files(project_dir: Path):
    """遍历项目 Kotlin 文件。"""
    for root in kotlin_source_roots(project_dir):
        yield from root.rglob("*.kt")



def infer_routes_import(project_dir: Path, package_name: Optional[str], object_name: str) -> Optional[str]:
    """根据现有文件推断 Routes/AppRoutes import。"""
    if package_name:
        candidate = project_dir / "app/src/main/java" / package_to_path(f"{package_name}.navigation.{object_name}")
        if candidate.with_suffix(".kt").exists():
            return f"import {package_name}.navigation.{object_name}"
    for root in kotlin_source_roots(project_dir):
        for path in root.rglob(f"{object_name}.kt"):
            code = path.read_text(encoding="utf-8", errors="ignore")
            match = re.search(r"^\s*package\s+([\w.]+)", code, flags=re.MULTILINE)
            if match:
                return f"import {match.group(1)}.{object_name}"
    return f"import {package_name}.navigation.{object_name}" if package_name else None



def fix_common_kotlin_imports(code: str, project_dir: Path, package_name: Optional[str]) -> str:
    """Level 1：修复 Compose/Android 常见缺失或错误 import。"""
    updated = code.replace(
        "import androidx.compose.ui.text.input.KeyboardOptions\n",
        "import androidx.compose.foundation.text.KeyboardOptions\n",
    )
    symbol_imports = {
        "KeyboardOptions": "import androidx.compose.foundation.text.KeyboardOptions",
        "KeyboardType": "import androidx.compose.ui.text.input.KeyboardType",
        "PasswordVisualTransformation": "import androidx.compose.ui.text.input.PasswordVisualTransformation",
        "VisualTransformation": "import androidx.compose.ui.text.input.VisualTransformation",
        "FontWeight": "import androidx.compose.ui.text.font.FontWeight",
        "TextAlign": "import androidx.compose.ui.text.style.TextAlign",
        "AnnotatedString": "import androidx.compose.ui.text.AnnotatedString",
        "SpanStyle": "import androidx.compose.ui.text.SpanStyle",
        "TextDecoration": "import androidx.compose.ui.text.style.TextDecoration",
        "Composable": "import androidx.compose.runtime.Composable",
        "remember": "import androidx.compose.runtime.remember",
        "mutableStateOf": "import androidx.compose.runtime.mutableStateOf",
        "getValue": "import androidx.compose.runtime.getValue",
        "setValue": "import androidx.compose.runtime.setValue",
        "LaunchedEffect": "import androidx.compose.runtime.LaunchedEffect",
        "LocalContext": "import androidx.compose.ui.platform.LocalContext",
        "Toast": "import android.widget.Toast",
        "NavController": "import androidx.navigation.NavController",
        "Uri": "import android.net.Uri",
    }
    for symbol, import_line in symbol_imports.items():
        if re.search(rf"\b{re.escape(symbol)}\b", updated) and import_line not in updated:
            updated = add_kotlin_import(updated, import_line)
    for object_name in ["AppRoutes", "Routes"]:
        if re.search(rf"\b{object_name}\.", updated) and f"import {object_name}" not in updated:
            import_line = infer_routes_import(project_dir, package_name, object_name)
            if import_line and import_line not in updated:
                updated = add_kotlin_import(updated, import_line)
    if "AppBindingFlowStore" in updated and package_name:
        updated = add_kotlin_import(updated, f"import {package_name}.integration.api.AppBindingFlowStore")
    if "AppBindingPersistentStore" in updated and package_name:
        updated = add_kotlin_import(updated, f"import {package_name}.integration.api.AppBindingPersistentStore")
    if "bindingMessage(" in updated and package_name:
        updated = add_kotlin_import(updated, f"import {package_name}.integration.api.bindingMessage")
    if "booleanValue(" in updated and package_name:
        updated = add_kotlin_import(updated, f"import {package_name}.integration.api.booleanValue")
    if "stringValue(" in updated and package_name:
        updated = add_kotlin_import(updated, f"import {package_name}.integration.api.stringValue")
    return updated



def local_state_identifier(code: str, key: str) -> Optional[str]:
    """根据字段名找页面本地状态变量。"""
    return kotlin_local_state_value_expr(code, key)



def flow_store_expr(key: str) -> str:
    """生成 flow store 字符串读取表达式。"""
    return f'AppBindingFlowStore.string("{escape_kotlin_string(key)}")'



def model_field_fallback_expr(code: str, field: str) -> str:
    """Level 2：当生成代码误用不存在的 viewModel 字段时，回退到本地状态或 flow。"""
    aliases = {
        "otp": "otpCode",
        "otpCode": "otpCode",
        "mobile": "mobile",
        "password": "password",
        "confirmPassword": "confirmPassword",
        "rePassword": "confirmPassword",
        "captcha": "captcha",
        "captchaRequired": "captchaRequired",
        "captchaImageBytes": "captchaImageBytes",
        "captchaRefreshRequest": "captchaRefreshRequest",
        "resendCountdown": "resendCountdown",
        "countdownSeconds": "countdownSeconds",
        "seconds": "countdownSeconds",
    }
    key = aliases.get(field, field)
    local = local_state_identifier(code, key)
    if local:
        return local
    if re.search(rf"\b(?:var|val)\s+{re.escape(field)}\b", code):
        return field
    if field in {"captchaRequired"}:
        return "false"
    if field in {"captchaImageBytes"}:
        return "null"
    if field in {"captchaRefreshRequest", "resendCountdown", "countdownSeconds", "seconds"}:
        return "0"
    return flow_store_expr(key)



def variable_declared_in_kotlin(code: str, name: str) -> bool:
    """判断 Kotlin 文件中是否声明了变量/参数。"""
    return bool(re.search(rf"\b(?:val|var)\s+{re.escape(name)}\b|\b{re.escape(name)}\s*:", code))



def fix_missing_model_alias_access(code: str, alias: str) -> Tuple[str, bool]:
    """Level 2：将不存在的 viewModel/vm 访问改成本地状态或 flow。"""
    if f"{alias}." not in code or variable_declared_in_kotlin(code, alias):
        return code, False
    original = code
    method_replacements = {
        "resetCountdown": "Unit",
        "enableAgree": "Unit",
        "onPermissionContentLoaded": "Unit",
        "clearCaptcha": 'captcha = ""' if "captcha" in code else "Unit",
        "requestCaptchaRefresh": 'captchaRefreshRequest += 1; captcha = ""' if "captchaRefreshRequest" in code else "Unit",
        "requireCaptcha": 'captchaRequired = true; captchaRefreshRequest += 1; captcha = ""' if "captchaRequired" in code else "Unit",
    }
    for method, replacement in method_replacements.items():
        code = re.sub(rf"\b{re.escape(alias)}\.{method}\s*\([^)]*\)", replacement, code)
    code = re.sub(
        rf"\b{re.escape(alias)}\.onCaptchaLoaded\s*\(([^)]*)\)",
        lambda match: f"captchaImageBytes = {match.group(1)}" if "captchaImageBytes" in code else "Unit",
        code,
    )
    code = re.sub(
        rf"\b{re.escape(alias)}\.([A-Za-z_][A-Za-z0-9_]*)\b",
        lambda match: model_field_fallback_expr(code, match.group(1)),
        code,
    )
    if "AppBindingFlowStore.string" in code:
        # import 会在外层 common import 修复里补齐。
        pass
    return code, code != original



def fix_unresolved_model_aliases(code: str) -> Tuple[str, bool]:
    """Level 2：修复常见不存在 ViewModel 别名。"""
    original = code
    for alias in ["viewModel", "vm"]:
        code, _ = fix_missing_model_alias_access(code, alias)
    return code, code != original



def fix_direct_screen_calls_missing_route_args(code: str) -> Tuple[str, bool]:
    """Level 2：给直接调用 Screen 的常见路由参数补 flow fallback。"""
    original = code
    replacements = {
        "LoginByOtpScreen": 'LoginByOtpScreen(navController, mobile = AppBindingFlowStore.string("mobile"))',
        "LoginByPasswordScreen": 'LoginByPasswordScreen(navController, mobile = AppBindingFlowStore.string("mobile"))',
        "RegisterScreen": 'RegisterScreen(navController, mobile = AppBindingFlowStore.string("mobile"))',
        "ResetPasswordOtpScreen": 'ResetPasswordOtpScreen(navController, mobile = AppBindingFlowStore.string("mobile"))',
        "RegisterSetPasswordScreen": 'RegisterSetPasswordScreen(navController, mobile = AppBindingFlowStore.string("mobile"), smsCode = AppBindingFlowStore.string("smsCode"))',
        "ResetPasswordNewPasswordScreen": 'ResetPasswordNewPasswordScreen(navController, mobile = AppBindingFlowStore.string("mobile"), smsCode = AppBindingFlowStore.string("smsCode"))',
    }
    for function_name, replacement in replacements.items():
        code = re.sub(rf"\b{function_name}\s*\(\s*navController\s*\)", replacement, code)
    return code, code != original



def fix_missing_captcha_state_in_viewmodel(code: str) -> Tuple[str, bool]:
    """Level 2：补齐验证码相关方法依赖的 captcha 状态字段。"""
    if "class " not in code or "ViewModel" not in code or "captcha =" not in code:
        return code, False
    if re.search(r"\b(?:var|val)\s+captcha\b|\b_captcha\b", code):
        return code, False
    insert_after_match = None
    for pattern in [r"^[ \t]*var\s+password\b[^\n]*$", r"^[ \t]*var\s+otp\b[^\n]*$", r"^[ \t]*var\s+mobile\b[^\n]*$"]:
        matches = list(re.finditer(pattern, code, flags=re.MULTILINE))
        if matches:
            insert_after_match = matches[-1]
            break
    snippet = '    var captcha by mutableStateOf("")\n'
    if insert_after_match:
        line_end = code.find("\n", insert_after_match.end())
        if line_end < 0:
            line_end = insert_after_match.end()
        return code[:line_end + 1] + snippet + code[line_end + 1:], True
    class_open = code.find("{")
    if class_open >= 0:
        return code[:class_open + 1] + "\n" + snippet + code[class_open + 1:], True
    return code, False



def apply_level1_build_fixes(project_dir: Path, package_name: Optional[str]) -> List[Dict[str, Any]]:
    """Level 1：确定性通用修复，主要处理导包和明显语法安全问题。"""
    fixes: List[Dict[str, Any]] = []
    for changed_path in apply_kotlin_generated_source_safety_fixes(project_dir):
        fixes.append({"level": 1, "file": changed_path, "category": "kotlin_safety", "description": "applied Kotlin source safety fixes"})
    for path in iter_kotlin_files(project_dir):
        code = path.read_text(encoding="utf-8", errors="ignore")
        from .common_utils import normalize_kotlin_sdk_logging_references
        updated = normalize_kotlin_sdk_logging_references(code) if path.name in {"SdkApiClient.kt", "NetworkUtils.kt"} else code
        if path.name == "SdkApiClient.kt":
            from .common_utils import normalize_kotlin_sdk_request_headers_contract
            updated = normalize_kotlin_sdk_request_headers_contract(updated)
        updated = hoist_compose_semantics_resources(updated)
        updated = fix_common_kotlin_imports(updated, project_dir, package_name)
        updated = fix_broken_positional_button_onclick_strings(updated)
        updated = fix_missing_common_viewmodel_fields(updated)
        updated = fix_direct_register_sms_code_reference(updated)
        updated = fix_kotlin_mutable_state_usage(updated)
        updated = fix_compose_auth_field_optional_args(updated)
        updated = fix_compose_modifier_chain_misplacement(updated)
        if updated != code:
            path.write_text(updated, encoding="utf-8")
            fixes.append({"level": 1, "file": str(path), "category": "common_imports", "description": "fixed common missing/wrong imports and state delegates"})
    return fixes



def apply_level2_build_fixes(project_dir: Path, package_name: Optional[str], errors: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
    """Level 2：项目感知修复，处理本地 state、route 参数和 Screen 调用。"""
    fixes: List[Dict[str, Any]] = []
    candidate_files = {Path(error["file"]) for error in errors if str(error.get("file") or "").endswith(".kt")}
    if not candidate_files:
        candidate_files = set(iter_kotlin_files(project_dir))
    for path in candidate_files:
        if not path.exists() or path.suffix != ".kt":
            continue
        code = path.read_text(encoding="utf-8", errors="ignore")
        updated = code
        updated, changed_alias = fix_unresolved_model_aliases(updated)
        updated, changed_screen_call = fix_direct_screen_calls_missing_route_args(updated)
        updated, changed_captcha_state = fix_missing_captcha_state_in_viewmodel(updated)
        before_common_project_fixes = updated
        updated = fix_broken_positional_button_onclick_strings(updated)
        updated = fix_missing_common_viewmodel_fields(updated)
        updated = fix_direct_register_sms_code_reference(updated)
        changed_common_project_fixes = updated != before_common_project_fixes
        updated = hoist_compose_semantics_resources(updated)
        updated = fix_common_kotlin_imports(updated, project_dir, package_name)
        updated = fix_kotlin_mutable_state_usage(updated)
        updated = fix_compose_auth_field_optional_args(updated)
        updated = fix_compose_modifier_chain_misplacement(updated)
        if updated != code:
            path.write_text(updated, encoding="utf-8")
            categories = []
            if changed_alias:
                categories.append("missing_view_model_alias")
            if changed_screen_call:
                categories.append("screen_route_args")
            if changed_captcha_state:
                categories.append("missing_captcha_state")
            if changed_common_project_fixes:
                categories.append("common_project_fixes")
            fixes.append({
                "level": 2,
                "file": str(path),
                "category": ",".join(categories) or "project_aware_fix",
                "description": "fixed project-aware local state or route issues",
            })
    return fixes
