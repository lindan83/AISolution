"""Fixed page-entry execution policies for Compose content events."""

import re

from .kotlin_source import (
    callee, child, declaration_name, functions, parse, property_type,
    reachable_bodies, text, walk, members, type_names, type_key,
    containing_type, local_declarations, local_declaration,
)
from .operation_members import RESULT_RULES, validate_unit_completion


HOST_DISPATCH_ROLES = frozenset({'permission_notice', 'personal_profile'})
CONTENT_ROLES = HOST_DISPATCH_ROLES | {'kyc_profile', 'home_profile'}
RULES = '''
COMPOSE CONTENT PAGE-ENTRY CONTRACT v1 (shared plan, page batches and source repairs):
- permission_notice and personal_profile use host dispatch only. The trigger is onLoad
  with a real zero-argument model method and NO operationMember. The local method only
  initializes page state; integration invokes the backend and the declared receivers.
  Do not declare or require a loading operation property in shared interfaces for these
  events. An already retained interface property may remain declared and unbound in the
  model for source compatibility, but must never be invoked by the local entry callback.
- kyc_profile may use its declared nullable suspend adapter; home_profile uses its
  declared nullable suspend adapter. These do not change the host-dispatch policy above.
- Every content entry uses exactly one top-level val entry = model::actualMethod in its
  recorded composable, then calls entry() directly once in LaunchedEffect(model).
  Preserve the model key. Do not replace this with an unused reference, a render-time
  call, a click callback, a loop, a conditional block or a different effect key.
- permission_notice publishes the non-null String response field data and its actual
  HTML receiver, error receiver and permissionAgreeGate. Keep system permission actions
  separate. The framework owns the independent Agree timer.
- When host-dispatch metadata incorrectly includes operationMember, repair BOTH the
  event trigger and its local model method. Removing metadata while keeping adapter
  dispatch in the method is invalid. Keep real receiver state writes and rendered UI.
- LOCAL SCROLL RESET v1: a host-dispatched entry may reset a model-owned native
  ScrollState to zero using viewModelScope.launch { actualScrollState.scrollTo(0) }.
  The coroutine uses its default context and contains only that one scroll reset.
  The state is an immutable model property constructed as native ScrollState(0).
  This is local UI initialization. Do not use this coroutine for adapters, receivers,
  delays, timer creation, arbitrary helpers, nonzero scroll targets or background work.
''' + RESULT_RULES


def validate_metadata(event, role):
    if role not in CONTENT_ROLES:
        return
    trigger = event.get('trigger') or {}
    if trigger.get('kind') != 'onLoad':
        raise ValueError(f'{role} requires trigger.kind=onLoad')
    if role in HOST_DISPATCH_ROLES and 'operationMember' in trigger:
        raise ValueError(f'{role} uses host dispatch; remove trigger.operationMember and adapter '
                         'execution from the local model entry method; preserve result/error receivers')
    if role == 'home_profile':
        if not trigger.get('operationMember'):
            raise ValueError('home_profile requires its explicit nullable suspend Unit operationMember')
        validate_unit_completion(event)


def validate_entry(body, model, method, vm, role, event=None):
    """Check actual once-per-entry invocation, rather than just reference presence."""
    if role not in CONTENT_ROLES:
        return
    targets = [f for f in functions(vm) if f['name'] == method]
    if len(targets) != 1 or targets[0]['parameters']:
        raise ValueError(f'{role} needs one zero-argument model page-entry method: {method}')
    root = parse('fun verifyEntry() {' + body + '\n}')
    block = child(child(root.named_children[0], 'function_body'), 'block')
    compact = lambda node: re.sub(r'\s+', '', text(node))
    references = [node for node in walk(block) if node.type == 'navigation_expression'
                  and compact(node) == f'{model}::{method}']
    aliases = [node for node in block.named_children if node.type == 'property_declaration'
               and any(c.type == 'val' for c in node.children)
               and compact(node.named_children[-1]) == f'{model}::{method}']
    if len(references) != 1 or len(aliases) != 1:
        raise ValueError(f'{role} needs one top-level val reference to {model}::{method}')
    alias = declaration_name(child(aliases[0], 'variable_declaration'))
    uses = [node for node in walk(block) if node.type == 'identifier' and text(node) == alias
            and not aliases[0].start_byte <= node.start_byte < aliases[0].end_byte]
    if any(node.type == 'call_expression' and re.sub(r'\s+', '', text(callee(node))) == f'{model}.{method}'
           for node in walk(block)):
        raise ValueError(f'{role} must invoke the recorded entry val; extra direct model calls are invalid')
    calls = [node for node in uses if node.parent.type == 'call_expression'
             and callee(node.parent) == node
             and text(child(node.parent, 'value_arguments')) == '()']
    if len(uses) != 1 or len(calls) != 1:
        raise ValueError(f'{role} must invoke its entry val exactly once, with no extra aliases or callbacks')
    invocation = calls[0].parent
    if invocation.parent.type != 'lambda_literal':
        raise ValueError(f'{role} entry must be directly invoked in LaunchedEffect({model})')
    annotated = invocation.parent.parent
    effect = annotated.parent
    if (annotated.type != 'annotated_lambda' or effect.type != 'call_expression'
            or effect.parent != block
            or text(callee(effect)) not in {'LaunchedEffect', 'androidx.compose.runtime.LaunchedEffect'}):
        raise ValueError(f'{role} entry must be directly invoked in LaunchedEffect({model})')
    effect_call = effect.named_children[0]
    if compact(child(effect_call, 'value_arguments')) != f'({model})':
        raise ValueError(f'{role} page-entry effect must use the model as its sole key')
    if role in HOST_DISPATCH_ROLES:
        receivers = {action.get('method') for outcome in ('success', 'failure')
                     for action in (event or {}).get(outcome, {}).get('actions', [])}
        validate_local_initialization(vm, method, role, targets[0], receivers)


