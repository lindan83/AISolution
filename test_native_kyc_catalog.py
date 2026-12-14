from pathlib import Path
from types import SimpleNamespace

import pytest

from app_framework_2.builder2_utils import Builder2BuildRepairPolicy, write_builder2_android_files
from app_framework_2.native_kyc_catalog import (
    MANIFEST_KEY,
    NativeKycOwnershipError,
    missing_native_kyc_calls,
    native_kyc_files,
    native_kyc_manifest,
    require_native_kyc_ownership,
    verify_native_kyc_sources,
)
from app_modules_integration_2.build_repair_utils import build_repair_patch_rejections
from app_modules_integration_2.integration_contracts import wire_dependent_option_catalogs


@pytest.mark.parametrize(('platform', 'language', 'extension'), [
    ('compose', 'kotlin', 'kt'),
    ('android', 'kotlin', 'kt'),
    ('android', 'java', 'java'),
])
def test_builder_and_integration_share_native_kyc_catalog(tmp_path, platform, language, extension):
    manifest = {
        'platform': platform, 'language': language, 'namespace': 'org.example.app',
        'interactionNavigation': {'actions': [{
            'id': 'open-picker', 'screen': 'form-alpha', 'dependentOptionField': 'town', 'execution': 'local',
        }]},
        'dependentOptionCatalogs': [{
            'screenId': 'form-alpha', 'field': 'town', 'parentField': 'province', 'dataSource': 'inputs/options.json',
            'options': [{'id': 'P', 'name': 'Province', 'children': [{'id': 'T', 'name': 'Town ``` $1'}]}],
        }],
        'dependentOptionResets': {'form-alpha': {'province': ['town']}},
        'kycFormData': {
            'choiceFields': [{'screenId': 'form-alpha', 'field': 'status',
                              'options': [{'label': 'Single', 'value': 'S'}]}],
            'birthYearFields': [{'screenId': 'form-alpha', 'field': 'birthDate',
                                 'birthYearMin': 1950, 'birthYearMax': 2000}],
        },
    }
    files = native_kyc_files(manifest['namespace'], language, manifest)
    owned, = files
    path = f'app/src/main/java/org/example/app/kycdata/KycFormOptions.{extension}'
    assert owned['path'] == path
    assert 'Town ``` ' + (r'\$1' if language == 'kotlin' else '$1') in owned['content']
    manifest[MANIFEST_KEY] = native_kyc_manifest(manifest['namespace'], language, manifest)

    write_builder2_android_files(SimpleNamespace(project_dir=tmp_path, app_output_dir=tmp_path), files)
    verify_native_kyc_sources(tmp_path, manifest)
    records, changed = wire_dependent_option_catalogs(tmp_path, manifest, None, platform=platform)
    assert changed == set()
    assert records == [{
        'screenId': 'form-alpha', 'field': 'town', 'dataSource': 'inputs/options.json', 'kind': 'local_options',
        'status': 'wired', 'interactionId': 'open-picker', 'source': path, 'parentCount': 1, 'optionCount': 1,
    }]

    other_source = {'path': f'{Path(path).parent}/Different.{extension}', 'content': 'class KycFormOptions {}'}
    with pytest.raises(NativeKycOwnershipError, match='redeclares KycFormOptions'):
        require_native_kyc_ownership([owned, other_source], files)

    source = tmp_path / path
    before = {path: source.read_bytes()}
    after = {path: before[path] + b'\n'}
    assert any('changed builder-owned native KYC source' in issue
               for issue in Builder2BuildRepairPolicy().patch_rejections(before, after))
    assert build_repair_patch_rejections(before, after) == [f'changed builder-owned native KYC source: {path}']
    source.write_bytes(after[path])
    with pytest.raises(ValueError, match='native KYC source is missing or changed'):
        wire_dependent_option_catalogs(tmp_path, manifest, None, platform=platform, apply=False)
    source.unlink()
    with pytest.raises(ValueError, match='native KYC source is missing or changed'):
        verify_native_kyc_sources(tmp_path, manifest)


def test_native_kyc_call_checks_follow_batch_screens_and_ignore_comments():
    manifest = {
        'dependentOptionCatalogs': [{'screenId': 'other-form'}],
        'dependentOptionResets': {'other-form': {'parent': ['child']}},
        'kycFormData': {'birthYearFields': [{'screenId': 'current-form'}]},
    }
    assert missing_native_kyc_calls(manifest, ['// KycFormOptions.birthYears(screen, date)'],
                                    ['current-form']) == ['birthYears']
    assert missing_native_kyc_calls(manifest, ['KycFormOptions . birthYears(screen, date)'],
                                    ['current-form']) == []
