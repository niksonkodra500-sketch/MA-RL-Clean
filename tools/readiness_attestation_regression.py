#!/usr/bin/env python3
"""Negative tests for the source-only readiness attestation."""
from __future__ import annotations

import copy
import json
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

from readiness_attestation import AttestationError, build_report, run_source_only_regressions

ROOT = Path(__file__).resolve().parents[1]
MANIFEST = json.loads((ROOT / "android-app/PROVENANCE.json").read_text(encoding="utf-8"))
TRACE = json.loads((ROOT / "android-app/NATIVE_DEPENDENCY_TRACE.json").read_text(encoding="utf-8"))
AUDIT = (ROOT / "android-app/READINESS_GATE_AUDIT.md").read_text(encoding="utf-8")
DOCUMENTS = {
    name: (ROOT / name).read_text(encoding="utf-8")
    for name in ("README.md", "CODEBASE.md", "android-app/README.md")
}


def expect_rejected(label: str, *, manifest=None, trace=None, documents=None,
                    audit_text=None, candidate_apk_exists: bool = False) -> None:
    try:
        build_report(
            ROOT,
            manifest=manifest if manifest is not None else copy.deepcopy(MANIFEST),
            trace=trace if trace is not None else copy.deepcopy(TRACE),
            documents=documents if documents is not None else dict(DOCUMENTS),
            audit_text=audit_text if audit_text is not None else AUDIT,
            candidate_apk_exists=candidate_apk_exists,
        )
    except AttestationError:
        print(f"PASS {label}")
        return
    raise AssertionError(f"readiness attestation accepted invalid state: {label}")


baseline = build_report(ROOT, documents=DOCUMENTS)
assert baseline["source_consistency"] == "PASS"
assert baseline["release_readiness"] == "NOT_READY"
assert baseline["apk_built_or_packaged_by_this_tool"] is False
assert len(baseline["pending_gates"]) == 14
print("PASS baseline reports source consistency separately from unresolved release gates")

missing_row = next(line for line in AUDIT.splitlines() if line.startswith("| **gate_07 "))
missing_gate_audit = "\n".join(line for line in AUDIT.splitlines() if line != missing_row) + "\n"
expect_rejected("readiness audit cannot omit an open gate row", audit_text=missing_gate_audit)

duplicate_gate_audit = AUDIT.replace("| **gate_06 —", "| **gate_07 —", 1)
expect_rejected("readiness audit cannot duplicate or skip a gate ID", audit_text=duplicate_gate_audit)

renumbered_gate_audit = AUDIT.replace("| **gate_06 —", "| **gate_99 —", 1)
expect_rejected("readiness audit cannot contain an unknown gate ID", audit_text=renumbered_gate_audit)

closed_category_audit = AUDIT.replace("| **Unimplemented** |", "| **Verified** |", 1)
expect_rejected("readiness audit cannot mark an open gate category as verified", audit_text=closed_category_audit)

ready_header_audit = AUDIT.replace(
    "**Overall status: NOT_READY.** All 14 audited gates remain open.",
    "**Overall status: READY.** All 14 audited gates remain open.",
    1,
)
expect_rejected("readiness audit must retain its top-level NOT_READY disclosure", audit_text=ready_header_audit)

closed_status_manifest = copy.deepcopy(MANIFEST)
closed_status_manifest["readiness_validation"]["windows_job_object_source"] = "native_validation_passed"
closed_status_manifest["readiness_validation"]["windows_job_object_native"] = "verified"
expect_rejected(
    "a gate cannot be promoted while the authoritative audit still marks all gates open",
    manifest=closed_status_manifest,
)

bad_manifest = copy.deepcopy(MANIFEST)
bad_manifest["apk_built_for_this_review"] = True
expect_rejected("manifest cannot claim an APK was built", manifest=bad_manifest)

bad_trace = copy.deepcopy(TRACE)
bad_trace["current_source_candidate_binary_inspected"] = True
expect_rejected("historical/source-only trace cannot claim current binary inspection", trace=bad_trace)

bad_manifest = copy.deepcopy(MANIFEST)
bad_manifest["open_evidence"] = [
    item for item in bad_manifest["open_evidence"] if "live delegated-cgroup" not in item
]
expect_rejected("live cgroup limitation cannot be removed while status is unverified", manifest=bad_manifest)

bad_documents = dict(DOCUMENTS)
bad_documents["android-app/README.md"] = bad_documents["android-app/README.md"].replace(
    "native Windows cleanup validation", "Windows behavior"
)
expect_rejected("readiness docs must retain native Windows validation status", documents=bad_documents)

expect_rejected(
    "a candidate APK cannot coexist with an unbuilt manifest",
    candidate_apk_exists=True,
)

with patch(
    "readiness_attestation.subprocess.run",
    return_value=SimpleNamespace(returncode=0, stdout="source test passed\n"),
) as mocked_run:
    results = run_source_only_regressions(ROOT)
    expected_suite_commands = [
        "bash android-app/tools/run_owned_transfer_tests.sh",
        "python3 android-app/tools/verify_android_qa_patch.py",
        "python3 android-app/tools/verify_android_provenance.py",
        "python3 android-app/tools/android_provenance_regression.py",
        "python3 tools/build_entrypoint_guard_regression.py",
        "python3 tools/ai_usage_gate_regression.py",
        "python3 tools/certificate_pin_regression.py",
        "python3 tools/tls_san_regression.py",
        "python3 tools/agent_hub_api_characterization.py",
        "python3 agent_codebase.py check",
        "python3 tools/sandbox_regression.py",
        "python3 tools/executioner_regression.py",
        "python3 tools/executioner_online_regression.py",
        "python3 tools/cgroup_limits_regression.py",
        "python3 tools/server_resource_regression.py",
        "python3 tools/windows_job_process_regression.py",
        "python3 tools/windows_appcontainer_transaction_regression.py",
    ]
    assert [item["command"] for item in results] == expected_suite_commands
    assert len(results) == 17 and all(item["status"] == "PASS" for item in results)
    assert mocked_run.call_count == 17
    assert results[-2]["command"] == "python3 tools/windows_job_process_regression.py"
    assert results[-1]["command"] == "python3 tools/windows_appcontainer_transaction_regression.py"
    forbidden_build_tokens = ("apk", "gradle", "assemble", "bundletool", "adb", "install")
    assert all(not any(token in item["command"].casefold() for token in forbidden_build_tokens)
               for item in results)
print("PASS all 17 readiness suites invoke no APK build, package, or install command")

with patch(
    "readiness_attestation.subprocess.run",
    return_value=SimpleNamespace(returncode=1, stdout="fixture failure\n"),
):
    try:
        run_source_only_regressions(ROOT)
    except AttestationError:
        print("PASS a failed source suite blocks a passing readiness attestation")
    else:
        raise AssertionError("readiness attestation accepted a failed source suite")

print("Readiness attestation regression: all checks passed.")
