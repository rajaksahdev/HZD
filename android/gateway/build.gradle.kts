// HazardLens SMS gateway (Stage 40): a small app for the gateway phone (phone B). It takes texts
// from the SMS bridge on the PC (delivery/sms_bridge.py, over USB: adb reverse tcp:8030), sends
// them from the phone's SIM, and hands replies it receives back to the bridge. Every request is
// signed with the shared gateway key (core's Gateway, the same rule as delivery/gateway.py).
// Debug builds only: the key is put in by `python -m delivery.gateway --pair SERIAL` (run-as).
plugins {
    alias(libs.plugins.android.application)
}

android {
    namespace = "org.hazardlens.gateway"
    compileSdk {
        version = release(37) { minorApiLevel = 2 }
    }

    defaultConfig {
        applicationId = "org.hazardlens.gateway"
        minSdk = 26
        targetSdk = 37
        versionCode = 1
        versionName = "0.40.0"
    }
    compileOptions {
        sourceCompatibility = JavaVersion.VERSION_17
        targetCompatibility = JavaVersion.VERSION_17
    }
}

dependencies {
    // Only the signing rule is needed: the H3 library (cells) stays out of this app.
    implementation(project(":core")) { exclude(group = "com.uber", module = "h3") }
    implementation(libs.core.ktx)
}
