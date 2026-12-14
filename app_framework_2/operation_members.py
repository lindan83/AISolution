"""Materialize Compose operation properties from the UI event contract."""

import re

from .kotlin_source import (
    child, children, declaration_name, hidden_member, members, parse, property_members,
    property_type, text, type_key, type_names, type_node,
)


_IDENTIFIER = re.compile(r'[A-Za-z_]\w*', re.ASCII)

RESULT_RULES = '''
COMPOSE OPERATION RESULT CONTRACT v1 (plan, page generation and source repair):
- Every operationMember has exactly one model success receiver with exactly one typed
  argument. The receiver's Kotlin signature must accept that argument.
- Unit completion is explicitly {"source":"completed","type":"Unit"} in arguments;
  arguments: [] is invalid, even when the operation has no business payload. Do not use
  response, a response field, nullable Unit or an invented payload for completion.
- Shared interfaces and page implementations must agree on typed completion receivers:
  fun receiveLoaded(completed: Unit) { actual UI state writes }. Invoke receiveLoaded(Unit)
  only after the awaited operation, and keep the separate error receiver.
- If a retained shared interface requires a no-argument UI callback, keep its override and
  add a same-name Unit overload containing the actual completion writes. The old override
  can delegate to the typed overload with Unit. Do not rewrite another phase's interface.
  The event records the typed overload, not the zero-argument UI callback.
- home_profile uses nullable suspend () -> Unit with an explicit completed Unit receiver.
  Resolve val operation = actualOperationMember ?: return BEFORE setting loading/busy
  state; inside the guarded coroutine call operation.invoke(), then receiveLoaded(Unit).
  Do not call the completion receiver after merely skipping a null adapter.
  kycSubmitStage and OTP delivery/channel completion use the same Unit result convention.
  Non-Unit operations retain their declared typed result; never turn missing data into Unit.
'''


def _result_error(event, member, message):
    return ValueError(f'event={event.get("eventId", "<unassigned>")}, operationMember={member}: {message}')


def validate_unit_completion(event):
    """One canonical representation for completion, independent of method names."""
    member = (event.get('trigger') or {}).get('operationMember')
    success = (event.get('success') or {}).get('actions') or []
    receiver = success[0] if len(success) == 1 else {}
    args = receiver.get('arguments') or []
    arg = args[0] if len(args) == 1 else {}
    if (receiver.get('owner', 'model') != 'model' or len(args) != 1
            or arg.get('source') != 'completed' or arg.get('type') != 'Unit'
            or arg.get('field') is not None or arg.get('nullable') is True):
        raise _result_error(event, member, 'Unit completion needs one model receiver argument '
                            '{"source":"completed","type":"Unit"}; arguments: [] is invalid. '
                            'Repair the event metadata AND its Kotlin receiver signature/call sites. '
                            'Preserve any inherited zero-argument override and add a Unit overload '
                            'with the actual state writes if necessary')


def _qualified_name(root, declaration):
    namespace = _namespace(root)
    name = declaration_name(declaration)
    return f'{namespace}.{name}' if namespace else name


def _namespace(root):
    package = child(root, 'package_header')
    return text(child(package, 'qualified_identifier')) if package is not None else ''


def _inherited_members(root, owner, sources):
    """Follow locally supplied superclass/interface declarations, including imported ports."""
    pending = [(root, owner)]
    seen = {_qualified_name(root, owner)}
    inherited = set()
    declarations = {}
    for source in sources:
        source_root = parse(source)
        for declaration in children(source_root, 'class_declaration'):
            key = _qualified_name(source_root, declaration)
            declarations.setdefault(key, []).append((source_root, declaration))
    while pending:
        current_root, current = pending.pop()
        names = type_names(current_root, current)
        package = _namespace(current_root)
        parents = child(current, 'delegation_specifiers')
        if parents is None:
            continue
        for declaration in children(parents, 'delegation_specifier'):
            parent = child(declaration, 'user_type')
            constructor = child(declaration, 'constructor_invocation')
            if parent is None and constructor is not None:
                parent = child(constructor, 'user_type')
            if parent is None:
                continue
            name = type_key(parent, names).split('<', 1)[0]
            if '.' not in name and package:
                name = f'{package}.{name}'
            candidates = declarations.get(name, [])
            if name in seen or len(candidates) != 1:
                continue
            seen.add(name)
            parent_root, parent_owner = candidates[0]
            inherited.update(declaration_name(variable) for item in members(parent_owner)
                             if item.type == 'property_declaration' and not hidden_member(item)
                             and (variable := child(item, 'variable_declaration')))
            pending.append((parent_root, parent_owner))
    return inherited


