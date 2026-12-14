"""Install Android Views business operations through the framework's fixed port."""

import hashlib
import json
import re
from pathlib import Path

from .common_utils import bundled_resource
from .ui_render_evidence import android_business_calls
from .integration_contracts import _matches_shared_intent, framework2_actions, startup_interaction_id
from .kyc_bindings import country_field_targets, profile_field_candidates, request_projection
from .protobuf_bindings import protobuf_contracts, protobuf_response_fields
from .protocol_literals import protect_protocol_literals, verify_protocol_literals

KEY = 'nativeBusinessContract'
_SIMPLE = {
    'permission.notice.load', 'auth.mobile.check_registration', 'app.version.check',
    'loan.home.refresh', 'loan.repayment.refresh', 'account.profile.load', 'home.profile.load',
    'kyc.profile.load', 'kyc.combined.save', 'kyc.personal.save', 'kyc.work.save', 'kyc.family.save',
}
_AUTH = {
    'auth.otp.send': ('/security/initDeviceSeed', '/security/getSmsCode'),
    'auth.otp.authenticate': ('/security/loginBySmsCode', '/security/verifySmsCodeForOTP',
                              '/security/register', '/user/getUserFullInfo'),
}
_REQUEST_FIELDS = {
    '/util/getVersion': {'version'},
    '/security/getWebPageContent': {'pageType'},
    '/security/checkMobileRegister': {'mobile', 'country'},
    '/security/initDeviceSeed': {'deviceId'},
    '/security/getSmsCode': {'mobile', 'country', 'scenes', 'deviceId', 'anonymousToken', 'time', 'smsType'},
    '/security/loginBySmsCode': {'mobile', 'smsCode'},
    '/security/verifySmsCodeForOTP': {'mobile', 'country', 'smsCode'},
    '/security/register': {'mobile', 'country', 'smsCode', 'notPasswordReq'},
}
_RESPONSE_FIELDS = {
    '/security/checkMobileRegister': {'registerFlag': 'bool'},
    '/security/verifySmsCodeForOTP': {'flag': 'bool'},
    '/security/initDeviceSeed': {'seed': 'string'},
    '/security/loginBySmsCode': {'token': 'string'},
    '/security/register': {'token': 'string'},
    '/user/getUserFullInfo': {'rewrite': 'string'},
}


def _quote(value, language):
    value = json.dumps(value, ensure_ascii=False)
    return value.replace('$', r'\$') if language == 'kotlin' else value


def _map(values, language):
    if language == 'kotlin':
        return 'mapOf(' + ', '.join(f'{_quote(key, language)} to {_quote(value, language)}'
                                  for key, value in values.items()) + ')'
    return 'strings(' + ', '.join(_quote(item, language) for pair in values.items() for item in pair) + ')'


def _read_input(project, manifest, language):
    contract = manifest[KEY]
    namespace = manifest.get('namespace', '')
    if not re.fullmatch(r'[A-Za-z_]\w*(?:\.[A-Za-z_]\w*)*', namespace):
        raise ValueError('Invalid Android business namespace')
    extension = 'java' if language == 'java' else 'kt'
    path = f'app/src/main/java/{namespace.replace(".", "/")}/builder2/Builder2Business.{extension}'
    if contract.get('version') != 1 or contract.get('language') != language or contract.get('path') != path:
        raise ValueError('Invalid Android business contract')
    source = project / path
    if not source.is_file() or hashlib.sha256(source.read_bytes()).hexdigest() != contract.get('sha256'):
        raise ValueError('Builder-owned Android business port missing or changed')
    verify_native_business_calls(project, manifest, language)
    return source, namespace


def verify_native_business_calls(project, manifest, language):
    extension = 'java' if language == 'java' else 'kt'
    root = (project / 'app/src/main').resolve()
    calls_by_source = {}
    for interaction, owner in manifest[KEY]['calls'].items():
        target = (project / owner).resolve()
        if not target.is_relative_to(root) or target.suffix != '.' + extension or not target.is_file():
            raise ValueError(f'Invalid source owner for Android business interaction {interaction}')
        if target not in calls_by_source:
            calls_by_source[target] = set(android_business_calls(target.read_text(encoding='utf-8')))
        if interaction not in calls_by_source[target]:
            raise ValueError(f'Android business source call is missing: {interaction}')


