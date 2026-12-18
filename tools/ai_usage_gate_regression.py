#!/usr/bin/env python3
"""Regression checks for the narrowly reviewed credential-file exception."""
import shutil
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
import ai_usage_gate as gate

REVIEWED_RELATIVE = Path(
    "android-app/third_party/llama.cpp/docs/development/llama-star/idea-arch.key")


def check(condition, message):
    if not condition:
        raise AssertionError(message)
    print("PASS:", message)


def run_scan(root):
    findings, rows = [], []
    original_root = gate.ROOT
    try:
        gate.ROOT = root
        gate.check_credential_files(findings, rows)
    finally:
        gate.ROOT = original_root
    return findings, rows


LOCKED_ID = "mpe2"
LOCKED_URL = "https://github.com/Farama-Foundation/MPE2"
LOCKED_PIN = "1484f09e7d1516aa5a7fef926137c6dbfb80c953"


def run_license_check(parent, name, actual_head, lock_rows, with_license=True):
    root = parent / name
    repo = root / "external" / "MPE2"
    repo.mkdir(parents=True)
    if with_license:
        (repo / "LICENSE").write_text("MIT License\n", encoding="utf-8")
    lock = root / "external" / "LOCKFILE.md"
    lock.write_text(
        "| id | upstream | commit | license | py files | access |\n"
        "|----|----------|--------|---------|-----------|--------|\n"
        + lock_rows,
        encoding="utf-8",
    )
    original_root, original_registry, original_git_head = gate.ROOT, gate.REGISTRY, gate.git_head
    try:
        gate.ROOT = root
        gate.REGISTRY = [{
            "id": LOCKED_ID,
            "kind": "external",
            "path": "external/MPE2",
            "url": LOCKED_URL,
            "access": "install",
        }]
        gate.git_head = lambda _path: actual_head
        findings, rows = [], []
        gate.check_licenses(findings, rows)
        return findings, rows
    finally:
        gate.ROOT, gate.REGISTRY, gate.git_head = original_root, original_registry, original_git_head


def main():
    original = ROOT / REVIEWED_RELATIVE
    check(gate.is_reviewed_noncredential_archive(original, REVIEWED_RELATIVE),
          "the audited Keynote archive matches its exact hash and reviewed ZIP structure")

    with tempfile.TemporaryDirectory(prefix="ma-rl-ai-gate-test-") as temporary:
        root = Path(temporary)
        valid_row = f"| {LOCKED_ID} | {LOCKED_URL} | `{LOCKED_PIN}` | LICENSE | 42 | install |\n"
        findings, rows = run_license_check(root, "license-valid", LOCKED_PIN, valid_row)
        check(not findings and rows[0][1] == "AUTHORIZED (license + pin)",
              "an external source with the exact upstream, commit pin, and root license is authorized")

        findings, _ = run_license_check(root, "license-head-mismatch", "0" * 40, valid_row)
        check(any("does not match lockfile pin" in finding for finding in findings),
              "a checkout at a different commit is rejected even when it has a license")

        wrong_upstream = valid_row.replace(LOCKED_URL, "https://github.com/other/MPE2")
        findings, _ = run_license_check(root, "license-upstream-mismatch", LOCKED_PIN, wrong_upstream)
        check(any("upstream does not match registry" in finding for finding in findings),
              "a correct hash recorded under an unrelated upstream is rejected")

        findings, _ = run_license_check(root, "license-pin-missing", LOCKED_PIN, "")
        check(any("pinned upstream/commit missing" in finding for finding in findings),
              "external repositories without a lockfile row remain unauthorized")

        findings, _ = run_license_check(root, "license-file-missing", LOCKED_PIN, valid_row,
                                        with_license=False)
        check(any("root license missing" in finding for finding in findings),
              "an exact checkout without a root license remains unauthorized")

        reviewed = root / REVIEWED_RELATIVE
        reviewed.parent.mkdir(parents=True)
        shutil.copyfile(original, reviewed)
        findings, rows = run_scan(root)
        check(not findings and rows[0][1] == "AUTHORIZED"
              and "exact-hash reviewed noncredential archive" in rows[0][2],
              "only the exact reviewed archive bytes are exempted from filename detection")

        tampered = root / "android-app/third_party/llama.cpp/docs/development/llama-star/tampered.key"
        tampered.write_bytes(reviewed.read_bytes() + b"tampered")
        findings, _ = run_scan(root)
        check(any(str(tampered.relative_to(root)) in finding for finding in findings),
              "a changed archive is reported as a credential file")

        tampered.unlink()
        generic = root / "private-signing.key"
        generic.write_text("not a credential, but filename remains suspicious\n", encoding="utf-8")
        findings, _ = run_scan(root)
        check(any(str(generic.relative_to(root)) in finding for finding in findings),
              "unrelated `.key` files remain blocked by the credential-file gate")

        generic.unlink()
        pem = root / "certificate.pem"
        pem.write_text("public certificate fixture\n", encoding="utf-8")
        findings, _ = run_scan(root)
        check(any(str(pem.relative_to(root)) in finding for finding in findings),
              "`.pem` files remain blocked and receive no broad archive exception")

    print("AI usage gate regression: all checks passed.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
