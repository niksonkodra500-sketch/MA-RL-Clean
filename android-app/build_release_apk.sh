#!/usr/bin/env bash
# Build the signed MA-RL v1.5.15 candidate while preserving the established release identity.
set -euo pipefail
if [[ "${1:-}" != "--user-authorized-build" || "$#" -ne 1 ]]; then
  echo "APK build blocked: after readiness is confirmed or the no-build restriction is explicitly lifted, rerun with: $0 --user-authorized-build" >&2
  exit 64
fi
ROOT="$(cd "$(dirname "$0")" && pwd)"
cd "$ROOT"
SDK="${ANDROID_SDK_ROOT:-${ANDROID_HOME:-}}"
if [[ -z "$SDK" ]]; then
  echo "Set ANDROID_SDK_ROOT or ANDROID_HOME to an Android SDK installation." >&2
  exit 1
fi
JAR="$SDK/platforms/android-34/android.jar"
BT="$SDK/build-tools/34.0.0"
NDK="${ANDROID_NDK_HOME:-${ANDROID_NDK_ROOT:-$SDK/ndk/27.2.12479018}}"
CMAKE="$SDK/cmake/3.22.1/bin/cmake"
MODEL_ASSET="tinyllama-1.1b-chat-v1.0.Q4_K_M.gguf"
MODEL_PATH="app/src/main/assets/$MODEL_ASSET"
NOTICE_PATH="app/src/main/assets/licenses/THIRD_PARTY_NOTICES.txt"
MODEL_BYTES=668788096
MODEL_SHA256=9fecc3b3cd76bba89d504f29b616eedf7da85b96540e490ca5824d3f7d2776a0
RELEASE_KEYSTORE="${RELEASE_KEYSTORE:-}"
: "${RELEASE_KEYSTORE:?Set RELEASE_KEYSTORE to the private release-keystore path.}"
RELEASE_KEY_ALIAS="${RELEASE_KEY_ALIAS:-ma-rl-release}"
RELEASE_VERSION="1.5.15"
RELEASE_CODE="21"
EXPECTED_CERT_SHA256="46d4a1dbe93fc2b1d7dbc4c3d586fd1d9305b3de1cefc07c412cbc776428ab4d"

: "${RELEASE_KEYSTORE_PASSWORD:?Set RELEASE_KEYSTORE_PASSWORD from the saved MA-RL release signing credential.}"
for f in "$JAR" "$BT/aapt2" "$BT/d8" "$BT/zipalign" "$BT/apksigner" \
         "$NDK/build/cmake/android.toolchain.cmake" "$CMAKE"; do
  [ -f "$f" ] || { echo "Missing Android build component: $f" >&2; exit 1; }
done
for tool in javac zip sha256sum unzip stat mktemp sed keytool awk cmp; do
  command -v "$tool" >/dev/null || { echo "Missing required tool: $tool" >&2; exit 1; }
done
[ -f "$MODEL_PATH" ] || { echo "Missing bundled model: $MODEL_PATH" >&2; exit 1; }
[ -f "$NOTICE_PATH" ] || { echo "Missing third-party notice asset: $NOTICE_PATH" >&2; exit 1; }
[ "$(stat -c %s "$MODEL_PATH")" -eq "$MODEL_BYTES" ] || { echo "Model file size does not match expected TinyLlama release." >&2; exit 1; }
echo "$MODEL_SHA256  $MODEL_PATH" | sha256sum --check
[ -f "$RELEASE_KEYSTORE" ] || { echo "Existing release keystore is unavailable; refusing to create or substitute a signing key." >&2; exit 1; }
keytool -list -keystore "$RELEASE_KEYSTORE" -storepass:env RELEASE_KEYSTORE_PASSWORD \
  -alias "$RELEASE_KEY_ALIAS" >/dev/null 2>&1 || { echo "Release alias is unavailable in the configured keystore." >&2; exit 1; }

WORK="$(mktemp -d "$ROOT/.android-release-build.XXXXXX")"
trap 'rm -rf "$WORK"' EXIT
mkdir -p "$WORK/classes" "$WORK/dex" "$WORK/native" "$WORK/package"

