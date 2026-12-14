"""Framework-owned Android Views SDK boundary and evidence for real UI calls."""

import hashlib
import json
import re
from pathlib import Path

from .compose_utils import _compose_vm_mask
from .ui_render_evidence import android_business_calls

KEY = 'nativeBusinessContract'
HEADER = '// Business port owned by app_framework_2.'


def native_business_file(namespace, language):
    extension = 'java' if language == 'java' else 'kt'
    path = f'app/src/main/java/{namespace.replace(".", "/")}/builder2/Builder2Business.{extension}'
    package = namespace + '.builder2'
    if language == 'java':
        source = f'''package {package};

import android.content.Context;
import java.util.Map;

public final class Builder2Business {{
    private Builder2Business() {{}}

    public interface Result {{
        void onSuccess(Map<String, Object> values);
        void onFailure(String message);
    }}

    public static String readToken(Context context) {{
        return context.getSharedPreferences("integration_session", Context.MODE_PRIVATE)
                .getString("auth_token", null);
    }}

    public static void invoke(Context context, String interactionId, Map<String, Object> values, Result result) {{
        result.onFailure("");
    }}
}}
'''
    else:
        source = f'''package {package}

import android.content.Context

object Builder2Business {{
    interface Result {{
        fun onSuccess(values: Map<String, Any?>)
        fun onFailure(message: String)
    }}

    fun readToken(context: Context): String? =
        context.getSharedPreferences("integration_session", Context.MODE_PRIVATE)
            .getString("auth_token", null)

    fun invoke(context: Context, interactionId: String, values: Map<String, Any?>, result: Result) {{
        result.onFailure("")
    }}
}}
'''
    return {'path': path, 'content': HEADER + '\n' + source}


def is_native_business_file(path, source):
    return Path(path).stem == 'Builder2Business' and source.startswith(HEADER)


def native_business_roles(navigation):
    actions = {}
    for action in navigation.get('actions', []):
        if action.get('mode') == 'ui-walkthrough' or action.get('definitionStatus') == 'out_of_scope':
            continue
        role = action.get('authenticationRole') or action.get('contentRole') or action.get('refreshRole')
        if action.get('kycSubmitStage'):
            role = 'kyc_submit'
        if action.get('id') == navigation.get('entryActionId') and any(
            target.get('type') == 'component' for target in action.get('targets', [])
        ):
            role = 'startup'
        if role in {'registrationCheck', 'otpDelivery', 'otpVerification', 'permission_notice', 'startup',
                    'loan_home', 'repayment_list', 'personal_profile', 'home_profile', 'kyc_profile', 'kyc_submit'}:
            actions[action['id']] = role
    return actions


def native_business_prompt(namespace, language, navigation):
    file = native_business_file(namespace, language)
    return f"""
ANDROID VIEWS BUSINESS PORT
Import {namespace}.builder2.Builder2Business. Its builder-owned source follows.
Do not emit or redeclare the port.
For each business/SDK host action on this screen, call Builder2Business.invoke from its actual handler.
Do not call this port for execution=local, platformPermission, app.exit, component open/dismiss or
permission-page navigation. These are actual local/platform actions, never backend success gates.
Use the interaction ID as the second argument, with a direct string literal.
Only use interaction IDs declared in the navigation action list. Business roles below describe
recognized input/result contracts; they are not the complete list of valid interaction IDs.
For a documented host callback with unclear business details, retain its interaction ID and
failure fallback for integration review. Do not invent SDK inputs, response fields or success.
Do not wrap the call in a prototypeBusiness guard. Verify lifecycle/current request before applying
results. Advance the flow only in onSuccess as required by the interaction. On failure preserve input;
blank failure text indicates unavailable, so use existing UI fallback. On OTP delivery show a toast
only if a nonblank server message is supplied. Read startup login state using Builder2Business.readToken.
For startup, continue locally after at most two seconds if no confirmed update arrived.
Inputs and success results per role:
- registrationCheck: values.mobile; result.registerFlag Boolean.
- otpDelivery: values.mobile, values.scenes (login/register), values.smsType (1/2/3/4); success starts cooldown.
- otpVerification: values.mobile, values.scenes, values.smsCode; result.rewrite String (N goes home).
- permission_notice: no input; result.html String.
- startup: no input; result.version and result.isForce only when a newer version was confirmed.
- kyc_submit: values contain confirmed form field IDs (including selected option values); success means saved.
- kyc_profile: no input; result maps declared form field IDs to values for UI hydration.
- personal_profile: no input; result.profileGreeting and result.maskedPhone are ready-to-render
  values projected from the documented greeting field and phone-mask policy by integration.
- home_profile, loan_home, repayment_list: no input; result exposes SDK origin fields,
  with repayment rows under items. Render the locally declared fields and formatting.
Business actions and roles: {json.dumps(native_business_roles(navigation), ensure_ascii=False)}
{file['content']}
"""


def native_business_evidence(files, expected, navigation):
    actions = {action['id'] for action in navigation.get('actions', []) if action.get('id')}
    evidence = {}
    for file in files:
        path, source = file['path'], file['content']
        if path == expected['path']:
            if source != expected['content']:
                raise ValueError(f'Android business port is owned by the builder: {path}')
            continue
        if Path(path).suffix not in {'.kt', '.java'}:
            continue
        masked = _compose_vm_mask(source)
        if re.search(r'\b(?:class|object|interface)\s+Builder2Business\b', masked):
            raise ValueError(f'Android business port redeclared in {path}')
        for action in android_business_calls(source):
            if action is None:
                raise ValueError(f'Supply a context and literal interaction ID to Builder2Business.invoke in {path}')
            if action not in actions:
                raise ValueError(f'Unknown Android business interaction {action} in {path}')
            definition = next(row for row in navigation.get('actions', []) if row.get('id') == action)
            if definition.get('execution') == 'local' or definition.get('platformPermission'):
                raise ValueError(f'Local/platform action {action} must not wait on Builder2Business.invoke in {path}')
            if action in evidence and evidence[action] != path:
                raise ValueError(f'Multiple source owners for Android business interaction {action}')
            evidence[action] = path
    return evidence


def native_business_manifest(project, namespace, language, navigation):
    expected = native_business_file(namespace, language)
    root = Path(project)
    sources = [{'path': path.relative_to(root).as_posix(), 'content': path.read_text(encoding='utf-8')}
               for path in (root / 'app/src/main').rglob('*') if path.suffix in {'.kt', '.java'}]
    if not (root / expected['path']).is_file():
        raise ValueError('Builder-owned Android business port is missing')
    evidence = native_business_evidence(sources, expected, navigation)
    return {'version': 1, 'language': language, 'path': expected['path'],
            'sha256': hashlib.sha256(expected['content'].encode()).hexdigest(), 'calls': evidence}
