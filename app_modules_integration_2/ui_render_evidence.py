"""Conservative render evidence shared by generation and integration."""

import json
import re
from collections import defaultdict
from pathlib import Path

from .kotlin_source import (
    child, children, containing_type, declaration_name, expression_parts, parse, text, walk,
)

VERIFIED = 'verified'
DISCONNECTED = 'disconnected'
REVIEW = 'needs_runtime_verification'


class RenderDisconnected(ValueError):
    def __init__(self, evidence):
        self.evidence = evidence
        super().__init__(evidence['reason'])

_SINKS = {'Text': 'text', 'BasicText': 'text', 'TextField': 'value',
          'OutlinedTextField': 'value', 'BasicTextField': 'value', 'Button': 'enabled'}
_LAYOUTS = {'Box', 'Column', 'Row', 'Card', 'Surface', 'Scaffold', 'LazyColumn', 'LazyRow',
            'items', 'item', 'key', 'AnimatedVisibility', 'Crossfade'}
_EFFECTS = {'LaunchedEffect', 'DisposableEffect', 'SideEffect', 'BackHandler'}
_VALUE_METHODS = {'orEmpty', 'toString', 'trim', 'get', 'getOrNull', 'collectAsState',
                  'collectAsStateWithLifecycle'}
_MODEL = '__builder_model__'


def _result(status, reason, **details):
    return {'status': status, 'reason': reason, **details}


def _children(node, kind):
    return children(node, kind) if node is not None else []


def _parameters(function):
    return [declaration_name(node) for node in _children(child(function, 'function_value_parameters'), 'parameter')]


def _arguments(call):
    arguments = {}
    for index, arg in enumerate(_children(child(call, 'value_arguments'), 'value_argument')):
        parts = expression_parts(arg)
        if parts:
            named = any(node.type == '=' for node in arg.children)
            arguments[text(parts[0]) if named else index] = parts[-1]
    return arguments


