from types import SimpleNamespace

import pytest

from app_framework_2.fragment_lifecycle import attachment_file, install_attachment, validate_fragment_lifecycle
from app_framework_2.builder2_utils import Builder2BuildRepairPolicy


HOST = '''package sample.app.assembly
class Builder2MainContainerActivity : AppCompatActivity() {
    private fun showTab(tab: Tab) {
        val fragment = manager.findFragmentByTag(tag(tab)) ?: createContent(tab)
        // ATTACH
        bindContent(fragment, tab)
        manager.beginTransaction().add(frame, fragment).commitNow()
    }
    private fun bindContent(fragment: Fragment, tab: Tab) {
        val model = ViewModelProvider(fragment, factory)[PageModel::class.java]
        fragment.bind(model)
    }
    private fun currentContent(): Fragment? = manager.findFragmentByTag("current")
    private fun tabsEnabled(): Boolean {
        val fragment = currentContent()
        return ViewModelProvider(fragment)[HomeModel::class.java].enabled
    }
}'''


def source(content):
    return [{'path': 'app/src/main/java/sample/app/assembly/Builder2MainContainerActivity.kt', 'content': content}]


def test_new_fragment_binding_is_rejected_before_add_commit_now():
    with pytest.raises(ValueError, match='attached before ViewModel'):
        validate_fragment_lifecycle(source(HOST))


def test_attachment_boundary_is_installed_and_validated():
    code = HOST.replace('// ATTACH',
                        'sample.app.builder2.attachMainContentFragment(manager, frame, fragment, tag(tab))')
    files = install_attachment(SimpleNamespace(namespace='sample.app'), source(code))
    assert files[-1] == attachment_file('sample.app')
    assert '.setMaxLifecycle(fragment, Lifecycle.State.CREATED)' in files[-1]['content']
    assert '.commitNow()' in files[-1]['content']
    validate_fragment_lifecycle(files)


@pytest.mark.parametrize('call', [
    'sample.app.builder2.attachMainContentFragment(manager, frame, other, tag(tab))',
    'if (enabled) sample.app.builder2.attachMainContentFragment(manager, frame, fragment, tag(tab))',
    '// sample.app.builder2.attachMainContentFragment(manager, frame, fragment, tag(tab))',
])
def test_wrong_conditional_or_commented_attachment_is_not_accepted(call):
    with pytest.raises(ValueError, match='attached before ViewModel'):
        validate_fragment_lifecycle(source(HOST.replace('// ATTACH', call)))


def test_model_binding_before_attachment_is_rejected():
    code = HOST.replace('// ATTACH', '').replace('bindContent(fragment, tab)',
        'bindContent(fragment, tab)\n        sample.app.builder2.attachMainContentFragment(manager, frame, fragment, tag(tab))')
    with pytest.raises(ValueError, match='attached before ViewModel'):
        validate_fragment_lifecycle(source(code))


def test_compile_repair_cannot_remove_attachment_or_modify_owned_helper(tmp_path):
    config = SimpleNamespace(platform='android', namespace='sample.app', project_dir=tmp_path)
    code = HOST.replace('// ATTACH',
                        'sample.app.builder2.attachMainContentFragment(manager, frame, fragment, tag(tab))')
    owned = attachment_file(config.namespace)
    before = {source(code)[0]['path']: code.encode(), owned['path']: owned['content'].encode()}
    after = dict(before)
    after[source(code)[0]['path']] = HOST.encode()
    assert any('attached before ViewModel' in issue for issue in Builder2BuildRepairPolicy(config).patch_rejections(before, after))
    after = dict(before)
    after[owned['path']] += b'\n// changed'
    assert any('attachment helper' in issue for issue in Builder2BuildRepairPolicy(config).patch_rejections(before, after))


def test_attachment_in_another_branch_does_not_prove_binding_safety():
    code = HOST.replace('// ATTACH\n        bindContent(fragment, tab)',
        'if (enabled) {\n            sample.app.builder2.attachMainContentFragment(manager, frame, fragment, tag(tab))\n        } else {\n            bindContent(fragment, tab)\n        }')
    with pytest.raises(ValueError, match='attached before ViewModel'):
        validate_fragment_lifecycle(source(code))


def test_main_container_cannot_shadow_attachment_helper():
    code = HOST.replace('// ATTACH',
        'sample.app.builder2.attachMainContentFragment(manager, frame, fragment, tag(tab))')
    code += '\nfun attachMainContentFragment(manager: Manager, frame: Int, fragment: Fragment, tag: String) {}'
    with pytest.raises(ValueError, match='must not shadow'):
        validate_fragment_lifecycle(source(code))


def test_getter_returning_new_fragment_does_not_count_as_attached():
    code = HOST.replace('// ATTACH',
        'sample.app.builder2.attachMainContentFragment(manager, frame, fragment, tag(tab))').replace(
        'manager.findFragmentByTag("current")', 'createContent(defaultTab)')
    with pytest.raises(ValueError, match='attached before ViewModel'):
        validate_fragment_lifecycle(source(code))
