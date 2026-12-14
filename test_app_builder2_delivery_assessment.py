import json
import logging
from base64 import b64encode
from io import BytesIO
from types import SimpleNamespace

import pytest

from app_framework_2 import app_builder2 as builder
from app_framework_2 import assess_interaction_delivery as assessor
from app_framework_2 import common_utils as framework_config
from app_framework_2.interaction_inputs import document_local_config
from app_modules_integration_2 import common_utils as integration_config


def test_dependent_picker_reset_relationships_use_all_descendants():
    from app_framework_2.interaction_inputs import dependent_option_resets

    selectors = {
        'a': 'areas[].{id,name}',
        'b': 'areas[selected area].towns[].{id,name}',
        'c': 'areas[selected area].towns[selected town].districts[].{id,name}',
        'd': 'areas[selected area].codes[].{id,name}',
        'e': 'unrelated[].{id,name}',
    }
    fields = [{'screenId': 'renamed-form', 'field': field, 'dataSource': 'data.json', 'optionsSource': selector}
              for field, selector in selectors.items()]
    fields.append(dict(fields[1], screenId='other-form'))
    assert dependent_option_resets(fields, []) == {
        'renamed-form': {'a': ['b', 'c', 'd'], 'b': ['c']},
    }


@pytest.mark.parametrize(('declared_route', 'response', 'mode'), [
    ('pop', '', 'previous'),
    (None, '关闭并请求返回实际上一页', 'previous'),
    (None, '关闭确认弹窗', 'home'),
])
def test_kyc_exit_navigation_uses_document_and_component_ownership(declared_route, response, mode):
    from app_framework_2.interaction_inputs import navigation_from_document
    from app_framework_2.prototype_wiring import collect_prototype_wiring

    items = [{'id': name, 'type': 'page'} for name in ('a', 'b', 'c')]
    items.append({'id': 'd', 'type': 'component', 'owners': [{'pageId': 'b'}]})
    actions = [
        {'id': '1', 'source': ['a'], 'target': ['b'], 'execution': 'local'},
        {'id': '2', 'source': ['b'], 'target': ['d'], 'execution': 'local'},
        {'id': '3', 'source': ['d'], 'target': ['b'], 'routeType': 'restoreCaller'},
        {'id': '4', 'source': ['d'], 'target': [], 'execution': 'host_callback',
         'definitionStatus': 'needs_business_definition', 'response': response, 'triggerElementIds': ['e']},
    ]
    if declared_route:
        actions[-1]['routeType'] = declared_route
    document = {'flows': [{'name': 'Identity flow', 'actionIds': ['1', '2', '3', '4'], 'nextScreenId': 'c'}],
                'interactions': actions, 'pages': []}
    navigation = navigation_from_document({'document': document, 'manifest': {'items': items},
                                           'views': {item['id']: {'screenId': item['id'], 'stateId': 'default'}
                                                     for item in items},
                                           'kycFormData': {'choiceFields': [{'screenId': 'a'}]}})
    normalized = {action['id']: action for action in navigation['actions']}
    assert normalized['4']['kycExit'] == {'mode': mode, 'flowPages': ['a', 'b'],
                                           'entryPages': ['a'], 'homeScreen': 'c'}
    assert normalized['4']['execution'] == 'local'
    assert 'requiresBusinessWiring' not in normalized['4']
    assert '4' not in {item['interactionId'] for item in collect_prototype_wiring([], navigation)['unresolved']}
    assert normalized['3']['routeType'] == 'restoreCaller'
    assert 'kycExit' not in normalized['3']
    assert normalized['2']['execution'] == 'local'
    assert normalized['2']['localKycRetention'] is True


