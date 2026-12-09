// HazardLens Android app (Stage 36): downloads a region's signed route pack, checks it with the
// core module exactly as the server's Python does, keeps it offline and shows a cell's routes.
// Stage 37: signed alerts by Firebase (or pulled from the API) ring a full-screen alarm for red.
// Stage 40: opt-in check-ins (receipts, safe / need help) and the gateway app in android/gateway.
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
        versionCode = 5
        versionName = "0.40.0"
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
        // h3-java ships its C library as jar resources for every OS; the APK gets the Android
        // ones as real native libraries instead (h3Jni below), so all those copies are dropped.
        resources {
            excludes += setOf(
                "META-INF/versions/9/OSGI-INF/MANIFEST.MF",
                "android-*/**", "darwin-*/**", "linux-*/**", "windows-*/**",
            )
        }
    }
    sourceSets {
        getByName("main") { jniLibs.directories.add(layout.buildDirectory.dir("generated/h3-jni").get().asFile.path) }
    }
}

// Stage 38: the phone computes its own H3 cell. Android loads native code only from jniLibs, so
// the two Android builds inside the h3-java jar are copied there (ARM phones; an x86 emulator
// has none and falls back to a typed cell).
val h3Jar: Configuration by configurations.creating
val h3Jni by tasks.registering(Sync::class) {
    from({ zipTree(h3Jar.singleFile) }) {
        include("android-arm/libh3-java.so", "android-arm64/libh3-java.so")
        eachFile {
            path = path.replace("android-arm64/", "arm64-v8a/").replace("android-arm/", "armeabi-v7a/")
        }
        includeEmptyDirs = false
    }
    into(layout.buildDirectory.dir("generated/h3-jni"))
}
tasks.named("preBuild") { dependsOn(h3Jni) }

dependencies {
    implementation(project(":core"))
    implementation(platform(libs.compose.bom))
    implementation(libs.compose.material3)
    implementation(libs.compose.ui)
    implementation(libs.activity.compose)
    implementation(libs.core.ktx)
    implementation(platform(libs.firebase.bom))
    implementation(libs.firebase.messaging)
    h3Jar(libs.h3) { isTransitive = false }
}
