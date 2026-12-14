"""Integration-only helpers extracted without changing retained function bodies."""


import copy


import hashlib


import json


import re


from pathlib import Path
from .kotlin_source import (
    await_evidence,
    callback_references,
    functions as kotlin_functions,
    model_property_type,
    model_receiver_writes,
    otp_scene_source_type,
    reachable_model_methods as builder2_reachable_model_methods,
    typed_receiver_overloads,
)

builder2_kotlin_functions = kotlin_functions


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


def _readable_model_member(code, member, expected_type=None, require_type=False, *, model_type=''):
    model_property_type(code, model_type, member, expected_type, require_type=require_type)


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
    api = api or {}
    entity=api.get('responseEntity')
    if not entity or entity in {'String','Boolean','Int','Long','Double','ByteArray'}:
        raise ValueError('Converter requires a decoded SDK entity in the API manifest')
    proto = api.get('_protobufResponse')
    if proto:
        from .protobuf_bindings import protobuf_accessor
        sdk = proto['class']
        getters = {'get' + protobuf_accessor(field['wire']) + ('List' if field.get('repeated') else '')
                   for field in proto['fields'].values()}
        known = getters | {'has' + accessor[3:] for accessor in getters if not accessor.endswith('List')}
    else:
        entities=[p for root in ('java','kotlin') for p in (Path(project)/'app/src/main'/root).rglob(entity+'.kt')]
        if len(entities)!=1:raise ValueError('Decoded SDK entity source missing or ambiguous')
        entity_code=entities[0].read_text()
        entity_package=re.search(r'(?m)^\s*package\s+([\w.]+)',entity_code)[1]
        sdk = entity_package+'.'+entity
        known = {f.get('name') or f.get('path') for f in api.get('responseFields',[])
                 if '.' not in str(f.get('path',''))}
    path=_source_path(project,converter['path'])
    code=path.read_text();symbol=_identifier(converter['symbol'])
    funcs=[f for f in builder2_kotlin_functions(code) if f['name']==symbol]
    if len(funcs)!=1:raise ValueError('Response converter missing or ambiguous')
    fn=funcs[0];params=fn['parameters']
    context=converter.get('context',[])
    if len(params)!=1+len(context):raise ValueError('Response converter signature/context mismatch')
    api_class=str(api.get('id') or '')+'Api.kt'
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
    if not fields or not fields <= known or re.search(r'\b(?:TODO|NotImplementedError|AdapterNotConfiguredException)\b',body):
        raise ValueError('Converter lacks verified SDK field consumption or remains unresolved')
    if proto and not fields & getters:
        raise ValueError('Protobuf converter must read a decoded field getter')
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


def _receiver_action(action, model, function, vm, project=None, api=None, api_package=None, *, model_type='', phone_mask=None):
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
            proto = (api or {}).get('_protobufResponse')
            if proto:
                from .protobuf_bindings import protobuf_response_fields
                field = arg.get('field')
                if field is None and arg_type == 'Unit' and arg.get('acknowledgement') is True:
                    args.append('Unit')
                elif field is None and arg_type == (api or {}).get('responseEntity'):
                    args.append(f'requireNotNull(result.primaryResponse as? {proto["class"]})')
                else:
                    field = _identifier(field)
                    types_by_wire = {'string': 'String', 'bool': 'Boolean', 'int32': 'Int', 'int64': 'Long', 'double': 'Double'}
                    descriptor = protobuf_response_fields(api).get(field, {})
                    if descriptor.get('repeated') or types_by_wire.get(descriptor.get('type')) != arg_type:
                        raise ValueError('Protobuf response field/type lacks SDK schema evidence')
                    value = f'(result.primaryFieldValue("{field}") as? {arg_type})'
                    args.append(value if arg.get('nullable') else f'requireNotNull({value})')
                types.append(arg_type + '?' if field is not None and arg.get('nullable') else arg_type)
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
        elif kind == 'requiresKyc' and arg_type == 'Boolean':
            args.append('requireNotNull(result.requiresKyc) { "KYC decision is missing" }')
        elif kind == 'completed' and arg_type == 'Unit':
            args.append('Unit')
        elif kind == 'appUpdateVersion' and arg_type == 'String?':
            args.append('result.appUpdateVersion')
        elif kind == 'appUpdateRequired' and arg_type == 'Boolean':
            args.append('result.appUpdateRequired')
        else:
            raise ValueError('Unsupported result argument source/type')
        types.append(arg_type + '?' if kind == 'response' and field is not None and arg.get('nullable') else arg_type)
    if phone_mask:
        for index, arg in enumerate(action.get('arguments', [])):
            if arg.get('source') == 'response' and arg.get('field') == 'mobile':
                groups = ', '.join(map(str, phone_mask['groups']))
                args[index] = (f'bindingMaskPhone({args[index]}, {phone_mask["visiblePrefixDigits"]}, '
                               f'listOf({groups}), {json.dumps(phone_mask.get("dialCode", ""))}, '
                               f'{json.dumps(phone_mask.get("localTrunkPrefix", ""))})')
    if owner == 'model':
        targets, _ = typed_receiver_overloads(builder2_kotlin_functions(vm), method, types, vm, model_type)
        if len(targets) != 1:
            raise ValueError('Typed result receiver missing or ambiguous')
        body = vm[targets[0]['open']+1:targets[0]['end']].strip()
        from .compose_utils import _compose_vm_mask
        if not _compose_vm_mask(body).strip() or re.search(r'\b(?:TODO|NotImplementedError)\b', body):
            raise ValueError('Result receiver is empty or unresolved')
        writes = action.get('writes', [])
        if action.get('effect', 'state') == 'state' and not writes:
            raise ValueError('State receiver must declare which UI state it writes')
        written = model_receiver_writes(vm, method, targets[0]) if writes else set()
        for field in writes:
            if _identifier(field) not in written:
                raise ValueError(f'Declared result state write is missing: receiver={method}, field={field}')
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


def _verify_page_load_callback(body, model, method, marker):
    from .compose_utils import _compose_vm_mask, _compose_vm_close

    masked = _compose_vm_mask(body)
    alias = re.search(rf'\bval\s+(\w+)\s*=\s*{re.escape(model)}\s*::\s*{re.escape(method)}\b', masked)
    if not alias and marker and marker in body:
        prefix = _compose_vm_mask(body.split(marker, 1)[0])
        alias = re.search(rf'\bval\s+(\w+)\s*=\s*\{{\s*{re.escape(model)}\.{re.escape(method)}\(\);\s*$', prefix)
    if not alias:
        raise ValueError('Page entry requires a local lifecycle callback reference')
    calls = list(re.finditer(rf'(?<![.\w]){re.escape(alias[1])}\s*\(\s*\)', masked))
    effects = re.finditer(rf'\bLaunchedEffect\s*\(\s*{re.escape(model)}\s*\)\s*\{{', masked)
    if len(calls) != 1 or not any(
        effect.end() <= calls[0].start() < _compose_vm_close(masked, effect.end()-1) for effect in effects
    ):
        raise ValueError('Lifecycle callback must run once in the page-entry LaunchedEffect')


