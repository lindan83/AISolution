"""Require a source-backed local exit from KYC retention close controls."""

import re
from pathlib import Path


RULES = '''
KYC EXIT IS LOCAL NAVIGATION (ALL PLATFORMS):
- For every action carrying kycExit, implement its confirmed pop/home behavior in the UI.
  Never gate it on the SDK or leave an unconnected navigation callback.
- Continue editing dismisses the retention UI and retains the form/draft; close exits the flow.

ANDROID VIEWS SOURCE CONTRACT (the following method/Activity rules apply only to Android Views):
- Tag the page's local exit method with this exact comment, replacing the ID and method:
  // @builder2-local-navigation <interactionId> kyc_exit <method>
- The tagged method must close the retention UI and invoke real local Activity/task navigation.
  Keep flow-entry/home fallback and actual caller rules from kycExit; never use the static
  overlay's background as a destination or return into authentication from a flow entry.
- Bind the actual close control to that method. For an owned Dialog with an exit callback,
  pass ::<method> as that constructor callback and invoke it from the close control listener.
- Continue editing only dismisses the Dialog and retains the form/draft. Closing to exit
  is a different action and requires a real local navigation receiver in the pure UI app.
'''


def _method_bodies(code, name):
    from .compose_utils import _compose_vm_mask, _compose_vm_close
    masked = _compose_vm_mask(code)
    result = []
    for declaration in re.finditer(r'\bfun\s+' + re.escape(name) + r'\s*\(', masked):
        closing = _compose_vm_close(masked, declaration.end() - 1)
        body = re.match(r'\s*(?::\s*[^={\n]+)?\s*\{', masked[closing + 1:])
        if body:
            opening = closing + body.end()
            end = _compose_vm_close(masked, opening)
            result.append(masked[opening + 1:end])
    return result


def _owner_evidence(item, method, sources, action):
    from .compose_utils import _compose_vm_mask, _compose_vm_close, _compose_vm_arguments
    code = item['content']
    rows = _method_bodies(code, method)
    if len(rows) != 1:
        return False, False, set(), ''
    body = rows[0]
    effect = bool(re.search(r'\b(?:finish|finishAffinity)\s*\(', body))
    for call in re.finditer(r'\b([\w.]+)\.(exit|popKycCaller|returnHome)\s*\(\s*this\b', body):
        owner, callee = call[1].rsplit('.', 1)[-1], call[2]
        for target in sources:
            if re.search(r'\b(?:object|class)\s+' + re.escape(owner) + r'\b', _compose_vm_mask(target['content'])):
                effect |= any(re.search(r'\b(?:finish|finishAffinity|startActivity|returnHome)\s*\(', implementation)
                              for implementation in _method_bodies(target['content'], callee))
    bound = False
    allowed = {item['path']}
    page_mask = _compose_vm_mask(code)
    for trigger in action.get('triggerElementIds', []):
        bound |= bool(re.search(rf'\b{re.escape(trigger)}\.setOnClickListener\s*\{{\s*{re.escape(method)}\s*\(', page_mask))
        for dialog in sources:
            raw, masked = dialog['content'], _compose_vm_mask(dialog['content'])
            callback = re.search(rf'\b{re.escape(trigger)}\.setOnClickListener\s*\{{\s*(\w+)\s*\(', masked)
            if not callback:
                continue
            for declaration in re.finditer(r'\bclass\s+(\w+)\s*\(', masked):
                start = declaration.end() - 1
                params = _compose_vm_arguments(raw, start, _compose_vm_close(masked, start))
                names = [param.split(':', 1)[0].strip().split()[-1] for param in params]
                if callback[1] not in names:
                    continue
                index = names.index(callback[1])
                for construction in re.finditer(r'\b' + re.escape(declaration[1]) + r'\s*\(', page_mask):
                    opening = construction.end() - 1
                    args = _compose_vm_arguments(code, opening, _compose_vm_close(page_mask, opening))
                    if index < len(args) and re.fullmatch(r'\s*::\s*' + re.escape(method) + r'\s*', args[index]):
                        bound = True
                        allowed.add(dialog['path'])
    return effect, bound, allowed, body


def _exit_error(message, paths):
    from .builder2_utils import PhaseValidationError
    raise PhaseValidationError(message, sorted(set(paths)))


