"""Tree-sitter Kotlin source facts used by both independently deployed packages."""

from functools import lru_cache


def children(node, kind):
    return [child for child in node.named_children if child.type == kind]


def child(node, kind):
    return next((item for item in node.named_children if item.type == kind), None)


def walk(node, *, stop=()):
    stack = [node]
    while stack:
        current = stack.pop()
        yield current
        if current.type not in stop:
            stack.extend(reversed(current.named_children))


def text(node):
    return node.text.decode('utf-8') if node is not None else ''


@lru_cache(maxsize=96)
def parse(code):
    try:
        import tree_sitter_kotlin
        from tree_sitter import Language, Parser
    except ImportError as error:
        raise RuntimeError('Kotlin contract analysis requires the packages in requirements-kotlin.txt') from error
    parser = Parser(Language(tree_sitter_kotlin.language()))
    raw = code.encode('utf-8')
    root = parser.parse(raw).root_node
    if root.has_error:
        # The grammar can tokenize a soft modifier used as an expression identifier
        # as an error. Reparse the recovered token at the same byte position.
        recovered = [node for node in walk(root) if node.parent and node.parent.type == 'ERROR'
                     and node.type == 'inheritance_modifier']
        if recovered:
            fixed = bytearray(raw)
            for node in recovered:
                fixed[node.start_byte] = ord('_')
            root = parser.parse(bytes(fixed)).root_node
    return root


def function_nodes(code):
    return [node for node in walk(parse(code)) if node.type == 'function_declaration']


def functions(code):
    """Return source spans for block bodies used by the existing source editors."""
    raw = code.encode('utf-8')

    def char_offset(byte):
        return len(raw[:byte].decode('utf-8'))

    result = []
    for node in function_nodes(code):
        name = node.child_by_field_name('name')
        body = child(node, 'function_body')
        params = child(node, 'function_value_parameters')
        block = child(body, 'block') if body else None
        if not (name and params and block):
            continue
        parts, start = [], params.start_byte + 1
        for item in params.children:
            if item.type not in {',', ')'}:
                continue
            parameter = raw[start:item.start_byte].decode('utf-8').strip()
            if parameter:
                parts.append(parameter)
            start = item.end_byte
        keyword = next(item for item in node.children if item.type == 'fun')
        result.append({'name': text(name), 'start': char_offset(keyword.start_byte),
                       'open': char_offset(block.start_byte), 'end': char_offset(block.end_byte) - 1,
                       'parameters': parts})
    return result


_TYPE_DECLARATIONS = {'class_declaration', 'object_declaration', 'type_alias'}
_TYPE_NODES = {'user_type', 'nullable_type', 'parenthesized_type', 'function_type', 'dynamic_type'}
_DEFAULT_TYPES = {
    **{name: 'kotlin.' + name for name in (
        'Unit', 'String', 'Int', 'Long', 'Float', 'Double', 'Boolean', 'Char', 'Byte', 'Short',
        'Any', 'Nothing', 'Array', 'IntArray', 'LongArray', 'BooleanArray', 'ByteArray')},
    **{name: 'kotlin.collections.' + name for name in (
        'List', 'MutableList', 'Set', 'MutableSet', 'Map', 'MutableMap', 'Collection', 'MutableCollection', 'Iterable')},
}


def declaration_name(node):
    return text(node.child_by_field_name('name') or child(node, 'identifier'))


def containing_type(node):
    parent = node.parent
    while parent:
        if parent.type in _TYPE_DECLARATIONS:
            return parent
        # Tree-sitter can recover a class header and its members as siblings.
        if parent.type == 'ERROR' and any(item.type in {'class', 'interface', 'object'} for item in parent.children):
            return parent
        parent = parent.parent
    return None


def members(node):
    return (child(node, 'class_body') or child(node, 'enum_class_body') or node).named_children


def type_names(root, owner):
    names = dict(_DEFAULT_TYPES)
    package = child(root, 'package_header')
    namespace = text(child(package, 'qualified_identifier')) + '.' if package else ''
    for declaration in children(root, 'import'):
        qualified = child(declaration, 'qualified_identifier')
        if qualified and not any(item.type == '*' for item in declaration.children):
            alias = child(declaration, 'identifier')
            names[text(alias) or text(qualified).rsplit('.', 1)[-1]] = text(qualified)
    for node in root.named_children:
        if node.type in _TYPE_DECLARATIONS:
            names[declaration_name(node)] = namespace + declaration_name(node)
    if owner is not None:
        name = declaration_name(owner)
        prefix = namespace + name
        names[name] = prefix
        for node in members(owner):
            if node.type in _TYPE_DECLARATIONS:
                names[declaration_name(node)] = prefix + '.' + declaration_name(node)
    return names


