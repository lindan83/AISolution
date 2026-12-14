"""Integration-only helpers extracted without changing retained function bodies."""


import copy


import hashlib


import json


import re


from html.parser import HTMLParser


from pathlib import Path, PurePosixPath


def builder2_without_kotlin_comments(source):
    """Keep nested string-template literals while removing actual Kotlin comments."""
    spans=[];length=len(source)
    def comment_end(start):
        if source.startswith('//',start):
            end=source.find('\n',start+2)
            end=length if end<0 else end
        else:
            depth,pos=1,start+2
            while pos<length and depth:
                if source.startswith('/*',pos):depth+=1;pos+=2
                elif source.startswith('*/',pos):depth-=1;pos+=2
                else:pos+=1
            end=pos
        spans.append((start,end));return end
    def literal_end(start):
        raw=source.startswith('"""',start);quote='"""' if raw else source[start]
        pos=start+len(quote)
        while pos<length:
            if not raw and source[pos]=='\\':pos+=2
            elif quote!="'" and source.startswith('${',pos):pos=template_end(pos+1)
            elif source.startswith(quote,pos):return pos+len(quote)
            else:pos+=1
        return length
    def template_end(start):
        depth,pos=1,start+1
        while pos<length:
            if source.startswith(('//','/*'),pos):pos=comment_end(pos)
            elif source[pos] in ('"',"'"):pos=literal_end(pos)
            elif source[pos]=='`':
                end=source.find('`',pos+1);pos=length if end<0 else end+1
            else:
                depth+=(source[pos]=='{')-(source[pos]=='}');pos+=1
                if not depth:return pos
        return length
    pos=0
    while pos<length:
        if source.startswith(('//','/*'),pos):pos=comment_end(pos)
        elif source[pos] in ('"',"'"):pos=literal_end(pos)
        else:pos+=1
    result=list(source)
    for start,end in spans:
        for index in range(start,min(end,length)):
            if result[index] not in '\r\n':result[index]=' '
    return ''.join(result)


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


UI_BINDING_VERSION = 1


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


def _source_path(project, relative, suffixes=('.kt',)):
    project = Path(project).resolve()
    path = (project / str(relative)).resolve()
    if project not in path.parents or not path.is_file() or path.suffix not in suffixes:
        raise ValueError(f'Invalid UI contract source path: {relative}')
    return path


def _member_declarations(code):
    from .compose_utils import _compose_vm_mask, _compose_vm_close
    masked = _compose_vm_mask(code)
    declaration = re.search(r"\bclass\s+\w+", masked)
    if not declaration:
        return set()
    opening = masked.find("{", declaration.end())
    if opening < 0:
        return set()
    closing = _compose_vm_close(masked, opening)
    depth, members = 0, set()
    for line in masked[opening+1:closing].splitlines():
        if depth == 0:
            match = re.match(r"\s*(?:(?:private|protected|public|internal|override|lateinit)\s+)*(?:var|val)\s+(\w+)", line)
            if match:
                members.add(match[1])
        depth += line.count("{") - line.count("}")
    return members


def _readable_model_member(code, member, expected_type=None, require_type=False):
    """Generated screen code may read public/internal getters, never private members."""
    from .compose_utils import _compose_vm_mask
    if member not in _member_declarations(code):
        raise ValueError('Model source member does not exist: '+member)
    masked=_compose_vm_mask(code)
    matches=list(re.finditer(r'(?m)^\s*((?:(?:private|protected|public|internal|override|lateinit|open|final)\s+)*)'
                             r'(?:val|var)\s+'+re.escape(member)+r'\b(?:\s*:\s*([^=\n]+))?',masked))
    if len(matches)!=1 or re.search(r'\b(?:private|protected)\b',matches[0][1]):
        raise ValueError('Model source member is not a unique readable getter: '+member)
    actual=(matches[0][2] or '').strip()
    # Inline getters follow the type declaration, while private setters do not hide reads.
    actual=re.split(r'\bget\s*\(',actual,maxsplit=1)[0].strip()
    if require_type and not actual:
        raise ValueError('Model source member requires an explicit type: '+member)
    if actual and expected_type and canonical_kotlin_signature(actual,code,expected_type)!=canonical_kotlin_signature(expected_type,code,expected_type):
        raise ValueError('Model source member type differs from contract: '+member)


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
    from .compose_utils import _compose_vm_mask

    model_package = qualified.rsplit('.', 1)[0]

    def declares_model(candidate_code):
        masked = _compose_vm_mask(candidate_code)
        if not re.search(rf'(?m)^\s*package\s+{re.escape(model_package)}[ \t]*$', masked):
            return False
        declarations = re.finditer(rf'\bclass\s+{re.escape(model_type)}\b', masked)
        return sum(masked.count('{', 0, match.start()) == masked.count('}', 0, match.start())
                   for match in declarations) == 1

    if 'modelPath' in source:
        candidate = _source_path(project, source['modelPath'])
        vm = code if candidate == path else candidate.read_text(encoding='utf-8')
        if not declares_model(vm):
            raise ValueError(f'UI ViewModel modelPath {source["modelPath"]} does not declare {qualified}')
    else:
        paths = {path}
        for root in ('java', 'kotlin'):
            paths.update(p.resolve() for p in (Path(project) / 'app/src/main' / root).rglob(model_type + '.kt'))
        candidates = []
        for candidate in sorted(paths):
            candidate_code = code if candidate == path else candidate.read_text(encoding='utf-8')
            if declares_model(candidate_code):
                candidates.append(candidate_code)
        if len(candidates) != 1:
            raise ValueError(f'UI ViewModel {qualified} missing or ambiguous; record the declaring file in source.modelPath')
        vm = candidates[0]
    return path, code, function, vm


def contract_response_expression(arg, model, vm, project, api):
    """Use an explicit, source-verified SDK -> UI converter; never cast unrelated DTOs."""
    from .compose_utils import _compose_vm_mask
    converter=arg.get('converter')
    if not isinstance(converter,dict):return None
    entity=(api or {}).get('responseEntity')
    if not entity or entity in {'String','Boolean','Int','Long','Double','ByteArray'}:
        raise ValueError('Converter requires a decoded SDK entity in the API manifest')
    entities=[p for root in ('java','kotlin') for p in (Path(project)/'app/src/main'/root).rglob(entity+'.kt')]
    if len(entities)!=1:raise ValueError('Decoded SDK entity source missing or ambiguous')
    entity_code=entities[0].read_text()
    entity_package=re.search(r'(?m)^\s*package\s+([\w.]+)',entity_code)[1]
    path=_source_path(project,converter['path'])
    code=path.read_text();symbol=_identifier(converter['symbol'])
    funcs=[f for f in builder2_kotlin_functions(code) if f['name']==symbol]
    if len(funcs)!=1:raise ValueError('Response converter missing or ambiguous')
    fn=funcs[0];params=fn['parameters']
    context=converter.get('context',[])
    if len(params)!=1+len(context):raise ValueError('Response converter signature/context mismatch')
    sdk=entity_package+'.'+entity
    api_class=str((api or {}).get('id') or '')+'Api.kt'
    implementations=list((Path(project)/'app/src/main').rglob(api_class))
    returns_list=False
    if len(implementations)==1:
        api_code=implementations[0].read_text()
        match=re.search(r'fun\s+execute\s*\([^)]*\)\s*:\s*(.*?)\s*\{',api_code,re.S)
        returns_list=bool(match and re.match(r'List\s*<',match[1]))
    sdk_type='List<'+sdk+'>' if returns_list else sdk
    expected=[sdk_type]+[c['type'] for c in context]
    for parameter,typ in zip(params,expected):
        actual=parameter.split(':',1)[1].strip()
        if '=' in actual or canonical_kotlin_signature(actual,code,typ)!=canonical_kotlin_signature(typ,code,typ):
            raise ValueError('Response converter parameter differs from declared SDK/context type')
    signature=code[fn['start']:fn['open']]
    return_type=re.search(r'\)\s*:\s*(.*?)\s*$',signature,re.S)
    if not return_type or canonical_kotlin_signature(return_type[1],code,arg['type'])!=canonical_kotlin_signature(arg['type'],code,arg['type']):
        raise ValueError('Response converter return type differs from UI receiver')
    body_source=code[fn['open']+1:fn['end']]
    body=_compose_vm_mask(body_source)
    first=params[0].split(':',1)[0].strip()
    aliases=[first]
    if returns_list:
        aliases=re.findall(r'\b'+re.escape(first)+r'\.(?:map|mapNotNull)\s*\{\s*(\w+)\s*->',body)
        if not aliases:raise ValueError('List converter must consume actual decoded response entries')
    fields={field for alias in aliases for field in re.findall(r'\b'+re.escape(alias)+r'\.(\w+)\b',body)}
    known={f.get('name') or f.get('path') for f in (api or {}).get('responseFields',[]) if '.' not in str(f.get('path',''))}
    if not fields or not fields <= known or re.search(r'\b(?:TODO|NotImplementedError|AdapterNotConfiguredException)\b',body):
        raise ValueError('Converter lacks verified SDK field consumption or remains unresolved')
    if not re.search(r'\breturn\b',body):raise ValueError('Response converter must return a typed UI value')
    if re.search(r'\breturn\s*[\"\']',builder2_without_kotlin_comments(body_source)):
        raise ValueError('Response converter returns literal UI data instead of decoded data')
    if re.search(r'\breturn\s+(?:true|false|null|emptyList\s*\(\s*\)|listOf\s*\(\s*\))\s*(?:[;}]|$)',body):
        raise ValueError('Response converter returns a constant/default instead of decoded data')
    decoded=f'(result.primaryResponse as? {sdk} ?: error("UI binding response entity mismatch: {entity}"))'
    if returns_list:
        decoded=f'(result.primaryResponse as? List<*> ?: error("UI binding response list mismatch")).map {{ it as? {sdk} ?: error("UI binding response list entry mismatch") }}'
    args=[decoded]
    for item in context:
        member=_identifier(item['member'])
        _readable_model_member(vm,member,item['type'],require_type=True)
        args.append(model+'.'+member)
    package=re.search(r'(?m)^\s*package\s+([\w.]+)',code)[1]
    return package+'.'+symbol+'('+', '.join(args)+')'


