"""Protect Flutter integration's protocol mappings without changing wire values."""

import hashlib
import json
import re

from .protocol_literals import _TOKENS, protect_protocol_literals


_DART = re.compile(r'//[^\n]*|/\*[\s\S]*?\*/|r?(?:"""[\s\S]*?"""|\'\'\'[\s\S]*?\'\'\'|"(?:\\.|[^"\\])*"|\'(?:\\.|[^\'\\])*\')|[A-Za-z_]\w*|.', re.S)
_ESCAPES = {'n': '\n', 'r': '\r', 't': '\t', 'b': '\b', 'f': '\f', 'v': '\v', '$': '$', '\\': '\\', "'": "'", '"': '"'}


def _value(token):
    raw = token.startswith('r')
    literal = token[1:] if raw else token
    if not literal.startswith(('"', "'")):
        return None
    quote = literal[:3] if literal.startswith(('"""', "'''")) else literal[0]
    text = literal[len(quote):-len(quote)]
    if raw:
        return text
    if re.search(r'(?<!\\)\$', text):
        return None  # Interpolated UI text is not a static protocol identifier.
    return re.sub(r'\\(?:u\{([0-9a-fA-F]+)\}|u([0-9a-fA-F]{4})|x([0-9a-fA-F]{2})|(.))',
                  lambda m: chr(int(next(v for v in m.groups()[:3] if v), 16))
                  if any(m.groups()[:3]) else _ESCAPES[m[4]], text)


def protocol_fields(api_manifest):
    fields = {'code', 'msg', 'data', 'mobile', 'country', 'deviceId', 'smsHashCode', 'seed', 'time',
              'anonymousToken', 'scenes', 'smsType', 'smsCode', 'registerFlag', 'notPasswordReq', 'token', 'rewrite'}
    for api in api_manifest.get('apis', []):
        for group in ('requestFields', 'responseFields'):
            for field in api.get(group, []):
                path = str(field.get('path') or '')
                fields.add(path)
                fields.update(re.findall(r'[A-Za-z_]\w*', path))
    return fields - {''}


def verify_dart_protocol(source, routes, fields):
    for token in _DART.finditer(source):
        if token[0].startswith(('//', '/*')):
            continue
        value = _value(token[0])
        if value in fields or value in routes:
            raise ValueError('Flutter business adapter contains an unprotected protocol literal')
        # Include import paths and interpolations in endpoint-name checks.
        compact = token[0].replace('_', '').lower()
        if any((''.join(origin.strip('/').split('/')).lower() in compact)
               or (len(origin.rsplit('/', 1)[-1]) >= 9 and origin.rsplit('/', 1)[-1].lower() in compact)
               for origin in routes):
            raise ValueError('Flutter SDK or adapter exposes original endpoint names; regenerate the SDK')


def protect_dart_protocol(source, routes, fields):
    methods, symbols = [], {}

    def encode(value):
        if value not in symbols:
            name = '_p' + str(len(symbols))
            symbols[value] = name
            salt = hashlib.sha256(value.encode()).digest()[0] or 137
            numbers = ', '.join(str(byte ^ ((salt + i * 31) & 255)) for i, byte in enumerate(value.encode()))
            methods.append(f'String {name}() => _px({salt}, [{numbers}]);')
        return symbols[value] + '()'

    def replace(token):
        value = _value(token[0])
        if value in routes:
            return json.dumps(routes[value])  # Dart switch labels remain constants.
        return encode(value) if value in fields else token[0]

    source = _DART.sub(replace, source)
    private_names = {'anonymousToken': '_v0', 'deviceId': '_v1', 'seed': '_v2', 'time': '_v3'}
    source = _DART.sub(lambda m: private_names.get(m[0], m[0])
                       if not source[:m.start()].rstrip().endswith('.') else m[0], source)
    if methods:
        source = "import 'dart:convert' as _protocolUtf8;\n" + source
        source += '''
String _px(int salt, List<int> values) => _protocolUtf8.utf8.decode([
  for (var i = 0; i < values.length; i++) values[i] ^ ((salt + i * 31) & 255),
]);
''' + '\n'.join(methods) + '\n'
    verify_dart_protocol(source, routes, fields)
    return source


def protect_kotlin_bridge(source):
    """Lower the bridge's simple interpolations before JVM literal protection."""
    def lower(token):
        literal = token[0]
        if not literal.startswith('"'):
            return literal
        matches = list(re.finditer(r'(?<!\\)\$(?:\{([^{}]+)\}|([A-Za-z_]\w*))', literal[1:-1]))
        if not matches:
            return literal
        parts, cursor = [], 0
        for match in matches:
            segment = literal[1:-1][cursor:match.start()]
            if segment:
                parts.append('"' + segment + '"')
            parts.append('(' + (match[1] or match[2]) + ').toString()')
            cursor = match.end()
        if cursor < len(literal) - 2:
            parts.append('"' + literal[1:-1][cursor:] + '"')
        return '(' + ' + '.join(parts) + ')'

    return protect_protocol_literals(_TOKENS.sub(lower, source), 'kotlin')


def strip_flutter_sdk_comments(project, sdk):
    """Debug kernel embeds source text, including developer-only SDK comments.

    Run after schema extraction: the generator needs Protobuf field comments,
    while the packaged Flutter app must not carry those original names.
    """
    changed = []
    for path in sorted((project / sdk['packagePath'] / 'lib').rglob('*.dart')):
        original = path.read_text(encoding='utf-8')
        source = _DART.sub(lambda m: '\n' * m[0].count('\n')
                           if m[0].startswith(('//', '/*')) else m[0], original)
        if source != original:
            path.write_text(source, encoding='utf-8')
            relative = path.relative_to(project / sdk['packagePath'] / 'lib').as_posix()
            sdk.setdefault('compatibilityMigrations', []).append({
                'path': 'lib/' + relative, 'reason': 'remove_metadata_from_debug_kernel_sources',
                'beforeSha256': hashlib.sha256(original.encode()).hexdigest(),
                'afterSha256': hashlib.sha256(source.encode()).hexdigest(),
            })
            changed.append(path)
    return changed


def verify_flutter_sdk_paths(project, sdk, api_manifest):
    paths = [api['originUri'] for api in api_manifest.get('apis', []) if api.get('originUri')]
    if not paths:
        return
    pattern = re.compile('|'.join(re.escape(path) for path in paths))
    for source in (project / sdk['packagePath'] / 'lib').rglob('*.dart'):
        if pattern.search(source.read_text(encoding='utf-8')):
            raise ValueError('Flutter SDK source contains original API paths, including packaged debug metadata')