def plan_event(project, page, event, binding, slot_method, api_manifest=None):
    path, code, function, vm = validate_page_source(project, page)
    model = page['source']['modelParameter']
    model_type = page['source']['modelType']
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
    policy = binding.get('policy')
    if policy == 'kyc_submit':
        keys.setdefault('form', []).append('kycDraft')
        source = event.get('sources', {}).get('form.kycDraft', {})
        if (source.get('kind') != 'member'
                or re.sub(r'\s+', '', source.get('type', '')) != 'Map<String,String>'):
            raise ValueError('KYC submission needs a typed draft value map')
        if not trigger.get('operationMember'):
            raise ValueError('KYC submission must await the save chain before advancing')
    if policy == 'otp_authentication_profile' and 'otpScene' not in keys.setdefault('state', []):
        keys['state'].append('otpScene')
    for prefix in providers:
        for key in keys.get(prefix, []):
            if prefix=='computed' and key in {'anonymousToken','currentTimestampSeconds'}:
                # These sources are derived by kotlin_value_expr_for_step from the actual
                # SDK seed, application package and request timestamp, not UI model data.
                continue
            source = prefix+'.'+key
            spec = event.get('sources', {}).get(binding.get('sourceAliases', {}).get(source, source))
            if not spec:
                raise ValueError(f'Missing explicit parameter source: {prefix}.{key}')
            allowed_otp_types = OTP_SOURCE_TYPES.get(source)
            if allowed_otp_types and spec.get('type') not in allowed_otp_types:
                raise ValueError(f'Expected a String parameter source: {source}')
            member = _identifier(spec['member'])
            if source == 'state.otpScene':
                otp_scene_source_type(vm, model_type, spec)
            else:
                _readable_model_member(vm, member, spec.get('type') if spec.get('kind') == 'member' else None,
                                       model_type=model_type)
            expression = f'{model}.{member}'
            if spec.get('kind') == 'mapEntry':
                expression += '['+json.dumps(spec['key'])+']'
            elif spec.get('kind') != 'member':
                raise ValueError('Unsupported parameter source kind')
            providers[prefix].append((key, expression))
    from .app_binding_code_generator import is_local_business_binding, selected_origin_uri
    api = next((item for item in (api_manifest or {}).get('apis', []) if item.get('originUri') == selected_origin_uri(binding)), None)
    if api_manifest is not None and api is None and not is_local_business_binding(binding):
        raise ValueError('Selected API is absent from manifest')
    success, failure = event.get('success', {}), event.get('failure', {})
    if success.get('required', True) and not success.get('actions'):
        raise ValueError('Required result handling is missing')
    if failure.get('required', True) and not failure.get('actions'):
        raise ValueError('Required failure handling is missing')
    if binding.get('interactionId') and (not success.get('actions') or not failure.get('actions')):
        raise ValueError('Structured SDK wiring needs explicit success and failure receivers')
    if policy == 'kyc_submit':
        from .kotlin_source import validate_kyc_submit_receivers
        validate_kyc_submit_receivers(event)
    if policy == 'page_refresh':
        response_type = 'Map<String,String>' if binding['refreshRole'] == 'loan_home' else 'List<Map<String,String>>'
        if trigger['kind'] != 'callback' or not trigger.get('operationMember') or not any(
            arg.get('source') == 'response' and re.sub(r'\s+', '', arg.get('type', '')) == response_type
            and arg.get('converter') for action in success['actions'] for arg in action.get('arguments', [])
        ):
            raise ValueError('Page refresh needs an awaited callback and a verified SDK data receiver')
    if policy == 'mobile_registration_check' and (
        not trigger.get('operationMember') or not any(
            arg.get('source') == 'response' and arg.get('field') == 'registerFlag'
            and arg.get('type') == 'Boolean' and not arg.get('nullable')
            for action in success['actions'] for arg in action.get('arguments', [])
        )
    ):
        raise ValueError('Phone confirmation needs an awaited operation returning the SDK registerFlag')
    if policy == 'app_version_check':
        arguments = [arg.get('source') for action in success['actions'] for arg in action.get('arguments', [])]
        if not {'appUpdateVersion', 'appUpdateRequired'}.issubset(arguments):
            raise ValueError('Version check needs a typed UI receiver for the optional version name and forced-update flag')
    if policy == 'permission_notice_load' and not any(
        arg.get('source') == 'response' and arg.get('field') == 'data'
        and arg.get('type') == 'String' and not arg.get('nullable')
        for action in success['actions'] for arg in action.get('arguments', [])
    ):
        raise ValueError('Permission notice requires a typed HTML data receiver')
    if policy == 'kyc_profile_load':
        snapshots = [arg for action in success['actions'] for arg in action.get('arguments', [])
                     if arg.get('source') == 'response' and re.sub(r'\s+', '', arg.get('type', '')) == 'Map<String,String>']
        if len(snapshots) != 1:
            raise ValueError('KYC profile loading needs one Map<String, String> form-data receiver')
        if not snapshots[0].get('converter'):
            raise ValueError('KYC profile loading needs a verified SDK-to-form response converter')
    if policy == 'personal_profile_load':
        receivers = [action for action in success.get('actions', [])
                     if len(action.get('arguments', [])) == 2
                     and len(action.get('writes', [])) >= 2
                     and all(arg.get('source') == 'response' and arg.get('type') == 'String'
                             and arg.get('nullable') is True and arg.get('field') for arg in action['arguments'])
                     and action['arguments'][1]['field'] == 'mobile']
        if len(receivers) != 1:
            raise ValueError('Personal profile loading needs one typed name/mobile display receiver')
        if (binding.get('profileGreetingField') and
                receivers[0]['arguments'][0]['field'] != binding['profileGreetingField']):
            raise ValueError('Personal profile name field differs from the interaction document')
    if policy in {'app_version_check', 'permission_notice_load', 'kyc_profile_load', 'personal_profile_load', 'home_profile_load'}:
        if trigger['kind'] != 'onLoad' or (trigger.get('operationMember') and policy not in {'kyc_profile_load', 'home_profile_load'}):
            raise ValueError('Binding requires a lifecycle onLoad trigger')
        method = _identifier(trigger.get('method'))
        methods = [candidate for candidate in kotlin_functions(vm) if candidate['name'] == method]
        if len(methods) != 1 or methods[0]['parameters']:
            raise ValueError('Lifecycle callback must be a unique zero-argument method')
        reachable = builder2_reachable_model_methods(vm, method)
        from .compose_utils import _compose_vm_mask
        if not reachable or re.search(r'\bprototypeBusiness\w*\s*\(', _compose_vm_mask(reachable)):
            raise ValueError('Lifecycle trigger must be independent of a prototype business guard')
        ui_body = code[function['open']+1:function['end']]
        marker = f'// UI_BINDING_TRIGGER {event["eventId"]}'
        if len(callback_references(ui_body, model, method)) != 1 and marker not in ui_body:
            raise ValueError('Binding needs one source-backed lifecycle callback reference')
        if policy in {'permission_notice_load', 'kyc_profile_load', 'personal_profile_load', 'home_profile_load'}:
            _verify_page_load_callback(ui_body, model, method, marker)
    if policy in {'authentication_profile', 'otp_authentication_profile', 'loan_application_gate'} and not any(
        arg.get('source') == 'requiresKyc' and arg.get('type') == 'Boolean'
        for action in success.get('actions', []) for arg in action.get('arguments', [])
    ):
        raise ValueError('Business branch requires a typed Boolean requiresKyc receiver')
    if policy == 'startup_profile' and (trigger['kind'] != 'onLoad' or trigger.get('operationMember')):
        raise ValueError('Startup profile requires a session-gated onLoad trigger')
    if policy in {'authentication_profile', 'otp_authentication_profile'} and trigger['kind'] == 'onValueChange' and not trigger.get('operationMember'):
        raise ValueError('Automatic authentication needs an awaited model operation with an input-completion guard')
    results = [_receiver_action(a, model, function, vm, project, api, model_type=model_type,
                                phone_mask=binding.get('profilePhoneMask'))
               for a in success.get('actions', [])]
    from .ui_render_evidence import (
        DISCONNECTED, RenderDisconnected, compose_result_evidence, kotlin_render_sources, render_payload_fields,
    )
    model_aliases = [model] + re.findall(rf'\bval\s+(\w+)\s*=\s*{re.escape(model)}\b', code[function['open']:function['end']])
    render_evidence = []
    sources = None
    for action in success.get('actions', []):
        if (action.get('owner', 'model') != 'model' or not action.get('writes')
                or not any(arg.get('source') in {'response', 'appUpdateVersion', 'appUpdateRequired'}
                           for arg in action.get('arguments', []))):
            continue
        if sources is None:
            sources = kotlin_render_sources(project, page['source'], path, code)
        fields = render_payload_fields(page, action['writes'], kyc_profile=policy == 'kyc_profile_load')
        evidence = compose_result_evidence(sources, page['source'], vm, fields, form_values=policy == 'kyc_profile_load')
        render_evidence.append(dict(evidence, receiver=action['method']))
        if evidence['status'] == DISCONNECTED:
            raise RenderDisconnected(dict(evidence, receiver=action['method']))
    errors = [_receiver_action(a, model, function, vm, project, api, model_type=model_type)
              for a in failure.get('actions', [])]
    operation=None
    otp_delivery = binding.get('actionKey') == 'auth.otp.send'
    if otp_delivery and not trigger.get('operationMember'):
        raise ValueError('OTP delivery needs an awaited operation with the page-owned send guard')
    if trigger.get('operationMember'):
        from .compose_utils import _compose_vm_mask
        member=_identifier(trigger['operationMember'])
        actions=success.get('actions',[])
        if (len(actions)!=1 or actions[0].get('owner','model')!='model'
                or len(actions[0].get('arguments',[]))!=1
                or actions[0]['arguments'][0].get('source') not in {'response', 'requiresKyc', 'completed'}):
            raise ValueError('Operation adapter requires one typed model result receiver')
        typ=actions[0]['arguments'][0]['type']
        from .kotlin_source import require_writable_operation_member
        method = _identifier(trigger['method'])
        require_writable_operation_member(vm, method, member, typ)
        awaited, calls = await_evidence(vm, method, member, typ, allow_unbound_return=policy == 'home_profile_load')
        if any(name.startswith(('prototypeRequestPermission', 'prototypeBusiness')) for name in calls):
            raise ValueError('Awaited operation still uses a prototype permission or business continuation')
        if not awaited:
            raise ValueError('Original event does not await its explicit nullable suspend operation adapter')
        if any(action['method'] not in calls for action in actions + failure.get('actions', [])):
            raise ValueError('Original operation drops a required result/error receiver')
        prefix=f'{model}.{actions[0]["method"]}('
        expression=results[0][len(prefix):-1]
        operation={'member':member,'expression':expression,'resultType':typ}
        if otp_delivery and (binding.get('entryDeliveryRequired') or trigger.get('entryMethod') or trigger['kind'] == 'onLoad'):
            entry = trigger.get('entryMethod') or (trigger['method'] if trigger['kind'] == 'onLoad' else None)
            if not entry:
                raise ValueError('OTP first send needs a declared model entry callback')
            entry = _identifier(entry)
            entry_awaited, entry_calls = await_evidence(vm, entry, member, typ)
            if not entry_awaited or any(name.startswith('prototypeBusiness') for name in entry_calls):
                raise ValueError('OTP page entry must use the same awaited operation as its declared delivery event')
            _verify_page_load_callback(code[function['open']+1:function['end']], model, entry, '')
            operation['entryMethod'] = entry
        if policy == 'otp_authentication_profile' and failure.get('otpRejected'):
            masked = builder2_reachable_model_methods(vm, _identifier(trigger['method']))
            rejection = failure['otpRejected']
            exception = rejection.get('exceptionType', '')
            if not re.fullmatch(r'[A-Za-z_]\w*(?:\.[A-Za-z_]\w*)+', exception):
                raise ValueError('Explicit OTP rejection needs a qualified UI exception type')
            target = _identifier(rejection['action'].get('method'))
            _receiver_action(rejection['action'], model, function, vm, project, api, model_type=model_type)
            exception_types = '(?:' + '|'.join(map(re.escape, (exception, exception.rsplit('.', 1)[-1]))) + ')'
            if not re.search(r'catch\s*\(\s*\w+\s*:\s*' + exception_types
                             + r'\s*\)\s*\{[^{}]*\b' + re.escape(target) + r'\s*\(', masked):
                raise ValueError('OTP verification must handle the declared rejection separately from other errors')
            operation['otpRejectedType'] = exception
    if trigger['kind'] != 'onLoad':
        method = _identifier(trigger['method'])
        refs = callback_references(code[function['open']+1:function['end']], model, method)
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
        if binding.get('interactionId') and operation is None and re.search(
                r'\breturn\b|\.\s*navigate\s*\(', reachable):
            raise ValueError('Guarded UI trigger requires an awaited operation to preserve its control flow')
        if count and (trigger.get('argumentType') != 'String' or methods[0]['parameters'][0].split(':', 1)[1].strip() != 'String'):
            raise ValueError('Input trigger requires explicit String argument type')
    return {'page':page,'event':event,'binding':binding,'path':path,'state':state,'route':route,
            'renderEvidence': render_evidence,
            'results':results,'errors':errors,'slotMethod':slot_method,'providers':providers,'operation':operation}


