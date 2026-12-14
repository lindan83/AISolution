import unittest
from app_modules_integration_2.app_binding_code_generator import apply_permission_screen_state, screen_view_model_variable, otp_value_expr_from_block, iter_kotlin_call_blocks


class PermissionViewModelWiringTests(unittest.TestCase):
    def test_required_viewmodel_parameter_and_private_setter_update(self):
        code = 'fun LoginScreen(navController: NavController, viewModel: LoginViewModel) { }'
        self.assertEqual(screen_view_model_variable(code, 'LoginScreen'), 'viewModel')
        block = 'OutlinedTextField(value = viewModel.otp, onValueChange = viewModel::updateOtp)'
        statement, _ = otp_value_expr_from_block(code, block, 'viewModel')
        self.assertEqual(statement, 'viewModel.updateOtp(it)')

    def test_route_helper_replacement_preserves_outer_parenthesis(self):
        for argument in ('viewModel.otpCode', 'AppBindingFlowStore.string("otpCode")'):
            code = f'navController.navigate(AppRoutes.registerSetPassword(mobile = currentMobile, smsCode = {argument}))'
            for start, end in reversed(list(iter_kotlin_call_blocks(code, 'registerSetPassword'))):
                code = code[:start - len('AppRoutes.')] + '"kyc_personal"' + code[end:]
            self.assertEqual(code, 'navController.navigate("kyc_personal")')

    def test_viewmodel_business_audit_finds_empty_and_todo_methods(self):
        import tempfile
        from pathlib import Path
        from app_modules_integration_2.app_binding_code_generator import complete_compose_viewmodel_business_actions
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            source = root / 'app/src/main/java/sample'
            source.mkdir(parents=True)
            (source / 'MissingViewModel.kt').write_text('class MissingViewModel { fun submit() { /* TODO: integrate */ } fun cancel() { } }')
            report = complete_compose_viewmodel_business_actions(root, 'sample', [])
            self.assertEqual({item['method'] for item in report['unresolved']}, {'submit', 'cancel'})
            self.assertEqual(report['status'], 'incomplete')

    def test_permission_business_actions_are_completed_in_viewmodel(self):
        import tempfile
        from pathlib import Path
        from app_modules_integration_2.app_binding_code_generator import complete_compose_viewmodel_business_actions
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            source = root / 'app/src/main/java/sample'
            source.mkdir(parents=True)
            vm = source / 'PermissionViewModel.kt'
            vm.write_text('package sample\nclass PermissionViewModel { var isAgreeEnabled = true\nfun agree() { /* TODO: persist */ }\nfun cancel() { }\n}')
            screen = source / 'PermissionScreen.kt'
            screen.write_text('package sample\n@Composable\nfun PermissionScreen(navController: NavController, viewModel: PermissionViewModel) { Button(onClick = viewModel::agree) {} }')
            report = complete_compose_viewmodel_business_actions(root, 'sample', [])
            self.assertIn('permissionDestination', vm.read_text())
            self.assertIn('recordPermissionAccepted()', vm.read_text())
            self.assertIn('hasAuthenticatedSession()', vm.read_text())
            self.assertIn('markPermissionAccepted', screen.read_text())
            self.assertIn('isLoggedIn', screen.read_text())
            self.assertIn('finishAffinity()', screen.read_text())
            self.assertNotIn('TODO', vm.read_text())
            self.assertEqual(report['unresolved'], [])

    def test_permission_actual_onagree_alias_and_enabled_field(self):
        import tempfile
        from pathlib import Path
        from app_modules_integration_2.app_binding_code_generator import complete_compose_viewmodel_business_actions
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            source = root / 'app/src/main/java/sample/feature/startup/permission'
            source.mkdir(parents=True)
            vm = source / 'PermissionViewModel.kt'
            vm.write_text('package sample.feature.startup.permission\nclass PermissionViewModel { var agreeEnabled = true\nfun onAgree() { // Binding layer persists consent\n}\n}')
            screen = source / 'PermissionScreen.kt'
            screen.write_text('package sample.feature.startup.permission\n@Composable\nfun PermissionScreen(navController: NavController, viewModel: PermissionViewModel) { PrimaryPillButton(onClick = viewModel::onAgree, enabled = viewModel.agreeEnabled) }')
            report = complete_compose_viewmodel_business_actions(root, 'sample', [])
            self.assertIn('if (!agreeEnabled) return', vm.read_text())
            self.assertIn('recordPermissionAccepted()', vm.read_text())
            self.assertIn('hasAuthenticatedSession()', vm.read_text())
            self.assertIn('markPermissionAccepted', screen.read_text())
            self.assertIn('consumePermissionDestination()', screen.read_text())
            self.assertEqual(report['unresolved'], [])

    def test_current_positive_button_persists_without_label_or_existing_method(self):
        import tempfile
        from pathlib import Path
        from app_modules_integration_2.app_binding_code_generator import complete_compose_viewmodel_business_actions
        for label in ('Agree', 'Continue', 'stringResource(R.string.txt_positive)'):
            with tempfile.TemporaryDirectory() as directory:
                root = Path(directory)
                source = root / 'app/src/main/java/sample/feature/permission'
                source.mkdir(parents=True)
                vm = source / 'PermissionViewModel.kt'
                vm.write_text('class PermissionViewModel { var isAgreeEnabled = true\nfun declarationViewed() { isAgreeEnabled = true }\n}')
                screen = source / 'PermissionScreen.kt'
                screen.write_text('@Composable\nfun PermissionScreen(navController: NavController, page: PermissionViewModel) { PositiveButton(text = ' + repr(label).replace("'", '"') + ', enabled = page.isAgreeEnabled, onClick = { navController.navigate(Routes.MOBILE_INPUT) { popUpTo(Routes.PERMISSION) { inclusive = true } } }) }')
                report = complete_compose_viewmodel_business_actions(root, 'sample', [])
                self.assertIn('onClick = { page.onPermissionAccepted() }', screen.read_text())
                self.assertIn('page.recordPermissionAccepted =', screen.read_text())
                self.assertIn('recordPermissionAccepted()', vm.read_text())
                self.assertIn('if (!isAgreeEnabled) return', vm.read_text())
                self.assertIn('hasAuthenticatedSession()', vm.read_text())
                self.assertEqual(report['unresolved'], [])
                before = (vm.read_text(), screen.read_text())
                complete_compose_viewmodel_business_actions(root, 'sample', [])
                self.assertEqual(before, (vm.read_text(), screen.read_text()))

    def test_named_scroll_state_renders_only_api_permission_content(self):
        source = '''package sample
@Composable
fun PermissionScreen(navController: NavController, viewModel: PermissionViewModel) {
    val scrollState = rememberScrollState()
    Column(modifier = Modifier.weight(1f).verticalScroll(scrollState)) {
        PermissionSection("1. Loan Application")
        PermissionSection("2. Loan Application")
    }
}
@Composable
private fun PermissionSection(title: String) { Text("Invented legal notice") }
'''
        fixed, _ = apply_permission_screen_state(source)
        self.assertIn('htmlToAnnotatedString(vm.permissionContent)', fixed)
        self.assertNotIn('Loan Application', fixed)
        self.assertNotIn('Invented legal notice', fixed)
        self.assertNotIn('PermissionSection', fixed)
        self.assertEqual(fixed, apply_permission_screen_state(fixed)[0])

    def test_route_args_preserve_viewmodel_and_add_missing_register(self):
        import tempfile
        from pathlib import Path
        from app_modules_integration_2.app_binding_code_generator import update_nav_file_route_args
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            (root / 'RegisterScreen.kt').write_text('package sample.register\nfun RegisterScreen(navController: NavController, viewModel: RegisterViewModel) {}')
            nav = root / 'AppNavHost.kt'
            nav.write_text('package sample\nfun AppNavHost() { NavHost(navController, startDestination = "splash") { composable("login_by_otp") { LoginByOtpScreen(navController, viewModel = viewModel()) } } }')
            update_nav_file_route_args(nav, {'register': ['mobile'], 'login_by_otp': ['mobile']})
            result = nav.read_text()
            self.assertIn('register?mobile={mobile}', result)
            self.assertIn('login_by_otp?mobile={mobile}', result)
            self.assertIn('viewModel = viewModel()', result)
            self.assertIn('import sample.register.RegisterScreen', result)
            self.assertFalse(update_nav_file_route_args(nav, {'register': ['mobile'], 'login_by_otp': ['mobile']}))

    def test_country_dial_code_is_generated_and_preserves_override(self):
        from app_modules_integration_2.app_binding_code_generator import render_kotlin_binding_slots
        for dial_code in ('254', '256'):
            code = render_kotlin_binding_slots([], {}, 'sample', {'countryDialCode': dial_code})
            self.assertIn(f'"countryDialCode" to "{dial_code}"', code)
            self.assertIn('GENERATED_LOCAL_CONFIG + localConfig()', code)
            self.assertNotIn('assets.open', code)
            self.assertNotIn('AppBindingLocalConfig', code)
            self.assertNotIn('app_local_config.json', code)
            self.assertNotIn('AppConfig.COUNTRY_CODE', code)

    def test_public_config_is_consumed_only_at_generation(self):
        import tempfile
        from pathlib import Path
        from app_modules_integration_2.common_utils import read_app_local_config, strip_legacy_app_local_config
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            config = root / 'app_local_config.json'
            config.write_text('{"countryDialCode": "254"}')
            self.assertEqual(read_app_local_config(config), {'countryDialCode': '254'})
            project = root / 'project'
            for relative in ('app/src/main/assets', 'assets'):
                assets = project / relative
                assets.mkdir(parents=True)
                (assets / config.name).write_text(config.read_text())
                (assets / 'other.json').write_text('{}')
            strip_legacy_app_local_config(project)
            self.assertFalse(list(project.rglob(config.name)))
            self.assertEqual(len(list(project.rglob('other.json'))), 2)
            self.assertEqual(read_app_local_config(root / 'missing.json'), {})

    def test_existing_screen_parameter_is_reused(self):
        source = '''package sample
@Composable
fun PermissionScreen(navController: NavController, viewModel: PermissionViewModel) {
    Column(Modifier.verticalScroll(rememberScrollState())) { Text("notice") }
}'''
        fixed, _ = apply_permission_screen_state(source)
        self.assertIn('val vm = viewModel', fixed)
        self.assertNotIn('val vm: PermissionViewModel = viewModel()', fixed)
        self.assertEqual(fixed, apply_permission_screen_state(fixed)[0])


if __name__ == '__main__':
    unittest.main()
