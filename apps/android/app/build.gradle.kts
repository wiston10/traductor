plugins { id("com.android.application") }

android {
    namespace = "org.traductor.oyente"
    compileSdk = 36
    defaultConfig {
        applicationId = "org.traductor.oyente"
        minSdk = 26
        targetSdk = 36
        versionCode = 1
        versionName = "1.0"
    }
    // La firma está fuera del proyecto (tools/android/apk.sh). Sin ella, la app instalada no se puede actualizar.
    val firma = System.getenv("TRADUCTOR_FIRMA")
    if (firma != null) signingConfigs.create("sala") {
        storeFile = file(firma)
        storePassword = System.getenv("TRADUCTOR_FIRMA_CLAVE")
        keyAlias = "oyente"
        keyPassword = System.getenv("TRADUCTOR_FIRMA_CLAVE")
    }
    buildTypes.getByName("release") {
        isMinifyEnabled = false
        if (firma != null) signingConfig = signingConfigs.getByName("sala")
    }
}

dependencies {
    implementation("androidx.activity:activity:1.11.0")
    implementation("androidx.core:core-ktx:1.17.0")
    implementation("androidx.webkit:webkit:1.14.0")
    implementation("com.journeyapps:zxing-android-embedded:4.3.0")
    testImplementation("junit:junit:4.13.2")
}
