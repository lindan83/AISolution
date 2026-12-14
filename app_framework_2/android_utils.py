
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
import shutil
import subprocess
from pathlib import Path
from typing import Dict, List, Optional, Tuple, Union

from .common_utils import package_to_path, snake_case_to_camel_case, camel_case_to_snake_case, clear_folder
from .app_config import AppConfig
from .log_utils import log


def create_android_project_skeleton(app_config: AppConfig):
    """创建android项目骨架"""
    # 清空目录
    app_root = app_config.project_dir
    if app_root.exists():
        clear_folder(app_root)

    if not app_root.exists():
        app_root.mkdir(parents=True, exist_ok=True)

    # Gradle wrapper
    template = Path(__file__).resolve().parent / "template"
    gradle = template / app_config.platform / "gradle"
    shutil.copytree(gradle, app_root / "gradle", dirs_exist_ok=True)

    # settings.gradle.kts
    settings_gradle_content = (template / "settings.gradle.kts").read_text(encoding="utf-8")
    settings_gradle_content = settings_gradle_content.replace("{APP_NAME}", app_config.appname)
    (app_root / "settings.gradle.kts").write_text(settings_gradle_content, encoding="utf-8")

    # 根build.gradle.kts
    shutil.copy(template / "project_build.gradle.kts", app_root / "build.gradle.kts")

    # gradle.properties
    shutil.copy(template / "gradle.properties", app_root / "gradle.properties")

    # gradlew
    shutil.copy(template / "gradlew", app_root / "gradlew")
    shutil.copy(template / "gradlew.bat", app_root / "gradlew.bat")

    # root .gitignore
    shutil.copy(template / "project_gitignore", app_root / ".gitignore")

    # module build.gradle.kts
    module_build_gradle_content = (template / app_config.platform / "module_build.gradle.kts").read_text(
        encoding="utf-8")
    module_build_gradle_content = module_build_gradle_content.replace("{PACKAGE_NAME}", app_config.packagename).replace("{NAMESPACE}", app_config.namespace)
    app_path = app_root / "app"
    if not app_path.exists():
        app_path.mkdir(parents=True, exist_ok=True)
    (app_path / "build.gradle.kts").write_text(module_build_gradle_content, encoding="utf-8")

    # proguard-rules.pro
    shutil.copy(template / "proguard-rules.pro", app_root / "app" / "proguard-rules.pro")

    # module .gitignore
    shutil.copy(template / "module_gitignore", app_root / "app" / ".gitignore")


def android_source_language(app_config):
    """Explicit utility language remains supported; UI entry fixes it to Kotlin."""
    return 'java' if getattr(app_config, 'language', 'kotlin') == 'java' else 'kotlin'


