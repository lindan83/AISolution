"""Assess upstream JSON/HTML and generate a Markdown report without starting code generation.

CLI: python -m app_framework_2.assess_interaction_delivery DESIGN_DIR --output report.md
Python API: assess_interaction_delivery(DESIGN_DIR) -> Assessment
CLI exit codes: 0 = allow, 1 = blocked, 2 = assessment could not run.
Requires beautifulsoup4 and jsonschema. No network or PRD parsing is used.
"""

from __future__ import annotations

import argparse
from collections import defaultdict
from dataclasses import asdict, dataclass
from hashlib import sha256
import json
from pathlib import Path
import re
import sys
from urllib.parse import urlsplit

if __package__ in (None, ''):
    sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
    __package__ = 'app_framework_2'

from .interaction_inputs import DOCUMENT_FILE, read_dependent_option_catalogs, source_file


@dataclass(frozen=True)
class Finding:
    severity: str
    code: str
    location: str
    description: str


@dataclass(frozen=True)
class Assessment:
    document: str
    counts: dict[str, int]
    findings: tuple[Finding, ...]

    @property
    def can_generate(self) -> bool:
        return all(item.severity != 'blocker' for item in self.findings)

    def to_markdown(self) -> str:
        verdict = '允许进入生成' if self.can_generate else '暂缓生成，待上游补齐'
        lines = ['# 上游交互交付评估', '', f'**结论**　{verdict}', '', f'评估文件为 `{self.document}`。']
        if self.counts:
            coverage = '、'.join(f'{count} {label}' for label, count in self.counts.items())
            lines.extend(['', f'交付包含 {coverage}。'])
        for severity, title in (('blocker', '阻断项'), ('review', '需人工核对')):
            items = [item for item in self.findings if item.severity == severity]
            lines.extend(['', f'## {title}（{len(items)}）', ''])
            if not items:
                lines.append('本轮检查未发现此类问题。')
            for item in items:
                location = item.location.replace('`', "'").replace('\n', ' ')
                description = ' '.join(item.description.splitlines())
                lines.append(f'- **{item.code}** · `{location}`　{description}')
        lines.extend(['', '本报告检查结构化条件、控件引用和本地文件。真实服务结果、业务条件是否穷尽、CSS 最终渲染及原生运行效果需另行验收。'])
        return '\n'.join(lines) + '\n'

    def write_markdown(self, path: str | Path) -> None:
        output = Path(path)
        if output.resolve().suffix.lower() != '.md':
            raise ValueError('报告路径须以 .md 结尾')
        output.write_text(self.to_markdown(), encoding='utf-8')

    def to_log_summary(self) -> str:
        """Return a single-line summary with every actionable finding."""
        blockers = sum(item.severity == 'blocker' for item in self.findings)
        reviews = sum(item.severity == 'review' for item in self.findings)
        return json.dumps({
            'status': 'blocked' if blockers else 'review' if reviews else 'passed',
            'canGenerate': self.can_generate,
            'document': self.document,
            'counts': self.counts,
            'blockers': blockers,
            'reviews': reviews,
            'findings': [
                dict(asdict(item), description=' '.join(item.description.split()))
                for item in self.findings
            ],
        }, ensure_ascii=False, separators=(',', ':'))


def assess_and_write_report(source: str | Path, report: str | Path) -> tuple[bool, str]:
    """Write the Markdown report and return the generation decision and log message."""
    assessment = assess_interaction_delivery(source)
    assessment.write_markdown(report)
    return assessment.can_generate, assessment.to_log_summary()


def _items(value):
    return value if isinstance(value, list) else []


def _mapping(value):
    return value if isinstance(value, dict) else {}


def _ids(value):
    return {item for item in _items(value) if isinstance(item, str)}


def _visible(node) -> bool:
    # Check explicit authoring attributes without trying to render CSS.
    return not any(
        el.has_attr('hidden') or el.get('aria-hidden') == 'true'
        or re.search(r'(?:^|;)\s*display\s*:\s*none(?:\s*!important)?\s*(?:;|$)',
                     el.get('style', ''), re.I)
        for el in (node, *node.parents)
    )


