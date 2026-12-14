                "apiReadToken" -> preferenceOperation(call.method, reply) {
                    application.getSharedPreferences("integration_session", Context.MODE_PRIVATE)
                        .getString("auth_token", null)
                }
                "apiSaveToken" -> preferenceOperation(call.method, reply) {
                    val token = call.arguments as? String
                    require(!token.isNullOrBlank())
                    val saved = application.getSharedPreferences("integration_session", Context.MODE_PRIVATE)
                        .edit().putString("auth_token", token).commit()
                    if (!saved) throw IOException("Could not save authentication session.")
                    null
                }
                "apiDeviceInfo" -> {
                    val packageName = application.packageName
                    val androidId = Settings.Secure.getString(application.contentResolver, Settings.Secure.ANDROID_ID)
                    @Suppress("DEPRECATION")
                    val signer = application.packageManager
                        .getPackageInfo(packageName, PackageManager.GET_SIGNATURES).signatures?.firstOrNull()
                    val hash = signer?.let {
                        val digest = java.security.MessageDigest.getInstance("SHA-256")
                            .digest("$packageName ${it.toCharsString()}".toByteArray()).copyOf(9)
                        android.util.Base64.encodeToString(digest,
                            android.util.Base64.NO_PADDING or android.util.Base64.NO_WRAP).take(11)
                    }
                    reply.success(mapOf("deviceId" to androidId, "smsHashCode" to hash))
                }
                "apiSignSeed" -> {
                    val seed = requireNotNull(call.argument<String>("seed"))
                    val time = requireNotNull(call.argument<Number>("time")).toLong()
                    val digest = java.security.MessageDigest.getInstance("SHA-1")
                        .digest("${application.packageName}$seed$time".toByteArray())
                    reply.success(android.util.Base64.encodeToString(digest, android.util.Base64.NO_WRAP))
                }
