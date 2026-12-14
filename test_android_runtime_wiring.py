from pathlib import Path

import pytest

from app_framework_2.android_runtime_wiring import resolve_application_name, validate_android_runtime_application
from app_framework_2.android_wheel import wheel_file, validate_wheel_sources, same_wheel_source
from app_framework_2.native_business_ports import native_business_evidence, native_business_file
from app_framework_2.interaction_inputs import load_interaction_design, navigation_from_document


def manifest(application):
    return {'path': 'app/src/main/AndroidManifest.xml', 'content': f'''
<manifest xmlns:android="http://schemas.android.com/apk/res/android">
<application android:name="{application}"/></manifest>'''}


def test_unused_navigation_application_is_rejected_and_selected_over_empty_template(tmp_path):
    files = [manifest('sample.TemplateApp'),
             {'path': 'app/src/main/java/sample/TemplateApp.kt', 'content': '''
package sample
class TemplateApp : Application() { override fun onCreate() { super.onCreate() } }
'''},
             {'path': 'app/src/main/java/sample/AssemblyApp.kt', 'content': '''
package sample
class AssemblyApp : Application(), Application.ActivityLifecycleCallbacks {
 override fun onCreate() { super.onCreate(); registerActivityLifecycleCallbacks(this) }
}
'''}]
    with pytest.raises(ValueError, match='not activated'):
        validate_android_runtime_application(files)
    for item in files:
        path = tmp_path / item['path']
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(item['content'])
    assert resolve_application_name(tmp_path, 'sample.TemplateApp', 'sample') == 'sample.AssemblyApp'
    validate_android_runtime_application([manifest('sample.AssemblyApp'), *files[1:]])


def test_application_with_existing_initialization_is_not_discarded(tmp_path):
    files = [manifest('sample.TemplateApp'),
             {'path': 'app/src/main/java/sample/Apps.java', 'content': '''
package sample;
class TemplateApp extends Application { public void onCreate() { super.onCreate(); installServices(); } }
class AssemblyApp extends Application { public void onCreate() { registerActivityLifecycleCallbacks(listener); } }
'''}]
    for item in files:
        path = tmp_path / item['path']
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(item['content'])
    assert resolve_application_name(tmp_path, 'sample.TemplateApp', 'sample') == 'sample.TemplateApp'
    with pytest.raises(ValueError, match='not activated'):
        validate_android_runtime_application(files)


def test_imported_application_superclass_is_active_wiring():
    validate_android_runtime_application([manifest('sample.App'),
        {'path': 'app/src/main/java/sample/App.kt', 'content': '''
package sample
import sample.foundation.AssemblyApp
class App : AssemblyApp()
'''},
        {'path': 'app/src/main/java/sample/foundation/AssemblyApp.kt', 'content': '''
package sample.foundation
open class AssemblyApp : Application() {
 override fun onCreate() { registerActivityLifecycleCallbacks(listener) }
}
'''}])


def test_registration_in_an_unused_method_is_not_installed_wiring():
    with pytest.raises(ValueError, match='not activated'):
        validate_android_runtime_application([manifest('sample.App'),
            {'path': 'app/src/main/java/sample/App.kt', 'content': '''
package sample
class App : Application() {
 override fun onCreate() { super.onCreate() }
 fun unused() { registerActivityLifecycleCallbacks(listener) }
}
'''}])


def test_confirmed_permission_actions_cannot_be_gated_by_missing_sdk():
    root = Path(__file__).parent / 'design/xtingocredit-nigeria'
    navigation = navigation_from_document(load_interaction_design(root, appid='xtingocredit-nigeria'))
    ids = ['I-h002-permission-all-states-back', 'I-h002-permission-all-states-agree',
           'I-h002-permission-all-states-disagree', 'I-o005-permission-exit-retention-open-continue',
           'I-o005-permission-exit-retention-open-exit-app']
    actions = {action['id']: action for action in navigation['actions']}
    assert all(actions[id]['execution'] == 'local' for id in ids)
    assert actions[ids[1]]['platformPermission'] == 'android.permission.READ_SMS'
    for id in ids:
        with pytest.raises(ValueError, match='must not wait'):
            native_business_evidence([{'path': 'Permission.kt', 'content':
                f'fun tap() {{ Builder2Business.invoke(this, "{id}", emptyMap(), receiver) }}'}],
                native_business_file('sample', 'kotlin'), navigation)