def _local_reference(value: str) -> bool:
    if not value:
        return False
    parts = urlsplit(value)
    return bool(parts.path) and not (parts.scheme or parts.netloc)


def assess_interaction_delivery(source: str | Path) -> Assessment:
    """Return upstream findings. Blockers make can_generate false."""
    from bs4 import BeautifulSoup
    from jsonschema import validators
    from jsonschema.exceptions import SchemaError
    from referencing import Registry
    from referencing.exceptions import Unresolvable
    from soupsieve import SelectorSyntaxError

    source = Path(source)
    path = source / DOCUMENT_FILE if source.is_dir() or not source.suffix else source
    root = path.parent.resolve()
    findings: list[Finding] = []
    counts: dict[str, int] = {}

    def issue(code, location, description, severity='blocker'):
        finding = Finding(severity, code, location, description)
        if finding not in findings:
            findings.append(finding)

    def result():
        return Assessment(path.name, counts, tuple(findings))

    def referenced(value, location, suffixes=None, severity='blocker'):
        try:
            return source_file(root, value, suffixes)
        except (ValueError, OSError) as error:
            issue('文件引用', location, str(error), severity)
            return None

    try:
        document = json.loads(path.read_text(encoding='utf-8'))
    except (ValueError, OSError) as error:
        issue('交互文档', path.name, f'交互 JSON 无法读取：{error}')
        return result()

    if not isinstance(document, dict):
        issue('交互文档', path.name, '顶层应为 JSON 对象。')
        return result()

    schema = _mapping(document.get('protocol')).get('jsonSchema')
    if schema is not None:
        try:
            validator = validators.validator_for(schema)
            validator.check_schema(schema)
            for error in validator(schema, registry=Registry()).iter_errors(document):
                location = '.'.join(map(str, error.absolute_path)) or path.name
                issue('结构校验', location, error.message)
        except (SchemaError, Unresolvable, TypeError, AttributeError) as error:
            issue('结构校验', 'protocol.jsonSchema', f'内嵌 Schema 无法使用：{error}')

    def index(section, key, required=True):
        rows = document.get(section, [] if not required else None)
        if not isinstance(rows, list):
            issue('记录列表', section, '应为数组。')
            return {}
        found = {}
        for position, row in enumerate(rows):
            record_id = _mapping(row).get(key)
            if not isinstance(record_id, str) or not record_id.strip() or record_id in found:
                issue('记录标识', f'{section}[{position}]', f'{key} 必须存在且唯一。')
                continue
            found[record_id] = row
        return found

    pages = index('pages', 'screenId')
    views = index('stateViews', 'id')
    actions = index('interactions', 'id')
    counts.update(页面=sum(p.get('type') != 'component' for p in pages.values()),
                  组件=sum(p.get('type') == 'component' for p in pages.values()),
                  状态=len(views), 动作=len(actions))
    navigation = _mapping(document.get('navigation'))
    entry = navigation.get('start_screen')
    if not isinstance(entry, str) or entry not in pages or pages[entry].get('type') == 'component':
        issue('启动入口', 'navigation.start_screen', '应指向一个已声明的独立页面。')
    entry_action = navigation.get('entryActionId')
    if entry_action is not None and (not isinstance(entry_action, str) or entry_action not in actions
            or not any(_mapping(views.get(s)).get('screenId') == entry
                       for s in _ids(actions[entry_action].get('source')))):
        issue('启动入口', 'navigation.entryActionId', '启动动作必须存在，且来源包含启动页。')

    html_cache = {}
    roots = {}
    state_files = {}
    by_screen = defaultdict(set)
    state_names = defaultdict(set)
    for state_id, view in views.items():
        sid = view.get('screenId')
        state_name = view.get('stateId')
        if not isinstance(sid, str) or sid not in pages or not isinstance(state_name, str) or not state_name:
            issue('状态归属', state_id, '应提供状态标识，并指向一个已声明页面或组件。')
            continue
        by_screen[sid].add(state_id)
        if state_name in state_names[sid]:
            issue('状态标识', state_id, f'{sid!r} 重复声明了 {state_name!r} 状态。')
        state_names[sid].add(state_name)
        ui = _mapping(view.get('uiRef'))
        page = pages[sid]
        html = referenced(
            ui.get('file', page.get('htmlPath') or _mapping(page.get('uiRef')).get('file')),
            state_id, {'.html', '.htm'},
        )
        if html is None:
            continue
        state_files[state_id] = html
        try:
            if html not in html_cache:
                html_cache[html] = BeautifulSoup(html.read_text(encoding='utf-8'), 'html.parser')
            document_html = html_cache[html]
            if ui.get('stateSelector'):
                matches = document_html.select(ui['stateSelector'])
            else:
                matches = document_html.find_all(attrs={'data-state': state_name})
                if not matches:
                    matches = document_html.find_all(id=state_name)
        except (ValueError, TypeError, OSError, SelectorSyntaxError) as error:
            issue('状态选择器', state_id, f'无法定位 HTML 状态：{error}')
            continue
        if len(matches) != 1:
            issue('状态选择器', state_id, f'应定位到唯一 HTML 节点，实际匹配 {len(matches)} 个。')
            continue
        roots[state_id] = matches[0]
        for ref in _items(view.get('elementRefs')):
            element_id = _mapping(ref).get('elementId')
            if matches[0].find(attrs={'data-element-id': element_id}) is None:
                issue('控件引用', state_id, f'状态 HTML 缺少控件 {element_id!r}。')

    for sid, page in pages.items():
        main_html = page.get('htmlPath') or _mapping(page.get('uiRef')).get('file')
        referenced(main_html, sid, {'.html', '.htm'})
        declared = page.get('stateViewIds')
        if not by_screen[sid] or (declared is not None and _ids(declared) != by_screen[sid]):
            issue('页面状态清单', sid, '页面须有状态，stateViewIds 应与 stateViews 的归属一致。')
        owners = _ids(page.get('callingPages'))
        for owner in sorted(owners):
            if owner not in pages or pages[owner].get('type') == 'component':
                issue('组件调用者', sid, f'调用者 {owner!r} 应指向已声明页面。')
        if page.get('layoutPath') is not None:
            layout = referenced(page['layoutPath'], sid, {'.json'})
            if layout:
                try:
                    content = json.loads(layout.read_text(encoding='utf-8'))
                    stated = _mapping(_mapping(content).get('screen')).get('screenId')
                    if not isinstance(content, dict):
                        issue('布局标识', sid, '布局文件顶层应为 JSON 对象。')
                    elif stated and stated != sid:
                        issue('布局标识', sid, f'布局文件声明的是 {stated!r}。')
                    names = {_mapping(v).get('id') for v in _items(_mapping(content).get('states'))
                             if isinstance(_mapping(v).get('id'), str)}
                    expected = {views[ref]['stateId'] for ref in by_screen[sid]}
                    if names and names != expected:
                        issue('布局标识', sid, '布局声明的状态与交互文档不一致。')
                except (ValueError, OSError) as error:
                    issue('布局文件', sid, f'布局 JSON 无法读取：{error}')

    _check_actions(pages, views, actions, roots, document, issue, SelectorSyntaxError)
    _check_fields(document, by_screen, roots, state_files, referenced, issue, SelectorSyntaxError)
    _check_resources(document, root, html_cache, referenced, issue)
    from .main_container import read_main_container
    try:
        read_main_container(document)
    except ValueError as error:
        issue('主页容器契约', 'architecture.mainContainer', str(error))
    if not any(finding.severity == 'blocker' for finding in findings):
        try:
            read_dependent_option_catalogs(document, root)
        except (OSError, ValueError) as error:
            issue('联动选项数据', 'fields[].dataSource', str(error))
    return result()