def generate_android_code_prompt(app_config: AppConfig, screens: list, features, navigation) -> str:
    """Android View代码生成器提示词"""
    platform_prompt = app_config.platform_description
    screens_str = json.dumps(screens, indent=2, ensure_ascii=False)
    prompt = f"""
You are a professional Android developer.

You MUST generate code for EACH screen in the screens array.

Rules:
- The number of generated pages MUST equal screens.length
- Each standalone screen MUST map to exactly ONE registered Activity
- DO NOT skip any screen
- DO NOT merge screens
- DO NOT summarize

{platform_prompt}

App:
{app_config.description}

IMPORTANT:
- Use the provided UI structure EXACTLY
- Apply styles (padding, margin, alignment)
- DO NOT simplify UI
- Preserve layout hierarchy

RESPONSIVE VISUAL REFERENCE RULES (CRITICAL):
- screenSize, safeArea, bounds, relativeBounds, layoutIntent, visualRole are visual references extracted from screenshots.
- Use these fields to infer responsive intent: order, grouping, alignment, width ratio, bottom-pinned actions, and approximate spacing.
- If original design screenshots are attached, treat screenshots as the visual authority and use JSON only as structured guidance.
- NEVER translate screenshot bounds directly into absolute pixel/dp coordinates.
- Prefer ConstraintLayout constraints, match_parent/wrap_content, guideline/chain/bias, margins, and weights instead of absolute positioning.
- Native ordinary single-line EditText/AppCompatEditText/TextInputEditText keeps wrap_content height; singleLine/inputType controls text, not layout allocation. Never use match_parent height, vertical LinearLayout weight, or ConstraintLayout 0dp vertical stretch for it.
- Preserve horizontal width weights, explicit valid min/max/fixed caller sizes, multiline editors and input/event semantics. Keep remaining-height allocation on screen containers/spacers, not ordinary inputs.
- For bottom actions, constrain to parent bottom with margins or use a vertical chain/spacer; do not hardcode a fixed top/y coordinate.
- For titles/subtitles, do NOT insert manual "\n" line breaks just because the screenshot wrapped text; let TextView wrap naturally from width constraints.
- Preserve explicit line breaks only when the page description says the newline is required.
- Use bounds only to choose relative constraints such as "full-width input with horizontal margins", "centered logo", or "primary button near bottom".
- If a page description or layout requirement says the main content must support vertical scrolling, use ScrollView/NestedScrollView so bottom actions remain reachable on small phones. Avoid relying on fixed heights that can push bottom buttons off-screen.

SPLASH VIEWPORT CONTRACT (CRITICAL):
- Only for a semantic startup/splash page with a primary brand logo, never non-splash logos in login, headers or About pages: the screen root and logo container must occupy the full available app viewport and the logo itself must be centered on both axes.
- Use match_parent width/height on the splash root/container and FrameLayout layout_gravity=center on its logo, or four parent constraints with centered bias. Center gravity in a wrap-content root is NOT viewport centering.
- Preserve compact logo dimensions and aspect ratio with ImageView fitCenter/centerInside; never fitXY or stretch all images to screen size. Expand the enclosing container instead.
- Paint background over the host viewport, respect existing window insets once, and keep additional loading/text independent of the logo center. Do not use screenshot coordinates; preserve navigation, session and lifecycle logic.

VISIBLE TEXT RULES (CRITICAL):
- Only render text that is visible in the design screenshot or explicitly described as user-facing copy.
- Never render generator instructions, API binding hints, business notes, or scope text as UI text.
- Never render phrases like "No backend integration is implemented", "UI skeleton", or "TODO" as visible user-facing content.
- If a screen's real content will be loaded from state/API later, bind the TextView to the state value; do not add a long fake/default paragraph.

PAGE STATE OWNERSHIP (MVVM REQUIRED):
- Do not use a universal AppViewModel, AppController or AppNotifier for unrelated pages.
- Each logical screen owns only its fields and event methods; visual states of the same screen share that screen model.
- Explicit session/configuration and cross-page flow drafts live in separate stores; matching field names do not imply shared state.
- Activity and Fragment obtain their own XxxViewModel with the appropriate by viewModels() API; never use activityViewModels() for unrelated page state. Observe with the correct lifecycle owner.
- Navigation passes only explicit route/flow data, not a universal ViewModel instance.

ROUTE NAMING CONTRACT:
- Kotlin const val and Java static final route constants use UPPER_SNAKE_CASE (LOGIN_BY_OTP); classes use UpperCamelCase and route-builder functions use lowerCamelCase.
- Route string values are stable identifiers; never change route values when normalizing symbol names. Update declarations and every reference together.

GLOBAL RULE (CRITICAL):
- Each screen_name MUST generate EXACTLY ONE screen
- NEVER duplicate screens
- NEVER split states into multiple screens

----------------------------------------
GENERATE FORMAT (CRITICAL)
----------------------------------------

You MUST generate:

1. XML layout file
2. Kotlin Activity or Fragment
3. ViewModel (if needed)

----------------------------------------
DO NOT GENERATE
----------------------------------------

- AndroidManifest.xml
- build.gradle
- drawable resources
- mipmap resources
- API SDK files
- Network client files
- Retrofit / OkHttp / HTTP service code
- Repository or data source code that calls backend APIs
- Business API implementation code

----------------------------------------
APP BUILDER SCOPE (CRITICAL)
----------------------------------------

- This script only generates the APP UI framework, navigation, and UI state skeleton.
- Backend API SDK code is generated separately by api_sdk_generator.py.
- API binding code is generated separately by app_modules_integration_2.
- DO NOT create ApiClient, ApiService, NetworkModule, Retrofit service interfaces, OkHttp clients, repositories, or API request code.
- If a screen needs backend data, leave a ViewModel TODO/state placeholder only; do not implement the network call here.
- If a UI event depends on backend/business binding hints, DO NOT infer business decisions or navigation from input length/state.
- For backend-dependent buttons, do not generate fake logic like `if (mobile.length ...) navigate(...)`; use a minimal no-op/state-only click handler that app_modules_integration_2 can replace later.
- Direct navigation is allowed only for purely local navigation explicitly visible in the UI, such as Back, Help, Forgot password, Password Login, or static menu entries.

----------------------------------------
STRICT FILE STRUCTURE RULES (MUST FOLLOW)
----------------------------------------

1. ONE CLASS PER FILE
- Each Kotlin file MUST contain exactly ONE class

2. FILE NAMING RULE:
- File name MUST match class name

Example:
HomeActivity → HomeActivity.kt  
HomeViewModel → HomeViewModel.kt  

3. XML NAMING RULE:

- activity_home.xml
- fragment_home.xml

----------------------------------------
PACKAGE RULE (CRITICAL)
----------------------------------------

- Package MUST match file path exactly

Example:

File:
feature/home/HomeActivity.kt

Package MUST be:
package {app_config.namespace}.feature.home

----------------------------------------
LAYOUT RULES (XML)
----------------------------------------

- Use ONLY:
  - ConstraintLayout (preferred)
  - LinearLayout
  - FrameLayout

- Every view MUST have:
  - layout_width
  - layout_height

----------------------------------------
CONSTRAINTLAYOUT RULES (STRICT)
----------------------------------------

- EVERY view MUST have constraints
- DO NOT leave unconstrained views

----------------------------------------
TEXT INPUT RULES
----------------------------------------

- Use EditText or TextInputLayout
- DO NOT invent attributes

----------------------------------------
PASSWORD FIELD RULES
----------------------------------------

- Use:
  android:inputType="textPassword"

----------------------------------------
IMAGE HANDLING RULES (STRICT)
----------------------------------------

1. DO NOT use:
   - @drawable/*
   - @mipmap/*
   - ImageView with src
   - Glide / Coil / Picasso

2. Replace ALL images with placeholders:

USE:

<View
    android:layout_width="match_parent"
    android:layout_height="180dp"
    android:background="#E5E7EB"/>
    
----------------------------------------
COLOR / RESOURCE RULE (CRITICAL)
----------------------------------------

- DO NOT use any resource references:
  - R.color.*
  - R.drawable.*
  - R.string.*

- ALL colors MUST be hardcoded:

VALID:
Color.parseColor("#4A7AFF")

INVALID:
ContextCompat.getColor(context, R.color.xxx)

----------------------------------------

----------------------------------------
XML TEXT ESCAPING RULES (CRITICAL)
----------------------------------------

- XML attribute values MUST NOT contain raw special characters

FORBIDDEN characters:
- <
- >
- &
- "

You MUST escape them:

<  → &lt;
>  → &gt;
&  → &amp;
"  → &quot;

EXAMPLES:

WRONG:
android:text="<"

CORRECT:
android:text="&lt;"

WRONG:
android:text="A & B"

CORRECT:
android:text="A &amp; B"

----------------------------------------
SAFE TEXT RULE (IMPORTANT)
----------------------------------------

- Avoid special symbols when possible
- Prefer words instead:

Use:
"Back", "Next", "More"

Instead of:
"<", ">", "&"

----------------------------------------
ACTIVITY / FRAGMENT RULES
----------------------------------------

- Use Activity or Fragment
- MUST use ViewBinding
- DO NOT use findViewById

VALID:

binding = ActivityMainBinding.inflate(layoutInflater)
setContentView(binding.root)

----------------------------------------
VIEWMODEL RULES
----------------------------------------

- Use androidx.lifecycle.ViewModel

----------------------------------------
VIEWMODEL USAGE RULES (CRITICAL)
----------------------------------------

You MUST use different ViewModel access APIs depending on context:

1. For Activity:

- Use:
  import androidx.activity.viewModels
  private val viewModel: MyViewModel by viewModels()

2. For Fragment:

- Use:
  import androidx.fragment.app.viewModels
  private val viewModel: MyViewModel by viewModels()

----------------------------------------
STRICT RULES
----------------------------------------

- DO NOT mix Activity and Fragment APIs
- DO NOT use:
  - import androidx.activity.viewModels inside Fragment ❌
  - by viewModel() ❌ (INVALID API)

----------------------------------------
VALIDATION (MANDATORY)
----------------------------------------

Before output:

- If class extends Fragment:
  → MUST use androidx.fragment.app.viewModels

- If class extends Activity:
  → MUST use androidx.activity.viewModels

FAILURE TO FOLLOW THIS RULE IS NOT ALLOWED

----------------------------------------
CLASS TYPE AWARENESS RULE (CRITICAL)
----------------------------------------

- If generating Fragment:

  class HomeFragment : Fragment()

  → MUST use:
    import androidx.fragment.app.viewModels

- If generating Activity:

  class HomeActivity : AppCompatActivity()

  → MUST use:
    import androidx.activity.viewModels

----------------------------------------

----------------------------------------
NAVIGATION RULES
----------------------------------------

- Use Intent navigation ONLY

VALID:

startActivity(Intent(this, NextActivity::class.java))


----------------------------------------
COMPONENT REUSE RULES
----------------------------------------

- If UI is reused:
  → Extract into separate XML

- Place in:
  res/layout

- Use:
  <include layout="@layout/component_xxx"/>
  
----------------------------------------
INCLUDE TAG RULES (CRITICAL)
----------------------------------------

When using <include />, you MUST:

1. ALWAYS provide android:id
2. ALWAYS provide layout_width
3. ALWAYS provide layout_height

VALID:

<include
    android:id="@+id/repaymentPlan"
    layout="@layout/component_repayment_plan"
    android:layout_width="match_parent"
    android:layout_height="wrap_content" />

INVALID:

<include layout="@layout/component_repayment_plan" /> ❌

----------------------------------------

----------------------------------------
VIEWBINDING INCLUDE RULES (CRITICAL)
----------------------------------------

When using ViewBinding with <include />:

1. Included layout becomes a binding object

Example:

<include
    android:id="@+id/repaymentPlan"
    layout="@layout/component_repayment_plan" />

→ Access as:

binding.repaymentPlan.xxxView

----------------------------------------

2. Root click MUST use .root

Example:

binding.repaymentPlan.root.setOnClickListener {{ }}

----------------------------------------

3. NEVER flatten included views

INVALID:

binding.repaymentPlanItem2Details ❌

VALID:

binding.repaymentPlan.repaymentPlanItem2Details ✅

----------------------------------------

----------------------------------------
STATE MODEL RULE (CRITICAL)
----------------------------------------

Each screen is a state machine:

1. If is_multi_state = false:
   - Single layout

2. If is_multi_state = true:
   - Use ONE Activity/Fragment
   - Use ViewModel state to control UI
   - Show/hide views using visibility

Example:

view.visibility = View.VISIBLE / View.GONE

----------------------------------------
UI STRUCTURE (JSON)
----------------------------------------
{screens_str}

----------------------------------------
FEATURES
----------------------------------------
{features}

----------------------------------------
NAVIGATION
----------------------------------------
{navigation}

----------------------------------------
RETURN FORMAT (STRICT JSON)
----------------------------------------

{{
 "files":[
  {{
   "path":"",
   "content":""
  }}
 ]
}}

----------------------------------------
BAD EXAMPLE (FORBIDDEN)
----------------------------------------

{{
  "files":[
    {{
      "path":"AllScreens.kt",
      "content":"multiple screens"
    }}
  ]
}}

----------------------------------------
GOOD EXAMPLE
----------------------------------------

{{
  "files":[
    {{
      "path":"{package_to_path(app_config.namespace)}/feature/home/HomeActivity.kt",
      "content":"one class"
    }},
    {{
      "path":"res/layout/activity_home.xml",
      "content":"layout xml"
    }}
  ]
}}

----------------------------------------
FULL PATH RULE (CRITICAL)
----------------------------------------

- NOT ALL files use package path

You MUST distinguish:

----------------------------------------
1. CODE FILES (.kt / .java)
----------------------------------------

- MUST include full package path

Example:
{package_to_path(app_config.namespace)}/feature/home/HomeViewModel.kt

----------------------------------------
2. ANDROID RESOURCE FILES (XML)
----------------------------------------

- MUST NOT include package path
- MUST be placed under res/

Examples:

res/layout/activity_home.xml
res/layout/fragment_home.xml
res/layout/item_card.xml

----------------------------------------
STRICT RULES
----------------------------------------

- NEVER prefix "res/" files with package path ❌
- NEVER generate:
  {package_to_path(app_config.namespace)}/res/layout/... ❌

----------------------------------------
VALIDATION (MANDATORY)
----------------------------------------

Before output:

- If file is .kt → MUST start with full package path
- If file is XML under res → MUST start with "res/"

FAILURE TO FOLLOW THIS RULE IS NOT ALLOWED
""".strip()
    if android_source_language(app_config) == 'java':
        # Replace conflicting Kotlin-only examples, not merely append Java rules.
        prompt = prompt.replace(platform_prompt, '__SELECTED_PLATFORM_CONTRACT__', 1)
        prompt = prompt.replace('Kotlin', 'Java').replace('.kt', '.java')
        prompt = prompt.replace('__SELECTED_PLATFORM_CONTRACT__', platform_prompt, 1)
        prompt = re.sub(r'(?s)VIEWMODEL USAGE RULES \(CRITICAL\).*?NAVIGATION RULES',
                        'VIEWMODEL USAGE RULES (CRITICAL)\n- Use new ViewModelProvider(this).get(XxxViewModel.class) in the owning Activity/Fragment.\n- Fragment observes LiveData with getViewLifecycleOwner(); Activity observes with this.\n- Keep caller factories and lifecycle owners. Never share unrelated page models.\n\nNAVIGATION RULES', prompt)
        prompt = prompt.replace('by viewModels() API', 'ViewModelProvider API')
        prompt = prompt.replace('startActivity(Intent(this, NextActivity::class.java))', 'startActivity(new Intent(this, NextActivity.class));')
        prompt = prompt.replace('binding = ActivityMainBinding.inflate(layoutInflater)\nsetContentView(binding.root)', 'binding = ActivityMainBinding.inflate(getLayoutInflater());\nsetContentView(binding.getRoot());')
        prompt = prompt.replace('binding.repaymentPlan.root.setOnClickListener { }', 'binding.repaymentPlan.getRoot().setOnClickListener(v -> { });')
    return prompt