def _receiver_action(action, model, function, vm, project=None, api=None, api_package=None):
    if action.get('kind') != 'call':
        raise ValueError('Unsupported result action; use an existing typed receiver')
    method = _identifier(action['method'])
    owner = action.get('owner', 'model')
    args, types = [], []
    for arg in action.get('arguments', []):
        kind, arg_type = arg.get('source'), str(arg.get('type') or '')
        if kind == 'response':
            converted=contract_response_expression(arg,model,vm,project,api) if project else None
            if converted is not None:
                args.append(converted)
                types.append(arg_type)
                continue
            response_type = (api or {}).get('responseEntity')
            primitives = {'String', 'Boolean', 'Int', 'Long', 'Double', 'ByteArray'}
            field = arg.get('field')
            if field is None and arg.get('acknowledgement') is True:
                if not response_type or not project:
                    raise ValueError('Success acknowledgement requires an SDK response contract')
                candidates=list((Path(project)/'app/src/main').rglob(response_type+'.kt'))
                if len(candidates)!=1:raise ValueError('Acknowledgement SDK entity source missing or ambiguous')
                entity_package=re.search(r'(?m)^\s*package\s+([\w.]+)',candidates[0].read_text())[1]
                value='Unit'
                if arg_type!='Unit':
                    rule=arg.get('successValue',{})
                    member=_identifier(rule.get('member'))
                    if rule.get('kind')!='member' or member not in _member_declarations(vm):
                        raise ValueError('Acknowledgement display rule requires an explicit model/config source')
                    _readable_model_member(vm,member,arg_type,require_type=True)
                    value=model+'.'+member
                args.append(f'(result.primaryResponse as? {entity_package}.{response_type} ?: error("UI binding acknowledgement response mismatch")).let {{ {value} }}')
                types.append(arg_type)
                continue
            if field is None:
                if arg_type not in primitives or (response_type and response_type != arg_type):
                    if arg_type != response_type or not project:
                        raise ValueError('SDK-decoded result type differs from contract/API manifest')
                    candidates=list((Path(project)/'app/src/main').rglob(response_type+'.kt'))
                    if len(candidates)!=1:raise ValueError('SDK response entity source missing or ambiguous')
                    api_sources=list((Path(project)/'app/src/main').rglob(str((api or {}).get('id') or '')+'Api.kt'))
                    if len(api_sources)==1 and re.search(r'fun\s+execute\s*\([^)]*\)\s*:\s*List\s*<',api_sources[0].read_text(),re.S):
                        raise ValueError('SDK returns a list; use an explicit list converter')
                    package=re.search(r'(?m)^\s*package\s+([\w.]+)',candidates[0].read_text())[1]
                    args.append(f'(result.primaryResponse as? {package}.{arg_type} ?: error("UI binding result type mismatch: {arg_type}"))')
                else:
                    args.append(f'(result.primaryResponse as? {arg_type} ?: error("UI binding result type mismatch: {arg_type}"))')
            else:
                field = _identifier(field)
                sdk_scalars = {'Integer': 'Int', 'int': 'Int', 'boolean': 'Boolean',
                               'long': 'Long', 'double': 'Double', 'float': 'Float'}
                fields = [f for f in (api or {}).get('responseFields', []) if f.get('path') == field
                          and sdk_scalars.get(f.get('type'), f.get('type')) == arg_type]
                if len(fields) != 1 or not response_type or not project:
                    raise ValueError('Response field/type lacks API manifest evidence')
                candidates = [p for root in ('java','kotlin') for p in (Path(project)/'app/src/main'/root).rglob(response_type+'.kt')]
                if len(candidates) != 1:
                    raise ValueError('Decoded response entity source is missing/ambiguous')
                entity_code = candidates[0].read_text()
                package = re.search(r'(?m)^\s*package\s+([\w.]+)', entity_code)[1]
                if not re.search(rf'\b(?:val|var)\s+{field}\s*:\s*{re.escape(arg_type)}\??\b', entity_code):
                    raise ValueError('Response field is absent from decoded entity source')
                expression = f'(result.primaryResponse as? {package}.{response_type} ?: error("UI binding response entity mismatch")).{field}'
                if not arg.get('nullable', False):
                    expression = f'({expression} ?: error("UI binding required response field missing: {field}"))'
                args.append(expression)
        elif kind == 'errorMessage' and arg_type == 'String':
            args.append('error.bindingMessage()')
        else:
            raise ValueError('Unsupported result argument source/type')
        types.append(arg_type)
    if owner == 'model':
        targets = [f for f in kotlin_functions(vm) if f['name'] == method]
        if len(targets) != 1 or len(targets[0]['parameters']) != len(types):
            raise ValueError('Typed result receiver missing or ambiguous')
        for param, expected in zip(targets[0]['parameters'], types):
            actual = param.split(':',1)[1].split('=',1)[0].strip()
            if actual not in {expected, expected+'?'}:
                raise ValueError('Result receiver parameter type differs from contract')
        body = vm[targets[0]['open']+1:targets[0]['end']].strip()
        from .compose_utils import _compose_vm_mask
        if not _compose_vm_mask(body).strip() or re.search(r'\b(?:TODO|NotImplementedError)\b', body):
            raise ValueError('Result receiver is empty or unresolved')
        writes = action.get('writes', [])
        if action.get('effect', 'state') == 'state' and not writes:
            raise ValueError('State receiver must declare which UI state it writes')
        reachable=builder2_reachable_model_methods(vm,method)
        for field in writes:
            field = _identifier(field)
            if field not in _member_declarations(vm) or not re.search(rf'\b(?:this\.)?{field}\s*=', reachable):
                raise ValueError('Declared result state write is missing')
        return f'{model}.{method}({", ".join(args)})'
    if owner == 'screen':
        # Host-owned navigation is a verified callback parameter, not a guessed route.
        expected = '(' + ', '.join(types) + ') -> Unit'
        matches = [p for p in function['parameters'] if re.match(rf'{method}\s*:', p)]
        if len(matches) != 1 or re.sub(r'\s+', '', matches[0].split(':',1)[1].split('=',1)[0]) != re.sub(r'\s+', '', expected):
            raise ValueError('Host callback differs from result contract')
        if '=' in matches[0]:
            raise ValueError('Navigation callback must be explicitly supplied by the host')
        return f'{method}({", ".join(args)})'
    raise ValueError('Unsupported receiver owner')


def plan_event(project, page, event, binding, slot_method, api_manifest=None):
    path, code, function, vm = validate_page_source(project, page)
    model = page['source']['modelParameter']
    trigger = event.get('trigger', {})
    if trigger.get('kind') not in {'onLoad', 'callback', 'onValueChange'}:
        raise ValueError('Missing supported UI event trigger')
    state, route = [], []
    providers = {'state': state, 'route': route, 'form': [], 'computed': [], 'flow': [], 'paging': []}
    from .app_binding_code_generator import screen_binding_source_keys
    keys = screen_binding_source_keys([binding], binding['screen'])
    from .app_binding_code_generator import binding_step_items, preferred_source_expr, source_prefix, source_key
    for _, step in binding_step_items(binding):
        for mapping in step.get('requestMapping', []) or []:
            value = preferred_source_expr(str(mapping.get('source') or ''))
            prefix, key = source_prefix(value), source_key(value)
            if prefix in providers and key:
                keys.setdefault(prefix, [])
                if key not in keys[prefix]: keys[prefix].append(key)
    for prefix in providers:
        for key in keys.get(prefix, []):
            if prefix=='computed' and key in {'anonymousToken','currentTimestampSeconds'}:
                # These sources are derived by kotlin_value_expr_for_step from the actual
                # SDK seed, application package and request timestamp, not UI model data.
                continue
            spec = event.get('sources', {}).get(prefix+'.'+key)
            if not spec:
                raise ValueError(f'Missing explicit parameter source: {prefix}.{key}')
            member = _identifier(spec['member'])
            if member not in _member_declarations(vm):
                raise ValueError(f'Parameter source does not exist: {member}')
            _readable_model_member(vm,member,spec.get('type') if spec.get('kind')=='member' else None)
            expression = f'{model}.{member}'
            if spec.get('kind') == 'mapEntry':
                expression += '['+json.dumps(spec['key'])+']'
            elif spec.get('kind') != 'member':
                raise ValueError('Unsupported parameter source kind')
            providers[prefix].append((key, expression))
    from .app_binding_code_generator import selected_origin_uri
    api = next((item for item in (api_manifest or {}).get('apis', []) if item.get('originUri') == selected_origin_uri(binding)), None)
    if api_manifest is not None and api is None:
        raise ValueError('Selected API is absent from manifest')
    success, failure = event.get('success', {}), event.get('failure', {})
    if success.get('required', True) and not success.get('actions'):
        raise ValueError('Required result handling is missing')
    if failure.get('required', True) and not failure.get('actions'):
        raise ValueError('Required failure handling is missing')
    results = [_receiver_action(a, model, function, vm, project, api) for a in success.get('actions', [])]
    response_writes = [field for action in success.get('actions', []) if action.get('owner', 'model') == 'model'
                       and any(a.get('source') == 'response' for a in action.get('arguments', []))
                       for field in action.get('writes', [])]
    model_aliases = [model] + re.findall(rf'\bval\s+(\w+)\s*=\s*{re.escape(model)}\b', code[function['open']:function['end']])
    if response_writes:
        ui_body=builder2_composable_context(code,function,model)
        actions=[a for a in success.get('actions',[]) if a.get('owner','model')=='model' and
                 any(arg.get('source')=='response' for arg in a.get('arguments',[]))]
        if any(not builder2_result_state_read(vm,ui_body,model,action.get('writes',[]),action['method']) for action in actions):
            raise ValueError('Result state is not referenced by the UI composable')
    errors = [_receiver_action(a, model, function, vm, project, api) for a in failure.get('actions', [])]
    operation=None
    if trigger.get('operationMember'):
        from .compose_utils import _compose_vm_mask
        member=_identifier(trigger['operationMember'])
        actions=success.get('actions',[])
        if (len(actions)!=1 or actions[0].get('owner','model')!='model'
                or len(actions[0].get('arguments',[]))!=1
                or actions[0]['arguments'][0].get('source')!='response'):
            raise ValueError('Operation adapter requires one typed model result receiver')
        typ=actions[0]['arguments'][0]['type']
        declaration=re.search(r'(?m)^\s*(?:(?:public|internal)\s+)?var\s+'+re.escape(member)
                              +r'\s*:\s*\(suspend\s*\(\s*\)\s*->\s*(.*?)\)\?\s*=\s*null\b',vm)
        if not declaration or canonical_kotlin_signature(declaration[1],vm,typ)!=canonical_kotlin_signature(typ,vm,typ):
            raise ValueError('Operation adapter must be a public nullable typed suspend function')
        reachable=builder2_reachable_model_methods(vm,_identifier(trigger['method']))
        masked=_compose_vm_mask(reachable)
        if not re.search(r'\(\s*'+re.escape(member)+r'\s*\?:\s*throw\s+AdapterNotConfiguredException\s*\(\s*\)\s*\)\s*\.invoke\s*\(\s*\)',masked):
            raise ValueError('Original event does not await its explicit operation adapter')
        for name in [actions[0]['method']]+[a['method'] for a in failure.get('actions',[])]:
            if not re.search(r'\b'+re.escape(name)+r'\b',masked):
                raise ValueError('Original operation drops a required result/error receiver')
        if re.search(r'\boperation\s*=\s*\{\s*throw\s+AdapterNotConfiguredException',masked):
            raise ValueError('Operation adapter still leaves an unconditional placeholder request')
        prefix=f'{model}.{actions[0]["method"]}('
        expression=results[0][len(prefix):-1]
        operation={'member':member,'expression':expression}
    if trigger['kind'] != 'onLoad':
        method = _identifier(trigger['method'])
        refs = list(re.finditer(rf'\b{re.escape(model)}\s*::\s*{method}\b', code[function['open']:function['end']]))
        owned = f'// UI_BINDING_TRIGGER {event["eventId"]}'
        if len(refs) != 1 and owned not in code[function['open']:function['end']]:
            raise ValueError('Event method reference missing/ambiguous; regenerate the UI contract')
        methods = [f for f in kotlin_functions(vm) if f['name']==method]
        count = 0 if trigger['kind']=='callback' else 1
        if len(methods)!=1 or len(methods[0]['parameters'])!=count:
            raise ValueError('Event method signature differs from contract')
        reachable=builder2_reachable_model_methods(vm,method)
        if operation is None and re.search(r'\bthrow\s+AdapterNotConfiguredException\s*\(',reachable):
            raise ValueError('Bound trigger still invokes an unconfigured business adapter; separate local input preparation from SDK dispatch')
        if operation is None and re.search(r'\bprototype(?:Validate|RequestPermission|Business)\w*\s*\(', reachable):
            raise ValueError('Replace the prototype dispatch with an awaited operation before wiring this event; preserve local guards and defer navigation to the real result')
        if count and (trigger.get('argumentType') != 'String' or methods[0]['parameters'][0].split(':', 1)[1].strip() != 'String'):
            raise ValueError('Input trigger requires explicit String argument type')
    return {'page':page,'event':event,'binding':binding,'path':path,'state':state,'route':route,
            'results':results,'errors':errors,'slotMethod':slot_method,'providers':providers,'operation':operation}