def test_country_kyc_choices_follow_field_meaning_and_keep_declared_region_and_years(tmp_path):
    from app_framework_2.interaction_inputs import read_dependent_option_catalogs
    from app_framework_2.kyc_options import read_kyc_form_data, render_compose_kyc_options

    source = 'renamed-data.json'
    (tmp_path / source).write_text(json.dumps({
        'choices': {'renamedControl': [{'label': 'Male', 'value': 'bad-preview-value'}]},
        'birthYearMin': 1956, 'birthYearMax': 2008,
        'regions': [{'id': 'r1', 'name': 'Region', 'cities': [{'id': 'c1', 'name': 'City'}]}],
    }), encoding='utf-8')

    def field(name, label, **metadata):
        return dict(screenId='renamed-form', field=name, elementId=f'control-{name}',
                    label=label, dataSource=source, **metadata)

    document = {'fields': [
        field('a', 'Sexo', optionsSource='choices.renamedControl'),
        field('b', 'First emergency contact relationship'),
        field('c', 'Contact 2 – Relationship to you'),
        field('d', 'Do you currently have outstanding loans with other lenders?'),
        field('e', 'Birthday', valueType='date'),
        field('f', 'State', optionsSource='regions[].{id,name}'),
        field('g', 'Town', optionsSource='regions[selected state].cities[].{id,name}'),
        field('h', 'Unclear', optionsSource='choices.opaque'),
    ]}
    data = read_kyc_form_data(document, tmp_path, 'anything-with-dashes-NIGERIA')
    fields = {row['field']: row for row in data['choiceFields']}
    assert data['country'] == 'nigeria'
    assert fields['a']['options'] == [{'label': 'Male', 'value': 'M'}, {'label': 'Female', 'value': 'F'}]
    assert fields['b']['catalogKey'] == fields['c']['catalogKey'] == 'relationship'
    assert fields['b']['options'] == fields['c']['options']
    assert fields['d']['options'] == [{'label': 'Yes', 'value': 'Y'}, {'label': 'No', 'value': 'N'}]
    assert fields['h']['status'] == 'unknown_field_meaning'
    assert data['birthYearFields'][0]['birthYearMin'] == 1956
    assert data['birthYearFields'][0]['birthYearMax'] == 2008
    catalog, = read_dependent_option_catalogs(document, tmp_path)
    assert catalog['parentField'] == 'f'
    assert catalog['options'][0]['children'] == [{'id': 'c1', 'name': 'City'}]
    generated = render_compose_kyc_options('example.renamed', data)['content']
    assert 'Choice("Male", "M")' in generated and 'bad-preview-value' not in generated
    assert 'Pair("renamed-form", "b") to group1' in generated
    assert 'Pair("renamed-form", "c") to group1' in generated


def test_inline_bitmap_maps_to_native_resource_and_is_removed_from_generation_prompt(tmp_path):
    from app_framework_2.native_assets import _pillow, write_native_bitmap

    Image, _ = _pillow()
    original = Image.new("RGBA", (7, 9), (17, 89, 101, 128))
    png = BytesIO()
    original.save(png, format="PNG")
    data = "data:image/png;base64," + b64encode(png.getvalue()).decode()
    html = tmp_path / "renamed.html"
    markup = f'<img src="{data}" data-element-id="picture"><img src="{data}">'
    html.write_text(markup)

    resource, = builder.read_html_resources(html, tmp_path)
    assert resource["nativeBitmap"] and resource["name"].startswith("embedded/")
    prompt = json.dumps(builder.deduplicate_prompt_resources([{
        "html": markup, "localResources": [resource],
    }]))
    assert data not in prompt and "inlineData" not in prompt
    assert resource["name"] in prompt and resource["androidResource"] in prompt
    output = tmp_path / resource["androidResourcePath"]
    report = write_native_bitmap(resource, output)
    with Image.open(output) as decoded:
        assert decoded.size == original.size and decoded.convert("RGBA").tobytes() == original.tobytes()
    assert report["sourceBytes"] == len(png.getvalue())
    assert html.read_text() == markup


def test_document_phone_country_code_is_used_only_when_local_config_is_absent():
    assert document_local_config({"application": {"phoneCountryCode": "+234"}},
                                 appid="demo-kenya") == {"countryDialCode": "234"}
    assert document_local_config({"application": {"phoneCountryCode": "unknown"}}) == {}
    assert document_local_config({"application": {
        "phoneCountryCode": "+234"
    }, "localConfig": {"countryDialCode": "254"}}, appid="demo-mexico") == {"countryDialCode": "254"}


@pytest.mark.parametrize("utils", [framework_config, integration_config])
def test_country_config_fallback_uses_longest_suffix_and_reports_missing_code(utils, tmp_path, monkeypatch):
    country_config = tmp_path / "resources/country_config.json"
    country_config.parent.mkdir()
    country_config.write_text(json.dumps({
        "congo-kinshasa": {"calling_code": "243"},
        "kinshasa": {"calling_code": "244"},
        "kenya": {"language": "en"},
    }))
    monkeypatch.setattr(utils, "__file__", str(tmp_path / "common_utils.py"))
    assert utils.read_app_local_config(appid="brand-with-hyphens-congo-kinshasa") == {"countryDialCode": "243"}
    with pytest.raises(ValueError, match="calling_code.*kenya.*brand-kenya"):
        utils.read_app_local_config(appid="brand-kenya")
    with pytest.raises(ValueError, match="no country suffix.*brand-unknown"):
        utils.read_app_local_config(appid="brand-unknown")
    country_config.write_text("{bad JSON")
    assert utils.read_app_local_config(
        values={"countryDialCode": "254"}, appid="brand-kenya",
    ) == {"countryDialCode": "254"}
    with pytest.raises(ValueError, match="Cannot read.*country_config.json.*brand-kenya"):
        utils.read_app_local_config(appid="brand-kenya")


