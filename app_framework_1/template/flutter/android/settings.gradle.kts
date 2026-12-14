pluginManagement {
    val flutterSdkPath = System.getenv("FLUTTER_HOME")?.takeIf { it.isNotBlank() }
        ?: run {
            val properties = java.util.Properties()
            val localProperties = file("local.properties")
            if (localProperties.isFile) localProperties.inputStream().use { properties.load(it) }
            requireNotNull(properties.getProperty("flutter.sdk")) {
                "Set FLUTTER_HOME or flutter.sdk in local.properties"
            }
        }

    includeBuild("$flutterSdkPath/packages/flutter_tools/gradle")

    repositories {
        google()
        mavenCentral()
        gradlePluginPortal()
    }
}

plugins {
    id("dev.flutter.flutter-plugin-loader") version "1.0.0"
    id("com.android.application") version "9.5.1" apply false
    id("org.gradle.toolchains.foojay-resolver-convention") version "1.0.0"
}

include(":app")
