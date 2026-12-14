"""A fixed attachment boundary before main-tab Fragment model binding."""

import re
from pathlib import Path


RULES = '''
ANDROID MAIN-TAB FRAGMENT LIFECYCLE:
- Before getting a new Fragment's ViewModel or invoking its model-binding helper, call
  attachMainContentFragment(manager, containerId, fragment, tag) as an unconditional
  statement in the same method. Import it from the application namespace's builder2 package.
  The builder supplies this function; never generate or modify its implementation.
- It synchronously adds an unattached Fragment with max lifecycle CREATED, before its view
  is created. Then bind its page-scoped ViewModel/input/callbacks, and finally show it and
  promote its lifecycle to RESUMED. Do not obtain a ViewModel on a new detached Fragment.
- Bind input/model/callback fields synchronously when already on the main thread.
  Post to the main Handler only for background callers, so onViewCreated sees the bound model.
- Retain Fragment-scoped ViewModels and saved drafts; do not move unrelated tab models into
  an Activity-wide model or replace ViewModels with newly allocated instances to hide crashes.
'''


def attachment_file(namespace):
    return {'path': 'app/src/main/java/' + namespace.replace('.', '/') + '/builder2/Builder2FragmentAttachment.kt',
            'content': f'''package {namespace}.builder2

import androidx.fragment.app.Fragment
import androidx.fragment.app.FragmentManager
import androidx.lifecycle.Lifecycle

internal fun attachMainContentFragment(manager: FragmentManager, containerId: Int, fragment: Fragment, tag: String) {{
    if (fragment.isAdded) return
    check(!manager.isStateSaved) {{ "Cannot attach main content after state was saved" }}
    manager.beginTransaction()
        .setReorderingAllowed(true)
        .add(containerId, fragment, tag)
        .setMaxLifecycle(fragment, Lifecycle.State.CREATED)
        .commitNow()
}}
'''}


def validate_fragment_lifecycle(files):
    from .compose_utils import _compose_vm_mask, _compose_vm_arguments, _compose_vm_close
    from .kotlin_source import functions
    for item in files:
        if not item['path'].endswith('.kt'):
            continue
        code = item['content']
        mask = _compose_vm_mask(code)
        if not re.search(r'\bclass\s+Builder2MainContainerActivity\b', mask):
            continue
        rows = functions(code)
        if any(row['name'] == 'attachMainContentFragment' for row in rows):
            raise ValueError('Main container must not shadow the framework Fragment attachment helper')
        existing_getters = {match[1] for match in re.finditer(
            r'\bfun\s+(\w+)\s*\([^)]*\)\s*(?::[^=\n{]+)?=\s*[^\n]*\bfindFragmentByTag\s*\(', mask)}
        for row in rows:
            getter = mask[row['open'] + 1:row['end']]
            if 'findFragmentByTag(' in getter and not re.search(r'\?:|\bcreateContent\s*\(', getter):
                existing_getters.add(row['name'])
        binders = set()
        for row in rows:
            body = mask[row['open'] + 1:row['end']]
            owners = set(re.findall(r'\bViewModelProvider\s*\(\s*(\w+)\b', body))
            params = {m[1] for param in row['parameters']
                      if (m := re.match(r'\s*(\w+)\s*:\s*(?:[\w.]+\.)?Fragment\b', param))}
            if owners & params:
                binders.add(row['name'])
        for row in rows:
            body = code[row['open'] + 1:row['end']]
            visible = _compose_vm_mask(body)
            def scope_at(position):
                stack = []
                for index, char in enumerate(visible[:position]):
                    if char == '{':
                        stack.append(index)
                    elif char == '}' and stack:
                        stack.pop()
                return tuple(stack)
            attachments = []
            for call in re.finditer(r'\b(?:[\w.]+\.)?attachMainContentFragment\s*\(', visible):
                opening = call.end() - 1
                closing = _compose_vm_close(visible, opening)
                args = _compose_vm_arguments(body, opening, closing)
                # A conditional call does not establish the attachment boundary.
                prefix = visible[visible.rfind('\n', 0, call.start()) + 1:call.start()]
                if len(args) == 4 and not prefix.strip():
                    attachments.append((call.start(), args[2].strip()))
            requests = [(call.start(), call[1]) for call in re.finditer(
                r'\bViewModelProvider\s*\(\s*(\w+)\b', visible)]
            for binder in binders:
                requests += [(call.start(), call[1]) for call in re.finditer(
                    rf'\b{re.escape(binder)}\s*\(\s*(\w+)\b', visible)]
            for position, owner in requests:
                if any(re.match(rf'\s*{re.escape(owner)}\s*:\s*(?:[\w.]+\.)?Fragment\b', param)
                       for param in row['parameters']):
                    continue  # Checked at the caller's binding boundary.
                if owner == 'this':
                    continue  # Activity-owned model.
                lookup_names = '|'.join(re.escape(name) for name in {'findFragmentByTag', *existing_getters})
                safe_lookup = re.search(rf'\bval\s+{re.escape(owner)}\s*=\s*(?:[\w.]+\.)?'
                                        rf'(?:{lookup_names})\([^\n]*', visible[:position])
                if safe_lookup and '?:' not in safe_lookup[0]:
                    continue  # Existing Fragment queried from the manager, without a new-object fallback.
                if any(name == owner and earlier < position and scope_at(earlier) == scope_at(position)
                       for earlier, name in attachments):
                    continue
                raise ValueError(f'Main-tab Fragment must be attached before ViewModel/model binding: '
                                 f'{item["path"]}:{row["name"]} ({owner})')


def install_attachment(config, files):
    owned = attachment_file(config.namespace)
    for item in files:
        if item['path'] == owned['path'] and item['content'] != owned['content']:
            raise ValueError('Generated source changed framework-owned Fragment attachment helper')
    if not any(item['path'] == owned['path'] for item in files):
        files.append(owned)
    validate_fragment_lifecycle(files)
    return files


def validate_written_fragment_lifecycle(config):
    root = Path(config.project_dir)
    files = [{'path': path.relative_to(root).as_posix(), 'content': path.read_text(encoding='utf-8')}
             for source in ('java', 'kotlin') for path in (root / 'app/src/main' / source).rglob('*.kt')]
    validate_fragment_lifecycle(files)
