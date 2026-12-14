                "apiAppInfo" -> preferenceOperation(call.method, reply) {
                    val packageName = application.packageName
                    val manager = application.packageManager
                    @Suppress("DEPRECATION")
                    val info = if (android.os.Build.VERSION.SDK_INT >= 33) {
                        manager.getPackageInfo(packageName, PackageManager.PackageInfoFlags.of(0))
                    } else {
                        manager.getPackageInfo(packageName, 0)
                    }
                    @Suppress("DEPRECATION")
                    val versionCode = if (android.os.Build.VERSION.SDK_INT >= 28) {
                        info.longVersionCode
                    } else {
                        info.versionCode.toLong()
                    }
                    mapOf(
                        "appId" to packageName,
                        "appName" to application.applicationInfo.loadLabel(manager).toString(),
                        "versionName" to info.versionName.orEmpty(),
                        "versionCode" to versionCode.toString(),
                    )
                }