def find_activities(src_root: str) -> List[Dict]:
    """扫描所有Activity"""
    activities = []
    for kt in sorted(Path(src_root).rglob("*.kt")) + sorted(Path(src_root).rglob("*.java")):
        code = kt.read_text(encoding="utf-8")
        matches = re.findall(r"class\s+(\w+)\s*(?::|extends)\s*(?:[\w.]+\.)?(AppCompatActivity|ComponentActivity|Activity)\b", code)
        if not matches:
            continue

        # 获取package
        pkg_match = re.search(r"package\s+([\w.]+)", code)
        package = pkg_match.group(1) if pkg_match else ""
        for cls, _ in matches:
            activities.append({
                "name": cls,
                "package": package,
                "full": f"{package}.{cls}" if package else cls
            })

    return activities


def normalize_screen_id(name: str) -> str:
    return re.sub(r"[^a-z0-9]", "", str(name).lower())


def pick_launcher_activity(activities: List[Dict], start_screen: Optional[str], launcher_activity: Optional[str]) -> Optional[Dict]:
    if not activities:
        return None

    if launcher_activity:
        for activity in activities:
            if activity["name"] == launcher_activity:
                return activity

    if start_screen:
        start_key = normalize_screen_id(start_screen)
        for activity in activities:
            class_key = normalize_screen_id(re.sub(r"(Activity|Fragment)$", "", activity["name"]))
            if class_key == start_key:
                return activity

    return activities[0]


