"""Integration-only helpers extracted without changing retained function bodies."""


import hashlib


import logging


import re


from collections import defaultdict


from html.parser import HTMLParser


from pathlib import Path


from typing import Optional, Tuple, Dict, List, Any, Union


from urllib.parse import unquote, urlsplit


from .log_utils import log


BINDING_HINTS_START = "--- AI_BINDING_HINTS_START ---"


BINDING_HINTS_END = "--- AI_BINDING_HINTS_END ---"


def split_page_description(text: str) -> Tuple[str, str]:
    """拆分页面说明：UI 描述给第一阶段生成，绑定提示仅透传给后续集成。"""
    content = text or ""
    start = content.find(BINDING_HINTS_START)
    end = content.find(BINDING_HINTS_END, start + len(BINDING_HINTS_START)) if start >= 0 else -1
    if start >= 0 and end >= 0:
        ui_text = (content[:start] + content[end + len(BINDING_HINTS_END):]).strip()
        binding_text = content[start + len(BINDING_HINTS_START):end].strip()
        return ui_text, binding_text
    if start >= 0:
        return content[:start].strip(), content[start + len(BINDING_HINTS_START):].strip()
    return content.strip(), ""


def split_binding_hint_blocks(binding_hints: str) -> List[str]:
    """按 `- 事件：xxx` 切分 AI_BINDING_HINTS 事件块。"""
    if not binding_hints:
        return []
    matches = list(re.finditer(r"(?m)^\s*-\s*事件\s*[:：]", binding_hints))
    blocks = []
    for index, match in enumerate(matches):
        end = matches[index + 1].start() if index + 1 < len(matches) else len(binding_hints)
        block = binding_hints[match.start():end].strip()
        if block:
            blocks.append(block)
    return blocks


def binding_hint_field(block: str, label: str) -> str:
    """读取 AI_BINDING_HINTS 事件块中的单行 `标签：值` 字段。"""
    pattern = re.compile(rf"(?m)^\s*(?:-\s*)?{re.escape(label)}\s*[:：]\s*(?P<value>[^\r\n]*)")
    match = pattern.search(block or "")
    return match.group("value").strip() if match else ""


def file_digest(path: Path) -> str:
    h = hashlib.sha256()
    h.update(path.read_bytes())
    return h.hexdigest()


def page_description_path(design_dir: Path, page_dir: Path, html_path: Path) -> Optional[Path]:
    """保持同名 .txt 规则；兼容原来的平铺文件和现有 prompt 子目录。"""
    for path in (
        Path(design_dir) / (page_dir.name + ".txt"),
        Path(design_dir) / "prompt" / (page_dir.name + ".txt"),
        page_dir / (page_dir.name + ".txt"),
        html_path.with_suffix(".txt"),
    ):
        if path.is_file():
            return path
    return None


def merge_page_binding_hints(common: str, state: str) -> str:
    """继承公共事件；状态文件同名事件整块覆盖，其他事件保留。"""
    headers = []
    events = {}
    for text in (common, state):
        match = re.search(r"(?m)^\s*-\s*事件\s*[:：]", text or "")
        header = (text[:match.start()] if match else text).strip()
        if header and header not in headers:
            headers.append(header)
        for block in split_binding_hint_blocks(text):
            event = binding_hint_field(block, "事件")
            if event:
                events[event] = block
    return "\n\n".join(headers + list(events.values()))


class _HtmlLocalReferences(HTMLParser):
    def __init__(self):
        super().__init__()
        self.references = []

    def handle_starttag(self, tag, attrs):
        attrs = dict(attrs)
        if tag == "link" and "stylesheet" in attrs.get("rel", "").lower():
            self.references.append(attrs.get("href", ""))
        if tag in {"script", "img", "source", "image", "use"}:
            self.references.append(attrs.get("src") or attrs.get("href") or attrs.get("xlink:href") or "")


def read_html_resources(html_path: Path, design_dir: Path) -> List[Dict[str, Any]]:
    """读取本地 CSS、JS、SVG 与资源清单；不执行 JS，不请求远程 URL。"""
    root = Path(design_dir).resolve()
    pending = [html_path.resolve()]
    seen = {html_path.resolve()}
    resources = []
    while pending:
        source = pending.pop(0)
        text = source.read_text(encoding="utf-8")
        references = []
        if source.suffix.lower() in {".html", ".htm"}:
            parser = _HtmlLocalReferences()
            parser.feed(text)
            references.extend(parser.references)
        references.extend(re.findall(r"url\(\s*['\"]?([^'\"\s)]+)", text))
        references.extend(re.findall(r"@import\s+['\"]([^'\"]+)['\"]", text))
        for reference in references:
            url = urlsplit(reference)
            if url.scheme or url.netloc or not url.path:
                continue
            target = (source.parent / unquote(url.path)).resolve()
            if not target.is_relative_to(root):
                raise ValueError(f"HTML 本地资源超出设计目录: {reference}")
            if target in seen:
                continue
            seen.add(target)
            if not target.is_file():
                log(f"⚠️ HTML 引用的本地资源不存在: {target}", logging.WARNING)
                continue
            name = target.relative_to(root).as_posix()
            item = {"path": str(target), "name": name, "digest": file_digest(target)}
            if target.suffix.lower() in {".css", ".js", ".svg"}:
                item["content"] = target.read_text(encoding="utf-8")
                pending.append(target)
            else:
                item["asset"] = True
                item["assetKey"] = "assets/design/" + name
                item["androidAssetKey"] = "design/" + name
            resources.append(item)
    return resources


