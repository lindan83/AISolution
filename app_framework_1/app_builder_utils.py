"""Screenshot builder helpers. Never change shared builder2 configuration/state."""

# Support direct execution while keeping every project import package-local.
if __package__ in (None, ''):
    import sys as _package_sys
    from pathlib import Path as _PackagePath
    _package_sys.path.insert(0, str(_PackagePath(__file__).resolve().parent.parent))
    __package__ = 'app_framework_1'
    _package_sys.modules.setdefault(__package__ + '.' + _PackagePath(__file__).stem,
                                    _package_sys.modules[__name__])

import copy
import json
import math
import re
import time
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path, PurePosixPath
from .log_utils import log_error


def ensure_project_internet_permission(config):
    """补齐生成文件覆盖模板时遗漏的基本权限，保留原清单格式和其他声明。"""
    import xml.etree.ElementTree as ET

    relative = ('android/app/src/main/AndroidManifest.xml' if config.platform == 'flutter'
                else 'app/src/main/AndroidManifest.xml')
    manifest = Path(config.project_dir) / relative
    if not manifest.is_file():
        return False
    content = manifest.read_text(encoding='utf-8')
    root = ET.fromstring(content)
    android = '{http://schemas.android.com/apk/res/android}'
    if any(node.get(android + 'name') == 'android.permission.INTERNET'
           for node in root.findall('uses-permission')):
        return False
    opening = re.search(r'<manifest\b[^>]*>', content)
    if opening is None or opening.group().endswith('/>'):
        raise ValueError(f'Invalid application manifest: {manifest}')
    tag = opening.group()
    if not re.search(r'\bxmlns:android\s*=', tag):
        tag = tag[:-1] + ' xmlns:android="http://schemas.android.com/apk/res/android">'
    permission = '\n    <uses-permission android:name="android.permission.INTERNET" />\n'
    updated = content[:opening.start()] + tag + permission + content[opening.end():]
    ET.fromstring(updated)
    manifest.write_text(updated, encoding='utf-8')
    return True


def positive_int(value):
    value = int(value)
    if value < 1:
        raise ValueError('value must be a positive integer')
    return value


def positive_float(value):
    value = float(value)
    if not math.isfinite(value) or value <= 0:
        raise ValueError('value must be positive and finite')
    return value


def create_request_scheduler(config):
    from .job_scheduler import Scheduler, ParallelRequestScheduler
    mode = getattr(config, 'execution_mode', 'parallel')
    if mode == 'serial':
        return Scheduler(config.llm_provider, qps=getattr(config, 'llm_qps', 0.5),
                         retries=getattr(config, 'llm_max_attempts', 8),
                         timeout_seconds=getattr(config, 'llm_timeout_seconds', 600))
    if mode != 'parallel':
        raise ValueError('execution_mode must be parallel or serial')
    return ParallelRequestScheduler(config.llm_provider,
        workers=getattr(config, 'llm_workers', 3), qps=getattr(config, 'llm_qps', 0.5),
        max_attempts=getattr(config, 'llm_max_attempts', 8),
        timeout_seconds=getattr(config, 'llm_timeout_seconds', 600))


def analysis_wait_timeout(config, count):
    workers = getattr(config, 'llm_workers', 3) if getattr(config, 'execution_mode', 'parallel') == 'parallel' else 1
    return max(300, math.ceil(count / workers) *
               (getattr(config, 'llm_timeout_seconds', 600) + workers / getattr(config, 'llm_qps', 0.5)))


