#!/usr/bin/env bash
# Build a clearly labeled Android sideload/test APK with bundled TinyLlama and llama.cpp JNI.
# This script does not generate or manage a private release-signing key.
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
DEBUG_KEYSTORE="${DEBUG_KEYSTORE:-$ROOT/debug.keystore}"
DEBUG_KEYSTORE_PASSWORD="${DEBUG_KEYSTORE_PASSWORD:-android}"
DEBUG_KEY_ALIAS="${DEBUG_KEY_ALIAS:-androiddebugkey}"
SOURCE_VERSION_CODE=$(sed -n 's/.*android:versionCode="\([0-9][0-9]*\)".*/\1/p' app/src/main/AndroidManifest.xml | head -1)
SOURCE_VERSION_NAME=$(sed -n 's/.*android:versionName="\([^"]*\)".*/\1/p' app/src/main/AndroidManifest.xml | head -1)
[ -n "$SOURCE_VERSION_CODE" ] && [ -n "$SOURCE_VERSION_NAME" ] || {
  echo "Could not read package version metadata from the Android manifest." >&2
  exit 1
}
TEST_VERSION_CODE=$((SOURCE_VERSION_CODE + 1))
TEST_VERSION_NAME="${SOURCE_VERSION_NAME}-test"

for f in "$JAR" "$BT/aapt2" "$BT/d8" "$BT/zipalign" "$BT/apksigner" \
         "$NDK/build/cmake/android.toolchain.cmake" "$CMAKE"; do
  [ -f "$f" ] || { echo "Missing Android build component: $f" >&2; exit 1; }
done
for tool in javac zip sha256sum unzip stat mktemp cmp; do
  command -v "$tool" >/dev/null || { echo "Missing required tool: $tool" >&2; exit 1; }
done
[ -f "$MODEL_PATH" ] || { echo "Missing bundled model: $MODEL_PATH" >&2; exit 1; }
[ -f "$NOTICE_PATH" ] || { echo "Missing third-party notice asset: $NOTICE_PATH" >&2; exit 1; }
[ "$(stat -c %s "$MODEL_PATH")" -eq "$MODEL_BYTES" ] || { echo "Model file size does not match expected TinyLlama release." >&2; exit 1; }
echo "$MODEL_SHA256  $MODEL_PATH" | sha256sum --check
[ -f "$DEBUG_KEYSTORE" ] || {
  echo "Existing debug/test keystore not found at $DEBUG_KEYSTORE; refusing to generate a signing key." >&2
  exit 1
}

# Keep every build output isolated. The previous build directory and APK remain untouched until all checks pass.
WORK="$(mktemp -d "$ROOT/.android-test-build.XXXXXX")"
trap 'rm -rf "$WORK"' EXIT
mkdir -p "$WORK/classes" "$WORK/dex" "$WORK/native" "$WORK/package"

# Compile Java to DEX.
find app/src/main/java -name '*.java' -print > "$WORK/sources.txt"
javac -source 17 -target 17 -cp "$JAR" -d "$WORK/classes" @"$WORK/sources.txt"
"$BT/d8" --lib "$JAR" --min-api 24 --output "$WORK/dex" $(find "$WORK/classes" -name '*.class')

# Build CPU inference libraries for supported 64-bit Android phones and x86_64 emulators.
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

# Package the model uncompressed so first-use copy remains reliable for the real model asset.
sed -E -e "s/android:versionCode=\"[0-9]+\"/android:versionCode=\"$TEST_VERSION_CODE\"/" \
    -e "s/android:versionName=\"[^\"]+\"/android:versionName=\"$TEST_VERSION_NAME\"/" \
    -e 's/android:label="MA-RL Agent Hub"/android:label="MA-RL Agent Hub (TEST)"/' \
    app/src/main/AndroidManifest.xml > "$WORK/AndroidManifest-test.xml"
"$BT/aapt2" link -o "$WORK/unsigned.apk" -I "$JAR" \
  --manifest "$WORK/AndroidManifest-test.xml" \
  --min-sdk-version 24 --target-sdk-version 34 \
  --no-compress-regex 'gguf$'
(cd "$WORK/dex" && zip -q "$WORK/unsigned.apk" classes.dex)
for ABI in arm64-v8a x86_64; do
  mkdir -p "$WORK/package/lib/$ABI"
  cp "$WORK/native/$ABI/libllama_jni.so" "$WORK/package/lib/$ABI/"
  (cd "$WORK/package" && zip -0 -q "$WORK/unsigned.apk" "lib/$ABI/libllama_jni.so")