def resolve_contract_binding(contract, binding):
    if binding.get('interactionId'):
        matches = [(page, event) for page in contract.get('pages', []) for event in page.get('events', [])
                   if event.get('interactionId') == binding['interactionId']
                   and (not binding.get('pageId') or page.get('pageId') == binding['pageId'])
                   and (not binding.get('eventId') or event.get('eventId') == binding['eventId'])]
        if len(matches) == 1:
            return matches[0]
        raise ValueError('Structured interaction has no unique typed UI event')
    candidates = [p for p in contract.get('pages', []) if (p['pageId'] == binding.get('pageId') if binding.get('pageId') else
                  normalized_name(binding.get('screen')) in {normalized_name(x) for x in [p.get('name'),*p.get('aliases',[])]})]
    if len(candidates)!=1:
        raise ValueError('Stable page identity missing or ambiguous')
    page=candidates[0]
    events=[e for e in page.get('events',[]) if (e['eventId']==binding.get('eventId') if binding.get('eventId') else any(binding.get('id') == alias or str(binding.get('id') or '').endswith('.'+alias) for alias in e.get('aliases',[])))]
    if len(events)!=1:
        raise ValueError('Stable event identity missing or ambiguous')
    return page,events[0]


def framework2_actions(screens_manifest):
    navigation = screens_manifest.get('interactionNavigation') or {}
    actions = navigation.get('actions') if isinstance(navigation, dict) else None
    if isinstance(actions, list) and actions:
        return [action for action in actions if isinstance(action, dict)]
    return [
        action for page in screens_manifest.get('screens', []) for action in page.get('navigationActions', [])
        if isinstance(action, dict)
    ]


def _matches_shared_intent(action, selector, startup_id):
    if selector.get('refreshRole') and action.get('refreshRole') != selector['refreshRole']:
        return False
    if selector.get('kycSubmitStage') and action.get('kycSubmitStage') != selector['kycSubmitStage']:
        return False
    if selector.get('entryAction') and action['id'] != startup_id:
        return False
    if selector.get('authenticationRole') and selector['authenticationRole'] != action.get('authenticationRole'):
        return False
    if selector.get('eventTypes') and action.get('eventType') not in selector['eventTypes']:
        return False
    if selector.get('execution') and action.get('execution') != selector['execution']:
        return False
    if selector.get('contentRole') and (
        action.get('contentRole') != selector['contentRole'] or not action.get('contentEvidence')
    ):
        return False
    target_types = {target.get('type') for target in action.get('targets', [])}
    if not set(selector.get('targetTypes', ())).issubset(target_types):
        return False
    if selector.get('stayOnPage') and any(
        target.get('type') == 'page' and target.get('screen') != action.get('screen')
        for target in action.get('targets', [])
    ):
        return False
    description = ' '.join(str(action.get(field) or '') for field in ('response', 'guard'))
    return (all(re.search(pattern, description, re.IGNORECASE) for pattern in selector.get('intentPatterns', ()))
            and not any(re.search(pattern, description, re.IGNORECASE)
                        for pattern in selector.get('excludePatterns', ())))


OTP_SOURCE_TYPES = {
    'state.otpScene': {'String', 'String?'},  # Unknown until the phone result reaches the OTP entry.
    'state.otpChannel': {'String'},
    'state.otpCode': {'String'},
}


