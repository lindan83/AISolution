"""Restore Android Views phone subscriptions after pre-inflation bind calls."""

import re
from pathlib import Path

from .compose_utils import _compose_vm_mask, _compose_vm_close


ANDROID_PHONE_INPUT_RULES = '''
ANDROID VIEWS PHONE INPUT (Java and Kotlin only):
- A phone Activity can receive bind(input, model, callbacks) during super.onCreate,
  before ViewBinding inflation. Store and initialize those inputs, but always attach
  state observation and render the current state after setContentView, even when a
  model/callback was already supplied. Never skip subscription just because model != null.
- Preserve the supplied model and callbacks when completing a deferred bind. Cancel
  the previous observation before attaching a new lifecycle-aware observation.
- Separate bind's model/callback storage from an idempotent observation installer.
  Mark Views ready only after inflate, setContentView and listener installation;
  call the same installer unconditionally there and from bind. Marshal bind to the
  main thread, ignore destroyed Activities, retain one observer per model, and ignore
  emissions from a replaced model. Observe while STARTED and cancel on destruction.
- Connect text edits to the phone state owner, focus/blur to its focus state, and Clear
  to its clear method. Render the digit counter and submit enabled state from that same
  state. Use the documented digit count/pattern (11 digits for H003 where specified),
  enabling only complete valid input while not busy;
  deleting or clearing immediately disables the button. Keep render-triggered setText
  from recursively sending edits. These local updates do not require an API response.
'''


def _method(source, name):
    mask = _compose_vm_mask(source)
    match = re.search(r'\b(?:override\s+)?fun\s+' + name + r'\s*\([^)]*\)\s*\{', mask)
    if not match:
        return None
    return match, _compose_vm_close(mask, match.end() - 1)


def _centralize_kotlin_observation(source):
    """Upgrade the recognized phone binding without moving custom bind behavior."""
    if 'attachPhoneObservation' in _compose_vm_mask(source):
        return source
    bind = _method(source, 'bind')
    create = _method(source, 'onCreate')
    if not bind or not create or not re.search(r'private\s+var\s+observation\s*:\s*Job\?\s*=\s*null', source):
        return source
    method, end = bind
    body = _compose_vm_mask(source)[method.end():end]
    expected = r'''\s*this\.model\s*=\s*model\s*;?\s*this\.callbacks\s*=\s*callbacks\s*;?\s*
        if\s*\(model\s*===\s*viewModel\)\s*viewModel\.initialize\(input\)\s*
        if\s*\(!::binding\.isInitialized\)\s*return\s*observation\?\.cancel\(\)\s*
        observation\s*=\s*lifecycleScope\.launch\s*\{[\s\S]*?model\.state\.collect\(::render\)[\s\S]*?\}\s*
        render\(model\.state\.value\)\s*'''
    if not re.fullmatch(expected, body, re.X):
        return source
    cm, ce = create
    mask = _compose_vm_mask(source)
    guard = re.search(r'if\s*\(model\s*==\s*null\)\s*\{', mask[cm.end():ce])
    if not guard:
        return source
    opening = cm.end() + guard.end() - 1
    closing = _compose_vm_close(mask, opening)
    stop = closing + 1
    otherwise = re.match(r'\s*else\s*\{', mask[stop:ce])
    if otherwise:
        eo = stop + otherwise.end() - 1
        ee = _compose_vm_close(mask, eo)
        if not re.fullmatch(r'\s*bind\(PhoneInput\(\),\s*requireNotNull\(model\),\s*callbacks\)\s*', mask[eo + 1:ee]):
            return source
        stop = ee + 1
    prefix = source[:cm.end() + guard.start()]
    source = prefix + 'viewsReady = true\n        ' + source[cm.end() + guard.start():closing + 1] + '\n        attachPhoneObservation()' + source[stop:]
    bm, be = _method(source, 'bind')
    installer = '''
        if (android.os.Looper.myLooper() != android.os.Looper.getMainLooper()) {
            runOnUiThread { bind(input, model, callbacks) }
            return
        }
        if (isDestroyed) return
        this.model = model
        this.callbacks = callbacks
        if (model === viewModel) viewModel.initialize(input)
        attachPhoneObservation()
    }

    private fun attachPhoneObservation() {
        if (!viewsReady || !::binding.isInitialized || isDestroyed) return
        val current = model ?: return
        if (observedModel === current && observation?.isActive == true) {
            render(current.state.value)
            return
        }
        observation?.cancel()
        observedModel = current
        observation = lifecycleScope.launch {
            repeatOnLifecycle(Lifecycle.State.STARTED) {
                current.state.collect { state ->
                    if (viewsReady && model === current && !isDestroyed) render(state)
                }
            }
        }
        render(current.state.value)
    }
'''
    source = source[:bm.end()] + installer + source[be + 1:]
    source = re.sub(r'(private\s+var\s+observation\s*:\s*Job\?\s*=\s*null)',
                    r'\1\n    private var viewsReady = false\n    private var observedModel: UiModel<PhoneUiState>? = null', source, count=1)
    cleanup = '''
        viewsReady = false
        observation?.cancel()
        observation = null
        observedModel = null
'''
    destroyed = _method(source, 'onDestroy')
    if destroyed:
        dm, _ = destroyed
        source = source[:dm.end()] + cleanup + source[dm.end():]
    else:
        at = source.rfind('}')
        source = source[:at] + '\n    override fun onDestroy() {' + cleanup + '        super.onDestroy()\n    }\n' + source[at:]
    return source