class _KotlinRender:
    def __init__(self, sources, vm, model_type, fields, form_values):
        self.fields = set(fields)
        self.form_values = form_values
        self.functions = defaultdict(list)
        self.namespaces = {}
        self.methods = defaultdict(list)
        self.getters = {}
        self.observed = set()
        self.sinks = []
        self.unknown = set()
        self.active = set()
        self.remaining = 8000
        for path, code in sources.items():
            root = parse(code)
            package = child(root, 'package_header')
            package = text(child(package, 'qualified_identifier')) if package is not None else ''
            imports = {}
            for node in children(root, 'import'):
                qualified = text(child(node, 'qualified_identifier'))
                if qualified:
                    imports[text(child(node, 'identifier')) or qualified.rsplit('.', 1)[-1]] = qualified
            self.namespaces[path] = (package, imports)
            for function in children(root, 'function_declaration'):
                self.functions[(package, declaration_name(function))].append((path, function))
        model_type = model_type.rsplit('.', 1)[-1]
        for node in walk(parse(vm)):
            if node.type not in {'function_declaration', 'property_declaration'}:
                continue
            owner = containing_type(node)
            if owner is None or declaration_name(owner) != model_type:
                continue
            if node.type == 'function_declaration':
                self.methods[declaration_name(node)].append(node)
            elif (variable := child(node, 'variable_declaration')) is not None:
                self.getters[declaration_name(variable)] = child(node, 'getter')

    def entry(self, path, symbol, model):
        package, _ = self.namespaces[path]
        entries = [fn for owner, fn in self.functions[(package, symbol)] if owner == path]
        if len(entries) != 1:
            self.unknown.add(f'Entry symbol {symbol} is unavailable or ambiguous')
            return
        self.function(entries[0], path, {model: frozenset({_MODEL})}, False)

    def function(self, function, path, inputs, model_scope):
        key = (path, function.start_byte, model_scope)
        body = child(function, 'function_body')
        if key in self.active or body is None or body.has_error:
            self.unknown.add(f'Incomplete body for {declaration_name(function)}')
            return frozenset()
        self.active.add(key)
        try:
            returns = []
            value = self.expression(body, path, dict(inputs), model_scope, returns)
            return frozenset().union(*returns) if child(body, 'block') is not None else value
        finally:
            self.active.remove(key)

    def member(self, name, path):
        if name in self.fields:
            return frozenset({name})
        getter = self.getters.get(name)
        return self.function(getter, path, {}, True) if getter is not None else frozenset()

    def expression(self, node, path, scope, model_scope, returns):
        self.remaining -= 1
        if self.remaining < 0:
            self.unknown.add('Analysis budget exceeded')
            return frozenset()
        parts = expression_parts(node)
        kind = node.type
        if kind == 'identifier':
            name = text(node)
            if name in scope:
                return scope[name]
            return self.member(name, path) if model_scope else frozenset()
        if kind == 'this_expression':
            return frozenset({_MODEL}) if model_scope else frozenset()
        if kind in {'function_declaration', 'class_declaration', 'type_alias', 'number_literal',
                    'string_literal', 'multiline_string_literal', 'character_literal'}:
            if kind.endswith('string_literal') and '$' in text(node):
                self.unknown.add('String interpolation requires render verification')
            return frozenset()
        if kind == 'property_declaration':
            variable = child(node, 'variable_declaration')
            if variable is not None:
                value = parts[-1] if parts else variable
                initialized = any(token.type == '=' for token in node.children) or value.type == 'property_delegate'
                name = declaration_name(variable)
                if initialized and value.type == 'lambda_literal':
                    scope['@lambda:' + name] = (value, dict(scope))
                    scope[name] = frozenset()
                else:
                    scope.pop('@lambda:' + name, None)
                    scope[name] = (self.expression(value, path, scope, model_scope, returns)
                                   if initialized else frozenset())
            return frozenset()
        if kind == 'navigation_expression' and len(parts) == 2:
            base = self.expression(parts[0], path, scope, model_scope, returns)
            return (base - {_MODEL}) | (self.member(text(parts[1]), path) if _MODEL in base else frozenset())
        if kind == 'return_expression':
            value = frozenset().union(*(self.expression(part, path, scope, model_scope, returns) for part in parts))
            returns.append(value)
            return value
        if kind == 'call_expression':
            return self.call(node, path, scope, model_scope, returns)
        if kind == 'assignment':
            self.unknown.add('Mutable assignments require render verification')
            return frozenset()
        if kind == 'if_expression' and parts:
            condition, *branches = parts
            if text(condition) == 'true':
                branches = branches[:1]
            elif text(condition) == 'false':
                branches = branches[1:]
            elif self.expression(condition, path, scope, model_scope, returns) & self.fields:
                self.unknown.add('Result state controls a rendering branch')
            return frozenset().union(*(self.expression(branch, path, dict(scope), model_scope, returns)
                                       for branch in branches))
        if kind == 'index_expression' and parts:
            return self.expression(parts[0], path, scope, model_scope, returns)
        if kind in {'block', 'lambda_literal'}:
            scope = dict(scope)
            for variable in _children(child(node, 'lambda_parameters'), 'variable_declaration'):
                scope[declaration_name(variable)] = frozenset()
        return frozenset().union(*(self.expression(part, path, scope, model_scope, returns) for part in parts))

    def call(self, node, path, scope, model_scope, returns):
        parts = expression_parts(node)
        if not parts:
            return frozenset()
        target = parts[0]
        argument_call = node
        if target.type == 'call_expression':
            argument_call = target
            target = expression_parts(target)[0]
        member = expression_parts(target) if target.type == 'navigation_expression' else []
        name = text(member[-1] if member else target)
        package, imports = self.namespaces[path]
        qualified = imports.get(name, name)
        builtin = qualified.rsplit('.', 1)[-1]
        standard = qualified == name or qualified.startswith('androidx.compose.')
        if (not member and standard and builtin in _EFFECTS
                and (package, name) not in self.functions):
            return frozenset()
        receiver = self.expression(member[0], path, scope, model_scope, returns) if len(member) == 2 else frozenset()
        args = _arguments(argument_call)
        lambdas = [item for item in list(args.values()) + parts[1:]
                   if item.type in {'lambda_literal', 'annotated_lambda'}]
        values = {key: self.expression(arg, path, scope, model_scope, returns)
                  for key, arg in args.items() if arg not in lambdas}
        if _MODEL in receiver or (model_scope and not member and name in self.methods):
            return self.resolve_call([(path, fn) for fn in self.methods.get(name, ())], values, name, True)
        if member and builtin in _VALUE_METHODS:
            return receiver
        if not member:
            if closure := scope.get('@lambda:' + name):
                literal, captured = closure
                local = dict(captured)
                for index, variable in enumerate(_children(child(literal, 'lambda_parameters'), 'variable_declaration')):
                    local[declaration_name(variable)] = values.get(index, frozenset())
                return self.lambda_body(literal, path, local, model_scope, returns)
            imported = imports.get(name)
            location = tuple(imported.rsplit('.', 1)) if imported and '.' in imported else (package, name)
            if targets := self.functions.get(location):
                if lambdas:
                    self.unknown.add(f'Function-valued argument to {name}')
                return self.resolve_call(targets, values, name, False)
            if standard and builtin in _SINKS and not (self.form_values and builtin == 'Button'):
                fallback = values.get(0, frozenset()) if builtin != 'Button' else frozenset()
                used = values.get(_SINKS[builtin], fallback) & self.fields
                self.sinks.append({'path': path, 'line': node.start_point.row + 1, 'control': builtin})
                self.observed.update(used)
                return frozenset()
            if standard and builtin in _LAYOUTS:
                for body in lambdas:
                    literal = child(body, 'lambda_literal') if body.type == 'annotated_lambda' else body
                    if literal is not None:
                        self.lambda_body(literal, path, dict(scope), model_scope, returns)
                return frozenset()
        if receiver or any(values.values()) or lambdas or (not model_scope and name[:1].isupper()):
            self.unknown.add(f'Unresolved data or render call {name}')
        return frozenset()

    def lambda_body(self, literal, path, scope, model_scope, returns):
        result = frozenset()
        for part in expression_parts(literal):
            if part.type != 'lambda_parameters':
                result = self.expression(part, path, scope, model_scope, returns)
        return result

    def resolve_call(self, targets, values, name, model_scope):
        candidates = []
        for path, fn in targets:
            params = _parameters(fn)
            inputs = {}
            for key, value in values.items():
                if isinstance(key, int) and key < len(params):
                    inputs[params[key]] = value
                elif key in params:
                    inputs[key] = value
                else:
                    break
            else:
                candidates.append((path, fn, inputs))
        if len(candidates) != 1:
            self.unknown.add(f'Unavailable or ambiguous call {name}')
            return frozenset()
        path, function, inputs = candidates[0]
        return self.function(function, path, inputs, model_scope)


