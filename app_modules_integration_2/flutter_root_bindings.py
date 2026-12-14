"""Install SDK operations into a Flutter host that exposes typed startup/auth ports."""

import json
import hashlib
import posixpath
import re
from pathlib import Path

from .common_utils import bundled_resource
from .integration_contracts import _matches_shared_intent, framework2_actions, startup_interaction_id
from .kyc_bindings import country_field_targets, profile_field_candidates, request_projection
from .ui_render_evidence import DISCONNECTED, flutter_required_ports, flutter_root_forwarding
from .flutter_protocol_literals import protect_dart_protocol, protect_kotlin_bridge, protocol_fields, verify_dart_protocol


_ACTIONS = {
    'permission.notice.load': ('/security/getWebPageContent',),
    'auth.mobile.check_registration': ('/security/checkMobileRegister',),
    'auth.otp.send': ('/security/initDeviceSeed', '/security/getSmsCode'),
    'auth.otp.authenticate': ('/security/loginBySmsCode', '/security/verifySmsCodeForOTP',
                              '/security/register', '/user/getUserFullInfo'),
}
_ACCOUNT_ACTIONS = {
    'account.profile.load': ('/user/getUserInfo',),
    'home.profile.load': ('/user/getUserInfo',),
    'loan.home.refresh': ('/apply/getLoanCreditInfo',),
}
_KYC_ACTION = 'kyc.combined.save'
_KYC_SUBMIT = {
    'kyc.personal.save': ('personal', 'submitPersonal', '/user/updateUserInfo'),
    'kyc.work.save': ('work', 'submitWork', '/user/updateJobInfo'),
    'kyc.family.save': ('family', 'submitFamily', '/user/updateContactList', '/user/finishPersonalInfo'),
    _KYC_ACTION: ('combined', 'submitCombined', '/user/updateUserInfoAll', '/user/finishPersonalInfo'),
}
_MODERN_ACTIONS = {
    **_ACTIONS, **_ACCOUNT_ACTIONS,
    'app.version.check': ('/util/getVersion',),
    'loan.repayment.refresh': ('/loan/listUnpaidOffSummary',),
    'kyc.profile.load': ('/user/getUserFullInfo',),
    **{key: tuple(values[2:]) for key, values in _KYC_SUBMIT.items()},
}
PROVIDER = 'lib/shared/contracts/business_provider.dart'
ROOT_PORT = 'lib/shared/contracts/root_ui_bindings.dart'
FLUTTER_BUSINESS_KEY = 'flutterBusinessContract'
_REQUESTS = {
    '/security/getWebPageContent': {'pageType'},
    '/security/checkMobileRegister': {'mobile', 'country'},
    '/security/initDeviceSeed': {'deviceId'},
    '/security/getSmsCode': {'mobile', 'country', 'scenes', 'deviceId', 'anonymousToken', 'time', 'smsType'},
    '/security/loginBySmsCode': {'mobile', 'smsCode'},
    '/security/verifySmsCodeForOTP': {'mobile', 'country', 'smsCode'},
    '/security/register': {'mobile', 'country', 'smsCode', 'notPasswordReq'},
    '/user/getUserFullInfo': set(),
    '/user/getUserInfo': set(),
    '/apply/getLoanCreditInfo': set(),
    '/util/getVersion': {'version'},
}


def _typed_port_source(sources, *classes):
    matches = [path for path, text in sources.items()
               if all(re.search(r'\bclass\s+' + name + r'\b', text) for name in classes)]
    if len(matches) != 1:
        raise ValueError('Expected one Flutter source library for ' + ', '.join(classes))
    return matches[0]


def _protobuf_fields(proto, message):
    source = re.search(r'(?ms)^class ' + re.escape(message) + r'\b.*?^}', proto)
    if not source:
        raise ValueError(f'Missing Dart SDK message type {message}')
    return {name: (wire, typ) for name, typ, wire in re.findall(
        r'(?m)^\s*///[ \t]+(\w+)[ \t]*\n\s*@\$pb\.TagNumber\(\d+\)\s+(\S+)\s+get\s+(\w+)',
        source[0],
    )}


