"""Checks shared by generation and offline SDK / APK / AAB audits."""
import argparse
import json
from pathlib import Path
import re
import zipfile


# Keep strings intact: // inside a URL must never be mistaken for a comment.
_TOKENS = re.compile(
    r'(?P<string>\"\"\"[\s\S]*?\"\"\"|\'\'\'[\s\S]*?\'\'\'|'
    r'\"(?:\\.|[^\"\\])*\"|\'(?:\\.|[^\'\\])*\')|'
    r'(?P<comment>//[^\n]*|/\*[\s\S]*?\*/)', re.MULTILINE,
)


def without_comments(content):
    return _TOKENS.sub(lambda m: m[0] if m.group('string') else '\n' * m[0].count('\n'), content)


def decoded_escapes(content):
    return re.sub(r'\\(?:u\{([0-9a-fA-F]+)\}|u([0-9a-fA-F]{4})|x([0-9a-fA-F]{2}))',
                  lambda m: chr(int(next(g for g in m.groups() if g), 16)), content)


def forbidden_terms(api_doc):
    terms = {'originUri', 'originalKey', 'originalPath', 'originKey'}
    for api in api_doc.get('apis', []):
        origin = str(api.get('originUri') or '')
        if origin:
            terms.add(origin)
            leaf = origin.rstrip('/').rsplit('/', 1)[-1]
            # Short ordinary verbs (list/add/apply) also occur in language/library APIs.
            if len(leaf) >= 8:
                terms.add(leaf)
            base = ''.join(part[:1].upper() + part[1:] for part in origin.strip('/').split('/'))
            if len(base) >= 8:
                terms.add(base)
    return {term for term in terms if term}


def source_leaks(api_doc, files):
    terms = forbidden_terms(api_doc)
    # Wire keys are part of the server contract, including those unchanged by the server.
    wire_keys = {str(item.get('key') or item.get('originalKey') or '').rsplit('.', 1)[-1]
                 for api in api_doc.get('apis', [])
                 for group in ('showReqKeys', 'showRespKeys')
                 for item in api.get(group, []) if isinstance(item, dict)}
    for container in [api_doc, *api_doc.get('apis', [])]:
        envelope = (container.get('responseMapping') or {}).get('renameBodyKeys') or {}
        wire_keys.update(envelope.get(key, key) for key in ('code', 'msg', 'data'))
        schema = without_comments(str(container.get('protoSource') or ''))
        wire_keys.update(re.findall(r'\b([A-Za-z_]\w*)\s*=\s*\d+\s*[;\[]', schema))
    original_keys = {str(item.get('originalKey') or '').rsplit('.', 1)[-1]
                     for api in api_doc.get('apis', [])
                     for group in ('showReqKeys', 'showRespKeys')
                     for item in api.get(group, []) if isinstance(item, dict)} - wire_keys - {''}
    leaks = []
    for file in files:
        path = file['path'].replace('\\', '/')
        # Only developer documentation outside resource/asset trees may contain originals.
        if '/' not in path and path.endswith('.md'):
            continue
        code = decoded_escapes(without_comments(file['content']))
        lower = code.lower()
        for term in sorted(terms):
            if term.lower() in lower or term.lower() in path.lower().replace('_', ''):
                leaks.append(f'{path}: forbidden runtime name/path {term}')
        literals = {m['string'][1:-1] for m in _TOKENS.finditer(code) if m.group('string')}
        field_literals = original_keys & literals if ('/generated/' in '/' + path or Path(path).suffix in {'.json', '.xml', '.yaml', '.yml'}) else set()
        for key in sorted(field_literals):
            leaks.append(f'{path}: original parameter literal {key}')
        if 'FieldMapping(' in code:
            leaks.append(f'{path}: FieldMapping forbidden')
    return leaks


def artifact_findings(path, api_doc):
    """Keep ordinary endpoint-name collisions visible without confusing library symbols with API metadata."""
    terms = forbidden_terms(api_doc)
    ambiguous = set()
    for api in api_doc.get('apis', []):
        leaf = str(api.get('originUri') or '').rstrip('/').rsplit('/', 1)[-1]
        words = re.findall(r'[A-Z]?[a-z]+|[A-Z]+(?![a-z])|\d+', leaf)
        # Full paths, legacy API type names and metadata labels are always checked.
        # Single generic verbs/getters also name coroutine, Flutter and graphics APIs.
        if leaf in terms and (len(words) < 3 or len(leaf) < 12):
            ambiguous.add(leaf)
    leaks = []
    collisions = []
    with zipfile.ZipFile(path) as archive:
        for entry in archive.infolist():
            if entry.is_dir():
                continue
            data = archive.read(entry)
            lower = data.lower()
            filename = entry.filename.lower()
            for term in sorted(terms):
                needle = term.lower()
                if (needle in filename or needle.encode() in lower
                        or needle.encode('utf-16-le') in lower
                        or needle.encode('utf-16-be') in lower):
                    hit = {'entry': entry.filename, 'term': term}
                    (collisions if term in ambiguous else leaks).append(hit)
    return {'leaks': leaks, 'ambiguousNameHits': collisions}


def artifact_leaks(path, api_doc, *, strict_names=False):
    """Inspect decompressed DEX/native/resource entries; optionally fail on generic name collisions."""
    findings = artifact_findings(path, api_doc)
    return findings['leaks'] + (findings['ambiguousNameHits'] if strict_names else [])


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('target', type=Path, help='SDK output root or APK/AAB')
    parser.add_argument('--api-doc', type=Path)
    parser.add_argument('--report', type=Path)
    parser.add_argument('--strict-names', action='store_true',
                        help='Also fail on bare generic endpoint words that can name third-party APIs')
    args = parser.parse_args()
    doc_path = args.api_doc or args.target / 'api_clean.json'
    doc = json.loads(doc_path.read_text())
    if args.target.is_file():
        findings = artifact_findings(args.target, doc)
        leaks = findings['leaks'] + (findings['ambiguousNameHits'] if args.strict_names else [])
    else:
        root = args.target / 'source'
        files = [{'path': p.relative_to(root).as_posix(), 'content': p.read_text()}
                 for p in root.rglob('*') if p.is_file() and p.suffix in
                 {'.kt', '.java', '.dart', '.proto', '.json', '.xml', '.md', '.yaml', '.yml'}]
        leaks = source_leaks(doc, files)
    report = {'target': str(args.target), 'status': 'failed' if leaks else 'passed', 'leaks': leaks}
    if args.target.is_file():
        report['ambiguousNameHits'] = findings['ambiguousNameHits']
    if args.report:
        args.report.parent.mkdir(parents=True, exist_ok=True)
        args.report.write_text(json.dumps(report, ensure_ascii=False, indent=2))
    print(json.dumps(report, ensure_ascii=False, indent=2))
    raise SystemExit(1 if leaks else 0)


if __name__ == '__main__':
    main()
