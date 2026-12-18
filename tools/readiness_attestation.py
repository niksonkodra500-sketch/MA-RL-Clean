#!/usr/bin/env python3
"""Report MA-RL source-readiness consistency without building or packaging an APK.

Exit zero means the recorded status is internally explicit and consistent, not that
MA-RL is release-ready. Open live-host, device, model-provenance, and binary gates are
reported as NOT_READY until separately verified.
"""
from __future__ import annotations

import json
import re
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
ANDROID = ROOT / "android-app"
ANDROID_TOOLS = ANDROID / "tools"
if str(ANDROID_TOOLS) not in sys.path:
    sys.path.insert(0, str(ANDROID_TOOLS))
import verify_android_provenance as provenance_verifier


class AttestationError(RuntimeError):
    pass


def require(condition: bool, message: str) -> None:
    if not condition:
        raise AttestationError(message)


def read_json(path: Path) -> dict:
    try:
        value = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as exc:
        raise AttestationError(f"Cannot read valid JSON from {path}: {exc}") from exc
    require(isinstance(value, dict), f"Expected a JSON object in {path}")
    return value


AUDIT_GATE_TITLES = (
    "Native Windows Job Object validation",
    "Windows OS sandbox backend",
    "Live delegated cgroup enforcement",
    "Physical Android device validation",
    "Current-candidate native binary/SBOM",
    "Exact parent and chat-checkpoint identity",
    "Exact SFT/DPO datasets and run configuration",
    "Run-linked dataset source/license evidence",
    "GGUF conversion command and environment",
    "Current-candidate native contents and dependencies",
    "Actual Android toolchain and linker trace",
    "Combined Windows cleanup and OS-sandbox evidence",
    "Combined physical-device and live-cgroup evidence",
    "Final candidate binary inventory and SBOM",
)
AUDIT_GATE_CATEGORIES = (
    "External-host/evidence-dependent",
    "Unimplemented",
    "External-host/evidence-dependent",
    "Blocked by the no-APK instruction",
    "Blocked by the no-APK instruction",
    "External-host/evidence-dependent",
    "External-host/evidence-dependent",
    "External-evidence-dependent",
    "External-host/evidence-dependent",
    "Blocked by the no-APK instruction",
    "Blocked by the no-APK instruction",
    "Unimplemented",
    "Blocked by the no-APK instruction",
    "Blocked by the no-APK instruction",
)
AUDIT_PROVENANCE_MARKERS = (
    ("3t parent-checkpoint", "chat-v1.0"),
    ("sft/dpo", "dataset"),
    ("source-level provenance/license review", "tinyllama"),
    ("gguf conversion command",),
    ("libllama_jni.so",),
    ("cmake/ndk/compiler/linker",),
    ("windows job object cleanup", "windows os-sandbox backend"),
    ("physical-device validation", "live delegated-cgroup enforcement"),
    ("current source candidate has not been built", "complete apk sbom"),
)


