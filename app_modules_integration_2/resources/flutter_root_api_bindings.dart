import 'dart:async';

import 'package:flutter/foundation.dart';
import 'package:flutter/services.dart';
import 'package:html/dom.dart' as dom;
import 'package:html/parser.dart' as html;
import 'package:__SDK__/__SDK_ENTRY__';
import 'package:__SDK__/sdk_exceptions.dart';
__APP_INFO_IMPORT__
__API_IMPORTS__

import '__ROOT_BINDINGS__';
import '__AUTH_CONTRACT__';
import '__UI_OPERATION__';
__ACCOUNT_IMPORT__
__KYC_IMPORT__

const _port = MethodChannel('__CHANNEL__');

class IntegratedRootApi {
  IntegratedRootApi({SdkApiClient? client}) {
    _client = client ?? __SDK_CLASS__.create(
      requestHeadersProvider: () => {
        if (_token != null) 'Authorization': 'Bearer $_token',
      },
      loggingConfig: const SdkApiLoggingConfig(
        enabled: kDebugMode,
        level: SdkApiLoggingLevel.body,
      ),
    ).apiClient;
  }

  late final SdkApiClient _client;
  String? _token;
  Map<String, dynamic>? userProfile;

  String? readToken() => _token;

  Future<void> restore() async {
__APP_INFO_RESTORE__
    try {
      final stored = (await _port.invokeMethod<String>('apiReadToken'))?.trim();
      _token = stored == null || stored.isEmpty ? null : stored;
    } on PlatformException {
      _token = null;
    } on MissingPluginException {
      _token = null;
    }
    if (_token != null) unawaited(_refreshRestoredProfile());
  }

__APP_INFO_METHOD__
  Future<void> _refreshRestoredProfile() async {
    try {
      await _refreshProfile();
    } on UiFailure {
      // An unavailable profile does not prevent the app from showing its UI.
    }
  }

  RootUiBindings get bindings => RootUiBindings(
    permissionNotice: PermissionNoticeBindings(loadNotice: _loadNotice),
    phone: PhoneBindings(confirmPhone: _checkPhone),
    otp: OtpBindings(send: _send, verify: _verify),
__ACCOUNT_BINDINGS__
__KYC_BINDING__
  );

__ACCOUNT_METHODS__
__KYC_METHODS__
  Future<Object?> _data(String origin, Map<String, Object> values) async {
    try {
      final (uri, wireResponse) = switch (origin) {
__API_CASES__
        _ => throw const UiFailure(message: 'This operation is unavailable.'),
      };
      Object? decode(Object? value) {
        if (value is List) return value.map(decode).toList();
        if (value is! Map) return value;
        final keys = _responseKeys(uri);
        return <String, dynamic>{
          for (final entry in value.entries)
            keys[entry.key] ?? entry.key.toString(): decode(entry.value),
        };
      }
      final envelope = decode(wireResponse) as Map<String, dynamic>;
      final code = envelope['code']?.toString();
      if (code != '0000') {
        final msg = envelope['msg'] as String?;
        throw UiFailure(code: code, message: msg?.trim().isNotEmpty == true ? msg! : 'Request failed.',
          serverMessage: msg);
      }
      return envelope['data'];
    } on UiFailure {
      rethrow;
    } on SdkHttpException catch (error) {
      throw UiFailure(code: error.code, message: error.message,
        serverMessage: error.code == null ? null : error.message);
    } on Exception {
      throw const UiFailure(message: 'Unable to complete this request.');
    }
  }

  Future<void> _loadNotice(UiResultReceiver<PermissionNoticeContent> receiver) async {
    try {
      final data = await _data('/security/getWebPageContent', {'pageType': 'permission'});
      if (data is! String || data.trim().isEmpty) {
        throw const UiFailure(message: 'Permission notice content is unavailable.');
      }
      final document = html.parse(data);
      final body = document.body!;
      for (final item in body.querySelectorAll('script, style, iframe, object, embed, svg, noscript')) {
        item.remove();
      }
      final heading = body.querySelector('h1, h2, h3');
      final title = heading?.text.trim() ?? '';
      heading?.remove();
      for (final element in body.querySelectorAll('br, p, div, li, h1, h2, h3, section, tr')) {
        element.nodes.add(dom.Text('\n'));
      }
      final paragraphs = body.text.split('\n').map((line) => line.trim()).where((line) => line.isNotEmpty).toList();
      if (title.isEmpty && paragraphs.isEmpty) {
        throw const UiFailure(message: 'Permission notice content is unavailable.');
      }
      receiver.succeed(PermissionNoticeContent(title: title, paragraphs: paragraphs));
    } on UiFailure catch (error) {
      receiver.fail(error);
    }
  }