find app/src/main/java -name '*.java' -print > "$WORK/sources.txt"
javac -source 17 -target 17 -cp "$JAR" -d "$WORK/classes" @"$WORK/sources.txt"
"$BT/d8" --lib "$JAR" --min-api 24 --output "$WORK/dex" $(find "$WORK/classes" -name '*.class')

for ABI in arm64-v8a x86_64; do
  echo "Building llama.cpp JNI for $ABI"
  "$CMAKE" -S native -B "$WORK/native/$ABI" \
    -DCMAKE_TOOLCHAIN_FILE="$NDK/build/cmake/android.toolchain.cmake" \
    -DANDROID_ABI="$ABI" -DANDROID_PLATFORM=android-24 -DANDROID_STL=c++_static \
    -DLLAMA_SOURCE_DIR="$ROOT/third_party/llama.cpp" -DCMAKE_BUILD_TYPE=Release \
    -DCMAKE_POSITION_INDEPENDENT_CODE=ON
  "$CMAKE" --build "$WORK/native/$ABI" --target llama_jni --parallel "${BUILD_JOBS:-4}"
  [ -s "$WORK/native/$ABI/libllama_jni.so" ] || { echo "Native runtime missing for $ABI" >&2; exit 1; }
done

"$BT/aapt2" link -o "$WORK/unsigned.apk" -I "$JAR" \
  --manifest app/src/main/AndroidManifest.xml \
  --min-sdk-version 24 --target-sdk-version 34 \
  --no-compress-regex 'gguf$'
(cd "$WORK/dex" && zip -q "$WORK/unsigned.apk" classes.dex)
for ABI in arm64-v8a x86_64; do
  mkdir -p "$WORK/package/lib/$ABI"
  cp "$WORK/native/$ABI/libllama_jni.so" "$WORK/package/lib/$ABI/"
  (cd "$WORK/package" && zip -0 -q "$WORK/unsigned.apk" "lib/$ABI/libllama_jni.so")
done
(cd app/src/main && zip -0 -q "$WORK/unsigned.apk" \
  "assets/$MODEL_ASSET" assets/licenses/Apache-2.0.txt assets/licenses/llama.cpp-MIT.txt \
  assets/licenses/THIRD_PARTY_NOTICES.txt)

"$BT/zipalign" -f 4 "$WORK/unsigned.apk" "$WORK/aligned.apk"
"$BT/apksigner" sign --v4-signing-enabled false \
  --ks "$RELEASE_KEYSTORE" --ks-pass env:RELEASE_KEYSTORE_PASSWORD \
  --key-pass env:RELEASE_KEYSTORE_PASSWORD --ks-key-alias "$RELEASE_KEY_ALIAS" \
  --out "$WORK/MA-RL-Agent-Hub-v${RELEASE_VERSION}.apk" "$WORK/aligned.apk"
APK="$WORK/MA-RL-Agent-Hub-v${RELEASE_VERSION}.apk"
"$BT/apksigner" verify --verbose "$APK"
"$BT/zipalign" -c -v 4 "$APK"
ACTUAL_CERT_SHA256=$("$BT/apksigner" verify --print-certs "$APK" \
  | awk '/Signer #1 certificate SHA-256 digest:/ {print tolower($NF); exit}')
[ "$ACTUAL_CERT_SHA256" = "$EXPECTED_CERT_SHA256" ] || {
  echo "Release signer mismatch; refusing to publish an update-incompatible APK." >&2
  exit 1
}
APK_MODEL_SHA=$(unzip -p "$APK" "assets/$MODEL_ASSET" | sha256sum | awk '{print $1}')
[ "$APK_MODEL_SHA" = "$MODEL_SHA256" ] || { echo "Embedded model checksum mismatch." >&2; exit 1; }
for LICENSE_ENTRY in assets/licenses/Apache-2.0.txt assets/licenses/llama.cpp-MIT.txt assets/licenses/THIRD_PARTY_NOTICES.txt; do
  unzip -Z1 "$APK" | grep -Fxq "$LICENSE_ENTRY" || {
    echo "Missing packaged license/notice asset: $LICENSE_ENTRY" >&2; exit 1;
  }
