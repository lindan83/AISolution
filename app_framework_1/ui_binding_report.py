"""Screenshot-builder-local helpers; no HTML builder or integration execution dependencies."""

import json
import re
import uuid
from pathlib import Path


UI_BINDING_VERSION = 1


UI_BINDING_MANIFEST = 'ui_binding_manifest.json'


UI_BINDING_IDENTITIES = 'ui_binding_identities.json'


def normalized_name(value):
    return re.sub(r'[-_\s]+', '-', str(value).strip().lower())


def load_contract(path):
    data = json.loads(Path(path).read_text(encoding='utf-8'))
    if data.get('schemaVersion') != UI_BINDING_VERSION or data.get('kind') != 'ui_binding_manifest':
        raise ValueError('Unsupported UI binding manifest schema')
    pages, events = set(), set()
    for page in data.get('pages', []):
        if not page.get('pageId') or page['pageId'] in pages:
            raise ValueError('Missing or duplicated stable pageId')
        pages.add(page['pageId'])
        for event in page.get('events', []):
            if not event.get('eventId') or event['eventId'] in events:
                raise ValueError('Missing or duplicated stable eventId')
            events.add(event['eventId'])
    return data


def prepare_identities(design_root, screens):
    """Persist identity separately from labels. Explicit pageId wins on rename.

    Keep the registry under version control; rename by keeping pageId and adding
    aliases there, or by retaining pageId in the source analysis. Unknown pages
    get new identities rather than unsafe semantic guesses.
    """
    path = Path(design_root) / UI_BINDING_IDENTITIES
    data = json.loads(path.read_text()) if path.exists() else {'schemaVersion': 1, 'pages': []}
    if data.get('schemaVersion') != 1:
        raise ValueError('Unsupported UI identity registry')
    for screen in screens:
        name = str(screen.get('screen_name') or screen.get('name') or '')
        if not name:
            continue
        explicit = screen.get('pageId')
        candidates = [p for p in data['pages'] if (p['pageId'] == explicit if explicit else
                      normalized_name(name) in {normalized_name(x) for x in p.get('aliases', [])})]
        if len(candidates) > 1:
            raise ValueError(f'Ambiguous UI identity: {name}')
        page = candidates[0] if candidates else {'pageId': explicit or str(uuid.uuid4()), 'aliases': [], 'events': {}}
        if not candidates:
            data['pages'].append(page)
        if name not in page['aliases']:
            page['aliases'].append(name)
        screen['pageId'] = page['pageId']
        page['requiredApiEvents'] = []
        for event_alias in re.findall(r"(?m)^\s*(?:-\s*)?事件[：:]\s*([^\n]+)", str(screen.get('bindingHints') or '')):
            event_alias = event_alias.strip()
            if event_alias not in page['events']:
                # Retain page-qualified event identity when only its page label changes.
                suffix = event_alias.split('.', 1)[1] if '.' in event_alias and event_alias.split('.', 1)[0] in page['aliases'] else None
                previous = {eid for alias, eid in page['events'].items() if suffix and
                            alias.split('.', 1)[0] in page['aliases'] and alias.partition('.')[2] == suffix}
                page['events'][event_alias] = next(iter(previous)) if len(previous) == 1 else str(uuid.uuid4())
        blocks = re.split(r'(?m)^\s*(?:-\s*)?事件[：:]\s*', str(screen.get('bindingHints') or ''))[1:]
        for block in blocks:
            alias = block.splitlines()[0].strip()
            if re.search(r'候选\s*originUri[：:]\s*/[^\s]+', block):
                eid = page['events'][alias]
                if eid not in page['requiredApiEvents']:
                    page['requiredApiEvents'].append(eid)
    data['activePageIds'] = list(dict.fromkeys(s['pageId'] for s in screens if s.get('pageId')))
    if len(data['activePageIds']) != len([s for s in screens if s.get('pageId')]):
        raise ValueError('Multiple logical pages share one pageId; new copies need new identities')
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding='utf-8')
    return data