def _operation_types(events):
    operations = {}
    for event in events:
        member = (event.get('trigger') or {}).get('operationMember')
        if member is None:
            continue
        if not isinstance(member, str) or not _IDENTIFIER.fullmatch(member):
            raise ValueError(f'Invalid operationMember: {member!r}')
        if member in operations:
            raise ValueError(f'Distinct UI events need distinct operation properties: {member}')
        success = (event.get('success') or {}).get('actions') or []
        receiver = success[0] if len(success) == 1 else {}
        args = receiver.get('arguments') or []
        result = args[0] if len(args) == 1 else {}
        result_type = result.get('type')
        node = type_node(result_type) if isinstance(result_type, str) else None
        if (receiver.get('owner', 'model') != 'model' or result.get('source') not in {'response', 'requiresKyc', 'completed'}
                or node is None or node.has_error or text(node) != result_type.strip()):
            raise _result_error(event, member, 'Operation needs exactly one typed model success argument. '
                                'For a Unit operation use {"source":"completed","type":"Unit"}, '
                                'a Unit-parameter Kotlin receiver and matching call sites; an empty '
                                'arguments array is invalid. Repair metadata and model together')
        if re.fullmatch(r'(?:kotlin\.)?Unit\??', text(node)):
            validate_unit_completion(event)
        elif result.get('source') == 'completed':
            raise _result_error(event, member, 'source=completed is reserved for Unit; preserve '
                                'the declared non-Unit response type and its result source')
        operations[member] = f'(suspend () -> {text(node)})?'
    return operations


def _remove_hidden_visibility(edits, node):
    modifiers = child(node, 'modifiers')
    if modifiers is not None:
        for visibility in children(modifiers, 'visibility_modifier'):
            if text(visibility) in {'private', 'protected'}:
                edits.append((visibility.start_byte, visibility.end_byte, ''))


def materialize_operation_members(code, model_type, events, sources=()):
    """Generate missing properties and normalize their declaration from typed event metadata.

    Existing delegates and custom accessors carry UI behavior. Editing their declarations
    keeps observable state and adapter-ready hooks intact.
    """
    operations = _operation_types(events)
    if not operations:
        return code
    root = parse(code)
    owners = [node for node in children(root, 'class_declaration') if declaration_name(node) == model_type]
    if len(owners) != 1:
        raise ValueError(f'Cannot materialize operation properties on {model_type}: model declaration missing or ambiguous')
    owner = owners[0]
    names = type_names(root, owner)
    inherited = _inherited_members(root, owner, sources)
    literals = set(item.group(0) for item in re.finditer(r'\b[A-Za-z_]\w*\b', code))
    edits, generated = [], []
    for name, signature in operations.items():
        declarations = property_members(root, owner, name)
        if len(declarations) > 1:
            raise ValueError(f'Operation member {name} has multiple declarations')
        if not declarations:
            backing = f'_{name}BindingState'
            while backing in literals:
                backing += '_'
            literals.add(backing)
            override = 'override ' if name in inherited else ''
            generated.append(f'    private val {backing} = androidx.compose.runtime.mutableStateOf<{signature}>(null)\n'
                             f'    {override}var {name}: {signature}\n'
                             f'        get() = {backing}.value\n'
                             f'        set(value) {{ {backing}.value = value }}')
            continue
        declaration = declarations[0]
        variable = child(declaration, 'variable_declaration')
        delegate = child(declaration, 'property_delegate')
        getter, setter = child(declaration, 'getter'), child(declaration, 'setter')
        actual_type = property_type(declaration)
        expected = type_node(signature)
        has_custom_accessor = any(accessor is not None and child(accessor, 'function_body') is not None
                                  for accessor in (getter, setter))
        if actual_type is not None and type_key(actual_type, names) != type_key(expected, names) and (delegate or has_custom_accessor):
            raise ValueError(f'Operation member {name} storage must support {signature}')
        keyword = next(item for item in declaration.children if item.type in {'val', 'var'})
        setter_body = child(setter, 'function_body') if setter is not None else None
        initializer_token = next((i for i, node in enumerate(declaration.children) if node.type == '='), None)
        if (getter is not None and child(getter, 'function_body') is not None and setter_body is None
                and initializer_token is None or keyword.type == 'val' and delegate is not None):
            raise ValueError(f'Operation member {name} needs writable storage for both assignment and clearing')
        if initializer_token is not None and text(declaration.children[initializer_token + 1]) != 'null':
            raise ValueError(f'Operation member {name} must start with an empty adapter')
        _remove_hidden_visibility(edits, declaration)
        modifiers = child(declaration, 'modifiers')
        is_override = modifiers is not None and any(text(item) == 'override' for item in modifiers.named_children)
        keyword_text = 'override var' if name in inherited and not is_override else 'var'
        if text(keyword) != keyword_text:
            edits.append((keyword.start_byte, keyword.end_byte, keyword_text))
        slot_type = text(actual_type) if actual_type is not None and type_key(actual_type, names) == type_key(expected, names) else signature
        suffix = ' = null' if initializer_token is None and delegate is None and not has_custom_accessor else ''
        if text(variable) != f'{name}: {slot_type}{suffix}':
            edits.append((variable.start_byte, variable.end_byte, f'{name}: {slot_type}{suffix}'))
        if setter is not None and hidden_member(setter):
            if setter_body is None:
                edits.append((setter.start_byte, setter.end_byte, ''))
            else:
                _remove_hidden_visibility(edits, setter)
    if generated:
        declarations = '\n\n' + '\n\n'.join(generated) + '\n'
        body = child(owner, 'class_body')
        if body is None:
            edits.append((owner.end_byte, owner.end_byte, ' {' + declarations + '}'))
        else:
            opening = body.children[0].end_byte
            edits.append((opening, opening, declarations))
    source = code.encode('utf-8')
    for start, end, replacement in sorted(edits, reverse=True):
        source = source[:start] + replacement.encode('utf-8') + source[end:]
    return source.decode('utf-8')
