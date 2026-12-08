// HazardLens Android app (Stage 36): downloads a region's signed route pack, checks it with the
// core module exactly as the server's Python does, keeps it offline and shows a cell's routes.
// Stage 37: signed alerts by Firebase (or pulled from the API) ring a full-screen alarm for red.
// Every screen carries a TEST banner: nothing here is an official warning.
plugins {
    alias(libs.plugins.android.application)
    alias(libs.plugins.kotlin.compose)
}

// Firebase needs the project's google-services.json (NEEDS_FROM_ME item 6, never committed).
// Without it the app still builds; it cannot get a push token, and alerts come by pull only.
if (file("google-services.json").exists()) {
    apply(plugin = "com.google.gms.google-services")
}

android {
    namespace = "org.hazardlens.app"
    compileSdk {
        version = release(37) { minorApiLevel = 2 }
    }

    defaultConfig {
        applicationId = "org.hazardlens.app"
        minSdk = 26
        targetSdk = 37
        versionCode = 2
        versionName = "0.37.0"
        // The emulator reaches the PC's API at 10.0.2.2; a phone needs the PC's LAN address.
        buildConfigField("String", "API_URL", "\"http://10.0.2.2:8010\"")
    }
    buildFeatures {
        compose = true
        buildConfig = true
    }
    compileOptions {
        sourceCompatibility = JavaVersion.VERSION_17
        targetCompatibility = JavaVersion.VERSION_17
    }
    packaging {
        resources { excludes += setOf("META-INF/versions/9/OSGI-INF/MANIFEST.MF") }
    }
}

dependencies {
    implementation(project(":core"))
    implementation(platform(libs.compose.bom))
    implementation(libs.compose.material3)
    implementation(libs.compose.ui)
    implementation(libs.activity.compose)
    implementation(libs.core.ktx)
    implementation(platform(libs.firebase.bom))
    implementation(libs.firebase.messaging)
}
