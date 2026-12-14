import xml.etree.ElementTree as ET
from types import SimpleNamespace

import pytest

from app_framework_2.android_ui_rules import normalize_android_design_styles, validate_android_theme_sources
from app_framework_2.android_main_tabs import _fragment_source, _group
from app_framework_2.builder2_utils import Builder2BuildRepairPolicy


def test_android_styles_clear_inherited_button_tint_and_preserve_theme_color(tmp_path):
    values = tmp_path / 'app/src/main/res/values'
    values.mkdir(parents=True)
    theme = values / 'themes.xml'
    theme.write_text('''<resources><style name="Theme.Example" parent="Theme.MaterialComponents.DayNight.NoActionBar">
        <item name="colorPrimary">#FF0000</item></style></resources>''')
    layouts = values.parent / 'layout'
    layouts.mkdir()
    layout = layouts / 'page.xml'
    layout.write_text('''<ScrollView xmlns:android="http://schemas.android.com/apk/res/android">
        <FrameLayout><View android:layout_gravity="bottom"/></FrameLayout></ScrollView>''')
    normalize_android_design_styles(tmp_path)
    assert ET.parse(layout).getroot().tag == 'FrameLayout'
    assert ET.parse(theme).find('style/item[@name="colorPrimary"]').text == '#FF0000'
    assert ET.parse(theme).find('style/item[@name="viewInflaterClass"]').text.endswith('AppCompatViewInflater')
    before = {path: path.read_bytes() for path in values.glob('*.xml')}
    normalize_android_design_styles(tmp_path)
    assert before == {path: path.read_bytes() for path in values.glob('*.xml')}


def theme_file(name='Theme.Example', parent='Theme.MaterialComponents.DayNight.NoActionBar', file='themes.xml'):
    return {'path': f'app/src/main/res/values/{file}', 'content':
            f'<resources><style name="{name}" parent="{parent}"/></resources>'}


@pytest.mark.parametrize('parent', ['Theme.MaterialComponents.DayNight.NoActionBar'])
def test_generated_theme_contract_accepts_explicit_theme_parent(parent):
    main = theme_file(parent=parent)
    night = dict(main, path=main['path'].replace('/values/', '/values-night/'))
    manifest = {'path': 'app/src/main/AndroidManifest.xml', 'content': '''
<manifest xmlns:android="http://schemas.android.com/apk/res/android">
<application android:theme="@style/Theme.Example"/></manifest>'''}
    validate_android_theme_sources([main, night, manifest], require_theme=True)


@pytest.mark.parametrize('theme', [
    theme_file(name='Example'),
    theme_file(parent=''),
    theme_file(parent='@style/Theme.Base'),
    theme_file(file='styles.xml'),
    theme_file(parent='Theme.AppCompat.Light.NoActionBar'),
])
def test_theme_name_alone_is_not_enough_for_normalization(theme):
    with pytest.raises(ValueError, match='theme|Theme'):
        validate_android_theme_sources([theme])


def test_manifest_cannot_reference_an_unprocessed_theme():
    manifest = {'path': 'app/src/main/AndroidManifest.xml', 'content': '''
<manifest xmlns:android="http://schemas.android.com/apk/res/android">
<application android:theme="@style/Theme.Other"/></manifest>'''}
    with pytest.raises(ValueError, match='default declaration'):
        validate_android_theme_sources([theme_file(), manifest], require_theme=True)


def test_compile_repair_preserves_theme_contract_and_instructions():
    config = SimpleNamespace(platform='android')
    policy = Builder2BuildRepairPolicy(config)
    original = theme_file()
    before = {original['path']: original['content'].encode()}
    changed = theme_file(parent='')
    assert not policy.patch_rejections(before, before)
    assert any('Android theme contract' in issue for issue in policy.patch_rejections(
        before, {changed['path']: changed['content'].encode()}))
    assert any('Android theme contract' in issue for issue in policy.patch_rejections(before, {}))
    assert 'ANDROID VIEWS THEME CONTRACT' in policy.extra_instructions()


def test_legacy_foundation_theme_is_relocated_without_losing_design_values(tmp_path):
    values = tmp_path / 'app/src/main/res/values'
    values.mkdir(parents=True)
    source = values / 'builder2_styles.xml'
    source.write_text('''<resources>
<style name="Theme.Foundation" parent="Theme.MaterialComponents.Light.NoActionBar">
<item name="colorPrimary">#123456</item></style>
<style name="Widget.Example" parent="Widget.AppCompat.Button"/>
</resources>''')
    normalize_android_design_styles(tmp_path)
    themes = ET.parse(values / 'themes.xml')
    theme = themes.find('style[@name="Theme.Foundation"]')
    assert theme.get('parent') == 'Theme.MaterialComponents.DayNight.NoActionBar'
    assert theme.find('item[@name="colorPrimary"]').text == '#123456'
    assert ET.parse(source).find('style[@name="Widget.Example"]') is not None
    assert ET.parse(source).find('style[@name="Theme.Foundation"]') is None
    validate_android_theme_sources([{'path': str(path), 'content': path.read_text()} for path in values.glob('*.xml')], require_theme=True)


def test_main_tabs_use_documented_graph_even_when_control_ids_differ():
    actions = [
        {'screen': page, 'triggerElementIds': [f'{page}-{target}'],
         'routeType': 'replaceRoot', 'targets': [{'type': 'page', 'screen': target}]}
        for page in ('one', 'two', 'three') for target in ('one', 'two', 'three')
    ]
    assert set(_group({'actions': actions}).values()) == {'one', 'two', 'three'}
    assert _group({'actions': actions[:-1]}) == {}


def test_fragment_conversion_preserves_lifecycle_owner_and_view_receiver():
    source = '''
import androidx.activity.viewModels
class ExampleActivity : PageActivity<Model>() {
    var navigation: ((PageNavigation) -> Unit)? = null
    override fun onCreate(savedInstanceState: Bundle?) {
        super.onCreate(savedInstanceState)
        val view = TextView(this).apply { this.text = "value" }
        state.observe(this) { render(it) }
        setContentView(view)
    }
}
'''
    converted = _fragment_source(source, 'ExampleActivity', 'Model', 'example', 'navigation', 'bar', 'example.R.id.item')
    assert 'class ExampleActivityFragment : example.builder2.MainTabPage<Model>()' in converted
    assert 'TextView(requireContext()).apply { this.text = "value" }' in converted
    assert 'state.observe(this)' in converted
    assert 'override fun createPage' in converted
    assert 'super.onCreate' not in converted