def _sdk_api(apis, origin):
    matches = [api for api in apis if api.get('originUri') == origin]
    if len(matches) != 1:
        raise ValueError(f'Android business rule needs one SDK endpoint {origin}')
    api, = matches
    request, response = api.get('_protobufRequest'), api.get('_protobufResponse')
    if not request or not response or not {'code', 'msg'}.issubset(response['fields']):
        raise ValueError(f'Android business endpoint lacks a confirmed Protobuf envelope: {origin}')
    if missing := _REQUEST_FIELDS.get(origin, set()) - request['fields'].keys():
        raise ValueError(f'Android request fields missing for {origin}: {sorted(missing)}')
    data = protobuf_response_fields(api)
    for name, typ in _RESPONSE_FIELDS.get(origin, {}).items():
        if data.get(name, {}).get('type') != typ:
            raise ValueError(f'Android response field {name} needs type {typ} for {origin}')
    return api


def _profile_projection(api, action, country):
    fields = {field['path'] for field in api.get('responseFields', [])
              if field.get('type') not in {'Object', 'List', 'ByteArray'}}
    explicit = (action.get('actionParameters') or {}).get('kycResponseFields') or {}
    values = {}
    for field in action.get('contentEvidence', []):
        result = next((path for path in profile_field_candidates(field, country, explicit)
                       if re.sub(r'\[\d+\]', '', path) in fields), None)
        if result:
            values[field] = result
    return values


def _operation(key, action, rules, apis, country):
    rule = rules[key]
    origins = _AUTH.get(key) or tuple(step['originUri'] for step in rule['steps'])
    sdk = [_sdk_api(apis, origin) for origin in origins]
    params = action.get('actionParameters') or {}
    paths = {}
    if rule.get('policy') == 'kyc_submit':
        paths = request_projection(sdk[0], action['kycSubmitStage'], action.get('kycFields', []),
                                   params.get('kycRequestFields'), country_fields=country)
        dates = {field['path'] for field in sdk[0].get('requestFields', [])
                 if 'dd/mm/yyyy' in str(field.get('description') or '').lower()}
        paths = {field: 'ddmmyyyy:' + path if re.sub(r'\[\d+\]', '', path) in dates else path
                 for field, path in paths.items()}
    elif key == 'kyc.profile.load':
        paths = _profile_projection(sdk[0], action, country)
    elif key == 'account.profile.load':
        mask = action.get('profilePhoneMask') or {}
        paths = {
            'greetingField': action.get('profileGreetingField') or 'firstName',
            'greetingPrefix': 'Hello',
            'maskPrefix': str(mask.get('visiblePrefixDigits', '')),
            'maskGroups': ','.join(map(str, mask.get('groups', []))),
            'dialCode': str(mask.get('dialCode', '')),
            'trunkPrefix': str(mask.get('localTrunkPrefix', '')),
        }
    return sdk, paths


