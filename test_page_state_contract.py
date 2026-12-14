import unittest
from types import SimpleNamespace
from android_utils import generate_android_code_prompt
from flutter_utils import generate_flutter_code_prompt
from builder2_utils import validate_page_state_ownership


class PageStateContractTests(unittest.TestCase):
    def test_platform_prompts_require_page_owned_models(self):
        config = SimpleNamespace(platform_description='', description='', architecture='MVVM', packagename='com.example', namespace='com.example', appname='Demo')
        for generate in (generate_android_code_prompt, generate_flutter_code_prompt):
            with self.subTest(platform=generate.__name__):
                prompt = generate(config, [], [], {})
                self.assertIn('PAGE STATE OWNERSHIP', prompt)
                self.assertIn('Do not use a universal AppViewModel', prompt)

    def test_rejects_universal_model_for_android_and_flutter(self):
        for platform, suffix, declaration in [('android', 'kt', 'class {}Activity {{ val vm: AppViewModel }}'), ('flutter', 'dart', 'class {}Screen {{ final AppController controller; }}')]:
            files = [{'path': f'{name}.{suffix}', 'content': declaration.format(name)} for name in ('Login', 'Loan')]
            with self.subTest(platform=platform), self.assertRaises(ValueError):
                validate_page_state_ownership(files, platform, 'MVVM')

    def test_route_constant_language_conventions(self):
        from common_utils import route_constant_name
        self.assertEqual(route_constant_name('loginByOtp', 'kotlin'), 'LOGIN_BY_OTP')
        self.assertEqual(route_constant_name('login_by_otp', 'java'), 'LOGIN_BY_OTP')
        self.assertEqual(route_constant_name('LOGIN_BY_OTP_ROUTE', 'dart'), 'loginByOtpRoute')

    def test_route_declarations_references_and_values_normalize_together(self):
        from common_utils import normalize_route_constants
        from pathlib import Path
        import tempfile
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            for suffix, relative, declaration, old, new in [
                ('kt', 'app/src/main/java', 'object Routes { const val LoginByOtp = "LoginByOtp" }', 'LoginByOtp', 'LOGIN_BY_OTP'),
                ('java', 'app/src/main/java', 'class AppRoutes { static final String mobileInput = "mobile_input"; }', 'mobileInput', 'MOBILE_INPUT'),
                ('dart', 'lib', "class Routes { static const LOGIN_BY_OTP = 'login_by_otp'; }", 'LOGIN_BY_OTP', 'loginByOtp')]:
                folder = root / relative
                folder.mkdir(parents=True, exist_ok=True)
                name = 'AppRoutes' if suffix == 'java' else 'Routes'
                route = folder / (name.lower() + '.dart' if suffix == 'dart' else name + '.' + suffix)
                route.write_text(declaration)
                caller = folder / ('Caller.' + suffix)
                caller.write_text(name + '.' + old)
                normalize_route_constants(root)
                self.assertIn(new, route.read_text())
                self.assertEqual(caller.read_text(), name + '.' + new)
                if suffix == 'kt':
                    self.assertIn('"LoginByOtp"', route.read_text())
            self.assertEqual(normalize_route_constants(root), [])

    def test_accepts_page_models_and_explicit_session_store(self):
        files = [{'path':'login.dart', 'content':'class LoginScreen { final LoginViewModel vm; final SessionStore session; }'},
                 {'path':'loan.dart', 'content':'class LoanScreen { final LoanViewModel vm; final SessionStore session; }'}]
        validate_page_state_ownership(files, 'flutter', 'MVVM')


if __name__ == '__main__':
    unittest.main()
