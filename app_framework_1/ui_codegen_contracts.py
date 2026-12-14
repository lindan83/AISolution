"""Screenshot-builder-local helpers; no HTML builder or integration execution dependencies."""

import re
from collections import defaultdict


def _expression_end(masked, start):
    from .compose_utils import _compose_vm_close

    position = start
    while position < len(masked):
        if masked[position] in '({[':
            position = _compose_vm_close(masked, position)
        elif masked[position] == ';':
            break
        elif masked[position] == '\n':
            previous = masked[start:position].rstrip()
            following = masked[position + 1:].lstrip()
            if previous and not previous.endswith(('.', '=', '->', '?:')) and not following.startswith(('.', '?.', '?:', 'else ')):
                break
        position += 1
    return position


def top_level_kotlin_functions(files):
    from .compose_utils import _compose_vm_arguments, _compose_vm_close, _compose_vm_mask

    functions = []
    for item in files:
        code = item.get('content', '')
        if not item.get('path', '').endswith('.kt'):
            continue
        masked = _compose_vm_mask(code)
        package = re.search(r'(?m)^\s*package\s+([\w.]+)', masked)
        package = package[1] if package else ''
        imports = {alias or target.rsplit('.', 1)[-1]: target for target, alias in
                   re.findall(r'(?m)^\s*import\s+([\w.]+)(?:\s+as\s+(\w+))?\s*$', masked)}
        wildcard_imports = re.findall(r'(?m)^\s*import\s+([\w.]+)\.\*\s*$', masked)
        declaration = re.compile(
            r'(?P<annotations>(?:@[\w.]+(?:\([^\n]*\))?\s+)*)'
            r'(?P<modifiers>(?:(?:public|internal|private|inline|tailrec|suspend|operator|infix)\s+)*)'
            r'\bfun\s+(?:<[^\n{}]+>\s*)?(?:(?P<receiver>[\w.]+)\.)?(?P<name>\w+)\s*\('
        )
        for match in declaration.finditer(masked):
            prefix = masked[:match.start()]
            if prefix.count('{') != prefix.count('}'):
                continue
            opening = match.end() - 1
            closing = _compose_vm_close(masked, opening)
            body = re.match(r'\s*(?::[^\n={]+\s*)?([={])', masked[closing + 1:])
            if not body:
                continue
            start = closing + 1 + body.start(1)
            end = _compose_vm_close(masked, start) if body[1] == '{' else _expression_end(masked, start + 1)
            parameters = []
            for text in _compose_vm_arguments(code, opening, closing):
                declaration = _compose_vm_mask(text)
                name = declaration.split(':', 1)[0].strip()
                parameters.append((name, '=' in declaration))
            name = match['name']
            annotations = {imports.get(annotation, annotation)
                           for annotation in re.findall(r'@([\w.]+)', match['annotations'])}
            functions.append(dict(name=name, qualified=f'{package}.{name}', package=package,
                composable=bool(annotations & {'Composable', 'androidx.compose.runtime.Composable'}),
                preview=bool(annotations & {'Preview', 'androidx.compose.ui.tooling.preview.Preview'}),
                private='private' in match['modifiers'].split(), receiver=match['receiver'],
                path=item['path'], imports=imports, wildcard_imports=wildcard_imports,
                parameters=parameters, masked=masked[start + 1:end]))
    return functions


def validate_compose_page_references(files, namespace):
    """Check static source references from the generated application host."""
    functions = top_level_kotlin_functions(files)
    by_name = defaultdict(list)
    for function in functions:
        by_name[function['qualified']].append(function)
    entry = f'{namespace}.AppNavHost'
    roots = [function for function in by_name[entry] if function['composable']
             and not function['private'] and not function['receiver']
             and all(default for _, default in function['parameters'])]
    if len(roots) != 1:
        raise ValueError('AI must generate one callable top-level AppNavHost() in the application namespace')

    references = re.compile(r'\b([A-Za-z_]\w*(?:\s*\.\s*[A-Za-z_]\w*)*)\s*(?:<[^<>\n]+>\s*)?(?=[({])')
    function_references = re.compile(r'(?<![\w:])::\s*([A-Za-z_]\w*)\b')
    visited = set()
    pending = roots.copy()
    while pending:
        caller = pending.pop()
        if id(caller) in visited:
            continue
        visited.add(id(caller))
        for symbol in references.findall(caller['masked']) + function_references.findall(caller['masked']):
            qualified = re.sub(r'\s+', '', symbol)
            qualifier, dot, name = qualified.rpartition('.')
            if dot and qualified in by_name:
                targets = by_name[qualified]
            else:
                imported = caller['imports'].get(name)
                targets = by_name.get(imported or f"{caller['package']}.{name}", [])
                if not targets and not imported:
                    candidates = [by_name[f'{package}.{name}'] for package in caller['wildcard_imports']
                                  if f'{package}.{name}' in by_name]
                    targets = candidates[0] if len(candidates) == 1 else []
                if qualifier:
                    targets = [target for target in targets if target['receiver']]
            pending.extend(target for target in targets if not target['private'] or target['path'] == caller['path'])

    missing = sorted({f"{function['qualified']} ({function['path']})"
                      for function in functions if function['composable'] and function['name'].endswith('Screen')
                      and not function['preview'] and id(function) not in visited})
    if missing:
        raise ValueError('Generated Compose pages have no reference reachable from AppNavHost: '
                         + ', '.join(missing)
                         + '. Connect each page through the navigation graph or its owning page.')