def resolve_contract_binding(contract, binding):
    candidates = [p for p in contract.get('pages', []) if (p['pageId'] == binding.get('pageId') if binding.get('pageId') else
                  normalized_name(binding.get('screen')) in {normalized_name(x) for x in [p.get('name'),*p.get('aliases',[])]})]
    if len(candidates)!=1:
        raise ValueError('Stable page identity missing or ambiguous')
    page=candidates[0]
    events=[e for e in page.get('events',[]) if (e['eventId']==binding.get('eventId') if binding.get('eventId') else any(binding.get('id') == alias or str(binding.get('id') or '').endswith('.'+alias) for alias in e.get('aliases',[])))]
    if len(events)!=1:
        raise ValueError('Stable event identity missing or ambiguous')
    return page,events[0]


def recover_html_binding_hints(app_root, manifest):
    """Recover explicit common/state hints from reviewed HTML metadata, without name guesses."""
    root=Path(app_root)
    if not (root/'html.json').is_file():return manifest
    eligible=[s for s in manifest.get('screens',[]) if s.get('inputType')=='html' and s.get('designItemId')]
    if not eligible:return manifest
    from . import html_binding_hints as b
    data=load_manifest(root);aliases=b._design_aliases(data,root)
    definitions={item['id']:item for item in data['items']}
    result=copy.deepcopy(manifest)
    for screen in result.get('screens',[]):
        definition=definitions.get(screen.get('designItemId'))
        if not definition or screen.get('inputType')!='html':continue
        states=[b._read_manifest_design(root,definition,state,aliases,390,844) for state in definition['states']]
        inherited=b.deduplicate_binding_hints([state['bindingHints'] for state in states if state.get('bindingHints')])
        if inherited:
            # Reviewed source descriptions supersede an older cached screen aggregate.
            screen['bindingHints']=b.merge_page_binding_hints(screen.get('bindingHints') or '',inherited)
    return result


def enrich_bindings_with_contract(result, contract):
    result=copy.deepcopy(result)
    for binding in result.get('bindings',[]):
        try:
            page,event=resolve_contract_binding(contract,binding)
            binding.update(pageId=page['pageId'],eventId=event['eventId'],uiContractVersion=UI_BINDING_VERSION)
            if event.get('interactionId'):
                binding['interactionId'] = event['interactionId']
        except ValueError as error:
            binding['uiContractIssue']=str(error)
    return result


def apply_contract_bindings(project, package, contract, bindings, api_manifest=None):
    """Validate before editing; isolate unrelated page failures in the report."""
    from .app_binding_code_generator import kotlin_slot_method_name, add_kotlin_import, find_matching_delimiter, escape_kotlin_string
    reports, groups = [], {}
    for binding in bindings:
        report={'bindingId':binding.get('id'),'screen':binding.get('screen'),'slotMethod':kotlin_slot_method_name(binding),
                'status':'unresolved','mode':'contract','checks':{}}
        reports.append(report)
        try:
            page,event=resolve_contract_binding(contract,binding)
            report.update(pageId=page['pageId'],eventId=event['eventId'])
            item=plan_event(project,page,event,binding,report['slotMethod'],api_manifest)
            item['report']=report
            groups.setdefault(page['pageId'],[]).append(item)
        except (ValueError,KeyError,TypeError) as error:
            report['reason']=str(error)
    for page_id,items in groups.items():
        path=items[0]['path'];original=path.read_text(encoding='utf-8');code=original
        try:
            page=items[0]['page'];source=page['source'];model=source['modelParameter']
            tag=hashlib.sha256(page_id.encode()).hexdigest()[:16]
            variable='uiBindings_'+tag
            start_marker=f'// UI_BINDING_GENERATED_BEGIN {page_id}'
            end_marker=f'// UI_BINDING_GENERATED_END {page_id}'
            if start_marker in code:
                start=code.index(start_marker);end=code.index(end_marker,start)+len(end_marker)
                code=code[:start]+code[end:]
            functions=[f for f in kotlin_functions(code) if f['name']==source['symbol']]
            function=functions[0]
            values={kind: {} for kind in items[0]['providers']}
            for item in items:
                for kind, mappings in item['providers'].items():
                    for key, expr in mappings:
                        if key in values[kind] and values[kind][key] != expr:
                            raise ValueError('Conflicting parameter source contracts')
                        values[kind][key] = expr
            literal=lambda value:'"'+escape_kotlin_string(str(value))+'"'
            args=[]
            for kind,mappings in values.items():
                if mappings:args.append(kind+' = { mapOf('+', '.join(literal(k)+' to '+v for k,v in mappings.items())+') }')
            result_cases=[];error_cases=[]
            for item in items:
                if item.get('operation'):continue
                bid=literal(item['binding']['id'])
                result_cases.append(bid+' -> { '+ '; '.join(item['results'])+' }')
                error_cases.append(bid+' -> { '+ '; '.join(item['errors'])+' }')
            if result_cases:args.append('onResult = { bindingId, result -> when (bindingId) { '+ '; '.join(result_cases)+' } }')
            if error_cases:args.append('onError = { bindingId, error -> when (bindingId) { '+ '; '.join(error_cases)+' } }')
            declaration='\n    '+start_marker+'\n    val '+variable+' = rememberAppApiBindingSlots(\n        '+',\n        '.join(args)+'\n    )\n    '+end_marker+'\n'
            operation_declarations=[]
            for item in items:
                op=item.get('operation')
                if not op:continue
                owned='// UI_BINDING_OPERATION '+item['event']['eventId']
                local='operation_'+hashlib.sha256(item['event']['eventId'].encode()).hexdigest()[:12]
                expression=op['expression']
                operation_declarations.append(f'    DisposableEffect({model}, {variable}) {{\n'
                    f'        {owned}\n        val {local} = suspend {{\n'
                    f'            val result = {variable}.awaitBinding({literal(item["binding"]["id"])})\n'
                    f'            {expression}\n        }}\n'
                    f'        {model}.{op["member"]} = {local}\n'
                    f'        onDispose {{ if ({model}.{op["member"]} === {local}) {model}.{op["member"]} = null }}\n    }}\n')
            declaration=declaration.replace('    '+end_marker,'\n'.join(operation_declarations)+'    '+end_marker)
            body=code[function['open']+1:function['end']]
            triggers={}
            for item in items:
                event=item['event'];trigger=event['trigger'];slot=item['slotMethod']
                if item.get('operation'):
                    method=_identifier(trigger['method'])
                    if not re.search(r'\b'+re.escape(model)+r'\s*(?:::|\.)\s*'+re.escape(method)+r'\b',body):
                        raise ValueError('Operation event callback is absent from UI; regenerate its recorded source')
                    if '// UI_BINDING_TRIGGER '+event['eventId'] in body:
                        raise ValueError('Old asynchronous trigger must be restored before installing an operation adapter')
                    continue
                call=f'{variable}.{slot}()'
                owned=f'// UI_BINDING_TRIGGER {event["eventId"]}'
                if owned in body:
                    marker_at = body.index(owned) + len(owned)
                    existing = re.match(r"\s*(?:" + re.escape(model) + r"\.\w+\(value\);\s*)?" + re.escape(variable) + r"\.\w+\(\)", body[marker_at:])
                    if not existing:
                        raise ValueError('Owned event dispatcher changed unexpectedly')
                    dispatch = model + "." + trigger["method"] + "(value); " + call if trigger["kind"] == "onValueChange" else call
                    body = body[:marker_at] + "\n        " + dispatch + body[marker_at+existing.end():]
                    continue
                if trigger['kind']=='onLoad':
                    method=trigger.get('method')
                    pattern=rf'\b{re.escape(model)}\s*::\s*{re.escape(method)}\b' if method else None
                    if pattern and len(re.findall(pattern,body))==1:
                        body=re.sub(pattern,lambda _: '{ '+owned+'\n        '+call+' }',body)
                        continue
                    old=f'apiBindings.{slot}()'
                    if body.count(old)>1:
                        raise ValueError('Multiple existing load dispatch points')
                    if old in body:
                        body=body.replace(old,owned+'\n        '+call)
                    else:
                        body='\n    LaunchedEffect('+literal(event['eventId'])+') { '+owned+'\n        '+call+' }\n'+body
                else:
                    method=_identifier(trigger['method']);key=model+'::'+method
                    if key in triggers:
                        raise ValueError('Multiple operations share a trigger without an explicit scene dispatcher')
                    triggers[key]=event['eventId']
                    replacement='{ '+model+'.'+method+'(); '+owned+'\n        '+call+' }' if trigger['kind']=='callback' else '{ value -> '+owned+'\n        '+model+'.'+method+'(value); '+call+' }'
                    pattern=rf'\b{re.escape(model)}\s*::\s*{method}\b'
                    if len(re.findall(pattern,body))!=1:
                        raise ValueError('Event trigger location changed')
                    body=re.sub(pattern,lambda _:replacement,body)
            code=code[:function['open']+1]+declaration+body+code[function['end']:]
            for name in ['rememberAppApiBindingSlots','bindingMessage']:
                code=add_kotlin_import(code,f'import {package}.integration.api.{name}')
            code=add_kotlin_import(code,'import androidx.compose.runtime.LaunchedEffect')
            if operation_declarations:code=add_kotlin_import(code,'import androidx.compose.runtime.DisposableEffect')
            code=re.sub(r'\n(?:[ \t]*\n){2,}','\n\n',code)
            path.write_text(code,encoding='utf-8')
            for item in items:
                item['report'].update(status='wired',file=str(path),reason=None,
                    checks={'identity':True,'event':True,'requestSources':True,'typedResult':True,'failureHandler':True},
                    resultHandling='contract_verified',navigation='host_callback' if any(a.get('effect')=='navigation' for a in item['event'].get('success',{}).get('actions',[])) else 'not_required')
        except (ValueError,KeyError,TypeError) as error:
            for item in items:item['report']['reason']=str(error)
    return reports