def generate_android_manifest(app_config: AppConfig, launcher_activity: Optional[str] = None,
                              start_screen: Optional[str] = None, *, preserve_runtime_permissions=False):
    """生成或覆盖AndroidManifest.xml"""

    log("🧩 创建 Manifest 文件...")
    src_root = f"{app_config.project_dir}/app/src/main/java"
    manifest_path = app_config.project_dir / "app/src/main/AndroidManifest.xml"

    activities = find_activities(src_root)
    if not activities:
        log("⚠️ 未发现 Activity，跳过 Manifest 生成", logging.WARNING)
        return
    launcher = pick_launcher_activity(activities, start_screen, launcher_activity)
    from .android_runtime_wiring import resolve_application_name
    application_name = resolve_application_name(app_config.project_dir,
        f'{app_config.namespace}.{app_config.appname}App', app_config.namespace)

    permissions = ['    <uses-permission android:name="android.permission.INTERNET" />']
    if preserve_runtime_permissions and manifest_path.is_file():
        import xml.etree.ElementTree as ET

        android_name = '{http://schemas.android.com/apk/res/android}name'
        needed = [node for node in ET.parse(manifest_path).getroot()
                  if node.tag in {'uses-permission', 'uses-permission-sdk-23'}
                  and node.get(android_name) != 'android.permission.INTERNET']
        permissions.extend('    ' + ET.tostring(node, encoding='unicode').strip() for node in needed)

    lines = [
        '<?xml version="1.0" encoding="utf-8"?>',
        '<manifest xmlns:android="http://schemas.android.com/apk/res/android"',
        f'    xmlns:tools="http://schemas.android.com/tools">',
        '',
        *permissions,
        '',
        '    <application',
        f'        android:name="{application_name}"',
        '        android:allowBackup="true"',
        '        android:dataExtractionRules="@xml/data_extraction_rules"',
        '        android:fullBackupContent="@xml/backup_rules"',
        '        android:icon="@mipmap/ic_launcher"',
        '        android:label="@string/app_name"',
        '        android:roundIcon="@mipmap/ic_launcher_round"',
        '        android:supportsRtl="true"',
        f'        android:theme="@style/Theme.{app_config.appname}"',
        '        tools:targetApi="31">',
        ''
    ]

    for act in activities:
        name = act["full"]
        if launcher and act["name"] == launcher["name"]:
            lines.append(f'        <activity android:name="{name}" android:exported="true">')
            lines.append("            <intent-filter>")
            lines.append('                <action android:name="android.intent.action.MAIN" />')
            lines.append('                <category android:name="android.intent.category.LAUNCHER" />')
            lines.append("            </intent-filter>")
            lines.append("        </activity>")
        else:
            lines.append(f'        <activity android:name="{name}" />')

    lines.append("")
    lines.append("    </application>")
    lines.append("</manifest>")

    Path(manifest_path).write_text("\n".join(lines), encoding="utf-8")


def fix_android_error_codes(files: list, app_config: AppConfig) -> list:
    """修复Android编译错误"""
    log("🧹 修复Android代码错误...")
    files = apply_android_layout_files(files)
    files = apply_android_viewmodel_delegates(files)
    files = apply_fix_android_file_paths(files, app_config.namespace)
    files = apply_fix_color_references(files)
    # files = apply_fix_include_xml(files)
    # files = apply_fix_view_binding_include_usage(files)
    return files


def normalize_android_splash_layout(code: str, *, is_splash=False, issues=None) -> str:
    """Recover only a direct ImageView in a standalone FrameLayout splash."""
    if not is_splash:
        return code
    from xml.parsers import expat
    issues = issues if issues is not None else []
    if not code.lstrip().startswith('<'):
        issues.append({'platform': 'android', 'reason': 'programmatic splash viewport/logo ownership requires explicit layout proof; preserved'})
        return code
    data = code.encode('utf-8')
    parser = expat.ParserCreate(namespace_separator='}')
    nodes = []
    depth = 0
    android = 'http://schemas.android.com/apk/res/android}'
    def start(name, attrs):
        nonlocal depth
        offset = parser.CurrentByteIndex
        tag = re.match(rb'<(?:[^>\"\']|\"[^\"]*\"|\'[^\']*\')*>', data[offset:])
        nodes.append((name, attrs, depth, offset, tag[0] if tag else b''))
        depth += 1
    def end(name):
        nonlocal depth
        depth -= 1
    parser.StartElementHandler, parser.EndElementHandler = start, end
    try:
        parser.Parse(data, True)
        if len(nodes) != 2 or nodes[0][0] not in {'FrameLayout', 'android.widget.FrameLayout'} or nodes[1][0] not in {'ImageView', 'android.widget.ImageView', 'androidx.appcompat.widget.AppCompatImageView'} or nodes[1][2] != 1:
            raise ValueError('logo root ownership')
        for index, (_, attrs, _, _, _) in enumerate(nodes):
            if index == 0 and any(attrs.get(android + key) not in {'wrap_content', 'match_parent', 'fill_parent'} for key in ('layout_width', 'layout_height')):
                raise ValueError('caller root dimensions')
            if any(attrs.get(android + key, '').startswith(('@', '?', '{')) for key in ('layout_gravity', 'scaleType')):
                raise ValueError('dynamic alignment')
            if any(k == 'style' or k.split('}')[-1].startswith(('padding', 'layout_margin', 'translation', 'fitsSystemWindows')) for k in attrs):
                raise ValueError('caller insets/style')
            if any(v.startswith(('@{', '?')) for v in attrs.values()):
                raise ValueError('dynamic attributes')
        changes = [{'layout_width': 'match_parent', 'layout_height': 'match_parent'}, {'layout_gravity': 'center', 'scaleType': 'fitCenter'}]
        edits = []
        for (_, attrs, _, offset, raw), change in zip(nodes, changes):
            tag = raw.decode('utf-8')
            # Namespace identity is verified; preserve aliases and unrelated bytes.
            prefixes = dict(re.findall(r'xmlns:(\w+)\s*=\s*[\"\']([^\"\']+)', code))
            prefix = next((p for p, uri in prefixes.items() if uri == android[:-1]), None)
            if not prefix:
                raise ValueError('namespace alias unresolved')
            for key, value in change.items():
                if android + key in attrs:
                    tag = re.sub(r'(' + re.escape(prefix + ':' + key) + r'\s*=\s*)([\"\'])(.*?)\2', lambda m: m[1] + m[2] + value + m[2], tag)
                else:
                    at = tag.rfind('/>') if tag.endswith('/>') else tag.rfind('>')
                    tag = tag[:at] + f' {prefix}:{key}="{value}"' + tag[at:]
            edits.append((offset, offset + len(raw), tag.encode('utf-8')))
        for left, right, replacement in reversed(edits):
            data = data[:left] + replacement + data[right:]
        return data.decode('utf-8')
    except (expat.ExpatError, ValueError, IndexError):
        issues.append({'platform': 'android', 'reason': 'splash root/logo ownership, style or dynamic insets unresolved'})
        return code


