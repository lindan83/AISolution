"""Exercise production/dev GLUE installers without executing jobs or calling remote services."""
import ast
import hashlib
import importlib
import json
import logging
import os
from pathlib import Path
import shutil
import sys
import tempfile
import types
import unittest
from unittest.mock import Mock, patch
import zipfile


ROOT = Path(__file__).resolve().parent
SCRIPTS = ('glue_api_sdk_dispatch_dev.py', 'glue_api_sdk_dispatch_prod.py')
PACKAGE = ROOT / 'api_sdk.zip'


def load_glue(name):
    tree = ast.parse((ROOT / name).read_text())
    allowed = {'AI_PY_LIB_URL', 'SDK_COUNTRY_CONFIG', 'SDK_REQUIRED_MODULES'}
    nodes = [node for node in tree.body if isinstance(node, (ast.Import, ast.ImportFrom, ast.FunctionDef))
             or (isinstance(node, ast.Assign) and any(isinstance(t, ast.Name) and t.id in allowed
                                                     for t in node.targets))]
    namespace = {'logger': Mock(), '__file__': str(ROOT / name)}
    exec(compile(ast.Module(body=nodes, type_ignores=[]), name, 'exec'), namespace)
    return namespace


def rewrite_archive(target, *, tamper=None, remove=None, extra=None):
    with zipfile.ZipFile(PACKAGE) as source, zipfile.ZipFile(target, 'w') as archive:
        for member in source.infolist():
            if member.filename == remove:
                continue
            data = source.read(member)
            if member.filename == tamper:
                data += b'\n# changed after manifest generation\n'
            if remove and member.filename == 'module_manifest.json':
                manifest = json.loads(data)
                manifest['modules'] = [r for r in manifest['modules'] if r['path'] != remove]
                data = json.dumps(manifest).encode()
            archive.writestr(member, data)
        if extra:
            archive.writestr(extra, 'unlisted = True\n')


