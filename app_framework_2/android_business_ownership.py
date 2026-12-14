"""Reuse page-owned SDK callbacks instead of generating another assembly owner."""

import json
import re

from .compose_utils import _compose_vm_close, _compose_vm_mask
from .ui_render_evidence import android_business_calls


def _parameters(source):
    mask = _compose_vm_mask(source)
    depth = {'(': 0, '[': 0, '{': 0, '<': 0}
    opening = {')': '(', ']': '[', '}': '{', '>': '<'}
    start, parts = 0, []
    for index, char in enumerate(mask):
        if char in depth:
            depth[char] += 1
        elif char in opening and not (char == '>' and index and mask[index - 1] == '-'):
            key = opening[char]
            depth[key] = max(0, depth[key] - 1)
        elif char == ',' and not any(depth.values()):
            parts.append(source[start:index])
            start = index + 1
    if source[start:].strip():
        parts.append(source[start:])
    return parts


def _methods(source):
    mask = _compose_vm_mask(source)
    methods = []
    for match in re.finditer(r'\b(?:(private|public|override)\s+)?fun\s+(\w+)\s*\(', mask):
        args_end = _compose_vm_close(mask, match.end() - 1)
        block = re.match(r'\s*(?::\s*[\w.<>,? ]+)?\s*\{', mask[args_end + 1:])
        if not block:
            continue
        opening = args_end + 1 + block.end() - 1
        end = _compose_vm_close(mask, opening)
        args = _parameters(source[match.end():args_end])
        params = []
        for argument in args:
            param = re.fullmatch(r'\s*(\w+)\s*:\s*(.+?)\s*', argument, re.S)
            if not param:
                break
            params.append((param[1], re.sub(r'\s+', '', param[2])))
        else:
            methods.append({'start': match.start(), 'opening': opening, 'end': end, 'name': match[2],
                            'modifier': match[1], 'params': params, 'body': source[opening + 1:end]})
    return methods


def _page_callbacks(item):
    source = item['content']
    if not item['path'].endswith('.kt') or not any(android_business_calls(source)):
        return None
    mask = _compose_vm_mask(source)
    owner = re.search(r'\bclass\s+(\w+)[^\n{]*\bAppCompatActivity\b', mask)
    if not owner:
        return None
    factories = []
    pattern = r'\bprivate\s+(?:val\s+(\w+)(?:\s*:\s*\w+)?|fun\s+(\w+)\(\s*\)(?:\s*:\s*\w+)?)\s*=\s*object\s*:\s*(\w+)\s*\{'
    for factory in re.finditer(pattern, mask):
        end = _compose_vm_close(mask, factory.end() - 1)
        methods = [method for method in _methods(source)
                   if factory.end() <= method['start'] < method['end'] <= end]
        business = {method['name']: method for method in methods if any(android_business_calls(method['body']))}
        if business:
            factories.append({'owner': owner[1], 'type': factory[3],
                              'expression': factory[1] or factory[2] + '()', 'methods': business})
    return factories[0] if len(factories) == 1 else None


def expose_page_business_callbacks(files):
    """Add an explicitly typed accessor; the SDK implementation stays in its batch."""
    result = []
    for item in files:
        factory = _page_callbacks(item)
        source = item['content']
        if factory and not re.search(r'\bfun\s+builder2BusinessCallbacks\s*\(', _compose_vm_mask(source)):
            mask = _compose_vm_mask(source)
            declaration = re.search(r'\bclass\s+' + re.escape(factory['owner']) + r'\b[^\n{]*\{', mask)
            end = _compose_vm_close(mask, declaration.end() - 1)
            accessor = '\n    fun builder2BusinessCallbacks(): ' + factory['type'] + ' = ' + factory['expression'] + '\n'
            source = source[:end] + accessor + source[end:]
        result.append(dict(item, content=source))
    return result


def business_ownership_prompt(files):
    rows = []
    for item in files:
        factory = _page_callbacks(item)
        if factory:
            rows.append({'source': item['path'], 'activity': factory['owner'], 'callbackType': factory['type'],
                         'accessor': 'builder2BusinessCallbacks()',
                         'operations': {name: list(android_business_calls(method['body']))
                                        for name, method in factory['methods'].items()}})
    return '''
ANDROID ASSEMBLY BUSINESS OWNERSHIP:
Each SDK interaction has exactly one source owner. Page batches already implement the
operations below. Reuse activity.builder2BusinessCallbacks() and forward these operation
methods with their original arguments. Assembly may decorate navigation/back callbacks,
but must not create another Builder2Business.invoke or helper for an owned operation.
Do not replace page receivers, OTP cooldown/error behavior or lifecycle checks.
Confirmed page callback APIs:\n''' + json.dumps(rows, ensure_ascii=False) + '\nExisting SDK source owners:\n' + json.dumps(
        {action: item['path'] for item in files for action in android_business_calls(item['content']) if action},
        ensure_ascii=False)


