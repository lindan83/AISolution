"""Builder-owned snapping for generated Android wheel selectors."""

from pathlib import Path
import re
import xml.etree.ElementTree as ET


def same_wheel_source(left, right):
    """Accept file-boundary whitespace and line endings, preserving all code/content."""
    def normalized(value):
        if isinstance(value, bytes):
            value = value.decode('utf-8')
        return value.replace('\r\n', '\n').replace('\r', '\n').strip()
    try:
        return normalized(left) == normalized(right)
    except (UnicodeError, AttributeError):
        return False


def wheel_file(namespace):
    source = (Path(__file__).parent / 'resources/Builder2WheelScrollView.java.txt').read_text(encoding='utf-8')
    return {'path': 'app/src/main/java/' + namespace.replace('.', '/') + '/builder2/Builder2WheelScrollView.java',
            'content': source.replace('__PACKAGE__', namespace)}


def wheel_prompt(namespace):
    return f'''
ANDROID WHEEL SELECTION:
- For every wheel-style KYC choice/date column use the builder-owned
  {namespace}.builder2.Builder2WheelScrollView; do not generate its source.
- After adding equally sized option rows, call configureWheel(rowHeightPx, optionCount,
  index -> updatePendingSelection(options[index].value)). In Kotlin use a SAM lambda.
- Center-padding is (viewportHeight - rowHeightPx)/2 above and below the option rows.
  Initial positioning uses the existing draft; never replace a confirmed value on opening.
- The helper observes child touch dispatch, waits for fling to stop, rounds to the nearest
  centered row and updates the pending selected value automatically. No extra tap is required.
- Mouse/trackpad wheel and accessibility scroll actions also update selection after settling.
- Row taps/keyboard also select the matching option. The sheet's Confirm commits the pending
  value; dismiss preserves the original draft. Date columns enforce valid month/day combinations.
- Never implement snapping with only a ScrollView.setOnTouchListener: child buttons can consume
  ACTION_DOWN before scrolling is intercepted. Preserve selection styling and accessibility.
'''


def validate_wheel_sources(files, namespace, *, required=False, owner_paths=None):
    from .compose_utils import _compose_vm_mask
    from .builder2_utils import PhaseValidationError
    owned = wheel_file(namespace)
    for item in files:
        if item['path'] == owned['path'] and not same_wheel_source(item['content'], owned['content']):
            raise PhaseValidationError('The builder-owned wheel selector must not be changed', [item['path']])
    if not required:
        return
    authored = [item for item in files if item['path'].endswith(('.kt', '.java')) and item['path'] != owned['path']]
    code = '\n'.join(_compose_vm_mask(item['content']) for item in authored)
    xml_widgets = []
    widget_class = namespace + '.builder2.Builder2WheelScrollView'
    for item in files:
        if not item['path'].endswith('.xml') or '/res/layout' not in '/' + item['path']:
            continue
        if widget_class not in item['content']:
            continue
        try:
            tree = ET.fromstring(item['content'])
        except ET.ParseError as error:
            raise PhaseValidationError('Invalid wheel layout XML: ' + str(error), [item['path']]) from error
        if any(node.tag == widget_class or node.tag == 'view' and node.get('class') == widget_class
               for node in tree.iter()):
            xml_widgets.append(item['path'])
    constructed = bool(xml_widgets) or bool(re.search(r'\b(?:new\s+)?Builder2WheelScrollView\s*\(', code))
    if not constructed or not re.search(r'\bconfigureWheel\s*\(', code):
        candidates = [item['path'] for item in authored if re.search(
            r'\b(?:Builder2WheelScrollView|configureWheel)\b', _compose_vm_mask(item['content']))]
        if not candidates:
            candidates = [item['path'] for item in authored if re.search(r'picker|wheel', item['path'], re.I)]
        paths = candidates or xml_widgets or list(owner_paths or [])
        raise PhaseValidationError('KYC wheel selectors must configure the builder-owned automatic snapping control',
                                   paths)