def resolve_shared_business_bindings(screens_manifest, contract, api_manifest, resource, overrides=()):
    """Match production interaction evidence, then verify the UI and SDK contract."""
    from collections import Counter

    rules = {rule['actionKey']: rule for rule in resource['rules']}
    selectors = {key: rule['match'] for key, rule in rules.items() if 'match' in rule}
    startup_id = startup_interaction_id(screens_manifest.get('interactionNavigation') or {})
    origins = Counter(api.get('originUri') for api in (api_manifest or {}).get('apis', []))
    indexed_apis = {api.get('originUri'): api for api in (api_manifest or {}).get('apis', [])}
    actions = {}
    for action in framework2_actions(screens_manifest):
        if (not action.get('kycExit') and action.get('mode') != 'ui-walkthrough'
                and action.get('definitionStatus') != 'out_of_scope'):
            actions.setdefault(action['id'], []).append(action)
    mappings = {}
    unresolved = []
    for override in overrides:
        if not isinstance(override, dict) or not all(
            isinstance(override.get(field), str) and override[field].strip() for field in ('interactionId', 'actionKey')
        ):
            unresolved.append({'reason': 'Shared action override requires interactionId and actionKey'})
            continue
        interaction = override['interactionId']
        if interaction in mappings:
            unresolved.append({'interactionId': interaction, 'reason': 'Duplicate shared action override'})
            mappings[interaction] = None
        else:
            mappings[interaction] = override
    bindings = []
    for interaction in dict.fromkeys([*actions, *mappings]):
        candidates = actions.get(interaction, [])
        override = mappings.get(interaction, {})
        if override is None:
            continue
        key = override.get('actionKey')
        if key is None:
            has_authentication_role = any(action.get('authenticationRole') for action in candidates)
            matches = {rule_key for rule_key, selector in selectors.items()
                       if (not has_authentication_role or selector.get('authenticationRole'))
                       and all(_matches_shared_intent(action, selector, startup_id) for action in candidates)}
            if len(matches) != 1:
                if matches or any(action.get('requiresBusinessWiring') for action in candidates):
                    unresolved.append({'interactionId': interaction, 'candidateRules': sorted(matches),
                                       'reason': 'Multiple shared rules match the interaction' if matches
                                       else 'No shared rule matches the interaction evidence'})
                continue
            key = next(iter(matches))
        try:
            rule = rules.get(key)
            if not candidates or not rule:
                raise ValueError('Shared action is unknown, ambiguous or outside the production interaction scope')
            policy = rule.get('policy')
            if rule['status'] != 'api_defined' and policy not in {'kyc_exit', 'loan_application_gate'}:
                if rule['status'] == 'local_only':
                    continue
                raise ValueError('Shared action still needs a confirmed API or product rule')
            if screens_manifest.get('platform') != 'compose':
                if screens_manifest.get('flutterBusinessContract') or screens_manifest.get('nativeBusinessContract'):
                    raise ValueError('Matched shared rule awaits the platform business adapter')
                raise ValueError('Shared business adapters currently require a Compose UI contract')
            pages = (contract or {}).get('pages', [])
            event_from_override = override.get('uiEvent')
            events = [(page, event) for page in pages for event in page.get('events', [])
                      if event.get('interactionId') == interaction
                      and (not override.get('pageId') or page['pageId'] == override['pageId'])]
            if event_from_override:
                matching_pages = [page for page in pages if page['pageId'] == override.get('pageId')]
                if len(matching_pages) != 1:
                    raise ValueError('Explicit UI event needs an existing pageId')
                events = [(matching_pages[0], event_from_override)]
            if len(events) != 1:
                raise ValueError('Shared action requires one source-backed typed UI event')
            page, event = events[0]
            trigger_kinds = selectors.get(key, {}).get('triggerKinds', ())
            if not override and trigger_kinds and event.get('trigger', {}).get('kind') not in trigger_kinds:
                raise ValueError('UI trigger does not match the shared rule')
            if key == 'auth.otp.send' and not override:
                sources = event.get('sources', {})
                if any(sources.get(name, {}).get('type') not in OTP_SOURCE_TYPES[name]
                       for name in ('state.otpScene', 'state.otpChannel')):
                    raise ValueError('OTP delivery needs typed scene and channel sources')
            steps = copy.deepcopy(rule.get('steps', []))
            if policy == 'otp_authentication_profile':
                steps = [dict(step, otpScene=scene)
                         for scene, branch in rule['branches'].items()
                         for step in copy.deepcopy(rules[branch]['steps'])[:-1]]
                steps.extend(copy.deepcopy(rules[rule['branches']['login']]['steps'][-1:]))
            if key == 'auth.otp.login' or policy == 'otp_authentication_profile':
                login = next(step for step in steps if step['originUri'] == '/security/loginBySmsCode')
                for mapping in ({'target': 'country', 'source': 'localConfig.countryDialCode'},
                                {'target': 'deviceId', 'source': 'device.androidId'}):
                    if any(field.get('path') == mapping['target']
                           for field in indexed_apis.get('/security/loginBySmsCode', {}).get('requestFields', [])):
                        login['requestMapping'].append(mapping)
            required_origins = {step['originUri'] for step in steps}
            if policy == 'loan_application_gate':
                required_origins.add('/user/getUserFullInfo')
            for origin in sorted(required_origins):
                if origins[origin] != 1:
                    raise ValueError(f'Shared rule requires a unique SDK originUri: {origin}')
            if policy in {'authentication_profile', 'otp_authentication_profile', 'loan_application_gate'}:
                profile = indexed_apis['/user/getUserFullInfo']
                if not any(field.get('path') == 'rewrite' and field.get('type') == 'String'
                           for field in profile.get('responseFields', [])):
                    raise ValueError('User profile SDK response needs a String rewrite field')
            if rule.get('executionMode') == 'unspecified':
                raise ValueError('Shared rule needs a confirmed multi-interface execution policy')
            variants = [action.get('actionParameters') or {} for action in candidates]
            params = dict(variants[0], **(override.get('actionParameters') or {}))
            if any(dict(variant, **(override.get('actionParameters') or {})) != params for variant in variants):
                raise ValueError('Shared action parameters differ across source contexts')
            otp_device_source = params.get('deviceIdSource', 'device.androidId')
            if key == 'auth.otp.send' and otp_device_source not in ('device.androidId', 'device.globalUniqueId'):
                raise ValueError('OTP deviceIdSource must be Android ID or the configured global device ID')
            for step in steps:
                for mapping in step['requestMapping']:
                    value = mapping['source']
                    if key == 'auth.otp.send' and mapping['target'] == 'deviceId':
                        mapping['source'] = otp_device_source
                    elif value == 'sourceEvent.scene':
                        scene = params.get('scene')
                        if scene in {'login', 'register'}:
                            mapping['source'] = f"constant('{scene}')"
                        elif key == 'auth.otp.send':
                            mapping['source'] = 'state.otpScene'
                        else:
                            raise ValueError('OTP send requires an explicit login or register scene')
                    elif key == 'auth.otp.send' and mapping['target'] == 'smsType':
                        # The document's initial channel initializes the form state.
                        # Read the actual state again for every resend and switch.
                        mapping['source'] = 'state.otpChannel'
                    elif value == 'route.mobile 或 flow.mobile':
                        options = [name for name in ('route.mobile', 'flow.mobile', 'state.mobile')
                                   if name in event.get('sources', {})]
                        if options:
                            mapping['source'] = options[0]
                        elif key == 'auth.otp.send' or policy == 'otp_authentication_profile':
                            # Leave the semantic source visible to the typed adapter repair and audit.
                            mapping['source'] = 'state.mobile'
                        else:
                            raise ValueError('OTP action needs a declared route.mobile or flow.mobile source')
                    elif value == 'device.androidId 或 device.globalUniqueId':
                        mapping['source'] = 'device.androidId'
                    elif value == 'localConfig.countryDialCode':
                        country = (screens_manifest.get('localConfig') or {}).get('countryDialCode')
                        if not isinstance(country, str) or not re.fullmatch(r'[1-9][0-9]{0,2}', country):
                            raise ValueError('Shared action requires a confirmed localConfig.countryDialCode')
            binding = {'id': interaction, 'interactionId': interaction, 'pageId': page['pageId'],
                       'eventId': event['eventId'], 'action': key, 'actionKey': key,
                       'policy': policy, 'steps': steps, 'executionMode': rule.get('executionMode', 'single'),
                       'success': {'rawSuccess': rule.get('success', ''), 'rawFailure': rule.get('failure', '')}}
            if key == 'auth.otp.send':
                ttl = params.get('anonymousTokenTtlSeconds')
                if ttl is not None:
                    if type(ttl) is not int or not 0 < ttl <= 2**63 - 1:
                        raise ValueError('anonymousTokenTtlSeconds must be a positive integer')
                    binding['anonymousTokenTtlSeconds'] = ttl
                for step in steps:
                    if step['originUri'] != '/security/getSmsCode':
                        continue
                    fields = indexed_apis[step['originUri']].get('requestFields', [])
                    if not any(field.get('path') == 'smsHashCode' and field.get('type') == 'String'
                               for field in fields):
                        step['requestMapping'] = [mapping for mapping in step['requestMapping']
                                                  if mapping['target'] != 'smsHashCode']
            if policy == 'mobile_registration_check':
                sources = event.get('sources', {})
                if 'state.mobile' not in sources:
                    candidates = [name for name, spec in sources.items()
                                  if name.startswith('state.') and spec.get('type') == 'String']
                    mobile = event.get('sourceRoles', {}).get('mobile')
                    if mobile is None and len(candidates) == 1:
                        mobile = candidates[0]
                    if mobile not in candidates:
                        raise ValueError('Phone confirmation needs a unique typed mobile value')
                    binding['sourceAliases'] = {'state.mobile': mobile}
            if policy == 'app_version_check':
                binding['timeoutMs'] = rules['app.startup']['maxSplashWaitMs']
            if policy == 'kyc_profile_load':
                binding['profileFields'] = list(dict.fromkeys(
                    field for candidate in candidates for field in candidate.get('contentEvidence', [])
                ))
                binding['kycCacheOnly'] = all(candidate.get('kycCacheOnly') for candidate in candidates)
                binding['kycAppId'] = screens_manifest.get('appid') or (api_manifest or {}).get('appid') or ''
                if params.get('kycResponseFields'):
                    binding['kycResponseFields'] = params['kycResponseFields']
            if policy == 'kyc_submit':
                from .kyc_bindings import country_field_targets, request_projection
                stages = {candidate.get('kycSubmitStage') for candidate in candidates}
                if len(stages) != 1 or not (stage := next(iter(stages))):
                    raise ValueError('KYC submission requires a confirmed form stage')
                fields = list(dict.fromkeys(field for candidate in candidates for field in candidate.get('kycFields', [])))
                first_step = steps[0]
                appid = screens_manifest.get('appid') or (api_manifest or {}).get('appid') or ''
                first_step['kycRequest'] = request_projection(
                    indexed_apis[first_step['originUri']], stage, fields, params.get('kycRequestFields'),
                    country_fields=country_field_targets(appid, resource))
            if policy == 'personal_profile_load':
                fields = {candidate.get('profileGreetingField') for candidate in candidates}
                if len(fields) != 1:
                    raise ValueError('Personal profile greeting fields differ across source contexts')
                if field := next(iter(fields)):
                    binding['profileGreetingField'] = _identifier(field)
                masks = [candidate.get('profilePhoneMask') for candidate in candidates]
                if any(mask != masks[0] for mask in masks):
                    raise ValueError('Personal profile mask differs across source contexts')
                if masks[0] is not None:
                    mask = masks[0]
                    if not isinstance(mask, dict):
                        raise ValueError('Invalid structured personal profile phone mask')
                    prefix, groups = mask.get('visiblePrefixDigits'), mask.get('groups')
                    if (type(prefix) is not int or not 0 <= prefix <= 6
                            or not isinstance(groups, list) or not 1 <= len(groups) <= 6
                            or any(type(group) is not int or not 1 <= group <= 8 for group in groups)
                            or any(not isinstance(mask.get(key, ''), str) or not re.fullmatch(r'[0-9]{0,4}', mask.get(key, ''))
                                   for key in ('dialCode', 'localTrunkPrefix'))):
                        raise ValueError('Invalid structured personal profile phone mask')
                    binding['profilePhoneMask'] = mask
            if policy == 'page_refresh':
                binding['refreshRole'] = rule['match']['refreshRole']
                binding['refreshFields'] = rule['refreshFields']
            if policy == 'otp_authentication_profile':
                binding['executionMode'] = 'sequential'
            if key == 'auth.otp.send':
                if event.get('trigger', {}).get('kind') == 'onLoad' or any(
                    action.get('entryDelivery') is True for action in candidates
                ):
                    binding['entryDeliveryRequired'] = True
            if steps:
                first = steps[0]['originUri']
                binding['selectedApi'] = '/security/getSmsCode' if key == 'auth.otp.send' else first
                if policy == 'authentication_profile':
                    binding['selectedApi'] = steps[-2]['originUri']
            if event_from_override:
                binding['uiEvent'] = event
            bindings.append(binding)
        except (KeyError, TypeError, ValueError) as error:
            unresolved.append({'interactionId': interaction, 'actionKey': key, 'reason': str(error)})
    return bindings, unresolved