UI_CONTRACT_REPAIR_INSTRUCTIONS = """Repair business UI wiring in the isolated project, not just compilation.
Read .ui-binding-repair/focus.json first; it contains only selected APIs/events and product rules.
Update contract.json; use bindings.json, api_manifest.json and requirements.json for specific
references as needed. Do not dump full manifests into model context. Inspect exact receiver
methods and decoded SDK fields selectively from source.
Do not edit the bindings or SDK. Preserve all page/event IDs, aliases, required flags, triggers,
and existing UI behavior. If a UI success signature incorrectly expects data that the SDK
does not return, record a contractCorrections entry {eventId,reason,apiOriginUri} and correct
only that event success receiver/arguments/writes to the actual SDK or acknowledgement semantics.
No empty action lists, fake success, lost error handling, dropped existing inputs or navigation.
Add actual parameter source metadata
only when backed by existing UI input, host/session context or supplied product/config rules.
Never invent a consent choice, default userAutoApply=true, paymentId/orderId
identity equivalence, credentials, successful authentication or business outcomes.
Deactivation SMS resend cooldown is a confirmed UI rule: 60 seconds, started only after SDK
send success. When an SDK acknowledgement has no matching scalar field, declare acknowledgement=true
and successValue={kind:"member",member:actual typed model/config property} on the response argument,
instead of inventing an SDK countdown field. Pagination pageSize defaults to 20 unless explicitly configured; pageNo starts at 1 and resets
when filters change. Both rules are confirmed by the user.
For each incompatible response argument, add a top-level block-bodied Kotlin converter and
attach converter={path:project-relative Kotlin path,symbol:simple function name,
context:[{member:actual model property,type:its exact Kotlin type}]} to that response argument.
The first converter parameter must match the actual SDK Api.execute return type, including
List<Entity> for list responses. For lists use responses.map { response -> ... } and inspect
actual entity fields; the API manifest responseEntity names the item, not the collection. The return type must be the
existing UI argument type. Read actual decoded DTO fields, preserve nullable/unknown data,
and use only supplied API/PRD evidence for field and status mappings. Do not cast unrelated types.
Keep error receivers and stale-result protection. Never return fake success, empty default lists
or hardcoded user/session values to satisfy an audit. If semantics are unconfirmed, retain a
specific unresolved reason. Keep SDK and build files byte-for-byte unchanged.
Edit only existing UI/model/host Kotlin source and new integration/api converter source,
and the contract's source additions/converter metadata. Do not delete files or UI behaviors.
Do not touch generated UI_BINDING regions: Python regenerates and audits them independently.
For bound callbacks/input events Python runs the original model method before SDK dispatch.
Prefer trigger.operationMember for models that own operations: add a public nullable typed
suspend () -> ActualUiResult hook and await (hook ?: throw AdapterNotConfiguredException()).invoke()
from the original runOperation/launch block. Retain its result/error receiver calls. Python
installs the real awaited SDK adapter without a second request, preserving model guards,
cancellation, stale-result suppression and success navigation.
Separate local input/busy preparation from old unconfigured business operations so the method
does not start a duplicate request, throw AdapterNotConfiguredException, or navigate before success.
When a prototype wiring point is present, retain the exact interaction identity, preserve local
validation and real permission requirements, and replace the prototype-only continuation with
the defined SDK success/error handling. Leave missing product rules explicitly unresolved.
Use imports/types from actual sources and independently compile your changes before finishing.
"""


def normalize_sdk_coroutine_opt_in(source):
    """Declare the opt-in required by existing cancellation-safe SDK continuation calls."""
    if ('class OkHttpTransport' not in source or 'suspendCancellableCoroutine' not in source
            or not re.search(r'\bcontinuation\.(?:tryResume|tryResumeWithException|completeResume)\(',source)):
        return source
    annotation='@OptIn(kotlinx.coroutines.InternalCoroutinesApi::class)'
    if annotation in source:return source
    return re.sub(r'(?m)^(\s*)override suspend fun execute\(request: HttpRequest\): HttpResponse',
        lambda m:m[1]+annotation+'\n'+m[0],source,count=1)


