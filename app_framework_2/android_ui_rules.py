"""Design-owned Android button styling and fixed page chrome."""

from pathlib import Path
import xml.etree.ElementTree as ET


ANDROID = 'http://schemas.android.com/apk/res/android'
ANDROID_THEME_PARENT = 'Theme.MaterialComponents.DayNight.NoActionBar'

ANDROID_THEME_RULES = '''
ANDROID VIEWS ACCESSIBILITY API CONTRACT:
- For heading views use androidx.core.view.ViewCompat.setAccessibilityHeading(view, true)
  so the minSdk baseline is supported. Do not assign view.accessibilityHeading.
- For AccessibilityNodeInfo use info.setContentInvalid(value), not info.contentInvalid.
- Plain adapters and helper classes have no implicit Context; use their owning View's
  context for resource lookups (e.g. parent.context.getString(...)).

ANDROID VIEWS THEME CONTRACT (Java and Kotlin):
- Define generated application/Activity themes in app/src/main/res/values/themes.xml;
  qualified variants belong in res/values-*/themes.xml. Every such theme name starts with
  Theme. and explicitly declares the fixed parent Theme.MaterialComponents.DayNight.NoActionBar:
  <style name="Theme.MyApp" parent="Theme.MaterialComponents.DayNight.NoActionBar">.
- The parent attribute, not just the style name, must match this rule. Do not rely on
  implicit dot-name inheritance, omit parent, or move application themes to styles.xml.
- The Manifest uses the generated @style/Theme.* application theme. Activity overrides
  follow the same rule. Widget styles and ThemeOverlay styles are separate resources.
- Preserve this contract during compilation repair. The builder applies its explicit
  design button styles to these themes; retain the design's colors and state appearance.
'''


def validate_android_theme_sources(files, *, require_theme=False):
    """Ensure application themes can be reached by the design-style normalizer."""
    from .builder2_utils import PhaseValidationError

    themes, references = {}, []
    paths = []
    for item in files:
        path = Path(item['path'])
        if path.suffix != '.xml':
            continue
        if '/res/values' not in '/' + path.as_posix() and path.name != 'AndroidManifest.xml':
            continue
        try:
            tree = ET.fromstring(item['content'])
        except ET.ParseError as error:
            raise PhaseValidationError(f'Invalid Android theme/manifest XML: {error}', [item['path']]) from error
        if path.name == 'AndroidManifest.xml':
            for node in tree.iter():
                if node.tag in {'application', 'activity', 'activity-alias'}:
                    reference = node.get(f'{{{ANDROID}}}theme')
                    if reference:
                        if not reference.startswith('@style/Theme.'):
                            raise PhaseValidationError('Android application/Activity theme must use @style/Theme.*', [item['path']])
                        references.append((reference.removeprefix('@style/'), item['path']))
            continue
        for style in tree.findall('style'):
            name, parent = style.get('name', ''), style.get('parent', '')
            if not name.startswith('Theme.') and not parent.startswith('Theme.'):
                continue  # Widget/overlay resources are not application themes.
            if not name.startswith('Theme.') or parent != ANDROID_THEME_PARENT:
                raise PhaseValidationError('Android theme must use a Theme.* name and fixed parent ' + ANDROID_THEME_PARENT, [item['path']])
            if path.name != 'themes.xml' or not path.parent.name.startswith('values'):
                raise PhaseValidationError('Android application themes must be declared in res/values*/themes.xml', [item['path']])
            themes.setdefault(name, []).append(path.parent.name)
            paths.append(item['path'])
    if require_theme:
        if not themes or not any('values' in qualifiers for qualifiers in themes.values()):
            raise PhaseValidationError('Android needs a default application theme in res/values/themes.xml', paths)
        missing = [(name, path) for name, path in references if 'values' not in themes.get(name, [])]
        if missing:
            raise PhaseValidationError('Manifest theme needs a default declaration in res/values/themes.xml: '
                                       + ', '.join(name for name, _ in missing), [path for _, path in missing])


def validate_written_android_themes(project_dir):
    root = Path(project_dir) / 'app/src/main'
    files = [{'path': path.relative_to(project_dir).as_posix(), 'content': path.read_text(encoding='utf-8')}
             for path in root.rglob('*.xml')]
    validate_android_theme_sources(files, require_theme=True)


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
    # Older generated foundations placed application themes beside widget styles.
    # Relocate those declarations without dropping their color/typography settings.
    for path in (root / 'res').glob('values*/*.xml'):
        if path.name == 'themes.xml':
            continue
        tree = ET.parse(path)
        declared = [style for style in tree.findall('style') if style.get('name', '').startswith('Theme.')]
        if not declared:
            continue
        destination = path.with_name('themes.xml')
        target = ET.parse(destination).getroot() if destination.is_file() else ET.Element('resources')
        names = {style.get('name') for style in target.findall('style')}
        for style in declared:
            if style.get('name') in names:
                raise ValueError(f'Duplicate application theme while normalizing: {style.get("name")} in {path}')
            style.set('parent', ANDROID_THEME_PARENT)
            target.append(style)
            tree.getroot().remove(style)
        _write(destination, target)
        _write(path, tree.getroot())
    for path in (root / 'res').glob('values*/themes.xml'):
        tree = ET.parse(path)
        changed = False
        for theme in tree.findall('style'):
            if not theme.get('name', '').startswith('Theme.') and not theme.get('parent', '').startswith('Theme.'):
                continue
            if theme.get('parent') != ANDROID_THEME_PARENT:
                theme.set('parent', ANDROID_THEME_PARENT)
                changed = True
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