def _check_actions(pages, views, actions, roots, document, issue, selector_error):
    edges = defaultdict(set)
    for action_id, action in actions.items():
        for key in ('source', 'target'):
            ids = action.get(key, [] if key == 'target' else None)
            if not isinstance(ids, list) or not all(isinstance(item, str) and item for item in ids):
                issue('动作状态引用', action_id, f'{key} 应为状态 ID 数组。')
        sources, targets = _ids(action.get('source')), _ids(action.get('target'))
        unknown = (sources | targets) - views.keys()
        if not sources or unknown:
            issue('动作状态引用', action_id, f'应有已声明的来源状态。未知引用：{", ".join(sorted(unknown)) or "无"}。')
        kind = action.get('actionKind')
        status = action.get('definitionStatus')
        restores_caller = action.get('routeType') == 'restoreCaller' or kind == 'component_result_or_dismiss'
        source_screens = {views[s].get('screenId') for s in sources & roots.keys()}
        target_screens = {views[t].get('screenId') for t in targets & roots.keys()}
        if not restores_caller and status != 'out_of_scope':
            for sid in source_screens:
                edges[sid].update(target_screens - {sid})
        dynamic_back = kind == 'navigate' and action.get('routeType') in ('pop', 'restoreCaller')
        if not targets and kind in ('navigate', 'open_component') and status != 'out_of_scope' and not dynamic_back:
            issue('动作目标', action_id, '已声明跳转或打开弹窗，但没有目标状态。')
        if not (action.get('response') or action.get('runtimeGuard')):
            issue('动作行为', action_id, '缺少动作结果或运行时条件，无法判断应执行什么。')

        selection = _mapping(action.get('targetSelection'))
        candidates = [_mapping(item) for item in _items(selection.get('candidates'))]
        if 'candidates' in selection:
            candidate_ids = {c['stateViewId'] for c in candidates if isinstance(c.get('stateViewId'), str)}
            if candidate_ids != targets:
                issue('候选目标', action_id, 'targetSelection 的候选状态与 target 不一致。')
        for candidate in candidates:
            state_id = candidate.get('stateViewId')
            if isinstance(state_id, str) and state_id in views and candidate.get('screenId') is not None:
                if candidate['screenId'] != views[state_id].get('screenId'):
                    issue('候选目标', action_id, f'{state_id!r} 的候选页面和状态归属不一致。')
        branches = [_mapping(b) for b in _items(action.get('branches'))]
        for branch in branches:
            sid = branch.get('targetScreenId')
            if sid is not None and not any(sid == views[t].get('screenId') for t in targets & views.keys()):
                issue('分支目标', action_id, f'分支页面 {sid!r} 没有对应的目标状态。')
        if not restores_caller and len(targets) > 1 and selection.get('mode') in (
            'contextual', 'conditional', 'conditional_alternatives',
        ):
            guards = defaultdict(list)
            for candidate in candidates:
                guard = candidate.get('guard')
                if isinstance(guard, str) and guard.strip():
                    guards[guard.strip()].append(candidate.get('stateViewId'))
            duplicates = [v for v in guards.values() if len(v) > 1]
            if not branches and (duplicates or not (guards or action.get('runtimeGuard') or action.get('guard'))):
                details = ', '.join(str(t) for t in duplicates[0][:5]) if duplicates else '多个目标'
                # Ambiguous cross-page choices have stronger consequences than same-page display hints.
                severity = 'blocker' if target_screens - source_screens else 'review'
                issue('分支条件', action_id,
                      f'{details} 缺少可区分的结果条件。请分别说明什么结果选择哪个状态。', severity)

        trigger_ids = _ids(action.get('triggerElementIds'))
        actual_sources = sources & roots.keys()
        direct_sources = {s for s in actual_sources if action_id in _ids(views[s].get('directInteractionIds'))}
        if trigger_ids and actual_sources and not any(
            all(roots[s].find(attrs={'data-element-id': key}) for key in trigger_ids) for s in actual_sources
        ):
            issue('动作触发控件', action_id, '来源状态无法提供所声明的触发控件。')
        for s in sorted(direct_sources):
            for key in sorted(trigger_ids):
                node = roots[s].find(attrs={'data-element-id': key})
                if node is None or not _visible(node):
                    issue('动作触发控件', action_id, f'直接绑定状态 {s} 中控件 {key!r} 不存在或显式隐藏。')

        selector = action.get('triggerSelector')
        if selector:
            try:
                if actual_sources and not any(roots[s].select_one(selector) for s in actual_sources):
                    issue('触发选择器', action_id, '触发选择器没有匹配任何来源状态中的节点。')
            except (TypeError, ValueError, selector_error) as error:
                issue('触发选择器', action_id, f'触发选择器无效：{error}')
        section = action.get('triggerSectionId')
        if section and actual_sources and not any(
            roots[s].find(attrs={'data-section-id': section}) for s in actual_sources
        ):
            issue('触发区域', action_id, '声明的区域没有出现在任何来源状态中。')
        if action.get('eventType') == 'scroll' and trigger_ids and not (selector or section):
            nodes = [roots[s].find(attrs={'data-element-id': key}) for key in trigger_ids for s in actual_sources]
            if any(node is not None and node.name in ('p', 'label', 'span') for node in nodes):
                issue('滚动目标', action_id, '动作引用文本节点。请核对实际滚动容器和随滚动而变化的控件。', 'review')

    for view_id, view in views.items():
        for key in ('directInteractionIds', 'sharedActionCandidateIds'):
            for action_id in sorted(_ids(view.get(key))):
                if action_id not in actions:
                    issue('动作索引', view_id, f'{key} 引用了不存在的动作 {action_id!r}。')
                elif key == 'directInteractionIds' and view_id not in _ids(actions[action_id].get('source')):
                    issue('动作索引', view_id, f'{key} 中的 {action_id!r} 与动作来源不一致。')

    entry = _mapping(document.get('navigation')).get('start_screen')
    if isinstance(entry, str) and entry in pages and edges[entry]:
        visited = set()
        pending_pages = [entry]
        while pending_pages:
            sid = pending_pages.pop()
            if sid not in visited:
                visited.add(sid)
                pending_pages.extend(edges[sid] - visited)
        unreachable = sorted(sid for sid, page in pages.items()
                             if page.get('type') != 'component' and sid not in visited)
        if unreachable:
            issue('页面可达性', entry, '未找到通往以下页面的结构化路径。请确认是否有独立入口：'
                  + '、'.join(unreachable), 'review')

    for pending in _items(document.get('pendingDefinitions')):
        pending = _mapping(pending)
        location = str(pending.get('id', 'pendingDefinitions'))
        blocking = any(pending.get(key) is True for key in (
            'blocksGeneration', 'blocksPrimaryUiWalkthrough', 'blocksStaticVisualDelivery',
        ))
        if blocking:
            issue('明确阻断的待确认项', location, str(pending.get('detail') or '上游明确声明此项阻断交付。'))

    for flow in _items(document.get('flows')):
        flow = _mapping(flow)
        unknown = sorted(_ids(flow.get('actionIds')) - actions.keys())
        if unknown:
            issue('流程动作', str(flow.get('id', 'flows')), '引用了不存在的动作：' + '、'.join(unknown))


