"""Map KYC form values to confirmed SDK request fields."""

import json
import re


_FIELD_ALIASES = {
    'dateofbirth': 'birthday',
    'educationdegree': 'educationType',
    'region': 'province',
    'workstatus': 'workStatus',
    'monthlyincome': 'income',
}
_PROFILE_ALIASES = {
    'dateofbirth': 'birthday', 'educationdegree': 'educationType',
    'workstatus': 'jobInfo.workStatus', 'monthlyincome': 'jobInfo.income', 'region': 'province',
}
_CONTACT_FIELDS = {'name': 'name', 'phone': 'mobile', 'mobile': 'mobile',
                   'relationship': 'relation', 'relation': 'relation'}
_STAGE_OBJECTS = {'personal': 'userInfo', 'work': 'userJobInfo', 'family': ''}


def _key(value):
    return re.sub(r'[^a-z0-9]', '', value.casefold())


def country_field_targets(appid, resource=None):
    """Select aliases for this app. Reserve country-owned fields against global inference."""
    from .common_utils import bundled_resource, match_app_country

    if resource is None:
        resource = json.loads(bundled_resource('resources/shared_business_binding_rules.json').read_text(encoding='utf-8'))
    countries = resource.get('kycCountryFields', {})
    country = match_app_country(appid, countries)
    selected = {_key(name): rule for name, rule in countries.get(country, {}).items()}
    return {_key(name): selected.get(_key(name)) for fields in countries.values() for name in fields}


def profile_field_candidates(field, country_fields, explicit):
    if field in explicit:
        return [explicit[field]]
    normalized = _key(field)
    if normalized in country_fields:
        rule = country_fields[normalized] or {}
        return [rule['response']] if rule.get('response') else []
    contact = contact_target(normalized, 'contactInfo')
    return list(dict.fromkeys(item for item in (field, _PROFILE_ALIASES.get(normalized), contact) if item))


def contact_target(normalized, collection):
    contact = re.fullmatch(r'(first|second|third)contact(name|phone|mobile|relationship|relation)', normalized)
    if not contact:
        return None
    ordinal, member = contact.groups()
    index = ('first', 'second', 'third').index(ordinal)
    return f'{collection}[{index}].{_CONTACT_FIELDS[member]}'


def request_projection(api, stage, fields, explicit=None, *, country_fields=None):
    """Return field -> SDK path, using indexed paths for repeated contacts."""
    paths = {field['path']: field for field in api.get('requestFields', [])}
    scalar = {path for path, field in paths.items()
              if not field.get('isList') and field.get('type') not in {'Object', 'List'}}
    result = {}
    country_fields = country_fields or {}
    for field in fields:
        if re.fullmatch(r'[A-Za-z_]\w*', field) is None:
            raise ValueError('Invalid KYC form field identity')
        target = (explicit or {}).get(field)
        if target is None:
            normalized = _key(field)
            rule = country_fields.get(normalized) or {}
            if normalized in country_fields and not rule.get('request'):
                raise ValueError(f'KYC field {field} needs a confirmed country-specific SDK request mapping')
            target = contact_target(normalized, 'updateList')
            if target is None:
                expected_group = _STAGE_OBJECTS.get(stage)
                if stage == 'combined':
                    if normalized in {'workstatus', 'monthlyincome'}:
                        expected_group = 'userJobInfo'
                    elif normalized in _FIELD_ALIASES or normalized in country_fields or normalized in {'firstname', 'middlename', 'lastname', 'gender', 'city'}:
                        expected_group = 'userInfo'
                candidates = [rule['request']] if rule else [field, _FIELD_ALIASES.get(normalized)]
                matches = []
                for name in filter(None, candidates):
                    matches = [path for path in scalar if not path.startswith('updateList.')
                               and (path == name or _key(path.rsplit('.', 1)[-1]) == _key(name))]
                    if matches:
                        break
                if len(matches) > 1 and expected_group:
                    matches = [path for path in matches if path.startswith(expected_group + '.')]
                if len(matches) != 1:
                    raise ValueError(f'KYC field {field} needs a confirmed SDK request mapping')
                target = matches[0]
        if (not isinstance(target, str) or re.sub(r'\[\d+\]', '', target) not in scalar
                or target in result.values()):
            raise ValueError(f'KYC field {field} has an invalid or duplicate SDK request mapping')
        result[field] = target
    if not result:
        raise ValueError('KYC submission has no mapped input fields')
    return result


