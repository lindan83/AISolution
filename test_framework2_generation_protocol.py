import copy
import hashlib
import json
from types import SimpleNamespace

import pytest
from jsonschema import Draft202012Validator

from app_framework_2.generation_protocol import (
    FILES, PLAN, PLAN_METADATA, SCHEMAS, MAX_RESPONSE_ATTEMPTS,
    ProtocolError, PlanMetadataError, cache_key, instructions, parse_response, response_format, validate,
)
from app_framework_2 import app_builder2 as builder
from app_framework_2 import builder2_utils as utils


def plan():
    return {
        'sharedFiles': [{'path': 'lib/theme.dart', 'content': 'const theme = 1;'},
                        {'path': 'lib/keep.dart', 'content': 'const keep = 2;'}],
        'batches': [{'id': 'batch-1', 'screens': ['home'], 'files': ['lib/home.dart'],
                     'entryPoints': [{'screen': 'home', 'path': 'lib/home.dart',
                                      'symbol': 'Home', 'parameters': []}]}],
        'assemblyFiles': ['pubspec.yaml'],
    }


@pytest.mark.parametrize('kind', [FILES, PLAN, PLAN_METADATA])
def test_fixed_protocol_schemas_are_strict_and_independent(kind):
    payload = {'files': [{'path': 'a.kt', 'content': ''}]} if kind == FILES else plan()
    if kind == PLAN_METADATA:
        payload.pop('sharedFiles')
    Draft202012Validator.check_schema(SCHEMAS[kind])
    assert validate(payload, kind) is payload
    for invalid in ([], None, 'text', {}, dict(payload, unknown=[])):
        with pytest.raises(ProtocolError):
            validate(invalid, kind)
    other = copy.deepcopy(payload)
    if kind == PLAN_METADATA:
        other['batches'][0]['entryPoints'][0]['unknown'] = 1
    else:
        other['files' if kind == FILES else 'sharedFiles'][0]['unknown'] = 1
    with pytest.raises(ProtocolError, match='additionalProperties'):
        validate(other, kind)


@pytest.mark.parametrize('payload', [
    {'sharedFiles': []}, {'sources': []}, {'files': []},
    {'files': [{'path': 'a.kt', 'content': None}]},
    {'files': [{'path': 'a.kt', 'content': '', 'language': 'kotlin'}]},
])
def test_file_response_does_not_guess_aliases_or_invalid_entries(payload):
    with pytest.raises(ProtocolError):
        validate(payload, FILES)


@pytest.mark.parametrize('raw', [
    '```json\n{"files":[]}\n```', 'Answer: {"files":[]}',
    '{"files":[],"files":[]}', '{"files":NaN}', '{"files":Infinity}',
    '{"files":[]} trailing', '{"files":',
])
def test_codegen_parser_rejects_noncanonical_json(raw):
    with pytest.raises(ProtocolError):
        parse_response(raw, FILES)


def test_patch_ownership_and_invalid_response_preserve_original():
    original = plan()
    snapshot = copy.deepcopy(original)
    for patch in ({'files': [{'path': 'other.kt', 'content': 'wrong'}]},
                  {'sharedFiles': original['sharedFiles']},
                  {'files': original['sharedFiles'], 'batches': []}):
        with pytest.raises(ProtocolError):
            utils.merge_phase_repair(original, patch, ['lib/theme.dart'])
        assert original == snapshot
    merged = utils.merge_phase_repair(original, {'files': [
        {'path': 'lib/theme.dart', 'content': 'fixed'}]}, ['lib/theme.dart'])
    assert merged['sharedFiles'][1] == original['sharedFiles'][1]
    assert merged['batches'] == original['batches']
    assert merged['assemblyFiles'] == original['assemblyFiles']
    assert original == snapshot


def test_plan_metadata_classification_is_explicit(monkeypatch):
    metadata_bad = plan()
    metadata_bad['batches'][0]['screens'] = ['wrong']
    with pytest.raises(PlanMetadataError):
        utils.validate_plan(metadata_bad, [[{'screen_name': 'home'}]], 'flutter')
    monkeypatch.setattr(builder, 'find_forbidden_network_code', lambda _: ['lib/theme.dart: forbidden'])
    with pytest.raises(utils.PhaseValidationError) as caught:
        utils.validate_plan(plan(), [[{'screen_name': 'home'}]], 'flutter')
    assert not isinstance(caught.value, PlanMetadataError)
    assert caught.value.repair_paths == ['lib/theme.dart']
    monkeypatch.setattr(builder, 'find_forbidden_network_code', lambda _: ['unlocated source issue'])
    with pytest.raises(ValueError) as caught:
        utils.validate_plan(plan(), [[{'screen_name': 'home'}]], 'flutter')
    assert not isinstance(caught.value, PlanMetadataError)