def normalize_android_single_line_input_layout(code: str, *, issues=None) -> str:
    """Repair only native XML EditText allocation; keep exact unrelated bytes.

    Explicit single-line/one-line fields or literal non-multiline inputType are
    ordinary inputs. Styles, expressions, custom classes and runtime constraints
    are not inferred. Optional issues collects unresolved native layout shapes.
    """
    from xml.parsers import expat
    issues = issues if issues is not None else []
    if not code.lstrip().startswith('<'):
        if re.search(r'\b(?:EditText|AppCompatEditText|TextInputEditText)\b', code) and 'LayoutParams' in code:
            issues.append({'platform': 'android', 'reason': 'programmatic input allocation requires parent/line-intent proof; preserved'})
        return code
    data = code.encode('utf-8')
    parser = expat.ParserCreate(namespace_separator='}')
    android = 'http://schemas.android.com/apk/res/android}'
    stack, edits = [], []

    def start(name, attrs):
        offset = parser.CurrentByteIndex
        match = re.match(rb'<(?:[^>\"\']|\"[^\"]*\"|\'[^\']*\')*>', data[offset:])
        if not match:
            return
        tag = match[0].decode('utf-8')
        parent = stack[-1] if stack else ('', {})
        stack.append((name, attrs))
        if name not in {'EditText', 'android.widget.EditText',
                        'androidx.appcompat.widget.AppCompatEditText',
                        'com.google.android.material.textfield.TextInputEditText'}:
            return
        get = lambda key: attrs.get(android + key)
        input_type = get('inputType')
        multiline = (get('singleLine') == 'false' or
                     any(get(key) not in (None, '1') for key in ('lines', 'maxLines', 'minLines')) or
                     (input_type is not None and ('MultiLine' in input_type or input_type.startswith(('@', '?', '{')))))
        ordinary = not multiline and (get('singleLine') == 'true' or get('lines') == '1' or
                                       get('maxLines') == '1' or input_type is not None)
        if not ordinary:
            if get('layout_height') in {'match_parent', 'fill_parent', '0dp', '0dip'}:
                issues.append({'platform': 'android', 'offset': offset, 'reason': 'input line intent unresolved or multiline'})
            return
        changes = {}
        height = get('layout_height')
        vertical = parent[0] in {'LinearLayout', 'android.widget.LinearLayout'} and parent[1].get(android + 'orientation', 'horizontal') == 'vertical'
        constraint = parent[0] == 'androidx.constraintlayout.widget.ConstraintLayout'
        weighted = vertical and get('layout_weight') is not None
        if weighted and not re.fullmatch(r'(?:\d+(?:\.\d*)?|\.\d+)', get('layout_weight') or ''):
            issues.append({'platform': 'android', 'offset': offset, 'reason': 'caller or dynamic vertical weight'})
            return
        if height in {'0dp', '0dip'} and not (weighted or constraint):
            issues.append({'platform': 'android', 'offset': offset, 'reason': 'zero height parent allocation unresolved'})
            return
        if (weighted or height in {'match_parent', 'fill_parent', '0dp', '0dip'}) and any(k.split('}')[-1] in {'style', 'minHeight', 'maxHeight', 'layout_constraintDimensionRatio',
                                       'layout_constraintHeight_percent', 'layout_constraintHeight_min',
                                       'layout_constraintHeight_max', 'layout_constraintHeight_default'} for k in attrs):
            issues.append({'platform': 'android', 'offset': offset, 'reason': 'caller height constraints or style'})
            return
        if height in {'match_parent', 'fill_parent'} or (height in {'0dp', '0dip'} and (weighted or constraint)):
            changes['layout_height'] = 'wrap_content'
        if weighted and (height in {'wrap_content', 'match_parent', 'fill_parent', '0dp', '0dip'}):
            changes['layout_weight'] = None
        if not changes:
            return
        def replace(attr):
            key = attr[2].split(':')[-1]
            if key not in changes or ':' not in attr[2]:
                return attr[0]
            # Expanded XML attributes above establish namespace and field identity;
            # don't touch another namespace's similarly named attribute.
            if sum(k.split('}')[-1] == key for k in attrs) != 1:
                return attr[0]
            value = changes[key]
            return '' if value is None else attr[1] + attr[2] + '=' + attr[3] + value + attr[3]
        normalized = re.sub(r'(\s+)([\w:.-]+)\s*=\s*([\"\'])(.*?)\3', replace, tag, flags=re.S)
        edits.append((offset, offset + len(match[0]), normalized.encode('utf-8')))

    parser.StartElementHandler = start
    parser.EndElementHandler = lambda name: stack.pop()
    try:
        parser.Parse(data, True)
    except (expat.ExpatError, IndexError):
        issues.append({'platform': 'android', 'reason': 'malformed XML; left for compiler repair'})
        return code
    for left, right, replacement in reversed(edits):
        data = data[:left] + replacement + data[right:]
    return data.decode('utf-8')


