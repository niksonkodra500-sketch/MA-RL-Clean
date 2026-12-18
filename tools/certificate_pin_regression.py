#!/usr/bin/env python3
"""Generate temporary X.509 fixtures and test Android certificate pin/date checks."""

import shutil
import subprocess
import sys
import tempfile
from datetime import datetime, timedelta, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
HELPER = ROOT / "android-app/app/src/main/java/com/agentcodebase/app/CertificatePinVerifier.java"
HARNESS = ROOT / "tools/CertificatePinVerifierHarness.java"


def run(command):
    result = subprocess.run(command, capture_output=True, text=True)
    if result.returncode:
        raise RuntimeError("command failed: " + " ".join(map(str, command))
                           + "\n" + result.stderr.strip())
    return result


def make_certificate(directory, name, start_date=None, validity_days=365):
    keystore = directory / (name + ".p12")
    certificate = directory / (name + ".der")
    command = [
        "keytool", "-genkeypair", "-alias", name,
        "-keyalg", "RSA", "-keysize", "2048",
        "-dname", "CN=Agent Hub pin regression",
        "-validity", str(validity_days),
        "-keystore", str(keystore), "-storetype", "PKCS12",
        "-storepass", "changeit", "-keypass", "changeit", "-noprompt",
    ]
    if start_date is not None:
        command.extend(["-startdate", start_date])
    run(command)
    run(["keytool", "-exportcert", "-alias", name,
         "-keystore", str(keystore), "-storepass", "changeit",
         "-file", str(certificate)])
    return certificate


def main():
    if not shutil.which("keytool") or not shutil.which("javac") or not shutil.which("java"):
        print("FAIL: JDK keytool, javac, and java are required", file=sys.stderr)
        return 1
    if not HELPER.is_file() or not HARNESS.is_file():
        print("FAIL: certificate pin helper or JVM harness is missing", file=sys.stderr)
        return 1

    try:
        with tempfile.TemporaryDirectory(prefix="ma-rl-cert-pin-regression-") as temp_dir:
            directory = Path(temp_dir)
            now = datetime.now(timezone.utc)
            expired_start = (now - timedelta(days=4000)).strftime("%Y/%m/%d %H:%M:%S")
            future_start = (now + timedelta(days=3650)).strftime("%Y/%m/%d %H:%M:%S")
            valid = make_certificate(directory, "valid", validity_days=365)
            expired = make_certificate(directory, "expired", expired_start, validity_days=1)
            future = make_certificate(directory, "future", future_start, validity_days=365)
            classes = directory / "classes"
            classes.mkdir()
            run(["javac", "-d", str(classes), str(HELPER), str(HARNESS)])
            result = run(["java", "-cp", str(classes), "CertificatePinVerifierHarness",
                          str(valid), str(expired), str(future)])
            print(result.stdout, end="")
    except Exception as exc:
        print("FAIL: " + str(exc), file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