done
(cd app/src/main && zip -0 -q "$WORK/unsigned.apk" \
  "assets/$MODEL_ASSET" \
  assets/licenses/Apache-2.0.txt \
  assets/licenses/llama.cpp-MIT.txt \
  assets/licenses/THIRD_PARTY_NOTICES.txt)

"$BT/zipalign" -f 4 "$WORK/unsigned.apk" "$WORK/aligned.apk"
"$BT/apksigner" sign --v4-signing-enabled false \
  --ks "$DEBUG_KEYSTORE" --ks-pass "pass:$DEBUG_KEYSTORE_PASSWORD" \
  --key-pass "pass:$DEBUG_KEYSTORE_PASSWORD" --ks-key-alias "$DEBUG_KEY_ALIAS" \
  --out "$WORK/agent-codebase.apk" "$WORK/aligned.apk"
"$BT/apksigner" verify --verbose "$WORK/agent-codebase.apk"

# Verify the model and security-sensitive package metadata in the final signed APK.
APK_MODEL_SHA=$(unzip -p "$WORK/agent-codebase.apk" "assets/$MODEL_ASSET" | sha256sum | awk '{print $1}')
[ "$APK_MODEL_SHA" = "$MODEL_SHA256" ] || { echo "Embedded model checksum mismatch." >&2; exit 1; }
for LICENSE_ENTRY in assets/licenses/Apache-2.0.txt assets/licenses/llama.cpp-MIT.txt assets/licenses/THIRD_PARTY_NOTICES.txt; do
  unzip -Z1 "$WORK/agent-codebase.apk" | grep -Fxq "$LICENSE_ENTRY" || {
    echo "Missing packaged license/notice asset: $LICENSE_ENTRY" >&2; exit 1;
  }
done
unzip -p "$WORK/agent-codebase.apk" assets/licenses/THIRD_PARTY_NOTICES.txt | cmp - "$NOTICE_PATH" || {
  echo "Packaged third-party notice differs from the reviewed source asset." >&2; exit 1;
}
if unzip -Z1 "$WORK/agent-codebase.apk" | grep -q 'size-reserve.bin'; then
  echo "Unexpected inert size padding remains in APK." >&2
  exit 1
fi
BADGING=$("$BT/aapt2" dump badging "$WORK/agent-codebase.apk")
printf '%s\n' "$BADGING" | grep -q "package: name='com.agentcodebase.app' versionCode='${TEST_VERSION_CODE}' versionName='${TEST_VERSION_NAME}'" || {
  echo "Unexpected package name/version in APK." >&2; exit 1;
}
printf '%s\n' "$BADGING" | grep -q "application: label='MA-RL Agent Hub (TEST)'" || {
  echo "APK is not visibly labeled as a test build." >&2; exit 1;
}
PERMISSIONS=$("$BT/aapt2" dump permissions "$WORK/agent-codebase.apk")
if ! printf '%s\n' "$PERMISSIONS" | grep -q 'android.permission.ACCESS_NETWORK_STATE'; then
  echo "Required ACCESS_NETWORK_STATE permission is missing for Network tab diagnostics." >&2
  exit 1
fi
MANIFEST_XML=$("$BT/aapt2" dump xmltree --file AndroidManifest.xml "$WORK/agent-codebase.apk")
if ! printf '%s\n' "$MANIFEST_XML" | grep -Eq 'usesCleartextTraffic\([^)]*\)=false'; then
  echo "Cleartext HTTP is not explicitly disabled in the compiled Android manifest." >&2
  exit 1
fi
APK_BYTES=$(stat -c %s "$WORK/agent-codebase.apk")
if [ "$APK_BYTES" -lt 500000000 ]; then
  echo "APK is below 500 MB ($APK_BYTES bytes)." >&2
  exit 1
fi
"$BT/aapt2" dump badging "$WORK/agent-codebase.apk" | head -8 || true

# Copy to a sibling temp file, then atomically replace the previous deliverable after all checks pass.
NEXT_APK="$(mktemp "$ROOT/.agent-codebase.apk.XXXXXX")"
cp "$WORK/agent-codebase.apk" "$NEXT_APK"
mv -f "$NEXT_APK" "$ROOT/agent-codebase.apk"
rm -f "$ROOT/agent-codebase.apk.idsig"
rm -rf "$WORK"
echo "TEST/SIDELOAD APK built and verified: $ROOT/agent-codebase.apk ($APK_BYTES bytes; model SHA-256 $APK_MODEL_SHA)"
