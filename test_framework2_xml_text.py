import xml.etree.ElementTree as ET
from types import SimpleNamespace

import pytest

from app_framework_2.app_builder2 import externalize_user_facing_strings, validate_no_hardcoded_ui_strings
from app_framework_2.android_text_resources import externalize_project_xml, xml_text_attributes


XML = '''<LinearLayout xmlns:android="http://schemas.android.com/apk/res/android"
 xmlns:app="http://schemas.android.com/apk/res-auto" xmlns:tools="http://schemas.android.com/tools">
 <!-- android:text="Comment" -->
 <TextView android:text="Loan amount up to" android:hint='ok' android:tag="route_key" />
 <TextView android:text="12" android:contentDescription="返回" />
 <TextView android:text="@string/existing" tools:text="Preview" app:tooltipText="A &amp; B" />
 <TextView android:text="?attr/title" android:hint="@{model.hint}" />
 <TextView android:text="$" android:hint="OTP" />
 </LinearLayout>'''


@pytest.mark.parametrize('platform', ['android', 'compose'])
@pytest.mark.parametrize('path', ['res/layout/page.xml', 'app/src/main/res/layout/page.xml',
                                  'src/main/res/layout/page.xml', 'app/src/main/res/layout-land/page.xml'])
def test_all_android_paths_and_text_attributes_are_externalized(platform, path):
    files, report = externalize_user_facing_strings(SimpleNamespace(platform=platform),
                                                   [{'path': path, 'content': XML}])
    assert list(xml_text_attributes(files[0]['content'])) == []
    assert 'tools:text="Preview"' in files[0]['content']
    assert 'android:tag="route_key"' in files[0]['content']
    assert 'android:text="@string/existing"' in files[0]['content']
    values = [node.text for node in ET.fromstring(files[1]['content'])]
    assert set(values) == {'Loan amount up to', 'ok', '12', '返回', 'A & B', '$', 'OTP'}
    assert report['resourceCount'] == 7


def test_existing_generated_strings_are_preserved_and_reused():
    files, _ = externalize_user_facing_strings(SimpleNamespace(platform='android'), [
        {'path': 'app/src/main/res/values/strings_gen.xml',
         'content': '<resources><string name="saved">Loan amount up to</string></resources>'},
        {'path': 'app/src/main/res/layout/page.xml', 'content': XML}])
    assert len(files) == 2
    assert '@string/saved' in files[1]['content']
    assert len(ET.fromstring(files[0]['content'])) == 7


def test_post_repair_xml_pass_is_idempotent_and_resource_check_blocks_residuals(tmp_path):
    config = SimpleNamespace(platform='android', project_dir=tmp_path / 'project', app_output_dir=tmp_path)
    layout = config.project_dir / 'app/src/main/res/layout/page.xml'
    layout.parent.mkdir(parents=True)
    layout.write_text(XML)
    with pytest.raises(ValueError, match='unextracted attributes'):
        validate_no_hardcoded_ui_strings(config)
    report = externalize_project_xml(config)
    assert report['resourceCount'] == 7
    first = layout.read_bytes()
    assert externalize_project_xml(config) == {'changedFiles': [], 'resourceCount': 0}
    assert layout.read_bytes() == first
    assert validate_no_hardcoded_ui_strings(config)['hardcodedXmlCount'] == 0
    layout.write_text(layout.read_text().replace('tools:text="Preview"',
                                               'tools:text="Preview" android:tooltipText="New text"'))
    assert externalize_project_xml(config)['resourceCount'] == 1
    resources = ET.parse(config.project_dir / 'app/src/main/res/values/strings_gen.xml').getroot()
    assert len(resources) == 8


def test_menu_and_qualified_layouts_keep_resources_and_data_binding():
    source = '''<menu xmlns:a="http://schemas.android.com/apk/res/android">
    <item a:title='Save &amp; Continue' a:contentDescription="@string/description" /></menu>'''
    assert [row[2] for row in xml_text_attributes(source)] == ['Save & Continue']