def _kyc_proto_json(api, projection, proto, message):
    """Render a typed Protobuf JSON request from the approved form projection."""
    leaves = {row['path']: row for row in api.get('requestFields', [])}
    tree = {}
    for field, path in projection.items():
        node = tree
        parts = path.split('.')
        for part in parts[:-1]:
            node = node.setdefault(part, {})
        node[parts[-1]] = field

    def encode(node, message_type, prefix='', indent='            '):
        fields = _protobuf_fields(proto, message_type)
        items, repeated = [], {}
        entry_indent = indent + '  '
        for part, value in node.items():
            name, _, index = part.partition('[')
            path = prefix + name
            wire, typ = fields.get(name, (None, None))
            if wire is None:
                raise ValueError(f'KYC SDK request field missing from Dart schema: {path}')
            collection = re.fullmatch(r'\$pb\.PbList<(\w+)>', typ)
            if bool(index) != bool(collection):
                raise ValueError(f'KYC Dart SDK request cardinality mismatch: {path}')
            if isinstance(value, dict):
                child_indent = entry_indent + ('  ' if collection else '')
                child = encode(value, collection[1] if collection else typ, path + '.', child_indent)
                if collection:
                    repeated.setdefault(wire, []).append((int(index[:-1]), child))
                else:
                    items.append(f'{json.dumps(wire)}: {child}')
                continue
            key = json.dumps(value)
            field_type = leaves[path]['type']
            expr = f'values[{key}]! as String'
            if field_type == 'String':
                if 'dd/mm/yyyy' in leaves[path].get('description', '').lower():
                    expr = f'_kycBirthday({expr})'
            elif field_type in ('Int', 'Long', 'Double', 'Boolean'):
                parser = {'Int': 'int', 'Long': 'BigInt', 'Double': 'double', 'Boolean': 'bool'}[field_type]
                expr = f'{parser}.parse({expr})'
                if field_type == 'Long':
                    expr += '.toString()'
            else:
                raise ValueError(f'Unsupported KYC Dart SDK request field type: {field_type}')
            items.append(f'if (values.containsKey({key})) {json.dumps(wire)}: {expr}')
        for wire, entries in repeated.items():
            children = ''.join(f'{entry_indent}  {child},\n' for _, child in sorted(entries))
            items.append(f'{json.dumps(wire)}: [\n{children}{entry_indent}].where((item) => item.isNotEmpty).toList()')
        body = ''.join(f'{entry_indent}{item},\n' for item in items)
        return '<String, Object?>{\n' + body + indent + '}'

    return encode(tree, message)


def _protobuf_call(lib, sdk_package, api, kyc_projection=None, *, response_keys=None):
    origin = api['originUri']
    if api.get('protocol') != 'PROTOBUF':
        raise ValueError(f'Expected a Dart Protobuf API contract for {origin}')
    wrappers = [path for path in (lib / 'generated').glob('*_api.dart')
                if re.search(r'\bclass\s+' + re.escape(api['id']) + r'Api\b', path.read_text())]
    if len(wrappers) != 1:
        raise ValueError(f'Expected one Dart SDK wrapper for {origin}')
    wrapper, = wrappers
    text = wrapper.read_text()
    request = re.search(r'\bexecute\(\s*(\w+)\s+\w+\)', text)
    schema = re.search(r"""import\s+['"]([^'"]+\.pb\.dart)['"]""", text)
    if not request or not schema:
        raise ValueError(f'Missing compiled request schema for {origin}')
    proto_path = (wrapper.parent / schema[1]).resolve()
    proto = proto_path.read_text()
    fields = {name: wire for name, (wire, _) in _protobuf_fields(proto, request[1]).items()}
    required_fields = _REQUESTS.get(origin, set())
    if not required_fields <= fields.keys():
        raise ValueError(f'Missing named request fields for {origin}: {sorted(required_fields - fields.keys())}')
    include = [f'package:{sdk_package}/{source.relative_to(lib).as_posix()}'
               for source in (wrapper, proto_path)]
    if kyc_projection is not None:
        payload = _kyc_proto_json(api, kyc_projection, proto, request[1])
    else:
        arguments = ', '.join(f'if (values.containsKey({json.dumps(name)})) {json.dumps(wire)}: values[{json.dumps(name)}]'
                              for name, wire in sorted(fields.items()))
        payload = '<String, Object?>{' + arguments + '}'
    if response_keys is not None:
        keys = {}
        for message in re.findall(r'(?m)^class (\w+)\b', proto):
            for name, (wire, _) in _protobuf_fields(proto, message).items():
                if wire in keys and keys[wire] != name:
                    raise ValueError('Conflicting Dart Protobuf field aliases')
                keys[wire] = name
        response_keys[api['id']] = keys
    case = (f'        {json.dumps(origin)} => ({json.dumps(api["id"])},\n'
            f'          (await {api["id"]}Api(_client).execute({request[1]}.create()'
            f'..mergeFromProto3Json({payload}))).toProto3Json()),')
    return include, case, fields


