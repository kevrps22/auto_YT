#!/usr/bin/env bash
# Fabrique Campagnes.apk sans Gradle ni Android Studio (SDK 35 + JDK).
# cle.keystore signe l'appli : la garder, sans elle Android refuse les mises a jour.
set -euo pipefail
cd "$(dirname "$0")"
SDK="${ANDROID_HOME:-$HOME/Android/Sdk}"; BT="$SDK/build-tools/35.0.0"; JAR="$SDK/platforms/android-35/android.jar"
rm -rf build; mkdir -p build/assets build/gen build/classes build/dex
cp ../web/index.html build/assets/          # la meme page que celle du Pi
"$BT/aapt2" compile --dir res -o build/res.zip
"$BT/aapt2" link -I "$JAR" --manifest AndroidManifest.xml -A build/assets --java build/gen -o build/base.apk build/res.zip
javac --release 11 -encoding utf-8 -Xlint:-options -classpath "$JAR" -d build/classes $(find src build/gen -name '*.java')
"$BT/d8" --min-api 29 --lib "$JAR" --output build/dex $(find build/classes -name '*.class')
python3 -c "import zipfile; zipfile.ZipFile('build/base.apk', 'a', zipfile.ZIP_DEFLATED).write('build/dex/classes.dex', 'classes.dex')"
"$BT/zipalign" -f 4 build/base.apk build/aligned.apk
[ -f cle.keystore ] || keytool -genkeypair -keystore cle.keystore -storepass android -keypass android -alias campagnes \
  -keyalg RSA -keysize 2048 -validity 10000 -dname "CN=Campagnes" 2>/dev/null
"$BT/apksigner" sign --ks cle.keystore --ks-pass pass:android --out Campagnes.apk build/aligned.apk
"$BT/apksigner" verify Campagnes.apk && rm -rf build Campagnes.apk.idsig && ls -l Campagnes.apk
