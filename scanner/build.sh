#!/bin/bash
# Builds the taxsoma Scanner app without gradle: aapt2 -> javac -> d8 -> zipalign -> apksigner.
#   ANDROID_SDK=~/Android/Sdk  KEYSTORE=<release.jks> KS_PASS=<pass> scanner/build.sh
# Without KEYSTORE the debug keystore is used (fine for own phones).
set -euo pipefail
cd "$(dirname "$0")"
./fetch_deps.sh
SDK=${ANDROID_SDK:-$HOME/Android/Sdk}; BT=$SDK/build-tools/36.1.0; JAR=$SDK/platforms/android-36/android.jar
T4A=deps/t4a
ver=$(sed -n 's/.*android:versionName="\(.*\)".*/\1/p' AndroidManifest.xml)
rm -rf build && mkdir -p build/gen build/classes build/dex build/apk/lib dist
"$BT/aapt2" compile --dir res -o build/res.zip
"$BT/aapt2" link -I "$JAR" --manifest AndroidManifest.xml --min-sdk-version 33 --target-sdk-version 36 \
    -A assets --java build/gen -o build/base.apk build/res.zip
javac -nowarn --release 17 -classpath "$JAR:$T4A/classes.jar" -d build/classes $(find src build/gen -name '*.java')
"$BT/d8" --release --lib "$JAR" --min-api 33 --output build/dex $(find build/classes -name '*.class') $T4A/classes.jar
cp build/base.apk build/unsigned.apk
cp -r $T4A/jni/arm64-v8a build/apk/lib/
(cd build/dex && zip -q ../unsigned.apk classes.dex)
(cd build/apk && zip -q -r ../unsigned.apk lib)
"$BT/zipalign" -f -P 16 4 build/unsigned.apk build/aligned.apk
out=dist/taxsoma-scanner-$ver.apk
if [ -n "${KEYSTORE:-}" ]; then
    "$BT/apksigner" sign --ks "$KEYSTORE" --ks-pass env:KS_PASS --out "$out" build/aligned.apk
else
    "$BT/apksigner" sign --ks "$HOME/.android/debug.keystore" --ks-pass pass:android --out "$out" build/aligned.apk
fi
echo "built $(pwd)/$out ($(du -h "$out" | cut -f1))"
