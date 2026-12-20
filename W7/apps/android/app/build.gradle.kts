import java.net.URI

plugins {
    id("com.android.application")
    id("org.jetbrains.kotlin.android")
}
val debugBackend = providers.gradleProperty("careerDebugBackend")
    .orElse("http://10.0.2.2:8000")
val releaseBackend = providers.gradleProperty("careerReleaseBackend")
    .orElse("https://localhost:8000")

fun quotedOrigin(value: String, debug: Boolean): String {
    val uri = URI(value)
    val localDebugHosts = setOf("10.0.2.2", "127.0.0.1", "localhost")
    val allowedScheme = uri.scheme == "https" ||
        (debug && uri.scheme == "http" && uri.host in localDebugHosts)
    require(allowedScheme && uri.host != null && uri.userInfo == null &&
        uri.rawQuery == null && uri.rawFragment == null && uri.path in listOf("", "/")
    ) { "Backend must be an HTTPS origin, or a local HTTP origin for the debug build." }
    return "\"$value\""
}

android {
    namespace = "io.proftrial.android"
    compileSdk = 35

    defaultConfig {
        applicationId = "io.proftrial.android"
        minSdk = 26
        targetSdk = 34
        versionCode = 1
        versionName = "0.1.0"
        testInstrumentationRunner = "io.proftrial.android.CareerSmoke"
    }
    buildTypes {
        debug {
            buildConfigField("String", "BACKEND_ORIGIN", quotedOrigin(debugBackend.get(), true))
        }
        release {
            buildConfigField("String", "BACKEND_ORIGIN", quotedOrigin(releaseBackend.get(), false))
        }
    }
    buildFeatures {
        buildConfig = true
    }
    compileOptions {
        sourceCompatibility = JavaVersion.VERSION_17
        targetCompatibility = JavaVersion.VERSION_17
    }
}
kotlin {
    jvmToolchain(21)
    compilerOptions {
        jvmTarget.set(org.jetbrains.kotlin.gradle.dsl.JvmTarget.JVM_17)
    }
}
dependencies {
    implementation(project(":core"))
}