@lru_cache(maxsize=512)
def type_node(source):
    root = parse(f'val __contract: {source}')
    prop = child(root, 'property_declaration')
    variable = child(prop, 'variable_declaration') if prop else None
    return next((node for node in variable.named_children if node.type in _TYPE_NODES), None) if variable else None


def type_key(node, names):
    if node.type == 'identifier':
        return text(node)
    if node.type == 'user_type':
        parts = []
        for item in node.children:
            if item.type in {'line_comment', 'block_comment'}:
                continue
            token = type_key(item, names)
            parts.append(names.get(token, token) if not parts and item.type == 'identifier' else token)
        return ''.join(parts)
    if node.type == 'parameter':
        return ''.join(type_key(item, names) for item in node.named_children if item.type in _TYPE_NODES)
    if node.type == 'parenthesized_type':
        return '(' + ''.join(type_key(item, names) for item in node.named_children) + ')'
    if not node.children:
        return text(node)
    return ''.join(type_key(item, names) for item in node.children
                   if item.type not in {'line_comment', 'block_comment'})


def typed_receiver_overloads(declarations, name, types, code='', model_type=''):
    declared = [method for method in declarations if method['name'] == name]
    nodes = {token.start_byte: node for node in function_nodes(code)
             for token in node.children if token.type == 'fun'} if code else {}
    expected_nodes = [type_node(typ) for typ in types]
    if any(node is None for node in expected_nodes):
        return [], declared
    exact, nullable = [], []
    for method in declared:
        function = None
        if code:
            # Source-editor spans start at the fun keyword; the tree retains modifiers.
            start = len(code[:method['start']].encode('utf-8'))
            function = nodes.get(start)
            if function is None:
                continue
            owner = containing_type(function)
            if model_type and (owner is None or declaration_name(owner) != model_type):
                continue
            params = children(child(function, 'function_value_parameters'), 'parameter')
            actual_nodes = [next((n for n in param.named_children if n.type in _TYPE_NODES), None) for param in params]
            names = type_names(parse(code), owner)
        else:
            actual_nodes = [type_node(param.partition(':')[2].partition('=')[0]) for param in method['parameters']]
            names = _DEFAULT_TYPES
        if any(node is None for node in actual_nodes):
            continue
        actual = [type_key(node, names) for node in actual_nodes]
        expected = [type_key(node, names) for node in expected_nodes]
        if actual == expected:
            exact.append(method)
        elif len(actual) == len(expected) and all(a in (e, e + '?') for a, e in zip(actual, expected)):
            nullable.append(method)
    return (exact or nullable), declared


def local_name(expression):
    if expression.type == 'identifier':
        return text(expression)
    if expression.type == 'navigation_expression':
        parts = expression.named_children
        if len(parts) == 2 and parts[0].type == 'this_expression':
            return text(parts[1])
    return ''


def callee(node):
    # Trailing lambdas can form a call_expression around the call with parentheses.
    expression = node.named_children[0]
    if expression.type == 'call_expression':
        return callee(expression)
    if expression.type == 'unary_expression' and expression.child_by_field_name('argument'):
        return expression.child_by_field_name('argument')
    return ungroup(expression)


def called_names(body):
    return {local_name(callee(node)) for node in walk(body, stop={'function_declaration', 'class_declaration'})
            if node.type == 'call_expression' and node.named_children} - {''}


def reachable_bodies(code, method, receiver=None):
    nodes = function_nodes(code)
    root = [node for node in nodes if declaration_name(node) == method]
    if receiver is not None:
        start = len(code[:receiver['start']].encode('utf-8'))
        root = [node for node in root if any(n.type == 'fun' and n.start_byte == start for n in node.children)]
    if len(root) != 1:
        return ()
    owner = containing_type(root[0])
    local = {}
    for node in nodes:
        if containing_type(node) == owner and node.parent == root[0].parent:
            local.setdefault(declaration_name(node), []).append(node)
    pending, seen, bodies = root, set(), []
    while pending:
        node = pending.pop()
        if node in seen:
            continue
        seen.add(node)
        body = child(node, 'function_body')
        if body:
            bodies.append(body)
            pending.extend(local[name][0] for name in called_names(body) if len(local.get(name, ())) == 1)
    return tuple(bodies)