def _design_aliases(manifest, root):
    from .integration_contracts import html_evidence
    choices = defaultdict(set)
    for item in manifest['items']:
        for state in item['states']:
            relative = state['relativeHtmlPath']
            source = Path(root)/relative
            aliases = [relative, source.parent.relative_to(root).as_posix(), source.parent.name]
            aliases += html_evidence(source)['screenIds']
            for alias in aliases:
                choices[alias].add((item['id'], state['name']))
    return {alias: next(iter(values)) for alias, values in choices.items() if len(values)==1}


def _read_manifest_design(root, design, state, aliases, viewport_width, viewport_height):
    from .integration_contracts import relative_file, prd_context, html_evidence
    source = relative_file(root, state['relativeHtmlPath'], {'.html', '.htm'})
    txt = relative_file(root, state['descriptionPath'], {'.txt'}) if state.get('descriptionPath') else page_description_path(root, source.parent, source)
    if txt is None:
        # HTML metadata may retain the matching old description filename after a folder rename.
        for html_id in html_evidence(source)['screenIds']:
            if re.fullmatch(r'[A-Za-z0-9_-]+', html_id):
                candidate = Path(root)/'prompt'/(html_id+'.txt')
                if candidate.is_file():
                    txt = candidate
                    break
    state_raw = txt.read_text(encoding='utf-8') if txt else ''
    common = relative_file(root, design['commonDescriptionPath'], {'.txt'}) if design.get('commonDescriptionPath') else Path(root)/'prompt'/(design['id']+'.txt')
    common = common if common.is_file() and common != txt else None
    common_raw = common.read_text(encoding='utf-8') if common else ''
    common_desc, common_hints = split_page_description(common_raw)
    state_desc, state_hints = split_page_description(state_raw)
    section = prd_context(root, state.get('prdSections', design.get('prdSections', [])))
    semantic = str(state.get('description') or '')
    state_desc = '\n\n'.join(part for part in (semantic, state_desc) if part)
    desc = ('页面公共描述：\n'+common_desc+'\n\n当前状态差异（仅显式差异覆盖公共描述）：\n'+state_desc).strip() if common_desc else state_desc
    hints = merge_page_binding_hints(normalize_html_binding_hints(common_hints, aliases),
                                    normalize_html_binding_hints(state_hints, aliases))
    return {'html':source, 'sourceHtml':source, 'htmlContent':source.read_text(encoding='utf-8'),
            'relativeHtmlPath':state['relativeHtmlPath'], 'resources':read_html_resources(source, root),
            'sourceDirectory':source.parent.name, 'descriptionPath':txt,
            'screenSize':{'width':viewport_width,'height':viewport_height},
            'commonDescriptionPath':common, 'commonDescription':common_desc,
            'stateDescription':state_desc, 'state':state['name'], 'desc':desc, 'bindingHints':hints,
            'rawDesc':desc, 'designItemId':design['id'], 'stateMetadata':state, 'prdContext':section}


def normalize_html_binding_hints(hints: str, aliases: Dict[str, Tuple[str, str]]) -> str:
    """保留业务事件与参数语义，将设计目录目标映射到逻辑页面及状态。"""
    for source in sorted(aliases, key=len, reverse=True):
        page, state = aliases[source]
        target = re.compile(r"(?m)^(\s*(?:目标页面|跳转目标|导航目标)\s*[:：]\s*)" + re.escape(source) + r"\s*$")
        hints = target.sub(lambda m: m.group(1) + page + ("\n  目标状态：" + state if state != "default" else ""), hints)
        hints = re.sub(r"(?<![A-Za-z0-9_-])" + re.escape(source) + r"(?![A-Za-z0-9_-])", page, hints)
    return hints


def deduplicate_binding_hints(hints):
    blocks = {}
    for text in hints:
        for block in split_binding_hint_blocks(text):
            event = binding_hint_field(block, "事件")
            if event:
                blocks.setdefault(event, block)
    return "\n\n".join(blocks.values())