def _secure_dart_adapter(source, api_manifest, response_keys):
    # All endpoints, including currently unbound template branches, use IDs.
    apis = {}
    for api in api_manifest.get('apis', []):
        apis.setdefault(api['originUri'], []).append(api)
    origins = {origin for group in _MODERN_ACTIONS.values() for origin in group} | apis.keys()
    routes = {origin: apis[origin][0]['id'] if len(apis.get(origin, [])) == 1 else '' for origin in origins}
    cases = '\n'.join(f'  {json.dumps(api_id)} => <String, String>{json.dumps(keys)},'
                      for api_id, keys in response_keys.items())
    source += '\nMap<String, String> _responseKeys(String id) => switch (id) {\n' + cases + '\n  _ => {},\n};\n'
    fields = protocol_fields(api_manifest)
    fields.update(name for keys in response_keys.values() for name in keys.values())
    return protect_dart_protocol(source, routes, fields), routes, fields


def _prepare_root_binding_files(project, api_manifest, sdk, account_actions=None, *, kyc=None):
    sources = {path: path.read_text() for path in (project / 'lib').rglob('*.dart')
               if not path.name.endswith('.g.dart')}
    main = project / 'lib/main.dart'
    root = _typed_port_source(sources, 'RootUiBindings')
    auth = _typed_port_source(sources, 'PermissionNoticeBindings', 'PhoneBindings', 'OtpBindings')
    operation = _typed_port_source(sources, 'UiResultReceiver', 'UiFailure')
    text = sources[main]
    startup = re.search(r'(?ms)^Future<void>\s+main\(\)\s*=>\s*(\w+)\(\s*'
                        r'readPersistedAuthToken:\s*(\w+)\s*,?\s*\);\s*'
                        r'(?:^[ \t]*//[^\n]*\n)*^String\?\s+\2\(\)\s*=>\s*null;', text)
    channel = re.search(r"""MethodChannel\(['"]([\w./]+/device_ui)['"]\)""", sources[root])
    launcher_import = "import 'integration/api/root_api_bindings.dart';\n"
    installed = launcher_import in text and 'final integration = IntegratedRootApi();' in text
    if (not startup and not installed) or not channel or not re.search(r'\bRootUiBindings\s+bindings\s*=', text):
        raise ValueError('Unsupported Flutter app entry or native device port')
    host_marker = '                else -> reply.notImplemented()'
    host_paths = [path for path in (project / 'android/app/src/main').rglob('*.kt')
                  if f'"{channel[1]}"' in path.read_text() and host_marker in path.read_text()
                  and 'private fun preferenceOperation(' in path.read_text()]
    if len(host_paths) != 1:
        raise ValueError('Expected one Kotlin device bridge with local preferences')
    host, = host_paths
    host_source = host.read_text()
    if host_source.count(host_marker) != 1:
        raise ValueError('Kotlin device bridge has multiple dispatch fallbacks')
    lib = (project / sdk['packagePath'] / 'lib').resolve()
    defaults_source = lib / 'generated/sdk_default_headers.dart'
    has_app_info = defaults_source.is_file() and 'static void configureAppInfo(' in defaults_source.read_text()
    app_info_replacements = {'APP_INFO_IMPORT': '', 'APP_INFO_RESTORE': '', 'APP_INFO_METHOD': ''}
    if has_app_info:
        app_info_replacements = {
            'APP_INFO_IMPORT': f"import 'package:{sdk['packageName']}/generated/sdk_default_headers.dart';",
            'APP_INFO_RESTORE': '    await _restoreAppInfo();',
            'APP_INFO_METHOD': bundled_resource('resources/flutter_root_app_info.dart').read_text(),
        }
    imports, cases, wires = set(), [], {}
    response_keys = {}
    origins = dict.fromkeys(origin for group in _ACTIONS.values() for origin in group)
    kyc_projection = {}
    kyc_replacements = {'KYC_IMPORT': '', 'KYC_BINDING': '', 'KYC_METHODS': ''}
    if kyc:
        screens_manifest, group, rule = kyc
        from .flutter_local_catalogs import verify_owned_flutter_kyc
        contract = verify_owned_flutter_kyc(project, screens_manifest)
        if contract is None:
            contract = _typed_port_source(sources, 'KycBindings', 'KycDraft')
            if 'submitCombined' not in sources[contract]:
                raise ValueError('Flutter KYC contract has no combined-submit policy')
        submit_origin, finish_origin = [step['originUri'] for step in rule['steps']]
        origins.update(dict.fromkeys((submit_origin, finish_origin)))
        api = next((item for item in api_manifest['apis'] if item['originUri'] == submit_origin), {})
        appid = screens_manifest.get('appid') or api_manifest.get('appid') or ''
        projections = [
            request_projection(api, 'combined', action.get('kycFields', []),
                               (action.get('actionParameters') or {}).get('kycRequestFields'),
                               country_fields=country_field_targets(appid))
            for action in group.values()
        ]
        if any(projection != projections[0] for projection in projections):
            raise ValueError('Combined Flutter KYC forms have conflicting request projections')
        kyc_projection[submit_origin] = projections[0]
        kyc_replacements = {
            'KYC_IMPORT': f"import '{posixpath.relpath(contract, main.parent / 'integration/api')}';",
            'KYC_BINDING': '    kyc: KycBindings(submitCombined: _submitKyc),',
            'KYC_METHODS': bundled_resource('resources/flutter_root_kyc_methods.dart').read_text()
            .replace('__SUBMIT_ORIGIN__', json.dumps(submit_origin))
            .replace('__FINISH_ORIGIN__', json.dumps(finish_origin)),
        }
    account_replacements = {'ACCOUNT_IMPORT': '', 'ACCOUNT_BINDINGS': '', 'ACCOUNT_METHODS': '', 'ACCOUNT_RESET': ''}
    if account_actions:
        profile = _typed_port_source(sources, 'HomeBindings', 'PersonalCenterBindings', 'HomeSnapshot')
        origins.update(dict.fromkeys(origin for group in _ACCOUNT_ACTIONS.values() for origin in group))
        greeting_fields = {action.get('profileGreetingField') or 'firstName'
                           for action in account_actions['account.profile.load'].values()}
        profile_fields = {field['path'] for api in api_manifest['apis']
                          if api['originUri'] == '/user/getUserInfo' for field in api['responseFields']
                          if field['type'] == 'String'}
        if len(greeting_fields) != 1 or not (greeting_fields | {'mobile'}) <= profile_fields:
            raise ValueError('Unconfirmed user-info greeting or mobile response field')
        greeting_field, = greeting_fields
        repayment_fields = []
        if 'this.hasRepaymentOrders' in sources[profile]:
            repayment_fields.append('        hasRepaymentOrders: hasOrders ? true : confirmedEmpty ? false : null,')
        if 'this.totalDueKobo' in sources[profile]:
            repayment_fields.append('        totalDueKobo: dueAmount,')
        account_replacements = {
            'ACCOUNT_IMPORT': f"import '{posixpath.relpath(profile, main.parent / 'integration/api')}';",
            'ACCOUNT_BINDINGS': ('    home: HomeBindings(loadHome: _loadHome),\n'
                                 '    personal: PersonalCenterBindings(loadProfile: _loadPersonal),'),
            'ACCOUNT_METHODS': bundled_resource('resources/flutter_root_account_methods.dart').read_text()
            .replace('__GREETING_FIELD__', json.dumps(greeting_field))
            .replace('__HOME_REPAYMENT_FIELD__', '\n'.join(repayment_fields)),
            'ACCOUNT_RESET': '    _account = null;\n    _accountRequest = null;',
        }
    for origin in origins:
        apis = [item for item in api_manifest['apis'] if item['originUri'] == origin]
        if len(apis) != 1:
            raise ValueError(f'Expected a unique SDK API for {origin}')
        paths, case, wires[origin] = _protobuf_call(lib, sdk['packageName'], apis[0], kyc_projection.get(origin), response_keys=response_keys)
        imports.update(paths)
        cases.append(case)
    pubspec = project / 'pubspec.yaml'
    pubspec_source = pubspec.read_text()
    import yaml
    if 'html' not in (yaml.safe_load(pubspec_source).get('dependencies') or {}):
        pubspec_source, count = re.subn(r'(?m)^dependencies:[ \t]*$', 'dependencies:\n  html: ^0.15.6', pubspec_source)
        if count != 1:
            raise ValueError('Flutter pubspec requires a standard dependencies block')
    runtime = main.parent / 'integration/api/root_api_bindings.dart'
    source = bundled_resource('resources/flutter_root_api_bindings.dart').read_text()
    replacements = {
        'SDK': sdk['packageName'], 'SDK_ENTRY': sdk['entryFile'], 'SDK_CLASS': sdk['sdkName'],
        'API_IMPORTS': '\n'.join(f"import '{path}';" for path in sorted(imports)),
        'API_CASES': '\n'.join(cases), 'CHANNEL': channel[1],
        'ROOT_BINDINGS': posixpath.relpath(root, runtime.parent),
        'AUTH_CONTRACT': posixpath.relpath(auth, runtime.parent),
        'UI_OPERATION': posixpath.relpath(operation, runtime.parent),
        'LOGIN_DEVICE': str('deviceId' in wires['/security/loginBySmsCode']).lower(),
        **account_replacements,
        **kyc_replacements,
        **app_info_replacements,
    }
    source = re.sub(r'__(\w+?)__', lambda match: replacements[match[1]], source)
    source, _, _ = _secure_dart_adapter(source, api_manifest, response_keys)
    if not installed:
        launch = (f'Future<void> main() async {{\n'
              f'  WidgetsFlutterBinding.ensureInitialized();\n'
              f'  final integration = IntegratedRootApi();\n'
              f'  await integration.restore();\n'
              f'  await {startup[1]}(readPersistedAuthToken: integration.readToken, bindings: integration.bindings);\n'
              f'}}')
        text = launcher_import + text[:startup.start()] + launch + text[startup.end():]
    native = bundled_resource('resources/flutter_root_api_host.kt').read_text()
    if '"apiReadToken" ->' not in host_source:
        host_source = host_source.replace(host_marker, native + host_marker)
    if has_app_info and '"apiAppInfo" ->' not in host_source:
        host_source = host_source.replace(
            host_marker, bundled_resource('resources/flutter_root_app_info_host.kt').read_text() + host_marker,
        )
    return {main: text, runtime: source, host: protect_kotlin_bridge(host_source),
            pubspec: pubspec_source}


