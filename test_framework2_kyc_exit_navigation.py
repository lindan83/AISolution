import pytest

from app_framework_2.kyc_exit_navigation import validate_kyc_exit_navigation, reconcile_assembly_kyc_exit


NAV = {'actions': [{'id': 'close-kyc', 'triggerElementIds': ['retentionClose'],
                    'kycExit': {'mode': 'previous'}}]}
PAGE = '''class KycPage : Activity() {
 // @builder2-local-navigation close-kyc kyc_exit exitKycLocally
 private fun exitKycLocally() {
   model.setRetentionOpen(false)
   KycStack.exit(this, input.flowInstanceId)
 }
 private fun render() {
   dialog = ExitDialog(this, { model.setRetentionOpen(false) }, ::exitKycLocally)
 }
}'''
DIALOG = '''class ExitDialog(context: Context, onContinue: () -> Unit, onExit: () -> Unit) : Dialog(context) {
 init {
   binding.retentionContinue.setOnClickListener { onContinue() }
   binding.retentionClose.setOnClickListener { onExit() }
 }
}'''
STACK = '''object KycStack {
 fun exit(activity: Activity, flowInstanceId: String?) {
   activity.finish()
 }
}'''


def sources(page=PAGE, dialog=DIALOG, stack=STACK):
    return [{'path': 'KycPage.kt', 'content': page}, {'path': 'ExitDialog.kt', 'content': dialog},
            {'path': 'KycStack.kt', 'content': stack}]


def test_close_has_local_receiver_and_actual_dialog_binding():
    validate_kyc_exit_navigation(sources(), NAV, 'android')


@pytest.mark.parametrize('page,message', [
    (PAGE.replace('// @builder2-local-navigation close-kyc kyc_exit exitKycLocally', ''), 'tagged local'),
    (PAGE.replace('KycStack.exit(this, input.flowInstanceId)', 'callbacks?.onExitKyc(input.flowInstanceId)'), 'concrete local'),
    (PAGE.replace('::exitKycLocally', '::unbound'), 'actual close control'),
])
def test_missing_or_nullable_only_exit_cannot_be_delivered(page, message):
    with pytest.raises(ValueError, match=message):
        validate_kyc_exit_navigation(sources(page=page), NAV, 'android')


def test_continue_callback_cannot_be_used_as_close_binding():
    with pytest.raises(ValueError, match='actual close control'):
        validate_kyc_exit_navigation(sources(page=PAGE.replace(
            'this, { model.setRetentionOpen(false) }, ::exitKycLocally',
            'this, ::exitKycLocally, { model.setRetentionOpen(false) }')), NAV, 'android')


def test_empty_local_receiver_is_not_navigation_evidence():
    with pytest.raises(ValueError, match='concrete local'):
        validate_kyc_exit_navigation(sources(stack=STACK.replace('activity.finish()', '')), NAV, 'android')


def test_direct_close_listener_can_pop_actual_activity():
    page = PAGE.replace('KycStack.exit(this, input.flowInstanceId)', 'finish()').replace(
        'dialog = ExitDialog(this, { model.setRetentionOpen(false) }, ::exitKycLocally)',
        'binding.retentionClose.setOnClickListener { exitKycLocally() }')
    validate_kyc_exit_navigation(sources(page=page), NAV, 'android')


def test_no_kyc_exit_action_needs_no_exit_marker():
    validate_kyc_exit_navigation([], {'actions': []}, 'android')


def test_unbound_host_marker_does_not_hide_the_real_page_owner():
    host = {'path': 'Assembly.kt', 'content': '''object HostExit {
    // @builder2-local-navigation close-kyc kyc_exit helper
    fun helper(activity: Activity) { activity.finish() }
}'''}
    validate_kyc_exit_navigation(sources() + [host], NAV, 'android')


def test_assembly_listener_replacement_has_the_correct_repair_scope():
    host = {'path': 'Assembly.kt', 'content': '''class Installer {
 fun installClose(activity: Activity, model: Model) {
   val dialog = privateOverlay(activity)
   dialog.findViewById<View>(R.id.retentionClose)?.setOnClickListener { activity.finish() }
 }
 fun onCreated(activity: Activity, model: Model) {
   installClose(activity, model)
 }
}'''}
    before = sources()
    with pytest.raises(ValueError, match='already owned') as error:
        validate_kyc_exit_navigation(before + [host], NAV, 'android')
    assert error.value.repair_paths == ['Assembly.kt']
    fixed = reconcile_assembly_kyc_exit(before, [host], NAV, 'android')
    assert len(fixed) == 1 and fixed[0]['path'] == host['path']
    assert 'fun installClose(' not in fixed[0]['content']
    assert 'installClose(activity, model)' not in fixed[0]['content']
    assert sources() == before
    validate_kyc_exit_navigation(before + fixed, NAV, 'android')


def test_two_real_close_owners_remain_an_error():
    duplicate = {'path': 'AnotherPage.kt', 'content': PAGE.replace('class KycPage', 'class AnotherPage')}
    with pytest.raises(ValueError, match='2 bound owners'):
        validate_kyc_exit_navigation(sources() + [duplicate], NAV, 'android')


def test_page_batch_checks_binding_before_assembly_supplies_receiver():
    page_files = sources()[:2]
    validate_kyc_exit_navigation(page_files, NAV, 'android', require_effect=False)
    with pytest.raises(ValueError, match='concrete local'):
        validate_kyc_exit_navigation(page_files, NAV, 'android')
    with pytest.raises(ValueError, match='nullable callback'):
        validate_kyc_exit_navigation(sources(page=PAGE.replace(
            'KycStack.exit(this, input.flowInstanceId)', 'callbacks?.onExitKyc(input.flowInstanceId)')),
            NAV, 'android', require_effect=False)


def test_missing_page_marker_repairs_the_page_and_its_owned_dialog():
    page = PAGE.replace('// @builder2-local-navigation close-kyc kyc_exit exitKycLocally', '')
    with pytest.raises(ValueError) as error:
        validate_kyc_exit_navigation(sources(page=page), NAV, 'android', require_effect=False)
    assert 'KycPage.kt' in error.value.repair_paths
    assert 'ExitDialog.kt' in error.value.repair_paths


def test_assembly_can_supply_the_pages_typed_local_navigation_receiver():
    page_files = sources()[:2]
    receiver = sources()[2]
    fixed = reconcile_assembly_kyc_exit(page_files, [receiver], NAV, 'android')
    assert fixed == [receiver]
    validate_kyc_exit_navigation(page_files + fixed, NAV, 'android')
    empty = dict(receiver, content=receiver['content'].replace('activity.finish()', ''))
    with pytest.raises(ValueError) as error:
        reconcile_assembly_kyc_exit(page_files, [empty], NAV, 'android')
    assert error.value.repair_paths == ['KycStack.kt']