def parse_readiness_audit(audit_text: str) -> list[dict[str, str]]:
    """Parse the narrow, current Markdown table format and require all 14 gates open."""
    require(isinstance(audit_text, str), "Readiness audit must be readable text")
    lines = audit_text.splitlines()
    require(
        "**Overall status: NOT_READY.** All 14 audited gates remain open." in audit_text,
        "Readiness audit must disclose NOT_READY and all 14 gates open",
    )
    heading = "## 2. Fourteen open gates"
    require(heading in lines, "Readiness audit is missing its 14-gate section")
    start = lines.index(heading) + 1
    end = next((index for index in range(start, len(lines)) if lines[index].startswith("## ")), len(lines))
    section = lines[start:end]
    require(
        "| Gate | Concrete proof needed | Current blocker | Closure category |" in section,
        "Readiness audit table header or column order changed",
    )

    rows = []
    category_pattern = re.compile(r"^\*\*(.+)\*\*$")
    gate_pattern = re.compile(r"^\*\*(gate_\d{2}) — (.+)\*\*$")
    allowed_categories = set(AUDIT_GATE_CATEGORIES)
    for line in section:
        if not line.startswith("| **gate_"):
            continue
        cells = [cell.strip() for cell in line.strip().split("|")[1:-1]]
        require(len(cells) == 4, "Readiness audit gate row must contain exactly four columns")
        gate_match = gate_pattern.fullmatch(cells[0])
        category_match = category_pattern.fullmatch(cells[3])
        require(gate_match is not None, "Readiness audit gate ID/title format changed")
        require(category_match is not None, f"Readiness audit closure category is not explicit: {cells[3]}")
        gate_id, title = gate_match.groups()
        category = category_match.group(1)
        require(category in allowed_categories, f"Unknown or closed readiness gate category: {category}")
        require(cells[1] and cells[2], f"Readiness audit proof/blocker is missing for {gate_id}")
        rows.append({
            "gate_id": gate_id,
            "title": title,
            "proof": cells[1],
            "blocker": cells[2],
            "category": category,
            "status": "open",
        })

    expected_ids = [f"gate_{number:02d}" for number in range(1, 15)]
    actual_ids = [row["gate_id"] for row in rows]
    require(actual_ids == expected_ids, "Readiness audit must contain gate_01 through gate_14 exactly once and in order")
    require(len(rows) == 14, "Readiness audit must contain exactly 14 open gate rows")
    for index, row in enumerate(rows):
        require(row["title"] == AUDIT_GATE_TITLES[index], f"Readiness audit title drift for {row['gate_id']}")
        require(row["category"] == AUDIT_GATE_CATEGORIES[index], f"Readiness audit closure category drift for {row['gate_id']}")
    return rows


def validate_readiness_audit(audit_text: str, manifest: dict, pending: list[dict]) -> list[dict[str, str]]:
    rows = parse_readiness_audit(audit_text)
    require(len(pending) == 14, "Readiness attestation must expose the same 14 open gates as the audit")
    statuses = manifest["readiness_validation"]
    expected_primary = (
        ("Native Windows Job Object validation", "windows_job_object_native", "unverified"),
        ("Windows OS sandbox", "windows_os_sandbox", "not_implemented"),
        ("Live delegated cgroup enforcement", "live_delegated_cgroup_enforcement", "unverified_no_writable_host"),
        ("Physical Android device validation", "physical_android_device", "unverified"),
        ("Current-candidate native binary/SBOM", "current_candidate_binary_sbom", "unbuilt"),
    )
    for index, (label, status_key, expected_status) in enumerate(expected_primary):
        item = pending[index]
        require(item["gate"] == label, f"Attestation gate label drift for {rows[index]['gate_id']}")
        require(item["status"] == statuses[status_key] == expected_status,
                f"Attestation status no longer matches the open audit row {rows[index]['gate_id']}")

    evidence = manifest.get("open_evidence")
    require(isinstance(evidence, list) and len(evidence) == 9,
            "The 14-gate audit requires nine detailed open provenance evidence items")
    provenance_pending = pending[5:]
    require(len(provenance_pending) == len(evidence),
            "Attestation provenance items no longer match the audit's open gate count")
    for offset, (item, detail, markers) in enumerate(zip(provenance_pending, evidence, AUDIT_PROVENANCE_MARKERS)):
        gate_id = f"gate_{offset + 6:02d}"
        require(item == {"gate": "Provenance evidence", "status": "open", "detail": detail},
                f"Attestation provenance status is not open for {gate_id}")
        detail_text = detail.casefold()
        require(all(marker in detail_text for marker in markers),
                f"Manifest provenance evidence no longer maps to {gate_id}")
    return rows


