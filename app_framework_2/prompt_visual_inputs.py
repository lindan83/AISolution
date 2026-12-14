"""Lossless sharing of repeated HTML, CSS and inline image text in visual prompts."""

import json
import re
from collections import Counter

from .interaction_inputs import Dom, Node


_HTML_KEYS = {'html', 'htmlContent'}
_FRAGMENT_TAGS = {'head', 'style', 'section', 'main', 'div', 'svg', 'ul', 'ol', 'aside', 'header', 'footer'}
_STYLE = re.compile(r'(<style\b[^>]*>)(.*?)(</style\s*>)', re.I | re.S)
_DECLARATIONS = re.compile(r'\{[^{}]{48,}\}')
_STATE_SELECTOR = re.compile(
    r'body\s*>\s*section\[data-state=(?:"[^"]+"|\'[^\']+\')\]'
)
_IMAGE_URL = re.compile(r'data:image/[\w.+-]+(?:;[\w=.+-]+)*;base64,[\w+/=]{512,}', re.I)
_MARKER = '@v'


def _html_strings(value):
    if isinstance(value, dict):
        for key, item in value.items():
            if key in _HTML_KEYS and isinstance(item, str) and item.lstrip().startswith('<'):
                yield item
            else:
                yield from _html_strings(item)
    elif isinstance(value, list):
        for item in value:
            yield from _html_strings(item)


def _transform_html(value, transform):
    if isinstance(value, dict):
        return {key: transform(item) if key in _HTML_KEYS and isinstance(item, str)
                else _transform_html(item, transform) for key, item in value.items()}
    if isinstance(value, list):
        return [_transform_html(item, transform) for item in value]
    return value


def share_html_fragments(payloads):
    """Return original payloads or a catalog plus reversible HTML templates.

    Store exact fragment text even when CSS contains unusual syntax. Only use the
    parsed HTML tree for sharing when it can round-trip the original input.
    """
    sources = list(dict.fromkeys(_html_strings(payloads)))
    if sum(map(len, sources)) < 100_000:
        return payloads

    repeated = Counter()
    parsed = {}
    for source in sources:
        tree = Dom(source).root
        rendered = tree.render()
        prefix = source.removesuffix(rendered)
        if rendered and prefix + rendered == source and (
            not prefix.strip() or re.fullmatch(r'\s*<!doctype html>\s*', prefix, re.I)
        ):
            fragments = {}
            for node in tree.walk():
                if node.tag in _FRAGMENT_TAGS:
                    fragment = node.render()
                    if len(fragment) >= 512:
                        fragments[node] = fragment
                        repeated[fragment] += 1
            parsed[source] = (prefix, tree, fragments)

    marker = _MARKER
    while any(marker in source for source in sources):
        marker += '-'
    catalog = {}
    identities = {}

    def reference(text, content):
        if text not in identities:
            identity = str(len(identities) + 1)
            identities[text] = identity
            catalog[identity] = content()
        return f'{marker}{identities[text]}@'

    def pack_source(source):
        if source not in parsed:
            return source
        prefix, tree, fragments = parsed[source]

        def visit(node, use_catalog=True):
            fragment = fragments.get(node)
            if use_catalog and fragment and repeated[fragment] > 1:
                return reference(fragment, lambda: visit(node, use_catalog=False))
            inner = ''.join(visit(child) if isinstance(child, Node) else child for child in node.children)
            closing = f'</{node.tag}>' if node.tag and node.tag not in Dom.VOID and not node.opening.rstrip().endswith('/>') else ''
            return node.opening + inner + closing

        return prefix + visit(tree)

    templates = {source: pack_source(source) for source in sources}

    def candidates(text):
        yield from _IMAGE_URL.findall(text)
        for style in _STYLE.finditer(text):
            yield from _DECLARATIONS.findall(style[2])
            yield from _STATE_SELECTOR.findall(style[2])

    counts = Counter(fragment for text in dict.fromkeys([*templates.values(), *catalog.values()])
                     for fragment in candidates(text))

    def replace(match):
        value = match[0]
        if counts[value] > 1 and len(value) >= 30:
            return reference(value, lambda: value)
        return value

    def shorten(text):
        def shorten_style(style):
            css = _STATE_SELECTOR.sub(replace, _DECLARATIONS.sub(replace, style[2]))
            return style[1] + css + style[3]

        return _IMAGE_URL.sub(replace, _STYLE.sub(shorten_style, text))

    for identity, text in list(catalog.items()):
        catalog[identity] = shorten(text)
    for source, template in templates.items():
        templates[source] = shorten(template)

    if not catalog:
        return payloads

    result = _transform_html(payloads, lambda source: templates.get(source, source))
    result.insert(0, {
        'sharedHtmlFragments': catalog,
        'referenceRule': (
            f'In HTML values and sharedHtmlFragments, each {marker}<number>@ denotes the '
            'exact text at that ID. Resolve nested references in place, including in CSS. '
            'Keep all state-specific markup, styles and DOM order. References are input notation only.'
        ),
    })
    # Avoid enlarging requests for inputs with little overlap.
    return result if len(json.dumps(result, ensure_ascii=False)) < len(json.dumps(payloads, ensure_ascii=False)) else payloads


_CSS_BOUNDARY = re.compile(r'''/\*.*?\*/|"(?:\\.|[^"\\])*"|'(?:\\.|[^'\\])*'|[{};()]''', re.S)
_ROOT_STATE_SELECTOR = re.compile(
    r'''^\s*body\s*>\s*section\[data-state\s*=\s*(['"])([^'"]+)\1\]''', re.I,
)
_CSS_COMMENT = re.compile(r'/\*.*?\*/', re.S)


def _prune_state_rules(css, state_ids):
    """Drop only top-level rules that require an absent root state in every selector."""
    depth = 0
    parentheses = 0
    start = 0
    omitted = []
    discard = False
    for token in _CSS_BOUNDARY.finditer(css):
        boundary = token[0]
        if boundary == '(':
            parentheses += 1
        elif boundary == ')' and parentheses:
            parentheses -= 1
        elif not parentheses and boundary == '{':
            if depth == 0:
                selector = _CSS_COMMENT.sub('', css[start:token.start()])
                subjects = [_ROOT_STATE_SELECTOR.match(value) for value in selector.split(',')]
                discard = all(match and match[2] not in state_ids for match in subjects)
            depth += 1
        elif not parentheses and boundary == '}' and depth:
            depth -= 1
            if depth == 0:
                if discard:
                    omitted.append((start, token.end()))
                start = token.end()
        elif not parentheses and boundary == ';' and depth == 0:
            start = token.end()
    kept = []
    start = 0
    for first, end in omitted:
        kept.append(css[start:first])
        start = end
    return ''.join(kept) + css[start:]


def scope_projected_html(html, state_ids):
    """Filter state-scoped CSS for an analysis batch of already projected roots."""
    if not state_ids or len(html) < 50_000:
        return html
    root_states = {child.attrs['data-state'] for node in Dom(html).root.walk() if node.tag == 'body'
                   for child in node.children if isinstance(child, Node) and child.tag == 'section'
                   and child.attrs.get('data-state')}
    if not root_states:
        return html
    state_ids = state_ids | root_states
    return _STYLE.sub(lambda match: match[1] + _prune_state_rules(match[2], state_ids) + match[3], html)
