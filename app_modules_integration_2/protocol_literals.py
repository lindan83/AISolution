"""Keep integration protocol metadata out of JVM constant string pools.

This is static obfuscation, not encryption against runtime inspection. Values are
decoded unchanged, including wire names that the server still requires.
"""

import hashlib
import json
import re


_TOKENS = re.compile(r'//[^\n]*|/\*[\s\S]*?\*/|"(?:\\.|[^"\\])*"|\'(?:\\.|[^\'\\])*\'|[A-Za-z_]\w*|.', re.S)
_ANNOTATION = re.compile(r'@(?:Suppress|SuppressWarnings)\s*\([^)]*\)')


def _mask(source):
    return _TOKENS.sub(lambda m: ' ' * len(m[0]) if m[0].startswith(('"', "'", '//', '/*')) else m[0], source)


def _string_switches(source):
    """Lower the template's String switches; decoded labels are not constants."""
    for variable in ('id', 'role', 'name', 'origin'):
        match = re.search(r'\bswitch\s*\(\s*' + variable + r'\s*\)\s*\{', _mask(source))
        if not match:
            raise ValueError('Missing business template String switch: ' + variable)
        masked = _mask(source)
        depth, end = 1, match.end()
        while depth and end < len(source):
            depth += (masked[end] == '{') - (masked[end] == '}')
            end += 1
        if depth:
            raise ValueError('Unbalanced business template switch')
        body = source[match.end():end - 1]
        # Match only labels at the switch's own depth, including grouped labels.
        masked_body = _mask(body)
        labels, depth = [], 0
        for token in _TOKENS.finditer(body):
            if depth == 0 and token[0] in ('case', 'default'):
                label = re.match(r'case\s+("(?:\\.|[^"\\])*")\s*:|default\s*:', body[token.start():])
                if not label:
                    raise ValueError('Unsupported business String switch label')
                labels.append((token.start(), token.start() + label.end(), label[1]))
            if masked_body[token.start():token.end()].strip() == '{':
                depth += 1
            elif masked_body[token.start():token.end()].strip() == '}':
                depth -= 1
        branches, pending = [], []
        for index, (_, start, value) in enumerate(labels):
            pending.append(value)
            stop = labels[index + 1][0] if index + 1 < len(labels) else len(body)
            statements = body[start:stop].strip()
            if not statements:
                continue
            if None in pending:
                if pending != [None] or index != len(labels) - 1:
                    raise ValueError('Unsupported business switch default')
                header = 'else' if branches else ''
            else:
                header = ('if' if not branches else 'else if') + ' (' + ' || '.join(
                    f'{literal}.equals({variable})' for literal in pending) + ')'
            branches.append(header + ' {\n' + statements + '\n}')
            pending = []
        if pending or not labels or labels[-1][2] is not None:
            raise ValueError('Business String switch needs a terminating default')
        source = source[:match.start()] + '\n'.join(branches) + source[end:]
    return source


def verify_protocol_literals(source):
    """Fail closed if a repair/template introduces any unprotected JVM literal."""
    for annotation in _ANNOTATION.finditer(source):
        if any(json.loads(token[0]) not in {'DEPRECATION', 'UNCHECKED_CAST', 'deprecation', 'unchecked'}
               for token in _TOKENS.finditer(annotation[0]) if token[0].startswith('"')):
            raise ValueError('Unexpected business compiler annotation literal')
    clean = _ANNOTATION.sub(lambda m: ' ' * len(m[0]), source)
    if any(token[0].startswith('"') for token in _TOKENS.finditer(clean)):
        raise ValueError('Generated business adapter contains unprotected string literals')


def protect_protocol_literals(source, language):
    if language == 'java':
        source = _string_switches(source)
    elif language != 'kotlin':
        raise ValueError('Unsupported JVM business language')
    annotations = [(m.start(), m.end()) for m in _ANNOTATION.finditer(source)]
    symbols, methods = {}, []

    def replace(token):
        literal = token[0]
        if not literal.startswith('"') or any(start <= token.start() < end for start, end in annotations):
            return literal
        if language == 'kotlin' and re.search(r'(?<!\\)\$', literal):
            raise ValueError('Business template interpolation must use explicit concatenation')
        value = json.loads(literal.replace(r'\$', '$') if language == 'kotlin' else literal)
        if value not in symbols:
            symbol = 'p' + str(len(symbols))
            symbols[value] = symbol
            salt = hashlib.sha256(value.encode('utf-8')).digest()[0] or 137
            encoded = ', '.join(str(byte ^ ((salt + index * 31) & 255))
                                for index, byte in enumerate(value.encode('utf-8')))
            if language == 'java':
                methods.append(f'    private static String {symbol}() {{ return px({salt}, new int[] {{{encoded}}}); }}')
            else:
                methods.append(f'    private fun {symbol}(): String = px({salt}, intArrayOf({encoded}))')
        return symbols[value] + '()'

    source = _TOKENS.sub(replace, source)
    if language == 'kotlin':
        # Suspend-lambda DebugMetadata can retain local variable names in DEX.
        # These are private template variables, not external SDK properties.
        private_names = {'mobile': 'v0', 'seed': 'v1', 'time': 'v2', 'token': 'v3', 'country': 'v4'}
        source = _TOKENS.sub(lambda m: private_names.get(m[0], m[0])
                            if not source[:m.start()].rstrip().endswith('.') else m[0], source)
    if language == 'java':
        decoder = '''    private static String px(int salt, int[] values) {
        byte[] bytes = new byte[values.length];
        for (int i = 0; i < values.length; i++) bytes[i] = (byte) (values[i] ^ ((salt + i * 31) & 255));
        return new String(bytes, java.nio.charset.StandardCharsets.UTF_8);
    }
'''
    else:
        decoder = '''    private fun px(salt: Int, values: IntArray): String {
        val bytes = ByteArray(values.size) { i -> (values[i] xor ((salt + i * 31) and 255)).toByte() }
        return String(bytes, Charsets.UTF_8)
    }
'''
    end = source.rfind('}')
    source = source[:end] + decoder + '\n'.join(methods) + '\n' + source[end:]
    verify_protocol_literals(source)
    return source