def build_report(
    root: Path = ROOT,
    *,
    manifest: dict | None = None,
    trace: dict | None = None,
    documents: dict[str, str] | None = None,
    audit_text: str | None = None,
    candidate_apk_exists: bool | None = None,
) -> dict:
    android = root / "android-app"
    manifest = manifest if manifest is not None else read_json(android / "PROVENANCE.json")
    trace = trace if trace is not None else read_json(android / "NATIVE_DEPENDENCY_TRACE.json")
    try:
        provenance_verifier.verify_readiness_disclosures(manifest)
    except provenance_verifier.VerificationError as exc:
        raise AttestationError(str(exc)) from exc

    require(trace.get("trace_kind") == "source-only-native-cmake-dependency-trace",
            "Native dependency evidence must remain labeled source-only")
    require(trace.get("complete_binary_sbom") is False,
            "Native dependency trace must not claim a complete binary SBOM")
    require(trace.get("apk_built_for_this_review") is False,
            "Native dependency trace must explicitly state that no APK was built")
    require(trace.get("current_source_candidate_binary_inspected") is False,
            "Current source candidate binary must remain explicitly uninspected")
    trace_open = trace.get("open_evidence")
    require(isinstance(trace_open, list) and all(isinstance(item, str) for item in trace_open),
            "Native dependency trace open_evidence must be a list of strings")
    trace_text = "\n".join(trace_open).casefold()
    for phrase in ("current unbuilt source candidate", "complete generated-artifact sbom"):
        require(phrase in trace_text, f"Native dependency trace omits open item: {phrase}")

    evidence = manifest.get("open_evidence", [])
    evidence_text = "\n".join(evidence).casefold()
    for phrase in (
        "exact 3t parent-checkpoint",
        "exact sft/dpo dataset revisions",
        "source-level provenance/license review",
        "exact gguf conversion command",
    ):
        require(phrase in evidence_text, f"Model provenance gap is not disclosed: {phrase}")

    if documents is None:
        documents = {
            name: (root / name).read_text(encoding="utf-8")
            for name in ("README.md", "CODEBASE.md", "android-app/README.md")
        }
    doc_text = {name: text.casefold() for name, text in documents.items()}
    required_doc_phrases = {
        "README.md": (
            "native windows validation",
            "live cgroup enforcement",
            "physical-device validation",
            "no apk was built or packaged for this work",
        ),
        "CODEBASE.md": ("native windows validation", "physical-device validation", "current v1.5.15 source candidate"),
        "android-app/README.md": (
            "native windows cleanup validation",
            "live cgroup enforcement",
            "device validation",
            "no apk was built or packaged",
            "python3 tools/windows_job_process_regression.py",
        ),
    }
    for name, phrases in required_doc_phrases.items():
        require(name in doc_text, f"Required readiness document is missing: {name}")
        for phrase in phrases:
            require(phrase in doc_text[name], f"{name} omits required readiness disclosure: {phrase}")

    for path in (
        root / "execution_sandbox.py",
        root / "windows_appcontainer.py",
        root / "execution_cgroups.py",
        root / "tools/windows_job_process_regression.py",
        root / "tools/windows_appcontainer_transaction_regression.py",
        root / "tools/cgroup_limits_regression.py",
        root / "tools/cgroup_live_enforcement_regression.py",
        android / "READINESS_GATE_AUDIT.md",
    ):
        require(path.is_file(), f"Readiness source or regression harness is missing: {path}")
    cgroup_source = (root / "execution_cgroups.py").read_text(encoding="utf-8")
    require("MA_RL_CGROUP_ROOT" in cgroup_source and "MA_RL_REQUIRE_CGROUP_LIMITS" in cgroup_source,
            "Cgroup root and strict-mode controls are not visible in the source")

    if candidate_apk_exists is None:
        candidate_apk = android / "releases/v1.5.15/MA-RL-Agent-Hub-v1.5.15.apk"
        candidate_apk_exists = candidate_apk.is_file()
    require(not candidate_apk_exists,
            "A v1.5.15 APK exists while the provenance manifest says the candidate is unbuilt")

    statuses = manifest["readiness_validation"]
    pending = [
        {"gate": "Native Windows Job Object validation", "status": statuses["windows_job_object_native"]},
        {"gate": "Windows OS sandbox", "status": statuses["windows_os_sandbox"]},
        {"gate": "Live delegated cgroup enforcement", "status": statuses["live_delegated_cgroup_enforcement"]},
        {"gate": "Physical Android device validation", "status": statuses["physical_android_device"]},
        {"gate": "Current-candidate native binary/SBOM", "status": statuses["current_candidate_binary_sbom"]},
    ]
    pending.extend({"gate": "Provenance evidence", "status": "open", "detail": item} for item in evidence)
    if audit_text is None:
        audit_text = (android / "READINESS_GATE_AUDIT.md").read_text(encoding="utf-8")
    validate_readiness_audit(audit_text, manifest, pending)
    release_ready = all(item["status"] == "verified" for item in pending)
    return {
        "schema_version": 1,
        "source_consistency": "PASS",
        "release_readiness": "READY" if release_ready else "NOT_READY",
        "source_checks_passed": [
            "provenance status enumerates current source/mock and unverified live gates",
            "historical and source-only native evidence is not misattributed to the current candidate",
            "readiness documents disclose Windows, cgroup, device, and no-build limits",
            "attestation gate statuses match all 14 rows in the open readiness audit",
            "sandbox/cgroup implementations and source regression harnesses are present",
            "the current v1.5.15 APK artifact is absent",
        ],
        "pending_gates": pending,
        "apk_built_or_packaged_by_this_tool": False,
    }