class ImmediateScheduler:
    def __init__(self, response):
        self.response = response
        self.calls = 0

    def submit(self, request, callback, name):
        self.calls += 1
        callback(self.response)


@pytest.mark.parametrize('raw', ['{"sources":[]}', 'not JSON', '```json\n{"files":[]}\n```'])
def test_ask_json_rejects_protocol_once_without_nested_retries(raw):
    scheduler = ImmediateScheduler(raw)
    with pytest.raises(ProtocolError):
        builder.ask_json('generate', scheduler, task_name='generate-code:batch-1',
                         response_format=response_format(FILES), parse_retries=10)
    assert scheduler.calls == 1


def test_ask_json_validates_owned_paths_and_requires_schema():
    scheduler = ImmediateScheduler('{"files":[{"path":"other.kt","content":""}]}')
    with pytest.raises(ProtocolError):
        builder.ask_json('generate', scheduler, task_name='generate-code',
                         response_format=response_format(FILES, ['allowed.kt']))
    with pytest.raises(ValueError, match='requires an explicit'):
        builder.ask_json('generate', scheduler, task_name='generate-code')
    assert scheduler.calls == 1


@pytest.fixture
def pipeline(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    config = SimpleNamespace(platform='flutter', architecture='MVVM', namespace='example.app',
                             appid='mock', design_dir=tmp_path, interaction_design={'localConfig': {}},
                             description='', platform_description='', execution_mode='serial', use_cache=False)
    for name, callback in {
        '_config_html_groups': lambda *_: {}, '_config_html_components': lambda *_: [],
        'code_generation_html_index': lambda *_: '', 'code_generation_binding_screen_rules': lambda *_: '',
        'generate_code_prompt': lambda *_: 'page code', 'build_input_fingerprint': lambda *_: 'fixed',
        'validate_generated_project_files': lambda config, screens, files, **_: files,
        'find_forbidden_network_code': lambda files: [f['path'] + ': forbidden' for f in files if f['content'] == 'bad'],
        'find_prompt_text_leakage': lambda *_: [],
    }.items():
        monkeypatch.setattr(builder, name, callback)
    calls = []

    def run(respond):
        def ask_json(**kwargs):
            assert kwargs['parse_retries'] == 0
            assert kwargs['response_format']['type'] == 'json_schema'
            assert kwargs['response_format']['json_schema']['strict'] is True
            calls.append(kwargs)
            return respond(kwargs)
        monkeypatch.setattr(builder, 'ask_json', ask_json)
        return utils.generate_batched_code(config, [{'screen_name': 'home', 'states': []}], [], {}, None)

    def normal(kwargs):
        phase = kwargs['task_name'].split(':')[-1]
        if phase == 'plan':
            return plan()
        path = 'lib/home.dart' if phase == 'batch-1' else 'pubspec.yaml'
        return {'files': [{'path': path, 'content': 'const home = 1;' if phase == 'batch-1' else 'name: mock'}]}

    return SimpleNamespace(run=run, normal=normal, config=config, calls=calls, root=tmp_path)


@pytest.mark.parametrize('phase', ['plan', 'batch-1', 'assembly'])
def test_every_phase_rejects_arbitrary_envelopes_then_uses_fixed_schema(pipeline, phase):
    attempts = 0
    def respond(kwargs):
        nonlocal attempts
        if kwargs['task_name'] == 'generate-code:' + phase:
            attempts += 1
            if attempts == 1:
                return {'arbitrary': []}
        return pipeline.normal(kwargs)
    result = pipeline.run(respond)
    assert attempts == MAX_RESPONSE_ATTEMPTS
    assert len(result) == 4
    assert list(pipeline.root.rglob(f'{phase}.protocol-rejected-1.json'))
    pipeline.config.use_cache = True
    previous = len(pipeline.calls)
    assert pipeline.run(lambda _: pytest.fail('valid cache should be reused')) == result
    assert len(pipeline.calls) == previous


@pytest.mark.parametrize('phase', ['plan', 'batch-1', 'assembly'])
def test_protocol_failure_is_bounded_and_completed_phases_remain(pipeline, phase):
    def respond(kwargs):
        if kwargs['task_name'] == 'generate-code:' + phase:
            return {'wrong': []}
        return pipeline.normal(kwargs)
    with pytest.raises(ValueError, match='completed phases retained'):
        pipeline.run(respond)
    assert sum(c['task_name'] == 'generate-code:' + phase for c in pipeline.calls) == MAX_RESPONSE_ATTEMPTS
    assert not list(pipeline.root.rglob(phase + '.json'))
    assert not list(pipeline.root.rglob(phase + '.rejected-*.json'))
    progress = json.loads(next(pipeline.root.rglob('progress.json')).read_text())
    assert progress['protocolVersion'] == 1
    assert progress['status'] == 'failed'
    if phase != 'plan':
        assert list(pipeline.root.rglob('plan.json'))


def test_retained_source_scope_survives_invalid_patch_and_cache_recovery(pipeline):
    attempts = 0
    def first(kwargs):
        nonlocal attempts
        attempts += 1
        if attempts == 1:
            payload = plan()
            payload['sharedFiles'][0]['content'] = 'bad'
            return payload
        assert kwargs['response_format']['json_schema']['name'] == 'builder2_files_v1'
        return {'sharedFiles': [{'path': 'lib/theme.dart', 'content': 'wrong alias'}]}
    with pytest.raises(ValueError):
        pipeline.run(first)
    retained = next(pipeline.root.rglob('plan.rejected-1.json')).read_bytes()
    pipeline.config.use_cache = True
    attempts = 0
    def resumed(kwargs):
        nonlocal attempts
        if kwargs['task_name'] == 'generate-code:plan':
            attempts += 1
            spec = kwargs['response_format']['json_schema']
            assert spec['name'] == 'builder2_files_v1'
            assert spec['schema']['properties']['files']['items']['properties']['path']['enum'] == ['lib/theme.dart']
            if attempts == 1:
                return {'wrong': []}
            return {'files': [{'path': 'lib/theme.dart', 'content': 'fixed'}]}
        return pipeline.normal(kwargs)
    result = pipeline.run(resumed)
    assert attempts == 2
    assert result[:2] == [{'path': 'lib/theme.dart', 'content': 'fixed'}, plan()['sharedFiles'][1]]
    assert next(pipeline.root.rglob('plan.rejected-1.json')).read_bytes() == retained


def test_metadata_repair_has_its_own_schema_and_cannot_mutate_source(pipeline):
    attempts = 0
    def respond(kwargs):
        nonlocal attempts
        attempts += 1
        if attempts == 1:
            payload = plan()
            payload['batches'][0]['screens'] = ['wrong']
            return payload
        assert kwargs['response_format']['json_schema']['name'] == 'builder2_plan_metadata_v1'
        assert set(kwargs['response_format']['json_schema']['schema']['properties']) == {'batches', 'assemblyFiles'}
        return plan()  # Illegal: metadata response includes shared source.
    with pytest.raises(ValueError):
        pipeline.run(respond)
    retained = json.loads(next(pipeline.root.rglob('plan.rejected-1.json')).read_text())['data']
    assert retained['batches'][0]['screens'] == ['wrong']
    assert not list(pipeline.root.rglob('plan.rejected-2.json'))
    assert not list(pipeline.root.rglob('plan.json'))


def test_single_generation_protocol_failure_retries_with_same_scope(pipeline, monkeypatch):
    attempts = 0
    def project_check(*_, **__):
        raise utils.PhaseValidationError('repair home', ['lib/home.dart'])
    monkeypatch.setattr(builder, 'validate_generated_project_files', project_check)
    def respond(**kwargs):
        nonlocal attempts
        attempts += 1
        if attempts == 1:
            return {'files': [{'path': 'lib/home.dart', 'content': 'bad'}]}
        assert kwargs['parse_retries'] == 0
        assert kwargs['response_format']['json_schema']['schema']['properties']['files']['items']['properties']['path']['enum'] == ['lib/home.dart']
        return {'sharedFiles': []}
    monkeypatch.setattr(builder, 'ask_json', respond)
    with pytest.raises(ValueError, match='protocol v1/files'):
        builder._generate_code_single(pipeline.config, [], [], {}, None)
    assert attempts == MAX_RESPONSE_ATTEMPTS


def test_phase_cache_fingerprint_includes_protocol_kind():
    assert cache_key('same', FILES) != cache_key('same', PLAN)
    assert cache_key('same', FILES) != cache_key('other', FILES)


def test_exact_prompt_legacy_cache_is_revalidated_and_migrated(pipeline):
    result = pipeline.run(pipeline.normal)
    for call in pipeline.calls:
        phase = call['task_name'].split(':')[-1]
        kind = PLAN if phase == 'plan' else FILES
        prompt = call['prompt'].removesuffix(instructions(kind))
        path = next(pipeline.root.rglob(phase + '.json'))
        payload = json.loads(path.read_text())['data']
        builder.write_cache(path, hashlib.sha256(prompt.encode()).hexdigest(), payload)
    pipeline.config.use_cache = True
    assert pipeline.run(lambda _: pytest.fail('valid legacy caches must pass all checks')) == result
    for call in pipeline.calls:
        phase = call['task_name'].split(':')[-1]
        kind = PLAN if phase == 'plan' else FILES
        prompt = call['prompt'].removesuffix(instructions(kind))
        assert builder.read_cache(next(pipeline.root.rglob(phase + '.json')), cache_key(prompt, kind)) is not None


def test_invalid_cache_is_not_promoted_or_used_as_repair_evidence(pipeline):
    pipeline.run(pipeline.normal)
    path = next(pipeline.root.rglob('plan.json'))
    envelope = json.loads(path.read_text())
    builder.write_cache(path, envelope['fingerprint'], {'other': []})
    pipeline.config.use_cache = True
    def respond(kwargs):
        assert kwargs['response_format']['json_schema']['name'] == 'builder2_plan_v1'
        assert 'FILE REPAIR SCOPE' not in kwargs['prompt']
        return pipeline.normal(kwargs)
    result = pipeline.run(respond)
    assert result[:2] == plan()['sharedFiles']
    assert json.loads(path.read_text())['data'] == plan()


def test_metadata_success_preserves_shared_sources(pipeline):
    attempts = 0
    def respond(kwargs):
        nonlocal attempts
        if kwargs['task_name'] == 'generate-code:plan':
            attempts += 1
            payload = plan()
            if attempts == 1:
                payload['batches'][0]['screens'] = ['wrong']
            else:
                assert kwargs['response_format']['json_schema']['name'] == 'builder2_plan_metadata_v1'
                payload.pop('sharedFiles')
            return payload
        return pipeline.normal(kwargs)
    assert pipeline.run(respond)[:2] == plan()['sharedFiles']
    assert attempts == 2


def test_parse_and_structure_errors_share_phase_attempt_budget(pipeline):
    attempts = 0
    def respond(kwargs):
        nonlocal attempts
        attempts += 1
        if attempts == 1:
            raise ProtocolError(PLAN, 'malformed JSON', payload='broken JSON')
        return {'invalid': []}
    with pytest.raises(ValueError):
        pipeline.run(respond)
    assert attempts == MAX_RESPONSE_ATTEMPTS


def test_provider_adapters_preserve_fixed_schema():
    from app_framework_2.litellm_provider import LiteLLMProvider
    from app_framework_2.claude_code_provider import ClaudeCodeProvider
    fmt = response_format(FILES, ['owned.kt'])
    config = object.__new__(LiteLLMProvider)._build_text_config(SimpleNamespace(response_format=fmt))
    assert config['format']['schema'] == fmt['json_schema']['schema']
    assert config['format']['strict'] is True
    assert ClaudeCodeProvider._extract_json_schema(fmt) == fmt['json_schema']['schema']


def test_gemini_never_silently_drops_requested_schema(monkeypatch):
    module = pytest.importorskip('app_framework_2.gemini_provider')
    from app_framework_2.llm_request import LLMRequest
    provider = object.__new__(module.GeminiProvider)
    provider.model = 'test'
    provider.client = SimpleNamespace(models=SimpleNamespace(generate_content=lambda **_: pytest.fail('must not send downgraded request')))
    def reject_config(**kwargs):
        raise ValueError('unsupported schema')
    monkeypatch.setattr(module.types, 'GenerateContentConfig', reject_config)
    with pytest.raises(ValueError, match='requested JSON Schema'):
        provider.generate(LLMRequest(prompt='generate', response_format=response_format(PLAN)))