def compose_result_evidence(sources, source, vm, fields, *, form_values=False):
    """Trace model fields to value-bearing Compose calls through resolved symbols."""
    fields = list(dict.fromkeys(fields))
    path = source.get('path')
    if not fields or path not in sources:
        return _result(REVIEW, 'The result-state owner or payload field is unavailable', fields=fields)
    try:
        trace = _KotlinRender(sources, vm, source['modelType'], fields, form_values)
        trace.entry(path, source['symbol'], source['modelParameter'])
    except (RuntimeError, KeyError, RecursionError) as error:
        return _result(REVIEW, f'Kotlin source analysis incomplete: {error}', fields=fields)
    if trace.observed:
        return _result(VERIFIED, 'Result state reaches a Compose control', fields=sorted(trace.observed))
    if trace.sinks and not trace.unknown:
        return _result(DISCONNECTED, 'The reachable controls do not consume the result state',
                       fields=fields, controls=trace.sinks[:8])
    return _result(REVIEW, 'Static analysis could not trace the result to a supported control',
                   fields=fields, gaps=sorted(trace.unknown)[:8])


def render_payload_fields(page, writes, *, kyc_profile=False):
    if not kyc_profile:
        return writes
    drafts = {spec['member'] for event in page.get('events', [])
              if (spec := event.get('sources', {}).get('form.kycDraft'))
              and spec.get('kind') == 'member' and spec.get('member') in writes}
    return sorted(drafts) if drafts else writes if len(writes) == 1 else []