def prepare_framework2_bindings(screens_manifest, contract, bindings):
    """Resolve by upstream action ID and source owner, without requiring text hints."""
    contract = copy.deepcopy(contract)
    navigation = screens_manifest.get('interactionNavigation') or {}
    if not isinstance(navigation, dict):
        navigation = {}
    owners = {item['id']: {owner.get('pageId') for owner in item.get('owners', [])}
              for item in navigation.get('components', []) if isinstance(item, dict) and item.get('id')}
    prepared = copy.deepcopy(bindings)
    actions = framework2_actions(screens_manifest)
    for binding in prepared:
        interaction = binding.get('interactionId')
        if not interaction:
            continue
        binding.setdefault('id', interaction)
        try:
            screens = {page for action in actions if action.get('id') == interaction
                       and action.get('mode') != 'ui-walkthrough'
                       and action.get('definitionStatus') != 'out_of_scope'
                       for page in owners.get(action.get('screen'), {action.get('screen')}) if page}
            if not screens:
                raise ValueError('Interaction ID is absent or outside production wiring scope')
            if sum(item.get('interactionId') == interaction for item in prepared) != 1:
                raise ValueError('Multiple API bindings for the interaction; declare an ordered steps chain')
            if contract is None:
                if screens_manifest.get('platform') not in {'android', 'flutter'}:
                    raise ValueError('Structured Compose wiring requires a typed UI binding contract')
                if not binding.get('screen') and len(screens) == 1:
                    binding['screen'] = next(iter(screens))
                if binding.get('screen') not in screens or binding.get('uiEvent'):
                    raise ValueError('Native platform binding requires one confirmed source screen and a supported native adapter')
                binding.pop('uiContractIssue', None)
                continue
            if 'uiEvent' in binding:
                event = copy.deepcopy(binding['uiEvent'])
                page_id = binding.get('pageId')
                pages = [p for p in contract.get('pages', []) if p.get('pageId') == page_id]
                if (len(pages) != 1 or not isinstance(event, dict)
                        or not isinstance(event.get('eventId'), str)
                        or not re.fullmatch(r'[A-Za-z0-9_.:-]+', event['eventId'])
                        or event.get('interactionId', interaction) != interaction
                        or binding.get('eventId', event['eventId']) != event['eventId']):
                    raise ValueError('Explicit UI event needs matching event ID and a stable pageId')
                page = pages[0]
                if not screens.intersection([page.get('name'), *page.get('aliases', [])]):
                    raise ValueError('UI event page is not the source owner of this interaction')
                event['interactionId'] = interaction
                existing = [(p, e) for p in contract.get('pages', []) for e in p.get('events', [])
                            if e.get('eventId') == event['eventId'] or e.get('interactionId') == interaction]
                if existing and (len(existing) != 1 or existing[0][0] != page
                                 or dict(existing[0][1], interactionId=existing[0][1].get('interactionId', interaction)) != event):
                    raise ValueError('Explicit UI event conflicts with the published source contract')
                if existing:
                    existing[0][1]['interactionId'] = interaction
                else:
                    page.setdefault('events', []).append(event)
            elif binding.get('pageId') and binding.get('eventId'):
                candidates = [(p, e) for p in contract.get('pages', []) if p.get('pageId') == binding['pageId']
                              for e in p.get('events', []) if e.get('eventId') == binding['eventId']]
                if len(candidates) == 1:
                    page, event = candidates[0]
                    if (event.get('interactionId') not in {None, interaction}
                            or not screens.intersection([page.get('name'), *page.get('aliases', [])])):
                        raise ValueError('Supplied pageId/eventId conflicts with the interaction owner')
                    event['interactionId'] = interaction
            page, event = resolve_contract_binding(contract, binding)
            aliases = [page.get('name'), *page.get('aliases', [])]
            if not screens.intersection(aliases):
                raise ValueError('Typed UI event does not belong to the interaction source')
            binding.update(pageId=page['pageId'], eventId=event['eventId'],
                           screen=next((item for item in aliases if item in screens), page['name']))
            binding.pop('uiContractIssue', None)
            steps = binding.get('steps') or []
            if not binding.get('selectedApi') and steps and isinstance(steps[0], dict):
                binding['selectedApi'] = steps[0].get('originUri')
        except (KeyError, TypeError, ValueError) as error:
            binding['uiContractIssue'] = str(error)
    return contract, prepared


def observe_permission_reading_position(body, model):
    """Subscribe to the scroll-end result even while the consent action is disabled."""
    from .compose_utils import _compose_vm_close, _compose_vm_mask

    mask = _compose_vm_mask(body)
    callbacks = re.finditer(
        r'\bSideEffect\s*\{\s*' + re.escape(model)
        + r'\.(\w+)\(\s*(\w+)\s*,\s*(\w+)\s*\)\s*;?\s*\}', mask)
    replacements = []
    for callback in callbacks:
        revision, at_end = callback[2], callback[3]
        declaration = re.search(
            r'\bval\s+' + re.escape(at_end)
            + r'\s+by\s+(?:remember\s*\([^{}\n]*\)\s*\{\s*)?derivedStateOf\s*\{',
            mask[:callback.start()],
        )
        if not declaration:
            continue
        state = mask[declaration.end():_compose_vm_close(mask, declaration.end() - 1)]
        if re.search(r'\.\s*(?:canScrollForward|maxValue)\b', state):
            replacements.append((callback.start(), f'LaunchedEffect({revision}, {at_end})'))
    for offset, effect in reversed(replacements):
        body = body[:offset] + effect + body[offset + len('SideEffect'):]
    return body