def normalize_r_references(code, namespace, application_id, is_java=False):
    """Fix only application R imports/references; retain android/library R and aliases."""
    from .compose_utils import _compose_vm_mask
    old = application_id + '.R'
    if application_id != namespace:
        masked = _compose_vm_mask(code)
        matches = list(re.finditer(r'(?<![\w.])' + re.escape(old) + r'(?=\b)', masked))
        for match in reversed(matches):
            code = code[:match.start()] + namespace + '.R' + code[match.end():]
    code = re.sub(r'(?m)^(\s*import\s+)R(?=\s*(?:;|$))', r'\g<1>' + namespace + '.R', code)
    masked = _compose_vm_mask(code)
    if re.search(r'(?<![\w.])R\.', masked) and not re.search(
            r'(?m)^\s*import\s+[\w.]+\.R(?:\s+as\s+R)?\s*;?\s*$', masked):
        package = re.search(r'(?m)^\s*package\s+[\w.]+\s*;?[^\S\n]*', code)
        if package:
            insertion = '\nimport ' + namespace + '.R' + (';' if is_java else '') + '\n'
            code = code[:package.end()] + insertion + code[package.end():]
    # Resource extraction may normalize a placeholder beside an existing import.
    # Remove exact duplicates without touching library R aliases or static imports.
    seen = set()
    def unique_import(match):
        identity = match.group(0).strip().rstrip(';').strip()
        if identity in seen:
            return ''
        seen.add(identity)
        return match.group(0)
    code = re.sub(r'(?m)^[ \t]*import[ \t]+' + re.escape(namespace)
                  + r'\.R[ \t]*;?[ \t]*(?:\r?\n|$)', unique_import, code)
    return code


def normalize_project_r_references(config):
    if config.platform not in {'compose', 'android'}:
        return
    root = config.project_dir / 'app/src'
    for extension in ('*.kt', '*.java'):
        for path in root.rglob(extension):
            code = path.read_text(encoding='utf-8')
            updated = normalize_r_references(code, config.namespace, config.packagename, path.suffix == '.java')
            if code != updated:
                path.write_text(updated, encoding='utf-8')


COMPOSE_BUILD_FILES = frozenset({'app/build.gradle.kts', 'gradle/libs.versions.toml'})


def compose_generation_contract(config):
    template = Path(__file__).parent / 'template/compose'
    build = (template / 'module_build.gradle.kts').read_text(encoding='utf-8')
    build = build.replace('{NAMESPACE}', config.namespace).replace('{PACKAGE_NAME}', config.packagename)
    catalog = (template / 'gradle/libs.versions.toml').read_text(encoding='utf-8')
    if getattr(config, 'codegen_screen_scope', None) is not None:
        return f'''\nPAGE BATCH CONTRACT:
Generate only the assigned page files and UI binding metadata. Do not generate the
application host, Activity, Gradle or catalog files. Pages expose typed state and
callbacks; the assembly phase supplies navigation callbacks using the user's chosen
framework. Use {config.namespace}.R and preserve the supplied binding event IDs.
'''
    return f"""
AI-OWNED APPLICATION ENTRY AND BUILD CONFIGURATION (CRITICAL):
- Follow the user's technology requirements above for navigation and all other libraries.
- Pages expose typed navigation callbacks; do not pass framework controllers into pages.
- Invoke Compose extensions on their receivers (state.collectAsState()); import the
  extension instead of calling it as a package-qualified function without a receiver.
- Keep navigation framework imports and stack management inside the application host.
- Preserve android.permission.INTERNET in the manifest as a required baseline permission. Do not add network/API dependencies to this UI project.
- Generate the complete navigation implementation, public callable AppNavHost() in
  {config.namespace}, and MainActivity in that namespace invoking AppNavHost via setContent
  from its onCreate lifecycle entry.
- Connect every generated Screen to AppNavHost through a navigation destination,
  a nested graph, or a rendered parent screen. Preserve destinations for
  backend-dependent flows while leaving their business decisions to integration.
- The script will NOT generate or replace the navigation graph or Activity entry.
- Return the COMPLETE app/build.gradle.kts as a files entry alongside source files.
- Select actual dependency coordinates/versions and necessary Kotlin/compiler plugins
  for the APIs you generate. Use reliable version evidence and compatible versions;
  no dynamic/latest versions. Do not add unused alternative implementations.
- The baseline below has no imposed navigation dependency. Add dependencies appropriate
  to the user's chosen stack, regardless of framework/library version.
- Preserve baseline Android settings, applicationId, namespace, build types, SDK levels,
  required plugins and base dependencies. Retain normal build checks and packaging.
- Reuse catalog aliases where suitable. When changing aliases or catalog versions,
  also return the COMPLETE gradle/libs.versions.toml. Preserve unrelated catalog entries.
- Generate only these build files; no root/settings/wrapper/repository bypass changes.
- Missing dependencies, incorrect versions, or source/compiler errors will be repaired
  from real build diagnostics; never switch the requested technology merely to compile.
BASE app/build.gradle.kts:
{build}
BASE gradle/libs.versions.toml:
{catalog}
"""