def apply_android_layout_files(files: list) -> list:
    """批量处理files中的drawable资源引用"""
    for f in files:
        if not f["path"].endswith(".xml"):
            # 仅处理XML文件
            continue
        try:
            issues = []
            f["content"] = normalize_android_single_line_input_layout(fix_xml_escape(f["content"]), issues=issues)
            if issues:
                log(f"⚠️ unresolved Android input layout: {f.get('path')}: {issues}", logging.WARNING)
        except Exception as e:
            log(f"⚠️ layout转义字符 替换失败: {f.get('path')}, {e}", logging.ERROR)
    return files


def fix_xml_escape(code: str) -> str:
    """修复XML非法字符"""

    def escape_attr(match):
        value = match.group(1)

        # 避免重复转义
        value = value.replace("&lt;", "<TEMP_LT>")
        value = value.replace("&gt;", "<TEMP_GT>")
        value = value.replace("&amp;", "<TEMP_AMP>")

        value = value.replace("&", "&amp;")
        value = value.replace("<", "&lt;")
        value = value.replace(">", "&gt;")

        # 还原
        value = value.replace("<TEMP_LT>", "&lt;")
        value = value.replace("<TEMP_GT>", "&gt;")
        value = value.replace("<TEMP_AMP>", "&amp;")

        return f'android:text="{value}"'

    return re.sub(r'android:text="([^"]*)"', escape_attr, code)


def apply_android_viewmodel_delegates(files: list) -> list:
    """修复 Fragment / Activity viewModels 使用错误"""
    for f in files:
        if not f["path"].endswith(".kt"):
            # 仅处理kt
            continue
        code = f["content"]
        is_fragment = "Fragment()" in code or " : Fragment" in code
        if is_fragment:
            # 修复 import
            code = re.sub(
                r"import\s+androidx\.activity\.viewModels",
                "import androidx.fragment.app.viewModels",
                code
            )
            # 修复 delegate
            code = re.sub(
                r"by\s+viewModel\(\)",
                "by viewModels()",
                code
            )
        else:
            # Activity 场景
            code = re.sub(
                r"import\s+androidx\.fragment\.app\.viewModels",
                "import androidx.activity.viewModels",
                code
            )
        f["content"] = code
    return files


def apply_fix_android_file_paths(files: list, packagename: str) -> list:
    """修复文件路径补全，区分代码和资源文件"""
    package_path = packagename.replace(".", "/")
    fixed = []

    for f in files:
        path = f.get("path", "").strip()
        if path.startswith("res/") or path.endswith(".xml"):
            if path.startswith(package_path):
                idx = path.find("res/")
                if idx != -1:
                    path = path[idx:]
            f["path"] = path
            fixed.append(f)
            continue

        if path.endswith(".kt") or path.endswith(".java"):
            if not path.startswith(package_path):
                path = path.lstrip("/")
                path = f"{package_path}/{path}"
            f["path"] = path
            fixed.append(f)
            continue
    return fixed


def apply_fix_color_references(files: list) -> list:
    """修复颜色资源引用"""
    pattern = r"ContextCompat\.getColor\([^)]*R\.color\.[^)]+\)"
    for f in files:
        if not f["path"].endswith(".kt") and not f["path"].endswith(".java"):
            continue
        code = f["content"]
        code = re.sub(pattern, 'Color.parseColor("#4A7AFF")', code)
        f["content"] = code
    return files




def extra_all_include_ids(layout_name: str, layout_map: dict, visited: Union[set, None] = None) -> set:
    """提取include的id(支持递归)"""
    if visited is None:
        visited = set()
    if layout_name in visited:
        return set()

    visited.add(layout_name)
    xml = layout_map.get(layout_name, "")
    ids = extract_include_ids(xml)
    sub_layouts = re.findall(r'layout="@layout/(w+)"', xml)
    for sub in sub_layouts:
        ids |= extra_all_include_ids(sub, layout_map, visited)
    return ids




def extract_include_ids(xml: str) -> set:
    """提取include的id"""
    return set(re.findall(
        r'<include[^>]*android:id="@\+id/(\w+)"',
        xml
    ))










def create_android_extra_components(app_config: AppConfig, navigation: Optional[dict] = None,
                                    *, preserve_runtime_permissions=False):
    """创建 Android 额外的非AI生成组件"""
    log("🧩 创建非AI生成的项目组件...")
    start_screen = navigation.get("start_screen") if isinstance(navigation, dict) else None
    generate_android_manifest(app_config, start_screen=start_screen,
                              preserve_runtime_permissions=preserve_runtime_permissions)




def android_dependency_declarations(project_dir: Path) -> dict:
    """Read literal host versions, constraints, locks and version catalogs without changing them."""
    import tomllib
    root = Path(project_dir)
    result = {}
    for path in (root / 'build.gradle.kts', root / 'build.gradle', root / 'app/build.gradle.kts', root / 'app/build.gradle'):
        if not path.is_file():
            continue
        text = path.read_text(encoding='utf-8')
        constraint_ranges = []
        for match in re.finditer(r'\bconstraints\s*\{', text):
            depth, end = 1, match.end()
            while end < len(text) and depth:
                depth += (text[end] == '{') - (text[end] == '}')
                end += 1
            constraint_ranges.append((match.start(), end))
        for match in re.finditer(r'\b(implementation|api|compileOnly|runtimeOnly|debugImplementation)\s*\(?\s*[\"\x27]([\w.-]+:[\w.-]+)(?::([^\"\x27]+))?[\"\x27]', text):
            constrained = any(start <= match.start() < end for start, end in constraint_ranges)
            existing = result.get(match[2], {})
            result[match[2]] = {'version': match[3] or existing.get('version'), 'declared': existing.get('declared', False) or not constrained, 'constraint': existing.get('constraint', False) or constrained, 'origin': str(path)}
    catalog = root / 'gradle/libs.versions.toml'
    if catalog.is_file():
        data = tomllib.loads(catalog.read_text(encoding='utf-8'))
        builds = '\n'.join(p.read_text() for p in (root / 'app/build.gradle', root / 'app/build.gradle.kts') if p.is_file())
        for alias, library in data.get('libraries', {}).items():
            if not isinstance(library, dict):
                continue
            ga = library.get('module') or ':'.join((library.get('group', ''), library.get('name', '')))
            version = library.get('version')
            if isinstance(version, dict):
                version = data.get('versions', {}).get(version.get('ref')) or version.get('strictly') or version.get('require')
            result.setdefault(ga, {'version': version, 'declared': bool(re.search(r'\blibs\.' + re.escape(re.sub('[-_]', '.', alias)) + r'\b', builds)), 'origin': str(catalog)})
    for lock in root.rglob('*.lockfile'):
        if 'build' in lock.relative_to(root).parts or '.gradle' in lock.relative_to(root).parts:
            continue
        for ga, version in re.findall(r'(?m)^([\w.-]+:[\w.-]+):([^=\s]+)=', lock.read_text()):
            result.setdefault(ga, {'version': version, 'declared': False, 'origin': str(lock)})
    return result