def verify_flutter_business_input(project, manifest):
    contract = manifest.get(FLUTTER_BUSINESS_KEY)
    if not isinstance(contract, dict) or contract.get('version') != 1 or contract.get('provider') != PROVIDER:
        raise ValueError('Invalid Flutter business contract version or provider path')
    sources = contract.get('sources') or {}
    required = {PROVIDER, ROOT_PORT, 'lib/main.dart', 'lib/shared/contracts/auth_ui.dart',
                'lib/shared/contracts/main_ui.dart'}
    namespace = manifest.get('namespace', '')
    if not re.fullmatch(r'[A-Za-z_]\w*(?:\.[A-Za-z_]\w*)*', namespace):
        raise ValueError('Invalid Flutter business host namespace')
    required.add(f'android/app/src/main/kotlin/{namespace.replace(".", "/")}/builder2/Builder2BusinessHost.kt')
    if set(sources) != required or contract.get('entry') != 'lib/app/app_host.dart':
        raise ValueError('Incomplete Flutter business contract sources')
    for name in sorted(required):
        path = project / name
        if not path.is_file() or hashlib.sha256(path.read_bytes()).hexdigest() != sources[name]:
            raise ValueError('Builder-owned Flutter contract is missing or changed: ' + name)
    return verify_flutter_business_host(project, manifest)


