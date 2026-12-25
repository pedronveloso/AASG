import org.jetbrains.kotlin.gradle.dsl.JvmTarget.JVM_17
import org.jetbrains.kotlin.gradle.dsl.KotlinVersion.KOTLIN_2_4
import org.jetbrains.kotlin.gradle.dsl.abi.ExperimentalAbiValidation

plugins {
    kotlin("jvm") version "2.5.0"
    id("com.vanniktech.maven.publish") version "0.37.0"
}

group = "io.github.pedronveloso"
version = providers.gradleProperty("VERSION_NAME").get()

repositories {
    mavenCentral()
}

java {
    sourceCompatibility = JavaVersion.VERSION_17
    targetCompatibility = JavaVersion.VERSION_17
}

kotlin {
    explicitApi()
    // Keep the published artifact usable by consumers on older Kotlin compilers than the one
    // that builds it.
    coreLibrariesVersion = "2.4.21"
    @OptIn(ExperimentalAbiValidation::class)
    abiValidation()
    compilerOptions {
        jvmTarget = JVM_17
        languageVersion = KOTLIN_2_4
        apiVersion = KOTLIN_2_4
    }
}

tasks.withType<Jar>().configureEach {
    from(rootProject.file("../LICENSE")) {
        into("META-INF")
    }
}

dependencies {
    testImplementation(kotlin("test"))
}

mavenPublishing {
    coordinates(
        groupId = "io.github.pedronveloso",
        artifactId = "aasg-testkit",
        version = project.version.toString(),
    )
    publishToMavenCentral()
    signAllPublications()

    pom {
        name = "AASG Android Testkit"
        description = "Gesture timelines and readable pacing for AASG Android recording journeys"
        inceptionYear = "2026"
        url = "https://github.com/pedronveloso/AASG"
        licenses {
            license {
                name = "The Apache License, Version 2.0"
                url = "https://www.apache.org/licenses/LICENSE-2.0.txt"
                distribution = "https://www.apache.org/licenses/LICENSE-2.0.txt"
            }
        }
        developers {
            developer {
                id = "pedronveloso"
                name = "Pedro Veloso"
                email = "pedro.n.veloso@gmail.com"
                url = "https://github.com/pedronveloso"
            }
        }
        scm {
            url = "https://github.com/pedronveloso/AASG"
            connection = "scm:git:git://github.com/pedronveloso/AASG.git"
            developerConnection = "scm:git:ssh://git@github.com/pedronveloso/AASG.git"
        }
    }
}