def validate_compose_codegen_artifacts(config, files):
    if config.platform != 'compose':
        return
    from .ui_codegen_contracts import validate_compose_page_references
    from .compose_utils import _compose_vm_mask
    builds = [item for item in files if safe_codegen_path(item['path']) == 'app/build.gradle.kts']
    if len(builds) != 1:
        raise ValueError('AI must generate exactly one complete app/build.gradle.kts')
    build = builds[0]['content']
    for field, value in [('namespace', config.namespace), ('applicationId', config.packagename)]:
        if not re.search(r'\b' + field + r'\s*=\s*"' + re.escape(value) + r'"', build):
            raise ValueError('Generated Gradle must preserve ' + field + '=' + value)
    for item in files:
        path = safe_codegen_path(item['path'])
        if path.endswith(('.gradle.kts', '.gradle', '.toml')) and path not in COMPOSE_BUILD_FILES:
            raise ValueError('Unsupported generated build file: ' + path)
    validate_compose_page_references(files, config.namespace)
    activities = []
    for item in files:
        if not item['path'].endswith('MainActivity.kt'):
            continue
        masked = _compose_vm_mask(item['content'])
        if (re.search(r'(?m)^\s*package\s+' + re.escape(config.namespace) + r'\s*$', masked)
                and re.search(r'\bclass\s+MainActivity\b', masked)
                and re.search(r'\bfun\s+onCreate\s*\(', masked)
                and re.search(r'\bsetContent\s*(?:\(|\{)', masked)
                and re.search(r'\bAppNavHost\s*\(', masked)):
            activities.append(item)
    if len(activities) != 1:
        raise ValueError('AI must generate one MainActivity calling AppNavHost through setContent')


def validate_written_page_references(config):
    from .page_references import validate_android_page_references, validate_flutter_page_references
    from .ui_codegen_contracts import validate_compose_page_references

    project = config.project_dir
    if config.platform == "flutter":
        paths = (project / "lib").rglob("*.dart")
    else:
        paths = (path for path in (project / "app/src/main").rglob("*")
                 if path.suffix in {".kt", ".java", ".xml"} and path.is_file())
    files = [{"path": path.relative_to(project).as_posix(), "content": path.read_text(encoding="utf-8")}
             for path in sorted(paths)]
    if config.platform == "flutter":
        pubspec = project / "pubspec.yaml"
        name = re.search(r"(?m)^name:\s*(\w+)", pubspec.read_text(encoding="utf-8")) if pubspec.is_file() else None
        validate_flutter_page_references(files, name[1] if name else config.appname)
    elif config.platform == "android":
        validate_android_page_references(files, config.namespace)
    elif config.platform == "compose":
        validate_compose_page_references(files, config.namespace)


def write_compose_codegen_files(config, files):
    from .compose_utils import write_android_files
    from .app_builder import iter_file_dicts
    source_files = []
    for item in iter_file_dicts(files):
        path = safe_codegen_path(item['path'])
        if path in COMPOSE_BUILD_FILES:
            target = config.project_dir / path
            target.parent.mkdir(parents=True, exist_ok=True)
            target.write_text(item['content'], encoding='utf-8')
        else:
            source_files.append(item)
    write_android_files(config, source_files)