def run_source_only_regressions(root: Path = ROOT) -> list[dict[str, str]]:
    suites = (
        (
            "Android Java policy and loopback-fixture harnesses",
            ["bash", "android-app/tools/run_owned_transfer_tests.sh"],
        ),
        (
            "Android static QA patch checks",
            ["python3", "android-app/tools/verify_android_qa_patch.py"],
        ),
        (
            "Android source provenance verification",
            ["python3", "android-app/tools/verify_android_provenance.py"],
        ),
        (
            "Android provenance disclosure regression",
            ["python3", "android-app/tools/android_provenance_regression.py"],
        ),
        (
            "APK build entrypoint fail-closed guard regression (no build)",
            ["python3", "tools/build_entrypoint_guard_regression.py"],
        ),
        (
            "AI usage credential and license gate regression",
            ["python3", "tools/ai_usage_gate_regression.py"],
        ),
        (
            "Android certificate pin and date verification regression",
            ["python3", "tools/certificate_pin_regression.py"],
        ),
        (
            "TLS SAN verification and provisioning regression",
            ["python3", "tools/tls_san_regression.py"],
        ),
        (
            "Agent Hub API characterization (isolated loopback server)",
            ["python3", "tools/agent_hub_api_characterization.py"],
        ),
        (
            "Codebase static and source-integrity check",
            ["python3", "agent_codebase.py", "check"],
        ),
        (
            "Linux shared sandbox and direct CLI isolation regression",
            ["python3", "tools/sandbox_regression.py"],
        ),
        (
            "Typed Executioner orchestration and isolation regression",
            ["python3", "tools/executioner_regression.py"],
        ),
        (
            "Executioner online planner/search regression (loopback mock only)",
            ["python3", "tools/executioner_online_regression.py"],
        ),
        (
            "Mocked aggregate cgroup-limit configuration regression",
            ["python3", "tools/cgroup_limits_regression.py"],
        ),
        (
            "Legacy server isolation, authorization, and resource regression",
            ["python3", "tools/server_resource_regression.py"],
        ),
        (
            "Windows process ownership and AppContainer fail-closed regression",
            ["python3", "tools/windows_job_process_regression.py"],
        ),
        (
            "Windows AppContainer launch transaction contract (source-only)",
            ["python3", "tools/windows_appcontainer_transaction_regression.py"],
        ),
    )
    results = []
    for name, command in suites:
        try:
            completed = subprocess.run(
                command,
                cwd=root,
                stdout=subprocess.PIPE,
                stderr=subprocess.STDOUT,
                text=True,
                timeout=180,
                check=False,
            )
        except (OSError, subprocess.TimeoutExpired) as exc:
            raise AttestationError(f"Source-only regression suite failed to run ({name}): {exc}") from exc
        if completed.returncode != 0:
            tail = "\n".join(completed.stdout.splitlines()[-30:])
            raise AttestationError(f"Source-only regression suite failed ({name}):\n{tail}")
        results.append({"suite": name, "status": "PASS", "command": " ".join(command)})
    return results


def main() -> int:
    try:
        report = build_report()
        report["source_regression_suites"] = run_source_only_regressions()
        report["source_checks_passed"].append(
            "Android Java policy/loopback, Android QA/provenance, APK build-entrypoint guards, credential gate, certificate pinning, TLS, isolated API, codebase static, Linux sandbox/CLI, local and online Executioner, mocked cgroup limits, legacy server isolation, Windows fail-closed, and AppContainer source suites passed in this run"
        )
    except (AttestationError, OSError) as exc:
        print(json.dumps({"source_consistency": "FAIL", "error": str(exc)}, indent=2), file=sys.stderr)
        return 1
    print(json.dumps(report, indent=2, sort_keys=True))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
