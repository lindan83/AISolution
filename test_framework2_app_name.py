import xml.etree.ElementTree as ET
from types import SimpleNamespace

import pytest

from app_framework_2.android_app_identity import ensure_android_app_name, app_name_literal
from app_framework_2.builder2_utils import write_builder2_android_files, Builder2BuildRepairPolicy


@pytest.mark.parametrize('platform', ['compose', 'android'])
@pytest.mark.parametrize('generated_path', ['res/values/strings.xml', 'app/src/main/res/values/strings.xml'])
def test_generated_and_cached_strings_cannot_remove_app_name(tmp_path, platform, generated_path):
    config = SimpleNamespace(project_dir=tmp_path, platform=platform, appname='XtingoCredit')
    ensure_android_app_name(config)
    write_builder2_android_files(config, [{'path': generated_path,
        'content': '<resources><string name="credit_loading">Loading</string></resources>'}])
    path = tmp_path / 'app/src/main/res/values/strings.xml'
    actual = ET.fromstring(path.read_text())
    assert actual.find('string[@name="credit_loading"]').text == 'Loading'
    assert actual.find('string[@name="app_name"]').text == '"XtingoCredit"'
    first = path.read_bytes()
    assert not ensure_android_app_name(config)
    assert path.read_bytes() == first
    ensure_android_app_name(config, validate_only=True)


def test_missing_base_and_duplicate_names_are_merged_without_losing_ui_copy(tmp_path):
    config = SimpleNamespace(project_dir=tmp_path, platform='compose', appname='A&B "Credit"\'s')
    values = tmp_path / 'app/src/main/res/values'
    values.mkdir(parents=True)
    other = values / 'home_strings.xml'
    other.write_text('<resources><!-- keep --><string name="app_name">Wrong</string>'
                     '<string name="home_title">Home</string></resources>')
    ensure_android_app_name(config)
    assert 'keep' in other.read_text()
    assert ET.fromstring(other.read_text()).find('string[@name="home_title"]').text == 'Home'
    assert ET.fromstring(other.read_text()).find('string[@name="app_name"]') is None
    actual = ET.parse(values / 'strings.xml').find('string[@name="app_name"]').text
    assert actual == app_name_literal(config.appname)
    ensure_android_app_name(config, validate_only=True)


@pytest.mark.parametrize('change', ['remove_file', 'remove_entry', 'rename_entry', 'change_value'])
def test_compile_repair_rejects_loss_or_change_of_app_name(tmp_path, change):
    config = SimpleNamespace(project_dir=tmp_path, platform='compose', appname='Credit')
    ensure_android_app_name(config)
    name = 'app/src/main/res/values/strings.xml'
    before = {name: (tmp_path / name).read_bytes()}
    after = dict(before)
    if change == 'remove_file':
        after.clear()
    elif change == 'remove_entry':
        after[name] = b'<resources />'
    elif change == 'rename_entry':
        after[name] = before[name].replace(b'app_name', b'other_name')
    else:
        after[name] = before[name].replace(b'Credit', b'Wrong')
    policy = Builder2BuildRepairPolicy(config)
    assert not policy.patch_rejections(before, before)
    assert any('@string/app_name' in issue for issue in policy.patch_rejections(before, after))


def test_localized_app_name_and_other_resource_files_are_preserved(tmp_path):
    config = SimpleNamespace(project_dir=tmp_path, platform='android', appname='Credit')
    localized = tmp_path / 'app/src/main/res/values-fr/strings.xml'
    localized.parent.mkdir(parents=True)
    localized.write_text('<resources><string name="app_name">Crédit</string></resources>')
    original = localized.read_bytes()
    ensure_android_app_name(config)
    assert localized.read_bytes() == original


def test_flutter_host_is_not_modified(tmp_path):
    assert not ensure_android_app_name(SimpleNamespace(project_dir=tmp_path, platform='flutter'))
