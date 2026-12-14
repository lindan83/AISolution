  Future<void> _restoreAppInfo() async {
    final info = await _port.invokeMapMethod<String, String>('apiAppInfo');
    if (info == null || (info['appId'] ?? '').isEmpty) {
      throw StateError('Android did not return the app package information.');
    }
    SdkDefaultHeaders.configureAppInfo(
      appId: info['appId']!,
      appName: info['appName'] ?? '',
      versionName: info['versionName'] ?? '',
    );
  }