def prepare_source_identities(design_root, groups):
    """HTML identity sidecars move with folders; screenshot sidecars move with images."""
    screens, sidecars = [], {}
    for name, states in groups.items():
        paths = []
        for state in states:
            if state.get('sourceHtml'):
                path = Path(state['sourceHtml']).parent / '.ui_page_identity.json'
            else:
                image = Path(state['sourceImage'])
                path = image.with_suffix('.ui_page_identity.json')
            paths.append(path)
        identities = {json.loads(p.read_text())['pageId'] for p in paths if p.exists()}
        if len(identities) > 1:
            raise ValueError(f'Conflicting page identities across states: {name}')
        screen = {'name': name, 'bindingHints': '\n'.join(str(x.get('bindingHints') or '') for x in states)}
        if identities:
            screen['pageId'] = next(iter(identities))
        screens.append(screen)
        sidecars[name] = paths
    registry = prepare_identities(design_root, screens)
    for screen in screens:
        for path in sidecars[screen['name']]:
            path.write_text(json.dumps({'schemaVersion': UI_BINDING_VERSION, 'pageId': screen['pageId']}, indent=2), encoding='utf-8')
    return registry


def coverage_issues(contract, registry):
    pages = {p['pageId']: p for p in contract.get('pages', [])}
    issues = []
    for expected in registry.get('pages', []):
        if expected['pageId'] not in registry.get('activePageIds', pages):
            continue
        actual = pages.get(expected['pageId'])
        if actual is None:
            issues.append({'pageId': expected['pageId'], 'reason': 'Generated page contract is missing'})
            continue
        event_ids = {e['eventId'] for e in actual.get('events', [])}
        for eid in expected.get('requiredApiEvents', []):
            if eid not in event_ids:
                issues.append({'pageId': expected['pageId'], 'eventId': eid, 'reason': 'Required API event contract is missing'})
    return issues


def attach_screen_identities(manifest, registry):
    for screen in manifest.get('screens', []):
        candidates = [p for p in registry.get('pages', []) if normalized_name(screen.get('name')) in
                      {normalized_name(x) for x in p.get('aliases', [])}]
        if len(candidates) == 1:
            screen['pageId'] = candidates[0]['pageId']
    return manifest


def contract_prompt(registry):
    return '''
UI BINDING CONTRACT (required for Compose):
Emit ui_binding_manifest.json in the files array together with Kotlin source.
It is generation metadata, never runtime assets or visible UI copy.
Schema: {"schemaVersion":1,"kind":"ui_binding_manifest","pages":[
 {"pageId":"registry UUID","name":"current label","aliases":[],
  "source":{"path":"project-relative Kotlin path","symbol":"actual composable",
            "modelParameter":"actual parameter","modelType":"actual ViewModel"},
  "events":[{"eventId":"exact UUID from registry events map","aliases":["current binding event ID"],
   "trigger":{"kind":"onLoad|callback|onValueChange","method":"actual model method for callback","argumentType":"String"},
   "sources":{"state.inputKey":{"kind":"member|mapEntry","member":"actual field","key":"map key if needed","type":"String"}},
   "success":{"required":true,"actions":[{"kind":"call","owner":"model|screen","method":"existing typed receiver",
     "arguments":[{"source":"response","type":"String","field":null}],"effect":"state|navigation","writes":["actualRenderedField"]}]},
   "failure":{"required":true,"actions":[{"kind":"call","owner":"model","method":"existing error receiver",
     "arguments":[{"source":"errorMessage","type":"String"}],"writes":["loading","errorMessage"]}]}}]}]}
Use persistent IDs from the supplied registry; do not derive IDs from page/class names.
Record actual project-relative paths, symbols and method signatures after generating source.
Generate typed result/error receiving methods in the UI ViewModel; they update the
actual rendered fields and end loading. Rendering owns render-complete state.
For navigation, record a screen callback already supplied by the host, with effect="navigation".
UI code must call the recorded trigger method; no fake success or automatic business navigation.
Missing/ambiguous business rules must be recorded as unresolved; never invent payload fields,
selection enum keys or thresholds. Do not place free-form Kotlin expressions in this manifest.
Explicit sources are required for state, route, form, computed, flow and paging inputs; computed values must have a real UI model property, not a guessed expression.
An operation requiring response state or navigation must declare typed receivers,
not an empty success block. Result source="response" means SDK-decoded return value.
Registry (allocate event IDs persistently; aliases may change, IDs must not):
''' + json.dumps(registry, ensure_ascii=False, indent=2)


