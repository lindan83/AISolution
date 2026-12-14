from types import SimpleNamespace

import pytest

from app_framework_2.flutter_local_catalogs import (
    CATALOG_PATH, CONTRACT_PATH, MANIFEST_KEY, FlutterKycOwnershipError,
    flutter_kyc_manifest, materialize_flutter_kyc_sources, verify_flutter_kyc_sources,
)
from app_modules_integration_2.flutter_local_catalogs import CATALOG_FILENAME, wire_flutter_local_catalogs
from app_modules_integration_2.integration_contracts import wire_dependent_option_catalogs


def test_flutter_picker_directory_uses_manifest_field_ids_and_is_auditable(tmp_path):
    contract = tmp_path / 'lib/shared/contracts/kyc.dart'
    catalog = contract.with_name(CATALOG_FILENAME)
    contract.parent.mkdir(parents=True)
    contract.write_text(
        "import '../state/ui_operation.dart';\n\n"
        "final class KycBindings {\n"
        "  const KycBindings({this.catalog, this.loadProfile,\n"
        "    this.localDependentCatalog, this.resetRows = const []});\n"
        "}\n",
        encoding="utf-8",
    )
    manifest = {
        "interactionNavigation": {"actions": [{
            "id": "load-zones", "screen": "customer-form", "dependentOptionField": "zone",
            "execution": "local",
        }]},
        "dependentOptionCatalogs": [{
            "screenId": "customer-form", "field": "zone", "parentField": "district",
            "dataSource": "inputs/app-specific.json",
            "options": [{"id": "N", "name": "Nord", "children": [{"id": "Z", "name": "Zone $1"}]}],
        }],
        "dependentOptionResets": {"customer-form": {"district": ["zone", "quarter"], "zone": ["quarter"]}},
        "kycFormData": {"choiceFields": [{
            "screenId": "customer-form", "field": "civilStatus",
            "options": [{"label": "Single", "value": "S"}],
        }], "birthYearFields": [{
            "screenId": "customer-form", "field": "birthday", "birthYearMin": 1950, "birthYearMax": 2000,
        }]},
    }

    records, changed = wire_flutter_local_catalogs(tmp_path, manifest)
    assert changed == {str(catalog), str(contract)}
    assert records[0]["status"] == "wired"
    assert records[0]["interactionId"] == "load-zones"
    assert "this.loadProfile" in contract.read_text()
    generated = catalog.read_text()
    assert '"zone": ("district", {' in generated
    assert r'KycChoice(label: "Zone \$1", value: "Z")' in generated
    assert 'KycChoice(label: "Single", value: "S")' in generated
    assert "BirthYearBounds(first: 1950, last: 2000)" in generated
    assert 'field: "district", clearField: "quarter"' in generated

    assert wire_dependent_option_catalogs(tmp_path, manifest, None, platform="flutter", apply=False) == (records, set())
    catalog.unlink()
    pending, changed = wire_dependent_option_catalogs(tmp_path, manifest, None, platform="flutter", apply=False)
    assert pending[0]["status"] == "review"
    assert not changed


