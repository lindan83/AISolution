import pytest

from app_framework_2.android_business_ownership import (
    business_ownership_prompt, expose_page_business_callbacks, reject_remaining_assembly_owners,
    reuse_page_business_callbacks,
)
from app_framework_2.builder2_utils import PhaseValidationError
from app_framework_2.native_business_ports import native_business_evidence, native_business_file


ACTION = 'I-h004-otp-verification-all-states-channel-switch'


def page(factory='function'):
    declaration = ('private fun defaultCallbacks(): OtpCallbacks = object : OtpCallbacks {' if factory == 'function'
                   else 'private val localCallbacks = object : OtpCallbacks {')
    return {'path': 'app/src/main/java/sample/OtpActivity.kt', 'content': '''
package sample
class OtpActivity : AppCompatActivity() {
''' + declaration + '''
 override fun onSendOtp(id: String, input: OtpInput, receiver: Receiver) {
  Builder2Business.invoke(this@OtpActivity, "''' + ACTION + '''", values, result)
 }
 override fun onBack(mobile: String) { finish() }
}
}'''}


def assembly(extra=''):
    return {'path': 'app/src/main/java/sample/Installer.kt', 'content': '''
class Installer {
 private fun install(activity: OtpActivity) {
  val callbacks = object : OtpCallbacks {
   override fun onSendOtp(id: String, input: OtpInput, receiver: Receiver) {
    if (id == "''' + ACTION + '''") send(activity, values, result)
   }
   override fun onBack(mobile: String) { navigator.returnToPhone(mobile) }
  }
  activity.bind(input, model, callbacks)
 }
 private fun send(activity: Activity, values: Map<String, Any?>, result: Result) {
  Builder2Business.invoke(activity, "''' + ACTION + '''", values, result)
 }
''' + extra + '\n}'}


@pytest.mark.parametrize('factory', ['function', 'property'])
def test_assembly_reuses_page_owned_operation_and_preserves_navigation(factory):
    pages = expose_page_business_callbacks([page(factory)])
    assert 'fun builder2BusinessCallbacks(): OtpCallbacks' in pages[0]['content']
    assert expose_page_business_callbacks(pages) == pages
    fixed = reuse_page_business_callbacks(pages, [assembly()])
    assert 'activity.builder2BusinessCallbacks().onSendOtp(id, input, receiver)' in fixed[0]['content']
    assert 'navigator.returnToPhone(mobile)' in fixed[0]['content']
    assert 'activity.bind(input, model, callbacks)' in fixed[0]['content']
    assert 'Builder2Business.invoke' not in fixed[0]['content']
    assert reuse_page_business_callbacks(pages, fixed) == fixed
    expected = native_business_file('sample', 'kotlin')
    navigation = {'actions': [{'id': ACTION, 'execution': 'host_callback'}]}
    assert native_business_evidence([expected, *pages, *fixed], expected, navigation) == {ACTION: pages[0]['path']}
    reject_remaining_assembly_owners(pages, fixed)
    assert ACTION in business_ownership_prompt(pages)


def test_live_sdk_helper_is_retained_and_duplicate_is_located_in_assembly():
    pages = expose_page_business_callbacks([page()])
    source = assembly('fun other() { send(activity, values, result) }')
    fixed = reuse_page_business_callbacks(pages, [source])
    assert 'private fun send' in fixed[0]['content']
    with pytest.raises(PhaseValidationError) as raised:
        reject_remaining_assembly_owners(pages, fixed)
    assert raised.value.repair_paths == [source['path']]
    assert pages[0]['path'] in str(raised.value) and source['path'] in str(raised.value)


def test_custom_callback_with_additional_operation_is_not_silently_replaced():
    pages = expose_page_business_callbacks([page()])
    source = assembly().copy()
    source['content'] = source['content'].replace('id: String, input: OtpInput', 'id: String, input: OtherInput')
    fixed = reuse_page_business_callbacks(pages, [source])
    assert 'Builder2Business.invoke' in fixed[0]['content']
    with pytest.raises(PhaseValidationError):
        reject_remaining_assembly_owners(pages, fixed)


def test_additional_sdk_side_effect_is_not_removed():
    pages = expose_page_business_callbacks([page()])
    source = assembly('''private fun track() { Builder2Business.invoke(activity, "another-operation", values, result) }''')
    source['content'] = source['content'].replace('send(activity, values, result)', 'send(activity, values, result); track()', 1)
    fixed = reuse_page_business_callbacks(pages, [source])
    assert fixed == [source]


def test_non_android_sources_are_unchanged():
    source = {'path': 'lib/installer.dart', 'content': 'class Installer {}'}
    assert expose_page_business_callbacks([source]) == [source]
    assert reuse_page_business_callbacks([page()], [source]) == [source]


def test_dynamic_assembly_helper_has_an_assembly_only_repair_scope():
    source = {'path': 'Installer.kt', 'content': 'fun send(id: String) { Builder2Business.invoke(context, id, values, result) }'}
    with pytest.raises(PhaseValidationError) as raised:
        reject_remaining_assembly_owners([], [source])
    assert raised.value.repair_paths == ['Installer.kt']


def test_conflicting_page_owners_are_repaired_in_the_page_phase():
    first = page()
    second = dict(first, path='app/src/main/java/sample/OtherActivity.kt')
    with pytest.raises(PhaseValidationError) as raised:
        reject_remaining_assembly_owners([first, second], [])
    assert set(raised.value.repair_paths) == {first['path'], second['path']}
