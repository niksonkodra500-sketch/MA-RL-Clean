#!/usr/bin/env python3
"""Regression checks for explicit MA-RL provenance/readiness disclosures."""
from __future__ import annotations

import copy
import json
import tempfile
from pathlib import Path

import verify_android_provenance as verifier


def expect_rejected(label: str, mutate) -> None:
    candidate = copy.deepcopy(MANIFEST)
    mutate(candidate)
    try:
        verifier.verify_readiness_disclosures(candidate)
    except verifier.VerificationError:
        print(f"PASS {label}")
        return
    raise AssertionError(f"readiness verifier accepted invalid state: {label}")


MANIFEST = json.loads(verifier.MANIFEST_PATH.read_text(encoding="utf-8"))
verifier.verify_readiness_disclosures(MANIFEST)
print("PASS current readiness status and open-gate disclosures are structurally valid")

TRACE = json.loads((verifier.ROOT / "NATIVE_DEPENDENCY_TRACE.json").read_text(encoding="utf-8"))
with tempfile.TemporaryDirectory(prefix="ma-rl-provenance-test-") as temporary:
    original_root = verifier.ROOT
    verifier.ROOT = Path(temporary)
    try:
        excluded_trace = copy.deepcopy(TRACE)
        if verifier.verify_historical_apk(excluded_trace) is not False:
            raise AssertionError("explicitly excluded historical APK was reported as verified")
        print("PASS missing v1.5.14 archive is accepted only with an explicit source-repository exclusion record")
        unrecorded_trace = copy.deepcopy(TRACE)
        unrecorded_trace["historical_apk_observations"].pop("artifact_included_in_clean_source_repository", None)
        try:
            verifier.verify_historical_apk(unrecorded_trace)
        except verifier.VerificationError:
            print("PASS missing historical APK without an exclusion record remains a verification failure")
        else:
            raise AssertionError("missing historical APK without exclusion record was accepted")
    finally:
        verifier.ROOT = original_root

def expect_dataset_note_rejected(label: str, note_text: str) -> None:
    try:
        verifier.verify_dataset_source_review(MANIFEST, MANIFEST["open_evidence"], note_text)
    except verifier.VerificationError:
        print(f"PASS {label}")
        return
    raise AssertionError(f"dataset provenance verifier accepted invalid note: {label}")


expect_rejected(
    "publisher-source review cannot claim independent legal clearance",
    lambda data: data["model_training_data_evidence"]["publisher_source_review"].__setitem__(
        "independent_legal_clearance", True
    ),
)
expect_rejected(
    "TinyLlama dataset linkage must remain unresolved without run records",
    lambda data: data["model_training_data_evidence"]["publisher_source_review"].__setitem__(
        "actual_tinyllama_training_input_linkage", "verified"
    ),
)
expect_rejected(
    "the publisher-source review must retain all five dataset families",
    lambda data: data["model_training_data_evidence"]["publisher_source_review"]["families_reviewed"].pop(),
)
dataset_note = (verifier.ROOT / MANIFEST["model_data_research_note"]).read_text(encoding="utf-8")
expect_dataset_note_rejected(
    "research note cannot claim exact public snapshots were TinyLlama inputs",
    dataset_note.replace(
        "does not claim that any particular public dataset snapshot",
        "claims that any particular public dataset snapshot",
        1,
    ),
)

expect_rejected(
    "missing readiness status table is rejected",
    lambda data: data.pop("readiness_validation"),
)
expect_rejected(
    "unknown readiness status is rejected",
    lambda data: data["readiness_validation"].__setitem__("live_delegated_cgroup_enforcement", "probably_ok"),
)
expect_rejected(
    "native Windows validation cannot be claimed while evidence remains mocked",
    lambda data: data["readiness_validation"].__setitem__("windows_job_object_native", "verified"),
)
expect_rejected(
    "mocked Windows evidence cannot be relabeled as native validation",
    lambda data: data["readiness_validation"].__setitem__("windows_job_object_source", "native_validation_passed"),
)
expect_rejected(
    "Windows AppContainer status cannot be promoted without its integrated-source label",
    lambda data: data["readiness_validation"].__setitem__("windows_os_sandbox", "implemented_unverified"),
)

def claim_integrated_appcontainer(data):
    data["readiness_validation"]["windows_os_sandbox"] = "implemented_unverified"
    data["readiness_validation"]["windows_os_sandbox_source"] = "integrated"


expect_rejected(
    "AppContainer integration cannot be claimed without a wired backend module",
    claim_integrated_appcontainer,
)
expect_rejected(
    "APK-built claim is rejected for this no-build review",
    lambda data: data.__setitem__("apk_built_for_this_review", True),
)


def redact(phrase: str):
    def apply(data):
        data["open_evidence"] = [item.replace(phrase, "") for item in data["open_evidence"]]
    return apply


expect_rejected(
    "unverified native Windows behavior must remain disclosed",
    redact("native Windows behavior"),
)
expect_rejected(
    "missing Windows sandbox backend must remain disclosed",
    redact("Windows OS-sandbox backend"),
)
expect_rejected(
    "unverified delegated-cgroup enforcement must remain disclosed",
    redact("live delegated-cgroup enforcement"),
)
expect_rejected(
    "unverified physical-device validation must remain disclosed",
    redact("Physical-device validation"),
)
expect_rejected(
    "unbuilt current-candidate binary/SBOM status must remain disclosed",
    redact("current source candidate"),
)
print("Provenance readiness regression: all checks passed.")
