// HazardLens Android app (Stage 36): downloads a region's signed route pack, checks it with the
// core module exactly as the server's Python does, keeps it offline and shows a cell's routes.
// Every screen carries a TEST banner: nothing here is an official warning.
plugins {
    alias(libs.plugins.android.application)
    alias(libs.plugins.kotlin.compose)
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
        versionCode = 1
        versionName = "0.36.0"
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
}
