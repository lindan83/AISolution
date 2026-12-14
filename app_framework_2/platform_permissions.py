"""Normalize permission intent at the product boundary and declare it in the Android host."""

import re
import xml.etree.ElementTree as ET
from pathlib import Path


READ_SMS = 'android.permission.READ_SMS'
_ANDROID_NS = 'http://schemas.android.com/apk/res/android'
_TOOLS_NS = 'http://schemas.android.com/tools'
_PERMISSION_NAME = re.compile(r'android\.permission\.[A-Z][A-Z_0-9]*')
_REQUEST = re.compile(r'请求|申请|弹出|request\w*|ask\s+for|prompt\s+for', re.IGNORECASE)
_NEGATED_REQUEST = re.compile(
    r'(?:不|无需|不要|禁止|取消|未|无)\s*(?:请求|申请|弹出)|'
    r'\b(?:no|not|never|without|decline\s+to|refuse\s+to|do(?:es)?n[’\x27]t)\s+(?:request|ask|prompt)',
    re.IGNORECASE,
)
_SMS_TOKEN = r'(?<![A-Za-z0-9_])SMS(?![A-Za-z0-9_])'
_SMS_PERMISSION = re.compile(
    _SMS_TOKEN + r'\s*(?:权限|permissions?(?:\s+group)?)|'
    r'(?:短信|短消息)\s*权限|'
    r'(?:权限(?:组)?\s*|permissions?(?:\s+group)?\s+(?:for\s+|to\s+read\s+)?)' + _SMS_TOKEN,
    re.IGNORECASE,
)


def requested_android_permission(action):
    """Resolve an actual request from product text, independent of screen and event names."""
    if action.get('mode') == 'ui-walkthrough' or action.get('definitionStatus') == 'out_of_scope':
        return None
    parameters = action.get('actionParameters') or {}
    explicit = parameters.get('androidPermission') or action.get('platformPermission')
    if isinstance(explicit, str) and _PERMISSION_NAME.fullmatch(explicit):
        return explicit

    # Only action behavior authorizes a request. A notice title or SMS autofill is insufficient.
    response = action.get('response') or ''
    if not isinstance(response, str):
        return None
    permissions = set()
    for clause in re.split(r'[；;。\n]|\.(?=\s|$)', response):
        if not _REQUEST.search(clause) or _NEGATED_REQUEST.search(clause):
            continue
        exact = set(_PERMISSION_NAME.findall(clause))
        if exact:
            permissions.update(exact)
        elif _SMS_PERMISSION.search(clause):
            permissions.add(READ_SMS)
    return next(iter(permissions)) if len(permissions) == 1 else None


def ensure_android_platform_permissions(project_dir, platform, navigation):
    """Materialize the shared action contract in Compose, Views and Flutter Android manifests."""
    names = {action['platformPermission'] for action in navigation.get('actions', [])
             if _PERMISSION_NAME.fullmatch(str(action.get('platformPermission') or ''))}
    if not names:
        return False
    relative = 'android/app/src/main/AndroidManifest.xml' if platform == 'flutter' else 'app/src/main/AndroidManifest.xml'
    manifest = Path(project_dir) / relative
    root = ET.parse(manifest, parser=ET.XMLParser(target=ET.TreeBuilder(insert_comments=True))).getroot()
    if root.tag != 'manifest':
        raise ValueError(f'Invalid Android manifest: {manifest}')
    name_key = f'{{{_ANDROID_NS}}}name'
    max_sdk_key = f'{{{_ANDROID_NS}}}maxSdkVersion'
    tools_node_key = f'{{{_TOOLS_NS}}}node'
    changed = False
    for name in sorted(names):
        declarations = [node for node in root if node.tag in {'uses-permission', 'uses-permission-sdk-23'}
                        and node.get(name_key) == name]
        if len(declarations) == 1 and declarations[0].tag == 'uses-permission' and (
            max_sdk_key not in declarations[0].attrib and declarations[0].get(tools_node_key) not in {'remove', 'removeAll'}
        ):
            continue
        for node in declarations:
            root.remove(node)
        root.insert(0, ET.Element('uses-permission', {name_key: name}))
        changed = True
    if changed:
        ET.register_namespace('android', _ANDROID_NS)
        ET.register_namespace('tools', _TOOLS_NS)
        ET.indent(root, space='    ')
        ET.ElementTree(root).write(manifest, encoding='utf-8', xml_declaration=True)
    return changed
