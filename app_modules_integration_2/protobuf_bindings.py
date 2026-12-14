"""Connect Android integration to the message schemas shipped with a Protobuf SDK."""

import re
import shutil
from pathlib import Path


def protobuf_contracts(source):
    """Index SDK wire identifiers using the field comments in its shipped schemas."""
    contracts = {}
    for path in sorted((source / 'src/main/proto').rglob('*.proto')):
        text = path.read_text(encoding='utf-8')
        package = re.search(r'(?m)^package ([\w.]+);', text)
        if not package:
            continue
        outer = re.search(r'(?m)^option java_outer_classname\s*=\s*"([\w]+)";', text)
        java_package = re.search(r'(?m)^option java_package\s*=\s*"([\w.]+)";', text)
        prefix = java_package[1] if java_package else package[1]
        if not re.search(r'(?m)^option java_multiple_files\s*=\s*true;', text):
            prefix += '.' + (outer[1] if outer else path.stem)
        messages = {}
        for message in re.finditer(r'(?ms)^message (\w+)\s*\{([^{}]*)\}', text):
            fields = {}
            for field in re.finditer(
                r'(?m)^\s*//[ \t]+(\w+)[ \t]*\n[ \t]*(?:(optional|required|repeated)[ \t]+)?'
                r'([\w.]+)[ \t]+(\w+)[ \t]*=[ \t]*\d+', message[2]
            ):
                fields[field[1]] = {'type': field[3], 'wire': field[4], 'presence': field[2] in {'optional', 'required'},
                                    'repeated': field[2] == 'repeated'}
            messages[message[1]] = fields
        for name, fields in messages.items():
            data = fields.get('data', {})
            nested = None if data.get('repeated') else messages.get(data.get('type'))
            contracts[name] = {
                'class': prefix + '.' + name,
                'fields': fields,
                'dataFields': nested,
                'dataWire': data.get('wire') if nested is not None else None,
            }
    return contracts


def protobuf_accessor(wire):
    return ''.join(part[:1].upper() + part[1:] for part in wire.split('_'))


def protobuf_response_fields(api):
    contract = api.get('_protobufResponse') or {}
    fields = contract.get('dataFields')
    return fields if fields is not None else contract.get('fields', {})


def attach_protobuf_contracts(manifest, source):
    messages = protobuf_contracts(source)
    for api in manifest.get('apis', []):
        if api.get('protocol') != 'PROTOBUF':
            continue
        api['_protobufRequest'] = messages.get(api.get('requestEntity'))
        api['_protobufResponse'] = messages.get(api.get('responseEntity'))
        if api.get('originUri') in {'/user/updateUserInfoAll', '/user/updateContactList'}:
            api['_protobufNestedRequests'] = {
                name: messages[name] for field in (api['_protobufRequest'] or {}).get('fields', {}).values()
                if (name := field['type'].rsplit('.', 1)[-1]) in messages
            }


def _profile_field_expression(path, proto, schemas, manifest_fields):
    """Return a typed accessor only when all path segments match the SDK."""
    if not isinstance(path, str) or not re.fullmatch(
        r'[A-Za-z_]\w*(?:\[\d+\])?(?:\.[A-Za-z_]\w*(?:\[\d+\])?)*', path, re.ASCII
    ):
        return None
    parts = path.split('.')
    manifest_path = []
    options = proto.get('dataFields') or {}
    expression = 'profile' if proto else 'response'
    for index, part in enumerate(parts):
        name, _, position = part.partition('[')
        manifest_path.append(name)
        last = index == len(parts) - 1
        if not proto:
            schema = manifest_fields.get('.'.join(manifest_path))
            if (not schema or bool(schema.get('isList')) != bool(position)
                    or (last and (position or schema.get('type') in {'Object', 'List'}))):
                return None
            expression += ('.' if index == 0 else '?.') + name
            if position:
                expression += f'?.getOrNull({int(position[:-1])})'
            continue
        item = options.get(name)
        if not item or bool(item.get('repeated')) != bool(position):
            return None
        nested = schemas.get(item['type'].rsplit('.', 1)[-1])
        if (not last and nested is None) or (last and item['type'] not in {'string', 'int32', 'int64', 'double', 'bool'}):
            return None
        accessor = protobuf_accessor(item['wire'])
        if position:
            expression += f'?.get{accessor}List()?.getOrNull({int(position[:-1])})'
        elif not last or item.get('presence'):
            expression += f'?.let {{ it.takeIf {{ row -> row.has{accessor}() }}?.get{accessor}() }}'
        else:
            expression += f'?.get{accessor}()'
        options = nested
    return expression


