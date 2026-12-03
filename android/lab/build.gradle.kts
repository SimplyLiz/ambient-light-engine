// Offline replay lab for the ambient light colour extraction (android/lab/README.md): pure JVM, no device, no lamp.
// The algorithm code is not copied: the pure-Kotlin sources of :ambientlight are compiled in through a filtered srcDir.
plugins {
    id("org.jetbrains.kotlin.jvm")
    application
}

kotlin { jvmToolchain(21) }

sourceSets {
    main {
        kotlin {
            srcDir("../ambientlight/src/main/kotlin")
            // only the Android-free files of :ambientlight, plus the lab's own package
            include(
                "io/github/simplyliz/ambientlight/EdgeColors.kt",
                "io/github/simplyliz/ambientlight/Transfer.kt",
                "io/github/simplyliz/ambientlight/ColorCorrection.kt",
                "io/github/simplyliz/ambientlight/FieldReducer.kt",
                "io/github/simplyliz/ambientlight/field/**",
                "io/github/simplyliz/ambientlight/lab/**",
            )
        }
    }
}

dependencies {
    testImplementation("junit:junit:4.13.2")
}

application {
    mainClass.set("io.github.simplyliz.ambientlight.lab.MainKt")
    applicationDefaultJvmArgs = listOf("-Djava.awt.headless=true", "-Xmx2g")
}

// paths in --args are relative to the android/ directory
tasks.named<JavaExec>("run") { workingDir = rootProject.projectDir }