def wire_dependent_option_catalogs(project, screens_manifest, contract, *, platform='compose', apply=True):
    if platform == 'flutter':
        from .flutter_local_catalogs import wire_flutter_local_catalogs
        return wire_flutter_local_catalogs(project, screens_manifest, apply=apply)
    from .local_option_catalogs import NATIVE_KYC_MANIFEST, verify_native_kyc_catalog
    if NATIVE_KYC_MANIFEST in screens_manifest:
        return verify_native_kyc_catalog(project, screens_manifest)
    from .local_option_catalogs import wire_dependent_option_catalogs as wire_catalogs
    return wire_catalogs(project, screens_manifest, contract, validate_page_source=validate_page_source, apply=apply)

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
            report['renderEvidence'] = item['renderEvidence']
            item['report']=report
            groups.setdefault(page['pageId'],[]).append(item)
        except (ValueError,KeyError,TypeError) as error:
            report['reason']=str(error)
            if evidence := getattr(error, 'evidence', None):
                report['renderEvidence'] = [evidence]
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
            assigned_members = set()
            for item in items:
                op=item.get('operation')
                if not op:continue
                if op['member'] in assigned_members:
                    raise ValueError('Distinct bindings need distinct model operation members')
                assigned_members.add(op['member'])
                owned='// UI_BINDING_OPERATION '+item['event']['eventId']
                local='operation_'+hashlib.sha256(item['event']['eventId'].encode()).hexdigest()[:12]
                expression=op['expression']
                dispatch = f'{variable}.awaitBinding({literal(item["binding"]["id"])})'
                otp_error_source = (Path(project) / 'app/src/main/java'
                                    / Path(*package.split('.')) / 'authdata/OtpRegistrationScene.kt')
                if (item['binding'].get('actionKey') == 'auth.otp.send' and otp_error_source.is_file()
                        and 'class OtpDeliveryRejected(' in otp_error_source.read_text(encoding='utf-8')):
                    dispatch = (f'try {{\n                {dispatch}\n'
                                f'            }} catch (failure: Exception) {{\n'
                                f'                val message = failure.bindingResponseMessage()?.takeIf {{ it.isNotBlank() }}\n'
                                f'                    ?: throw failure\n'
                                f'                throw {package}.authdata.OtpDeliveryRejected(message)\n'
                                f'            }}')
                if op.get('otpRejectedType'):
                    dispatch = (f'try {{\n                {dispatch}\n'
                                f'            }} catch (_: BindingOtpRejectedException) {{\n'
                                f'                throw {op["otpRejectedType"]}()\n            }}')
                operation_declarations.append(f'    DisposableEffect({model}, {variable}) {{\n'
                    f'        {owned}\n        val {local}: suspend () -> {op["resultType"]} = {{\n'
                    f'            val result = {dispatch}\n'
                    f'            {expression}\n        }}\n'
                    f'        {model}.{op["member"]} = {local}\n'
                    f'        onDispose {{ if ({model}.{op["member"]} === {local}) {model}.{op["member"]} = null }}\n    }}\n')
            declaration=declaration.replace('    '+end_marker,'\n'.join(operation_declarations)+'    '+end_marker)
            body=code[function['open']+1:function['end']]
            if any(item['binding'].get('policy') == 'permission_notice_load' for item in items):
                body=observe_permission_reading_position(body, model)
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
                        lifecycle = item['binding'].get('policy') in {'app_version_check', 'permission_notice_load',
                                                                      'kyc_profile_load', 'personal_profile_load',
                                                                      'home_profile_load'}
                        local_start = f'{model}.{method}(); ' if lifecycle else ''
                        body=re.sub(pattern,lambda _: '{ '+local_start+owned+'\n        '+call+' }',body)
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
            if '.primaryFieldValue(' in declaration:
                code=add_kotlin_import(code,f'import {package}.integration.api.primaryFieldValue')
            if 'bindingMaskPhone(' in declaration:
                code=add_kotlin_import(code,f'import {package}.integration.api.bindingMaskPhone')
            if '.bindingResponseMessage(' in declaration:
                code=add_kotlin_import(code,f'import {package}.integration.api.bindingResponseMessage')
            if 'catch (_: BindingOtpRejectedException)' in declaration:
                code=add_kotlin_import(code, f'import {package}.integration.api.BindingOtpRejectedException')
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
For mobile registration checks, return the SDK Boolean registerFlag and carry it to the OTP
destination: true means registered and selects login; false means unregistered and selects registration. For OTP, derive
state.otpScene from that confirmed registration state and state.otpChannel from the actual
channel selection. Never default an unknown registration state to registration or login.
Keep one source of truth for OTP operations after wiring. Do not assign null host callbacks over
working page adapters. Use the same cooldown and in-flight gating for channel switching and
Resend, in both the control and handler. After the gate opens, update the actual request source
and await delivery immediately. Do not display any locally generated OTP delivery Toast.
For kyc_profile_load, use a typed SDK response converter that returns a sparse Map<String, String>
keyed only by the binding's profileFields. Map fields by declared form meaning and verified SDK
response structure, including nested work fields and ordered contacts where their identity is
confirmed. For Protobuf, use the exact generated response class and explicit schema getters;
respect field presence so absent values are omitted. Preserve enum values here; the model
resolves labels from its country catalog.
Omit missing/unconfirmed fields, preserve edited or cleared fields, and report ambiguous mappings.
The OTP delivery adapter returns Unit with source=completed and handles failures separately.
Never invent a consent choice, default userAutoApply=true, paymentId/orderId
identity equivalence, credentials, successful authentication or business outcomes.
Use cooldown and pagination policies only when the current application's requirements explicitly
confirm them. When an SDK acknowledgement has no matching scalar field, declare acknowledgement=true
and successValue={kind:"member",member:actual typed model/config property} on the response argument
only when that value is backed by the current application contract.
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
        from .app_binding_code_generator import binding_step_items, selected_origin_uri
        selected_pages={b.get('pageId') for b in bindings}
        selected_events={b.get('eventId') for b in bindings}
        origins={selected_origin_uri(b) for b in bindings}
        origins.update(step.get('originUri') for binding in bindings for _, step in binding_step_items(binding))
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
            report.update(pageId=page['pageId'], eventId=event['eventId'], interactionId=event.get('interactionId'))
            covered.add((page['pageId'], event['eventId']))
            item = plan_event(project, page, event, binding, kotlin_slot_method_name(binding), api_manifest)
            report['renderEvidence'] = item['renderEvidence']
            code = item['path'].read_text()
            start = code.index('// UI_BINDING_GENERATED_BEGIN '+page['pageId'])
            end = code.index('// UI_BINDING_GENERATED_END '+page['pageId'], start)
            declaration = code[start:end]
            if item.get('operation'):
                op=item['operation']
                local='operation_'+hashlib.sha256(event['eventId'].encode()).hexdigest()[:12]
                expected=[f'// UI_BINDING_OPERATION {event["eventId"]}',
                          f'uiBindings_{hashlib.sha256(page["pageId"].encode()).hexdigest()[:16]}.awaitBinding({json.dumps(binding["id"])})',
                          op['expression'],f'{page["source"]["modelParameter"]}.{op["member"]} = {local}',
                          f'onDispose {{ if ({page["source"]["modelParameter"]}.{op["member"]} === {local}) {page["source"]["modelParameter"]}.{op["member"]} = null }}']
                if op.get('otpRejectedType'):
                    expected.extend(['catch (_: BindingOtpRejectedException)', f'throw {op["otpRejectedType"]}()'])
                if any(value not in declaration for value in expected):
                    raise ValueError('Awaited operation adapter is missing or changed')
                assignments = re.findall(r'(?m)^\s*' + re.escape(page['source']['modelParameter'] + '.' + op['member'])
                                         + r'\s*=\s*operation_\w+\s*$', declaration)
                if len(assignments) != 1:
                    raise ValueError('Model operation has multiple bindings')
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
                dispatch_offset = start + declaration.index(expected[1])
                dispatch_line = code.count('\n', 0, dispatch_offset) + 1
                report['realCallLocations'] = [f"{item['path']}:{dispatch_line}"]
                if op.get('entryMethod'):
                    report['checks']['entryLifecycle'] = True
                if op.get('otpRejectedType'):
                    report['checks']['explicitOtpRejection'] = True
                continue
            marker = '// UI_BINDING_TRIGGER '+event['eventId']
            tag = hashlib.sha256(page['pageId'].encode()).hexdigest()[:16]
            dispatch = 'uiBindings_'+tag+'.'+item['slotMethod']+'()'
            pattern = r'\s*(?:'+re.escape(page['source']['modelParameter'])+r'\.\w+\(value\);\s*)?'+re.escape(dispatch)
            marker_offset = code.find(marker)
            tail_offset = marker_offset + len(marker)
            matched_dispatch = re.match(pattern, code[tail_offset:]) if marker_offset >= 0 else None
            if code.count(marker) != 1 or not matched_dispatch:
                raise ValueError('Generated event dispatcher is missing or changed')
            if binding.get('policy') in {'app_version_check', 'permission_notice_load', 'personal_profile_load'} and not re.search(
                    rf'\b{re.escape(page["source"]["modelParameter"])}\.{re.escape(event["trigger"]["method"])}\(\);\s*$',
                    code.split(marker, 1)[0]):
                raise ValueError('Lifecycle dispatch must follow the original local callback')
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
            dispatch_offset = tail_offset + matched_dispatch.end() - len(dispatch)
            dispatch_line = code.count('\n', 0, dispatch_offset) + 1
            report['realCallLocations'] = [f"{item['path']}:{dispatch_line}"]
        except (ValueError, KeyError, TypeError) as error:
            report['reason'] = str(error)
            if evidence := getattr(error, 'evidence', None):
                report['renderEvidence'] = [evidence]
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


def _guarded_prototype_calls(mask, symbol, declaration):
    from .compose_utils import _compose_vm_close

    calls = [match for match in re.finditer(r'\b' + re.escape(symbol) + r'\s*\(', mask)
             if match.start() != declaration]
    for call in calls:
        if not re.search(r'\bif\s*\(\s*!\s*$', mask[:call.start()]):
            return False
        args_end = _compose_vm_close(mask, call.end() - 1)
        block = re.match(r'\s*\)\s*\{', mask[args_end + 1:])
        if not block:
            return False
        opening = args_end + block.end()
        branch = mask[opening + 1:_compose_vm_close(mask, opening)]
        if not re.fullmatch(r'(?s)\s*\S.*?[;\n]\s*return(?:[ \t]+null)?\s*;?\s*', branch):
            return False
    return bool(calls)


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
            if 'guardedContinuation' in point and type(point['guardedContinuation']) is not bool:
                raise ValueError('Invalid prototype continuation guard flag')
            seen.add(point_id)
            valid.append(point)
        except (ValueError, KeyError, TypeError, AttributeError) as error:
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


def startup_interaction_id(navigation):
    start = navigation.get('start_screen')
    entry = navigation.get('entryActionId')
    candidates = {action['id'] for action in navigation.get('actions', [])
                  if start and action.get('screen') == start and action.get('id')
                  and action.get('mode') != 'ui-walkthrough'
                  and action.get('definitionStatus') != 'out_of_scope'
                  and (action['id'] == entry if entry else action.get('eventType') == 'launch')
                  and any(target.get('type') == 'page' and target.get('screen') not in {None, start}
                          for target in action.get('targets', []))}
    return next(iter(candidates)) if len(candidates) == 1 else None


def _restore_kotlin_startup(code, mask, symbol, opening, simulated, wait_ms):
    """Keep the existing local route for the known optional host-check shape."""
    branch = re.compile(
        r'if\s*\(\s*!\s*' + re.escape(symbol) + r'\s*\(\s*\)\s*\)\s*'
        r'\{\s*\w+\(\s*\)\s*;?\s*return\s*;?\s*\}\s*'
        r'val\s+(\w+)\s*=\s*\w+\s*'
        r'if\s*\(\s*\1\s*==\s*null\s*\)\s*'
        r'\{\s*(\w+)\(\s*\)\s*;?\s*return\s*;?\s*\}'
        r'\s*viewModelScope\.launch\s*\{\s*try\s*\{\s*'
    )
    matches = list(branch.finditer(mask))
    if len(matches) != 1 or len(re.findall(r'\b' + re.escape(symbol) + r'\s*\(', mask)) != 2:
        return None
    check, fallback = matches[0].groups()
    if not re.search(r'\bfun\s+' + re.escape(fallback) + r'\s*\(\s*\)\s*\{\s*[^}\s]', mask):
        return None
    result_call = re.match(r'onStartupResult\(\s*(' + re.escape(check) + r'\(\w+\))\s*\)',
                           mask[matches[0].end():])
    if result_call:
        offset = matches[0].end()
        indent = ' ' * (offset - code.rfind('\n', 0, offset) - 1)
        if '\n' not in code[:offset] or code[offset - len(indent):offset] != indent:
            return None
        replacement = (f'val checkedStartup = kotlinx.coroutines.withTimeoutOrNull({wait_ms}L) {{ {result_call[1]} }}\n'
                       f'{indent}if (checkedStartup == null) {fallback}() else onStartupResult(checkedStartup)')
        start, stop = offset, offset + result_call.end()
    elif re.match(r'val checkedStartup = kotlinx\.coroutines\.withTimeoutOrNull\(' + str(wait_ms)
                  + r'L\) \{ ' + re.escape(check) + r'\(\w+\) \}\s*if \(checkedStartup == null\) '
                  + re.escape(fallback) + r'\(\) else onStartupResult\(checkedStartup\)',
                  mask[matches[0].end():]):
        return code if simulated[1] == 'true' else None
    else:
        return None
    guard_start, guard_stop = (opening + 1 + i for i in simulated.span(1))
    if start > guard_start:
        code = code[:start] + replacement + code[stop:]
        return code[:guard_start] + 'true' + code[guard_stop:]
    code = code[:guard_start] + 'true' + code[guard_stop:]
    return code[:start] + replacement + code[stop:]