def verify_flutter_business_host(project, manifest):
    entry = 'lib/app/app_host.dart'
    path = project / entry
    if not path.is_file():
        raise ValueError('Flutter host entry is missing: ' + entry)
    fields = flutter_required_ports(manifest.get('interactionNavigation') or {})
    evidence = flutter_root_forwarding(path.read_text(encoding='utf-8'), fields)
    disconnected = [field for field, finding in evidence.items() if finding['status'] == DISCONNECTED]
    if disconnected:
        raise ValueError(f'Flutter application does not forward root business ports: {", ".join(disconnected)}')
    return evidence


def _flutter_profile_fields(actions, sdk_api, country):
    paths = {field['path'] for field in sdk_api.get('responseFields', [])
             if field.get('type') not in {'List', 'Object', 'ByteArray'}}
    fields = {}
    for action in actions:
        explicit = (action.get('actionParameters') or {}).get('kycResponseFields') or {}
        for field in action.get('contentEvidence', []):
            candidates = profile_field_candidates(field, country, explicit)
            match = next((path for path in candidates if re.sub(r'\[\d+\]', '', path) in paths), None)
            if match and (field not in fields or fields[field] == match):
                fields[field] = match
            else:
                fields[field] = None
    return {field: path for field, path in fields.items() if path}