class AppBuilderComposeRepairPolicy:
    """Allow edits to every project input; compilation validates the resulting patch."""
    name = 'app-builder-project-wide-repair-v3'
    allow_all_project_files = True

    def __init__(self, config=None, screens=None):
        self.config = config
        self.screens = screens or []

    def normalize_diagnostics(self, errors, root):
        return [{key: value.replace(str(root), "<project>") if isinstance(value, str) else value
                 for key, value in error.items()} for error in errors]

    def prepare(self, candidate, package_name, errors):
        return []

    @staticmethod
    def snapshot(root):
        # Generated caches/outputs are rebuilt, not replayed into another checkout.
        excluded = {'.git', '.gradle', 'build', '.dart_tool', '.idea', 'node_modules', '.build-repair'}
        root = Path(root)
        return {str(path.relative_to(root)): path.read_bytes() for path in root.rglob('*')
                if path.is_file() and not path.is_symlink() and
                not excluded.intersection(path.relative_to(root).parts) and
                path.relative_to(root).as_posix() != 'build-repair.log'}

    def restore_snapshot(self, root, snapshot):
        root = Path(root)
        for name in set(self.snapshot(root)) - set(snapshot):
            (root / name).unlink()
        for name, data in snapshot.items():
            path = root / name
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_bytes(data)

    def patch_rejections(self, before, after):
        issues = []
        for name in set(before) | set(after):
            path = PurePosixPath(name)
            if path.is_absolute() or '..' in path.parts or not path.parts:
                issues.append('path outside project: ' + name)
        return issues


def configure_compose_repair(kwargs):
    """Use the existing OpenHands worker with builder-specific dependency instructions."""
    if kwargs.get('repair_agent_backend') != 'openhands':
        return
    from .build_repair_utils import resolve_build_repair_skill, run_openhands_build_repair_agent, BuildRepairSkillError
    kwargs.setdefault('repair_policy', AppBuilderComposeRepairPolicy())
    options = dict(kwargs)
    budget = options.get('repair_time_budget_seconds')
    deadline = time.monotonic() + budget if budget is not None else None
    def agent(candidate, context):
        timeout = options.get('repair_agent_timeout_seconds', 300)
        if deadline is not None:
            remaining = deadline - time.monotonic()
            if remaining <= 0:
                return {'status': 'agent_cancelled', 'output': 'Repair time budget exhausted'}
            timeout = min(timeout, remaining)
        try:
            skill, metadata = resolve_build_repair_skill(candidate.parent,
                options.get('repair_skill_dir'), options.get('repair_skill_url'), timeout_seconds=timeout)
        except Exception as error:
            raise BuildRepairSkillError(f'Build repair skill loading failed ({type(error).__name__})') from error
        agent.repair_skill_metadata = metadata
        if deadline is not None:
            remaining = deadline - time.monotonic()
            if remaining <= 0:
                return {'status': 'agent_cancelled', 'output': 'Repair time budget exhausted'}
            timeout = min(timeout, remaining)
        context = dict(context)
        context['newFileRoots'] = ['.']
        context['projectEditScope'] = 'all_files'
        context['allowedPaths'] = sorted(AppBuilderComposeRepairPolicy.snapshot(candidate))
        context['dependencyPaths'] = [name for name in context['allowedPaths'] if name.endswith(('.gradle', '.gradle.kts', '.toml', '.yaml', '.properties'))]
        if getattr(kwargs.get('repair_policy'), 'config', None) is not None:
            context['technologyRequirements'] = kwargs['repair_policy'].config.platform_description
        context['instructions'] = (
            'Fix the real compiler/resolver errors in this candidate project. You are authorized '
            'to modify, create, rename or delete ANY file within projectDir, including root/module '
            'Gradle, settings, wrapper scripts/JARs, catalogs, properties, manifests, resources, '
            'sources and binding metadata. allowedPaths is an inventory, not an edit allowlist; '
            'newFileRoots covers the entire project. No file-type, existing-file, additive-only '
            'dependency, version, plugin or SDK-setting restriction applies. '
            'Keep the requested UI, navigation technology and integration interfaces functional; '
            'update related callers and binding reports when changing interfaces. Repair the '
            'underlying error rather than deleting the application or disabling validation. '
            'Do not edit outside projectDir, expose secrets, upload or deploy. '
            'The orchestrator independently compiles the candidate and the imported target; '
            'worker completion is not build success.')
        result = run_openhands_build_repair_agent(candidate, context, skill,
            options.get('repair_agent_max_iterations', 20), options.get('repair_agent_python'), timeout)
        return dict(result, repairSkill=metadata)
    kwargs.setdefault('repair_agent', agent)


