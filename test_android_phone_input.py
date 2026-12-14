from pathlib import Path
from types import SimpleNamespace

import pytest

from app_framework_2.android_phone_input import normalize_android_phone_activity, validate_android_phone_lifecycle
from app_modules_integration_2.android_phone_input import normalize_android_phone_activity as integration_normalize


@pytest.mark.parametrize('normalizer', [normalize_android_phone_activity, integration_normalize])
@pytest.mark.parametrize('language', ['kotlin', 'java'])
def test_prebound_phone_model_is_observed_after_views_exist(normalizer, language):
    if language == 'kotlin':
        source = '''class AnyPhoneActivity : AppCompatActivity(), PhonePageBinding {
 private var model: UiModel<PhoneUiState>? = null
 private lateinit var callbacks: PhoneCallbacks
 override fun onCreate(saved: Bundle?) {
  super.onCreate(saved)
  binding = ViewBinding.inflate(layoutInflater)
  setContentView(binding.root)
  setupEvents()
  if (model == null) { bind(PhoneInput(), viewModel, businessCallbacks()) }
 }
 override fun bind(input: PhoneInput, model: UiModel<PhoneUiState>, callbacks: PhoneCallbacks) {
  this.model = model; this.callbacks = callbacks
  if (!::binding.isInitialized) return
  observation?.cancel()
  observation = lifecycleScope.launch { model.state.collect(::render) }
  render(model.state.value)
 }
}'''
        expected = 'bind(PhoneInput(), requireNotNull(model), callbacks)'
    else:
        source = '''class AnyPhoneActivity extends AppCompatActivity implements PhonePageBinding {
 private UiModel<PhoneUiState> model;
 private PhoneCallbacks callbacks;
 public void onCreate(Bundle saved) {
  super.onCreate(saved);
  setContentView(binding.root);
  if (model == null) { bind(new PhoneInput(""), viewModel, businessCallbacks()); }
 }
}'''
        expected = 'bind(new PhoneInput(""), model, callbacks);'
    fixed = normalizer(source, language)
    assert expected in fixed
    assert fixed.index('setContentView') < fixed.index(expected)
    assert normalizer(fixed, language) == fixed
    assert source[:source.index('if (model == null)')] == fixed[:fixed.index('if (model == null)')]


@pytest.mark.parametrize('normalizer', [normalize_android_phone_activity, integration_normalize])
def test_other_android_pages_and_existing_complete_bind_are_unchanged(normalizer):
    source = '''class Permission : PermissionPageBinding {
 override fun onCreate(saved: Bundle?) { if (model == null) { bind(PhoneInput(), model, callbacks) } }
}'''
    assert normalizer(source, 'kotlin') == source
    complete = '''class Phone : PhonePageBinding {
 private lateinit var callbacks: PhoneCallbacks
 override fun onCreate(saved: Bundle?) {
 if (model == null) { bind(PhoneInput(), ownModel, callbacks) }
 else { bind(pendingInput, model, callbacks) }
 }
}'''
    assert normalizer(complete, 'kotlin') == complete


@pytest.mark.parametrize('platform', ['compose', 'flutter'])
def test_other_platforms_do_not_receive_phone_lifecycle_rules(platform):
    from app_framework_2.builder2_utils import Builder2BuildRepairPolicy

    policy = Builder2BuildRepairPolicy(SimpleNamespace(platform=platform, namespace='sample', interaction_design=None))
    assert 'ANDROID VIEWS PHONE INPUT' not in policy.extra_instructions()


def test_android_receives_phone_lifecycle_rules():
    from app_framework_2.builder2_utils import Builder2BuildRepairPolicy

    policy = Builder2BuildRepairPolicy(SimpleNamespace(platform='android', namespace='sample', interaction_design=None))
    assert 'ANDROID VIEWS PHONE INPUT' in policy.extra_instructions()
    assert 'model != null' in policy.extra_instructions()


def test_package_normalizers_stay_identical():
    root = Path(__file__).parent
    assert (root / 'app_framework_2/android_phone_input.py').read_bytes() == (
        root / 'app_modules_integration_2/android_phone_input.py').read_bytes()


@pytest.mark.parametrize('platform', ['android', 'compose'])
def test_writer_applies_phone_repair_only_to_android_views(tmp_path, platform):
    from app_framework_2.builder2_utils import write_builder2_android_files

    source = '''class Phone : PhonePageBinding {
 private lateinit var callbacks: PhoneCallbacks
 override fun onCreate(saved: Bundle?) {
  if (model == null) { bind(PhoneInput(), ownModel, callbacks) }
 }
}'''
    config = SimpleNamespace(project_dir=tmp_path, app_output_dir=tmp_path, platform=platform)
    path = 'app/src/main/java/sample/Phone.kt'
    write_builder2_android_files(config, [{'path': path, 'content': source}])
    written = (tmp_path / path).read_text()
    if platform == 'android':
        assert 'bind(PhoneInput(), requireNotNull(model), callbacks)' in written
    else:
        assert written == source


def _phone_source():
    return '''class Phone : PhonePageBinding {
 private var model: UiModel<PhoneUiState>? = null
 private lateinit var callbacks: PhoneCallbacks
 private var observation: Job? = null
 override fun onCreate(saved: Bundle?) {
  super.onCreate(saved)
  binding = PhoneBinding.inflate(layoutInflater)
  setContentView(binding.root)
  setupEvents()
  if (model == null) { bind(PhoneInput(), viewModel, callbacks) }
 }
 override fun bind(input: PhoneInput, model: UiModel<PhoneUiState>, callbacks: PhoneCallbacks) {
  this.model = model
  this.callbacks = callbacks
  if (model === viewModel) viewModel.initialize(input)
  if (!::binding.isInitialized) return
  observation?.cancel()
  observation = lifecycleScope.launch {
   repeatOnLifecycle(Lifecycle.State.STARTED) { model.state.collect(::render) }
  }
  render(model.state.value)
 }
}'''


@pytest.mark.parametrize('normalizer', [normalize_android_phone_activity, integration_normalize])
def test_phone_binding_uses_one_readiness_guarded_installer(normalizer):
    source = normalizer(_phone_source(), 'kotlin')
    validate_android_phone_lifecycle(source)
    assert 'requireNotNull(model)' not in source
    assert source.count('observation = lifecycleScope.launch') == 1
    assert source.index('setupEvents()') < source.index('viewsReady = true')
    assert 'observedModel === current && observation?.isActive == true' in source
    assert 'model === current && !isDestroyed' in source
    assert normalizer(source, 'kotlin') == source


@pytest.mark.parametrize('damage', [
    lambda s: s.replace('viewsReady = true', 'viewsReady = false'),
    lambda s: s.replace('!viewsReady || ', ''),
    lambda s: s.replace('model === current && ', ''),
    lambda s: s.replace('observation?.cancel()', ''),
    lambda s: s.replace('runOnUiThread', 'unusedDispatch'),
])
def test_compile_repair_cannot_remove_phone_lifecycle_invariants(damage):
    fixed = normalize_android_phone_activity(_phone_source(), 'kotlin')
    with pytest.raises(ValueError, match='phone'):
        validate_android_phone_lifecycle(damage(fixed))
