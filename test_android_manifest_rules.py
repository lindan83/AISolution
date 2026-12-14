from pathlib import Path
from types import SimpleNamespace
import xml.etree.ElementTree as ET
from zipfile import ZipFile

import pytest

from app_framework_2 import android_manifest_rules as framework
from app_modules_integration_2 import android_manifest_rules as integration
from app_framework_2.native_navigation import install_android_prototype_index


def test_manifest_rules_are_identical_in_independent_packages():
    assert Path(framework.__file__).read_bytes() == Path(integration.__file__).read_bytes()


@pytest.mark.parametrize('platform', ['android', 'compose', 'flutter'])
@pytest.mark.parametrize('permission_source', ['host', 'aar'])
def test_optional_features_follow_permissions_in_all_platforms(tmp_path, platform, permission_source):
    app = tmp_path / ('android/app' if platform == 'flutter' else 'app')
    main = app / 'src/main/AndroidManifest.xml'
    main.parent.mkdir(parents=True)
    permissions = '''
        <uses-permission android:name="android.permission.READ_SMS"/>
        <uses-permission android:name="android.permission.ACCESS_WIFI_STATE"/>
    '''
    prefix = '<manifest xmlns:android="http://schemas.android.com/apk/res/android">'
    main.write_text(prefix + (permissions if permission_source == 'host' else '') + '''
        <uses-feature android:name="android.hardware.wifi" android:required="true"/>
        <application/>
    </manifest>''')
    debug = app / 'src/debug/AndroidManifest.xml'
    debug.parent.mkdir(parents=True)
    debug.write_text(prefix + '<uses-feature android:name="android.hardware.wifi" android:required="true"/>'
                     '</manifest>')
    if permission_source == 'aar':
        archive = app / 'libs/renamed-library.aar'
        archive.parent.mkdir()
        with ZipFile(archive, 'w') as aar:
            aar.writestr('AndroidManifest.xml', prefix + permissions + '''
                <uses-feature android:name="android.hardware.telephony" android:required="true"/>
            </manifest>''')
    assert framework.ensure_optional_hardware_features(tmp_path, platform)
    features = {node.get(f'{{{framework.ANDROID}}}name'): node
                for node in ET.parse(main).findall('uses-feature')}
    assert set(features) == {'android.hardware.telephony', 'android.hardware.wifi'}
    assert all(node.get(f'{{{framework.ANDROID}}}required') == 'false' for node in features.values())
    assert all('android:required' in node.get(f'{{{framework.TOOLS}}}replace', '') for node in features.values())
    assert ET.parse(debug).find('uses-feature').get(f'{{{framework.ANDROID}}}required') == 'false'
    assert not integration.ensure_optional_hardware_features(tmp_path, platform)


@pytest.mark.parametrize('language', ['kotlin', 'java'])
def test_debug_index_replaces_missing_activity_and_is_idempotent(tmp_path, language):
    namespace = 'example.renamed'
    extension = 'kt' if language == 'kotlin' else 'java'
    body = ('class EntryActivity : android.app.Activity() {}' if language == 'kotlin'
            else 'public class EntryActivity extends android.app.Activity {}')
    source = {'path': f'app/src/main/java/example/renamed/EntryActivity.{extension}',
              'content': f'package {namespace}' + (';\n' if language == 'java' else '\n') + body}
    target = tmp_path / source['path']
    target.parent.mkdir(parents=True)
    target.write_text(source['content'])
    debug = tmp_path / 'app/src/debug/AndroidManifest.xml'
    debug.parent.mkdir(parents=True)
    debug.write_text('<manifest xmlns:android="http://schemas.android.com/apk/res/android">'
                     '<application><activity android:name="example.renamed.MissingActivity"/>'
                     '</application></manifest>')
    config = SimpleNamespace(project_dir=tmp_path, namespace=namespace, language=language,
                             platform='android', platform_description=f'Use {language}.')
    install_android_prototype_index(config, {'pages': ['entry']}, [source])
    activities = ET.parse(debug).findall('application/activity')
    assert len(activities) == 1
    assert activities[0].get(f'{{{framework.ANDROID}}}name') == namespace + '.' + framework.DEBUG_INDEX
    assert not integration.ensure_debug_index_manifest(tmp_path, namespace)
    framework.validate_project_activity_declarations(tmp_path, 'android', namespace)
    tree = ET.parse(debug)
    tree.find('application/activity').set(f'{{{framework.ANDROID}}}name', namespace + '.MissingActivity')
    tree.write(debug)
    with pytest.raises(ValueError, match='missing project Activities'):
        framework.validate_project_activity_declarations(tmp_path, 'android', namespace)