def _prepare_modern_bindings(project, manifest, api_manifest, sdk, rules):
    verify_flutter_business_input(project, manifest)
    navigation = manifest.get('interactionNavigation') or {}
    starter = startup_interaction_id(navigation)
    actions = {key: {} for key in _MODERN_ACTIONS}
    for action in framework2_actions(manifest):
        if action.get('definitionStatus') == 'out_of_scope' or action.get('mode') == 'ui-walkthrough':
            continue
        for key, group in actions.items():
            if _matches_shared_intent(action, rules[key]['match'], starter):
                group[action['id']] = action

    report = {'wired': [], 'unresolved': [], 'generatedFiles': []}
    apis = {}
    for api in api_manifest.get('apis', []):
        apis.setdefault(api['originUri'], []).append(api)

    def require_api(origin):
        items = apis.get(origin, [])
        if len(items) != 1:
            raise ValueError(f'Expected a unique SDK API for {origin}')
        return items[0]

    lib = (project / sdk['packagePath'] / 'lib').resolve()
    country = country_field_targets(manifest.get('appid') or api_manifest.get('appid') or '')
    confirmed = {}
    projections = {}
    cases = {}
    response_keys = {}
    profile_fields = {}
    greeting = 'firstName'
    for key, origins in _MODERN_ACTIONS.items():
        group = actions[key]
        if not group:
            continue
        try:
            if key in _KYC_SUBMIT:
                stage = _KYC_SUBMIT[key][0]
                api = require_api(origins[0])
                values = [request_projection(api, stage, action.get('kycFields', []),
                                             (action.get('actionParameters') or {}).get('kycRequestFields'),
                                             country_fields=country) for action in group.values()]
                if any(value != values[0] for value in values):
                    raise ValueError('Flutter KYC forms in one stage have conflicting request projections')
                projections[origins[0]] = values[0]
            if key == 'kyc.profile.load':
                profile_fields = _flutter_profile_fields(group.values(), require_api(origins[0]), country)
            if key == 'account.profile.load':
                greetings = {action.get('profileGreetingField') or 'firstName' for action in group.values()}
                fields = {field['path'] for field in require_api(origins[0]).get('responseFields', [])
                          if field.get('type') == 'String'}
                if len(greetings) != 1 or not (greetings | {'mobile'}) <= fields:
                    raise ValueError('Unconfirmed user-info greeting or mobile response field')
                greeting, = greetings
            validated = {origin: _protobuf_call(lib, sdk['packageName'], require_api(origin), projections.get(origin), response_keys=response_keys)
                         for origin in origins}
            cases.update(validated)
            confirmed[key] = group
        except (KeyError, OSError, ValueError) as error:
            report['unresolved'].extend({'bindingId': item['id'], 'reason': str(error)} for item in group.values())
    if not confirmed:
        return report

    auth = cases.get('/security/loginBySmsCode')
    app_info = lib / 'generated/sdk_default_headers.dart'
    has_app_info = app_info.is_file() and 'static void configureAppInfo(' in app_info.read_text(encoding='utf-8')
    kyc_binding = []
    kyc_methods = []
    for key, (_, member, *origins) in _KYC_SUBMIT.items():
        if key not in confirmed:
            continue
        kyc_binding.append(f'{member}: _{member}')
        submit, *finish = origins
        lines = [f'    await _data({json.dumps(submit)}, draft.fieldValues);']
        if finish:
            lines.extend((f'    await _data({json.dumps(finish[0])}, {{}});', '    userProfile = null;'))
        lines.append('    return KycSubmitOutcome.proceed;')
        kyc_methods.append(f'  Future<KycSubmitOutcome> _{member}(KycDraft draft) async {{\n'
                           + '\n'.join(lines) + '\n  }')
    if 'kyc.profile.load' in confirmed:
        kyc_binding.extend(('loadProfile: _loadKycProfile', 'loadCachedProfile: _loadCachedKycProfile'))
        kyc_methods.append(r'''
  Future<Map<String, String>> _loadKycProfile() async => _projectKyc(await _refreshProfile());

  Future<Map<String, String>> _loadCachedKycProfile() async =>
      _projectKyc(userProfile ?? const {});

  Map<String, String> _projectKyc(Map<String, dynamic> profile) {
    Object? read(String path) {
      Object? value = profile;
      for (final part in path.split('.')) {
        final match = RegExp(r'^(\w+)(?:\[(\d+)\])?$').firstMatch(part);
        if (match == null || value is! Map) return null;
        value = value[match[1]];
        final index = int.tryParse(match[2] ?? '');
        if (index != null) value = value is List && index < value.length ? value[index] : null;
      }
      return value;
    }
    return {
      for (final entry in <String, String>__PROFILE_PATHS__.entries)
        if (read(entry.value) case final Object value when value.toString().trim().isNotEmpty)
          entry.key: value.toString(),
    };
  }
'''.replace('__PROFILE_PATHS__', json.dumps(profile_fields, ensure_ascii=True).replace('$', r'\$')))

    imports = sorted({path for paths, _, _ in cases.values() for path in paths})
    ports = {
        'VERSION': ('app.version.check', '_checkVersion'), 'NOTICE': ('permission.notice.load', '_loadNotice'),
        'PHONE': ('auth.mobile.check_registration', '_checkPhone'), 'SEND': ('auth.otp.send', '_send'),
        'VERIFY': ('auth.otp.authenticate', '_verify'),
        'PERSONAL': ('account.profile.load', '_loadPersonal'),
        'REPAYMENT': ('loan.repayment.refresh', '_loadRepayment'),
    }
    replacements = {
        'SDK': sdk['packageName'], 'SDK_ENTRY': sdk['entryFile'], 'SDK_CLASS': sdk['sdkName'],
        'ROOT_BINDINGS': 'root_ui_bindings.dart',
        'API_IMPORTS': '\n'.join(f"import '{path}';" for path in imports),
        'API_CASES': '\n'.join(case for _, case, _ in cases.values()),
        'CAN_READ_PROFILE': str('/user/getUserFullInfo' in cases).lower(),
        'LOGIN_DEVICE': str(bool(auth and 'deviceId' in auth[2])).lower(),
        'KYC_BINDING': '    kyc: KycBindings(' + ', '.join(kyc_binding) + '),' if kyc_binding else '',
        'KYC_METHODS': '\n'.join(kyc_methods),
        'PAGE_METHODS': bundled_resource('resources/flutter_business_page_methods.dart.txt').read_text()
            .replace('__GREETING_FIELD__', json.dumps(greeting))
            .replace('__HOME_CAN_REFRESH__', str('loan.home.refresh' in confirmed).lower()),
        'HOME': '_loadHome' if {'loan.home.refresh', 'home.profile.load'} & confirmed.keys() else 'null',
        'APP_INFO_IMPORT': f"import 'package:{sdk['packageName']}/generated/sdk_default_headers.dart';" if app_info.is_file() else '',
        'AUTH_HEADER': 'SdkDefaultHeaders.authorizationHeaderName' if app_info.is_file() else "'Authorization'",
        'APP_INFO_RESTORE': '    await _restoreAppInfo();' if has_app_info else '',
        'APP_INFO_METHOD': bundled_resource('resources/flutter_root_app_info.dart').read_text() if has_app_info else '',
        **{token: method if key in confirmed else 'null' for token, (key, method) in ports.items()},
    }
    pubspec = project / 'pubspec.yaml'
    pubspec_source = pubspec.read_text()
    import yaml
    if 'html' not in (yaml.safe_load(pubspec_source).get('dependencies') or {}):
        pubspec_source, count = re.subn(r'(?m)^dependencies:[ \t]*$', 'dependencies:\n  html: ^0.15.6', pubspec_source)
        if count != 1:
            raise ValueError('Flutter pubspec requires a standard dependencies block')
    template = bundled_resource('resources/flutter_business_provider.dart.txt').read_text()
    provider = project / PROVIDER
    source = '// Integrated business adapter.\n' + re.sub(
        r'__(\w+?)__', lambda match: replacements[match[1]], template,
    )
    source, routes, fields = _secure_dart_adapter(source, api_manifest, response_keys)
    bridge_relative = f'android/app/src/main/kotlin/{manifest["namespace"].replace(".", "/")}/builder2/Builder2BusinessHost.kt'
    bridge = project / bridge_relative
    bridge_source = protect_kotlin_bridge(bridge.read_text(encoding='utf-8'))
    provider.write_text(source, encoding='utf-8')
    bridge.write_text(bridge_source, encoding='utf-8')
    report['protectedSources'] = {PROVIDER: hashlib.sha256(source.encode()).hexdigest(),
                                  bridge_relative: hashlib.sha256(bridge_source.encode()).hexdigest()}
    report['protocolLiteralProtection'] = {'status': 'passed', 'dartSources': [PROVIDER],
                                           'routes': routes, 'fields': sorted(fields)}
    pubspec.write_text(pubspec_source, encoding='utf-8')
    report['generatedFiles'].extend(map(str, (provider, bridge, pubspec)))
    for key, group in confirmed.items():
        for action in group.values():
            report['wired'].append({'bindingId': action['id'], 'interactionId': action['id'],
                                    'actionKey': key, 'screen': action.get('screen'),
                                    'callback': 'main → RootUiBindings → typed route operation', 'apis': _MODERN_ACTIONS[key]})
    return report


