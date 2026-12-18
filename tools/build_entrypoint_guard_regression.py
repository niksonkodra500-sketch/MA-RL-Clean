#!/usr/bin/env python3
"""Verify APK build entrypoints refuse by default without invoking a build."""
from __future__ import annotations

import os
import subprocess
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
SCRIPTS = (
    ROOT / "android-app/build_apk.sh",
    ROOT / "android-app/build_release_apk.sh",
)
GUARD = 'if [[ "${1:-}" != "--user-authorized-build" || "$#" -ne 1 ]]; then'
AUTHORIZATION_FLAG = "--user-authorized-build"


def require(condition: bool, message: str) -> None:
    if not condition:
        raise AssertionError(message)
    print("PASS:", message)


def main() -> int:
    with tempfile.TemporaryDirectory(prefix="ma-rl-build-entrypoint-guard-") as temp_dir:
        missing_sdk = str(Path(temp_dir) / "sdk-not-configured")
        env = os.environ.copy()
        env.pop("RELEASE_KEYSTORE_PASSWORD", None)
        env["ANDROID_SDK_ROOT"] = missing_sdk
        env["ANDROID_HOME"] = missing_sdk
        env["ANDROID_NDK_HOME"] = missing_sdk
        env["ANDROID_NDK_ROOT"] = missing_sdk
        env["TMPDIR"] = temp_dir

        android_root = ROOT / "android-app"
        vendored_root = android_root / "third_party"
        packaging_scripts = set()
        for candidate in android_root.rglob("*.sh"):
            if vendored_root in candidate.parents:
                continue
            source = candidate.read_text(encoding="utf-8")
            lowered = source.lower()
            if any(marker in lowered for marker in (
                    ".apk", "gradle", "assemble", "aapt2", "apksigner", "zipalign")):
                packaging_scripts.add(candidate)
        require(packaging_scripts == set(SCRIPTS),
                "all non-vendored Android shell scripts that reference APK packaging are the two guarded builders")

        for script in SCRIPTS:
            require(script.is_file(), f"{script.name} exists")
            source = script.read_text(encoding="utf-8")
            require(GUARD in source, f"{script.name} requires the explicit authorization flag")
            require(source.index(GUARD) < source.index('ROOT="$(cd'),
                    f"{script.name} checks authorization before path, SDK, or output setup")

            refusal_cases = (
                ((), "called without arguments"),
                (("--unexpected",), "called with an unknown argument"),
                ((AUTHORIZATION_FLAG, "extra"), "called with authorization plus extra arguments"),
            )
            for arguments, label in refusal_cases:
                result = subprocess.run(
                    ["bash", str(script), *arguments],
                    cwd=ROOT,
                    env=env,
                    stdout=subprocess.PIPE,
                    stderr=subprocess.PIPE,
                    text=True,
                    timeout=10,
                    check=False,
                )
                require(result.returncode == 64,
                        f"{script.name} refuses when {label}")
                require("APK build blocked:" in result.stderr and AUTHORIZATION_FLAG in result.stderr,
                        f"{script.name} explains the authorization requirement when {label}")

    print("APK build-entrypoint guard regression: malformed calls refused; no authorized build path was invoked.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