def repair_contract_wiring(project, package, contract, bindings, api_manifest, screens_manifest,
                           backend='openhands', timeout_seconds=300, max_iterations=20,
                           python=None, repair_agent=None, build_validator=None):
    """Isolate semantic adapter repair; source audit + compilation gate every accepted patch."""
    import shutil
    import tempfile
    from .build_repair_utils import run_openhands_build_repair_agent, verify_and_fix_build
    initial=apply_contract_bindings(project,package,contract,bindings,api_manifest)
    report={'status':'skipped','before':build_contract_report(initial),'attempts':[]}
    if report['before']['status']=='passed':
        report.update(status='passed',after=report['before']);return contract,initial,report
    if backend!='openhands' and repair_agent is None:
        report.update(reason='business_adapter_repair_disabled');return contract,initial,report
    project=Path(project)
    with tempfile.TemporaryDirectory(prefix='ui-contract-repair-') as temporary:
        work=Path(temporary);candidate=work/'project'
        shutil.copytree(project,candidate,ignore=shutil.ignore_patterns('build','.gradle','.kotlin','.git','.cxx'))
        source_dir=candidate/'app/src/main'
        before={p.relative_to(candidate).as_posix():p.read_bytes() for p in candidate.rglob('*') if p.is_file()}
        evidence=candidate/'.ui-binding-repair';evidence.mkdir()
        for name,data in [('contract.json',contract),('bindings.json',bindings),('api_manifest.json',api_manifest),
                          ('requirements.json',screens_manifest)]:
            (evidence/name).write_text(json.dumps(data,ensure_ascii=False,indent=2),encoding='utf-8')
        from .app_binding_code_generator import selected_origin_uri
        selected_pages={b.get('pageId') for b in bindings}
        selected_events={b.get('eventId') for b in bindings}
        origins={selected_origin_uri(b) for b in bindings}
        focused_contract={'pages':[dict(page,events=[e for e in page.get('events',[]) if e.get('eventId') in selected_events])
                                   for page in contract.get('pages',[]) if page.get('pageId') in selected_pages]}
        focused={'contract':focused_contract,'apis':[a for a in api_manifest.get('apis',[]) if a.get('originUri') in origins],
                 'localConfig':screens_manifest.get('localConfig',{}),'requirements':[
                     {key:screen.get(key) for key in ('name','pageId','bindingHints','prdContext','navigationActions')}
                     for screen in screens_manifest.get('screens',[]) if screen.get('pageId') in selected_pages]}
        (evidence/'focus.json').write_text(json.dumps(focused,ensure_ascii=False,indent=2))
        skill=work/'skill';skill.mkdir();(skill/'SKILL.md').write_text(UI_CONTRACT_REPAIR_INSTRUCTIONS)
        allowed=[name for name in before if name.endswith('.kt') and name.startswith(('app/src/main/java/','app/src/main/kotlin/'))
                 and '/api/generated/' not in name and '/api/' not in name.replace('/integration/api/','/integration/')]
        cache_root=project.parent.parent/'.ui_binding_adapter_cache'
        cache_key=str(screens_manifest.get('appid') or project.resolve())
        cache_path=cache_root/(hashlib.sha256(cache_key.encode()).hexdigest()[:24]+'.json')
        fingerprint=hashlib.sha256(json.dumps({'files':{k:hashlib.sha256(v).hexdigest() for k,v in before.items()},
            'contract':contract,'bindings':bindings,'api':api_manifest,'screens':screens_manifest},sort_keys=True,ensure_ascii=False).encode()).hexdigest()
        def editable(name):
            return ('..' not in Path(name).parts and not Path(name).is_absolute() and
                    (name in allowed or (name.startswith(('app/src/main/java/','app/src/main/kotlin/'))
                     and name.endswith('.kt') and '/integration/api/' in name)))
        if cache_path.is_file():
            try:
                cached=json.loads(cache_path.read_text())
                if cached.get('fingerprint')==fingerprint and all(editable(name) for name in cached.get('files',{})):
                    for name,value in cached.get('files',{}).items():
                        target=candidate/name;target.parent.mkdir(parents=True,exist_ok=True);target.write_text(value)
                    (evidence/'contract.json').write_text(json.dumps(cached['contract'],ensure_ascii=False,indent=2))
                    report['cacheRestored']=True
            except (ValueError,KeyError,TypeError,OSError):
                report['cacheRestored']=False
        pending_contract=json.loads((evidence/'contract.json').read_text())
        pending=build_contract_report(apply_contract_bindings(candidate,package,pending_contract,bindings,api_manifest))
        focused['contract']={'pages':[dict(page,events=[e for e in page.get('events',[]) if e.get('eventId') in selected_events])
            for page in pending_contract.get('pages',[]) if page.get('pageId') in selected_pages]}
        (evidence/'focus.json').write_text(json.dumps(focused,ensure_ascii=False,indent=2))
        worker_before={p.relative_to(candidate).as_posix():p.read_bytes() for p in source_dir.rglob('*.kt')}
        contract_before=(evidence/'contract.json').read_bytes()
        context={'projectDir':str(candidate),'platform':'compose','language':'kotlin',
                 'instructions':UI_CONTRACT_REPAIR_INSTRUCTIONS,'errors':pending['unresolved'],
                 'allowedPaths':allowed+['.ui-binding-repair/contract.json'],
                 'existingFiles':sorted(before),'buildCommand':':app:compileDebugKotlin'}
        try:
            agent=({'status':'passed','reusedCandidate':True} if pending['status']=='passed' else
                   repair_agent(candidate,context) if repair_agent else
                   run_openhands_build_repair_agent(candidate,context,skill,max_iterations=max_iterations,
                                                    python=python,timeout_seconds=timeout_seconds))
            report['attempts'].append({'agentStatus':agent.get('status'),'timedOut':agent.get('timedOut',False)})
            if agent.get('status')!='passed':raise ValueError('Business adapter agent failed: '+str(agent.get('status')))
            repaired=json.loads((evidence/'contract.json').read_text())
            # Only source additions and explicit converter metadata are mutable.
            correction_items=repaired.get("contractCorrections",[])
            corrections={item.get("eventId"):item for item in correction_items}
            if len(corrections)!=len(correction_items):
                raise ValueError("Duplicate UI contract correction evidence")
            for item in corrections.values():
                event_origins={selected_origin_uri(b) for b in bindings if b.get('eventId')==item.get('eventId')}
                if not str(item.get("reason") or '').strip() or not event_origins or item.get("apiOriginUri") not in event_origins:
                    raise ValueError("UI contract correction lacks API/reason evidence")
            def immutable(data):
                data=copy.deepcopy(data)
                data.pop("contractCorrections",None)
                for page in data.get('pages',[]):
                    for event in page.get('events',[]):
                        event.pop('sources',None);event.pop('unresolved',None)
                        event.get('trigger',{}).pop('operationMember',None)
                        if event.get('eventId') in corrections:
                            event.get('success',{}).pop('actions',None)
                        for outcome in ('success','failure'):
                            for action in event.get(outcome,{}).get('actions',[]):
                                for argument in action.get('arguments',[]):argument.pop('converter',None)
                return data
            if immutable(repaired)!=immutable(contract):raise ValueError('Adapter repair changed immutable UI requirements')
            after={p.relative_to(candidate).as_posix():p.read_bytes() for p in candidate.rglob('*')
                   if p.is_file() and not {'build','.gradle','.kotlin','.ui-binding-repair'}.intersection(p.relative_to(candidate).parts)}
            if set(before)-set(after):raise ValueError('Adapter repair deleted project inputs')
            changed=[name for name,value in after.items() if before.get(name)!=value]
            for name in changed:
                if not editable(name):
                    raise ValueError('Adapter repair outside editable UI/converter scope: '+name)
            source_changes=[name for name,value in after.items() if name.endswith('.kt') and worker_before.get(name)!=value]
            no_progress=(not source_changes and (evidence/'contract.json').read_bytes()==contract_before
                         and not agent.get('reusedCandidate'))
            report['attempts'][-1].update(changedFiles=source_changes,noProgress=no_progress)
            wired=apply_contract_bindings(candidate,package,repaired,bindings,api_manifest)
            audited=audit_contract_bindings(candidate,repaired,bindings,api_manifest)
            current=build_contract_report(audited);report['after']=current
            # Candidate cache is never a publication: identities/scope have been checked;
            # every restoration still needs a complete fresh audit and independent build.
            cache_files={p.relative_to(candidate).as_posix():p.read_text() for p in source_dir.rglob('*.kt')
                if before.get(p.relative_to(candidate).as_posix())!=p.read_bytes() and editable(p.relative_to(candidate).as_posix())}
            cache_root.mkdir(parents=True,exist_ok=True)
            cache_path.write_text(json.dumps({'schemaVersion':1,'status':'candidate','fingerprint':fingerprint,
                'contract':repaired,'files':cache_files,'audit':current},ensure_ascii=False,indent=2))
            report['candidateCache']=str(cache_path)
            before_wired = {item.get('bindingId') for item in report['before']['items'] if item.get('status') == 'wired'}
            after_wired = {item.get('bindingId') for item in current['items'] if item.get('status') == 'wired'}
            if not before_wired <= after_wired or (current['status'] != 'passed' and not after_wired - before_wired):
                raise ValueError('Business adapter repair regressed verified wiring or made no verified progress')
            validation=(build_validator(candidate) if build_validator else
                        verify_and_fix_build(candidate,'compose',package,language='kotlin',
                                             verify_build=True,auto_fix_build=False,build_timeout_seconds=timeout_seconds))
            report['buildVerification']=validation
            if validation.get('status')!='passed':raise ValueError('Candidate business adapters do not compile')
            # Copy only audited source changes; build/cache outputs remain candidate-only.
            final={p.relative_to(candidate).as_posix():p.read_bytes() for p in source_dir.rglob('*.kt')}
            for name,value in final.items():
                if before.get(name)==value:continue
                target=project/name;target.parent.mkdir(parents=True,exist_ok=True);target.write_bytes(value)
            report.update(status=current['status'],changedFiles=[name for name,value in final.items() if before.get(name)!=value])
            return repaired,audit_contract_bindings(project,repaired,bindings,api_manifest),report
        except (ValueError,KeyError,TypeError,OSError) as error:
            report.update(status='unresolved',reason=str(error))
            return contract,initial,report


def audit_contract_bindings(project, contract, bindings, api_manifest=None):
    from .app_binding_code_generator import kotlin_slot_method_name
    reports = []
    covered = set()
    for binding in bindings:
        report = {'bindingId': binding.get('id'), 'screen': binding.get('screen'),
                  'mode': 'contract', 'slotMethod': kotlin_slot_method_name(binding), 'status': 'unresolved', 'checks': {}}
        reports.append(report)
        try:
            page, event = resolve_contract_binding(contract, binding)
            report.update(pageId=page['pageId'], eventId=event['eventId'])
            covered.add((page['pageId'], event['eventId']))
            item = plan_event(project, page, event, binding, kotlin_slot_method_name(binding), api_manifest)
            code = item['path'].read_text()
            start = code.index('// UI_BINDING_GENERATED_BEGIN '+page['pageId'])
            end = code.index('// UI_BINDING_GENERATED_END '+page['pageId'], start)
            declaration = code[start:end]
            if item.get('operation'):
                op=item['operation']
                local='operation_'+hashlib.sha256(event['eventId'].encode()).hexdigest()[:12]
                expected=[f'// UI_BINDING_OPERATION {event["eventId"]}',
                          f'val result = uiBindings_{hashlib.sha256(page["pageId"].encode()).hexdigest()[:16]}.awaitBinding({json.dumps(binding["id"])})',
                          op['expression'],f'{page["source"]["modelParameter"]}.{op["member"]} = {local}',
                          f'onDispose {{ if ({page["source"]["modelParameter"]}.{op["member"]} === {local}) {page["source"]["modelParameter"]}.{op["member"]} = null }}']
                if any(value not in declaration for value in expected):
                    raise ValueError('Awaited operation adapter is missing or changed')
                if code.count(expected[0])!=1 or '// UI_BINDING_TRIGGER '+event['eventId'] in code:
                    raise ValueError('Operation adapter has a duplicate asynchronous dispatcher')
                body=code[end:]
                if not re.search(r'\b'+re.escape(page['source']['modelParameter'])+r'\s*(?:::|\.)\s*'+re.escape(event['trigger']['method'])+r'\b',body):
                    raise ValueError('Original operation trigger is no longer connected')
                for mappings in item['providers'].values():
                    if any(expr not in declaration for _,expr in mappings):
                        raise ValueError('Generated request source is missing or changed')
                report.update(status='wired',checks={'identity':True,'event':True,'requestSources':True,
                    'typedResult':True,'failureHandler':True,'modelOperationScope':True})
                continue
            marker = '// UI_BINDING_TRIGGER '+event['eventId']
            tag = hashlib.sha256(page['pageId'].encode()).hexdigest()[:16]
            dispatch = 'uiBindings_'+tag+'.'+item['slotMethod']+'()'
            pattern = r'\s*(?:'+re.escape(page['source']['modelParameter'])+r'\.\w+\(value\);\s*)?'+re.escape(dispatch)
            if code.count(marker) != 1 or not re.match(pattern, code.split(marker, 1)[1]):
                raise ValueError('Generated event dispatcher is missing or changed')
            bid = json.dumps(binding['id'])
            for label, expressions in [('onResult', item['results']), ('onError', item['errors'])]:
                expected = bid+' -> { '+ '; '.join(expressions)+' }'
                callback = declaration.split(label+' = ', 1)[1].split('\n', 1)[0] if label+' = ' in declaration else ''
                if expected not in callback:
                    raise ValueError('Generated typed result/error callback is missing or changed')
            for mappings in item['providers'].values():
                if any(expr not in declaration for _, expr in mappings):
                    raise ValueError('Generated request source is missing or changed')
            report.update(status='wired', checks={'identity': True, 'event': True,
                          'requestSources': True, 'typedResult': True, 'failureHandler': True})
        except (ValueError, KeyError, TypeError) as error:
            report['reason'] = str(error)
    for required in contract.get('requiredEvents', []):
        if (required['pageId'], required['eventId']) not in covered:
            reports.append(dict(required, mode='contract', status='unresolved', checks={},
                                reason='Required API event has no effective binding'))
    for issue in contract.get('issues', []):
        reports.append({'mode': 'contract', 'status': 'unresolved', 'checks': {}, 'reason': str(issue)})
    return reports


def build_contract_report(reports):
    required_checks={'identity','event','requestSources','typedResult','failureHandler'}
    unresolved=[r for r in reports if r.get('status')!='wired' or not required_checks.issubset(r.get('checks',{})) or not all(r.get('checks',{}).values())]
    return {'schemaVersion':UI_BINDING_VERSION,'kind':'ui_binding_contract_verification','status':'unresolved' if unresolved else 'passed',
            'total':len(reports),'wired':len(reports)-len(unresolved),'unresolved':unresolved,'items':reports}


