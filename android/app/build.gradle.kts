import java.io.File
import java.util.Properties

plugins {
  alias(libs.plugins.android.application)
  alias(libs.plugins.compose.compiler)
  alias(libs.plugins.kotlin.serialization)
}

val keystoreProperties = Properties().apply {
  val f = rootProject.file("keystore.properties")
  if (f.exists()) f.inputStream().use { load(it) }
}
val releaseStorePath = (System.getenv("ANDROID_KEYSTORE_PATH") ?: keystoreProperties.getProperty("storeFile"))?.trim()
val releaseStorePassword = (System.getenv("ANDROID_KEYSTORE_PASSWORD") ?: keystoreProperties.getProperty("storePassword"))?.trim()
val releaseKeyAlias = (System.getenv("ANDROID_KEY_ALIAS") ?: keystoreProperties.getProperty("keyAlias"))?.trim()
val releaseKeyPassword = (System.getenv("ANDROID_KEY_PASSWORD") ?: keystoreProperties.getProperty("keyPassword") ?: releaseStorePassword)?.trim()
val releaseStoreFile = releaseStorePath?.takeIf { it.isNotEmpty() }?.let { path ->
  val raw = File(path)
  if (raw.isAbsolute) raw else rootProject.file(path)
}
val hasReleaseSigning = releaseStoreFile != null && releaseStoreFile.exists() &&
  !releaseStorePassword.isNullOrEmpty() && !releaseKeyAlias.isNullOrEmpty() && !releaseKeyPassword.isNullOrEmpty()

base {
  archivesName.set("TradeAnalyzerAI")
}

android {
  namespace = "com.tradeanalyzer.app"
  compileSdk = 36
  defaultConfig {
    applicationId = "com.tradeanalyzer.app"
    minSdk = 26
    targetSdk = 36
    versionCode = 14
    versionName = "1.0.13"
  }

  signingConfigs {
    if (hasReleaseSigning) {
      create("release") {
        storeFile = releaseStoreFile
        storePassword = releaseStorePassword
        keyAlias = releaseKeyAlias
        keyPassword = releaseKeyPassword
      }
    }
  }

  buildTypes {
    release {
      if (hasReleaseSigning) {
        signingConfig = signingConfigs.getByName("release")
      }
      isDebuggable = false
      isMinifyEnabled = true
      isShrinkResources = true
      proguardFiles(getDefaultProguardFile("proguard-android-optimize.txt"), "proguard-rules.pro")
    }
  }
  compileOptions {
    sourceCompatibility = JavaVersion.VERSION_17
    targetCompatibility = JavaVersion.VERSION_17
  }
  buildFeatures {
    compose = true
    aidl = false
    buildConfig = false
    shaders = false
  }

  packaging {
    resources {
      excludes += "/META-INF/{AL2.0,LGPL2.1}"
    }
  }
}

kotlin {
  compilerOptions {
    jvmTarget.set(org.jetbrains.kotlin.gradle.dsl.JvmTarget.JVM_17)
  }
}

dependencies {
  val composeBom = platform(libs.androidx.compose.bom)
  implementation(composeBom)
  androidTestImplementation(composeBom)

  // Core Android dependencies
  implementation(libs.androidx.core.ktx)
  implementation(libs.androidx.lifecycle.runtime.ktx)
  implementation(libs.androidx.activity.compose)

  // Arch Components
  implementation(libs.androidx.lifecycle.runtime.compose)
  implementation(libs.androidx.lifecycle.viewmodel.compose)

  // Compose
  implementation(libs.androidx.compose.ui)
  implementation(libs.androidx.compose.ui.tooling.preview)
  implementation(libs.androidx.compose.material3)
  implementation(libs.androidx.compose.material.icons)
  implementation(libs.okhttp)
  implementation(libs.androidx.security.crypto)
  // Tooling
  debugImplementation(libs.androidx.compose.ui.tooling)
  // Instrumented tests
  androidTestImplementation(libs.androidx.compose.ui.test.junit4)
  debugImplementation(libs.androidx.compose.ui.test.manifest)

  // Local tests: jUnit, coroutines, Android runner
  testImplementation(libs.junit)
  testImplementation(libs.kotlinx.coroutines.test)

  // Instrumented tests: jUnit rules and runners
  androidTestImplementation(libs.androidx.test.core)
  androidTestImplementation(libs.androidx.test.ext.junit)
  androidTestImplementation(libs.androidx.test.runner)
  androidTestImplementation(libs.androidx.test.espresso.core)

  // Navigation
  implementation(libs.androidx.navigation3.ui)
  implementation(libs.androidx.navigation3.runtime)
  implementation(libs.androidx.lifecycle.viewmodel.navigation3)
}

val copyNamedDebugApk by tasks.registering(Copy::class) {
  mustRunAfter("packageDebug", "createDebugApkListingFileRedirect")
  from(layout.buildDirectory.file("outputs/apk/debug/TradeAnalyzerAI-debug.apk"))
  into(layout.buildDirectory.dir("outputs/apk"))
  rename("TradeAnalyzerAI-debug.apk", "TradeAnalyzerAI.apk")
}

val copyNamedReleaseApk by tasks.registering(Copy::class) {
  mustRunAfter("packageRelease", "createReleaseApkListingFileRedirect")
  from(layout.buildDirectory.file("outputs/apk/release/TradeAnalyzerAI-release.apk"))
  into(layout.buildDirectory.dir("outputs/apk"))
  rename("TradeAnalyzerAI-release.apk", "TradeAnalyzerAI.apk")
}

tasks.matching { it.name == "assembleDebug" }.configureEach {
  finalizedBy(copyNamedDebugApk)
}