def test_unconfigured_or_modified_wheel_selector_is_rejected():
    helper = wheel_file('sample.app')
    with pytest.raises(ValueError, match='automatic snapping'):
        validate_wheel_sources([helper], 'sample.app', required=True)
    picker = {'path': 'Picker.kt', 'content': '''
fun wheel() {
 val scroll = Builder2WheelScrollView(activity)
 scroll.configureWheel(rowHeight, options.size) { index -> model.select(options[index]) }
}
'''}
    validate_wheel_sources([helper, picker], 'sample.app', required=True)
    with pytest.raises(ValueError, match='must not be changed'):
        validate_wheel_sources([dict(helper, content=helper['content'] + '\n// changed')], 'sample.app')


@pytest.mark.parametrize('declaration', [
    '<sample.app.builder2.Builder2WheelScrollView/>',
    '<view class="sample.app.builder2.Builder2WheelScrollView"/>',
])
@pytest.mark.parametrize('source', [
    'fun configure(wheel: Builder2WheelScrollView) { wheel.configureWheel(72, 2) { select(it) } }',
    'void configure(Builder2WheelScrollView wheel) { wheel.configureWheel(72, 2, index -> select(index)); }',
])
def test_xml_inflated_wheel_with_binding_configuration_is_valid(declaration, source):
    files = [wheel_file('sample.app'),
             {'path': 'app/src/main/res/layout/picker.xml', 'content': declaration},
             {'path': 'Picker.kt', 'content': source}]
    validate_wheel_sources(files, 'sample.app', required=True)


def test_missing_wheel_configuration_is_located_in_picker_not_other_batches():
    files = [wheel_file('sample.app'),
             {'path': 'app/src/main/res/layout/picker.xml', 'content': '<sample.app.builder2.Builder2WheelScrollView/>'},
             {'path': 'Picker.kt', 'content': 'import sample.app.builder2.Builder2WheelScrollView\nfun configure(wheel: Builder2WheelScrollView) {}'},
             {'path': 'AuthContracts.kt', 'content': 'class AuthContracts {}'},
             {'path': 'Splash.kt', 'content': 'class Splash {}'}]
    with pytest.raises(ValueError) as raised:
        validate_wheel_sources(files, 'sample.app', required=True)
    assert raised.value.repair_paths == ['Picker.kt']


def test_class_name_in_layout_text_is_not_a_wheel_instance():
    files = [wheel_file('sample.app'),
             {'path': 'app/src/main/res/layout/picker.xml', 'content': '<TextView text="sample.app.builder2.Builder2WheelScrollView"/>'},
             {'path': 'Picker.kt', 'content': 'fun fake() { other.configureWheel(72, 2) { select(it) } }'}]
    with pytest.raises(ValueError, match='automatic snapping'):
        validate_wheel_sources(files, 'sample.app', required=True)


@pytest.mark.parametrize('formatting', [
    lambda source: source.rstrip(),
    lambda source: source.replace('\n', '\r\n'),
    lambda source: '\n  ' + source + '\n\n',
])
def test_wheel_integrity_accepts_writer_line_endings_and_file_boundaries(formatting):
    helper = wheel_file('sample.app')
    formatted = dict(helper, content=formatting(helper['content']))
    assert same_wheel_source(formatted['content'].encode(), helper['content'])
    validate_wheel_sources([formatted], 'sample.app')


def test_wheel_integrity_still_rejects_changed_selection_logic():
    helper = wheel_file('sample.app')
    changed = dict(helper, content=helper['content'].replace('Math.round', 'Math.floor'))
    assert not same_wheel_source(changed['content'], helper['content'])
    with pytest.raises(ValueError, match='must not be changed'):
        validate_wheel_sources([changed], 'sample.app')


def test_unrelated_repair_does_not_fail_on_missing_wheel_eof_newline():
    from types import SimpleNamespace
    from app_framework_2.builder2_utils import Builder2BuildRepairPolicy
    helper = wheel_file('sample.app')
    before = {helper['path']: helper['content'].rstrip().encode(),
              'Otp.kt': b'fun title() { context.getString(id) }'}
    after = dict(before, **{'Otp.kt': b'fun title() { getString(id) }'})
    policy = Builder2BuildRepairPolicy(SimpleNamespace(platform='android', namespace='sample.app'))
    assert not policy.patch_rejections(before, after)
    after[helper['path']] = helper['content'].replace('\n', '\r\n').encode()
    assert not policy.patch_rejections(before, after)
    after[helper['path']] = helper['content'].replace('Math.round', 'Math.floor').encode()
    assert any('wheel' in reason for reason in policy.patch_rejections(before, after))