def reachable_model_methods(code, method, *, receiver=None):
    from .compose_utils import _compose_vm_mask

    return '\n'.join(_compose_vm_mask(text(body)[1:-1] if text(body).startswith('{') else text(body))
                     for body in reachable_bodies(code, method, receiver))


def is_local_identifier(node):
    return node.type == 'identifier' and (
        node.parent.type != 'navigation_expression'
        or node == node.parent.named_children[0]
        or local_name(node.parent) == text(node)
    )


def getter_dependencies(code, fields, *, owner=None):
    observed = set(fields)
    getters = {}
    for node in members(owner) if owner is not None else walk(parse(code)):
        if node.type == 'property_declaration' and (getter := child(node, 'getter')):
            variable = child(node, 'variable_declaration')
            if variable:
                getters.setdefault(declaration_name(variable), []).append(
                    {text(n) for n in walk(getter) if is_local_identifier(n)}
                )
    pending = list(observed)
    while pending:
        field = pending.pop()
        for name, dependencies in getters.items():
            if name not in observed and len(dependencies) == 1 and field in dependencies[0]:
                observed.add(name)
                pending.append(name)
    return observed


def ungroup(node):
    while node.type == 'parenthesized_expression':
        node = node.named_children[0]
    return node


def expression_parts(node):
    return [item for item in node.named_children
            if item.type not in {'line_comment', 'block_comment', 'multiline_comment'}]


def guarded_value(node):
    node = ungroup(node)
    if node.type != 'binary_expression' or not any(item.type == '?:' for item in node.children):
        return None
    failure = node.child_by_field_name('right')
    if failure is None or failure.type != 'throw_expression':
        return None
    exception, = expression_parts(failure)
    if exception.type != 'call_expression':
        return None
    if text(callee(exception)).rsplit('.', 1)[-1] != 'AdapterNotConfiguredException':
        return None
    return node.child_by_field_name('left')


def property_members(root, owner, member):
    return [
        prop for prop in (members(owner) if owner is not None else root.named_children)
        if prop.type == 'property_declaration'
        and (variable := child(prop, 'variable_declaration')) is not None
        and declaration_name(variable) == member
    ]


def hidden_member(node):
    modifiers = child(node, 'modifiers') if node is not None else None
    return modifiers is not None and any(
        text(item) in {'private', 'protected'} for item in children(modifiers, 'visibility_modifier')
    )


def property_type(prop):
    return next((node for node in child(prop, 'variable_declaration').named_children
                 if node.type in _TYPE_NODES), None)


def model_property_type(code, model_type, member, expected_type=None, *, require_type=False,
                        compatible_types=()):
    """Validate a model's readable source, including delegated state and custom getters."""
    root = parse(code)
    owners = [node for node in root.named_children
              if node.type in {'class_declaration', 'object_declaration', 'ERROR'}
              and (not model_type or declaration_name(node) == model_type)]
    candidates = [(owner, prop) for owner in owners for prop in property_members(root, owner, member)]
    if not candidates:
        raise ValueError('Model source member does not exist: ' + member)
    if len(candidates) != 1 or hidden_member(candidates[0][1]) or hidden_member(child(candidates[0][1], 'getter')):
        raise ValueError('Model source member is not a unique readable getter: ' + member)
    owner, prop = candidates[0]
    actual = property_type(prop)
    if actual is None and require_type:
        raise ValueError('Model source member requires an explicit type: ' + member)
    if actual is not None and expected_type:
        names = type_names(root, owner)
        for candidate in (expected_type, *compatible_types):
            if (expected := type_node(candidate)) is not None and type_key(actual, names) == type_key(expected, names):
                return candidate
        raise ValueError('Model source member type differs from contract: ' + member)


def otp_scene_source_type(code, model_type, spec):
    """Normalize the OTP scene contract to the declared source type.

    The scene can be absent until phone registration status arrives. SDK dispatch
    validates login/register before using it, so both String types are valid sources.
    """
    types = ('String', 'String?')
    declared = spec.get('type')
    if spec.get('kind') != 'member' or declared not in types:
        raise ValueError('OTP scene needs a readable String or String? model member')
    return model_property_type(code, model_type, spec['member'], declared, require_type=True,
                               compatible_types=types)


