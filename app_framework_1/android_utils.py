
# Support direct execution while keeping every project import package-local.
if __package__ in (None, ''):
    import sys as _package_sys
    from pathlib import Path as _PackagePath
    _package_sys.path.insert(0, str(_PackagePath(__file__).resolve().parent.parent))
    __package__ = 'app_framework_1'
    _package_sys.modules.setdefault(__package__ + '.' + _PackagePath(__file__).stem,
                                    _package_sys.modules[__name__])

import json
import logging
import os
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
    ignore = shutil.ignore_patterns("gradle-daemon-jvm.properties") if os.environ.get("JAVA_HOME") else None
    shutil.copytree(gradle, app_root / "gradle", dirs_exist_ok=True, ignore=ignore)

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
    """Use explicit language, then the selected platform specification."""
    language = str(getattr(app_config, 'language', '')).strip().lower()
    if language in {'java', 'kotlin'}: return language
    description = str(getattr(app_config, 'platform_description', ''))
    # A prohibition is not an affirmative Kotlin stack selection.
    affirmative = re.sub(r'(?i)(?:no|never|do not|禁止|不要)\s+Kotlin[^.\n]*', '', description)
    return 'java' if re.search(r'\bJava\b', affirmative, re.I) and not re.search(r'\bKotlin\b', affirmative, re.I) else 'kotlin'


def generate_android_code_prompt(app_config: AppConfig, screens: list, features, navigation) -> str:
    """Android View代码生成器提示词"""
    platform_prompt = app_config.platform_description
    screens_str = json.dumps(screens, indent=2, ensure_ascii=False)
    prompt = f"""
You are a professional Android developer.

You MUST generate code for EACH screen in the screens array.

Rules:
- The number of generated pages MUST equal screens.length
- Each screen MUST map to exactly ONE Fragment (or page)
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
- API binding code is generated separately by app_binding_code_generator.py.
- DO NOT create ApiClient, ApiService, NetworkModule, Retrofit service interfaces, OkHttp clients, repositories, or API request code.
- If a screen needs backend data, leave a ViewModel TODO/state placeholder only; do not implement the network call here.
- If a UI event depends on backend/business binding hints, DO NOT infer business decisions or navigation from input length/state.
- For backend-dependent buttons, do not generate fake logic like `if (mobile.length ...) navigate(...)`; use a minimal no-op/state-only click handler that app_binding_code_generator.py can replace later.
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

- Connect every generated Activity or Fragment to the launcher through a real
  Intent, Fragment transaction, layout host, or active navigation graph.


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


def activity_declarations(code: str) -> List[Dict]:
    """Identify the Activity declarations used to build the native manifest."""
    package_match = re.search(r"package\s+([\w.]+)", code)
    package = package_match.group(1) if package_match else ""
    names = re.findall(
        r"class\s+(\w+)\s*(?::|extends)\s*(?:[\w.]+\.)?(?:AppCompatActivity|ComponentActivity|FragmentActivity|Activity)\b",
        code,
    )
    return [{"name": name, "package": package, "full": f"{package}.{name}" if package else name}
            for name in names]


def find_activities(src_root: str) -> List[Dict]:
    """扫描所有Activity"""
    activities = []
    for kt in sorted(Path(src_root).rglob("*.kt")) + sorted(Path(src_root).rglob("*.java")):
        activities.extend(activity_declarations(kt.read_text(encoding="utf-8")))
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


def generate_android_manifest(app_config: AppConfig, launcher_activity: Optional[str] = None, start_screen: Optional[str] = None):
    """生成或覆盖AndroidManifest.xml"""

    log("🧩 创建 Manifest 文件...")
    src_root = f"{app_config.project_dir}/app/src/main/java"
    manifest_path = app_config.project_dir / "app/src/main/AndroidManifest.xml"

    activities = find_activities(src_root)
    if not activities:
        log("⚠️ 未发现 Activity，跳过 Manifest 生成", logging.WARNING)
        return
    launcher = pick_launcher_activity(activities, start_screen, launcher_activity)

    lines = [
        '<?xml version="1.0" encoding="utf-8"?>',
        '<manifest xmlns:android="http://schemas.android.com/apk/res/android"',
        f'    xmlns:tools="http://schemas.android.com/tools">',
        '',
        '    <uses-permission android:name="android.permission.INTERNET" />',
        '',
        '    <application',
        f'        android:name="{app_config.namespace}.{app_config.appname}App"',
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


def apply_fix_include_xml(files: list) -> list:
    """修复布局include"""

    def repl(match):
        tag = match.group(0)
        if "android:id" not in tag:
            tag = tag.replace("<include", '<include android:id="@+id/include_' + str(abs(hash(tag)) % 10000) + '"')
        if "layout_width" not in tag:
            tag = tag.replace("layout=",
                              'android:layout_width="match_parent" android:layout_height="wrap_content" layout=')
        return tag

    for f in files:
        if not f["path"].endswith(".xml"):
            continue
        xml_content = f["content"]
        xml_content = re.sub(r"<include\b[^>]*>", repl, xml_content, flags=re.DOTALL)
        f["content"] = xml_content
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


def extract_all_view_ids(xml: str) -> set:
    """提取所有id"""
    return set(re.findall(r'android:id="@\+id/(\w+)"', xml))


def extract_include_ids(xml: str) -> set:
    """提取include的id"""
    return set(re.findall(
        r'<include[^>]*android:id="@\+id/(\w+)"',
        xml
    ))


def apply_fix_view_binding_include_usage(files: list) -> list:
    """修复ViewBinding include使用"""
    layout_map = build_layout_map(files)
    for f in files:
        if not f["path"].endswith(".kt"):
            continue
        code = f["content"]
        layout_name = find_related_layout(code, layout_map)
        if not layout_name:
            continue
        include_ids = extra_all_include_ids(layout_name, layout_map)
        code = fix_view_binding_include_usage(code, include_ids)
        f["content"] = code
    return files


def build_layout_map(files: list) -> dict:
    """构建 layout_name -> xml_content"""
    layout_map = {}
    for f in files:
        path = f["path"]
        if path.startswith("res/layout/") and path.endswith(".xml"):
            name = path.split("/")[-1].replace(".xml", "")
            layout_map[name] = f["content"]
    return layout_map


def find_related_layout(kt_code: str, layout_map: dict) -> Optional[str]:
    """根据kotlin文件查找对应的layout XML名称"""
    # 根据ViewBinding推断
    match = re.search(r"(\w+)Binding\.inflate", kt_code)
    if match:
        binding_class = match.group(1)
        layout_name = camel_case_to_snake_case(binding_class.replace("Binding", ""))
        if layout_name in layout_map:
            return layout_name

    # 根据布局资源引用推断
    match = re.search(r"R\.layout\.(\w+)", kt_code)
    if match:
        layout_name = match.group(1)
        if layout_name in layout_map:
            return layout_name

    # 根据类名推断
    match = re.search(r"class\s+(\w+)", kt_code)
    if match:
        class_name = match.group(1)
        base = re.sub(r"(Activity|Fragment|Screen)$", "", class_name)
        snake = camel_case_to_snake_case(base)
        candidates = [
            f"activity_{snake}",
            f"fragment_{snake}",
            snake
        ]
        for c in candidates:
            if c in layout_map:
                return c

    return None


def fix_view_binding_include_usage(code: str, include_ids: set) -> str:
    """修复include的binding使用"""
    for view_id in include_ids:
        camel = snake_case_to_camel_case(view_id)
        code = re.sub(rf"binding\.{camel}\.setOnClickListener", rf"binding.{camel}.root.setOnClickListener", code)
    return code


def create_android_extra_components(app_config: AppConfig, navigation: Optional[dict] = None):
    """创建 Android 额外的非AI生成组件"""
    log("🧩 创建非AI生成的项目组件...")
    start_screen = navigation.get("start_screen") if isinstance(navigation, dict) else None
    generate_android_manifest(app_config, start_screen=start_screen)


def create_android_main_activity(app_config: AppConfig):
    path = app_config.project_dir / \
           "app/src/main/java" / \
           app_config.namespace.replace(".", "/") / \
           "MainActivity.kt"

    path.parent.mkdir(parents=True, exist_ok=True)

    code = f"""
package {app_config.namespace}

import android.os.Bundle
import androidx.activity.enableEdgeToEdge
import androidx.appcompat.app.AppCompatActivity
import androidx.core.view.ViewCompat
import androidx.core.view.WindowInsetsCompat
import {app_config.namespace}.databinding.ActivityMainBinding