def load_prototype_wiring(root, screens_manifest):
    """Read source locations from the verified UI artifact for review and wiring."""
    path = Path(root) / 'prototype_wiring_manifest.json'
    if not path.is_file():
        issues = ['Declared prototype wiring manifest is missing'] if screens_manifest.get('prototypeWiringManifest') else []
        return [], issues
    try:
        data = json.loads(path.read_text(encoding='utf-8'))
        points = data['points']
        if data.get('schemaVersion') != 1 or data.get('kind') != 'prototype_wiring_manifest' or not isinstance(points, list):
            raise ValueError('Unsupported prototype wiring manifest')
    except (ValueError, OSError, KeyError, TypeError, AttributeError) as error:
        return [], [str(error)]
    valid, issues, seen = [], [], set()
    for point in points:
        try:
            source = point['source']
            relative = Path(source['path'])
            symbol = _identifier(source['symbol'])
            point_id = (point['interactionId'], point['kind'], relative.as_posix(), symbol)
            if (not isinstance(point['interactionId'], str) or not point['interactionId'].strip()
                    or point['kind'] not in {'validation', 'permission', 'business'}
                    or relative.is_absolute() or '..' in relative.parts or relative.suffix not in {'.kt', '.java', '.dart'}
                    or point_id in seen):
                raise ValueError('Invalid or duplicate prototype wiring point')
            seen.add(point_id)
            valid.append(point)
        except (ValueError, KeyError, TypeError) as error:
            issues.append(str(error))
    return valid, issues


def wire_prototype_validations(project, points, rules, *, apply=True):
    """Replace only the recorded pass-through body using an explicit string rule."""
    from .compose_utils import _compose_vm_mask, _compose_vm_close

    wired, issues, changed = set(), [], set()
    if not isinstance(rules, list):
        return wired, ['prototypeValidationRules must be an array'], changed
    for rule in rules:
        try:
            candidates = [p for p in points if p['kind'] == 'validation'
                          and p['interactionId'] == rule['interactionId']
                          and p['source']['symbol'] == rule['symbol']]
            if len(candidates) != 1:
                raise ValueError('Validation rule does not identify exactly one recorded method')
            source = candidates[0]['source']
            path = _source_path(project, source['path'], ('.kt', '.java', '.dart'))
            parameter = _identifier(rule['parameter'])
            symbol = _identifier(rule['symbol'])
            identifier = (rule['interactionId'], source['path'], symbol)
            if sum(isinstance(item, dict) and item.get('interactionId') == rule['interactionId']
                   and item.get('symbol') == symbol for item in rules) != 1:
                raise ValueError('Duplicate validation rule for the same method')
            require = rule.get('required', False)
            minimum, maximum = rule.get('minLength'), rule.get('maxLength')
            digits = rule.get('asciiDigitsOnly', False)
            if (set(rule) - {'interactionId', 'symbol', 'parameter', 'required', 'minLength', 'maxLength', 'asciiDigitsOnly'}
                    or type(require) is not bool or type(digits) is not bool
                    or any(value is not None and (type(value) is not int or not 0 <= value <= 2147483647)
                           for value in (minimum, maximum))
                    or (minimum is not None and maximum is not None and minimum > maximum)):
                raise ValueError('Unsupported or inconsistent validation rule')
            kotlin, java = path.suffix == '.kt', path.suffix == '.java'
            text = path.read_text(encoding='utf-8')
            mask = _compose_vm_mask(text)
            typed_parameter = (rf'\b{parameter}\s*:\s*String\b(?!\s*\?)' if kotlin
                               else rf'\bString\s+{parameter}\b')
            prefix = 'fun' if kotlin else 'boolean' if java else 'bool'
            methods = list(re.finditer(rf'\b{prefix}\s+{symbol}\s*\(', mask))
            if len(methods) != 1:
                raise ValueError('Recorded validation method is missing or ambiguous')
            first_line = text.rfind('\n', 0, methods[0].start()) + 1
            preceding_line = text[:first_line].splitlines()
            marker = f"// @builder2-wiring {rule['interactionId']} validation {symbol}"
            if not preceding_line or preceding_line[-1].strip() != marker:
                raise ValueError('Validation method no longer has the recorded interaction marker')
            start = methods[0].end() - 1
            end = _compose_vm_close(mask, start)
            if not re.search(typed_parameter, mask[start + 1:end]):
                raise ValueError('Validation parameter must be a declared String')
            body = re.match(r'\s*(?::\s*Boolean\s*)?\{', mask[end + 1:])
            if not body:
                raise ValueError('Recorded validation method must have a block body')
            opening = end + body.end()
            closing = _compose_vm_close(mask, opening)
            size = parameter + ('.length()' if java else '.length')
            checks = []
            if require:
                checks.append(f'{size} > 0')
            if minimum is not None:
                checks.append(f'{size} >= {minimum}')
            if maximum is not None:
                checks.append(f'{size} <= {maximum}')
            if digits:
                checks.append((f"{parameter}.all {{ it in '0'..'9' }}" if kotlin else
                               f'{parameter}.matches("[0-9]*")' if java else
                               f'!RegExp(r"[^0-9]").hasMatch({parameter})'))
            if not checks:
                raise ValueError('Validation rule has no conditions')
            replacement = 'return ' + ' && '.join(checks) + ('' if kotlin else ';')
            actual = text[opening + 1:closing].strip()
            if actual != replacement:
                if not apply or not re.fullmatch(r'return\s+true\s*;?', actual):
                    raise ValueError('Recorded validation method does not have the expected body')
                path.write_text(text[:opening + 1] + ' ' + replacement + ' ' + text[closing:], encoding='utf-8')
                changed.add(str(path))
            wired.add(identifier)
        except (ValueError, OSError, KeyError, TypeError, AttributeError) as error:
            issues.append({'rule': rule, 'reason': str(error)})
    return wired, issues, changed


def build_integration_wiring_statistics(project, plan, bindings, points, point_issues, navigation, repaired_points=()):
    """Keep observed SDK bindings and prototype replacements as distinct evidence."""
    verification = plan.get('uiBindingContractVerification') or plan.get('bindingWiringVerification') or {}
    evidence = {item['bindingId']: item for group in ('items', 'bindings', 'unresolved')
                for item in verification.get(group, []) if item.get('bindingId')}
    items = []
    validation = plan.get('validation', {})
    invalid = {item['bindingId']: item['reason'] for item in validation.get('manifest', validation).get('errors', [])}
    skipped = {item['id']: item['reason'] for item in plan.get('skippedBindings', []) if item.get('id')}
    for binding in bindings:
        binding_id = binding.get('id')
        audit = evidence.get(binding_id, {})
        entry = {'kind': 'api', 'bindingId': binding_id, 'screen': binding.get('screen')}
        if (audit.get('actualStatus') or audit.get('status')) == 'wired' and binding_id not in invalid and binding_id not in skipped:
            entry.update(status='wired')
        else:
            entry.update(status='review', reason=invalid.get(binding_id) or skipped.get(binding_id)
                         or audit.get('reason') or 'No verified SDK dispatch and result handling')
        items.append(entry)
    for issue in verification.get('unresolved', []):
        if not issue.get('bindingId'):
            items.append({'kind': 'api', 'status': 'review', 'eventId': issue.get('eventId'),
                          'pageId': issue.get('pageId'), 'reason': issue.get('reason') or 'Unresolved UI binding contract'})
    wired_binding_ids = {item['bindingId'] for item in items if item['status'] == 'wired'}
    verified_interactions = {binding.get('interactionId') for binding in bindings
                             if binding.get('interactionId') and binding.get('id') in wired_binding_ids}
    for point in points:
        source = point['source']
        relative, symbol = source['path'], source['symbol']
        path = Path(project) / relative
        item = dict(point, kind='prototype_' + point['kind'], status='review')
        if (point['interactionId'], relative, symbol) in repaired_points:
            item.update(status='wired')
        elif path.is_file():
            from .compose_utils import _compose_vm_mask
            mask = _compose_vm_mask(path.read_text(encoding='utf-8'))
            uses = len(re.findall(r'\b' + re.escape(symbol) + r'\s*\(', mask))
            if point['kind'] == 'business' and uses == 0 and point['interactionId'] in verified_interactions:
                item.update(status='wired')
            else:
                item['reason'] = 'Prototype replacement has no verified implementation'
        else:
            item['reason'] = 'Recorded prototype source is missing from the integrated project'
        items.append(item)
    items.extend(dict(issue, kind='prototype_rule', status='review') if isinstance(issue, dict)
                 else {'kind': 'prototype_manifest', 'status': 'review', 'reason': issue} for issue in point_issues)
    for issue in plan.get('unresolvedEvents', []) or []:
        if isinstance(issue, dict):
            items.append(dict(issue, kind='api_mapping', status='review'))
    risk = plan.get('riskControl', {})
    wiring = risk.get('wiring') or {}
    for item in wiring.get('wired', []):
        items.append(dict(item, kind='collector', status='wired'))
    for item in wiring.get('unresolved', []):
        items.append(dict(item, kind='collector', status='review'))
    if risk.get('reason') not in {None, 'missing_input'} and risk.get('status') != 'ready':
        items.append({'kind': 'collector', 'status': 'review', 'reason': risk['reason']})
    for item in navigation.get('pendingConfirmation', []) or []:
        if isinstance(item, dict):
            items.append({'kind': 'product_rule', 'status': 'review', 'interactionId': item.get('interactionId'),
                          'reason': item.get('detail') or item.get('reason') or item.get('title') or item})
        elif item:
            items.append({'kind': 'product_rule', 'status': 'review', 'reason': item})
    by_kind = {}
    for item in items:
        counts = by_kind.setdefault(item['kind'], {'total': 0, 'wired': 0, 'review': 0})
        counts['total'] += 1
        counts[item['status']] += 1
    review = sum(item['status'] == 'review' for item in items)
    return {'schemaVersion': 1, 'kind': 'integration_wiring_statistics',
            'status': 'review_required' if review else 'passed',
            'totals': {'total': len(items), 'wired': len(items) - review, 'review': review},
            'byKind': by_kind, 'items': items}


HTML_MANIFEST_FILE = 'html.json'


HTML_MANIFEST_VERSION = 1


def relative_file(root, value, suffixes=None):
    if not isinstance(value, str) or not value or '\\' in value or Path(value).is_absolute():
        raise ValueError(f'Design path must be a nonempty relative path: {value!r}')
    root = Path(root).resolve()
    path = (root / value).resolve()
    if root not in path.parents or not path.is_file():
        raise ValueError(f'Design path missing or escapes its base: {value}')
    if suffixes and path.suffix.lower() not in suffixes:
        raise ValueError(f'Unexpected design file type: {value}')
    return path