def install_kyc_profile_converters(project, package, bindings, contract, api_manifest):
    """Generate sparse KYC projections from SDK schema and confirmed form aliases."""
    import hashlib
    import json
    from .kyc_bindings import country_field_targets, profile_field_candidates

    api = next((item for item in api_manifest.get('apis', [])
                if item.get('originUri') == '/user/getUserFullInfo'), {})
    proto = api.get('_protobufResponse') or {}
    data_wire = proto.get('dataWire')
    if not data_wire and (api.get('protocol') == 'PROTOBUF' or not api.get('responseEntity')
                          or api.get('responseDataIsList')):
        return []
    response_class = proto.get('class') or f'{api_manifest["packageName"]}.generated.entity.{api["responseEntity"]}'
    schemas = {name: item['fields'] for name, item in protobuf_contracts(Path(project) / 'app').items()}
    country_by_app = {}
    manifest_fields = {field['path']: field for field in api.get('responseFields', [])
                       if field.get('obfuscatedPath', True)}
    by_event = {binding['eventId']: binding for binding in bindings if binding.get('policy') == 'kyc_profile_load'}
    generated = []
    for page in (contract or {}).get('pages', []):
        for event in page.get('events', []):
            binding = by_event.get(event['eventId'])
            if not binding:
                continue
            args = [argument for action in event.get('success', {}).get('actions', [])
                    for argument in action.get('arguments', [])
                    if argument.get('source') == 'response' and argument.get('type', '').replace(' ', '') == 'Map<String,String>']
            if len(args) != 1:
                continue
            tag = hashlib.sha256(event['eventId'].encode()).hexdigest()[:12]
            symbol = 'decodeKycProfile_' + tag
            package_name = package + '.integration.api'
            relative = Path('app/src/main/java', *package_name.split('.'), 'KycProfile_' + tag + '.kt')
            converter = {'path': relative.as_posix(), 'symbol': symbol}
            if args[0].get('converter') and args[0]['converter'] != converter:
                continue
            args[0].pop('converter', None)
            lines = []
            mapped = set()
            appid = binding.get('kycAppId') or api_manifest.get('appid') or ''
            if appid not in country_by_app:
                country_by_app[appid] = country_field_targets(appid)
            explicit = binding.get('kycResponseFields') or {}
            for field in binding.get('profileFields', []):
                for path in profile_field_candidates(field, country_by_app[appid], explicit):
                    expression = _profile_field_expression(path, proto, schemas, manifest_fields)
                    if expression is None:
                        continue
                    literal = json.dumps(field, ensure_ascii=False).replace('$', r'\$')
                    lines.append(f'    {expression}?.toString()?.takeIf {{ it.isNotBlank() }}?.let {{ values[{literal}] = it }}')
                    mapped.add(field)
                    break
            binding['unmappedProfileFields'] = sorted(set(binding.get('profileFields', [])) - mapped)
            if not lines:
                continue
            target = Path(project) / relative
            target.parent.mkdir(parents=True, exist_ok=True)
            profile = ''
            if data_wire:
                root = protobuf_accessor(data_wire)
                profile = f'    val profile = if (response.has{root}()) response.get{root}() else null\n'
            target.write_text(f'''package {package_name}

internal fun {symbol}(response: {response_class}): Map<String, String> {{
{profile}    val values = linkedMapOf<String, String>()
{chr(10).join(lines)}
    return values
}}
''', encoding='utf-8')
            args[0]['converter'] = converter
            generated.append(str(target))
    return generated