def permission_notice_continuation_ids(actions, contract):
    """Select standalone notice transitions with a typed platform result and one destination."""
    notice_screens = {action['screen'] for action in actions if action.get('contentRole') == 'permission_notice'}
    permission_events = {
        event.get('interactionId')
        for page in (contract or {}).get('pages', []) for event in page.get('events', [])
        if event.get('trigger', {}).get('kind') == 'callback'
        and any(argument.get('source') == 'permissionDecision'
                for result in event.get('success', {}).get('actions', [])
                for argument in result.get('arguments', []))
    }
    return {
        action['id'] for action in actions
        if action.get('id') in permission_events and action.get('screen') in notice_screens
        and not action.get('platformPermission')
        and action.get('execution') == 'host_callback' and action.get('actionKind') == 'navigate'
        and action.get('mode') != 'ui-walkthrough' and action.get('definitionStatus') != 'out_of_scope'
        and len({target['screen'] for target in action.get('targets', []) if target.get('type') == 'page'}) == 1
        and all(target.get('type') == 'page' for target in action.get('targets', []))
    }


def mark_framework2_placeholders(project, language, namespace, points, actions, bindings, *,
                                 resolved_interactions=(), apply=True, guarded_wiring=False,
                                 startup_id=None, startup_wait_ms=2000, permission_notice_continuations=()):
    """Disable guarded prototype continuations and identify unresolved source hooks."""
    from .compose_utils import _compose_vm_mask, _compose_vm_close

    changes, entries, detached = set(), {}, {}
    for point in points:
        source = point['source']
        interaction, kind = point['interactionId'], point['kind']
        symbol, relative = source['symbol'], source['path']
        try:
            path = _source_path(project, relative, ('.kt', '.java', '.dart'))
            code = path.read_text(encoding='utf-8')
            marker = re.compile(r'(?m)^([ \t]*)//\s*@builder2-wiring\s+'
                                + re.escape(f'{interaction} {kind} {symbol}') + r'[ \t]*$')
            matches = list(marker.finditer(code))
            if len(matches) != 1:
                continue
            match = matches[0]
            mask = _compose_vm_mask(code)
            declaration = re.match(r'\s*(?:\w+\s+)+(' + re.escape(symbol) + r')\s*\(', mask[match.end():])
            if not declaration:
                continue
            args = _compose_vm_close(mask, match.end() + declaration.end() - 1)
            brace = re.match(r'\s*(?::\s*(?:Boolean|Unit)\s*)?\{', mask[args + 1:])
            if not brace:
                continue
            opening = args + brace.end()
            closing = _compose_vm_close(mask, opening)
            body = mask[opening + 1:closing]
            key = (interaction, relative, symbol)
            if point.get('guardedContinuation'):
                simulated = re.fullmatch(r'\s*return\s+(true|false)\s*;?\s*', body)
                if not simulated or not _guarded_prototype_calls(mask, symbol, match.end() + declaration.start(1)):
                    continue
                if kind == 'permission' and interaction in permission_notice_continuations:
                    # This guard authorizes the existing local route when no precise platform
                    # permission was supplied. It does not call the permission result receiver.
                    pending = f'{match[1]}// @integration2-pending {interaction} {kind} {symbol}\n'
                    if apply:
                        start, end = simulated.span(1)
                        updated = code[:opening + 1 + start] + 'true' + code[opening + 1 + end:]
                        if code[:match.start()].endswith(pending):
                            updated = updated[:match.start() - len(pending)] + updated[match.start():]
                        if updated != code:
                            path.write_text(updated, encoding='utf-8')
                            changes.add(str(path))
                    if apply or simulated[1] == 'true':
                        entries[key] = 'local_permission_continuation'
                        continue
                if interaction == startup_id and kind == 'business' and path.suffix == '.kt':
                    startup_code = _restore_kotlin_startup(code, mask, symbol, opening, simulated, startup_wait_ms)
                    if startup_code is not None and (apply or startup_code == code):
                        if apply and startup_code != code:
                            path.write_text(startup_code, encoding='utf-8')
                            changes.add(str(path))
                        entries[key] = 'startup_fallback'
                        continue
                if simulated[1] == 'true':
                    if not apply:
                        entries[key] = 'active_prototype_simulation'
                        continue
                    start, end = simulated.span(1)
                    code = code[:opening + 1 + start] + 'false' + code[opening + 1 + end:]
                implementation = 'guarded_unavailable'
            else:
                placeholder = (re.fullmatch(r'\s*return\s+true\s*;?\s*', body)
                               if kind == 'validation' else not body.strip())
                if not placeholder:
                    continue
                implementation = 'empty_implementation_retained'
            label = f'{match[1]}// @integration2-pending {interaction} {kind} {symbol}'
            has_label = code[:match.start()].endswith(label + '\n')
            if path.suffix == '.dart' and interaction in resolved_interactions:
                if has_label:
                    code = code[:match.start() - len(label) - 1] + code[match.start():]
            elif not has_label:
                code = code[:match.start()] + label + '\n' + code[match.start():]
            if apply and path.read_text(encoding='utf-8') != code:
                path.write_text(code, encoding='utf-8')
                changes.add(str(path))
            entries[key] = implementation
        except (OSError, ValueError):
            continue

    if guarded_wiring:
        return entries, detached, changes

    recorded = {point['interactionId'] for point in points}
    known = {action.get('id') for action in actions}
    missing = {action['id'] for action in actions if action.get('id')
               and action.get('definitionStatus') == 'needs_business_definition'}
    missing.update(binding['interactionId'] for binding in bindings if binding.get('interactionId') in known)
    for interaction in sorted(missing - recorded - set(resolved_interactions)):
        suffix = hashlib.sha256(interaction.encode()).hexdigest()[:16]
        symbol = 'pending_' + suffix
        if language == 'dart':
            relative = f'lib/integration/pending/{symbol}.dart'
            code = f'// @integration2-pending {json.dumps(interaction)}\nvoid {symbol}() {{}}\n'
        else:
            if not re.fullmatch(r'[A-Za-z_]\w*(?:\.[A-Za-z_]\w*)*', namespace):
                continue
            package = namespace + '.integration.pending'
            folder = 'app/src/main/java/' + package.replace('.', '/')
            if language == 'java':
                name = 'Pending_' + suffix
                relative = f'{folder}/{name}.java'
                code = (f'package {package};\n\n// @integration2-pending {json.dumps(interaction)}\n'
                        f'public final class {name} {{\n    public static void {symbol}() {{}}\n}}\n')
            else:
                relative = f'{folder}/{symbol}.kt'
                code = (f'package {package}\n\n// @integration2-pending {json.dumps(interaction)}\n'
                        f'fun {symbol}() {{}}\n')
        path = Path(project) / relative
        if not path.exists():
            if not apply:
                continue
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text(code, encoding='utf-8')
            changes.add(str(path))
        if path.read_text(encoding='utf-8') == code:
            detached[interaction] = {'path': relative, 'symbol': symbol}
    return entries, detached, changes


def api_wiring_summary(statistics, actions):
    """Count distinct interaction IDs and keep absent API adapters visible."""
    entries = statistics.get('items', [])
    classified = {'api', 'api_mapping'}
    expected = {item.get('interactionId') or item.get('bindingId') for item in entries
                if item.get('kind') in classified}
    expected.update(action['id'] for action in actions if action.get('id')
                    and action.get('requiresBusinessWiring')
                    and action.get('mode') != 'ui-walkthrough'
                    and action.get('definitionStatus') != 'out_of_scope'
                    and action.get('execution') not in {'local', 'system'})
    expected.discard(None)
    wired = {item.get('interactionId') or item.get('bindingId') for item in entries
             if item.get('kind') in classified and item.get('status') == 'wired'} & expected
    missing = sorted(expected - wired)
    anonymous_issues = sum(item.get('kind') in classified and item.get('status') == 'review'
                           and not (item.get('interactionId') or item.get('bindingId')) for item in entries)
    return {'status': 'unresolved' if missing or anonymous_issues else 'passed' if expected else 'not_applicable',
            'total': len(expected), 'wired': len(wired), 'unresolved': missing,
            'unidentifiedIssues': anonymous_issues}