def kotlin_render_sources(project, source, path, code):
    sources = {source['path']: code}
    for root in ('java', 'kotlin'):
        for file in sorted((Path(project) / 'app/src/main' / root).rglob('*.kt')):
            relative = file.relative_to(project).as_posix()
            if file != path and '/integration/api/' not in relative and '/api/generated/' not in relative:
                sources[relative] = file.read_text(encoding='utf-8')
    return sources


def kyc_profile_render_report(manifest, *, audited=None):
    """Describe available evidence without equating API wiring to widget behavior."""
    platform = manifest.get('platform')
    actions = (manifest.get('interactionNavigation') or {}).get('actions', [])
    contract = manifest.get('uiBindingContract') or {}
    events = {event.get('interactionId'): event.get('renderEvidence') or []
              for page in contract.get('pages', []) for event in page.get('events', [])}
    if audited is not None:
        events = audited
    choices = (manifest.get('kycFormData') or {}).get('choiceFields', [])
    screens = {item['name']: item for item in manifest.get('screens', []) if item.get('name')}
    checks = []
    seen = set()
    for action in actions:
        interaction = action.get('id')
        if (not interaction or interaction in seen or action.get('contentRole') != 'kyc_profile'
                or action.get('mode') == 'ui-walkthrough' or action.get('definitionStatus') == 'out_of_scope'):
            continue
        seen.add(interaction)
        screen = action['screen']
        fields = action.get('contentEvidence') or []
        evidence = events.get(interaction, []) if platform == 'compose' else []
        status = (DISCONNECTED if any(item['status'] == DISCONNECTED for item in evidence)
                  else VERIFIED if evidence and all(item['status'] == VERIFIED for item in evidence)
                  else REVIEW)
        enum_fixture = next((
            {'field': field['field'], 'elementId': field.get('elementId', field['field']),
             'label': option['label'], 'value': option['value']}
            for field in choices if field.get('screenId') == screen and field.get('field') in fields
            for option in field.get('options', [])
            if isinstance(option.get('label'), str) and isinstance(option.get('value'), str)
            and option['label'] and option['value'] and option['label'] != option['value']
        ), None)
        input_ids = {item['id'] for item in screens.get(screen, {}).get('components', [])
                     if item.get('type') in {'input', 'text_input', 'textField'} and item.get('id')}
        text_field = next((field for field in fields if field in input_ids
                           and not any(choice['screenId'] == screen and choice['field'] == field
                                       for choice in choices)), None)
        checks.append({
            'interactionId': interaction, 'screen': screen, 'status': status, 'fields': fields,
            'cacheOnly': bool(action.get('kycCacheOnly')), 'enumFixture': enum_fixture,
            'textFixture': {'field': text_field, 'value': 'KycRenderProbe'} if text_field else None,
            'sourceEvidence': evidence, 'runtimeStatus': 'not_run',
        })
    return {'platform': platform, 'checks': checks}


def android_business_calls(code):
    """Read the literal identity argument of the fixed Android business port."""
    from .compose_utils import _compose_vm_arguments, _compose_vm_close, _compose_vm_mask

    masked = _compose_vm_mask(code)
    for call in re.finditer(r'\bBuilder2Business\s*\.\s*invoke\s*\(', masked):
        opening = call.end() - 1
        arguments = _compose_vm_arguments(code, opening, _compose_vm_close(masked, opening))
        try:
            action = json.loads(arguments[1])
        except (IndexError, ValueError):
            action = None
        yield action if isinstance(action, str) else None