class SemanticHtml(HTMLParser):
    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.hidden = 0
        self.text = []
        self.elements = []
        self.screen_ids = []
        self.roles = []

    def handle_starttag(self, tag, attrs):
        attrs = dict(attrs)
        if tag in ('script', 'style'):
            self.hidden += 1
        if attrs.get('data-screen-id'):
            self.screen_ids.append(attrs['data-screen-id'])
        if attrs.get('role'):
            self.roles.append(attrs['role'])
        if any(key in attrs for key in ('data-element-id', 'id', 'data-intent', 'role')) or tag in ('input', 'button', 'select', 'textarea', 'details', 'summary', 'a'):
            self.elements.append({'tag': tag, 'attributes': {key: value for key, value in attrs.items()
                if key in {'id', 'data-element-id', 'data-intent', 'role', 'type', 'disabled', 'checked',
                           'hidden', 'aria-label', 'aria-modal', 'aria-expanded', 'value', 'placeholder', 'href'}}})

    def handle_startendtag(self, tag, attrs):
        self.handle_starttag(tag, attrs)
        self.handle_endtag(tag)

    def handle_endtag(self, tag):
        if tag in ('script', 'style'):
            self.hidden = max(0, self.hidden - 1)

    def handle_data(self, data):
        if not self.hidden and data.strip():
            self.text.append(data.strip())


def html_evidence(path):
    code = Path(path).read_text(encoding='utf-8')
    parsed = SemanticHtml()
    parsed.feed(code)
    return {'screenIds': list(dict.fromkeys(parsed.screen_ids)), 'roles': list(dict.fromkeys(parsed.roles)),
            'text': '\n'.join(parsed.text), 'elements': parsed.elements,
            'interactionEvidence': [script[max(0,m.start()-180):min(len(script),m.end()+220)]
                for script in re.findall(r'<script\b[^>]*>(.*?)</script>',code,re.I|re.S)
                for m in re.finditer(r'CustomEvent\s*\(|(?:emit|dispatch)\s*\(|data-intent',script)]}


def validate_manifest(data, root):
    """Normalize structural fields; validate coverage and real owner element IDs."""
    data = copy.deepcopy(data)
    if not isinstance(data, dict) or data.get('schemaVersion') != HTML_MANIFEST_VERSION or not isinstance(data.get('items'), list):
        raise ValueError('html.json requires schemaVersion=1 and an items array')
    root = Path(root).resolve()
    prd = relative_file(root, data.get('prdPath', 'PRD.md'), {'.md'})
    if prd != (root/'PRD.md').resolve():
        raise ValueError('html.json.prdPath must reference the input PRD.md')
    if data.get('pathBase', '.') != '.':
        raise ValueError('html.json paths must be relative to the PRD directory (pathBase=".")')
    base = prd.parent
    ids, assigned, evidence = {}, set(), {}
    for item in data['items']:
        if not isinstance(item, dict) or not isinstance(item.get('id'), str) or not re.fullmatch(r'[A-Za-z0-9][A-Za-z0-9_-]*', item['id']):
            raise ValueError('Each html.json item needs a safe, nonempty semantic id')
        if item['id'] in ids:
            raise ValueError(f'Duplicated design item id: {item["id"]}')
        ids[item['id']] = item
        if item.get('type') not in ('page', 'component'):
            raise ValueError(f'Unknown design type: {item.get("type")}')
        if not isinstance(item.get('common', False), bool) or (item.get('common') and item['type'] != 'component'):
            raise ValueError('common applies only to components and must be boolean')
        if not isinstance(item.get('states'), list) or not item['states']:
            raise ValueError(f'No design states for {item["id"]}')
        if item.get('commonDescriptionPath'):
            relative_file(base, item['commonDescriptionPath'], {'.txt'})
        states = set()
        for state in item['states']:
            name = state.get('name', 'default') if isinstance(state, dict) else None
            if not isinstance(name, str) or not name.strip() or name in states:
                raise ValueError(f'Missing or duplicated state for {item["id"]}: {name}')
            state['name'] = name
            states.add(name)
            if state.get('descriptionPath'):
                relative_file(base, state['descriptionPath'], {'.txt'})
            path = relative_file(base, state.get('relativeHtmlPath'), {'.html', '.htm'})
            if (root/'html').resolve() not in path.parents:
                raise ValueError('Design HTML must be inside the input html directory')
            if path in assigned:
                raise ValueError(f'HTML assigned more than once: {state["relativeHtmlPath"]}')
            assigned.add(path)
            evidence[path] = html_evidence(path)
        for field in ('prdSections',):
            if field in item and not isinstance(item[field], list):
                raise ValueError(f'{field} must be an array')
    if not any(item['type'] == 'page' for item in ids.values()):
        raise ValueError('html.json contains no page designs')
    for item in ids.values():
        if item['type'] != 'component':
            continue
        owners = item.setdefault('owners', [])
        if not isinstance(owners, list):
            raise ValueError('Component owners must be an array')
        if not owners and not item.get('common') and not (item.get('ownershipStatus') == 'unresolved' and item.get('pendingConfirmation')):
            raise ValueError(f'Component needs owners, common, or explicit unresolved ownership: {item["id"]}')
        for owner in owners:
            page = ids.get(owner.get('pageId'))
            if not page or page['type'] != 'page':
                raise ValueError(f'Unknown component owner page: {owner.get("pageId")}')
            states = {state['name']: state for state in page['states']}
            selected = owner.setdefault('pageStates', list(states))
            if not isinstance(selected, list) or not selected or len(set(selected)) != len(selected) or not set(selected) <= set(states):
                raise ValueError(f'Invalid owner states for component {item["id"]}')
            trigger = owner.get('trigger')
            if not isinstance(trigger, dict) or trigger.get('status') not in ('confirmed', 'inferred', 'needsConfirmation'):
                raise ValueError(f'Component needs an explicit trigger/status: {item["id"]}')
            element = trigger.get('elementId')
            if not element and trigger.get('kind') != 'businessEvent':
                raise ValueError(f'Component trigger lacks elementId/businessEvent: {item["id"]}')
            for name in selected:
                if element:
                    path = relative_file(base, states[name]['relativeHtmlPath'])
                    keys = {e['attributes'].get('data-element-id') for e in evidence[path]['elements']}
                    if element not in keys:
                        raise ValueError(f'Owner trigger {element} does not exist in {states[name]["relativeHtmlPath"]}')
    excluded = data.get('excludedDesigns', [])
    if not isinstance(excluded, list):
        raise ValueError('excludedDesigns must be an array')
    ignored = set()
    for record in excluded:
        if not isinstance(record, dict) or not record.get('reason'):
            raise ValueError('Excluded HTML needs relativeHtmlPath and a reason')
        path = relative_file(base, record.get('relativeHtmlPath'), {'.html', '.htm'})
        if path in assigned or path in ignored:
            raise ValueError('Excluded HTML duplicated or already assigned')
        ignored.add(path)
    actual = {p.resolve() for p in (root/'html').rglob('*') if p.is_file() and p.suffix.lower() in {'.html', '.htm'}}
    if actual != assigned | ignored:
        missing = sorted(p.relative_to(root).as_posix() for p in actual - assigned - ignored)
        raise ValueError(f'html.json does not cover all HTML designs: {missing}')
    data.update(kind='html_design_manifest', prdPath='PRD.md', pathBase='.')
    data['statistics'] = {'htmlFileCount': len(actual), 'pageCount': sum(i['type']=='page' for i in ids.values()),
        'componentCount': sum(i['type']=='component' for i in ids.values()),
        'pageDesignCount': sum(len(i['states']) for i in ids.values() if i['type']=='page'),
        'componentDesignCount': sum(len(i['states']) for i in ids.values() if i['type']=='component'),
        'commonComponentCount': sum(bool(i.get('common')) for i in ids.values()), 'excludedDesignCount': len(ignored)}
    return data


def load_manifest(root):
    root = Path(root)
    path = root / HTML_MANIFEST_FILE
    if not path.is_file():
        raise ValueError(f'{path} missing; generate html.json from PRD + HTML first')
    return validate_manifest(json.loads(path.read_text(encoding='utf-8')), root)


def prd_context(root, sections):
    """Extract page-specific PRD sections; retain global rules once per code prompt."""
    text = (Path(root)/'PRD.md').read_text(encoding='utf-8')
    matches = list(re.finditer(r'(?m)^###\s+([^｜\n]+)｜[^\n]+', text))
    result = []
    for index, match in enumerate(matches):
        if match[1].strip() in sections:
            end = matches[index+1].start() if index+1 < len(matches) else len(text)
            # A section ends at any following H2/H3 heading, not the next numbered page only.
            following = re.search(r'(?m)^#{2,3}\s+', text[match.end():end])
            if following:end = match.end()+following.start()
            result.append(text[match.start():end].strip())
    if not result and sections:
        # Arbitrary PRD headings are supported through exact heading names too.
        for heading in re.finditer(r'(?m)^#{2,4}\s+([^\n]+)', text):
            if heading[1].strip() in sections:
                next_heading = re.search(r'(?m)^#{2,4}\s+', text[heading.end():])
                end = heading.end()+next_heading.start() if next_heading else len(text)
                result.append(text[heading.start():end].strip())
    return '\n\n'.join(result)


def builder2_runtime_expression_text(code):
    """Include interpolation expressions, excluding literal UI text and comments."""
    from .compose_utils import _compose_vm_mask, _compose_vm_close
    source=builder2_without_kotlin_comments(code)
    expressions=[_compose_vm_mask(source)]
    for match in re.finditer(r'(?<!\\)\$\{', source):
        start=match.end()-1
        tail=_compose_vm_mask(source[start:])
        try:end=_compose_vm_close(tail,0)
        except ValueError:continue
        expressions.append(tail[1:end])
    expressions += re.findall(r'(?<!\\)\$(?!\{)([A-Za-z_]\w*)',source)
    masked=_compose_vm_mask(source)
    for match in re.finditer(r'\b\w+(?:\.value)?\s*\[\s*"([^"\\]*)"\s*\]',source):
        if re.match(r'\w+(?:\.value)?\s*\[',masked[match.start():match.end()]):
            expressions.append(match[0])
    return '\n'.join(expressions)


