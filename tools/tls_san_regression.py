#!/usr/bin/env python3
"""Verify exact SAN matching and explicit SAN provisioning in the Agent Hub server."""

import importlib.util
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
SERVER_PATH = ROOT / "agent_server.py"


def run(command):
    result = subprocess.run(command, capture_output=True, text=True)
    if result.returncode:
        raise RuntimeError("command failed: " + " ".join(map(str, command))
                           + "\n" + result.stderr.strip())
    return result


def load_server_module():
    sys.path.insert(0, str(ROOT))
    spec = importlib.util.spec_from_file_location("ma_rl_tls_san_test_server", SERVER_PATH)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def main():
    if not shutil.which("openssl"):
        print("FAIL: OpenSSL is required", file=sys.stderr)
        return 1
    try:
        server = load_server_module()
        with tempfile.TemporaryDirectory(prefix="ma-rl-tls-san-regression-") as temp_dir:
            directory = Path(temp_dir)
            server.CONTROL_DIR = directory / "control"
            server.TLS_CERT_PATH = server.CONTROL_DIR / "tls-cert.pem"
            server.TLS_KEY_PATH = server.CONTROL_DIR / "tls-key.pem"
            server.CONTROL_DIR.mkdir(mode=0o700)
            run([
                "openssl", "req", "-x509", "-newkey", "rsa:2048", "-nodes",
                "-keyout", str(server.TLS_KEY_PATH), "-out", str(server.TLS_CERT_PATH),
                "-days", "30", "-subj", "/CN=prefix-only test",
                "-addext", "subjectAltName=DNS:localhost.example,IP:127.0.0.10,IP:10.0.2.20",
            ])
            try:
                server.ensure_tls_identity()
            except RuntimeError as exc:
                message = str(exc)
                if "DNS:localhost" not in message or "IP:127.0.0.1" not in message:
                    raise AssertionError("prefix-only SAN rejection did not name exact required SANs") from exc
                print("PASS: prefix-only DNS/IP SAN values are rejected")
            else:
                raise AssertionError("prefix-only SANs were incorrectly accepted")

            fingerprint = server.ensure_tls_identity(
                dns_names=("Ma-Rl.Example.",), ip_addresses=("100.64.1.2",), rotate=True)
            if len(fingerprint) != 64:
                raise AssertionError("generated certificate fingerprint has unexpected size")
            san = run(["openssl", "x509", "-in", str(server.TLS_CERT_PATH),
                       "-noout", "-ext", "subjectAltName"]).stdout.lower()
            for expected in ("dns:ma-rl.example", "dns:localhost", "ip address:100.64.1.2", "ip address:127.0.0.1"):
                if expected not in san:
                    raise AssertionError(f"generated certificate is missing {expected}")
            print("PASS: requested DNS/IP SANs are provisioned exactly")
            try:
                server.ensure_tls_identity(dns_names=("ma-rl.example.evil",))
            except RuntimeError as exc:
                if "DNS:ma-rl.example.evil" not in str(exc):
                    raise
                print("PASS: an existing certificate missing the exact requested DNS name is rejected")
            else:
                raise AssertionError("certificate without the exact requested DNS SAN was accepted")
    except Exception as exc:
        print("FAIL: " + str(exc), file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