def test_flutter_row_catalog_locates_typed_declarations_under_renamed_libraries(tmp_path):
    bindings = tmp_path / 'lib/form/ports.dart'
    bindings.parent.mkdir(parents=True)
    bindings.write_text(
        "import 'geography.dart';\n"
        "class KycBindings {\n"
        "  const KycBindings({this.catalog, this.loadProfile});\n"
        "  final KycCatalog? catalog;\n"
        "  final Object? loadProfile;\n"
        "}\n",
        encoding='utf-8',
    )
    owner = bindings.with_name('geography.dart')
    owner.write_text(
        "class KycCatalog {\n"
        "  const KycCatalog ({\n"
        "    this.choiceRows = const <KycChoiceRow>[],\n"
        "    this.resetRows = const [], this.birthYearRows = const [],\n"
        "    this.rulesByScreen = const <String, String>{},\n"
        "  });\n"
        "}\n",
        encoding='utf-8',
    )
    manifest = {
        'dependentOptionCatalogs': [
            {'screenId': 'form', 'field': 'zone', 'parentField': 'district', 'dataSource': 'inputs/form.json',
             'options': [{'id': 'N', 'name': 'North', 'children': [{'id': 'Z', 'name': 'Zone'}]}]},
            {'screenId': 'form', 'field': 'quarter', 'parentField': 'zone', 'dataSource': 'inputs/form.json',
             'options': [{'id': 'Z', 'name': 'Zone', 'children': [{'id': 'Q', 'name': 'Quarter'}]}]},
        ],
        'dependentOptionResets': {'form': {'district': ['zone'], 'zone': ['quarter']}},
        'kycFormData': {'birthYearFields': [
            {'screenId': 'form', 'field': 'birthday', 'birthYearMin': 1950, 'birthYearMax': 2000},
        ]},
    }

    records, changed = wire_flutter_local_catalogs(tmp_path, manifest)
    emitted = owner.with_name('kyc_local_catalog.dart')
    assert changed == {str(bindings), str(owner), str(emitted)}
    assert {row['source'] for row in records} == {'lib/form/kyc_local_catalog.dart'}
    assert all(row['status'] == 'wired' for row in records)
    assert 'this.catalog = const KycCatalog()' in bindings.read_text()
    assert 'this.rulesByScreen = const <String, String>{}' in owner.read_text()
    assert 'this.choiceRows = _manifestChoiceRows' in owner.read_text()
    generated = emitted.read_text()
    assert 'part of "geography.dart";' in generated
    assert 'parentValues: {"district": "N"}' in generated
    assert 'parentValues: {"zone": "Z"}' in generated
    assert generated.count('fieldId: "zone"') == 1
    assert 'KycBirthYears(first: 1950, last: 2000)' in generated
    assert wire_dependent_option_catalogs(tmp_path, manifest, None, platform='flutter', apply=False) == (records, set())


def test_new_flutter_catalog_is_owned_and_verified_without_ai_contract(tmp_path):
    from app_framework_2.builder2_utils import Builder2BuildRepairPolicy
    from app_framework_2.flutter_utils import write_flutter_files

    manifest = {
        'dependentOptionCatalogs': [
            {'screenId': 'form', 'field': 'zone', 'parentField': 'district', 'dataSource': 'inputs/form.json',
             'options': [{'id': 'N', 'name': 'North', 'children': [{'id': 'Z', 'name': 'Zone ``` $1'}]}]},
        ],
        'dependentOptionResets': {'form': {'district': ['zone']}},
        'kycFormData': {'birthYearFields': [
            {'screenId': 'form', 'field': 'birthday', 'birthYearMin': 1950, 'birthYearMax': 2000},
        ]},
    }
    authored = [{'path': 'lib/renamed_entry.dart',
                 'content': "import 'shared/contracts/kyc.dart';\nfinal form = const KycBindings();\n"}]
    output = materialize_flutter_kyc_sources(authored, manifest)
    assert [file['path'] for file in output] == [authored[0]['path'], CONTRACT_PATH, CATALOG_PATH]
    assert materialize_flutter_kyc_sources(output, manifest) == output
    manifest[MANIFEST_KEY] = flutter_kyc_manifest(manifest)

    write_flutter_files(SimpleNamespace(project_dir=tmp_path), output)
    verify_flutter_kyc_sources(tmp_path, manifest)
    records, changed = wire_dependent_option_catalogs(tmp_path, manifest, None, platform='flutter')
    assert not changed and records[0]['status'] == 'wired'
    assert records[0]['source'] == CATALOG_PATH
    assert '```' in (tmp_path / CATALOG_PATH).read_text()
    existing = (tmp_path / CATALOG_PATH).read_bytes()
    tampered = existing + b'\n'
    assert Builder2BuildRepairPolicy().patch_rejections({CATALOG_PATH: existing}, {CATALOG_PATH: tampered})
    (tmp_path / CATALOG_PATH).write_bytes(tampered)
    with pytest.raises(ValueError, match='Builder-owned Flutter KYC source'):
        wire_dependent_option_catalogs(tmp_path, manifest, None, platform='flutter')
    assert (tmp_path / CATALOG_PATH).read_bytes() == tampered


@pytest.mark.parametrize('file', [
    {'path': CONTRACT_PATH, 'content': '// AI wrote a reserved file'},
    {'path': 'lib/another_name.dart', 'content': 'final class KycCatalog {}'},
])
def test_flutter_codegen_rejects_ai_ownership_even_under_another_name(file):
    design = {'interactionNavigation': {'actions': [{'screen': 'form', 'kycSubmitStage': 'combined'}]}}
    with pytest.raises(FlutterKycOwnershipError, match=file['path']):
        materialize_flutter_kyc_sources([file], design)