def safe_codegen_path(value):
    value = str(value or '').replace('\\', '/')
    path = PurePosixPath(value)
    if not value or path.is_absolute() or '..' in path.parts or ':' in value or str(path) == '.':
        raise ValueError(f'Codegen file must be project-relative: {value}')
    return str(path)


def normalize_codegen_plan(plan, config, names):
    """Validate ownership before starting any parallel work; resolve only unique leaf paths."""
    from . import app_builder as b
    if not isinstance(plan, dict):
        raise ValueError('Codegen plan must be a JSON object')
    plan = copy.deepcopy(plan)
    shared = b.validate_generated_files(plan.get('sharedFiles', [])) if plan.get('sharedFiles') else []
    batches = plan.get('batches', [])
    if (not isinstance(batches, list) or not all(isinstance(batch, dict) for batch in batches)
            or len(batches) != len(names) or [batch.get('screens') for batch in batches] != names):
        raise ValueError('Codegen plan must cover each assigned screen group exactly once')
    ownership = {}
    def claim(paths, owner):
        if not isinstance(paths, list) or not all(isinstance(path, str) for path in paths):
            raise ValueError(f'Codegen owner {owner} requires a list of file paths')
        normalized = [safe_codegen_path(path) for path in paths]
        if not normalized:
            raise ValueError(f'Codegen owner {owner} has no files')
        for path in normalized:
            if path in COMPOSE_BUILD_FILES and owner != 'assembly':
                raise ValueError('Build files must belong to assembly: ' + path)
            if path in ownership:
                raise ValueError(f'Duplicate codegen file ownership: {path}')
            ownership[path] = owner
        return normalized
    if shared:
        normalized = claim([item['path'] for item in shared], 'shared')
        shared = [dict(item, path=path) for item, path in zip(shared, normalized)]
    assembly_paths = claim(plan.get('assemblyFiles', []), 'assembly')
    for i, batch in enumerate(batches):
        batch['files'] = claim(batch.get('files', []), f'batch-{i + 1}')
    corrections = []
    for i, batch in enumerate(batches):
        entries = batch.get('entryPoints', [])
        if not isinstance(entries, list) or not all(isinstance(entry, dict) for entry in entries):
            raise ValueError(f'Codegen batch-{i + 1} requires entryPoints objects')
        if (len(entries) != len(names[i])
                or not all(isinstance(entry.get('screen'), str) for entry in entries)
                or {entry.get('screen') for entry in entries} != set(names[i])):
            raise ValueError('Codegen plan requires an entry point for every page')
        for entry in entries:
            if not isinstance(entry.get('path'), str):
                raise ValueError(f"Missing entry path for screen {entry.get('screen')!r}")
            path = safe_codegen_path(entry.get('path'))
            if path not in batch['files']:
                # A bare filename may refer to exactly one claimed project path.
                candidates = [owned for owned in ownership
                              if PurePosixPath(owned).name == path]
                if ('/' not in path and path not in ownership and len(candidates) == 1
                        and candidates[0] in batch['files']):
                    corrections.append({'screen': entry['screen'], 'from': path, 'to': candidates[0]})
                    path = candidates[0]
                else:
                    raise ValueError(
                        f"Screen entry point must belong to its page batch: batch-{i + 1}, "
                        f"screen={entry.get('screen')!r}, entry.path={path!r}, "
                        f"owned files={batch['files']!r}, actual owner={ownership.get(path)!r}")
            entry['path'] = path
            if (not isinstance(entry.get('symbol'), str) or not entry['symbol'].strip()
                    or not isinstance(entry.get('parameters'), list)):
                raise ValueError(f"Invalid entry signature for screen {entry.get('screen')!r}")
            for parameter in entry['parameters']:
                if (not isinstance(parameter, dict)
                        or not isinstance(parameter.get('name'), str)
                        or not isinstance(parameter.get('type'), str)
                        or (parameter.get('default') is not None
                            and not isinstance(parameter['default'], str))):
                    raise ValueError(f"Invalid entry parameter for screen {entry.get('screen')!r}")
    if config.platform == 'compose' and ('app/build.gradle.kts' not in assembly_paths or
            not any(path.endswith('MainActivity.kt') for path in assembly_paths)):
        raise ValueError('Assembly must own app/build.gradle.kts and MainActivity.kt')
    plan['sharedFiles'] = shared
    plan['assemblyFiles'] = assembly_paths
    plan['batches'] = batches
    return plan, corrections