def validate_android_phone_lifecycle(source):
    """Check the readiness and cancellation invariant of the canonical installer."""
    mask = _compose_vm_mask(source)
    if not re.search(r'\bPhonePageBinding\b', mask) or not re.search(r'\bfun\s+attachPhoneObservation\b', mask):
        return
    bodies = {}
    for name in ('onCreate', 'bind', 'attachPhoneObservation', 'onDestroy'):
        method = _method(source, name)
        if not method:
            raise ValueError('Android phone binding lifecycle is missing ' + name)
        match, end = method
        bodies[name] = _compose_vm_mask(source)[match.end():end]
    create = bodies['onCreate']
    ready = create.find('viewsReady = true')
    attach = create.rfind('attachPhoneObservation()')
    inflate = re.search(r'binding\s*=\s*\w+\.inflate\s*\(', create[:ready])
    view = re.search(r'setContentView\s*\(', create[:ready])
    events = re.search(r'setupEvents\s*\(', create[:ready])
    if (ready < 0 or attach < ready or create[:attach].count('{') != create[:attach].count('}')
            or not inflate or not view or not events or not inflate.start() < view.start() < events.start()
            or any('viewsReady = true' in body for name, body in bodies.items() if name != 'onCreate')):
        raise ValueError('Android phone observation must attach unconditionally after Views and listeners are ready')
    required = {
        'bind': ['Looper.myLooper()', 'runOnUiThread', 'if (isDestroyed) return', 'attachPhoneObservation()'],
        'attachPhoneObservation': ['!viewsReady', '!::binding.isInitialized', 'isDestroyed',
            'observedModel === current', 'observation?.isActive', 'observation?.cancel()',
            'repeatOnLifecycle(Lifecycle.State.STARTED)', 'model === current'],
        'onDestroy': ['viewsReady = false', 'observation?.cancel()', 'observedModel = null'],
    }
    for name, terms in required.items():
        if any(term not in bodies[name] for term in terms):
            raise ValueError('Android phone binding lifecycle invariant is broken in ' + name)


def normalize_android_phone_activity(source, language):
    mask = _compose_vm_mask(source)
    if not re.search(r'\bPhonePageBinding\b', mask):
        return source
    if language == 'kotlin':
        centralized = _centralize_kotlin_observation(source)
        if centralized != source or 'attachPhoneObservation' in mask:
            validate_android_phone_lifecycle(centralized)
            return centralized
    method = re.search(r'\b(?:fun|void)\s+onCreate\s*\([^)]*\)\s*\{', mask)
    if not method:
        return source
    end = _compose_vm_close(mask, method.end() - 1)
    guard = re.search(r'\bif\s*\(\s*(\w+)\s*==\s*null\s*\)\s*\{', mask[method.end():end])
    if not guard:
        return source
    opening = method.end() + guard.end() - 1
    closing = _compose_vm_close(mask, opening)
    constructor = re.search(r'\bbind\s*\(\s*((?:new\s+)?PhoneInput\s*\()', mask[opening:closing])
    if not constructor:
        return source
    input_start = opening + constructor.start(1)
    input_end = _compose_vm_close(mask, opening + constructor.end(1) - 1)
    page_input = source[input_start:input_end + 1]
    if re.match(r'\s*else\b', mask[closing + 1:end]):
        return source
    callback = re.search(r'\b(?:var|val)\s+(\w+)\s*:\s*PhoneCallbacks\b', mask) if language == 'kotlin' else re.search(r'\bPhoneCallbacks\s+(\w+)\s*;', mask)
    if not callback:
        return source
    model = guard[1]
    line = source.rfind('\n', 0, method.end() + guard.start()) + 1
    indent = re.match(r'[ \t]*', source[line:])[0]
    call = (f'bind({page_input}, requireNotNull({model}), {callback[1]})' if language == 'kotlin'
            else f'bind({page_input}, {model}, {callback[1]});')
    suffix = (' else {\n' + indent + '    // Complete bind deferred until the actual Views exist.\n'
              + indent + '    ' + call + '\n' + indent + '}')
    return source[:closing + 1] + suffix + source[closing + 1:]


def normalize_android_phone_files(files):
    return [dict(item, content=normalize_android_phone_activity(item['content'],
                 'java' if item['path'].endswith('.java') else 'kotlin'))
            if item['path'].endswith(('.kt', '.java')) else item for item in files]


def normalize_android_phone_project(project):
    changed = []
    for path in (Path(project) / 'app/src/main').rglob('*'):
        if path.suffix not in {'.kt', '.java'}:
            continue
        source = path.read_text(encoding='utf-8')
        normalized = normalize_android_phone_activity(source, 'java' if path.suffix == '.java' else 'kotlin')
        if normalized != source:
            path.write_text(normalized, encoding='utf-8')
            changed.append(path)
    return changed


def verify_android_phone_project(project):
    for path in (Path(project) / 'app/src/main').rglob('*.kt'):
        validate_android_phone_lifecycle(path.read_text(encoding='utf-8'))