def model_receiver_writes(code, method, receiver):
    """Resolve writes to model properties and their direct backing getters or flows."""
    locations = set()
    bodies = reachable_bodies(code, method, receiver)
    if not bodies or (owner := containing_type(bodies[0])) is None:
        return set()
    properties = {}
    for prop in members(owner):
        if prop.type == 'property_declaration' and (variable := child(prop, 'variable_declaration')):
            properties[declaration_name(variable)] = prop
    for body in bodies:
        nodes = list(walk(body, stop={'function_declaration', 'class_declaration'}))
        locals_by_scope = local_declarations(nodes)
        parameters = child(body.parent, 'function_value_parameters')
        parameter_names = {declaration_name(p) for p in children(parameters, 'parameter')} if parameters else set()
        for node in nodes:
            if node.type != 'assignment' or (target := node.child_by_field_name('left')) is None:
                continue
            target = ungroup(target)
            value = False
            if target.type == 'navigation_expression' and not local_name(target):
                parts = expression_parts(target)
                if len(parts) != 2 or text(parts[1]) != 'value':
                    continue
                target, value = ungroup(parts[0]), True
            name = local_name(target)
            if name not in properties or (target.type == 'identifier' and (
                    name in parameter_names or local_declaration(target, locals_by_scope))):
                continue
            locations.add((name, value))

    def reference(expression):
        expression = ungroup(expression)
        if name := local_name(expression):
            return name, False
        if expression.type == 'navigation_expression' and len(expression.named_children) == 2:
            base, member = expression.named_children
            if text(member) == 'value':
                return local_name(base), True
        return '', False

    aliases = {}
    for name, prop in properties.items():
        getter = child(prop, 'getter')
        body = child(getter, 'function_body') if getter is not None else None
        if body is not None:
            parts = expression_parts(body)
            if len(parts) == 1:
                expression = parts[0]
                if expression.type == 'block':
                    statements = expression_parts(expression)
                    expression = statements[0] if len(statements) == 1 else expression
                    if expression.type == 'return_expression' and len(expression_parts(expression)) == 1:
                        expression = expression_parts(expression)[0]
                if (target := reference(expression))[0] in properties:
                    aliases[name] = target
        else:
            parts = expression_parts(prop)
            if parts and parts[-1].type == 'call_expression':
                target = callee(parts[-1])
                if target.type == 'navigation_expression' and len(target.named_children) == 2:
                    base, member = target.named_children
                    if text(member) == 'asStateFlow' and (backing := local_name(base)) in properties:
                        aliases[name] = (backing, True)

    written = {name for name, _ in locations}
    changed = True
    while changed:
        previous = len(written)
        for name, (backing, value) in aliases.items():
            if (backing, value) in locations or (not value and backing in written):
                written.add(name)
        changed = len(written) > previous
    return written


def writable_property_matches(root, owner, member, expected_type):
    """Check a writable model property by its declaration and resolved Kotlin type."""
    slots = property_members(root, owner, member)
    if len(slots) != 1:
        return False
    slot = slots[0]
    if not any(item.type == 'var' for item in slot.children) or hidden_member(slot) or hidden_member(child(slot, 'setter')):
        return False
    declared = property_type(slot)
    expected = type_node(expected_type)
    names = type_names(root, owner)
    return declared is not None and expected is not None and type_key(declared, names) == type_key(expected, names)


def require_writable_operation_member(code, method, member, result_type):
    """Report wiring visibility separately from failure to invoke the operation."""
    bodies = reachable_bodies(code, method)
    owner = containing_type(bodies[0]) if bodies else None
    expected = f'(suspend () -> {result_type})?'
    if not bodies or not writable_property_matches(parse(code), owner, member, expected):
        raise ValueError(
            f'Operation member {member} must be an externally writable var of type {expected} on the model. '
            'Integration assigns and clears it. Expose the setter; private or protected setters are invalid.'
        )


def catalog_callback_evidence(code, method, member, option_type):
    bodies = reachable_bodies(code, method)
    if not bodies:
        return False, False
    owner = containing_type(bodies[0])
    typed = writable_property_matches(parse(code), owner, member, f'Map<{option_type}, List<{option_type}>>?')
    calls = set().union(*(called_names(body) for body in bodies))
    # A picker may open on tap and fetch options in a separate rendering callback.
    # Require the declared owner to read its slot, independently of the opening callback.
    def reads_catalog(body):
        nodes = list(walk(body, stop={'function_declaration', 'class_declaration'}))
        declarations = local_declarations(nodes)
        return any(is_local_identifier(node) and text(node) == member
                   and local_declaration(node, declarations) is None for node in nodes)

    reads = any(reads_catalog(body) for declaration in members(owner)
                for body in declaration.named_children if body.type in {'function_body', 'getter'})
    return typed, reads and not any(name.startswith('prototypeBusiness') for name in calls)


