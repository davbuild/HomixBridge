#!/usr/bin/env bash
# Builds HomixBridge.apk without Gradle. Needs a JDK 17 and the Android SDK (platform android-23 + build-tools).
# Environment (all optional if the tools are in the default places):
#   ANDROID_SDK (or ANDROID_HOME / ANDROID_SDK_ROOT)   SDK folder, default ~/Android/Sdk
#   BUILD_TOOLS                                          build-tools version, default: newest installed
#   JAVA_HOME                                            JDK folder (otherwise javac/keytool/jar from PATH)
set -euo pipefail
cd "$(dirname "$0")"

case "$(uname -s)" in MINGW*|MSYS*|CYGWIN*) EXE=.exe; BAT=.bat; WINDOWS=1 ;; *) EXE=; BAT=; WINDOWS= ;; esac
tou() { if [ -n "$WINDOWS" ] && command -v cygpath >/dev/null; then cygpath -u "$1"; else printf '%s' "$1"; fi; }

[ -n "${JAVA_HOME:-}" ] && export PATH="$(tou "$JAVA_HOME")/bin:$PATH"
for t in javac jar keytool; do command -v "$t" >/dev/null || { echo "$t not found: install a JDK 17 or set JAVA_HOME"; exit 1; }; done

SDK="${ANDROID_SDK:-${ANDROID_HOME:-${ANDROID_SDK_ROOT:-$HOME/Android/Sdk}}}"
SDK="$(tou "$SDK")"
BT="$SDK/build-tools/${BUILD_TOOLS:-$(ls "$SDK/build-tools" 2>/dev/null | sort -V | tail -1)}"
JAR="$SDK/platforms/android-23/android.jar"
[ -f "$JAR" ] || { echo "Missing $JAR: install 'platforms;android-23' with sdkmanager and set ANDROID_SDK"; exit 1; }
[ -x "$BT/aapt2$EXE" ] || { echo "Missing build-tools in $SDK/build-tools: install 'build-tools;34.0.0'"; exit 1; }
OUT=build
rm -rf "$OUT"; mkdir -p "$OUT/classes"

"$BT/aapt2$EXE" link -o "$OUT/base.apk" -I "$JAR" --manifest AndroidManifest.xml \
  --min-sdk-version 21 --target-sdk-version 22
javac -encoding UTF-8 -source 8 -target 8 -Xlint:-options -bootclasspath "$JAR" -d "$OUT/classes" src/com/homix/bridge/*.java
"$BT/d8$BAT" --min-api 21 --lib "$JAR" --output "$OUT" $(find "$OUT/classes" -name '*.class')

# add classes.dex to the base apk
cp "$OUT/base.apk" "$OUT/unsigned.apk"
( cd "$OUT" && jar uf unsigned.apk classes.dex )
"$BT/zipalign$EXE" -f 4 "$OUT/unsigned.apk" "$OUT/aligned.apk"

# Local debug key (not versioned). The Homix APK has no signature-level privileges; keep your own key for updates.
KS=homix-debug.keystore
if [ ! -f "$KS" ]; then
  keytool -genkeypair -keystore "$KS" -storepass android -keypass android -alias homix \
    -dname "CN=Homix Bridge" -keyalg RSA -keysize 2048 -validity 10000
fi
"$BT/apksigner$BAT" sign --ks "$KS" --ks-pass pass:android --key-pass pass:android \
  --v1-signing-enabled true --v2-signing-enabled true --out "$OUT/HomixBridge.apk" "$OUT/aligned.apk"
"$BT/apksigner$BAT" verify "$OUT/HomixBridge.apk" && ls -l "$OUT/HomixBridge.apk"