def wire_flutter_root_bindings(project, screens_manifest, api_manifest, sdk):
    """Match shared intent roles and attach a typed host adapter before compilation."""
    rules_path = bundled_resource('resources/shared_business_binding_rules.json')
    rules = {item['actionKey']: item for item in json.loads(rules_path.read_text())['rules']}
    if FLUTTER_BUSINESS_KEY in screens_manifest:
        return _prepare_modern_bindings(project, screens_manifest, api_manifest, sdk, rules)
    actions = {}
    all_actions = _ACTIONS | _ACCOUNT_ACTIONS | {
        _KYC_ACTION: tuple(step['originUri'] for step in rules[_KYC_ACTION]['steps']),
    }
    for action in framework2_actions(screens_manifest):
        if action.get('definitionStatus') == 'out_of_scope' or action.get('mode') == 'ui-walkthrough':
            continue
        for key in all_actions:
            if _matches_shared_intent(action, rules[key]['match'], None):
                actions.setdefault(key, {})[action['id']] = action
    report = {'wired': [], 'unresolved': [], 'generatedFiles': []}
    kyc_actions = actions.pop(_KYC_ACTION, {})
    if not _ACTIONS.keys() <= actions.keys():
        report['unresolved'].extend({'bindingId': action['id'], 'reason': 'Flutter typed root adapter is unavailable'}
                                    for action in kyc_actions.values())
        return report
    account_actions = {key: actions[key] for key in _ACCOUNT_ACTIONS if key in actions}
    if account_actions.keys() == _ACCOUNT_ACTIONS.keys():
        try:
            files = _prepare_root_binding_files(project, api_manifest, sdk, account_actions)
        except (KeyError, OSError, ValueError) as error:
            report['unresolved'].extend({'bindingId': action['id'], 'reason': str(error)}
                                        for group in account_actions.values() for action in group.values())
            files = None
    else:
        files = None
    try:
        if files is None:
            files = _prepare_root_binding_files(project, api_manifest, sdk)
            actions = {key: actions[key] for key in _ACTIONS}
    except (KeyError, OSError, ValueError) as error:
        report['unresolved'].extend({'bindingId': action['id'], 'reason': str(error)}
                                    for group in actions.values() for action in group.values())
        return report
    selected_accounts = account_actions if all(key in actions for key in _ACCOUNT_ACTIONS) else None
    if kyc_actions:
        try:
            files = _prepare_root_binding_files(
                project, api_manifest, sdk, selected_accounts, kyc=(screens_manifest, kyc_actions, rules[_KYC_ACTION]),
            )
        except (KeyError, OSError, ValueError) as error:
            report['unresolved'].extend({'bindingId': action['id'], 'reason': str(error)}
                                        for action in kyc_actions.values())
        else:
            actions[_KYC_ACTION] = kyc_actions
    for path, source in files.items():
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(source, encoding='utf-8')
        report['generatedFiles'].append(str(path))
    report['protectedSources'] = {path.relative_to(project).as_posix(): hashlib.sha256(source.encode()).hexdigest()
                                  for path, source in files.items() if path.suffix in {'.kt', '.dart'} and path.name != 'main.dart'}
    dart_sources = [path.relative_to(project).as_posix() for path in files if path.name == 'root_api_bindings.dart']
    routes = {api['originUri']: api['id'] for api in api_manifest.get('apis', [])}
    routes.update({origin: routes.get(origin, '') for group in _MODERN_ACTIONS.values() for origin in group})
    report['protocolLiteralProtection'] = {'status': 'passed', 'dartSources': dart_sources,
                                           'routes': routes, 'fields': sorted(protocol_fields(api_manifest))}
    for key, group in actions.items():
        for action in group.values():
            report['wired'].append({'bindingId': action['id'], 'interactionId': action['id'],
                                    'actionKey': key, 'screen': action.get('screen'),
                                    'callback': 'main → RootUiBindings → typed route operation', 'apis': all_actions[key]})
    return report


def verify_flutter_protocol_protection(project, report):
    protection = report.get('protocolLiteralProtection')
    if protection:
        for relative in protection['dartSources']:
            verify_dart_protocol((project / relative).read_text(encoding='utf-8'),
                                 protection['routes'], set(protection['fields']))
