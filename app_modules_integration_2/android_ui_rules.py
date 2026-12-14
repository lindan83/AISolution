"""Design-owned Android button styling and fixed page chrome."""

from pathlib import Path
import xml.etree.ElementTree as ET


ANDROID = 'http://schemas.android.com/apk/res/android'


def normalize_android_design_styles(project_dir):
    root = Path(project_dir) / 'app/src/main'
    styles = {
        'Builder2PlainButton': ('Widget.AppCompat.Button', {
            'android:background': '@null', 'backgroundTint': '@null',
            'android:backgroundTint': '@null', 'android:minHeight': '0dp',
            'android:minWidth': '0dp', 'android:padding': '0dp',
            'android:textAllCaps': 'false', 'android:stateListAnimator': '@null',
            'android:elevation': '0dp', 'android:includeFontPadding': 'false',
        }),
        'Builder2MaterialButton': ('Widget.MaterialComponents.Button', {
            'backgroundTint': '@null', 'android:backgroundTint': '@null',
            'android:insetTop': '0dp', 'android:insetBottom': '0dp',
            'android:insetLeft': '0dp', 'android:insetRight': '0dp',
            'android:minHeight': '0dp', 'android:minWidth': '0dp',
            'android:padding': '0dp', 'android:stateListAnimator': '@null',
            'android:elevation': '0dp', 'android:includeFontPadding': 'false',
        }),
    }
    resource = ET.Element('resources')
    for name, (parent, values) in styles.items():
        style = ET.SubElement(resource, 'style', {'name': name, 'parent': parent})
        for key, value in values.items():
            ET.SubElement(style, 'item', {'name': key}).text = value
    _write(root / 'res/values/builder2_design_buttons.xml', resource)
    for path in (root / 'res').glob('values*/themes.xml'):
        tree = ET.parse(path)
        changed = False
        for theme in tree.findall('style'):
            if not theme.get('parent', '').startswith('Theme.'):
                continue
            values = {'viewInflaterClass': 'androidx.appcompat.app.AppCompatViewInflater',
                      'buttonStyle': '@style/Builder2PlainButton',
                      'android:buttonStyle': '@style/Builder2PlainButton',
                      'materialButtonStyle': '@style/Builder2MaterialButton'}
            for name, value in values.items():
                item = theme.find(f'item[@name="{name}"]')
                if item is None:
                    item = ET.SubElement(theme, 'item', {'name': name})
                if item.text != value:
                    item.text = value
                    changed = True
        if changed:
            _write(path, tree.getroot())
    for path in (root / 'res/layout').glob('*.xml'):
        tree = ET.parse(path)
        top = tree.getroot()
        if top.tag.endswith('ScrollView') and len(top) == 1:
            content = top[0]
            if any(node.get(f'{{{ANDROID}}}layout_gravity') == 'bottom' for node in content):
                _write(path, content)


def _write(path, root):
    ET.register_namespace('android', ANDROID)
    ET.indent(root, space='    ')
    data = ET.tostring(root, encoding='utf-8', xml_declaration=True)
    if not path.exists() or path.read_bytes() != data:
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(data)