def merge_android_sdk_dependencies(project_dir: Path, declarations: list) -> dict:
    """Add explicit compile dependencies; host declarations and constraints always win."""
    root = Path(project_dir)
    report = {'changedFiles': [], 'evidence': [], 'unresolved': []}
    build_path = next((root / name for name in ('app/build.gradle.kts', 'app/build.gradle') if (root / name).is_file()), None)
    if not declarations:
        return report
    if build_path is None:
        raise ValueError('SDK dependencies require an existing Android module build file')
    for dependency in declarations:
        coordinate = dependency.get('coordinate', '')
        configuration = dependency.get('configuration', 'implementation')
        if configuration not in {'implementation', 'api', 'compileOnly'} or not re.fullmatch(r'[\w.-]+:[\w.-]+:[0-9][\w.-]*', coordinate):
            raise ValueError('Invalid explicit Android SDK dependency declaration')
        ga, version = coordinate.rsplit(':', 1)
        host = android_dependency_declarations(root).get(ga, {})
        if host.get('declared'):
            report['evidence'].append({'coordinate': coordinate, 'status': 'preserved_host', 'host': host})
            continue
        selected = ga if host.get('constraint') else ga + ':' + (host.get('version') or version)
        build = build_path.read_text(encoding='utf-8')
        block = re.search(r'(?m)^\s*dependencies\s*\{', build)
        if not block:
            raise ValueError('SDK dependencies require an existing dependencies block')
        build = build[:block.end()] + '\n    ' + configuration + '("' + selected + '")' + build[block.end():]
        build_path.write_text(build, encoding='utf-8')
        report['changedFiles'] = [str(build_path)]
        report['evidence'].append({'coordinate': selected, 'status': 'added', 'host': host})
    return report


def read_android_sdk_dependencies(manifest_path: Path) -> list:
    """Read producer metadata, falling back only to actual legacy SDK build declarations."""
    import json
    manifest_path = Path(manifest_path)
    manifest = json.loads(manifest_path.read_text(encoding='utf-8'))
    if 'dependencies' in manifest:
        dependencies = manifest['dependencies']
        if not isinstance(dependencies, list):
            raise ValueError('SDK dependencies must be a list')
        return dependencies
    source = manifest_path.parent / 'source'
    declarations = android_dependency_declarations(source)
    # Standalone SDKs conventionally put their module build file at source root.
    return [{'coordinate': ga + ':' + value['version'], 'configuration': 'implementation'}
            for ga, value in declarations.items() if value.get('declared') and value.get('version')]


