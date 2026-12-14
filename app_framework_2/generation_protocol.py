"""The finite, versioned response protocol for every code-generation phase."""

import copy
import hashlib
import json


VERSION = 1
MAX_RESPONSE_ATTEMPTS = 2
FILES = 'files'
PLAN = 'plan'
PLAN_METADATA = 'plan_metadata'


def _object(properties):
    return {'type': 'object', 'additionalProperties': False,
            'properties': properties, 'required': list(properties)}


STRING = {'type': 'string'}
PATH = {'type': 'string', 'minLength': 1}
FILE = _object({'path': PATH, 'content': STRING})
PARAMETER = {'anyOf': [
    _object({'name': STRING, 'type': STRING}),
    _object({'name': STRING, 'type': STRING, 'default': {'type': ['string', 'null']}}),
]}
ENTRY = _object({'screen': STRING, 'path': PATH, 'symbol': STRING,
                 'parameters': {'type': 'array', 'items': PARAMETER}})
BATCH = _object({'id': STRING, 'screens': {'type': 'array', 'items': STRING},
                 'files': {'type': 'array', 'items': PATH},
                 'entryPoints': {'type': 'array', 'items': ENTRY}})
METADATA = {'batches': {'type': 'array', 'items': BATCH},
            'assemblyFiles': {'type': 'array', 'items': PATH}}
SCHEMAS = {
    FILES: _object({'files': {'type': 'array', 'minItems': 1, 'items': FILE}}),
    PLAN: _object({'sharedFiles': {'type': 'array', 'minItems': 1, 'items': FILE}, **METADATA}),
    PLAN_METADATA: _object(METADATA),
}


class ProtocolError(ValueError):
    def __init__(self, kind, message, *, payload=None):
        super().__init__(f'Codegen protocol v{VERSION}/{kind}: {message}')
        self.kind = kind
        self.payload = payload


class PlanMetadataError(ValueError):
    """Only this error permits a metadata-only repair with shared source frozen."""


def schema(kind, allowed_paths=None):
    if kind not in SCHEMAS:
        raise ValueError(f'Unknown code-generation response protocol: {kind}')
    result = copy.deepcopy(SCHEMAS[kind])
    if allowed_paths is not None:
        if kind != FILES or not allowed_paths:
            raise ValueError('A file response scope must contain allowed file paths')
        result['properties']['files']['items']['properties']['path']['enum'] = sorted(set(allowed_paths))
    return result


def response_format(kind, allowed_paths=None):
    return {'type': 'json_schema', 'json_schema': {
        'name': f'builder2_{kind}_v{VERSION}', 'strict': True, 'schema': schema(kind, allowed_paths)}}


def validate(payload, kind, allowed_paths=None):
    from jsonschema import Draft202012Validator
    errors = sorted(Draft202012Validator(schema(kind, allowed_paths)).iter_errors(payload),
                    key=lambda error: tuple(str(part) for part in error.absolute_path))
    if errors:
        error = errors[0]
        location = '/'.join(str(part) for part in error.absolute_path) or '<root>'
        # Never echo arbitrary model output/source through a validation exception.
        raise ProtocolError(kind, f'invalid structure at {location}; rule={error.validator}; '
                            f'required top-level fields={list(SCHEMAS[kind]["properties"])}', payload=payload)
    return payload


def parse_response(response, kind):
    """Strict JSON at the codegen boundary; no envelope or syntax guessing."""
    def unique_object(pairs):
        result = {}
        for key, value in pairs:
            if key in result:
                raise ValueError('duplicate JSON property')
            result[key] = value
        return result

    def invalid_constant(value):
        raise ValueError('non-JSON numeric constant')

    try:
        return json.loads(response, object_pairs_hook=unique_object, parse_constant=invalid_constant)
    except (ValueError, TypeError) as error:
        raise ProtocolError(kind, 'response must be one strict JSON object', payload=response) from error


def phase_kind(phase):
    return PLAN if phase == 'plan' else FILES


def cache_key(prompt, kind):
    return hashlib.sha256(json.dumps({'protocolVersion': VERSION, 'kind': kind, 'prompt': prompt},
                                     sort_keys=True, ensure_ascii=False).encode()).hexdigest()


def instructions(kind):
    keys = ', '.join(SCHEMAS[kind]['properties'])
    return (f'\nFIXED RESPONSE PROTOCOL v{VERSION}/{kind}: return exactly one JSON object with '
            f'top-level fields [{keys}], following the supplied JSON Schema. No alternate envelopes, '
            'extra fields, Markdown fences or explanations. File repair always uses files, never sharedFiles.\n')
