// Ambient Light client for Android video apps: reads the picture from a SurfaceView with PixelCopy and sends it to
// light engines as ALP datagrams (the edge colours).
// Knows no app, no player, no lamp. See android/README.md.
plugins {
    id("com.android.library")
}

android {
    namespace = "io.github.simplyliz.ambientlight"
    compileSdk = 37
    defaultConfig {
        minSdk = 24 // PixelCopy from a SurfaceView
    }
    compileOptions {
        sourceCompatibility = JavaVersion.VERSION_17
        targetCompatibility = JavaVersion.VERSION_17
    }
    testOptions {
        unitTests.isReturnDefaultValues = true // android.util.Log in the sinks
    }
}

kotlin {
    jvmToolchain(21)
    compilerOptions { jvmTarget = org.jetbrains.kotlin.gradle.dsl.JvmTarget.JVM_17 }
}

dependencies {
    // only for the optional Media3 binding (io.github.simplyliz.ambientlight.media3); apps without Media3 never load it
    compileOnly("androidx.media3:media3-exoplayer:1.11.1")
    testImplementation("junit:junit:4.13.2")
}