def _check_fields(document, by_screen, roots, state_files, referenced, issue, selector_error):
    data_cache = {}
    for field in _items(document.get('fields')):
        field = _mapping(field)
        screen, element = field.get('screenId'), field.get('elementId')
        location = f'{screen}/{element}'
        if not isinstance(screen, str) or not isinstance(element, str):
            issue('表单字段', location, '字段缺少所属页面或控件 ID。')
            continue
        states = by_screen.get(screen, set()) & roots.keys()
        if not states or not any(
            roots[s].find(attrs={'data-element-id': element}) for s in states
        ):
            issue('表单字段', location, '所属页面的状态 HTML 中找不到该控件。')

        ui = _mapping(field.get('uiRef'))
        if ui.get('file'):
            file = referenced(ui['file'], location, {'.html', '.htm'})
            if file is not None:
                states = {s for s in states if state_files[s] == file}
                if not states:
                    issue('表单字段', location, 'uiRef.file 不属于该页面的状态 HTML。')
        if ui.get('elementSelector') and states:
            try:
                if not any(roots[s].select_one(ui['elementSelector']) for s in states):
                    issue('字段选择器', location, '未匹配到任何对应状态中的输入控件。')
            except (TypeError, ValueError, selector_error) as error:
                issue('字段选择器', location, f'选择器无效：{error}')

        if field.get('dataSource') is not None:
            source = referenced(field['dataSource'], location, {'.json'})
            if source is None:
                continue
            if source not in data_cache:
                try:
                    data_cache[source] = json.loads(source.read_text(encoding='utf-8-sig'))
                except (ValueError, OSError) as error:
                    data_cache[source] = None
                    issue('选项数据', str(field['dataSource']), f'JSON 无法读取：{error}')
                else:
                    if not isinstance(data_cache[source], (dict, list)) or not data_cache[source]:
                        issue('选项数据', str(field['dataSource']), '应提供非空的 JSON 对象或数组。')
            data = data_cache[source]
            match = re.match(r'^(\w+)\[', str(field.get('optionsSource', '')))
            if match and isinstance(data, dict) and not data.get(match[1]):
                issue('选项数据', location, f'数据源缺少 optionsSource 声明的 {match[1]!r}。')