class MainActivity : AppCompatActivity() {{
    private lateinit var binding: ActivityMainBinding
    override fun onCreate(savedInstanceState: Bundle?) {{
        super.onCreate(savedInstanceState)
        enableEdgeToEdge()

        binding = ActivityMainBinding.inflate(layoutInflater)
        setContentView(binding.root)
        ViewCompat.setOnApplyWindowInsetsListener(binding.main) {{ v, insets ->
            val systemBars = insets.getInsets(WindowInsetsCompat.Type.systemBars())
            v.setPadding(systemBars.left, systemBars.top, systemBars.right, systemBars.bottom)
            insets
        }}
    }}
}}
"""
    path.write_text(code.strip(), encoding="utf-8")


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
              Path(os.environ.get("ANDROID_HOME") or os.environ.get("ANDROID_SDK_ROOT")
                   or Path.home() / "dev/android_sdk")]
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


def _risk_control_startup_writes(root, package_name, holder, android, kotlin):
    """Resolve the manifest-owned Application; never replace an existing host class."""
    import xml.etree.ElementTree as ET
    application = ET.fromstring(android).find('application')
    if application is None:
        raise ValueError('Risk control requires a host application')
    name = application.get('{http://schemas.android.com/apk/res/android}name')
    if not name:
        name = package_name + '.RiskControlApplication'
        extension = 'kt' if kotlin else 'java'
        path = root / 'app/src/main/java' / Path(*package_name.split('.')) / ('RiskControlApplication.' + extension)
        text = (f'package {package_name}\n\nclass RiskControlApplication : android.app.Application() {{\n    override fun onCreate() {{\n        super.onCreate()\n        {holder}.initialize()\n    }}\n}}\n' if kotlin else
                f'package {package_name};\n\npublic final class RiskControlApplication extends android.app.Application {{\n    @Override public void onCreate() {{\n        super.onCreate();\n        {holder}.initialize();\n    }}\n}}\n')
        if path.exists() and path.read_text() != text:
            raise ValueError('Risk control startup source collision')
        android = re.sub(r'<application\b', '<application android:name="' + name + '"', android, count=1)
        return {path: text.encode()}, android
    manifest_package = ET.fromstring(android).get('package') or package_name
    qualified = manifest_package + name if name.startswith('.') else (manifest_package + '.' + name if '.' not in name else name)
    candidates = []
    for path in (root / 'app/src/main').rglob('*'):
        if path.suffix not in ('.java', '.kt') or path.stem != qualified.rsplit('.', 1)[-1]:
            continue
        text = path.read_text(encoding='utf-8')
        if re.search(r'^\s*package\s+' + re.escape(qualified.rsplit('.', 1)[0]) + r'\s*[;\n]', text, re.M):
            candidates.append((path, text))
    if len(candidates) != 1:
        raise ValueError('Cannot resolve manifest Application for risk control startup: ' + qualified)
    path, text = candidates[0]
    call = holder + '.initialize()'
    if call in text:
        return {path: text.encode()}, android
    # Insert immediately after the real superclass lifecycle call, before host page setup.
    from .compose_utils import _compose_vm_mask
    masked = _compose_vm_mask(text)
    lifecycle = list(re.finditer(r'\bsuper\.onCreate\([ \t]*\)(?:[ \t]*;)?', masked))
    if not lifecycle and not re.search(r'\bonCreate\s*\(', masked):
        declaration = re.search(r'\bclass\s+' + re.escape(path.stem) + r'\b[^{}]*\{', masked)
        if not declaration:
            raise ValueError('Cannot resolve host Application class body')
        position = declaration.end()
        override = ('\n    override fun onCreate() {\n        super.onCreate()\n        ' + call + '\n    }\n' if path.suffix == '.kt' else '\n    @Override public void onCreate() {\n        super.onCreate();\n        ' + call + ';\n    }\n')
        return {path: (text[:position] + override + text[position:]).encode()}, android
    if len(lifecycle) != 1:
        raise ValueError('Host Application must expose one super.onCreate() startup hook')
    position = lifecycle[0].end()
    text = text[:position] + '\n        ' + call + (';' if path.suffix == '.java' else '') + '\n' + text[position:]
    return {path: text.encode()}, android


def install_risk_control_android(project_dir, package_name, risk_control, app_language='kotlin', *, _flutter_engine_startup=False) -> dict:
    """Install a schema-3 AAR and deterministic singleton bridge (no business wiring).

    Required risk_control keys: status='ready', features (nonempty subset of
    sms/device/applist), permissions (Android permission names), aar_path,
    manifest_path, usage_path. Optional sms_limit=3000, sms_start_time=0,
    sms_subscription_id=False, min_sdk=21. Paths are local artifacts. All
    validation/rendering completes before writes. generatedFiles are sorted
    project-relative paths, including patched Gradle/Android manifests.
    """
    import zipfile
    import xml.etree.ElementTree as ET

    root = Path(project_dir).resolve()
    rc = risk_control
    keywords = set('class object fun val var package import static public private protected new return void int long interface enum if else for while null true false when is in as this super try catch throw'.split())
    def symbol(value, qualified=False):
        if not isinstance(value, str) or not re.fullmatch(r'[A-Za-z_][A-Za-z0-9_]*(?:\.[A-Za-z_][A-Za-z0-9_]*)*' if qualified else r'[A-Za-z_][A-Za-z0-9_]*', value) or any(p in keywords for p in value.split('.')):
            raise ValueError('Unsafe risk control symbol')
        return value

    symbol(package_name, True)
    if not isinstance(rc, dict) or rc.get('status') != 'ready' or app_language not in ('kotlin', 'java'):
        raise ValueError('Risk control must be ready; language must be kotlin/java')
    requested = rc.get('features')
    if not isinstance(requested, list) or not requested or any(f not in ('sms', 'device', 'applist') for f in requested) or len(set(requested)) != len(requested):
        raise ValueError('Invalid risk control features')
    permissions = rc.get('permissions')
    if not isinstance(permissions, list) or any(not isinstance(p, str) or not re.fullmatch(r'android\.permission\.[A-Z][A-Z0-9_]*', p) for p in permissions):
        raise ValueError('Invalid risk control permissions')
    if 'android.permission.READ_PHONE_STATE' in permissions and 'sms' not in requested:
        raise ValueError('READ_PHONE_STATE requires sms')
    for key, default, maximum in [('sms_limit', 3000, 2147483647), ('sms_start_time', 0, 9223372036854775807), ('min_sdk', 21, 2147483647)]:
        value = rc.get(key, default)
        if type(value) is not int or not 0 <= value <= maximum or (key != 'sms_start_time' and value == 0):
            raise ValueError('Invalid risk control numeric option: ' + key)
    for key in ('aar_path', 'manifest_path', 'usage_path'):
        if not rc.get(key) or not Path(rc[key]).is_file(): raise ValueError('Missing risk control artifact: ' + key)
    if Path(rc['aar_path']).suffix != '.aar': raise ValueError('Expected an AAR artifact')
    manifest = json.loads(Path(rc['manifest_path']).read_text(encoding='utf-8'))
    if manifest.get('schemaVersion') != 3: raise ValueError('Risk control manifest requires schemaVersion=3')
    methods = manifest['contextManifest']['methods']
    for key in ('newWrapper', 'createContainer', 'getContainerForBinding', 'newSetter', 'bind', 'register', 'newGetter', 'select', 'read'):
        if key not in methods: raise ValueError('Missing context method: ' + key)
    collectors = manifest.get('collectors')
    if not isinstance(collectors, dict):
        raise ValueError('Risk control manifest collectors must be an object')
    if any(feature not in collectors for feature in requested):
        raise ValueError('Requested collector unavailable in risk control manifest')
    # Internal features are derived from recognized manifest.collectors keys.
    # Emit each selected capability's fields and lifecycle exactly once, never
    # speculate about collectors absent from the artifact.
    features = [f for f in ('sms', 'device', 'applist') if f in collectors and f in requested]
    def validate_type(value):
        compact = re.sub(r'\s+', '', value) if isinstance(value, str) else ''
        tokens = re.findall(r'MutableMap|MutableList|Map|List|String|Any|Int|Long|Boolean|Double|Float|[<>,?]', compact)
        if ''.join(tokens) != compact: raise ValueError('Unsafe collector valueType')
        position = 0
        def parse():
            nonlocal position
            if position >= len(tokens): raise ValueError('Invalid collector valueType')
            token = tokens[position]; position += 1
            if token in ('MutableMap', 'Map', 'MutableList', 'List'):
                if position >= len(tokens) or tokens[position] != '<': raise ValueError('Invalid collector valueType')
                position += 1
                if token in ('MutableMap', 'Map'):
                    if tokens[position:position+2] != ['String', ',']: raise ValueError('Map keys must be String')
                    position += 2
                parse()
                if position >= len(tokens) or tokens[position] != '>': raise ValueError('Invalid collector valueType')
                position += 1
            elif token not in ('String', 'Any', 'Int', 'Long', 'Boolean', 'Double', 'Float'): raise ValueError('Invalid collector valueType')
            if position < len(tokens) and tokens[position] == '?': position += 1
        parse()
        if position != len(tokens): raise ValueError('Invalid collector valueType')

    all_methods = list(methods.values())
    for feature in features:
        collector = manifest['collectors'][feature]
        validate_type(collector['valueType'])
        all_methods += [collector['methods'][k] for k in ('setContainer', 'collect')]
        for key in ('rawKey', 'mappedKey'):
            if not isinstance(collector['channel'][key], str) or not collector['channel'][key]: raise ValueError('Invalid channel key')
        for parameter in collector['methods']['collect']['parameters']:
            if parameter['role'] not in ('context', 'limit', 'startTime'): raise ValueError('Unsupported collector parameter role')
    for method in all_methods:
        symbol(method['owner'], True); symbol(method['name'])
        if method['invocation'] not in ('constructor', 'instance', 'static', 'kotlin_object'): raise ValueError('Unsupported invocation')
    for key in ('newGetter', 'newSetter'): symbol(methods[key]['returnType'], True)
    if methods['newWrapper']['invocation'] != 'constructor': raise ValueError('newWrapper must be a constructor')
    for key in ('createContainer', 'getContainerForBinding', 'bind', 'select', 'read'):
        if methods[key]['invocation'] != 'instance': raise ValueError('Expected instance context method: ' + key)
    gradle_path = root / 'app/build.gradle.kts'
    gradle = gradle_path.read_text(encoding='utf-8')
    min_sdk_match = re.search(r'\bminSdk(?:Version)?\s*(?:=|\()\s*(\d+)', gradle)
    if not min_sdk_match and _flutter_engine_startup:
        from .flutter_utils import _flutter_rc_min_sdk
        min_sdk_match = _flutter_rc_min_sdk(root, gradle)
    if not min_sdk_match: raise ValueError('Cannot determine host minSdk; use a literal minSdk')
    try:
        with zipfile.ZipFile(rc['aar_path']) as archive:
            if 'classes.jar' not in archive.namelist(): raise ValueError('AAR has no classes.jar')
            aar_manifest = ET.fromstring(archive.read('AndroidManifest.xml'))
            sdk = aar_manifest.find('uses-sdk')
            required_sdk = int(sdk.get('{http://schemas.android.com/apk/res/android}minSdkVersion', '1')) if sdk is not None else 1
    except (zipfile.BadZipFile, ET.ParseError, KeyError) as error:
        raise ValueError('Invalid AAR') from error
    if int(min_sdk_match[1]) < max(required_sdk, rc.get('min_sdk', 21)): raise ValueError('Host minSdk is below risk control requirement')
    kotlin = app_language == 'kotlin'

    def call(method, args='', receiver=None, generic=None):
        invocation = method['invocation']
        if invocation == 'constructor':
            return ('' if kotlin else 'new ') + method['owner'] + (f'<{generic}>' if generic else '') + '(' + args + ')'
        owner = receiver if invocation == 'instance' else method['owner']
        if not kotlin and invocation == 'kotlin_object':
            owner += '.INSTANCE'
        return owner + '.' + method['name'] + '(' + args + ')'

    def quote(value):
        return json.dumps(value, ensure_ascii=True).replace('$', '\\$') if kotlin else json.dumps(value, ensure_ascii=True)

    holder = package_name + '.integration.rc.RiskControlIntegration'
    getter_type = methods['newGetter']['returnType']
    declarations, initialization, functions, collecting, reading = [], [], [], [], []
    for f in features:
        c = manifest['collectors'][f]
        value_type = c['valueType']
        if not kotlin:
            value_type = value_type.replace('MutableMap', 'java.util.Map').replace('Map<', 'Map<').replace('MutableList', 'java.util.List').replace('List<', 'List<').replace('Any?', 'Object').replace('Any', 'Object')
        container_type = f'MutableMap<String, {value_type}>' if kotlin else f'java.util.Map<String, {value_type}>'
        wrapper = call(methods['newWrapper'], generic=value_type)
        title = f.title()
        if kotlin:
            declarations.extend([f'    @JvmField internal var {f}Container: {container_type} = HashMap()', f'    @JvmField internal val {f}Wrapper = {wrapper}', f'    @JvmField internal var {f}Getter: {getter_type}? = null'])
        else:
            declarations.extend([f'    static {container_type} {f}Container = new java.util.HashMap<>();', f'    static final {methods["newWrapper"]["owner"]}<{value_type}> {f}Wrapper = {wrapper};', f'    static {getter_type} {f}Getter;'])
        initialization.extend(f'        {name}{title}{suffix}()' + ('' if kotlin else ';') for name, suffix in [('init', 'Container'), ('inject', ''), ('register', ''), ('select', 'Getter')])
        binding = call(methods['getContainerForBinding'], receiver=f+'Wrapper')
        # Kotlin optional serializer compiles to a required nullable Java argument.
        bind_args = binding + (', null' if not kotlin and len(methods['bind'].get('parameters', [])) > 1 else '')
        setter = call(methods['bind'], bind_args, call(methods['newSetter']))
        steps = [
            (f'init{title}Container', f'{f}Container = ' + call(methods['createContainer'], receiver=f+'Wrapper')),
            (f'inject{title}', call(c['methods']['setContainer'], f+'Container')),
            (f'register{title}', call(methods['register'], quote(c['channel']['rawKey']) + ', ' + setter)),
            (f'select{title}Getter', f'{f}Getter = ' + call(methods['select'], quote(c['channel']['mappedKey']), call(methods['newGetter']))),
        ]
        for name, statement in steps:
            functions.append(f'    @DoNotInline\n    private fun {name}() {{\n        {statement}\n    }}' if kotlin else f'    @DoNotInline\n    private static void {name}() {{\n        {statement};\n    }}')
        args = []
        for parameter in c['methods']['collect']['parameters']:
            args.append({'context': 'context', 'limit': str(rc.get('sms_limit', 3000)), 'startTime': str(rc.get('sms_start_time', 0)) + 'L'}[parameter['role']])
        invocation = call(c['methods']['collect'], ', '.join(args))
        collecting.append(f'        {invocation}' + ('' if kotlin else ';'))
        read = call(methods['read'], receiver=f+'Getter')
        root_keys = [field['key'] for field in c['output']['fields'].values()]
        if not root_keys or any(not isinstance(key, str) or not key for key in root_keys):
            raise ValueError('Missing documented collector root keys')
        allowed = ', '.join(quote(key) for key in root_keys)
        allowed = f'setOf({allowed})' if kotlin else f'new java.util.HashSet<>(java.util.Arrays.asList({allowed}))'
        reading.append(f'        try {{ mergeJson({read.replace(f+"Getter.", f+"Getter?.")}.orEmpty(), payload, {allowed}) }} catch (_: Exception) {{ }}' if kotlin else f'        try {{ mergeJson({f}Getter == null ? null : {read}, payload, {allowed}); }} catch (Exception ignored) {{ }}')
    # All data lives in one separate process-global holder. Access stays package/internal.
    functions = [re.sub(r'\b(' + '|'.join(f + suffix for f in features for suffix in ('Container', 'Wrapper', 'Getter')) + r')\b', r'RiskControlDataContainer.\1', function) for function in functions]
    reading = [re.sub(r'\b(' + '|'.join(f + 'Getter' for f in features) + r')\b', r'RiskControlDataContainer.\1', line) for line in reading]
    # Blocking SDK calls are drained even after interruption/failure. A coroutine
    # cancellation cannot safely release global containers while SDK workers run.
    if kotlin:
        tasks = ',\n'.join('                java.util.concurrent.Callable<Unit> { ' + line.strip() + '; Unit }' for line in collecting)
        parallel = '''        val executor = java.util.concurrent.Executors.newFixedThreadPool(''' + str(len(features)) + ''')
        var interrupted = false
        try {
            val tasks = listOf(
''' + tasks + '''
            )
            val futures = executor.invokeAll(tasks)
            var failure: Throwable? = null
            for (future in futures) {
                try { future.get() } catch (error: java.util.concurrent.ExecutionException) {
                    if (failure == null) failure = error.cause ?: error
                }
            }
            failure?.let { throw it }
        } finally {
            executor.shutdown()
            while (!executor.isTerminated) {
                try { executor.awaitTermination(Long.MAX_VALUE, java.util.concurrent.TimeUnit.NANOSECONDS) }
                catch (_: InterruptedException) { interrupted = true }
            }
            if (interrupted) Thread.currentThread().interrupt()
        }'''
    else:
        tasks = '\n'.join('            tasks.add(() -> { ' + line.strip() + ' return null; });' for line in collecting)
        parallel = '''        java.util.concurrent.ExecutorService executor = java.util.concurrent.Executors.newFixedThreadPool(''' + str(len(features)) + ''');
        boolean interrupted = false;
        try {
            java.util.List<java.util.concurrent.Callable<Void>> tasks = new java.util.ArrayList<>();
''' + tasks + '''
            java.util.List<java.util.concurrent.Future<Void>> futures = executor.invokeAll(tasks);
            java.util.concurrent.ExecutionException failure = null;
            for (java.util.concurrent.Future<Void> future : futures) {
                try { future.get(); } catch (java.util.concurrent.ExecutionException error) {
                    if (failure == null) failure = error;
                }
            }
            if (failure != null) throw failure;
        } finally {
            executor.shutdown();
            while (!executor.isTerminated()) {
                try { executor.awaitTermination(Long.MAX_VALUE, java.util.concurrent.TimeUnit.NANOSECONDS); }
                catch (InterruptedException ignored) { interrupted = true; }
            }
            if (interrupted) Thread.currentThread().interrupt();
        }'''
    package = holder.rsplit('.', 1)[0]
    data_text = (f'package {package}\n\ninternal object RiskControlDataContainer {{\n' if kotlin else f'package {package};\n\nfinal class RiskControlDataContainer {{\n    private RiskControlDataContainer() {{ }}\n') + '\n'.join(declarations) + '\n}\n'
    if kotlin:
        text = f'''package {package}

import android.content.Context
import androidx.annotation.DoNotInline
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.withContext
import org.json.JSONObject
import org.json.JSONArray
import org.json.JSONTokener

object RiskControlIntegration {{
''' + '''    @Volatile private var initialized = false

    @DoNotInline
    @Synchronized
    fun initialize() {
        if (initialized) return
''' + '\n'.join(initialization) + '\n        initialized = true\n    }\n\n' + '\n\n'.join(functions) + '''

    @DoNotInline
    suspend fun collectData(context: Context) = withContext(Dispatchers.IO) {
        synchronized(RiskControlIntegration) { collectBlocking(context) }
    }

    @DoNotInline
    fun getData(): Map<String, Any?> {
        val payload = linkedMapOf<String, Any?>()
''' + '\n'.join(reading) + '''
        if (payload.isEmpty()) throw IllegalStateException("Risk control collection unavailable")
        return payload
    }

    @DoNotInline
    suspend fun collectSubmitInfoPayload(context: Context): Map<String, Any?> = withContext(Dispatchers.IO) {
        synchronized(RiskControlIntegration) {
            collectBlocking(context)
            getData()
        }
    }

    @DoNotInline
    private fun collectBlocking(context: Context) {
        check(initialized) { "Risk control startup initialization missing" }
''' + parallel + '''
    }

    private fun mergeJson(raw: String?, payload: MutableMap<String, Any?>, allowedKeys: Set<String>) {
        if (raw.isNullOrBlank()) return
        val decoded = JSONTokener(raw).nextValue()
        if (decoded == JSONObject.NULL) return
        require(decoded is JSONObject)
        val keys = decoded.keys()
        while (keys.hasNext()) {
            val key = keys.next()
            if (key !in allowedKeys) continue
            require(!payload.containsKey(key))
            payload[key] = jsonValue(decoded.get(key))
        }
    }

    private fun jsonValue(value: Any?): Any? = when (value) {
        null, JSONObject.NULL -> null
        is JSONObject -> linkedMapOf<String, Any?>().also { map ->
            val keys = value.keys()
            while (keys.hasNext()) { val key = keys.next(); map[key] = jsonValue(value.get(key)) }
        }
        is JSONArray -> (0 until value.length()).map { jsonValue(value.get(it)) }
        else -> value // org.json preserves Integer/Long; never coerce through Double.
    }
}
'''
    else:
        text = f'''package {package};

import android.content.Context;
import android.os.Looper;
import androidx.annotation.DoNotInline;
import org.json.JSONObject;
import org.json.JSONArray;
import org.json.JSONTokener;

public final class RiskControlIntegration {{
    private RiskControlIntegration() {{ }}
''' + '''    private static volatile boolean initialized = false;
    private static final Object initializationLock = new Object();

    @DoNotInline
    public static void initialize() {
        synchronized (initializationLock) {
            if (initialized) return;
''' + '\n'.join('    ' + line for line in initialization) + '\n            initialized = true;\n        }\n    }\n\n' + '\n\n'.join(functions) + '''
    @DoNotInline
    public static synchronized void collectData(Context context) throws Exception {
        if (Looper.myLooper() == Looper.getMainLooper()) {
            java.util.concurrent.ExecutorService executor = java.util.concurrent.Executors.newSingleThreadExecutor();
            try { executor.submit(() -> { collectBlocking(context); return null; }).get(); }
            finally { drainExecutor(executor); }
        } else { collectBlocking(context); }
    }

    private static void drainExecutor(java.util.concurrent.ExecutorService executor) {
        boolean interrupted = false;
        executor.shutdown();
        while (!executor.isTerminated()) {
            try { executor.awaitTermination(Long.MAX_VALUE, java.util.concurrent.TimeUnit.NANOSECONDS); }
            catch (InterruptedException ignored) { interrupted = true; }
        }
        if (interrupted) Thread.currentThread().interrupt();
    }

    @DoNotInline
    private static void collectBlocking(Context context) throws Exception {
        if (!initialized) throw new IllegalStateException("Risk control startup initialization missing");
''' + parallel + '''
    }

    @DoNotInline
    public static java.util.Map<String, Object> getData() {
        java.util.Map<String, Object> payload = new java.util.LinkedHashMap<>();
''' + '\n'.join(reading) + '''
        if (payload.isEmpty()) throw new IllegalStateException("Risk control collection unavailable");
        return payload;
    }

    @DoNotInline
    public static synchronized java.util.Map<String, Object> collectSubmitInfoPayload(Context context) throws Exception {
        collectData(context);
        return getData();
    }

    private static void mergeJson(String raw, java.util.Map<String, Object> payload, java.util.Set<String> allowedKeys) throws Exception {
        if (raw == null || raw.trim().isEmpty()) return;
        Object decoded = new JSONTokener(raw).nextValue();
        if (decoded == JSONObject.NULL) return;
        if (!(decoded instanceof JSONObject)) throw new IllegalArgumentException("Expected collector JSON object");
        JSONObject object = (JSONObject) decoded;
        java.util.Iterator<String> keys = object.keys();
        while (keys.hasNext()) {
            String key = keys.next();
            if (!allowedKeys.contains(key)) continue;
            if (payload.containsKey(key)) throw new IllegalArgumentException("Collector key collision");
            payload.put(key, jsonValue(object.get(key)));
        }
    }

    private static Object jsonValue(Object value) throws Exception {
        if (value == null || value == JSONObject.NULL) return null;
        if (value instanceof JSONObject) {
            JSONObject object = (JSONObject) value;
            java.util.Map<String, Object> result = new java.util.LinkedHashMap<>();
            java.util.Iterator<String> keys = object.keys();
            while (keys.hasNext()) { String key = keys.next(); result.put(key, jsonValue(object.get(key))); }
            return result;
        }
        if (value instanceof JSONArray) {
            JSONArray array = (JSONArray) value;
            java.util.List<Object> result = new java.util.ArrayList<>();
            for (int i = 0; i < array.length(); i++) result.add(jsonValue(array.get(i)));
            return result;
        }
        return value;
    }
}
'''
    gradle_path = root / 'app/build.gradle.kts'
    gradle = gradle_path.read_text(encoding='utf-8')
    if 'fileTree' not in gradle:
        gradle += '\n// Risk control AAR (keeps packaged assets and consumer rules).\ndependencies {\n    implementation(fileTree(mapOf("dir" to "libs", "include" to listOf("*.aar"))))\n}\n'
    android_path = root / 'app/src/main/AndroidManifest.xml'
    android = android_path.read_text(encoding='utf-8')
    # RC permissions are declared by the AAR and merged by the Android build.
    # Keep host declarations untouched; rc['permissions'] remains runtime policy.
    source_path = root / 'app/src/main/java' / Path(*package.split('.')) / ('RiskControlIntegration.kt' if kotlin else 'RiskControlIntegration.java')
    data_path = source_path.with_name('RiskControlDataContainer.kt' if kotlin else 'RiskControlDataContainer.java')
    writes = {source_path: text.encode(), data_path: data_text.encode(), gradle_path: gradle.encode(), android_path: android.encode(), root / 'app/libs' / Path(rc['aar_path']).name: Path(rc['aar_path']).read_bytes(), root / 'docs/risk_control_manifest.json': Path(rc['manifest_path']).read_bytes(), root / 'docs/USAGE.md': Path(rc['usage_path']).read_bytes()}
    if not _flutter_engine_startup:
        startup_writes, android = _risk_control_startup_writes(root, package_name, holder, android, kotlin)
        writes.update(startup_writes)
        writes[android_path] = android.encode()
    for path, data in writes.items():
        path.parent.mkdir(parents=True, exist_ok=True)
        if not path.exists() or path.read_bytes() != data:
            path.write_bytes(data)
    return {'generatedFiles': sorted(str(p.relative_to(root)) for p in writes), 'holder': holder, 'collectMethod': 'collectData', 'readMethod': 'getData', 'status': 'installed'}


def render_java_android_binding_sources(package_name, api_manifest, bindings, local_config=None):
    """Native typed SDK invocation; no Kotlin transpilation or reflection.

    Invocation/DTO types come from the SDK manifest. Unsupported protobuf DTO
    shapes fail explicitly rather than manufacturing a Java request contract.
    """
    if str(api_manifest.get('language', '')).lower() != 'java':
        raise ValueError('Native Java integration requires a Java SDK manifest')
    api_package = api_manifest['packageName']
    quote = lambda value: json.dumps(str(value), ensure_ascii=True)
    def identifier(value):
        name = re.sub(r'[^A-Za-z0-9_]', '_', value)
        if not name or name[0].isdigit(): name = 'field_' + name
        if name in {'class', 'public', 'private', 'final', 'new', 'return', 'void', 'int', 'long'}: name += '_'
        return name
    def java_type(value):
        value = str(value or 'String').replace('?', '')
        for old, new in [('MutableMap', 'java.util.Map'), ('MutableList', 'java.util.List'), ('ByteArray', 'byte[]'), ('Any', 'Object'), ('Int', 'Integer'), ('Map', 'java.util.Map'), ('List', 'java.util.List'), ('File', 'java.io.File'), ('BigDecimal', 'java.math.BigDecimal')]:
            value = re.sub(r'(?<![\w.])' + old + r'\b', new, value)
        return value
    apis = {api['originUri']: api for api in api_manifest.get('apis', [])}
    getters = []
    seen = set()
    for api in apis.values():
        entity = api.get('responseEntity')
        if not entity or entity in seen or entity in {'String', 'ByteArray'}: continue
        seen.add(entity)
        cases = []
        for field in api.get('responseFields', []):
            key = field.get('path') or field.get('name')
            if not key or '.' in key or int(field.get('depth') or 1) != 1 or ('obfuscatedPath' in field and not field['obfuscatedPath']): continue
            name = identifier(field.get('name') or key)
            cases.append(f'            case {quote(key)}: return (({api_package}.generated.entity.{entity}) target).get{name[:1].upper()+name[1:]}();')
        getters.append(f'        if (target instanceof {api_package}.generated.entity.{entity}) {{ switch (key) {{\n' + '\n'.join(cases) + '\n            default: return null;\n        } }')
    flows = []
    for binding in bindings:
        binding_id = str(binding.get('id') or '')
        selected = binding.get('selectedApi') or {}
        origin = str(selected.get('originUri') or binding.get('originUri') or '')
        steps = binding.get('steps') or [dict(originUri=origin, requestMapping=binding.get('requestMapping', []))]
        prior = {}
        def step_code(step, index, error=False):
            uri = step['originUri']
            api = apis[uri]
            if str(api.get('protocol', '')).upper() in {'PB', 'PROTOBUF'}:
                raise ValueError('Java protobuf binding DTO requires an explicit builder contract: ' + uri)
            key = ('onErrorStep' if error else 'step') + str(index)
            variable = ('errorRequest' if error else 'request') + str(index)
            response = ('errorResponse' if error else 'response') + str(index)
            lines = []
            if uri == '/util/submitInfo':
                lines.append(f'            java.util.Map<String,Object> {variable} = sources.integrationPoints.collectSubmitInfoPayload({quote(binding_id)}, sources);')
            else:
                fields = {f.get('path') or f['name']: f for f in api.get('requestFields', [])}
                lines.append(f'            {api_package}.generated.entity.{api["requestEntity"]} {variable} = new {api_package}.generated.entity.{api["requestEntity"]}();')
                for mapping in step.get('requestMapping', []):
                    target = str(mapping.get('target') or '').removeprefix('request.')
                    candidates = [f for path, f in fields.items() if target in {path, f.get('name'), f.get('obfuscatedPath')}]
                    if len(candidates) != 1: raise ValueError('Unresolved Java request mapping: ' + target)
                    field = candidates[0]
                    if '.' in str(field.get('path') or '') or int(field.get('depth') or 1) != 1:
                        raise ValueError('Nested Java request mapping requires an explicit DTO adapter: ' + target)
                    source = str(mapping.get('source') or '')
                    if source.startswith('response.'):
                        rest = source[9:]
                        parts = rest.rsplit('.', 1)
                        ref = prior.get(parts[0], parts[0]) if len(parts) == 2 else ('step' + str(index - 1))
                        expr = f'property(result.stepResponses.get({quote(ref)}), {quote(parts[-1])})'
                    else:
                        expr = f'sources.value({quote(source)})'
                    name = identifier(field['name'])
                    lines.append(f'            {variable}.set{name[:1].upper()+name[1:]}(({java_type(field.get("type"))}) convert({expr}, {quote(field.get("type") or "String")}));')
            call = f'new {api_package}.generated.{api["id"]}Api(apiClient).execute({variable})'
            if uri == '/user/getUserFullInfo': call = f'AppBindingPersistentStore.userFullInfo(() -> {call})'
            lines += [f'            Object {response} = {call};', f'            result.{"onErrorStepResponses" if error else "stepResponses"}.put({quote(key)}, {response});', f'            sources.callbacks.onStepSuccess({quote(binding_id)}, {quote(key)}, {response});']
            if not error:
                if uri == origin or (not origin and index == len(steps)):
                    lines.append(f'            result.primaryResponse = {response};')
                prior.setdefault(uri, key)
                if uri == '/security/initDeviceSeed':
                    lines.append(f'            sources.persistDeviceSeed({response});')
                if binding_id == 'register.otp_input.onValueChange' and uri == '/security/verifySmsCodeForOTP':
                    lines.append(f'            if (!Boolean.TRUE.equals(convert(property({response}, "flag"), "Boolean"))) return result;')
            return '\n'.join(lines)
        main = '\n'.join(step_code(step, i) for i, step in enumerate(steps, 1))
        errors = '\n'.join('            if (sources.errorPolicy.shouldRunOnErrorStep(' + quote(binding_id) + ', ' + quote('onErrorStep'+str(i)) + ', errorValue)) {\n' + step_code(step, i, True) + '\n            }' for i, step in enumerate(binding.get('onErrorSteps') or [], 1))
        flows.append(f'''        case {quote(binding_id)}: {{
            BindingApiFlowResult result = new BindingApiFlowResult();
            try {{
{main}
            }} catch (Exception failure) {{
                Object errorValue = failure;
{errors}
                throw failure;
            }}
            Object errorValue = result.primaryResponse;
{errors}
            return result;
        }}''')
    code = f'''package {package_name}.integration.api;

public final class AppApiBindingCoordinator {{
    private final {api_package}.SdkApiClient apiClient;
    private final BindingValueSources sources;
    public AppApiBindingCoordinator(android.content.Context context, {api_package}.SdkApiClient apiClient, BindingValueSources sources) {{
        this.apiClient = apiClient; this.sources = sources;
        android.content.Context app = context.getApplicationContext();
        apiClient.setRequestHeadersProvider(() -> AppBindingPersistentStore.requestHeaders(app, {api_package}.generated.SdkDefaultHeaders.AUTHORIZATION_HEADER_NAME));
    }}
    public BindingApiFlowResult execute(String bindingId) throws Exception {{
        switch (bindingId) {{
''' + '\n'.join(flows) + '''
        default: throw new IllegalArgumentException("Unknown binding: " + bindingId);
        }
    }
    public static Object property(Object target, String key) {
        if (target == null) return null;
        if (target instanceof java.util.Map) return ((java.util.Map<?,?>) target).get(key);
''' + '\n'.join(getters) + '''
        if (target instanceof String || target instanceof Number || target instanceof Boolean || target instanceof byte[] || target instanceof java.util.Collection) return null;
        throw new IllegalArgumentException("Unsupported response adapter");
    }
    public static Object convert(Object value, String type) {
        if (value == null) return null;
        switch (type.replace("?", "")) {
        case "String": return String.valueOf(value);
        case "Int": case "Integer": return value instanceof Number ? ((Number)value).intValue() : Integer.valueOf(value.toString());
        case "Long": return value instanceof Number ? ((Number)value).longValue() : Long.valueOf(value.toString());
        case "Double": return value instanceof Number ? ((Number)value).doubleValue() : Double.valueOf(value.toString());
        case "Float": return value instanceof Number ? ((Number)value).floatValue() : Float.valueOf(value.toString());
        case "Boolean": return value instanceof Number ? ((Number)value).intValue() != 0 : value instanceof Boolean ? value : "true".equalsIgnoreCase(value.toString()) || "1".equals(value.toString());
        default: return value;
        }
    }
}
'''
    config = '\n'.join(f'        localConfig.put({quote(k)}, {quote(v)});' for k, v in sorted((local_config or {}).items()))
    sources = f'''package {package_name}.integration.api;
public final class BindingValueSources {{
    public interface Source {{ Object value(String key); }}
    public interface IntegrationPoints {{ java.util.Map<String,Object> collectSubmitInfoPayload(String bindingId, BindingValueSources sources) throws Exception; }}
    public interface Callbacks {{ void onStepSuccess(String bindingId, String stepId, Object response) throws Exception; }}
    public interface ErrorPolicy {{ boolean shouldRunOnErrorStep(String bindingId, String stepId, Object response); }}
    public final java.util.Map<String,Source> providers = new java.util.LinkedHashMap<>();
    public final java.util.Map<String,Object> localConfig = new java.util.LinkedHashMap<>();
    public IntegrationPoints integrationPoints = (id, values) -> {{ throw new IllegalStateException("SubmitInfo collection integration point is not implemented"); }};
    public Callbacks callbacks = (id, step, response) -> {{ }};
    public ErrorPolicy errorPolicy = (id, step, response) -> {{ throw new IllegalStateException("Explicit onErrorStep policy is not attached"); }};
    private final android.content.Context context;
    public BindingValueSources(android.content.Context context) {{
        this.context = context.getApplicationContext();
{config}
        providers.put("session", key -> AppBindingPersistentStore.snapshot(this.context).get(key));
        providers.put("cache", key -> AppBindingPersistentStore.snapshot(this.context).get(key));
        providers.put("flow", key -> AppBindingPersistentStore.flowSnapshot().get(key));
        providers.put("localConfig", key -> localConfig.get(key));
        providers.put("device", key -> "androidId".equals(key) ? android.provider.Settings.Secure.getString(this.context.getContentResolver(), android.provider.Settings.Secure.ANDROID_ID) : null);
        providers.put("computed", key -> {{
            long timestamp = System.currentTimeMillis() / 1000L;
            if ("currentTimestampSeconds".equals(key)) return timestamp;
            if ("anonymousToken".equals(key)) {{
                Object seed = AppBindingPersistentStore.snapshot(this.context).get("anonymousTokenSeed");
                if (seed == null || seed.toString().trim().isEmpty()) return null;
                try {{ byte[] digest = java.security.MessageDigest.getInstance("SHA-1").digest((this.context.getApplicationInfo().packageName + seed + timestamp).getBytes(java.nio.charset.StandardCharsets.UTF_8));
                    return android.util.Base64.encodeToString(digest, android.util.Base64.NO_WRAP);
                }} catch (java.security.NoSuchAlgorithmException error) {{ throw new IllegalStateException(error); }}
            }}
            return null;
        }});
    }}
    public Object value(String expression) {{
        if (expression.startsWith("constant(")) {{
            String literal = expression.substring(9, expression.length() - 1).trim();
            if ((literal.startsWith("'") && literal.endsWith("'")) || (literal.startsWith("\\\"") && literal.endsWith("\\\""))) return literal.substring(1, literal.length() - 1);
            return literal;
        }}
        if (expression.startsWith("constant.")) return expression.substring(9);
        int dot = expression.indexOf('.');
        if (dot < 0) throw new IllegalArgumentException("Unresolved binding source: " + expression);
        Source source = providers.get(expression.substring(0, dot));
        if (source == null) throw new IllegalArgumentException("Missing binding source: " + expression);
        return source.value(expression.substring(dot + 1));
    }}
    public void persistDeviceSeed(Object response) {{
        java.util.Map<String,Object> values = new java.util.LinkedHashMap<>();
        values.put("anonymousTokenSeed", AppApiBindingCoordinator.property(response, "seed"));
        values.put("deviceId", AppApiBindingCoordinator.property(response, "deviceId"));
        AppBindingPersistentStore.putAll(context, values);
    }}
}}
'''
    result = f'''package {package_name}.integration.api;
public final class BindingApiFlowResult {{
    public Object primaryResponse;
    public final java.util.Map<String,Object> stepResponses = new java.util.LinkedHashMap<>();
    public final java.util.Map<String,Object> onErrorStepResponses = new java.util.LinkedHashMap<>();
    public Object value(String key) {{
        Object value = AppApiBindingCoordinator.property(primaryResponse, key);
        if (value != null) return value;
        java.util.List<Object> values = new java.util.ArrayList<>(stepResponses.values());
        java.util.Collections.reverse(values);
        for (Object response : values) {{ value = AppApiBindingCoordinator.property(response, key); if (value != null) return value; }}
        values = new java.util.ArrayList<>(onErrorStepResponses.values()); java.util.Collections.reverse(values);
        for (Object response : values) {{ value = AppApiBindingCoordinator.property(response, key); if (value != null) return value; }}
        return null;
    }}
    public String stringValue(String key) {{ Object value = value(key); return value == null ? null : value.toString(); }}
    public Boolean booleanValue(String key) {{ return (Boolean) AppApiBindingCoordinator.convert(value(key), "Boolean"); }}
    public String primaryStringValue(String key) {{ Object value = AppApiBindingCoordinator.property(primaryResponse, key); return value == null ? null : value.toString(); }}
    public Boolean stepBooleanValue(String step, String key) {{ return (Boolean) AppApiBindingCoordinator.convert(AppApiBindingCoordinator.property(stepResponses.get(step), key), "Boolean"); }}
}}
'''
    return {'AppApiBindingCoordinator.java': code, 'BindingValueSources.java': sources, 'BindingApiFlowResult.java': result,
            'AppBindingPersistentStore.java': render_java_binding_persistent_store(package_name)}


def render_java_binding_persistent_store(package_name):
    """App-owned session/permission/cache persistence shared by native wiring."""
    return f'''package {package_name}.integration.api;
public final class AppBindingPersistentStore {{
    private AppBindingPersistentStore() {{ }}
    private static final String PREFS_NAME = "app_binding_persistent_store";
    private static final java.util.Set<String> SESSION_KEYS = new java.util.HashSet<>(java.util.Arrays.asList("token", "userId", "customerId", "mobile", "smsCode"));
    private static final java.util.Map<String,Object> FLOW = new java.util.LinkedHashMap<>();
    private static Object cachedUserFullInfo;
    public interface Loader {{ Object load() throws Exception; }}
    public static synchronized Object userFullInfo(Loader loader) throws Exception {{ if (cachedUserFullInfo == null) cachedUserFullInfo = loader.load(); return cachedUserFullInfo; }}
    private static android.content.SharedPreferences prefs(android.content.Context context) {{ return context.getApplicationContext().getSharedPreferences(PREFS_NAME, android.content.Context.MODE_PRIVATE); }}
    public static synchronized void putFlow(String key, Object value) {{ if (value == null) FLOW.remove(key); else FLOW.put(key, value); }}
    public static synchronized java.util.Map<String,Object> flowSnapshot() {{ return new java.util.LinkedHashMap<>(FLOW); }}
    public static java.util.Map<String,Object> snapshot(android.content.Context context) {{ return new java.util.LinkedHashMap<>(prefs(context).getAll()); }}
    public static void putAll(android.content.Context context, java.util.Map<String,Object> values) {{
        android.content.SharedPreferences.Editor editor = prefs(context).edit();
        for (java.util.Map.Entry<String,Object> item : values.entrySet()) {{ Object value = item.getValue(); if (value == null) continue;
            if (value instanceof Boolean) editor.putBoolean(item.getKey(), (Boolean)value); else editor.putString(item.getKey(), value.toString());
        }}
        editor.apply();
    }}
    public static synchronized void saveSession(android.content.Context context, java.util.Map<String,Object> values, boolean allowExistingToken) {{
        java.util.Map<String,Object> session = allowExistingToken ? snapshot(context) : new java.util.LinkedHashMap<>();
        for (java.util.Map.Entry<String,Object> item : values.entrySet()) if (item.getValue() != null && !item.getValue().toString().trim().isEmpty()) session.put(item.getKey(), item.getValue());
        Object token = session.get("token");
        if (!(token instanceof String) || token.toString().trim().isEmpty()) throw new IllegalArgumentException("Authentication response is missing a token");
        android.content.SharedPreferences.Editor editor = prefs(context).edit();
        for (String key : SESSION_KEYS) {{ editor.remove(key); if (session.get(key) != null) editor.putString(key, session.get(key).toString()); }}
        if (!editor.commit()) throw new IllegalStateException("Unable to persist authentication session");
        cachedUserFullInfo = null; for (String key : SESSION_KEYS) {{ FLOW.remove(key); if (session.get(key) != null) FLOW.put(key, session.get(key)); }}
    }}
    public static synchronized void clearSession(android.content.Context context) {{
        android.content.SharedPreferences.Editor editor = prefs(context).edit();
        for (String key : SESSION_KEYS) {{ editor.remove(key); FLOW.remove(key); }}
        cachedUserFullInfo = null;
        if (!editor.commit()) throw new IllegalStateException("Unable to clear authentication session");
    }}
    public static java.util.Map<String,String> requestHeaders(android.content.Context context, String name) {{
        String token = prefs(context).getString("token", null);
        return token == null || token.trim().isEmpty() ? java.util.Collections.emptyMap() : java.util.Collections.singletonMap(name, "Bearer " + token);
    }}
    public static void markPermissionAccepted(android.content.Context context) {{ if (!prefs(context).edit().putBoolean("permissionAccepted", true).commit()) throw new IllegalStateException("Unable to persist permission acceptance"); }}
    public static boolean isPermissionAccepted(android.content.Context context) {{ return prefs(context).getBoolean("permissionAccepted", false); }}
    public static boolean isLoggedIn(android.content.Context context) {{ String token = prefs(context).getString("token", null); return token != null && !token.trim().isEmpty(); }}
}}
'''


def render_java_android_binding_action(package_name):
    """Lifecycle-bound direct-request/background action, used by API and RC."""
    return f'''package {package_name}.integration.api;
public final class AndroidBindingAction implements Runnable, androidx.lifecycle.LifecycleEventObserver {{
    public interface Work {{ void run() throws Exception; }}
    private final android.view.View button;
    private final String[] permissions;
    private final Work work;
    private final java.util.function.Consumer<Exception> onError;
    private final java.util.concurrent.ExecutorService executor = java.util.concurrent.Executors.newSingleThreadExecutor();
    private final android.os.Handler main = new android.os.Handler(android.os.Looper.getMainLooper());
    private final androidx.activity.result.ActivityResultLauncher<String[]> launcher;
    private java.util.concurrent.Future<?> pending;
    private volatile boolean busy, disposed;
    public void dispatchResult(Runnable result) {{ main.post(() -> {{ if (!disposed) {{ try {{ result.run(); }} catch (RuntimeException error) {{ finish(error); }} }} }}); }}
    public AndroidBindingAction(androidx.activity.result.ActivityResultCaller caller, androidx.lifecycle.LifecycleOwner owner,
            android.view.View button, String[] permissions, Work work, java.util.function.Consumer<Exception> onError) {{
        this.button = button; this.permissions = permissions.clone(); this.work = work; this.onError = onError;
        launcher = permissions.length == 0 ? null : caller.registerForActivityResult(new androidx.activity.result.contract.ActivityResultContracts.RequestMultiplePermissions(), result -> {{
            if (!busy || disposed) return;
            for (String permission : this.permissions) if (!Boolean.TRUE.equals(result.get(permission))) {{ finish(new SecurityException("Required permission denied or cancelled")); return; }}
            execute();
        }});
        owner.getLifecycle().addObserver(this);
    }}
    @Override public void run() {{
        if (disposed || busy) return;
        busy = true; button.setEnabled(false);
        try {{ if (permissions.length == 0) execute(); else launcher.launch(permissions); }} catch (Exception error) {{ finish(error); }}
    }}
    private void execute() {{
        pending = executor.submit(() -> {{ Exception failure = null;
            try {{ work.run(); }} catch (Exception error) {{ failure = error; }}
            final Exception result = failure; main.post(() -> finish(result));
        }});
    }}
    private void finish(Exception error) {{
        busy = false; button.setEnabled(true);
        if (!disposed && error != null) onError.accept(error);
    }}
    @Override public void onStateChanged(androidx.lifecycle.LifecycleOwner owner, androidx.lifecycle.Lifecycle.Event event) {{
        if (event == androidx.lifecycle.Lifecycle.Event.ON_DESTROY) {{
            disposed = true; if (pending != null) pending.cancel(true); executor.shutdownNow(); if (launcher != null) launcher.unregister(); finish(null); owner.getLifecycle().removeObserver(this);
        }}
    }}
}}
'''


def complete_java_otp_model(code):
    """Upgrade only empty/producer-placeholder OTP actions, preserving real paths."""
    from .compose_utils import _compose_vm_mask, _compose_vm_close
    if 'void onOtpVerificationFinished(' in code:
        return code, []
    mask = _compose_vm_mask(code)
    countdown = next((name for name in ('countdown', 'resendCountdown')
                      if re.search(r'\bint\s+' + name + r'\b', mask)), None)
    if not countdown or not re.search(r'\bString\s+otpCode\b', mask) or 'resetCountdown(' not in mask:
        return code, [{'reason': 'otp_state_and_cooldown_contract_required'}]
    bodies = {
        'updateOtp': '''if (bindingOtpVerifying || bindingOtpSending) return;
        otpCode = value == null ? "" : value.replaceAll("[^0-9]", "");
        if (otpCode.length() > 4) otpCode = otpCode.substring(0, 4);
        if (otpCode.length() != 4) { bindingLastOtp = null; return; }
        verify();''',
        'verify': '''if (bindingOtpVerifying || bindingOtpSending || otpCode.length() != 4 || otpCode.equals(bindingLastOtp)) return;
        bindingOtpVerifying = true; bindingLastOtp = otpCode;
        try { if (bindingActionVerify == null) throw new IllegalStateException("OTP verification not attached"); bindingActionVerify.run(); }
        catch (RuntimeException error) { onOtpVerificationFinished(false); throw error; }''',
        'resend': f'''if ({countdown} != 0 || bindingOtpVerifying || bindingOtpSending) return;
        bindingOtpSending = true;
        try {{ if (bindingActionResend == null) throw new IllegalStateException("OTP resend not attached"); bindingActionResend.run(); }}
        catch (RuntimeException error) {{ onOtpSendFinished(false); throw error; }}''',
    }
    edits = []
    for name, body in bodies.items():
        signature = r'\bvoid\s+' + name + (r'\s*\(\s*String\s+(\w+)\s*\)' if name == 'updateOtp' else r'\s*\(\s*\)') + r'\s*\{'
        matches = list(re.finditer(signature, mask))
        if len(matches) != 1:
            return code, [{'reason': 'unique_otp_method_required', 'method': name}]
        match = matches[0]; opening = mask.index('{', match.start()); closing = _compose_vm_close(mask, opening)
        executable = mask[opening + 1:closing].strip()
        if closing < 0 or executable:
            return code, [{'reason': 'implemented_otp_path_preserved', 'method': name}]
        if name == 'updateOtp': body = re.sub(r'\bvalue\b', match[1], body)
        edits.append((opening + 1, closing, '\n        ' + body + '\n    '))
    for start, end, body in sorted(edits, reverse=True):
        code = code[:start] + body + code[end:]
    additions = '''
    private boolean bindingOtpVerifying, bindingOtpSending;
    private String bindingLastOtp;
    private Runnable bindingActionVerify, bindingActionResend;
    public void setBindingActionVerify(Runnable action) { bindingActionVerify = action; }
    public void setBindingActionResend(Runnable action) { bindingActionResend = action; }
    public void onOtpVerificationFinished(boolean successful) { bindingOtpVerifying = false; if (!successful) bindingLastOtp = null; }
    public void onOtpSendFinished(boolean successful) { bindingOtpSending = false; if (successful) { otpCode = ""; bindingLastOtp = null; resetCountdown(); } }
'''
    at = code.rfind('}')
    return code[:at] + additions + code[at:], []


def apply_java_android_binding_wiring(project_dir, package_name, bindings, permissions=(), *, api_enabled=True, rc_enabled=True, api_manifest=None):
    """Wire proven native callbacks; preserve implemented page-model methods.

    Unknown components, overloaded callbacks and navigation contracts remain
    explicitly unresolved. Never match translated labels or invent destinations.
    """
    from .compose_utils import _compose_vm_mask, _compose_vm_close
    rc_events = [binding for binding in bindings if not api_enabled or 'integrationPoint.collectSubmitInfoPayload' in json.dumps(binding)]
    if rc_enabled and len(rc_events) > 1:
        raise ValueError('Java risk control requires a unique collectSubmitInfoPayload insertion point')
    if api_enabled and api_manifest is None:
        raise ValueError('Java API wiring requires api_manifest')
    root = Path(project_dir) / 'app/src/main/java'
    destination = root / package_to_path(package_name + '.integration.api')
    report = {'wired': [], 'unresolved': [], 'generatedFiles': []}
    if not bindings and not api_enabled:
        report['unresolved'].append({'reason': 'explicit_collectSubmitInfoPayload_page_event_required'})
    pages = sorted(p for p in root.rglob('*.java') if re.search(r'class\s+\w+\s+extends\s+(?:[\w.]+\.)?(?:AppCompatActivity|ComponentActivity|Fragment)\b', p.read_text()))
    def write(path, text):
        path.parent.mkdir(parents=True, exist_ok=True)
        if not path.exists() or path.read_text() != text: path.write_text(text, encoding='utf-8')
        report['generatedFiles'].append(str(path))
    write(destination / 'AndroidBindingAction.java', render_java_android_binding_action(package_name))
    if not api_enabled: write(destination / 'AppBindingPersistentStore.java', render_java_binding_persistent_store(package_name))
    for binding in bindings:
        binding_id = str(binding.get('id') or '')
        if api_enabled and binding.get('onErrorSteps'):
            report['unresolved'].append({'id': binding_id, 'reason': 'explicit_on_error_step_policy_required'}); continue
        if api_enabled and any(key in binding for key in ('resultMapping', 'responseMapping', 'onSuccess', 'onError')):
            report['unresolved'].append({'id': binding_id, 'reason': 'custom_result_error_policy_requires_explicit_adapter'}); continue
        screen = normalize_screen_id(binding.get('screen') or '')
        candidates = [p for p in pages if normalize_screen_id(re.sub(r'(Activity|Fragment)$', '', p.stem)) == screen]
        binding_id = str(binding.get('id') or '')
        if len(candidates) != 1:
            report['unresolved'].append({'id': binding_id, 'reason': 'unique_native_page_required'}); continue
        path = candidates[0]
        code = path.read_text()
        masked = _compose_vm_mask(code)
        component = snake_case_to_camel_case(str(binding.get('componentId') or ''))
        pattern = r'(?P<button>(?:binding\.)?' + re.escape(component) + r'(?:\.getRoot\(\))?)\.setOnClickListener\(\s*\w+\s*->\s*(?:\{\s*)?(?P<vm>\w+)\.(?P<method>\w+)\(\s*\)\s*;?\s*(?:\})?\s*\);'
        watchers = []
        otp_event = screen in {normalize_screen_id('login_by_otp'), 'register'} and binding.get('event') == 'onValueChange' and 'otp' in component.lower()
        if otp_event:
            pattern = r'(?P<vm>\w+)\.(?P<method>updateOtp)\(\s*\w+\.toString\(\)\s*\)\s*;'
            callbacks = list(re.finditer(pattern, masked))
            watchers = list(re.finditer(r'(?P<button>(?:binding\.)?' + re.escape(component) + r')\.addTextChangedListener\(', masked))
            if len(watchers) != 1:
                report['unresolved'].append({'id': binding_id, 'reason': 'unique_otp_textwatcher_required'}); continue
        elif binding.get('event') == 'onLoad':
            pattern = r'(?P<vm>\w+)\.(?P<method>onLoad|load|loadData)\(\s*\)\s*;'
            callbacks = list(re.finditer(pattern, masked))
        else:
            callbacks = list(re.finditer(pattern, masked)) if component else []
        if len(callbacks) != 1:
            report['unresolved'].append({'id': binding_id, 'reason': 'unique_component_to_viewmodel_callback_required'}); continue
        callback = callbacks[0]
        if otp_event:
            watcher_open = masked.find('{', watchers[0].end())
            watcher_close = _compose_vm_close(masked, watcher_open) if watcher_open >= 0 else -1
            watcher_call_open = watchers[0].end() - 1
            watcher_call_close = -1
            depth = 0
            for index in range(watcher_call_open, len(masked)):
                if masked[index] == '(': depth += 1
                elif masked[index] == ')':
                    depth -= 1
                    if depth == 0:
                        watcher_call_close = index; break
            if not (watchers[0].end() <= watcher_open < callback.start() < watcher_close < watcher_call_close):
                report['unresolved'].append({'id': binding_id, 'reason': 'otp_callback_must_belong_to_component_textwatcher'}); continue
        vm_var, method = callback['vm'], callback['method']
        model_decl = re.search(r'\b(\w+ViewModel)\s+' + re.escape(vm_var) + r'\b', masked)
        model_paths = list(root.rglob(model_decl[1] + '.java')) if model_decl else []
        if len(model_paths) != 1:
            report['unresolved'].append({'id': binding_id, 'reason': 'page_owned_viewmodel_required'}); continue
        vm_path = model_paths[0]; vm_code = vm_path.read_text(); vm_mask = _compose_vm_mask(vm_code)
        text_view = ''
        permission_render = screen == 'permission' and binding.get('event') == 'onLoad'
        if permission_render:
            targets = list(re.finditer(r'\b(?:android\.widget\.)?TextView\s+(\w+)\s*[;=]', masked))
            api = next((entry for entry in (api_manifest or {}).get('apis', []) if entry.get('originUri') == (binding.get('selectedApi') or {}).get('originUri')), {})
            if len(targets) != 1 or api.get('responseEntity') != 'String':
                report['unresolved'].append({'id': binding_id, 'reason': 'unique_permission_textview_and_string_response_required'}); continue
            text_view = targets[0][1]
            code = re.sub(r'\b' + re.escape(text_view) + r'\.setText\(\s*"(?:[^"\\]|\\.)*"\s*\)\s*;', text_view + '.setText("");', code)
            if 'void onPermissionContentLoaded(' not in vm_code:
                at = vm_code.rfind('}')
                vm_code = vm_code[:at] + '\n    public final androidx.lifecycle.MutableLiveData<String> permissionContent = new androidx.lifecycle.MutableLiveData<>("");\n    public void onPermissionContentLoaded(String value) { permissionContent.setValue(value == null ? "" : value); }\n' + vm_code[at:]
            masked = _compose_vm_mask(code); callback = list(re.finditer(pattern, masked))[0]
            vm_mask = _compose_vm_mask(vm_code)
        profile_render = screen in {'profile', 'personal'} and binding.get('event') == 'onLoad' and 'updateProfileMobile(' in vm_code
        profile_setup = ''
        if profile_render:
            assignment = re.search(r'void\s+updateProfileMobile\s*\(\s*String\s+(\w+)\s*\)\s*\{\s*this\.(\w+)\s*=\s*\1\s*==\s*null\s*\?\s*""\s*:\s*\1\s*;', vm_code)
            if assignment:
                assignment_end = _compose_vm_close(_compose_vm_mask(vm_code), vm_code.index('{', assignment.start()))
                remaining = _compose_vm_mask(vm_code)[assignment.end():assignment_end].strip()
                if remaining and not re.fullmatch(r'profileMobile\.setValue\(this\.' + re.escape(assignment[2]) + r'\);', remaining): assignment = None
            if assignment:
                field = assignment[2]
                vm_code = re.sub(r'(\bString\s+' + re.escape(field) + r'\s*=\s*)"(?:[^"\\]|\\.)*"', r'\1""', vm_code)
                if 'profileMobile.setValue(' not in vm_code:
                    vm_code = re.sub(r'(this\.' + re.escape(field) + r'\s*=\s*' + assignment[1] + r'\s*==\s*null\s*\?\s*""\s*:\s*' + assignment[1] + r'\s*;)', r'\1 profileMobile.setValue(this.' + field + ');', vm_code)
                    at = vm_code.rfind('}'); vm_code = vm_code[:at] + '\n    public final androidx.lifecycle.MutableLiveData<String> profileMobile = new androidx.lifecycle.MutableLiveData<>("");\n' + vm_code[at:]
                getter = 'get' + field[:1].upper() + field[1:]
                renders = list(re.finditer(r'(\w+)\.setText\(\s*' + re.escape(vm_var) + r'\.' + getter + r'\(\s*\)\s*\)\s*;', code))
                if len(renders) == 1:
                    profile_setup = f'{vm_var}.profileMobile.observe(' + ('getViewLifecycleOwner()' if 'Fragment' in path.stem else 'this') + f', value -> {renders[0][1]}.setText({vm_var}.{getter}()));\n'
                else: report['unresolved'].append({'id': binding_id, 'reason': 'profile_response_textview_required'})
            else: report['unresolved'].append({'id': binding_id, 'reason': 'profile_custom_state_adapter_preserved'})
            vm_mask = _compose_vm_mask(vm_code)
        otp_model = otp_event or (screen in {normalize_screen_id('login_by_otp'), 'register'} and method == 'resend')
        if otp_model:
            vm_code, otp_issues = complete_java_otp_model(vm_code)
            if otp_issues:
                report['unresolved'].extend(dict(item, id=binding_id) for item in otp_issues); continue
            if otp_event: method = 'verify'
            vm_mask = _compose_vm_mask(vm_code)
        methods = list(re.finditer(r'\bvoid\s+' + re.escape(method) + r'\s*\(\s*\)\s*\{', vm_mask))
        if len(methods) != 1:
            report['unresolved'].append({'id': binding_id, 'reason': 'unique_zero_argument_callback_required'}); continue
        opening = vm_mask.index('{', methods[0].start()); closing = _compose_vm_close(vm_mask, opening)
        if closing < 0:
            report['unresolved'].append({'id': binding_id, 'reason': 'malformed_viewmodel_callback'}); continue
        body = vm_mask[opening+1:closing].strip()
        action_field = 'bindingAction' + method[:1].upper() + method[1:]
        if not otp_model and body and body != f'if ({action_field} != null) {action_field}.run();':
            report['unresolved'].append({'id': binding_id, 'reason': 'implemented_viewmodel_callback_preserved'}); continue
        if not otp_model:
            vm_code = vm_code[:opening+1] + f' if ({action_field} != null) {action_field}.run(); ' + vm_code[closing:]
        setter = 'set' + action_field[:1].upper() + action_field[1:]
        if setter not in vm_code:
            insertion = vm_code.rfind('}')
            vm_code = vm_code[:insertion] + f'\n    private Runnable {action_field};\n    public void {setter}(Runnable bindingAction) {{ this.{action_field} = bindingAction; }}\n' + vm_code[insertion:]
        button = watchers[0]['button'] if otp_event else code[callback.start('button'):callback.end('button')] if binding.get('event') != 'onLoad' else ('requireView()' if 'Fragment' in path.stem else 'getWindow().getDecorView()')
        is_fragment = bool(re.search(r'extends\s+(?:[\w.]+\.)?Fragment\b', masked))
        context = 'requireContext()' if is_fragment else 'this'
        owner = 'getViewLifecycleOwner()' if is_fragment else 'this'
        quote = lambda value: json.dumps(str(value))
        action_name = 'nativeBinding' + method[:1].upper() + method[1:]
        needed = list(permissions) if rc_enabled and (not api_enabled or '/util/submitInfo' in json.dumps(binding)) else []
        if is_fragment and needed:
            report['unresolved'].append({'id': binding_id, 'reason': 'fragment_permission_registration_requires_precreate_contract'}); continue
        navigation_only = binding.get('nativeNavigation', False)
        if navigation_only:
            navigation, issues = java_android_navigation_call(project_dir, package_name, binding, vm_var, vm_code, context)
            if issues:
                report['unresolved'].extend(dict(item, id=binding_id) for item in issues); continue
            work = navigation
            hook = ''
        elif api_enabled:
            work = f'''{package_name}.integration.api.BindingValueSources sources = new {package_name}.integration.api.BindingValueSources({context});
                {package_name}.integration.api.AppApiBindingCoordinator coordinator = new {package_name}.integration.api.AppApiBindingCoordinator({context}, {api_manifest['packageName']}.{api_manifest.get('sdkName') or 'NetworkUtils'}.create().getApiClient(), sources);'''
            if rc_enabled and needed or (rc_enabled and '/util/submitInfo' in json.dumps(binding)):
                work += f'\n                sources.integrationPoints = (id, values) -> {package_name}.integration.rc.RiskControlIntegration.collectSubmitInfoPayload({context}.getApplicationContext());'
            # State providers and result policies must be proven separately.
            keys = set(re.findall(r'"source"\s*:\s*"state\.([\w]+)"', json.dumps(binding)))
            state_cases = []
            for key in sorted(keys):
                getter = 'get' + key[:1].upper() + key[1:]
                if re.search(r'\b' + getter + r'\s*\(\s*\)', vm_code): state_cases.append(f'case {quote(key)}: return {vm_var}.{getter}();')
                else: report['unresolved'].append({'id': binding_id, 'reason': 'state_getter_required', 'key': key})
            route_expr = 'getArguments()' if is_fragment else 'getIntent().getExtras()'
            work += f'\n                sources.providers.put("route", key -> {{ android.os.Bundle arguments = {route_expr}; return arguments == null ? null : arguments.get(key); }});'
            work += '\n                sources.providers.put("state", key -> { switch(key) { ' + ' '.join(state_cases) + ' default: throw new IllegalArgumentException("Unresolved state key: " + key); } });'
            work += f'\n                {package_name}.integration.api.BindingApiFlowResult result = coordinator.execute({quote(binding_id)});\n                {action_name}.dispatchResult(() -> {action_name}Result(result));'
            result_body, result_unresolved = java_android_result_policy(Path(project_dir), package_name, binding, vm_var, vm_code, context)
            if otp_model:
                completion = 'onOtpVerificationFinished' if otp_event else 'onOtpSendFinished'
                if not (otp_event and not result_unresolved):
                    result_body = f'{vm_var}.{completion}(true); ' + result_body
            hook = f'\n    private void {action_name}Result({package_name}.integration.api.BindingApiFlowResult result) {{ {result_body} }}\n'
            report['unresolved'].extend(dict(item, id=binding_id) for item in result_unresolved)
            if 'manualPostSubmit(result)' in result_body and 'void manualPostSubmit(' not in code:
                hook += f'\n    private void manualPostSubmit({package_name}.integration.api.BindingApiFlowResult result) {{ /* Manual post-submit destination hook. */ }}\n'
        else:
            work = f'java.util.Map<String,Object> payload = {package_name}.integration.rc.RiskControlIntegration.collectSubmitInfoPayload({context}.getApplicationContext());\n                {action_name}.dispatchResult(() -> manualCollectedPayload(payload));'
            hook = '\n    private void manualCollectedPayload(java.util.Map<String,Object> payload) { /* Manual API hook: RC-only has no SDK submission or success navigation. */ }\n'
        if f'private {package_name}.integration.api.AndroidBindingAction {action_name};' not in code:
            at = code.index('{', re.search(r'\bclass\s+\w+', masked).end()) + 1
            code = code[:at] + f'\n    private {package_name}.integration.api.AndroidBindingAction {action_name};\n' + code[at:]
            masked = _compose_vm_mask(code)
            callback = list(re.finditer(pattern, masked))[0]
        render_setup = f'{vm_var}.permissionContent.observe({owner}, value -> {text_view}.setText(value == null ? "" : value));\n        {vm_var}.onPermissionContentLoaded("");\n' if permission_render else ''
        error_completion = f'{vm_var}.onOtpVerificationFinished(false); ' if otp_event else f'{vm_var}.onOtpSendFinished(false); ' if otp_model else ''
        render_setup += profile_setup
        if profile_render: error_completion += f'{vm_var}.updateProfileMobile(null); '
        if permission_render: error_completion += f'{vm_var}.onPermissionContentLoaded(""); '
        snippet = f'''\n        {render_setup}{action_name} = new {package_name}.integration.api.AndroidBindingAction(
            this, {owner}, {button}, new String[] {{ {', '.join(quote(p) for p in needed)} }}, () -> {{
                {work}
            }}, error -> {{ {error_completion}android.widget.Toast.makeText({context}, error.getMessage(), android.widget.Toast.LENGTH_SHORT).show(); }});
        {vm_var}.{setter}({action_name});
'''
        if navigation_only: snippet = f'\n        {vm_var}.{setter}(() -> {{ {work} }});\n'
        if f'{vm_var}.{setter}(' not in code:
            insert_at = list(re.finditer(r'(?P<button>(?:binding\.)?' + re.escape(component) + r')\.addTextChangedListener\(', _compose_vm_mask(code)))[0].start() if otp_event else callback.start()
            code = code[:insert_at] + snippet + code[insert_at:]
            if hook and hook.split('(')[0].strip() not in code:
                at = code.rfind('}'); code = code[:at] + hook + code[at:]
        write(path, code); write(vm_path, vm_code)
        report['wired'].append({'id': binding_id, 'page': str(path), 'viewModel': str(vm_path), 'method': method, 'button': button, 'status': 'wired'})
    report['generatedFiles'] = sorted(set(report['generatedFiles']))
    return report


def apply_java_android_navigation_actions(project_dir, package_name, actions):
    return apply_java_android_binding_wiring(project_dir, package_name, [dict(action, nativeNavigation=True) for action in actions], api_enabled=False, rc_enabled=False)


def java_android_navigation_call(project_dir, package_name, action, model, model_code, context):
    """Emit only explicit Activity destinations and proven String route sources."""
    import xml.etree.ElementTree as ET
    root = Path(project_dir) / 'app/src/main/java'
    manifest = Path(project_dir) / 'app/src/main/AndroidManifest.xml'
    declared = {node.get('{http://schemas.android.com/apk/res/android}name') for node in ET.parse(manifest).findall('.//activity')} if manifest.exists() else set()
    paths = [path for path in root.rglob('*Activity.java') if normalize_screen_id(path.stem.removesuffix('Activity')) == normalize_screen_id(action.get('targetScreen') or '')]
    if len(paths) != 1:
        return '', [{'reason': 'unique_native_navigation_destination_required'}]
    path = paths[0]; pkg = re.search(r'\bpackage\s+([\w.]+)', path.read_text())
    fqcn = pkg[1] + '.' + path.stem if pkg else ''
    if fqcn not in declared and '.' + path.stem not in declared:
        return '', [{'reason': 'manifest_navigation_destination_required'}]
    quote = lambda value: json.dumps(str(value))
    intent = f'new android.content.Intent({context}, {fqcn}.class)'
    for param in action.get('parameters', []) or []:
        key, source = param.get('target'), str(param.get('source') or '')
        if not key: return '', [{'reason': 'navigation_parameter_target_required'}]
        if source.startswith('constant(') and source.endswith(')'):
            expr = quote(source[9:-1].strip().strip("'\""))
        elif source.startswith('state.'):
            getter = 'get' + source[6:7].upper() + source[7:]
            if not re.search(r'\bString\s+' + re.escape(getter) + r'\s*\(\s*\)', model_code):
                return '', [{'reason': 'navigation_string_state_getter_required', 'key': key}]
            expr = f'{model}.{getter}()'
        elif source.startswith('route.'):
            expr = f'getIntent().getStringExtra({quote(source[6:])})' if context == 'this' else f'(getArguments() == null ? null : getArguments().getString({quote(source[6:])}))'
        elif source.startswith('flow.'):
            expr = f'(String) {package_name}.integration.api.AppBindingPersistentStore.flowSnapshot().get({quote(source[5:])})'
        else: return '', [{'reason': 'unsupported_navigation_value_source', 'source': source}]
        intent += f'.putExtra({quote(key)}, {expr})'
    if action.get('screen') in {'splash', 'permission'} or (action.get('targetScreen') == 'home' and action.get('screen') in {'login_by_otp', 'login_by_password', 'register', 'register_set_password'}):
        intent += '.addFlags(android.content.Intent.FLAG_ACTIVITY_NEW_TASK | android.content.Intent.FLAG_ACTIVITY_CLEAR_TASK)'
    return f'startActivity({intent});', []


def java_android_result_policy(project_dir, package_name, binding, model, model_code, context):
    """Resolve typed state callbacks and declared native Intent destinations."""
    import xml.etree.ElementTree as ET
    root = Path(project_dir) / 'app/src/main/java'
    manifest = Path(project_dir) / 'app/src/main/AndroidManifest.xml'
    declared = {node.get('{http://schemas.android.com/apk/res/android}name') for node in ET.parse(manifest).findall('.//activity')} if manifest.exists() else set()
    def navigate(screen):
        candidates = [path for path in root.rglob('*Activity.java') if normalize_screen_id(path.stem.removesuffix('Activity')) == normalize_screen_id(screen)]
        if len(candidates) != 1: return None
        path = candidates[0]; pkg = re.search(r'\bpackage\s+([\w.]+)', path.read_text())
        fqcn = pkg[1] + '.' + path.stem if pkg else ''
        if fqcn not in declared and '.' + path.stem not in declared: return None
        return f'startActivity(new android.content.Intent({context}, {fqcn}.class));'
    origin = (binding.get('selectedApi') or {}).get('originUri')
    screen = binding.get('screen'); component = binding.get('componentId')
    store = package_name + '.integration.api.AppBindingPersistentStore'
    if screen == 'mobile_input' and component == 'next_step_button':
        actions = [dict(screen=screen, targetScreen=target, parameters=[{'target': 'mobile', 'source': 'state.mobile'}]) for target in ('login_by_otp', 'register')]
        calls = [java_android_navigation_call(project_dir, package_name, action, model, model_code, context) for action in actions]
        issues = [item for _, errors in calls for item in errors]
        if issues: return '', issues
        return f'{store}.putFlow("mobile", {model}.getMobile()); if (Boolean.TRUE.equals(result.booleanValue("registerFlag"))) {{ {calls[0][0]} }} else {{ {calls[1][0]} }}', []
    if origin == '/util/submitInfo':
        destination = navigate('loan_apply')
        if destination: return destination, []
        return 'manualPostSubmit(result);', [{'reason': 'post_submit_destination_absent_manual_hook_required'}]
    if screen in {'profile', 'personal'} and binding.get('event') == 'onLoad' and 'updateProfileMobile(' in model_code:
        return f'{model}.updateProfileMobile(result.primaryStringValue("mobile"));', []
    if screen == 'permission' and binding.get('event') == 'onLoad' and 'onPermissionContentLoaded(' in model_code:
        return f'{model}.onPermissionContentLoaded(result.primaryResponse instanceof String ? (String) result.primaryResponse : "");', []
    if origin == '/security/getSmsCode' and 'onOtpSendFinished(' in model_code:
        return '', []
    if origin == '/security/getSmsCode' and 'resetCountdown(' in model_code:
        return f'{model}.resetCountdown();', []
    auth = (screen == 'login_by_password' and component == 'login_button') or (screen == 'login_by_otp' and component == 'otp_code_input') or (screen == 'register' and component == 'otp_input') or (screen == 'register_set_password' and component == 'register_button')
    if auth:
        destination, navigation_issues = java_android_navigation_call(project_dir, package_name, {'screen': screen, 'targetScreen': 'register_set_password' if screen == 'register' else 'home'}, model, model_code, context)
        if destination:
            otp_completion = 'onOtpVerificationFinished(' in model_code and binding.get('event') == 'onValueChange'
            guard = ''
            if screen == 'register':
                steps = binding.get('steps') or []
                verify_index = next((i for i, step in enumerate(steps, 1) if step.get('originUri') == '/security/verifySmsCodeForOTP'), None)
                if verify_index:
                    guard = f'if (!Boolean.TRUE.equals(result.stepBooleanValue("step{verify_index}", "flag"))) {{ ' + (f'{model}.onOtpVerificationFinished(false); ' if otp_completion else '') + 'return; } '
            complete = f'{model}.onOtpVerificationFinished(true); ' if otp_completion else ''
            failed = f'{model}.onOtpVerificationFinished(false); ' if otp_completion else ''
            return f'''{guard}java.util.Map<String,Object> session = new java.util.LinkedHashMap<>();
        session.put("token", result.stringValue("token")); session.put("userId", result.stringValue("userId")); session.put("customerId", result.stringValue("customerId"));
        try {{ {store}.saveSession({context}, session, {'true' if screen == 'register_set_password' else 'false'}); {complete}{destination} }}
        catch (Exception failure) {{ {failed}android.widget.Toast.makeText({context}, failure.getMessage(), android.widget.Toast.LENGTH_SHORT).show(); }}''', []
    target = (binding.get('success') or {}).get('navigate')
    destination = navigate(target) if isinstance(target, str) else None
    if destination: return destination, []
    return '/* TODO(binding-result-policy): response/state/navigation contract unresolved. */ throw new IllegalStateException("Native result policy requires an explicit contract");', [{'reason': 'native_result_policy_requires_contract'}]


def apply_java_permission_startup_wiring(project_dir, package_name):
    """Complete consent on actual VM callback; only declared Activity targets."""
    from .compose_utils import _compose_vm_mask, _compose_vm_close
    import xml.etree.ElementTree as ET
    root = Path(project_dir) / 'app/src/main/java'
    report = {'status': 'unresolved', 'generatedFiles': [], 'unresolved': []}
    manifest = Path(project_dir) / 'app/src/main/AndroidManifest.xml'
    if not manifest.exists():
        report['unresolved'].append({'reason': 'native_manifest_required'}); return report
    declared = {node.get('{http://schemas.android.com/apk/res/android}name') for node in ET.parse(manifest).findall('.//activity')}
    def target(name):
        matches = list(root.rglob(name + 'Activity.java'))
        if len(matches) != 1: return None
        code = matches[0].read_text(); pkg = re.search(r'\bpackage\s+([\w.]+)', code)
        fqcn = pkg[1] + '.' + matches[0].stem if pkg else ''
        return (matches[0], fqcn) if fqcn in declared or '.' + matches[0].stem in declared else None
    permission, home, mobile, splash = (target(name) for name in ('Permission', 'Home', 'MobileInput', 'Splash'))
    fragments = list(root.rglob('PermissionFragment.java'))
    if permission is None and len(fragments) == 1: permission = (fragments[0], None)
    if not all((permission, home, mobile)):
        report['unresolved'].append({'reason': 'declared_permission_session_destinations_required'}); return report
    page, _ = permission
    code = page.read_text(); mask = _compose_vm_mask(code)
    is_fragment = bool(re.search(r'extends\s+(?:[\w.]+\.)?Fragment\b', mask))
    context = 'requireContext()' if is_fragment else 'this'
    owner = 'getViewLifecycleOwner()' if is_fragment else 'this'
    finish = 'requireActivity().finish()' if is_fragment else 'finish()'
    callbacks = list(re.finditer(r'\b(\w+)\.(\w+)\(\s*\)', mask))
    # Identity comes from callback, never visible label or PositiveButton class.
    callbacks = [match for match in callbacks if re.search(r'\b\w+ViewModel\s+' + re.escape(match[1]) + r'\b', mask) and ('setOnClickListener' in mask[max(0, match.start()-100):match.start()] or 'setPositiveButton' in mask[max(0, match.start()-150):match.start()])]
    if len(callbacks) != 1:
        report['unresolved'].append({'reason': 'unique_permission_acceptance_callback_required'}); return report
    callback = callbacks[0]; variable, method = callback[1], callback[2]
    declaration = re.search(r'\b(\w+ViewModel)\s+' + re.escape(variable) + r'\b', mask)
    models = list(root.rglob(declaration[1] + '.java')) if declaration else []
    if len(models) != 1:
        report['unresolved'].append({'reason': 'permission_page_owned_model_required'}); return report
    model = models[0]; vm = model.read_text(); vm_mask = _compose_vm_mask(vm)
    functions = list(re.finditer(r'\bvoid\s+' + re.escape(method) + r'\(\s*\)\s*\{', vm_mask))
    if len(functions) != 1:
        report['unresolved'].append({'reason': 'unique_permission_model_method_required'}); return report
    opening = vm_mask.index('{', functions[0].start()); closing = _compose_vm_close(vm_mask, opening)
    if closing < 0 or (vm_mask[opening+1:closing].strip() and 'markPermissionAccepted' not in vm[opening+1:closing]):
        report['unresolved'].append({'reason': 'implemented_permission_acceptance_preserved'}); return report
    store = package_name + '.integration.api.AppBindingPersistentStore'
    body = f'''\n        if (permissionContext == null) throw new IllegalStateException("Permission context not attached");
        {store}.markPermissionAccepted(permissionContext);
        permissionDestination.setValue({store}.isLoggedIn(permissionContext) ? {home[1]}.class : {mobile[1]}.class);
    '''
    vm = vm[:opening+1] + body + vm[closing:]
    if 'void attachPermissionContext(' not in vm:
        at = vm.rfind('}')
        vm = vm[:at] + '''
    private android.content.Context permissionContext;
    public final androidx.lifecycle.MutableLiveData<Class<?>> permissionDestination = new androidx.lifecycle.MutableLiveData<>();
    public void attachPermissionContext(android.content.Context context) { permissionContext = context.getApplicationContext(); }
    public Class<?> consumePermissionDestination() { Class<?> value = permissionDestination.getValue(); permissionDestination.setValue(null); return value; }
''' + vm[at:]
    if '.attachPermissionContext(' not in code:
        snippet = f'''\n        {variable}.attachPermissionContext({context});
        {variable}.permissionDestination.observe({owner}, destination -> {{
            if (destination == null) return;
            Class<?> consumed = {variable}.consumePermissionDestination();
            if (consumed != null) {{ startActivity(new android.content.Intent({context}, consumed).addFlags(android.content.Intent.FLAG_ACTIVITY_NEW_TASK | android.content.Intent.FLAG_ACTIVITY_CLEAR_TASK)); {finish}; }}
        }});\n'''
        statement = mask.rfind(';', 0, callback.start())
        # Insert before listener statement, after model/button initialization.
        code = code[:statement+1] + snippet + code[statement+1:]
    writes = {page: code, model: vm}
    if splash and permission[1] is None:
        report['unresolved'].append({'reason': 'fragment_startup_host_navigation_contract_required'})
    if splash and permission[1] is not None:
        splash_path, _ = splash; splash_code = splash_path.read_text()
        if 'isPermissionAccepted(' not in splash_code:
            lifecycle = re.search(r'super\.onCreate\([^;]*\);', _compose_vm_mask(splash_code))
            if lifecycle:
                snippet = f'''\n        Class<?> destination = !{store}.isPermissionAccepted(this) ? {permission[1]}.class : {store}.isLoggedIn(this) ? {home[1]}.class : {mobile[1]}.class;
        startActivity(new android.content.Intent(this, destination).addFlags(android.content.Intent.FLAG_ACTIVITY_NEW_TASK | android.content.Intent.FLAG_ACTIVITY_CLEAR_TASK));
        finish();\n'''
                writes[splash_path] = splash_code[:lifecycle.end()] + snippet + splash_code[lifecycle.end():]
            else: report['unresolved'].append({'reason': 'splash_lifecycle_required'})
    for path, content in writes.items():
        if path.read_text() != content: path.write_text(content)
        report['generatedFiles'].append(str(path))
    report['status'] = 'wired'
    return report


def audit_java_android_navigation_graph(project_dir):
    """Conservative call-body reachability, not an Android/device execution proof."""
    from .compose_utils import _compose_vm_mask, _compose_vm_close
    import xml.etree.ElementTree as ET
    root = Path(project_dir) / 'app/src/main/java'
    manifest = Path(project_dir) / 'app/src/main/AndroidManifest.xml'
    if not manifest.exists(): return {'status': 'unresolved', 'reachable': [], 'unreachable': [], 'unresolved': [{'reason': 'navigation_manifest_required'}]}
    tree = ET.parse(manifest); attr = '{http://schemas.android.com/apk/res/android}name'
    declared, launchers = set(), set()
    for node in tree.findall('.//activity'):
        name = node.get(attr) or ''
        if name.startswith('.'): name = (tree.getroot().get('package') or '') + name
        declared.add(name)
        if any(item.get(attr) == 'android.intent.action.MAIN' for item in node.findall('.//action')) and any(item.get(attr) == 'android.intent.category.LAUNCHER' for item in node.findall('.//category')): launchers.add(name)
    edges, issues = {}, []
    for path in root.rglob('*Activity.java'):
        code = path.read_text(); mask = _compose_vm_mask(code); pkg = re.search(r'\bpackage\s+([\w.]+)', mask)
        if not pkg: continue
        name = pkg[1] + '.' + path.stem
        methods = {}
        for match in re.finditer(r'\b(?:void|boolean|String|[\w.]+)\s+(\w+)\s*\([^{};]*\)\s*\{', mask):
            opening = mask.index('{', match.start()); closing = _compose_vm_close(mask, opening)
            if closing >= 0: methods.setdefault(match[1], []).append(code[opening+1:closing])
        pending = [key for key in methods if key in {'onCreate', 'onStart', 'onResume', 'onNewIntent'}]
        reached, destinations = set(), set()
        while pending:
            method = pending.pop()
            if method in reached: continue
            reached.add(method)
            for body in methods.get(method, []):
                body_mask = _compose_vm_mask(body)
                pending.extend(key for key in methods if re.search(r'\b' + re.escape(key) + r'\s*\(', body_mask))
                for destination in re.findall(r'\b([\w.]+Activity)\.class\b', body_mask):
                    destinations.add(destination if '.' in destination else pkg[1] + '.' + destination)
                if 'startActivity(' in body_mask and not re.search(r'\b[\w.]+Activity\.class\b', body_mask):
                    issues.append({'file': str(path), 'method': method, 'reason': 'dynamic_navigation_requires_runtime_contract'})
        edges[name] = destinations
    pending, reachable = list(launchers), set()
    while pending:
        name = pending.pop()
        if name in reachable: continue
        reachable.add(name); pending.extend(edges.get(name, set()))
    if not launchers: issues.append({'reason': 'manifest_launcher_required'})
    return {'status': 'unresolved' if issues else 'audited', 'reachable': sorted(reachable), 'unreachable': sorted(declared - reachable), 'unresolved': issues, 'scope': 'conservative_native_called_method_bodies'}


def audit_java_android_business_actions(project_dir):
    """Audit parameterized native page-model methods as well as binding hooks."""
    from .compose_utils import _compose_vm_mask, _compose_vm_close
    unresolved = []
    for path in (Path(project_dir) / 'app/src/main/java').rglob('*.java'):
        code = path.read_text(); mask = _compose_vm_mask(code)
        if path.stem.endswith('ViewModel'):
            if 'bindingOtpVerifying' in mask:
                pages = [page.read_text() for page in path.parent.glob('*.java') if re.search(r'\b' + re.escape(path.stem) + r'\s+\w+', page.read_text())]
                for method, setter in [('verify', 'setBindingActionVerify'), ('resend', 'setBindingActionResend')]:
                    if not any(re.search(r'\.' + setter + r'\s*\(', page) for page in pages):
                        unresolved.append({'file': str(path), 'method': method, 'reason': 'otp_action_not_attached'})
            for method in re.finditer(r'\b(?:(?:public|protected|private)\s+)?(?:final\s+)?(?:void|[\w<>?,.]+)\s+(\w+)\s*\([^{};]*\)\s*\{', mask):
                opening = mask.index('{', method.start()); closing = _compose_vm_close(mask, opening)
                if closing >= 0 and not mask[opening+1:closing].strip():
                    unresolved.append({'file': str(path), 'method': method[1], 'reason': 'empty_business_method'})
        for todo in re.finditer(r'TODO(?:\([^)]*\))?[^\n]*', code):
            unresolved.append({'file': str(path), 'reason': 'remaining_todo', 'marker': todo[0]})
    return {'status': 'unresolved' if unresolved else 'passed', 'completed': [], 'unresolved': unresolved}


def try_build_android(project_dir: Path) -> Tuple[bool, str]:
    """执行构建"""
    from .build_repair_utils import build_subprocess_env

    result = subprocess.run(
        ["bash", "./gradlew", "assembleDebug"],
        cwd=project_dir,
        env=build_subprocess_env("android"),
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        universal_newlines=True,
    )
    output = (result.stdout + "\n" + result.stderr).strip()
    success = "BUILD SUCCESSFUL" in output
    return success, output