def generate_batched_code(config, screens, features, navigation, scheduler):
    """Plan shared contracts, generate owned page files concurrently, then assemble once."""
    from . import app_builder as b
    from .ui_codegen_contracts import validate_entry_points
    timeout = getattr(config, 'llm_timeout_seconds', 600)
    size = getattr(config, 'codegen_batch_size', 2)
    groups = [screens[i:i + size] for i in range(0, len(screens), size)]
    if not groups:
        raise ValueError('Batched generation requires screens')
    common = b.generate_code_prompt(config, screens, features, navigation)
    names = [[screen['screen_name'] for screen in group] for group in groups]
    plan_prompt = common + '\n' + f"""
This request plans parallel screenshot code generation. Do not generate page implementations yet.
Assign exactly these screen groups, in order: {json.dumps(names, ensure_ascii=False)}.
Return JSON with sharedFiles (complete shared source code), batches (screens, files,
entryPoints), assemblyFiles (paths only).
Each entryPoints.path MUST be copied verbatim from the files array of THAT SAME batch.
Do not use a filename shorthand, another page's file, a shared file or an assembly file.
For example files=["app/src/main/java/example/ui/HomeScreen.kt"] requires
entryPoints.path="app/src/main/java/example/ui/HomeScreen.kt" (not "HomeScreen.kt").
Each entryPoint has screen, path, symbol, parameters: [{{"name":"", "type":"", "default":null}}].
Declare shared state/event/model types and small reusable UI components in sharedFiles.
Give every source file exactly one owner. Page batches must never own entry hosts,
navigation graphs, shared files, or Gradle files. Assembly owns the root host/entry files.
Use project-relative source paths. Generate resource copy in res/values/strings_gen.xml,
never res/values/strings.xml. For Compose, assemblyFiles MUST include app/build.gradle.kts and MainActivity.kt,
and include one callable public AppNavHost() in the application namespace. Each page must have a top-level composable.
Use namespace {config.namespace} for R imports, regardless of applicationId {config.packagename}.
Keep backend-dependent actions as callbacks; do not generate network/API code.
"""
    attempts = []
    error = None
    output = getattr(config, 'app_output_dir', None)
    report_path = Path(output) / 'codegen_plan_report.json' if output is not None else None
    def save_report(status, normalized=None):
        if report_path is not None:
            report_path.parent.mkdir(parents=True, exist_ok=True)
            report_path.write_text(json.dumps({
                'schemaVersion': 1, 'status': status, 'screenGroups': names,
                'attempts': attempts, 'normalizedPlan': normalized,
            }, ensure_ascii=False, indent=2), encoding='utf-8')
    for attempt in range(2):
        retry = '' if error is None else (
            '\nYour previous plan failed ownership/signature validation: ' + str(error)
            + '\nPrevious plan: ' + json.dumps(candidate, ensure_ascii=False)
            + '\nReturn a corrected COMPLETE planning JSON. Every entryPoints.path must be '
              'an EXACT string copied from its own batch.files. Keep the assigned screen groups, '
              'one owner per path, and assembly ownership rules. Do not generate page implementations.')
        candidate = b.ask_json(plan_prompt + retry, scheduler,
            system='You are a senior UI engineer. Output JSON only.',
            task_name='generate-code:plan' if not attempt else 'generate-code:plan:retry',
            timeout_seconds=timeout)
        try:
            plan, corrections = normalize_codegen_plan(candidate, config, names)
        except ValueError as exc:
            error = exc
            attempts.append({'attempt': attempt + 1, 'status': 'rejected', 'error': str(exc),
                             'plan': candidate})
            save_report('retrying' if attempt == 0 else 'failed')
            b.log(f'⚠️ Codegen plan validation failed ({attempt + 1}/2): {exc}')
        else:
            attempts.append({'attempt': attempt + 1, 'status': 'accepted',
                             'pathCorrections': corrections, 'plan': candidate})
            save_report('validated', plan)
            break
    else:
        suffix = f'; diagnostic report: {report_path}' if report_path is not None else ''
        raise ValueError(f'Codegen plan validation failed after 2 attempts: {error}{suffix}')
    shared = plan['sharedFiles']
    batches = plan['batches']
    assembly_paths = plan['assemblyFiles']
    def phase(prompt, paths, name, images=None, entries=None, validator=None):
        error = None
        for attempt in range(2):
            retry = '' if error is None else '\nRegenerate ALL owned files. Validation error: ' + str(error)
            result = b.ask_json(prompt + retry, scheduler, system='You are a senior UI engineer. Output JSON only.',
                                image_paths=images, task_name=name if not attempt else name + ':retry',
                                timeout_seconds=timeout, response_format=b._FILES_RESPONSE_FORMAT, parse_retries=2)
            try:
                files = b.validate_generated_files(result.get('files'))
                files = [dict(item, path=safe_codegen_path(item['path'])) for item in files]
                actual = [item['path'] for item in files]
                if set(actual) != set(paths) or len(actual) != len(paths):
                    raise ValueError(f'Owned paths: {paths}; returned paths: {actual}')
                validate_entry_points(files, entries or [], config.platform)
                if validator is not None:
                    validator(files)
                return files
            except ValueError as exc:
                log_error(f'{name} validation failed, attempt={attempt + 1}', exc)
                error = exc
        raise ValueError(f'{name}: {error}')
    def generate_group(index):
        group, batch = groups[index], batches[index]
        scoped = copy.copy(config)
        scoped.codegen_screen_scope = set(names[index])
        scoped.ui_binding_registry = copy.deepcopy(getattr(config, 'ui_binding_registry', None))
        if scoped.ui_binding_registry is not None:
            scoped.ui_binding_registry['pages'] = [page for page in scoped.ui_binding_registry.get('pages', [])
                if scoped.codegen_screen_scope.intersection(page.get('aliases', []))]
            scoped.ui_binding_registry['activePageIds'] = [page['pageId'] for page in scoped.ui_binding_registry['pages']]
        prompt = b.generate_code_prompt(scoped, group, features, navigation) + '\n' + f"""
Generate ONLY this page batch: {json.dumps(batch, ensure_ascii=False)}.
These immutable shared sources already exist: {json.dumps(shared, ensure_ascii=False)}.
Return files JSON containing exactly the owned file paths; no entry host, shared files,
Gradle files or other pages. Match planned signatures exactly. Every local dependency
must belong to this batch or the shared sources. Use attached original screenshots for
visual fidelity and natural wrapping; do not convert screenshot pixels directly to dp/sp.
Keep backend-dependent actions as callbacks. Use {config.namespace}.R.
""" + '\nDESIGN IMAGE ORDER:\n' + b.code_generation_image_index(group) + '\nAI BINDING SCREEN IMPLEMENTATION RULES:\n' + b.code_generation_binding_screen_rules(scoped)
        return phase(prompt, batch['files'], f'generate-code:batch-{index + 1}',
                     b.code_generation_image_paths(group), batch['entryPoints'])
    if getattr(config, 'execution_mode', 'parallel') == 'serial':
        generated = [generate_group(i) for i in range(len(groups))]
    else:
        with ThreadPoolExecutor(max_workers=getattr(config, 'llm_workers', 3),
                                thread_name_prefix='app-builder-codegen') as executor:
            generated = list(executor.map(generate_group, range(len(groups))))
    files = shared + [item for group in generated for item in group]
    prompt = common + '\n' + f"""
Assemble the application using these immutable, already generated files:
{json.dumps(files, ensure_ascii=False)}
Planned contracts: {json.dumps(batches, ensure_ascii=False)}
Return files JSON with exactly these assembly paths: {json.dumps(assembly_paths)}.
Never redefine/overwrite page or shared files. Connect every page with its actual
callbacks/state and preserve all page states. Do not fake API results. For Compose,
provide one public callable AppNavHost() and MainActivity in {config.namespace},
and complete build configuration with the chosen dependencies/plugins matching actual
APIs. Follow user technology requirements; do not introduce an alternative navigation
implementation. R belongs to {config.namespace}.R.
"""
    def validate_assembly(result):
        combined = files + result
        validate_compose_codegen_artifacts(config, combined)
        b.validate_generated_project_files(config, screens, combined, navigation=navigation)

    files += phase(prompt, assembly_paths, 'generate-code:assembly', validator=validate_assembly)
    return b.validate_generated_project_files(config, screens, files, navigation=navigation)


