#!/usr/bin/env python3
"""Verify source-level identity, native dependency trace, and notice packaging.

This intentionally does not configure/build CMake or build an APK. It verifies the
recorded v1.5.14 archive and library hashes plus ELF headers read-only; it cannot
establish a complete binary SBOM or final ELF dependency list for the current candidate.
"""
from __future__ import annotations

import hashlib
import json
import re
import subprocess
import sys
import zipfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
MANIFEST_PATH = ROOT / "PROVENANCE.json"


class VerificationError(RuntimeError):
    pass


def fail(message: str) -> None:
    raise VerificationError(message)


def sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as stream:
        for chunk in iter(lambda: stream.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def run_git(repo: Path, *args: str) -> str:
    try:
        result = subprocess.run(
            ["git", "-C", str(repo), *args],
            check=True,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            text=True,
        )
    except (OSError, subprocess.CalledProcessError) as exc:
        fail(f"git {' '.join(args)} failed in {repo}: {exc}")
    return result.stdout.strip()


def cmake_cache_set_matches(cmake: str, name: str, value: str) -> bool:
    pattern = rf"(?m)^\s*set\(\s*{re.escape(name)}\s+{re.escape(value)}\s+CACHE\s+BOOL\b"
    return re.search(pattern, cmake) is not None


DATASET_REVIEW_FAMILIES = (
    "SlimPajama / RedPajama",
    "StarCoderData / The Stack",
    "UltraChat / UltraChat 200k",
    "UltraFeedback / UltraFeedback Binarized",
    "OpenAssistant / oasst_top1_2023-08-25",
)


def verify_dataset_source_review(
    manifest: dict,
    open_evidence: list[str],
    research_note_text: str | None = None,
) -> None:
    model_evidence = manifest.get("model_training_data_evidence")
    if not isinstance(model_evidence, dict):
        fail("Model training-data evidence must include the publisher-source review")
    if model_evidence.get("independent_dataset_license_review_completed") is not False:
        fail("Publisher-source research must not be represented as independent legal clearance")

    review = model_evidence.get("publisher_source_review")
    if not isinstance(review, dict) or review.get("status") != "completed_for_public_source_signal_review":
        fail("Five-family publisher-source review status is missing or overstated")
    if review.get("families_reviewed") != list(DATASET_REVIEW_FAMILIES):
        fail("Publisher-source review must enumerate exactly the five reviewed dataset families")
    if review.get("independent_legal_clearance") is not False:
        fail("Publisher-source review must keep independent legal clearance unresolved")
    if review.get("actual_tinyllama_training_input_linkage") != "unresolved_without_run_records":
        fail("Publisher-source review must keep TinyLlama run-input linkage unresolved")

    dataset_notes = model_evidence.get("dataset_license_and_provenance_notes")
    if not isinstance(dataset_notes, list):
        fail("Dataset provenance notes must remain a five-family list")
    if [item.get("dataset") for item in dataset_notes if isinstance(item, dict)] != list(DATASET_REVIEW_FAMILIES):
        fail("Dataset provenance notes do not match the five reviewed families")
    for item in dataset_notes:
        if not isinstance(item, dict):
            fail("Dataset provenance note must be an object")
        sources = item.get("sources")
        if not isinstance(sources, list) or not sources or any(
            not isinstance(source, str) or not source.startswith("https://") for source in sources
        ):
            fail(f"Dataset provenance sources are missing or invalid for {item.get('dataset')}")
        if not isinstance(item.get("finding"), str) or not item["finding"].strip():
            fail(f"Dataset provenance finding is missing for {item.get('dataset')}")

    open_text = "\n".join(open_evidence).casefold()
    if "source-level provenance/license review" not in open_text or "remains open" not in open_text:
        fail("Exact-input source-level provenance/license review must remain an open gate")
    if "training-input linkage" not in open_text or "unresolved" not in open_text:
        fail("Exact TinyLlama training-input linkage must remain explicitly unresolved")

    if research_note_text is None:
        note_path = ROOT / manifest.get("model_data_research_note", "")
        if not note_path.is_file():
            fail(f"Model-data provenance research note is missing: {note_path}")
        research_note_text = note_path.read_text(encoding="utf-8")
    note = research_note_text.casefold()
    for heading in (
        "### slimpajama and redpajama",
        "### starcoderdata and the stack",
        "### ultrachat and ultrachat 200k",
        "### ultrafeedback and ultrafeedback binarized",
        "### openassistant",
    ):
        if heading not in note:
            fail(f"Model-data research note is missing reviewed family: {heading[4:]}")
    for phrase in (
        "not independent legal clearance",
        "does not claim that any particular public dataset snapshot",
        "actual training inputs",
    ):
        if phrase not in note:
            fail(f"Model-data research note omits required limitation: {phrase}")


def verify_historical_apk(trace: dict) -> bool:
    evidence = trace.get("historical_apk_observations", {})
    if evidence.get("release") != "v1.5.14":
        fail("Historical native binary evidence must be scoped to v1.5.14")
    if evidence.get("applies_to_current_source_candidate") is not False:
        fail("Historical v1.5.14 evidence must not be attributed to the current source candidate")

    apk_path = ROOT / evidence["artifact_path"]
    if not apk_path.is_file():
        if evidence.get("artifact_included_in_clean_source_repository") is False and evidence.get("artifact_exclusion_reason"):
            print("NOTE historical v1.5.14 APK is intentionally excluded; its recorded observations cannot be rechecked from this checkout")
            return False
        fail(f"Historical v1.5.14 APK is missing without an explicit repository-exclusion record: {apk_path}")
    actual_apk_sha = sha256(apk_path)
    if actual_apk_sha != evidence["artifact_sha256"]:
        fail(f"Historical v1.5.14 APK SHA-256 mismatch: expected {evidence['artifact_sha256']}, got {actual_apk_sha}")

    expected_libraries = {item["archive_path"]: item for item in evidence["native_libraries"]}
    try:
        with zipfile.ZipFile(apk_path) as archive:
            actual_libraries = {
                name for name in archive.namelist()
                if name.startswith("lib/") and name.endswith(".so")
            }
            if actual_libraries != set(expected_libraries):
                fail(
                    "Historical v1.5.14 native-library inventory mismatch: "
                    f"expected {sorted(expected_libraries)}, got {sorted(actual_libraries)}"
                )
            for archive_path, item in expected_libraries.items():
                data = archive.read(archive_path)
                actual_sha = hashlib.sha256(data).hexdigest()
                if actual_sha != item["sha256"]:
                    fail(f"Historical native-library SHA-256 mismatch for {archive_path}: {actual_sha}")
                if data[:4] != b"\x7fELF" or len(data) < 20:
                    fail(f"Historical native-library entry is not a valid ELF header: {archive_path}")
                elf_class = {1: "ELF32", 2: "ELF64"}.get(data[4])
                byte_order = {1: "little", 2: "big"}.get(data[5])
                if elf_class != item["elf_class"] or byte_order is None:
                    fail(f"Historical ELF class/encoding mismatch for {archive_path}")
                elf_type = int.from_bytes(data[16:18], byte_order)
                machine = int.from_bytes(data[18:20], byte_order)
                expected_machine = {
                    "AArch64": 183,
                    "Advanced Micro Devices X86-64": 62,
                }.get(item["machine"])
                if elf_type != 3 or machine != expected_machine:
                    fail(f"Historical ELF type/machine mismatch for {archive_path}")
    except zipfile.BadZipFile as exc:
        fail(f"Historical v1.5.14 APK is not a readable ZIP archive: {exc}")
    return True


def verify_native_trace(manifest: dict, runtime: dict, source: Path) -> None:
    trace_path = ROOT / manifest["native_dependency_trace"]
    if not trace_path.is_file():
        fail(f"Native dependency trace is missing: {trace_path}")
    trace = json.loads(trace_path.read_text(encoding="utf-8"))
    if trace.get("trace_kind") != "source-only-native-cmake-dependency-trace":
        fail("Native dependency trace is not labeled as source-only")
    if trace.get("complete_binary_sbom") is not False:
        fail("Native dependency trace must not claim to be a complete binary SBOM")
    if trace.get("apk_built_for_this_review") is not False:
        fail("Native dependency trace must record that no APK was built")
    if trace.get("historical_prior_release_binary_inspected") is not True:
        fail("Native dependency trace must record its separate historical v1.5.14 inspection")
    if trace.get("current_source_candidate_binary_inspected") is not False:
        fail("Native dependency trace must keep the current source candidate explicitly uninspected")
    historical_apk_verified = verify_historical_apk(trace)
    if trace["pinned_runtime"]["commit"] != runtime["commit"]:
        fail("Native dependency trace commit does not match the provenance manifest")
    if trace["pinned_runtime"]["tag"] != runtime["tag"]:
        fail("Native dependency trace tag does not match the provenance manifest")

    for relative_path in trace["source_evidence_files"]:
        path = ROOT / relative_path
        if not path.is_file():
            fail(f"Native dependency source evidence is missing: {path}")

    native_cmake = (ROOT / "native/CMakeLists.txt").read_text(encoding="utf-8")
    llama_root_cmake = (source / "CMakeLists.txt").read_text(encoding="utf-8")
    llama_src_cmake = (source / "src/CMakeLists.txt").read_text(encoding="utf-8")
    ggml_cmake = (source / "ggml/CMakeLists.txt").read_text(encoding="utf-8")
    ggml_src_cmake = (source / "ggml/src/CMakeLists.txt").read_text(encoding="utf-8")
    all_upstream_cmake = "\n".join((llama_root_cmake, llama_src_cmake, ggml_cmake, ggml_src_cmake))

    targets = {target["name"]: target for target in trace["targets"]}
    if set(targets) != {"llama_jni", "llama", "ggml"}:
        fail(f"Unexpected native target graph: {sorted(targets)}")
    expected_sources = {
        "llama_jni": ["native/llama_jni.cpp"],
        "llama": [
            "third_party/llama.cpp/src/llama.cpp",
            "third_party/llama.cpp/src/llama-vocab.cpp",
            "third_party/llama.cpp/src/llama-grammar.cpp",
            "third_party/llama.cpp/src/llama-sampling.cpp",
            "third_party/llama.cpp/src/unicode.cpp",
            "third_party/llama.cpp/src/unicode-data.cpp",
        ],
        "ggml": [
            "third_party/llama.cpp/ggml/src/ggml.c",
            "third_party/llama.cpp/ggml/src/ggml-alloc.c",
            "third_party/llama.cpp/ggml/src/ggml-backend.cpp",
            "third_party/llama.cpp/ggml/src/ggml-quants.c",
            "third_party/llama.cpp/ggml/src/ggml-aarch64.c",
        ],
    }
    for target_name, expected in expected_sources.items():
        target = targets[target_name]
        recorded = target.get("source_files", target.get("core_source_files"))
        if recorded != expected:
            fail(f"Native dependency trace source list mismatch for {target_name}: {recorded}")
        for relative_path in recorded:
            path = ROOT / relative_path
            if not path.is_file():
                fail(f"Native target source is missing: {path}")

    required_cmake_declarations = (
        (native_cmake, "add_library(llama_jni SHARED llama_jni.cpp)", "shared JNI target"),
        (native_cmake, "target_link_libraries(llama_jni PRIVATE llama android log)", "JNI direct link inputs"),
        (llama_src_cmake, "target_link_libraries(llama PUBLIC ggml)", "llama-to-ggml dependency"),
        (ggml_src_cmake, "Threads::Threads", "ggml thread dependency"),
        (ggml_src_cmake, "find_library(MATH_LIBRARY m)", "ggml math-library lookup"),
        (ggml_src_cmake, "list(APPEND GGML_EXTRA_LIBS_PRIVATE dl)", "Android dynamic-loader dependency"),
    )
    for text, needle, description in required_cmake_declarations:
        if needle not in text:
            fail(f"Pinned CMake graph no longer matches the trace: missing {description}")

    ggml_backend = (source / "ggml/src/ggml-backend.cpp").read_text(encoding="utf-8")
    llama_cpp = (source / "src/llama.cpp").read_text(encoding="utf-8")
    if re.search(r"\bggml_backend_t\s+ggml_backend_cpu_init\s*\(", ggml_backend) is None:
        fail("CPU backend implementation is not present in the traced ggml core source")
    if "ggml_backend_cpu_init()" not in llama_cpp:
        fail("llama.cpp no longer calls the traced CPU backend initializer")
    for source_name in ("ggml.c", "ggml-alloc.c", "ggml-backend.cpp", "ggml-quants.c", "ggml-aarch64.c"):
        if source_name not in ggml_src_cmake:
            fail(f"Pinned ggml target no longer declares core source {source_name}")
    for source_name in ("llama.cpp", "llama-vocab.cpp", "llama-grammar.cpp", "llama-sampling.cpp", "unicode.cpp", "unicode-data.cpp"):
        if source_name not in llama_src_cmake:
            fail(f"Pinned llama target no longer declares core source {source_name}")

    option_names = set(re.findall(r"(?m)^\s*option\(\s*([A-Za-z0-9_]+)", all_upstream_cmake))
    for flag, expected in runtime["build_configuration"].items():
        if flag not in option_names:
            fail(f"Manifest treats {flag} as an upstream option, but b4000 does not declare it")
        if not cmake_cache_set_matches(native_cmake, flag, expected):
            fail(f"Android native CMake configuration does not force {flag}={expected}")

    forced_off = trace["optional_backend_and_feature_options"]["verified_upstream_options_forced_off"]
    for flag in forced_off:
        if flag not in option_names:
            fail(f"Trace lists {flag} as an option, but pinned b4000 does not declare it")
        if runtime["build_configuration"].get(flag) != "OFF":
            fail(f"Trace says {flag} is disabled but the manifest does not record OFF")

    compatibility_names = trace["optional_backend_and_feature_options"]["source_gated_compatibility_variables_forced_off"]
    if set(compatibility_names) != set(runtime["compatibility_variables"]):
        fail("Trace and manifest compatibility-variable sets differ")
    for name in compatibility_names:
        if name in option_names:
            fail(f"Compatibility variable {name} is incorrectly classified as a non-option")
        if runtime["compatibility_variables"][name] != "OFF" or not cmake_cache_set_matches(native_cmake, name, "OFF"):
            fail(f"Compatibility variable {name} is not explicitly forced off")
    if "LLAMA_CANN" not in llama_root_cmake or "if (GGML_CANN)" not in ggml_src_cmake:
        fail("CANN compatibility-variable source gate changed; review the trace")

    if "GGML_OPENCL" in native_cmake or "GGML_OPENCL" in runtime["build_configuration"]:
        fail("Ineffective GGML_OPENCL setting is still represented as a native option")
    if "GGML_OPENCL" in all_upstream_cmake:
        fail("Pinned CMake now references GGML_OPENCL; review the previous ineffective-setting finding")

    for script_name in ("build_apk.sh", "build_release_apk.sh"):
        script = (ROOT / script_name).read_text(encoding="utf-8")
        for setting in (
            "ANDROID_PLATFORM=android-24",
            "ANDROID_STL=c++_static",
            "CMAKE_BUILD_TYPE=Release",
            "CMAKE_POSITION_INDEPENDENT_CODE=ON",
        ):
            if setting not in script:
                fail(f"{script_name} no longer declares native build input {setting}")
        for abi in ("arm64-v8a", "x86_64"):
            if abi not in script:
                fail(f"{script_name} no longer configures traced ABI {abi}")

    kompute = source / "ggml/src/kompute"
    kompute_commit = run_git(kompute, "rev-parse", "HEAD")
    expected_kompute = runtime["submodules"][0]["commit"]
    if kompute_commit != expected_kompute:
        fail(f"Kompute submodule mismatch: expected {expected_kompute}, got {kompute_commit}")
    if not cmake_cache_set_matches(native_cmake, "GGML_KOMPUTE", "OFF"):
        fail("Android native CMake configuration does not explicitly disable GGML_KOMPUTE")
    if "GGML_OPENCL" in native_cmake:
        fail("Ineffective OpenCL cache setting remains in native CMake")

    print("PASS native source trace: llama_jni -> llama -> ggml; CPU backend implementation and source files match pinned CMake")
    print("PASS native options: all recorded options exist in b4000 and backend/CPU feature values are forced as recorded")
    print(f"PASS disabled submodule: Kompute {kompute_commit}; not active in the Android target graph")
    if historical_apk_verified:
        print("PASS historical APK: v1.5.14 archive hash, native inventory, per-ABI ELF hashes and headers match; current candidate remains uninspected")
    else:
        print("NOTE historical APK observations are retained as prior evidence, but the excluded archive is unavailable for this checkout")


def verify_readiness_disclosures(manifest: dict) -> None:
    if manifest.get("apk_built_for_this_review") is not False:
        fail("Provenance manifest must explicitly state that this review did not build an APK")

    allowed_statuses = {
        "windows_job_object_source": {"mocked_regression_only", "native_validation_passed"},
        "windows_job_object_native": {"unverified", "verified"},
        "windows_os_sandbox": {"not_implemented", "implemented_unverified", "verified"},
        "windows_os_sandbox_source": {"not_implemented", "integrated"},
        "live_delegated_cgroup_enforcement": {
            "unverified_no_writable_host", "unverified", "verified",
        },
        "physical_android_device": {"unverified", "verified"},
        "current_candidate_binary_sbom": {"unbuilt", "built_attestation_open", "verified"},
    }
    statuses = manifest.get("readiness_validation")
    if not isinstance(statuses, dict) or set(statuses) != set(allowed_statuses):
        fail("Provenance manifest must enumerate every required readiness-validation status")
    for name, allowed in allowed_statuses.items():
        if statuses[name] not in allowed:
            fail(f"Unknown readiness-validation status for {name}: {statuses[name]!r}")

    native_job_verified = statuses["windows_job_object_native"] == "verified"
    native_job_evidence = statuses["windows_job_object_source"] == "native_validation_passed"
    if native_job_verified != native_job_evidence:
        fail("Native Windows Job Object status must match its evidence-source label")

    os_sandbox_unimplemented = statuses["windows_os_sandbox"] == "not_implemented"
    os_sandbox_source_unimplemented = statuses["windows_os_sandbox_source"] == "not_implemented"
    if os_sandbox_unimplemented != os_sandbox_source_unimplemented:
        fail("Windows OS-sandbox readiness must match the AppContainer source-integration status")
    if statuses["windows_os_sandbox_source"] == "integrated":
        backend_source = ROOT.parent / "windows_appcontainer.py"
        dispatcher_source = ROOT.parent / "execution_sandbox.py"
        if not backend_source.is_file():
            fail("Integrated Windows OS-sandbox status requires windows_appcontainer.py")
        if "class WindowsAppContainerBackend" not in backend_source.read_text(encoding="utf-8"):
            fail("Integrated Windows OS-sandbox source must define WindowsAppContainerBackend")
        if "WindowsAppContainerBackend" not in dispatcher_source.read_text(encoding="utf-8"):
            fail("Integrated Windows OS-sandbox source must be wired through execution_sandbox.py")

    evidence = manifest.get("open_evidence")
    if not isinstance(evidence, list) or any(not isinstance(item, str) for item in evidence):
        fail("Provenance manifest open_evidence must be a list of disclosure strings")
    joined = "\n".join(evidence).casefold()
    required_when_open = {
        "windows_job_object_native": ("verified", "native windows behavior"),
        "windows_os_sandbox": ("verified", "windows os-sandbox backend"),
        "live_delegated_cgroup_enforcement": ("verified", "live delegated-cgroup enforcement"),
        "physical_android_device": ("verified", "physical-device validation"),
        "current_candidate_binary_sbom": ("verified", "current source candidate"),
    }
    for name, (resolved_status, disclosure) in required_when_open.items():
        if statuses[name] != resolved_status and disclosure not in joined:
            fail(f"Open readiness gate {name} is not disclosed in open_evidence")
    verify_dataset_source_review(manifest, evidence)


def main() -> int:
    try:
        manifest = json.loads(MANIFEST_PATH.read_text(encoding="utf-8"))
        verify_readiness_disclosures(manifest)
        print("PASS readiness disclosures: native Windows, live cgroup, device, and current-candidate limits remain explicit")
        print("PASS dataset source review: five official-source families are recorded; independent clearance and run linkage remain unresolved")
        components = {item["id"]: item for item in manifest["components"]}
        model = components["tinyllama-q4-k-m-gguf"]
        runtime = components["llama-cpp"]

        model_path = ROOT / model["artifact_path"]
        if not model_path.is_file():
            fail(f"Bundled model is missing: {model_path}")
        actual_size = model_path.stat().st_size
        actual_sha = sha256(model_path)
        if actual_size != model["size_bytes"]:
            fail(f"Model size mismatch: expected {model['size_bytes']}, got {actual_size}")
        if actual_sha != model["sha256"]:
            fail(f"Model SHA-256 mismatch: expected {model['sha256']}, got {actual_sha}")
        print(f"PASS model bytes: {actual_size}; SHA-256 {actual_sha}")

        source = ROOT / runtime["source_path"]
        origin = run_git(source, "remote", "get-url", "origin")
        if origin != runtime["upstream_repository"]:
            fail(f"llama.cpp origin mismatch: expected {runtime['upstream_repository']}, got {origin}")
        head = run_git(source, "rev-parse", "HEAD")
        if head != runtime["commit"]:
            fail(f"llama.cpp HEAD mismatch: expected {runtime['commit']}, got {head}")
        tags = run_git(source, "tag", "--points-at", "HEAD").splitlines()
        if runtime["tag"] not in tags:
            fail(f"llama.cpp HEAD is not tagged {runtime['tag']}")
        dirty = run_git(source, "status", "--porcelain", "--untracked-files=all")
        if dirty:
            fail(f"llama.cpp checkout has local changes:\n{dirty}")
        print(f"PASS llama.cpp source: {origin} @ {head} ({runtime['tag']}); clean checkout")

        upstream_license = source / "LICENSE"
        bundled_license = ROOT / runtime["license_asset_path"]
        if not upstream_license.is_file() or not bundled_license.is_file():
            fail("llama.cpp source or bundled MIT license file is missing")
        expected_license_sha = runtime["license_sha256"]
        upstream_sha = sha256(upstream_license)
        bundled_sha = sha256(bundled_license)
        if upstream_sha != expected_license_sha or bundled_sha != expected_license_sha:
            fail(
                "llama.cpp MIT license SHA-256 mismatch: "
                f"expected {expected_license_sha}; source {upstream_sha}; bundled {bundled_sha}"
            )
        if upstream_license.read_bytes() != bundled_license.read_bytes():
            fail("bundled llama.cpp MIT license differs from the vendored source LICENSE")
        print(f"PASS llama.cpp license copy: byte-identical; SHA-256 {bundled_sha}")

        verify_native_trace(manifest, runtime, source)

        notice_path = ROOT / manifest["notice_asset"]
        if not notice_path.is_file() or notice_path.stat().st_size == 0:
            fail(f"Third-party notice asset is missing or empty: {notice_path}")
        notice = notice_path.read_text(encoding="utf-8")
        required_notice_text = (
            "TinyLlama-1.1B-Chat-v1.0",
            "TheBloke/TinyLlama-1.1B-Chat-v1.0-GGUF",
            model["sha256"],
            "llama.cpp",
            runtime["commit"],
            "Apache License 2.0",
            "MIT",
        )
        for text in required_notice_text:
            if text not in notice:
                fail(f"Third-party notice is missing required provenance text: {text}")

        for script_name in ("build_apk.sh", "build_release_apk.sh"):
            script_path = ROOT / script_name
            script = script_path.read_text(encoding="utf-8")
            if "assets/licenses/THIRD_PARTY_NOTICES.txt" not in script:
                fail(f"{script_name} does not package the third-party notice asset")
            if "cmp -" not in script:
                fail(f"{script_name} does not compare the packaged notice against its source")
            if "unzip -p" not in script:
                fail(f"{script_name} has no packaged-asset verification step")
        print("PASS notice asset: populated; both manual packaging scripts include and verify it")
        print("NOTE no APK was built; v1.5.14 evidence is historical, and current-candidate ELF/package SBOM mapping remains open")
        return 0
    except (KeyError, OSError, json.JSONDecodeError, VerificationError) as exc:
        print(f"FAIL Android provenance verification: {exc}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