class GlueSdkReleaseTests(unittest.TestCase):
    def test_distribution_contains_exact_sources_and_complete_manifest(self):
        with zipfile.ZipFile(PACKAGE) as archive:
            self.assertIsNone(archive.testzip())
            names = set(archive.namelist())
            self.assertFalse(any('__pycache__' in n or n.endswith('.pyc') for n in names))
            manifest = json.loads(archive.read('module_manifest.json'))
            self.assertEqual('v7', manifest['scriptVersion'])
            self.assertEqual({p.name for p in (ROOT / 'api_sdk').glob('*.py')},
                             {r['path'] for r in manifest['modules']})
            for row in manifest['modules']:
                data = archive.read(row['path'])
                self.assertEqual((ROOT / 'api_sdk' / row['path']).read_bytes(), data)
                self.assertEqual(row['sourceSha256'], hashlib.sha256(data).hexdigest())
            for row in manifest['resources']:
                data = archive.read(row['path'])
                self.assertEqual((ROOT / 'api_sdk' / row['path']).read_bytes(), data)
                self.assertEqual(row['sha256'], hashlib.sha256(data).hexdigest())

    def test_installer_extracts_loads_v7_and_clears_stale_modules_and_bytecode(self):
        from api_sdk import api_sdk_generator as original
        saved = {n: m for n, m in sys.modules.items() if n == 'api_sdk' or n.startswith('api_sdk.')}
        handler_count = len(logging.getLogger('api_sdk.log_utils').handlers)
        for script in SCRIPTS:
            with self.subTest(script=script), tempfile.TemporaryDirectory() as folder:
                ns = load_glue(script)
                target = Path(folder)
                cache = target / '__pycache__'
                cache.mkdir()
                stale = cache / 'sdk_security.cpython-312.pyc'
                stale.write_bytes(b'stale')
                urls = []
                def download(url, job, path):
                    urls.append((url, job))
                    shutil.copyfile(PACKAGE, path)
                ns['download_sdk_zip'] = download
                sys.modules['api_sdk.sdk_security'] = types.ModuleType('stale')
                try:
                    with patch.dict(os.environ, {'AI_PY_LIB_URL': 'https://release.example/api_sdk.zip'}):
                        self.assertEqual(target.resolve(), ns['download_and_extract_sdk'](target, '123'))
                    self.assertEqual([('https://release.example/api_sdk.zip', '123')], urls)
                    self.assertFalse(stale.exists())
                    self.assertNotIn('api_sdk.sdk_security', sys.modules)
                    generator = ns['load_api_sdk_generator'](target)
                    self.assertEqual('v7', generator.SCRIPT_VERSION)
                    self.assertEqual(target / 'api_sdk_generator.py', Path(generator.__file__))
                    self.assertTrue(generator.api_class_name('/security/initDeviceSeed').startswith('A'))
                    self.assertEqual('field', generator.wire_key({'originalKey': 'field'}))
                    security = importlib.import_module('api_sdk.sdk_security')
                    self.assertEqual(target / 'sdk_security.py', Path(security.__file__))
                    sdk_logger = logging.getLogger('api_sdk.log_utils')
                    self.assertEqual(handler_count, len(sdk_logger.handlers))
                    self.assertFalse(sdk_logger.propagate)
                finally:
                    for name in list(sys.modules):
                        if name == 'api_sdk' or name.startswith('api_sdk.'):
                            del sys.modules[name]
                    sys.modules.update(saved)
        self.assertIs(original, sys.modules['api_sdk.api_sdk_generator'])

    def test_tampered_module_is_rejected_before_installation(self):
        for script in SCRIPTS:
            with self.subTest(script=script), tempfile.TemporaryDirectory() as folder:
                folder = Path(folder)
                archive = folder / 'bad.zip'
                rewrite_archive(archive, tamper='sdk_security.py')
                target = folder / 'job'
                target.mkdir()
                marker = target / 'api_sdk_generator.py'
                marker.write_text('previous_release = True\n')
                ns = load_glue(script)
                ns['download_sdk_zip'] = lambda url, job, path: shutil.copyfile(archive, path)
                with self.assertRaisesRegex(RuntimeError, 'SHA-256 mismatch: sdk_security.py'):
                    ns['download_and_extract_sdk'](target, '123')
                self.assertEqual('previous_release = True\n', marker.read_text())
                self.assertFalse((target / 'sdk_security.py').exists())

    def test_missing_required_module_or_unlisted_python_is_rejected(self):
        for script in SCRIPTS:
            for kwargs, message in (({'remove': 'sdk_security.py'}, 'missing required modules'),
                                    ({'extra': 'unlisted.py'}, 'differ from module manifest')):
                with self.subTest(script=script, case=kwargs), tempfile.TemporaryDirectory() as folder:
                    folder = Path(folder)
                    archive = folder / 'bad.zip'
                    rewrite_archive(archive, **kwargs)
                    ns = load_glue(script)
                    ns['download_sdk_zip'] = lambda url, job, path: shutil.copyfile(archive, path)
                    with self.assertRaisesRegex(RuntimeError, message):
                        ns['download_and_extract_sdk'](folder / 'job', '123')

    def test_zip_paths_duplicates_and_symlinks_are_rejected(self):
        for script in SCRIPTS:
            for kind in ('traversal', 'duplicate', 'symlink'):
                with self.subTest(script=script, case=kind), tempfile.TemporaryDirectory() as folder:
                    folder = Path(folder)
                    archive = folder / 'bad.zip'
                    if kind == 'symlink':
                        with zipfile.ZipFile(PACKAGE) as source, zipfile.ZipFile(archive, 'w') as output:
                            for member in source.infolist():
                                output.writestr(member, source.read(member))
                            link = zipfile.ZipInfo('link.py')
                            link.external_attr = 0o120777 << 16
                            output.writestr(link, '../outside.py')
                    else:
                        rewrite_archive(archive, extra='../outside.py' if kind == 'traversal' else 'SDK_SECURITY.PY')
                    with self.assertRaises(RuntimeError):
                        load_glue(script)['extract_sdk_zip'](archive, folder / 'target')
                    self.assertFalse((folder / 'outside.py').exists())

    def test_task_url_override_takes_precedence(self):
        saved = {n: m for n, m in sys.modules.items() if n == 'api_sdk' or n.startswith('api_sdk.')}
        for script in SCRIPTS:
            with self.subTest(script=script), tempfile.TemporaryDirectory() as folder:
                ns = load_glue(script)
                urls = []
                def download(url, job, path):
                    urls.append(url)
                    shutil.copyfile(PACKAGE, path)
                ns['download_sdk_zip'] = download
                try:
                    with patch.dict(os.environ, {'AI_PY_LIB_URL': 'https://environment.example/sdk.zip'}):
                        ns['download_and_extract_sdk'](Path(folder), '123', 'https://task.example/sdk.zip')
                    self.assertEqual(['https://task.example/sdk.zip'], urls)
                finally:
                    sys.modules.update(saved)

    def test_main_forwards_parameters_and_reports_v7_without_network_actions(self):
        from api_sdk import api_sdk_generator
        import inspect
        parameters = ('--record_id=12 --job_log_id=123 --appid=sobaguita-angola --app_version=1.0.0 '
                      '--api_doc=http://gateway/help/reqRespRewriteTable?basePath=%2Fskdhis '
                      '--http_library=retrofit --json_library=gson --package_name=com.soba.network '
                      '--version=2 --sdk_name=SobaNetworkSdk --base_url=https://api.example.com '
                      '--test_mode=true --build_offline=true --skip_build_verification=false '
                      '--repair_backend=none --ai_py_lib_url=https://task.example/api_sdk.zip')
        for script in SCRIPTS:
            for language in ('java', 'kotlin', 'dart'):
                with self.subTest(script=script, language=language):
                    ns = load_glue(script)
                    ns['download_and_add_sys_path'] = Mock()
                    ns['download_and_extract_sdk'] = Mock()
                    runner = types.SimpleNamespace(run=Mock(), SCRIPT_VERSION='v7')
                    ns['load_api_sdk_generator'] = Mock(return_value=runner)
                    ns['submit_params'] = Mock(return_value={'code': '0000'})
                    fake_base = types.SimpleNamespace(init_env_param=Mock())
                    with patch.object(sys, 'argv', [script, parameters + ' --language=' + language]), \
                         patch.dict(sys.modules, {'base_lib': fake_base}), patch.dict(os.environ, {}):
                        ns['main']()
                    values = runner.run.call_args.kwargs
                    inspect.signature(api_sdk_generator.run).bind(**values)
                    self.assertEqual(language, values['language'])
                    self.assertTrue(values['verify_build'])
                    self.assertTrue(values['build_offline'])
                    self.assertTrue(values['test_mode'])
                    self.assertEqual('none', values['repair_backend'])
                    self.assertEqual('https://task.example/api_sdk.zip',
                                     ns['download_and_extract_sdk'].call_args.kwargs['pylib_url'])
                    self.assertEqual('v7', ns['submit_params'].call_args.kwargs['scriptVersion'])
                    ns['submit_params'].reset_mock()
                    runner.run.side_effect = RuntimeError('upload failed')
                    with patch.object(sys, 'argv', [script, parameters + ' --language=' + language]), \
                         patch.dict(sys.modules, {'base_lib': fake_base}), patch.dict(os.environ, {}):
                        with self.assertRaisesRegex(RuntimeError, 'upload failed'):
                            ns['main']()
                    ns['submit_params'].assert_not_called()

    def test_sdk_upload_failure_is_reported_after_preserving_local_output(self):
        from api_sdk import api_sdk_generator as generator
        doc = {'protocol': 'JSON', 'headersMapping': {'wire_custom': 'pxgw_customization_extra_headers'},
               'apis': [{'originUri': '/security/initDeviceSeed', 'uri': '/wire/seed',
                         'showReqKeys': [], 'showRespKeys': []}]}
        with tempfile.TemporaryDirectory() as folder:
            config = generator.SdkGenerateConfig('dart', 'dart_http', 'dart_json', 'demo-angola', '1',
                                                'com.example.sdk', '1', output_dir=folder, verify_build=False)
            with patch('api_sdk.git_utils.upload_file_to_gitlab',
                       return_value=(False, 'temporary upload failure', None)):
                with self.assertRaisesRegex(generator.ApiSdkGeneratorError, 'SDK upload failed'):
                    generator.ApiSdkGeneratorClient(None).generate_sdk(doc, config, upload_to_gitlab=True)
            self.assertTrue((Path(folder) / 'demo-angola/source').is_dir())

    def test_python_312_syntax_and_dev_prod_loader_parity(self):
        for path in [*(ROOT / 'api_sdk').glob('*.py'), *(ROOT / name for name in SCRIPTS)]:
            ast.parse(path.read_text(), filename=str(path), feature_version=(3, 12))
        trees = [ast.parse((ROOT / name).read_text()) for name in SCRIPTS]
        for name in ('extract_sdk_zip', 'download_and_extract_sdk', 'load_api_sdk_generator'):
            functions = [next(n for n in tree.body if isinstance(n, ast.FunctionDef) and n.name == name)
                         for tree in trees]
            self.assertEqual(ast.dump(functions[0]), ast.dump(functions[1]))


if __name__ == '__main__':
    unittest.main()