def reject_remaining_assembly_owners(pages, assembly):
    from .builder2_utils import PhaseValidationError
    page_owners = {}
    for item in pages:
        for action in android_business_calls(item['content']):
            if action:
                page_owners.setdefault(action, set()).add(item['path'])
    multiple = {action: paths for action, paths in page_owners.items() if len(paths) > 1}
    if multiple:
        raise PhaseValidationError('Page batches have conflicting SDK owners: ' + json.dumps(
            {action: sorted(paths) for action, paths in multiple.items()}),
            sorted({path for paths in multiple.values() for path in paths}))
    owners = {action: item['path'] for item in pages for action in android_business_calls(item['content']) if action}
    conflicts = [(action, owners[action], item['path']) for item in assembly
                 for action in android_business_calls(item['content']) if action in owners]
    if conflicts:
        raise PhaseValidationError('Assembly must reuse existing SDK owners: ' + '; '.join(
            f'{action}: page={page}, duplicate={duplicate}' for action, page, duplicate in conflicts),
            sorted({duplicate for _, _, duplicate in conflicts}))
    dynamic = sorted({item['path'] for item in assembly if None in android_business_calls(item['content'])})
    if dynamic:
        raise PhaseValidationError('Assembly SDK helpers require direct literal interaction IDs; '
                                   'reuse page callbacks for existing operations', dynamic)


def reuse_page_business_callbacks(pages, assembly):
    factories = [factory for item in pages if (factory := _page_callbacks(item))]
    all_actions = {action for item in [*pages, *assembly]
                   for action in android_business_calls(item['content']) if action}
    result = []
    for item in assembly:
        source = item['content']
        if not item['path'].endswith('.kt'):
            result.append(item)
            continue
        methods = _methods(source)
        mask = _compose_vm_mask(source)
        changes = []
        for method in methods:
            if method['modifier'] != 'override':
                continue
            for factory in factories:
                owned = factory['methods'].get(method['name'])
                if not owned or [typ for _, typ in owned['params']] != [typ for _, typ in method['params']]:
                    continue
                page_ids = {value for value in android_business_calls(owned['body']) if value}
                # Only reconcile an implementation that repeats the page's interaction IDs.
                if not page_ids or not any(json.dumps(value) in method['body'] for value in page_ids):
                    continue
                actions = {value for value in android_business_calls(method['body']) if value}
                actions.update(value for value in all_actions if json.dumps(value) in method['body'])
                pending, visited = [method], set()
                while pending:
                    current = pending.pop()
                    if current['start'] in visited:
                        continue
                    visited.add(current['start'])
                    actions.update(value for value in android_business_calls(current['body']) if value)
                    for helper in methods:
                        if helper['modifier'] == 'private' and re.search(
                                r'(?<![\w.])' + re.escape(helper['name']) + r'\s*\(', _compose_vm_mask(current['body'])):
                            pending.append(helper)
                if actions - page_ids:
                    continue  # Preserve custom operations; let the located validation request a repair.
                enclosing = [parent for parent in methods if parent['opening'] < method['start'] < parent['end']
                             and any(typ == factory['owner'] for _, typ in parent['params'])]
                if not enclosing:
                    continue
                parent = min(enclosing, key=lambda row: row['end'] - row['opening'])
                activity = next(name for name, typ in parent['params'] if typ == factory['owner'])
                objects = list(re.finditer(r'\bobject\s*:\s*' + re.escape(factory['type']) + r'\s*\{', mask[:method['start']]))
                if not any(_compose_vm_close(mask, obj.end() - 1) >= method['end'] for obj in objects):
                    continue
                args = ', '.join(name for name, _ in method['params'])
                changes.append((method['opening'] + 1, method['end'],
                                f'\n                {activity}.builder2BusinessCallbacks().{method["name"]}({args})\n            '))
                break
        for start, end, replacement in sorted(changes, reverse=True):
            source = source[:start] + replacement + source[end:]
        # SDK helper declarations with no callers would still be duplicate source owners.
        # Remove only private, now-unreferenced methods that directly invoke the SDK port.
        while True:
            removed = False
            for method in _methods(source):
                if method['modifier'] != 'private' or not list(android_business_calls(method['body'])):
                    continue
                other = source[:method['start']] + source[method['end'] + 1:]
                name = re.escape(method['name'])
                if re.search(r'(?<![\w.])' + name + r'\s*\(|::\s*' + name + r'\b', _compose_vm_mask(other)):
                    continue
                source = other
                removed = True
                break
            if not removed:
                break
        result.append(dict(item, content=source))
    return result