APP_ARCHIVE_CACHE_DIRS = frozenset({
    '.kotlin', '.cxx', '.externalNativeBuild', '.pub-cache', 'node_modules',
})


APP_ARCHIVE_GENERATED_FILES = frozenset({
    '.flutter-plugins', '.flutter-plugins-dependencies', '.packages',
})


APP_ARCHIVE_BUILD_SUFFIXES = frozenset({
    '.apk', '.aab', '.apks', '.dex', '.class', '.pyc', '.pyo', '.hprof', '.dill',
})


def package_app_source_artifact(root):
    """Package source/dependencies and integration metadata, excluding build output.

    Keep the existing archive root layout. Rehash the archived publication manifest
    so integration verifies exactly the bytes actually delivered, not removed caches.
    Keep the on-disk artifact unchanged; this package uses only local helpers.
    """
    import hashlib
    import io
    import os
    import zipfile
    from .common_utils import APP_ARTIFACT_MANIFEST, _artifact_path_excluded
    root=Path(root)
    if not root.is_dir():raise FileNotFoundError(root)
    marker_path=root/APP_ARTIFACT_MANIFEST
    marker=None
    if marker_path.is_file():
        marker=json.loads(marker_path.read_text(encoding='utf-8'))
        if marker.get('status')!='finalized':
            raise ValueError('Cannot package unfinished app artifact')
    def excluded(relative):
        return (_artifact_path_excluded(relative) or
                any(part in APP_ARCHIVE_CACHE_DIRS for part in relative.parts) or
                relative.name in APP_ARCHIVE_GENERATED_FILES or
                relative.suffix.lower() in APP_ARCHIVE_BUILD_SUFFIXES)
    buffer=io.BytesIO();hashes={};source_bytes=0
    with zipfile.ZipFile(buffer,'w',zipfile.ZIP_DEFLATED) as archive:
        for directory,names,files in os.walk(root,followlinks=False):
            base=Path(directory).relative_to(root)
            names[:]=sorted(name for name in names if not excluded(base/name))
            for name in names:
                if (Path(directory)/name).is_symlink():
                    raise ValueError('Cannot archive project symlink: '+str(base/name))
            for name in sorted(files):
                relative=base/name
                if excluded(relative):continue
                path=root/relative
                if path.is_symlink():raise ValueError('Cannot archive project symlink: '+str(relative))
                content=path.read_bytes()
                digest=hashlib.sha256(content).hexdigest()
                if marker is not None and marker.get('files',{}).get(relative.as_posix())!=digest:
                    raise ValueError('Source changed since artifact finalization: '+str(relative))
                info=zipfile.ZipInfo.from_file(path,arcname=(Path(root.name)/relative).as_posix())
                info.compress_type=zipfile.ZIP_DEFLATED
                archive.writestr(info,content)
                hashes[relative.as_posix()]=digest
                source_bytes+=len(content)
        if marker is not None:
            expected={name:digest for name,digest in marker.get('files',{}).items()
                      if not excluded(Path(name))}
            if expected!=hashes:
                raise ValueError('Archived source differs from finalized artifact file inventory')
            publication=dict(marker,files=dict(sorted(hashes.items())))
            archive.writestr(root.name+'/'+APP_ARTIFACT_MANIFEST,
                             json.dumps(publication,ensure_ascii=False,indent=2,sort_keys=True))
    data=buffer.getvalue()
    return data,{'fileCount':len(hashes)+(1 if marker is not None else 0),
                 'sourceBytes':source_bytes,'zipBytes':len(data)}