def kotlin_functions(code):
    from .compose_utils import _compose_vm_mask, _compose_vm_close, _compose_vm_arguments
    masked = _compose_vm_mask(code)
    result = []
    for match in re.finditer(r'\bfun\s+(\w+)\s*\(', masked):
        opening = masked.index('(', match.start())
        closing = _compose_vm_close(masked, opening)
        body = closing + 1
        while body < len(masked) and masked[body].isspace():
            body += 1
        # Skip return type, but never mistake an expression-bodied function for a block.
        if body < len(masked) and masked[body] == ':':
            while body < len(masked) and masked[body] not in '{=\n':
                body += 1
        if body >= len(masked) or masked[body] != '{':
            continue
        result.append({'name': match[1], 'start': match.start(), 'open': body,
                       'end': _compose_vm_close(masked, body),
                       'parameters': _compose_vm_arguments(code, opening, closing)})
    return result


def _identifier(value):
    if not re.fullmatch(r'[A-Za-z_]\w*', str(value)):
        raise ValueError(f'Invalid Kotlin symbol in UI contract: {value}')
    return str(value)


def _source_path(project, relative):
    project = Path(project).resolve()
    path = (project / str(relative)).resolve()
    if project not in path.parents or not path.is_file() or path.suffix != '.kt':
        raise ValueError(f'Invalid UI contract source path: {relative}')
    return path


def validate_page_source(project, page):
    source = page['source']
    path = _source_path(project, source['path'])
    code = path.read_text(encoding='utf-8')
    functions = [f for f in kotlin_functions(code) if f['name'] == source['symbol']]
    if len(functions) != 1:
        raise ValueError('UI composable symbol missing or ambiguous')
    function = functions[0]
    model = _identifier(source['modelParameter'])
    model_type = _identifier(source['modelType'])
    if not any(re.match(rf'{model}\s*:\s*{model_type}\b', p) for p in function['parameters']):
        raise ValueError('UI model parameter/type differs from contract')
    package = re.search(r'(?m)^\s*package\s+([\w.]+)', code)[1]
    imported = re.search(rf'(?m)^\s*import\s+([\w.]+\.{model_type})\s*$', code)
    qualified = imported[1] if imported else package + '.' + model_type
    candidates = [p for root in ('java', 'kotlin') for p in (Path(project)/'app/src/main'/root).rglob(model_type+'.kt')
                  if re.search(rf'(?m)^\s*package\s+{re.escape(qualified.rsplit(".",1)[0])}\s*$', p.read_text())]
    if len(candidates) != 1:
        raise ValueError('UI ViewModel source missing or ambiguous')
    vm = candidates[0].read_text(encoding='utf-8')
    return path, code, function, vm


def install_contract_manifest(app_config, manifest):
    """Finalize the model-emitted sidecar after source normalization."""
    target=Path(app_config.app_output_dir)/UI_BINDING_MANIFEST
    candidates=[target,Path(app_config.project_dir)/UI_BINDING_MANIFEST]
    candidate=next((p for p in candidates if p.exists()),None)
    if app_config.platform!='compose':
        return None
    if candidate is None:
        data={'schemaVersion':UI_BINDING_VERSION,'kind':'ui_binding_manifest','status':'unresolved','pages':[],
              'issues':['UI generator did not emit explicit binding locations/receivers']}
    else:
        data=load_contract(candidate)
        issues=coverage_issues(data, getattr(app_config, 'ui_binding_registry', {}))
        data['requiredEvents'] = [{'pageId': p['pageId'], 'eventId': eid} for p in getattr(app_config, 'ui_binding_registry', {}).get('pages', []) if p['pageId'] in getattr(app_config, 'ui_binding_registry', {}).get('activePageIds', []) for eid in p.get('requiredApiEvents', [])]
        for page in data.get('pages',[]):
            try:validate_page_source(app_config.project_dir,page)
            except (ValueError,KeyError) as error:issues.append({'pageId':page['pageId'],'reason':str(error)})
        data.update(status='passed' if not issues else 'unresolved',issues=issues)
    target.write_text(json.dumps(data,ensure_ascii=False,indent=2),encoding='utf-8')
    return data