_CSS_ASSETS = re.compile(r'url\(\s*["\']?([^"\'\s)]+)|@import\s+["\']([^"\']+)', re.I)


def _check_resources(document, root, html_cache, referenced, issue):
    for resource in _items(_mapping(document.get('resources')).get('files')):
        resource = _mapping(resource)
        ref = resource.get('path')
        severity = 'blocker' if resource.get('required', True) else 'review'
        file = referenced(ref, 'resources.files', severity=severity)
        if file is None:
            continue
        digest = resource.get('sha256')
        # Upstream Markdown is provenance. The assessment never opens the PRD.
        if digest and file.suffix.lower() != '.md':
            try:
                if sha256(file.read_bytes()).hexdigest() != digest:
                    issue('资源版本', ref, '实际 SHA-256 与交付清单不一致。请确认交付版本后再同步清单。', severity)
            except OSError as error:
                issue('资源读取', ref, str(error), severity)

    def local_targets(refs, relative_to):
        for ref in dict.fromkeys(refs):
            if not isinstance(ref, str):
                continue
            try:
                if not _local_reference(ref):
                    continue
                joined = (relative_to.parent.relative_to(root) / ref).as_posix()
            except ValueError as error:
                issue('视觉资源路径', relative_to.relative_to(root).as_posix(), str(error))
                continue
            file = referenced(joined, relative_to.relative_to(root).as_posix())
            if file and file.suffix.lower() == '.css':
                yield file

    pending_css = set()
    for path, soup in html_cache.items():
        refs = [node.get('src') for node in soup.select('img[src], source[src], video[src], iframe[src]')]
        refs += [node.get('href') or node.get('xlink:href') for node in soup.find_all(['image', 'use'])]
        refs += [node.get('href') for node in soup.select('link[rel~=stylesheet][href]')]
        for node in soup.select('img[srcset], source[srcset]'):
            refs.extend(part.split()[0] for part in node['srcset'].split(',')
                        if part.split() and not node['srcset'].lstrip().startswith('data:'))
        for css in [node.get_text() for node in soup.select('style')] + [
                node['style'] for node in soup.select('[style]')]:
            refs.extend(first or second for first, second in _CSS_ASSETS.findall(css))
        pending_css.update(local_targets(refs, path))
    checked = set()
    while pending_css:
        path = min(pending_css)
        pending_css.remove(path)
        if path in checked:
            continue
        checked.add(path)
        try:
            css = path.read_text(encoding='utf-8')
        except (ValueError, OSError) as error:
            issue('样式文件', path.relative_to(root).as_posix(), str(error))
            continue
        pending_css.update(local_targets((first or second for first, second in _CSS_ASSETS.findall(css)), path))


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description='评估上游交互 JSON、HTML 及其本地资源。')
    parser.add_argument('source', type=Path, help='设计目录或交互 JSON 文件')
    parser.add_argument('-o', '--output', type=Path, help='Markdown 报告路径；省略时输出到标准输出')
    args = parser.parse_args(argv)
    if args.output and args.output.resolve().suffix.lower() != '.md':
        parser.error('报告路径须以 .md 结尾')
    try:
        assessment = assess_interaction_delivery(args.source)
        if args.output:
            assessment.write_markdown(args.output)
        else:
            print(assessment.to_markdown(), end='')
    except (ImportError, OSError) as error:
        print(f'评估未能运行：{error}', file=sys.stderr)
        return 2
    return 0 if assessment.can_generate else 1


if __name__ == '__main__':
    raise SystemExit(main())