def kotlin_request(api, projection):
    """Emit native SDK constructors from the confirmed SDK request shape."""
    from .app_binding_code_generator import kotlin_type
    from .protobuf_bindings import protobuf_accessor

    leaves = {field['path']: field for field in api.get('requestFields', [])}
    proto = api.get('_protobufRequest')
    schemas = api.get('_protobufNestedRequests', {})
    tree = {}
    for form_field, path in projection.items():
        node = tree
        parts = path.split('.')
        for part in parts[:-1]:
            node = node.setdefault(part, {})
        node[parts[-1]] = form_field

    def expression(form_field, sdk_path):
        typ = kotlin_type(leaves[sdk_path]['type'])
        expression = f'(kycDraft[{json.dumps(form_field)}] as? String)'
        if typ == 'String' and 'dd/mm/yyyy' in (leaves[sdk_path].get('description') or '').lower():
            return expression + '''?.let { date ->
    val format = java.time.format.DateTimeFormatter.ofPattern("dd/MM/uuuu", java.util.Locale.ROOT)
        .withResolverStyle(java.time.format.ResolverStyle.STRICT)
    val parsed = if ('/' in date) java.time.LocalDate.parse(date, format) else java.time.LocalDate.parse(date)
    parsed.format(format)
}'''
        conversion = {'String': '', 'Long': '?.toLong()', 'Int': '?.toInt()',
                      'Double': '?.toDouble()', 'Boolean': '?.toBooleanStrict()'}
        if typ not in conversion:
            raise ValueError(f'Unsupported KYC request field type: {typ}')
        return expression + conversion[typ]

    def encode(node, klass, descriptor=None, parent=''):
        values, repeated = [], {}
        for part, value in node.items():
            field, _, index = part.partition('[')
            path = f'{parent}{field}'
            wire = descriptor.get(field) if descriptor is not None else None
            if descriptor is not None and not wire:
                raise ValueError(f'KYC SDK request field missing from Protobuf schema: {path}')
            if isinstance(value, dict):
                if wire and wire.get('repeated') != bool(index):
                    raise ValueError(f'KYC SDK request cardinality mismatch: {path}')
                if wire:
                    child = schemas.get(wire['type'].rsplit('.', 1)[-1])
                    if not child:
                        raise ValueError(f'KYC SDK nested request type is missing: {path}')
                    expr = encode(value, child['class'], child['fields'], path + '.')
                else:
                    name = field[:1].upper() + field[1:]
                    if index:
                        name = name[:-4] + 'ListItem' if name.endswith('List') else name + 'Item'
                    expr = encode(value, klass + name, parent=path + '.')
            else:
                expr = expression(value, path)
            if index:
                repeated.setdefault(field, []).append((int(index[:-1]), expr))
            elif wire:
                accessor = protobuf_accessor(wire['wire'])
                values.append(f'set{accessor}({expr})' if isinstance(value, dict)
                              else f'{expr}?.let {{ set{accessor}(it) }}')
            else:
                values.append(f'`{field}` = {expr}')
        for field, entries in repeated.items():
            expressions = ', '.join(expr for _, expr in sorted(entries))
            if descriptor is not None:
                values.append(f'addAll{protobuf_accessor(descriptor[field]["wire"])}(listOf({expressions}))')
            else:
                values.append(f'`{field}` = listOf({expressions})')
        if descriptor is not None:
            return klass + '.newBuilder().apply {\n' + '\n'.join(values) + '\n}.build()'
        return klass + '(\n' + ',\n'.join(values) + '\n)'

    return encode(tree, proto['class'], proto['fields']) if proto else encode(tree, api['requestEntity'])