def validate_local_initialization(vm, method, role, target, receivers):
    """Verify local UI work separately from host-owned dispatch, including in helpers."""
    operations = set()
    for prop in walk(parse(vm)):
        if prop.type != 'property_declaration' or child(prop, 'variable_declaration') is None:
            continue
        slot = property_type(prop)
        if slot is not None and any(n.type == 'function_type' for n in walk(slot)):
            operations.add(declaration_name(child(prop, 'variable_declaration')))
    for body in reachable_bodies(vm, method, target):
        declarations = local_declarations(list(walk(body)))
        for node in walk(body, stop={'string_literal', 'line_comment', 'multiline_comment'}):
            if node.type == 'identifier' and text(node) in operations:
                raise ValueError(f'{role} local page-entry method must only initialize state; '
                                 f'operation slot {text(node)} is owned by host dispatch')
            if node.type == 'call_expression':
                name = text(callee(node)).rsplit('.', 1)[-1]
                if name == 'launch' and _local_scroll_reset(node, vm, declarations):
                    continue
                if name in receivers | {'launch', 'async', 'runBlocking'} or name.startswith('prototypeBusiness'):
                    raise ValueError(f'{role} local page-entry method must only initialize state; '
                                     f'{name} is outside its fixed lifecycle contract')


def _local_scroll_reset(node, vm, declarations):
    """Allow only a source-typed native scroll reset in the default UI coroutine."""
    call = node
    if (node.parent is not None and node.parent.type == 'call_expression'
            and node.parent.named_children[0] == node):
        call = node.parent  # Parentheses and trailing lambda form nested calls.
    if text(callee(call)) != 'viewModelScope.launch':
        return False
    if call.parent.type != 'block' or call.parent.parent.type != 'function_body':
        return False
    args = child(node, 'value_arguments')
    if args is None and call.named_children[0].type == 'call_expression':
        args = child(call.named_children[0], 'value_arguments')
    if args is not None and args.named_children:
        return False
    lambdas = [part for part in call.named_children if part.type == 'annotated_lambda']
    if len(lambdas) != 1:
        return False
    body = child(lambdas[0], 'lambda_literal')
    statements = [part for part in body.named_children
                  if part.type not in {'line_comment', 'multiline_comment'}]
    if len(statements) != 1 or statements[0].type != 'call_expression':
        return False
    reset = statements[0]
    access = callee(reset)
    parts = access.named_children
    if (access.type != 'navigation_expression' or len(parts) != 2
            or parts[0].type != 'identifier' or text(parts[1]) != 'scrollTo'
            or re.sub(r'\s+', '', text(child(reset, 'value_arguments'))) != '(0)'
            or local_declaration(parts[0], declarations) is not None):
        return False
    owner = containing_type(node)
    if owner is None:
        return False
    model_members = members(owner)
    # A custom scope/extension cannot masquerade as the AndroidX UI scope.
    if any(part.type == 'property_declaration' and
           declaration_name(child(part, 'variable_declaration')) == 'viewModelScope'
           for part in model_members):
        return False
    scope = callee(call).named_children[0]
    if local_declaration(scope, declarations) is not None:
        return False
    root = parse(vm)
    names = type_names(root, owner)
    parents = child(owner, 'delegation_specifiers')
    if parents is None or not any(part.type == 'user_type' and
                                 type_key(part, names) == 'androidx.lifecycle.ViewModel'
                                 for part in walk(parents)):
        return False
    imports = {text(child(part, 'qualified_identifier')) for part in root.named_children if part.type == 'import'}
    if not {'androidx.lifecycle.viewModelScope', 'kotlinx.coroutines.launch'} <= imports:
        return False
    if any(part.type == 'property_declaration' and
           declaration_name(child(part, 'variable_declaration')) == 'viewModelScope'
           for part in root.named_children):
        return False
    if any(part.type == 'function_declaration' and declaration_name(part) == 'launch' for part in walk(root)):
        return False
    properties = [part for part in model_members if part.type == 'property_declaration'
                  and declaration_name(child(part, 'variable_declaration')) == text(parts[0])]
    if len(properties) != 1:
        return False
    prop = properties[0]
    if (not any(part.type == 'val' for part in prop.children)
            or child(prop, 'getter') is not None or child(prop, 'property_delegate') is not None):
        return False
    initial = prop.named_children[-1]
    if initial.type != 'call_expression':
        return False
    constructor = text(callee(initial))
    native_type = 'androidx.compose.foundation.ScrollState'
    if names.get(constructor, constructor) != native_type:
        return False
    actual_type = property_type(prop)
    return ((actual_type is None or type_key(actual_type, names) == native_type)
            and re.sub(r'\s+', '', text(child(initial, 'value_arguments'))) == '(0)')