def build_integration_wiring_statistics(project, plan, bindings, points, point_issues, navigation, repaired_points=(),
                                        *, placeholders=None, detached=None):
    """Keep observed SDK bindings and prototype replacements as distinct evidence."""
    verification = plan.get('uiBindingContractVerification') or plan.get('bindingWiringVerification') or {}
    evidence = {item['bindingId']: item for group in ('items', 'bindings', 'unresolved')
                for item in verification.get(group, []) if item.get('bindingId')}
    unresolved_ids = {item.get('bindingId') for item in verification.get('unresolved', [])}
    items = []
    validation = plan.get('validation', {})
    invalid = {item['bindingId']: item['reason'] for item in validation.get('manifest', validation).get('errors', [])}
    skipped = {item['id']: item['reason'] for item in plan.get('skippedBindings', []) if item.get('id')}
    from .app_binding_code_generator import is_local_business_binding
    for binding in bindings:
        binding_id = binding.get('id')
        audit = evidence.get(binding_id, {})
        entry = {'kind': 'business' if is_local_business_binding(binding) else 'api',
                 'bindingId': binding_id, 'screen': binding.get('screen')}
        entry.update({key: binding[key] for key in ('interactionId', 'pageId', 'eventId', 'actionKey') if binding.get(key)})
        entry['sdkOperations'] = list(dict.fromkeys(
            [step['originUri'] for group in ('steps', 'onErrorSteps') for step in binding.get(group, []) or []
             if isinstance(step, dict) and isinstance(step.get('originUri'), str)]
            or ([binding['selectedApi']] if isinstance(binding.get('selectedApi'), str) else [])))
        if ((audit.get('actualStatus') or audit.get('status')) == 'wired'
                and binding_id not in invalid and binding_id not in skipped and binding_id not in unresolved_ids):
            entry.update(status='wired')
            for key in ('slotMethod', 'realCallLocations', 'checks'):
                if audit.get(key):
                    entry[key] = audit[key]
        else:
            entry.update(status='review', reason=invalid.get(binding_id) or binding.get('uiContractIssue') or skipped.get(binding_id)
                         or audit.get('reason') or 'No verified SDK dispatch and result handling')
        items.append(entry)
    for issue in verification.get('unresolved', []):
        if not issue.get('bindingId'):
            items.append({'kind': 'api', 'status': 'review', 'eventId': issue.get('eventId'),
                          'pageId': issue.get('pageId'), 'reason': issue.get('reason') or 'Unresolved UI binding contract'})
    known_binding_ids = {item['bindingId'] for item in items if item.get('bindingId')}
    items.extend({
        'kind': 'api', 'status': 'wired', 'bindingId': item['bindingId'],
        'interactionId': item['interactionId'], 'actionKey': item['actionKey'],
        'screen': item.get('screen'), 'sdkOperations': list(item['apis']),
    } for item in evidence.values() if item.get('status') == 'wired'
        and item.get('bindingId') not in known_binding_ids
        and item.get('interactionId') and item.get('actionKey') and item.get('apis'))
    wired_binding_ids = {item['bindingId'] for item in items if item['status'] == 'wired'}
    verified_interactions = {binding.get('interactionId') for binding in bindings
                             if binding.get('interactionId') and binding.get('id') in wired_binding_ids}
    verified_interactions.update(item['interactionId'] for item in items
                                 if item.get('interactionId') and item['status'] == 'wired')
    typed_flutter_actions = {
        item['interactionId'] for item in evidence.values()
        if item.get('status') == 'wired' and item.get('interactionId')
        and (item.get('verifiedAdapter') or {}).get('callback')
        == 'main → RootUiBindings → typed route operation'
    }
    local_options = plan.get('localOptionWiring', [])
    items.extend(local_options)
    items.extend(dict(issue, kind='kyc_option_catalog', status='review')
                 for issue in plan.get('kycOptionIssues', []))
    verified_catalogs = {item['interactionId'] for item in local_options
                         if item.get('status') == 'wired' and item.get('interactionId')}
    verified_interactions.update(verified_catalogs)
    verified_permissions = {key[0] for key, implementation in (placeholders or {}).items()
                            if implementation == 'local_permission_continuation'}
    verified_interactions.update(verified_permissions)
    for point in points:
        source = point['source']
        relative, symbol = source['path'], source['symbol']
        path = Path(project) / relative
        item = dict(point, kind='prototype_' + point['kind'], status='review')
        key = (point['interactionId'], relative, symbol)
        if (placeholders or {}).get(key) == 'local_permission_continuation':
            item.update(status='wired', implementation='local_permission_continuation')
        elif key in repaired_points:
            item.update(status='wired', implementation='validation_rule')
        elif path.is_file():
            from .compose_utils import _compose_vm_mask
            mask = _compose_vm_mask(path.read_text(encoding='utf-8'))
            uses = len(re.findall(r'\b' + re.escape(symbol) + r'\s*\(', mask))
            declarations = len(re.findall(r'\b(?:fun|boolean|bool|void)\s+' + re.escape(symbol) + r'\s*\(', mask))
            if (point['kind'] == 'business' and point['interactionId'] in verified_interactions
                    and (uses == declarations <= 1 or point['interactionId'] in typed_flutter_actions)):
                item.update(status='wired', implementation='verified_local_catalog'
                            if point['interactionId'] in verified_catalogs else 'verified_sdk_dispatch')
            else:
                implementation = (placeholders or {}).get(key, 'unverified_source')
                item.update(implementation=implementation, reason={
                    'guarded_unavailable': 'The interaction returns through its unavailable UI branch until the rule or adapter is provided',
                    'startup_fallback': 'Local startup continuation is available. The SDK version check requires verified wiring.',
                    'active_prototype_simulation': 'The final source still allows a prototype continuation',
                    'empty_implementation_retained': 'Legacy artifact still has a prototype placeholder without an unavailable guard',
                }.get(implementation, 'No confirmed implementation for this source hook'))
        else:
            item['reason'] = 'Recorded prototype source is missing from the integrated project'
        items.append(item)
    items.extend(dict(issue, kind='prototype_rule', status='review') if isinstance(issue, dict)
                 else {'kind': 'prototype_manifest', 'status': 'review', 'reason': issue} for issue in point_issues)
    for issue in plan.get('unresolvedEvents', []) or []:
        if isinstance(issue, dict) and issue.get('interactionId') not in (verified_catalogs | verified_permissions):
            items.append(dict(issue, kind='api_mapping', status='review'))
    items.extend({'kind': 'missing_hook', 'status': 'review', 'interactionId': interaction,
                  'source': source, 'implementation': 'empty_implementation_unattached',
                  'reason': 'No source hook or complete business rule; placeholder is not called by the UI'}
                 for interaction, source in (detached or {}).items())
    business_points = {point['interactionId'] for point in points if point['kind'] in {'business', 'permission'}}
    for action in navigation.get('actions', []) or []:
        interaction = action.get('id')
        if (interaction and action.get('requiresBusinessWiring') and interaction not in business_points
                and interaction not in verified_interactions and interaction not in (detached or {})):
            items.append({'kind': 'missing_hook', 'status': 'review', 'interactionId': interaction,
                          'screen': action.get('screen'), 'triggerElementIds': action.get('triggerElementIds') or [],
                          'reason': 'Business interaction has neither a recorded source hook nor verified integration'})
    risk = plan.get('riskControl', {})
    wiring = risk.get('wiring') or {}
    for item in wiring.get('wired', []):
        items.append(dict(item, kind='collector', status='wired'))
    for item in wiring.get('unresolved', []):
        items.append(dict(item, kind='collector', status='review'))
    observed_collectors = {item.get('bindingId') or item.get('id')
                           for item in wiring.get('wired', []) + wiring.get('unresolved', [])}
    for required in risk.get('requiredBindings', []):
        if required.get('bindingId') not in observed_collectors:
            items.append(dict(required, kind='collector', status='review',
                              reason='Collection AAR input is missing' if risk.get('reason') == 'missing_input'
                              else 'No verified collection dispatch for this event'))
    if risk.get('reason') not in {None, 'missing_input'} and risk.get('status') != 'ready':
        items.append({'kind': 'collector', 'status': 'review', 'reason': risk['reason']})
    for item in navigation.get('pendingConfirmation', []) or []:
        if isinstance(item, dict):
            items.append({'kind': 'product_rule', 'status': 'review', 'interactionId': item.get('interactionId'),
                          'reason': item.get('detail') or item.get('reason') or item.get('title') or item})
        elif item:
            items.append({'kind': 'product_rule', 'status': 'review', 'reason': item})
    coverage = navigation.get('documentedRouteCoverage') or {}
    for page in coverage.get('missingPaths', []):
        items.append({'kind': 'product_route', 'status': 'review', 'screen': page, 'entry': coverage.get('entry'),
                      'reason': 'No product path from the declared entry in the interaction document'})
    by_kind = {}
    for item in items:
        counts = by_kind.setdefault(item['kind'], {'total': 0, 'wired': 0, 'review': 0})
        counts['total'] += 1
        counts[item['status']] += 1
    review = sum(item['status'] == 'review' for item in items)
    return {'schemaVersion': 1, 'kind': 'integration_wiring_statistics',
            'status': 'review_required' if review else 'passed',
            'totals': {'total': len(items), 'wired': len(items) - review, 'review': review},
            'simulated': sum(item.get('implementation') in {'active_prototype_simulation', 'empty_implementation_retained'}
                             for item in items),
            'byKind': by_kind, 'items': items}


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