def test_framework_input_check_resolves_country_before_generation(tmp_path, monkeypatch):
    document = tmp_path / "interaction_document.json"
    document.write_text(json.dumps({
        "application": {"configuration": {"requiredKeys": ["countryDialCode"]}},
        "pages": [], "interactions": [], "stateViews": [],
    }))
    assert builder.check_input_files(tmp_path, "demo-angola", "sample.app", "compose") is None
    assert "no country suffix" in builder.check_input_files(tmp_path, "demo-unknown", "sample.app", "compose")
    monkeypatch.setattr(builder, "check_interaction_delivery", lambda *args: None)
    monkeypatch.setattr(builder, "create_request_scheduler", lambda *args: pytest.fail("Opened a scheduler"))
    with pytest.raises(ValueError, match="no country suffix.*demo-unknown"):
        builder.build_project(SimpleNamespace(design_dir=tmp_path, appid="demo-unknown"))


def test_blocked_delivery_stops_before_model_and_keeps_previous_publish(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    design = tmp_path / 'design'
    design.mkdir()
    (design / 'interaction_document.json').write_text('{broken', encoding='utf-8')
    previous = tmp_path / 'outputs/demo/app_artifact_manifest.json'
    previous.parent.mkdir(parents=True)
    previous.write_text('previous publication', encoding='utf-8')
    messages = []
    monkeypatch.setattr(builder, 'log', lambda message, level: messages.append((message, level)))

    def unexpectedly_checked(*args, **kwargs):
        pytest.fail('Blocked delivery reached generation')

    monkeypatch.setattr(builder, 'normalize_llm', unexpectedly_checked)
    with pytest.raises(builder.InteractionDeliveryBlocked):
        builder.create(str(design), 'compose', 'demo', '1.0.0', 'Demo', 'sample.app', 'MVVM')
    report = tmp_path / 'result/demo/interaction_delivery_assessment.md'
    assert '阻断项（1）' in report.read_text()
    assert previous.read_text() == 'previous publication'
    summary = json.loads('{' + messages[0][0].partition(' {')[2])
    assert messages[0][1] == logging.ERROR
    assert summary['status'] == 'blocked'
    assert summary['findings'][0]['location'] == 'interaction_document.json'
    assert '交互 JSON 无法读取' in summary['findings'][0]['description']


def test_review_only_can_continue_and_returns_complete_compact_log(tmp_path, monkeypatch):
    design = assessor.Assessment('interaction_document.json', {'页面': 2}, (
        assessor.Finding('review', '滚动目标', 'action1', '第一句。\n第二句。'),
        assessor.Finding('review', '页面可达性', 'page2', '等待确认入口。'),
    ))
    monkeypatch.setattr(assessor, 'assess_interaction_delivery', lambda source: design)
    report = tmp_path / 'assessment.md'
    allowed, summary = assessor.assess_and_write_report(tmp_path, report)
    actual = json.loads(summary)
    assert allowed and actual['canGenerate'] and actual['status'] == 'review'
    assert actual['counts'] == {'页面': 2} and actual['reviews'] == 2
    assert '\n' not in summary
    assert [('action1', '第一句。 第二句。'), ('page2', '等待确认入口。')] == [
        (item['location'], item['description']) for item in actual['findings']
    ]
    assert '需人工核对（2）' in report.read_text()


def test_direct_builder_checks_delivery_before_opening_scheduler(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)

    def unexpectedly_opened(*args):
        pytest.fail('Blocked delivery opened a scheduler')

    monkeypatch.setattr(builder, 'create_request_scheduler', unexpectedly_opened)
    config = SimpleNamespace(design_dir=tmp_path / 'missing', appid='demo')
    with pytest.raises(builder.InteractionDeliveryBlocked):
        builder.build_project(config)
    assert (tmp_path / 'result/demo/interaction_delivery_assessment.md').is_file()