def test_batched_flutter_codegen_supplies_kyc_contract_to_the_ai_and_assembly(tmp_path, monkeypatch):
    from app_framework_2 import app_builder2 as builder
    from app_framework_2.builder2_utils import generate_batched_code

    monkeypatch.chdir(tmp_path)
    (tmp_path / 'interaction_document.json').write_text('{}')
    design = {'localConfig': {}, 'kycFormData': {'choiceFields': [
        {'screenId': 'form', 'field': 'option', 'options': [{'label': 'Alpha', 'value': 'A'}]},
    ]}}
    config = SimpleNamespace(
        platform='flutter', architecture='MVVM', namespace='example.app', appid='mock',
        design_dir=tmp_path, interaction_design=design, description='', platform_description='',
        execution_mode='serial', use_cache=False,
    )
    screens = [{'screen_name': 'form', 'states': []}]
    for name, callback in {
        '_config_html_groups': lambda *_: {},
        '_config_html_components': lambda *_: [],
        'code_generation_html_index': lambda *_: '',
        'code_generation_binding_screen_rules': lambda *_: '',
        'generate_code_prompt': lambda *_: 'page code generation',
        'find_binding_screen_delegations': lambda *_: [],
        'html_assets': lambda *_: {},
        'build_input_fingerprint': lambda *_: 'fixed',
    }.items():
        monkeypatch.setattr(builder, name, callback)

    requested = []

    def ask_json(*, task_name, prompt, **_):
        requested.append(task_name)
        assert CONTRACT_PATH in prompt
        if task_name == 'generate-code:plan':
            shared = [{'path': 'lib/theme.dart', 'content': 'const theme = 1;'}]
            if requested.count(task_name) == 1:
                shared.append({'path': 'lib/ai_catalog.dart', 'content': 'class KycBindings {}'})
            else:
                assert 'redeclares KycBindings' in prompt
                assert 'PLAN METADATA REPAIR' not in prompt
            return {
                'sharedFiles': shared,
                'batches': [{
                    'id': 'batch-1', 'screens': ['form'], 'files': ['lib/renamed_form.dart'],
                    'entryPoints': [{
                        'screen': 'form', 'path': 'lib/renamed_form.dart', 'symbol': 'RenamedForm',
                        'parameters': [{'name': 'bindings', 'type': 'KycBindings', 'default': 'const KycBindings()'}],
                    }],
                }],
                'assemblyFiles': ['lib/app/app_host.dart', 'pubspec.yaml', 'android/app/src/main/kotlin/Entry.kt'],
            }
        if task_name == 'generate-code:batch-1':
            assert 'final class KycBindings' in prompt
            return {'files': [{
                'path': 'lib/renamed_form.dart',
                'content': "import 'shared/contracts/kyc.dart';\n"
                           "class RenamedForm { const RenamedForm({this.bindings = const KycBindings()}); "
                           "final KycBindings bindings; }",
            }]}
        assert task_name == 'generate-code:assembly'
        assert 'final class KycBindings' in prompt
        return {'files': [
            {'path': 'lib/app/app_host.dart', 'content': "import '../renamed_form.dart';\n"
             "import '../shared/contracts/root_ui_bindings.dart';\n"
             "Future<void> runBuilder2App(RootUiBindings bindings) async { runApp(RenamedForm(bindings: bindings.kyc)); }"},
            {'path': 'pubspec.yaml', 'content': 'name: test_project\n'},
            {'path': 'android/app/src/main/kotlin/Entry.kt',
             'content': 'fun configure() { Builder2BusinessHost.attach(this, flutterEngine) }'},
        ]}

    monkeypatch.setattr(builder, 'ask_json', ask_json)
    result = generate_batched_code(config, screens, [], {}, None)
    paths = [file['path'] for file in result]
    assert paths.count(CONTRACT_PATH) == paths.count(CATALOG_PATH) == 1
    assert 'lib/ai_catalog.dart' not in paths
    assert requested == ['generate-code:plan', 'generate-code:plan', 'generate-code:batch-1', 'generate-code:assembly']