def flutter_root_forwarding(code, fields):
    """Check the fixed root signature and follow simple app constructor aliases."""
    from .compose_utils import _compose_vm_arguments, _compose_vm_close, _compose_vm_mask

    masked = _compose_vm_mask(code)
    match = re.search(r'\bFuture\s*<\s*void\s*>\s+runBuilder2App\s*\(\s*RootUiBindings\s+(\w+)\s*\)', masked)
    if not match:
        raise ValueError('Flutter host must expose runBuilder2App(RootUiBindings)')
    block = re.match(r'\s*(?:async\s*)?\{', masked[match.end():])
    if not block:
        return {field: _result(REVIEW, 'The host delegates the app launch') for field in fields}
    start = match.end() + block.end() - 1
    body = masked[start + 1:_compose_vm_close(masked, start)]
    launches = list(re.finditer(r'\brunApp\s*\(', body))
    if len(launches) != 1:
        return {field: _result(REVIEW, 'The host delegates the app launch') for field in fields}
    prefix = body[:launches[0].start()].rstrip()
    if prefix.count('{') != prefix.count('}') or (prefix and prefix[-1] not in ';}'):
        return {field: _result(REVIEW, 'The app launch is nested or conditional') for field in fields}
    opening = start + launches[0].end()
    app = masked[opening + 1:_compose_vm_close(masked, opening)].strip()
    if re.fullmatch(r'\w+', app):
        aliases = list(re.finditer(r'(?m)\b(?:final|const)\s+(?:\w+\s+)?' + re.escape(app) + r'\s*=',
                                  masked[match.end():opening]))
        if len(aliases) == 1:
            initializer = match.end() + aliases[0].end()
            constructor = re.match(r'\s*(?:const\s+)?[\w.]+\s*\(', masked[initializer:])
            if constructor:
                left = initializer + constructor.end() - 1
                end = _compose_vm_close(masked, left) + 1
                if masked[end:].lstrip().startswith(';'):
                    app = masked[initializer:end].strip()
    constructor = re.match(r'(?:const\s+)?[\w.]+\s*\(', app)
    arguments = {}
    if constructor is not None:
        left = constructor.end() - 1
        for argument in _compose_vm_arguments(app, left, _compose_vm_close(app, left)):
            if (candidate := re.fullmatch(r'\s*(\w+)\s*:\s*(.+)', argument, re.S)):
                arguments[candidate[1]] = candidate[2]
    receiver = r'\b' + re.escape(match[1]) + r'\s*\.\s*'
    result = {}
    for field in fields:
        reference = receiver + re.escape(field) + r'\b'
        if any(re.fullmatch(reference, argument.strip()) for argument in arguments.values()):
            result[field] = _result(VERIFIED, 'Root port is forwarded to the app constructor')
        elif any(name in {field, field + 'Bindings'}
                 and re.fullmatch(r'(?:const\s+)?\w*Bindings\s*\(\s*\)', argument.strip())
                 for name, argument in arguments.items()):
            result[field] = _result(DISCONNECTED, 'The app constructor replaces the root port with an empty binding')
        else:
            result[field] = _result(REVIEW, 'Root port forwarding could not be resolved statically')
    return result


def flutter_required_ports(navigation):
    actions = [action for action in navigation.get('actions', [])
               if action.get('mode') != 'ui-walkthrough' and action.get('definitionStatus') != 'out_of_scope']
    fields = {
        'startup': bool(actions),
        'permissionNotice': any(a.get('contentRole') == 'permission_notice' for a in actions),
        'phone': any(a.get('authenticationRole') == 'registrationCheck' for a in actions),
        'otp': any(a.get('authenticationRole') in {'otpDelivery', 'otpVerification'} for a in actions),
        'kyc': any(a.get('kycSubmitStage') or a.get('contentRole') == 'kyc_profile' for a in actions),
        'home': any(a.get('refreshRole') == 'loan_home' or a.get('contentRole') == 'home_profile' for a in actions),
        'repayment': any(a.get('refreshRole') == 'repayment_list' for a in actions),
        'personal': any(a.get('contentRole') == 'personal_profile' for a in actions),
    }
    return [field for field, needed in fields.items() if needed]
