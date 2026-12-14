// AGP built-in Kotlin uses this runtime version; page modules do not apply kotlin-android.
buildscript {
    repositories {
        google()
        mavenCentral()
    }
    dependencies {
        classpath("org.jetbrains.kotlin:kotlin-gradle-plugin:2.4.21")
    }
}

plugins {
    alias(libs.plugins.androidApplication) apply false
}