def local_declarations(nodes):
    """Index local values and lambda parameters by lexical scope and name."""
    declarations = {}
    for node in nodes:
        if node.type == 'property_declaration' and (variable := child(node, 'variable_declaration')):
            declarations.setdefault((node.parent, declaration_name(variable)), []).append(node)
        elif node.type == 'lambda_parameters':
            for variable in children(node, 'variable_declaration'):
                declarations.setdefault((node.parent, declaration_name(variable)), []).append(variable)
    return declarations


def local_declaration(expression, declarations):
    expression = ungroup(expression)
    if expression.type != 'identifier':
        return None
    scope = expression.parent
    name = text(expression)
    while scope is not None:
        visible = [node for node in declarations.get((scope, name), ())
                   if node.end_byte <= expression.start_byte]
        if visible:
            return visible[-1]
        scope = scope.parent
    return None


def validate_kyc_submit_receivers(event):
    """Validate the semantic receiver contract of an awaited KYC submission."""
    success = event.get('success', {}).get('actions', [])
    failure = event.get('failure', {}).get('actions', [])
    if len(success) != 1 or not failure:
        raise ValueError('KYC submit needs one model success receiver and at least one failure receiver. '
                         'Put navigation inside the success receiver, without a separate screen action.')
    receiver = success[0]
    args = receiver.get('arguments', [])
    if (receiver.get('owner', 'model') != 'model' or receiver.get('effect') != 'navigation'
            or len(args) != 1 or args[0].get('source') != 'completed' or args[0].get('type') != 'Unit'
            or args[0].get('field') is not None or args[0].get('nullable')):
        raise ValueError('KYC submit success must use one model navigation receiver with a completed Unit argument')
    if any(receiver.get('owner', 'model') != 'model' or receiver.get('effect') == 'navigation'
           for receiver in failure):
        raise ValueError('KYC submit failure must use model receivers that keep the form open')
    return success, failure


def await_evidence(code, method, member, result_type, *, allow_unbound_return=False):
    """Read the adapter declaration and follow the guarded invocation in local calls."""
    bodies = reachable_bodies(code, method)
    calls = set().union(*(called_names(body) for body in bodies))
    if not bodies:
        return False, calls
    root = parse(code)
    owner = containing_type(bodies[0])
    if not writable_property_matches(root, owner, member, f'(suspend () -> {result_type})?'):
        return False, calls

    def is_member(node):
        return local_name(ungroup(node)) == member

    for body in bodies:
        nodes = list(walk(body, stop={'function_declaration', 'class_declaration'}))
        declarations = local_declarations(nodes)

        def guards_member(expression):
            value = guarded_value(expression)
            if value is None and allow_unbound_return:
                expr = ungroup(expression)
                right = expr.child_by_field_name('right')
                if (expr.type == 'binary_expression' and any(item.type == '?:' for item in expr.children)
                        and right is not None and right.type == 'return_expression' and text(right) == 'return'):
                    value = expr.child_by_field_name('left')
            return value is not None and is_member(value) and local_declaration(value, declarations) is None

        def guarded_alias(expression):
            alias = local_declaration(expression, declarations)
            if alias is None or alias.type != 'property_declaration' or not any(
                item.type == 'val' for item in alias.children
            ):
                return False
            return guards_member(expression_parts(alias)[-1])

        for node in nodes:
            if node.type != 'call_expression' or not node.named_children:
                continue
            target = callee(node)
            if guarded_alias(target):
                return True, calls
            if target.type != 'navigation_expression':
                continue
            target_parts = expression_parts(target)
            if len(target_parts) != 2 or text(target_parts[-1]) != 'invoke':
                continue
            receiver = target_parts[0]
            if guards_member(receiver) or guarded_alias(receiver):
                return True, calls
            parent = node.parent
            if (parent is not None and guarded_value(parent) == node and is_member(receiver)
                    and local_declaration(receiver, declarations) is None
                    and any(item.type == '?.' for item in target.children)):
                return True, calls
    return False, calls


def callback_references(body, model, method):
    """Return original character spans of model callable references in a Kotlin block."""
    prefix = b'fun __contract() {'
    raw = body.encode('utf-8')
    source = prefix.decode() + body + '\n}'
    matches = []
    for node in walk(parse(source)):
        if node.type != 'navigation_expression' or not any(item.type == '::' for item in node.children):
            continue
        parts = expression_parts(node)
        if len(parts) != 2 or local_name(ungroup(parts[0])) != model or text(parts[1]) != method:
            continue
        matches.append((len(raw[:node.start_byte-len(prefix)].decode('utf-8')),
                        len(raw[:node.end_byte-len(prefix)].decode('utf-8'))))
    return matches