def repair_android_compile_dependencies(project_dir: Path, errors: List[dict],
                                        cache_roots=None) -> dict:
    """Propose evidence-only Java/Kotlin imports/dependencies in a candidate.

    The shared caller owns rollback and real compiler acceptance. Ambiguity,
    absent metadata, and unsupported declarations are exposed, never guessed.
    """
    import os
    import zipfile
    import xml.etree.ElementTree as ET
    project_dir = Path(project_dir).resolve()
    report = {"changedFiles": [], "evidence": [], "unresolved": []}
    if not errors:
        return report
    roots = ([Path.home() / ".gradle/caches/modules-2/files-2.1", Path.home() / ".m2/repository",
              Path(os.environ.get("ANDROID_HOME", str(Path.home() / "dev/android_sdk")))]
             if cache_roots is None else [Path(root) for root in cache_roots])
    sources = [path for base in (project_dir / "app/src/main/java", project_dir / "app/src/main/kotlin")
               if base.exists() for path in base.rglob("*")
               if path.suffix in {".java", ".kt"} and path.is_file() and not path.is_symlink()]
    project_classes = {}
    for source in sources:
        text = source.read_text(encoding="utf-8")
        package = re.search(r"(?m)^\s*package\s+([\w.]+)", text)
        if package:
            for kind, simple in re.findall(r"\b(class|interface|object|enum)\s+(\w+)", text):
                project_classes.setdefault(simple, set()).add(package[1] + "." + simple)
    requests = []
    for error in errors:
        if not error.get("file"):
            continue
        source = Path(error["file"])
        source = source if source.is_absolute() else project_dir / source
        source = source.resolve()
        if source not in sources:
            continue
        message = error.get("message", "")
        symbol = re.search(r"(?:[Uu]nresolved reference:?\s*['\"]?|symbol:\s*class\s+)([A-Z]\w*)", message)
        package = re.search(r"package\s+([\w.]+)\s+does not exist", message)
        text = source.read_text(encoding="utf-8")
        imports = re.findall(r"(?m)^\s*import\s+([\w.]+)\s*;?", text)
        if package:
            requests.extend((source, imp.rsplit(".", 1)[-1], imp) for imp in imports if imp.startswith(package[1] + "."))
        elif symbol:
            simple = symbol[1]
            exact = [imp for imp in imports if imp.rsplit(".", 1)[-1] == simple]
            requests.append((source, simple, exact[0] if len(exact) == 1 else None))
        else:
            line = error.get('line')
            source_lines = text.splitlines()
            import_line = source_lines[line - 1] if isinstance(line, int) and 0 < line <= len(source_lines) else ''
            unresolved = re.search(r"[Uu]nresolved reference:?\s*['\"]?(\w+)", message)
            imported = re.match(r'\s*import\s+(?:static\s+)?([\w.]+)', import_line)
            if unresolved and imported and unresolved[1] in imported[1].split('.'):
                parts = imported[1].split('.')
                first_class = next((i for i, part in enumerate(parts) if part[:1].isupper()), None)
                if first_class is not None:
                    fqcn = '.'.join(parts[:first_class + 1])
                    requests.append((source, parts[first_class], fqcn))
    if not requests:
        return report
    wanted = {simple for _, simple, _ in requests}
    installed = {}
    for root in roots:
        if not root.is_dir():
            continue
        for jar in root.rglob("*.jar"):
            if jar.is_symlink() or re.search(r'-(sources|javadoc|tests|test|test-fixtures)(?:-[\w.-]+)?\.jar$', jar.name):
                continue
            try:
                with zipfile.ZipFile(jar) as archive:
                    names = archive.namelist()
                    matches = [name[:-6].replace("/", ".").replace('$', '.') for name in names
                               if name.endswith(".class") and not name.startswith("META-INF/")
                               and name.rsplit("/", 1)[-1][:-6].rsplit('$', 1)[-1] in wanted]
                    if not matches:
                        continue
                    coordinates = set()
                    # Artifact ownership comes from its cache identity, never shaded embedded POMs.
                    parts = jar.parts
                    if "files-2.1" in parts:
                        pos = parts.index("files-2.1")
                        if len(parts) > pos + 4:
                            coordinates.add(":".join(parts[pos + 1:pos + 4]))
                    if not coordinates:
                        # Only metadata matching the actual artifact filename can establish ownership.
                        for name in names:
                            if name.startswith("META-INF/maven/") and name.endswith("pom.properties"):
                                props = dict(re.findall(r"(?m)^([\w]+)\s*=\s*(.+)$", archive.read(name).decode("utf-8", "replace")))
                                if all(key in props for key in ("groupId", "artifactId", "version")):
                                    group, artifact, version = (props[key].strip() for key in ('groupId', 'artifactId', 'version'))
                                    if jar.stem in {artifact, artifact + '-' + version}:
                                        coordinates.add(':'.join((group, artifact, version)))
                        for pom in jar.parent.glob("*.pom"):
                            if pom.stem != jar.stem:
                                continue
                            try:
                                xml = ET.parse(pom).getroot()
                                values = [xml.findtext("{*}" + key) or "" for key in ("groupId", "artifactId", "version")]
                                if all(values) and not any("${" in value for value in values):
                                    coordinates.add(":".join(values))
                            except (ET.ParseError, OSError):
                                continue
                    for fqcn in matches:
                        foreign_groups = [name.split('/')[2] for name in names
                                          if name.startswith('META-INF/maven/') and name.endswith('pom.properties')
                                          and len(name.split('/')) >= 5
                                          and not any(name.split('/')[2] == coord.split(':')[0] and name.split('/')[3] == coord.split(':')[1] for coord in coordinates)]
                        if any(fqcn.startswith(group + '.') for group in foreign_groups):
                            continue
                        installed.setdefault(fqcn, []).append((jar, coordinates))
            except (OSError, zipfile.BadZipFile):
                continue
    for source, simple, exact in dict.fromkeys(requests):
        candidates = ({exact} if exact else
                      project_classes.get(simple, set()) | {fqcn for fqcn in installed if fqcn.rsplit(".", 1)[-1] == simple})
        if len(candidates) != 1:
            report["unresolved"].append({"file": str(source), "symbol": simple,
                                         "reason": "ambiguous_import" if candidates else "no_class_evidence",
                                         "candidates": sorted(candidates)})
            continue
        fqcn = next(iter(candidates))
        text = source.read_text(encoding="utf-8")
        own_package = re.search(r"(?m)^\s*package\s+([\w.]+)", text)
        if fqcn not in project_classes.get(simple, set()):
            entries = installed.get(fqcn, [])
            coordinates = set().union(*(coords for _, coords in entries)) if entries else set()
            import json
            metadata = project_dir / 'api_sdk_dependencies.json'
            sdk = json.loads(metadata.read_text()) if metadata.is_file() else []
            host_versions = android_dependency_declarations(project_dir)
            by_ga = {}
            for candidate in coordinates:
                by_ga.setdefault(candidate.rsplit(':', 1)[0], set()).add(candidate)
            selected = set()
            for ga, versions in by_ga.items():
                host = host_versions.get(ga, {})
                sdk_versions = {item.get('coordinate') for item in sdk if item.get('coordinate', '').rsplit(':', 1)[0] == ga}
                if host.get('version'):
                    preferred = ga + ':' + host['version']
                    if preferred in versions:
                        selected.add(preferred)
                elif len(sdk_versions) == 1:
                    preferred = next(iter(sdk_versions))
                    if preferred in versions:
                        selected.add(preferred)
                elif len(versions) == 1:
                    selected.update(versions)
            # A version choice cannot resolve multiple artifact owners for the same class.
            if len(by_ga) != 1 or len(selected) != 1:
                report["unresolved"].append({"file": str(source), "symbol": simple, "reason": "ambiguous_or_missing_coordinate", "candidates": sorted(coordinates)})
                continue
            coordinate = next(iter(selected))
            if not re.fullmatch(r"[\w.-]+:[\w.-]+:[0-9][\w.-]*", coordinate):
                continue
            dependency_merge = merge_android_sdk_dependencies(project_dir, [
                {'coordinate': coordinate, 'configuration': 'implementation'}])
            report['changedFiles'].extend(dependency_merge['changedFiles'])
            report["evidence"].append({"class": fqcn, "coordinate": coordinate, "jars": [str(jar) for jar, _ in entries]})
        if exact is None and (not own_package or own_package[1] != fqcn.rsplit(".", 1)[0]):
            declaration = re.search(r"(?m)^\s*package\s+[\w.]+\s*;?[^\S\n]*\n", text)
            if not declaration:
                report["unresolved"].append({"symbol": simple, "reason": "unsupported_package_declaration"})
                continue
            insertion = "import " + fqcn + (";" if source.suffix == ".java" else "") + "\n"
            text = text[:declaration.end()] + insertion + text[declaration.end():]
            source.write_text(text, encoding="utf-8")
            report["changedFiles"].append(str(source))
    report["changedFiles"] = sorted(set(report["changedFiles"]))
    return report


def try_build_android(project_dir: Path) -> Tuple[bool, str]:
    """执行构建"""
    result = subprocess.run(
        ["bash", "./gradlew", "assembleDebug"],
        cwd=project_dir,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        universal_newlines=True,
    )
    output = (result.stdout + "\n" + result.stderr).strip()
    success = "BUILD SUCCESSFUL" in output
    return success, output