def builder2_kotlin_functions(code):
    """Read declaration parameters with type-argument depth, without changing legacy readers."""
    from .compose_utils import _compose_vm_mask, _compose_vm_close
    masked=_compose_vm_mask(code)
    uncommented=builder2_without_kotlin_comments(code)
    functions=kotlin_functions(code)
    for function in functions:
        opening=masked.index('(',function['start'])
        closing=_compose_vm_close(masked,opening)
        last=opening+1;i=last;angle=0;default=False;parameters=[]
        while i<closing:
            char=masked[i]
            if char in '({[':
                i=_compose_vm_close(masked,i)+1
                continue
            if char=='=' and angle==0:
                default=True
            if char=='<' and (not default or re.match(r'<[\w\s.,?*<>]+>\s*\(',masked[i:closing])):
                angle+=1
            elif char=='>' and angle and masked[i-1]!='-':
                angle-=1
            elif char==',' and angle==0:
                if uncommented[last:i].strip():parameters.append(uncommented[last:i].strip())
                last=i+1;default=False
            i+=1
        if angle:raise ValueError('Unbalanced Kotlin parameter type arguments: '+function['name'])
        if uncommented[last:closing].strip():parameters.append(uncommented[last:closing].strip())
        function['parameters']=parameters
    return functions


def builder2_reachable_model_methods(vm, method):
    """Follow only unique local calls; never infer calls on other objects."""
    from .compose_utils import _compose_vm_mask
    methods=builder2_kotlin_functions(vm);pending=[method];seen=set();bodies=[]
    while pending:
        name=pending.pop()
        if name in seen:continue
        seen.add(name)
        targets=[f for f in methods if f['name']==name]
        if len(targets)!=1:continue
        body=_compose_vm_mask(vm[targets[0]['open']+1:targets[0]['end']])
        bodies.append(body)
        pending += re.findall(r'(?<![\w.])(?:this\.)?(\w+)\s*(?:\(|\{)',body)
    return '\n'.join(bodies)


def builder2_model_state_projections(vm, receiver):
    """Map getters, flow exports and reachable named snapshot publications."""
    from .compose_utils import _compose_vm_mask, _compose_vm_close, _compose_vm_arguments
    code=_compose_vm_mask(vm);members=_member_declarations(vm)
    flows={};projections={}
    for field in members:
        name=re.escape(field)
        factory=re.search(r'(?m)^\s*(?:(?:private|public|internal|override)\s+)*(?:val|var)\s+'+name+
                          r'\s*(?::[^=\n]+)?\s*=\s*(?:[\w.]+\.)?(MutableStateFlow|mutableStateOf)\s*(?:<[^\n]+?>)?\s*\(',code)
        if factory:
            flows[field]=field
            projections.setdefault(field,set()).add((field,''))
        export=re.search(r'(?m)^\s*(?:(?:private|public|internal|override)\s+)*(?:val|var)\s+'+name+
                         r'\s*(?::[^=\n]+)?\s*=\s*(\w+)\.asStateFlow\s*\(',code)
        if export:flows[field]=export[1]
        getter=re.search(r'(?m)^\s*(?:(?:private|public|internal|override)\s+)*(?:val|var)\s+'+name+
                         r'\s*(?::[^=\n]+)?\s*\n\s*get\(\)\s*=\s*(\w+)\.value\.(\w+)\b',code)
        if getter:projections.setdefault(field,set()).add((getter[1],getter[2]))
        declaration=re.search(r'(?m)^\s*(?:(?:private|public|internal|override)\s+)*(?:val|var)\s+'+name+r'\b',code)
        if declaration:
            end=re.search(r'(?m)^\s*(?:(?:private|public|internal|override)\s+)*(?:val|var|fun)\s+\w+',code[declaration.end():])
            stop=declaration.end()+end.start() if end else len(code)
            property_code=code[declaration.end():stop]
            property_source=vm[declaration.end():stop]
            scalar_getter=re.search(r'get\(\)\s*=\s*(\w+)\.value\b(?![.\w]|\s*\[)',property_code)
            if scalar_getter:
                projections.setdefault(field,set()).add((scalar_getter[1],''))
            map_getter=re.search(r'get\(\)\s*=\s*(\w+)\.value\["([^"\\]*)"\]',property_source)
            if map_getter and re.search(r'get\(\)\s*=',property_code):
                projections.setdefault(field,set()).add((map_getter[1],'['+json.dumps(map_getter[2])+']'))
            setter=re.search(r'\bset\s*\((\w+)\)\s*\{',property_code)
            if setter:
                opening=property_code.index('{',setter.start())
                try:closing=_compose_vm_close(property_code,opening)
                except ValueError:continue
                setter_body=property_code[opening+1:closing]
                for publication in re.finditer(r'\b(\w+)\.value\s*=\s*'+re.escape(setter[1])+r'\b',setter_body):
                    projections.setdefault(field,set()).add((publication[1],''))
    body=builder2_reachable_model_methods(vm,receiver)
    # Plain model properties published by a receiver/helper into an immutable snapshot.
    for match in re.finditer(r'\b(\w+)\.value\s*=\s*[\w.]+\s*\(',body):
        opening=body.index('(',match.start())
        try:closing=_compose_vm_close(body,opening)
        except ValueError:continue
        for arg in _compose_vm_arguments(body,opening,closing):
            assignment=re.fullmatch(r'\s*(\w+)\s*=\s*(?:this\.)?(\w+)\s*',arg)
            if assignment and assignment[2] in members:
                projections.setdefault(assignment[2],set()).add((match[1],assignment[1]))
    for match in re.finditer(r'\b(\w+)\.value\s*=\s*when\s*\{', body):
        opening=body.index('{',match.start())
        try:closing=_compose_vm_close(body,opening)
        except ValueError:continue
        branches=body[opening+1:closing]
        # A guard must control a concrete constructor transition; unrelated assignments
        # and merely mentioning a model field elsewhere are not publication evidence.
        arms=list(re.finditer(r'(?:^|\n)\s*([^\n]+?)\s*->\s*([\w.]+)\s*\(',branches))
        if len({arm[2] for arm in arms})<2:continue
        for branch in arms:
            condition=branch[1]
            if condition.strip()=='else':continue
            for field in members:
                if re.search(r'(?<![\w.])(?:this\.)?'+re.escape(field)+r'\b',condition):
                    projections.setdefault(field,set()).add((match[1],'@variant'))
    return flows,projections


def builder2_composable_context(code, function, model):
    """Follow uniquely called same-file UI helpers with actual argument substitution."""
    from .compose_utils import _compose_vm_arguments, _compose_vm_close, _compose_vm_mask
    functions=builder2_kotlin_functions(code)
    def expand(fn,translations,seen):
        if fn['start'] in seen:return ''
        seen=seen|{fn['start']}
        body=code[fn['open']+1:fn['end']]
        for parameter,actual in translations.items():
            body=re.sub(r'\b'+re.escape(parameter)+r'\b',lambda _:actual,body)
        result=[body];masked=_compose_vm_mask(body)
        for call in re.finditer(r'(?<![\w.])(\w+)\s*\(',masked):
            targets=[f for f in functions if f['name']==call[1] and f['start'] not in seen]
            if len(targets)!=1:continue
            opening=masked.index('(',call.start())
            try:closing=_compose_vm_close(masked,opening)
            except ValueError:continue
            args=_compose_vm_arguments(body,opening,closing);target=targets[0]
            parameters=[p.split(':',1)[0].strip() for p in target['parameters']]
            mapping={}
            for index,arg in enumerate(args):
                named=re.match(r'^\s*(\w+)\s*=\s*(.*)$',arg,re.S)
                if named:mapping[named[1]]=named[2]
                elif index<len(parameters):mapping[parameters[index]]=arg
            if any(name not in mapping and '=' not in param for name,param in zip(parameters,target['parameters'])):continue
            result.append(expand(target,mapping,seen))
        return '\n'.join(result)
    return expand(function,{},set())


def builder2_result_state_read(vm, body, model, fields, receiver):
    """Prove direct reads or collected snapshot projections; unused collections do not count."""
    from .compose_utils import _compose_vm_mask
    code=builder2_runtime_expression_text(body)
    aliases=[model]+re.findall(r'\bval\s+(\w+)\s*=\s*'+re.escape(model)+r'\b',code)
    flows,projections=builder2_model_state_projections(vm,receiver)
    # Remove simple local binding definitions when checking actual uses below.
    bindings=list(re.finditer(r'(?m)^\s*val\s+(\w+)\s*(?::[^=\n]+)?\s*(?:=|by)\s*([^\n]+)',code))
    consumed=code
    for binding in reversed(bindings):
        consumed=consumed[:binding.start()]+' '*(binding.end()-binding.start())+consumed[binding.end():]
    # Follow used local projections (e.g. val label = snapshot.name; Text(label)).
    live=set(re.findall(r'\b\w+\b',consumed));pending=list(bindings)
    while pending:
        used=[b for b in pending if b[1] in live]
        if not used:break
        for binding in used:
            live.update(re.findall(r'\b\w+\b',binding[2]))
            if not re.search(r'\.collectAsState(?:WithLifecycle)?\s*\(',binding[2]):
                consumed+='\n'+binding[2]
            pending.remove(binding)
    for field in fields:
        for alias in aliases:
            if re.search(r'\b'+re.escape(alias)+r'\.'+re.escape(field)+r'\b',consumed):return True
    for binding in bindings:
        local,expression=binding[1],binding[2]
        if local not in live:continue
        for alias in aliases:
            for field in fields:
                if re.search(r'\b'+re.escape(alias)+r'\.'+re.escape(field)+r'\b',expression):return True
            collection=re.match(re.escape(alias)+r'\.(\w+)\.collectAsState(?:WithLifecycle)?\s*\(',expression.strip())
            if not collection:continue
            container=flows.get(collection[1])
            if container is None:continue
            for field in fields:
                for backing,member in projections.get(field,set()):
                    if backing!=container:continue
                    if not member:return True
                    if member=='@variant':
                        if (re.search(r'\bwhen\s*\(\s*'+re.escape(local)+r'(?:\.value)?\s*\)',consumed) or
                                re.search(r'\b'+re.escape(local)+r'(?:\.value)?\s+is\s+[\w.]+',consumed) or
                                re.search(r'\b'+re.escape(local)+r'(?:\.value)?\.'+re.escape(field)+r'\b',consumed)):
                            return True
                        continue
                    if member.startswith('['):
                        if re.search(r'\b'+re.escape(local)+r'(?:\.value)?\s*'+re.escape(member),consumed):return True
                    elif re.search(r'\b'+re.escape(local)+r'\.(?:value\.)?'+re.escape(member)+r'\b',consumed):return True
    return False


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
