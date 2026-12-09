// HazardLens Android app (Stage 36). core: plain Kotlin, the checks a phone runs (testable on
// any JVM, no Android SDK). app: the Android app, package org.hazardlens.app.
pluginManagement {
    repositories {
        google()
        mavenCentral()
        gradlePluginPortal()
    }
}
dependencyResolutionManagement {
    repositoriesMode.set(RepositoriesMode.FAIL_ON_PROJECT_REPOS)
    repositories {
        google()
        mavenCentral()
    }
}
rootProject.name = "hazardlens-android"
include(":core", ":app", ":gateway")