def validate_kyc_exit_navigation(files, navigation, platform, *, require_effect=True):
    if platform != 'android':
        return
    from .compose_utils import _compose_vm_mask
    sources = [item for item in files if item['path'].endswith('.kt')]
    for action in (navigation or {}).get('actions', []):
        if not action.get('kycExit'):
            continue
        marker = re.compile(r'(?m)^\s*//\s*@builder2-local-navigation\s+' + re.escape(action['id']) +
                            r'\s+kyc_exit\s+(\w+)\s*$')
        owners = [(item, match[1]) for item in sources for match in marker.finditer(item['content'])]
        if not owners:
            locations = [item['path'] for item in sources if any(trigger in item['content']
                         for trigger in action.get('triggerElementIds', []))]
            dialogs = {name for item in sources if item['path'] in locations
                       for name in re.findall(r'\bclass\s+(\w+)\s*\(', _compose_vm_mask(item['content']))}
            locations += [item['path'] for item in sources if any(
                re.search(r'\b' + re.escape(name) + r'\s*\(', _compose_vm_mask(item['content'])) for name in dialogs)]
            _exit_error(f'KYC exit {action["id"]} needs a tagged local method in its owning page batch', locations)
        evidence = [(item, method, *_owner_evidence(item, method, sources, action)) for item, method in owners]
        actual = [row for row in evidence if row[3]]
        if len(actual) != 1:
            _exit_error(f'KYC exit {action["id"]} needs one method bound to its actual close control; '
                        f'found {len(actual)} bound owners and {len(owners)} markers', [item['path'] for item, _ in owners])
        item, method, effect, _, allowed, body = actual[0]
        if (require_effect and not effect) or (not effect and re.search(r'\?\.onExitKyc\s*\(', body)):
            receiver_names = {call[1].rsplit('.', 1)[-1] for call in re.finditer(
                r'\b([\w.]+)\.(?:exit|popKycCaller|returnHome)\s*\(\s*this\b', body)}
            receivers = [target['path'] for target in sources if target['path'] != item['path'] and any(
                re.search(r'\b(?:object|class)\s+' + re.escape(name) + r'\b', _compose_vm_mask(target['content']))
                for name in receiver_names)]
            _exit_error(f'KYC exit {action["id"]} has no concrete local navigation effect; '
                        'a nullable callback is insufficient', receivers or [item['path']])
        # A second host must not replace a listener already owned by a valid page/Dialog.
        for other in sources:
            if other['path'] in allowed:
                continue
            masked = _compose_vm_mask(other['content'])
            if any(re.search(rf'\bR\.id\.{re.escape(trigger)}\b[\s\S]{{0,160}}?setOnClickListener', masked)
                   for trigger in action.get('triggerElementIds', [])):
                _exit_error(f'KYC exit {action["id"]} is already owned by {item["path"]}; '
                            'assembly must not reflect private dialogs or replace their close listener', [other['path']])


def validate_written_kyc_exit(config, navigation):
    root = Path(config.project_dir)
    files = [{'path': path.relative_to(root).as_posix(), 'content': path.read_text(encoding='utf-8')}
             for source in ('java', 'kotlin') for path in (root / 'app/src/main' / source).rglob('*.kt')]
    validate_kyc_exit_navigation(files, navigation, config.platform)


def reconcile_assembly_kyc_exit(page_files, assembly_files, navigation, platform):
    """Remove only duplicate host listener installers after proving page ownership."""
    if platform != 'android' or not any(action.get('kycExit') for action in navigation.get('actions', [])):
        return assembly_files
    validate_kyc_exit_navigation(page_files, navigation, platform, require_effect=False)
    from .compose_utils import _compose_vm_mask, _compose_vm_close
    actions = [action for action in navigation['actions'] if action.get('kycExit')]
    triggers = {trigger for action in actions for trigger in action.get('triggerElementIds', [])}
    result, obsolete = [], set()
    for item in assembly_files:
        source = item['content']
        if item['path'].endswith('.kt'):
            masked = _compose_vm_mask(source)
            spans = []
            for declaration in re.finditer(r'\bfun\s+(\w+)\s*\(', masked):
                closing = _compose_vm_close(masked, declaration.end() - 1)
                body = re.match(r'\s*(?::\s*[^={\n]+)?\s*\{', masked[closing + 1:])
                if not body:
                    continue
                opening = closing + body.end()
                end = _compose_vm_close(masked, opening)
                implementation = masked[opening + 1:end]
                override = any(re.search(rf'\bR\.id\.{re.escape(trigger)}\b[\s\S]{{0,160}}?setOnClickListener', implementation)
                               for trigger in triggers)
                if not override or re.search(r'Builder2Business|\.onSubmit\s*\(|\.onProfile\s*\(', implementation):
                    continue
                start = masked.rfind('\n', 0, declaration.start()) + 1
                prefix = masked[start:declaration.start()].strip()
                if prefix and not re.fullmatch(r'(?:(?:private|public|internal|override|open|suspend)\s*)+', prefix):
                    continue
                spans.append((start, end + 1))
                obsolete.add(declaration[1])
            for start, end in sorted(spans, reverse=True):
                source = source[:start] + source[end:]
            for action in actions:
                source = re.sub(r'(?m)^\s*//\s*@builder2-local-navigation\s+' + re.escape(action['id']) +
                                r'\s+kyc_exit\s+\w+\s*$', '', source)
        result.append(dict(item, content=source))
    for item in result:
        if not item['path'].endswith('.kt'):
            continue
        lines = item['content'].splitlines(keepends=True)
        kept = []
        for line in lines:
            remove = False
            for method in obsolete:
                match = re.fullmatch(r'\s*([^\n]*?)\b' + re.escape(method) + r'\([^\n]*\)\s*;?\s*', line)
                if match and re.fullmatch(r'(?:[\w.]+\([^()]*\)\.)?(?:[\w.]+\.)?', match[1].strip()):
                    remove = True
            if not remove:
                kept.append(line)
        item['content'] = ''.join(kept)
    validate_kyc_exit_navigation(page_files + result, navigation, platform)
    return result