def wire_native_business(project, manifest, api_manifest, language):
    port, namespace = _read_input(project, manifest, language)
    source_root = project / 'app'
    messages = protobuf_contracts(source_root)
    resource = json.loads(bundled_resource('resources/shared_business_binding_rules.json').read_text())
    rules = {rule['actionKey']: rule for rule in resource['rules']}
    country = country_field_targets(manifest.get('appid', ''), resource)
    navigation = manifest.get('interactionNavigation') or {}
    start = startup_interaction_id(navigation)
    report = {'wired': [], 'unresolved': [], 'generatedFiles': []}
    endpoints = {}
    operations = {}
    quote = lambda value: _quote(value, language)
    for action in framework2_actions(manifest):
        interaction = action['id']
        if interaction not in manifest[KEY]['calls'] or interaction in operations:
            continue
        keys = [key for key in _SIMPLE | _AUTH.keys()
                if key in rules and _matches_shared_intent(action, rules[key]['match'], start)]
        try:
            if len(keys) != 1:
                raise ValueError('No unique Android business rule for the confirmed UI call')
            key, = keys
            apis, projection = _operation(key, action, rules, api_manifest['apis'], country)
            origins = [api['originUri'] for api in apis]
            endpoints.update(zip(origins, apis))
            operations[interaction] = (key, origins, projection, action)
            report['wired'].append({'bindingId': interaction, 'interactionId': interaction, 'actionKey': key,
                                    'screen': action.get('screen'), 'apis': origins, 'status': 'wired',
                                    'source': manifest[KEY]['calls'][interaction]})
        except (AttributeError, KeyError, TypeError, ValueError) as error:
            report['unresolved'].append({'bindingId': interaction, 'interactionId': interaction, 'reason': str(error)})
    if not operations:
        return report

    sdk_package = api_manifest['packageName']
    sdk_name = api_manifest['sdkName']
    client = ''
    if language == 'kotlin':
        from .app_binding_code_generator import infer_network_utils_client_expression
        client = f'{sdk_package}.' + infer_network_utils_client_expression(project, sdk_package, sdk_name)
    schema_cases = []
    sdk_cases = []
    referenced_messages = set()
    for origin, api in endpoints.items():
        req = api['_protobufRequest']['class']
        response = api['_protobufResponse']['class']
        reference = f'{sdk_package}.generated.{api["id"]}Api'
        referenced_messages.update((req, response))
        if language == 'kotlin':
            sdk_cases.append(f'        {quote(api["id"])} -> {reference}(client).execute(request({req}.newBuilder(), values) as {req})')
        else:
            sdk_cases.append(f'            case {quote(api["id"])}: return new {reference}(client).execute(({req}) request({req}.newBuilder(), values));')
    # Resolve the recursive request/response schema only for endpoints used by these actions.
    by_name = {item['class']: item for item in messages.values()}
    while referenced_messages:
        name = min(referenced_messages)
        referenced_messages.remove(name)
        if name not in by_name:
            continue
        schema = by_name.pop(name)
        for field in schema['fields'].values():
            nested = messages.get(field['type'].rsplit('.', 1)[-1])
            if nested and nested['class'] in by_name:
                referenced_messages.add(nested['class'])
        originals = {field['wire']: field_name for field_name, field in schema['fields'].items()}
        short = name.rsplit('.', 1)[-1]
        mapping = _map(originals, language)
        schema_cases.append((f'        {quote(short)} -> {mapping}' if language == 'kotlin' else
                             f'            case {quote(short)}: return {mapping};'))

    dispatch = []
    for interaction, (key, origins, paths, action) in operations.items():
        role = rules[key].get('policy') if key not in _AUTH else key
        if key == 'loan.repayment.refresh':
            role = 'repayment'
        elif key == 'kyc.profile.load' and action.get('kycCacheOnly'):
            role = 'kyc_cached_profile'
        ids = [endpoints[origin]['id'] for origin in origins]
        args = ', '.join((quote(role), quote(ids[0]), quote(ids[1] if len(ids) > 1 else ''),
                          _map(paths, language)))
        dispatch.append(f'        {quote(interaction)} -> operation(context, values, {args})' if language == 'kotlin' else
                        f'            case {quote(interaction)}: return operation(context, values, {args});')
    template = bundled_resource('resources/android_business_port.' + ('java' if language == 'java' else 'kt') + '.txt')
    content = template.read_text(encoding='utf-8')
    values = {
        'PACKAGE': namespace + '.builder2', 'SDK_PACKAGE': sdk_package, 'SDK_NAME': sdk_name,
        'CLIENT': client,
        'SCHEMA': '\n'.join(schema_cases), 'SDK_CASES': '\n'.join(sdk_cases), 'ACTIONS': '\n'.join(dispatch),
        'COUNTRY': quote((manifest.get('localConfig') or {}).get('countryDialCode', '')),
        'REGISTER_API': quote(endpoints.get('/security/register', {}).get('id', '')),
        'PROFILE_API': quote(endpoints.get('/user/getUserFullInfo', {}).get('id', '')),
    }
    source = re.sub(r'__(\w+)__', lambda match: values[match[1]], content)
    source = protect_protocol_literals(source, language)
    # An old SDK may still expose endpoint names in class identifiers. Encoding
    # literals cannot fix those types; require a matching hardened SDK instead.
    for origin in endpoints:
        leaf = origin.rsplit('/', 1)[-1]
        if origin in source or (len(leaf) >= 8 and leaf.lower() in source.lower()):
            raise ValueError('SDK exposes original endpoint identifiers; regenerate the SDK before integration')
    port.write_text(source, encoding='utf-8')
    report['protocolLiteralProtection'] = {'status': 'passed', 'version': 1,
                                          'path': port.relative_to(project).as_posix()}
    report['protectedSources'] = {port.relative_to(project).as_posix(): hashlib.sha256(source.encode()).hexdigest()}
    report['generatedFiles'].append(str(port))
    return report


def verify_native_protocol_protection(project, report):
    protection = report.get('protocolLiteralProtection')
    if protection:
        source = project / protection['path']
        verify_protocol_literals(source.read_text(encoding='utf-8'))
