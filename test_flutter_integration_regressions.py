import pytest

from api_sdk.api_sdk_generator import dart_api_logger
from app_framework_2.flutter_utils import normalize_flutter_single_line_input_layout as normalize_framework
from app_modules_integration_2.flutter_utils import normalize_flutter_single_line_input_layout as normalize_integration


@pytest.mark.parametrize('normalize', [normalize_framework, normalize_integration])
def test_borderless_editor_ignores_all_theme_borders(normalize):
    editor = '''TextField(
        decoration: const InputDecoration.collapsed(hintText: null, border: InputBorder.none),
    )'''
    fixed = normalize(editor)
    assert 'isCollapsed: true' in fixed
    assert 'contentPadding: EdgeInsets.zero' in fixed
    for state in ('enabled', 'focused', 'disabled', 'error', 'focusedError'):
        assert f'{state}Border: InputBorder.none' in fixed
    assert normalize(fixed) == fixed

    standard = 'TextField(decoration: InputDecoration.collapsed(hintText: "Search"))'
    assert normalize(standard) == standard


@pytest.mark.parametrize('normalize', [normalize_framework, normalize_integration])
@pytest.mark.parametrize(('style', 'expected'), [
    ('digits.copyWith(color: Colors.transparent)',
     'digits.copyWith(inherit: true, color: Colors.transparent)'),
    ('const TextStyle(inherit: false, color: Colors.transparent)',
     'const TextStyle(inherit: true, color: Colors.transparent)'),
    ('digits.copyWith(color: Colors.transparent, inherit: false /* hidden editor */)',
     'digits.copyWith(color: Colors.transparent, inherit: true /* hidden editor */)'),
])
def test_hidden_editor_inherits_missing_text_metrics(normalize, style, expected):
    editor = f'TextField(showCursor: false, style: {style})'
    fixed = normalize(editor)
    assert fixed == f'TextField(showCursor: false, style: {expected})'
    assert normalize(fixed) == fixed

    visible = editor.replace('showCursor: false, ', '')
    assert normalize(visible) == visible


def test_dart_logging_formats_protocol_without_restoring_original_fields():
    logger = dart_api_logger('NetworkUtils')
    assert '(api.protocol as Enum).name.toUpperCase()' in logger
    assert '${entry.key}=${_stringify(entry.value)}' in logger
    for stage in ('request.headers', 'response.headers', 'response.body.decoded', 'response.body.obfuscated'):
        assert f'[ApiSdk] {stage}' in logger
    assert 'responseOriginKeyMap' not in logger
    assert 'response.body.originKey' not in logger


@pytest.mark.parametrize('normalize', [normalize_framework, normalize_integration])
def test_sliver_does_not_query_intrinsic_height_of_layout_builder(normalize):
    code = """
Widget lower() => LayoutBuilder(builder: (context, constraints) => const SizedBox());
Widget section() => SliverFillRemaining(hasScrollBody: false, key: key, child: _lower());
Widget _lower() => lower();
"""
    fixed = normalize(code)
    assert 'SliverLayoutBuilder(key: key,' in fixed
    assert 'SliverToBoxAdapter(child: ConstrainedBox(' in fixed
    assert 'child: _lower()' in fixed
    assert 'viewportMainAxisExtent - _sliverConstraints.precedingScrollExtent' in fixed
    assert normalize(fixed) == fixed
    safe = 'SliverFillRemaining(hasScrollBody: false, child: const ColoredBox(color: Colors.white))'
    assert normalize(safe) == safe