def validate_page_state_ownership(files, platform, architecture):
    if str(architecture).upper() != 'MVVM':
        return
    owners = {}
    for item in files:
        path = item['path'].replace('\\', '/')
        code = item['content']
        if platform == 'flutter':
            is_page = bool(re.search(r'class\s+\w+(?:Screen|Page)\b', code))
        else:
            is_page = bool(re.search(r'class\s+\w+(?:Activity|Fragment)\b|fun\s+\w+Screen\(', code))
        if not is_page:
            continue
        # Explicit universal models are never page-local, irrespective of
        # whether callers create separate instances of the same class.
        for name in set(re.findall(r'\b(?:App|Global|Shared)(?:ViewModel|Controller|Notifier)\b', code)):
            owners.setdefault(name, set()).add(path)
    violations = {name: sorted(paths) for name, paths in owners.items() if len(paths) > 1}
    if violations:
        raise ValueError('MVVM pages must own separate ViewModel/Controller/Notifier types; '
                         'move explicit session/flow state into dedicated stores, not a universal page model: '
                         + repr(violations))


def validate_entry_points(files, entries, platform):
    if platform != 'compose':
        return
    from .compose_utils import _compose_vm_mask, _compose_vm_close
    source={f['path']:f['content'] for f in files}
    for entry in entries:
        code=source[entry['path']];masked=_compose_vm_mask(code)
        symbol = entry['symbol']
        function = symbol.rsplit('.', 1)[-1]
        package_match = re.search(r'(?m)^\s*package\s+([\w.]+)', masked)
        package = package_match[1] if package_match else ''
        if '.' in symbol and symbol.rsplit('.', 1)[0] != package:
            raise ValueError(f'Planned screen entry package differs from source: {symbol}; actual package={package}')
        matches = []
        for match in re.finditer(r'\bfun\s+' + re.escape(function) + r'\s*\(', masked):
            # A screen must be top-level; a class/object method is not an equivalent entry.
            prefix = masked[:match.start()]
            if prefix.count('{') == prefix.count('}'):
                matches.append(match)
        if len(matches)!=1:raise ValueError(f"Planned screen entry is missing or ambiguous: {entry['symbol']}")
        opening=masked.index('(',matches[0].start());closing=_compose_vm_close(masked,opening)
        actual=code[opening+1:closing].strip().rstrip(',')
        expected=[p['name']+': '+p['type']+(' = '+p['default'] if p.get('default') is not None else '') for p in entry['parameters']]
        reference = ','.join(expected)
        if canonical_kotlin_signature(actual, code, reference) != canonical_kotlin_signature(reference, code, reference):
            raise ValueError(f"Screen signature differs from plan: {entry['symbol']}; expected {expected}, actual {actual}")


def canonical_kotlin_signature(signature, code, reference=''):
    """Resolve explicit imports while retaining parameter names, defaults and type arguments."""
    imports = {}
    for qualified, alias in re.findall(r'(?m)^\s*import\s+([\w.]+)(?:\s+as\s+(\w+))?\s*$', code):
        imports[alias or qualified.rsplit('.', 1)[-1]] = qualified
    wildcards = set(re.findall(r'(?m)^\s*import\s+([\w.]+)\.\*\s*$', code))
    package = re.search(r'(?m)^\s*package\s+([\w.]+)', code)
    reference_names = {}
    for qualified in re.findall(r'\b[a-z_]\w*(?:\.[A-Za-z_]\w*)+\b', reference):
        namespace, name = qualified.rsplit('.', 1)
        if namespace in wildcards or (package and namespace == package[1]):
            reference_names.setdefault(name, set()).add(qualified)
    builtins = {name: 'kotlin.' + name for name in (
        'Unit', 'String', 'Int', 'Long', 'Float', 'Double', 'Boolean', 'Char', 'Byte', 'Short',
        'Any', 'Nothing', 'Array', 'IntArray', 'LongArray', 'BooleanArray')}
    builtins.update({name: 'kotlin.collections.' + name for name in (
        'List', 'MutableList', 'Set', 'MutableSet', 'Map', 'MutableMap', 'Collection', 'MutableCollection', 'Iterable')})
    tokens = re.findall(r'"""[\s\S]*?"""|"(?:\\.|[^"\\])*"|\'(?:\\.|[^\'\\])*\'|/\*[\s\S]*?\*/|//[^\n]*|[A-Za-z_]\w*(?:\.[A-Za-z_]\w*)*|\S', signature)
    tokens = [token for token in tokens if not token.startswith(('/*', '//'))]
    result = []
    for index, token in enumerate(tokens):
        # Parameter identifiers precede ':' and must not be resolved as imported types.
        if index + 1 < len(tokens) and tokens[index + 1] == ':':
            result.append(token)
            continue
        root, dot, suffix = token.partition('.')
        resolved = imports.get(root) or builtins.get(root)
        candidates = reference_names.get(root, set())
        if resolved is None and len(candidates) == 1:
            resolved = next(iter(candidates))
        result.append(resolved + (dot + suffix if dot else '') if resolved else token)
    return ''.join(result)