done
unzip -p "$APK" assets/licenses/THIRD_PARTY_NOTICES.txt | cmp - "$NOTICE_PATH" || {
  echo "Packaged third-party notice differs from the reviewed source asset." >&2; exit 1;
}
if unzip -Z1 "$APK" | grep -q 'size-reserve.bin'; then
  echo "Unexpected inert size padding remains in APK." >&2
  exit 1
fi
BADGING=$("$BT/aapt2" dump badging "$APK")
printf '%s\n' "$BADGING" | grep -q "package: name='com.agentcodebase.app' versionCode='${RELEASE_CODE}' versionName='${RELEASE_VERSION}'" || {
  echo "Unexpected package/version metadata in release APK." >&2; exit 1;
}
printf '%s\n' "$BADGING" | grep -q "application: label='MA-RL Agent Hub'" || {
  echo "Unexpected app label in release APK." >&2; exit 1;
}
PERMISSIONS=$("$BT/aapt2" dump permissions "$APK")
if ! printf '%s\n' "$PERMISSIONS" | grep -q 'android.permission.ACCESS_NETWORK_STATE'; then
  echo "Required ACCESS_NETWORK_STATE permission is missing for Network tab diagnostics." >&2
  exit 1
fi
for REQUIRED_PERMISSION in android.permission.ACCESS_WIFI_STATE android.permission.RECORD_AUDIO; do
  printf '%s\n' "$PERMISSIONS" | grep -q "$REQUIRED_PERMISSION" || {
    echo "Required permission is missing: $REQUIRED_PERMISSION" >&2; exit 1;
  }
done
if printf '%s\n' "$PERMISSIONS" | grep -Eq 'android.permission.(ACCESS_FINE_LOCATION|ACCESS_COARSE_LOCATION|ACCESS_BACKGROUND_LOCATION|NEARBY_WIFI_DEVICES|READ_EXTERNAL_STORAGE|WRITE_EXTERNAL_STORAGE)'; then
  echo "Unexpected location, nearby-device, or shared-storage permission in release APK." >&2
  exit 1
fi
MANIFEST_XML=$("$BT/aapt2" dump xmltree --file AndroidManifest.xml "$APK")
if ! printf '%s\n' "$MANIFEST_XML" | grep -Eq 'usesCleartextTraffic\([^)]*\)=false'; then
  echo "Cleartext HTTP is not explicitly disabled in the compiled release manifest." >&2
  exit 1
fi
APK_BYTES=$(stat -c %s "$APK")
if [ "$APK_BYTES" -lt 500000000 ]; then
  echo "Release APK is below 500 MB ($APK_BYTES bytes)." >&2
  exit 1
fi
for REQUIRED in "assets/$MODEL_ASSET" assets/licenses/Apache-2.0.txt \
  assets/licenses/llama.cpp-MIT.txt assets/licenses/THIRD_PARTY_NOTICES.txt \
  "lib/arm64-v8a/libllama_jni.so" "lib/x86_64/libllama_jni.so"; do
  unzip -Z1 "$APK" | grep -Fxq "$REQUIRED" || { echo "Missing APK entry: $REQUIRED" >&2; exit 1; }
done

DEST_DIR="$ROOT/releases/v${RELEASE_VERSION}"
mkdir -p "$DEST_DIR"
DEST_APK="$DEST_DIR/MA-RL-Agent-Hub-v${RELEASE_VERSION}.apk"
NEXT_APK="$(mktemp "$DEST_DIR/.release-apk.XXXXXX")"
cp "$APK" "$NEXT_APK"
mv -f "$NEXT_APK" "$DEST_APK"
(cd "$DEST_DIR" && sha256sum "$(basename "$DEST_APK")" > SHA256SUMS.tmp && mv SHA256SUMS.tmp SHA256SUMS)
rm -f "$DEST_APK.idsig"
echo "Verified release APK: $DEST_APK ($APK_BYTES bytes; model SHA-256 $APK_MODEL_SHA; signer $ACTUAL_CERT_SHA256)"