def install_page_refresh_converters(project, package, bindings, contract, api_manifest):
    """Project SDK data into the portable Home and repayment refresh receivers."""
    import hashlib
    import json

    by_event = {binding['eventId']: binding for binding in bindings if binding.get('policy') == 'page_refresh'}
    apis = {api.get('originUri'): api for api in api_manifest.get('apis', [])}
    schemas = protobuf_contracts(Path(project) / 'app') if by_event else {}
    package_name = package + '.integration.api'
    generated = []
    for page in (contract or {}).get('pages', []):
        for event in page.get('events', []):
            binding = by_event.get(event['eventId'])
            if not binding:
                continue
            api = apis[binding['selectedApi']]
            items = binding['refreshRole'] == 'repayment_list'
            map_type = 'Map<String, String>'
            result_type = f'List<{map_type}>' if items else map_type
            args = [arg for action in event.get('success', {}).get('actions', []) for arg in action.get('arguments', [])
                    if arg.get('source') == 'response' and arg.get('type', '').replace(' ', '') == result_type.replace(' ', '')]
            if len(args) != 1 or args[0].get('converter'):
                continue
            expressions = {}
            proto = api.get('_protobufResponse')
            if proto:
                envelope = proto['fields'].get('data', {})
                shape = schemas.get(envelope.get('type'), {}).get('fields', {})
                if not shape or envelope['repeated'] != items:
                    continue
                sdk_type = proto['class']
                accessor = protobuf_accessor(envelope['wire'])
                source = (f'return response.get{accessor}List().map {{ row ->' if items else
                          f'check(response.has{accessor}()) {{ "Refresh data is unavailable" }}\n    val row = response.get{accessor}()')
                for field in binding['refreshFields']:
                    descriptor = shape.get(field, {})
                    if descriptor.get('type') not in {'bool', 'string', 'int32', 'int64', 'double'} or descriptor.get('repeated'):
                        continue
                    getter = protobuf_accessor(descriptor['wire'])
                    value = f'row.get{getter}().toString()'
                    expressions[field] = f'(if (row.has{getter}()) {value} else null)' if descriptor['presence'] else value
            else:
                if not api.get('responseEntity') or api.get('responseDataIsList', False) != items:
                    continue
                sdk_type = f'{api_manifest["packageName"]}.generated.entity.{api["responseEntity"]}'
                if items:
                    sdk_type = f'List<{sdk_type}>'
                source = 'return response.map { row ->' if items else ''
                owner = 'row' if items else 'response'
                fields = {f['path'] for f in api.get('responseFields', []) if not f.get('isList')
                          and f.get('obfuscatedPath', True) and '.' not in f['path']}
                expressions = {field: f'{owner}.{field}?.toString()' for field in binding['refreshFields'] if field in fields}
            required_field = 'paymentId' if items else 'status'
            if required_field not in expressions:
                continue
            indent = '        ' if items else '    '
            map_code = ''.join(f'{indent}{expr}?.takeIf {{ it.isNotBlank() }}?.let {{ values[{json.dumps(field)}] = it }}\n'
                               for field, expr in expressions.items())
            ending = '        values\n    }' if items else '    return values'
            tag = hashlib.sha256(event['eventId'].encode()).hexdigest()[:12]
            symbol = 'decodeRefresh_' + tag
            relative = Path('app/src/main/java', *package_name.split('.'), 'PageRefresh_' + tag + '.kt')
            target = Path(project) / relative
            target.parent.mkdir(parents=True, exist_ok=True)
            target.write_text(f'''package {package_name}

internal fun {symbol}(response: {sdk_type}): {result_type} {{
    {source}
{indent}val values = linkedMapOf<String, String>()
{map_code}{ending}
}}
''', encoding='utf-8')
            args[0]['converter'] = {'path': relative.as_posix(), 'symbol': symbol}
            generated.append(str(target))
    return generated


def install_protobuf_sources(project, sdk_source, version):
    root = sdk_source / 'src/main/proto'
    if not root.is_dir() or not any(root.rglob('*.proto')):
        return
    if not isinstance(version, str) or not re.fullmatch(r'\d+(?:\.\d+){2}', version):
        raise ValueError('Protobuf SDK must declare its compiler version in sdk_dependencies.json')
    build = project / 'app/build.gradle.kts'
    if not build.is_file():
        raise ValueError('Protobuf integration requires app/build.gradle.kts')
    shutil.copytree(root, project / 'app/src/main/proto', dirs_exist_ok=True)
    source = build.read_text(encoding='utf-8')
    if '// SDK Protobuf generation' in source:
        return
    build.write_text(source.rstrip() + f'''

// SDK Protobuf generation
val sdkProtoc = configurations.create("sdkProtoc")
val sdkProtoOs = System.getProperty("os.name").lowercase().let {{
    when {{
        it.contains("mac") -> "osx"
        it.contains("win") -> "windows"
        else -> "linux"
    }}
}}
val sdkProtoArch = when (System.getProperty("os.arch")) {{
    "arm64", "aarch64" -> "aarch_64"
    "amd64", "x86_64" -> "x86_64"
    else -> error("Unsupported architecture for SDK Protobuf generation")
}}
dependencies {{
    add(sdkProtoc.name, "com.google.protobuf:protoc:{version}:$sdkProtoOs-$sdkProtoArch@exe")
}}
val sdkProtoInput = layout.projectDirectory.dir("src/main/proto")
val sdkProtoOutput = layout.buildDirectory.dir("generated/sdkProto")
val generateSdkProto = tasks.register<Exec>("generateSdkProto") {{
    val schemas = fileTree(sdkProtoInput) {{ include("**/*.proto") }}
    inputs.files(schemas, sdkProtoc)
    outputs.dir(sdkProtoOutput)
    doFirst {{
        val compiler = temporaryDir.resolve("protoc.exe")
        sdkProtoc.singleFile.copyTo(compiler, overwrite = true)
        compiler.setExecutable(true)
        val output = sdkProtoOutput.get().asFile.apply {{ mkdirs() }}
        commandLine(listOf(compiler.absolutePath, "-I" + sdkProtoInput.asFile.absolutePath,
            "--java_out=" + output.absolutePath) + schemas.files.map {{ it.absolutePath }}.sorted())
    }}
}}
android.sourceSets.named("main") {{
    java.srcDir(sdkProtoOutput)
}}
tasks.named("preBuild").configure {{ dependsOn(generateSdkProto) }}
''', encoding='utf-8')