  Future<PhoneConfirmationOutcome> _checkPhone(PhoneConfirmationInput input) async {
    final data = await _data('/security/checkMobileRegister', {
      'country': input.dialCode, 'mobile': input.phoneDigits,
    });
    if (data is! Map || data['registerFlag'] is! bool) {
      throw const UiFailure(message: 'Registration status is unavailable.');
    }
    return PhoneConfirmationOutcome(registerFlag: data['registerFlag'] as bool);
  }

  Future<Map<String, String>> _device() async {
    final device = await _port.invokeMapMethod<String, String>('apiDeviceInfo');
    if (device == null || (device['deviceId'] ?? '').isEmpty || (device['smsHashCode'] ?? '').isEmpty) {
      throw const UiFailure(message: 'Device information is unavailable.');
    }
    return device;
  }

  Future<OtpDeliveryOutcome> _send(OtpDeliveryInput input) async {
    final device = await _device();
    final deviceId = device['deviceId']!;
    final data = await _data('/security/initDeviceSeed', {'deviceId': deviceId});
    final seed = data is Map ? data['seed'] : null;
    if (seed is! String || seed.isEmpty) {
      throw const UiFailure(message: 'Verification setup is unavailable.');
    }
    final time = DateTime.now().millisecondsSinceEpoch ~/ 1000;
    final anonymousToken = await _port.invokeMethod<String>('apiSignSeed', {'seed': seed, 'time': time});
    if (anonymousToken == null || anonymousToken.isEmpty) {
      throw const UiFailure(message: 'Verification setup is unavailable.');
    }
    await _data('/security/getSmsCode', {
      'mobile': input.phoneDigits, 'country': input.dialCode,
      'scenes': input.scene.name, 'deviceId': deviceId,
      'anonymousToken': anonymousToken, 'time': time.toString(),
      'smsType': input.channel.smsType.toString(), 'smsHashCode': device['smsHashCode']!,
    });
    return const OtpDeliveryOutcome();
  }

  Future<OtpVerificationOutcome> _verify(OtpVerifyInput input) async {
    final values = <String, Object>{
      'mobile': input.phoneDigits, 'country': input.dialCode, 'smsCode': input.code,
    };
    Object? authentication;
    if (input.scene.name == 'login') {
      if (_loginUsesDeviceId) values['deviceId'] = (await _device())['deviceId']!;
      authentication = await _data('/security/loginBySmsCode', values);
    } else {
      final checked = await _data('/security/verifySmsCodeForOTP', values);
      if (checked is! Map || checked['flag'] != true) {
        throw const UiFailure(message: 'The verification code is invalid.');
      }
      authentication = await _data('/security/register', {...values, 'notPasswordReq': '1'});
    }
    final token = authentication is Map ? authentication['token'] : null;
    if (token is! String || token.trim().isEmpty) {
      throw const UiFailure(message: 'The server did not return a session.');
    }
    await _port.invokeMethod<void>('apiSaveToken', token);
    _token = token;
__ACCOUNT_RESET__
    final profile = await _refreshProfile();
    return OtpVerificationOutcome(destination: profile['rewrite'] == 'N'
      ? OtpVerifiedDestination.home : OtpVerifiedDestination.supplementInfo);
  }

  Future<Map<String, dynamic>> _refreshProfile() async {
    final data = await _data('/user/getUserFullInfo', {});
    if (data is! Map<String, dynamic> || data['rewrite'] is! String) {
      throw const UiFailure(message: 'User profile is unavailable.');
    }
    userProfile = data;
    return data;
  }
}

const _loginUsesDeviceId = __LOGIN_DEVICE__;
