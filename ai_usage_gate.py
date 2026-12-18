"""
AI Usage Gate — unlocks AUTHORIZED ai usage for this codebase, keeps unauthorized locked.

  python3 ai_usage_gate.py            scan + verdict + report to results/ai_usage_report.md
  python3 agent_codebase.py authorize same gate via the codebase CLI

Checks (see AI_USAGE.md for the policy behind them):
  1. License presence + lockfile pinning for every external registry entry
  2. Secret scan over local root sources (external clones excluded)
  3. Credential-file scan over the workspace (.git/external excluded)
  4. AST network/API-import scan over local agents (expect: none — all compute locally)

Exit 0 = authorized usage unlocked, no unauthorized-usage findings in scope.
This gate verifies THIS codebase only. It unlocks nothing third-party and
bypasses nothing: no credentials, no access controls, no license checks.
"""

import ast
import hashlib
import re
import sys
import zipfile
from pathlib import Path

ROOT = Path(__file__).resolve().parent
sys.path.insert(0, str(ROOT))
from agent_codebase import REGISTRY, git_head  # noqa: E402

NETWORK_MODULES = {"requests", "urllib", "socket", "http", "httpx", "aiohttp",
                   "openai", "anthropic", "websocket", "websockets"}
SECRET_RE = re.compile(
    r"(sk-[A-Za-z0-9_-]{16,}|AKIA[0-9A-Z]{16}|BEGIN (RSA |OPENSSH |EC )?PRIVATE KEY"
    r"|api[_-]?key\s*[:=]\s*['\"][^'\"]{8,}['\"])", re.IGNORECASE)
CRED_NAME_RE = re.compile(r"^(\.env($|\.)|.*\.(pem|key)$|id_rsa.*|credentials.*\.json$)")
REVIEWED_NONCREDENTIAL_ARCHIVES = {
    # This exact llama.cpp documentation asset is an Apple Keynote presentation
    # archive (IWA slide records plus images), not a signing/private-key file.
    # Any byte change removes the exception and restores the credential finding.
    "android-app/third_party/llama.cpp/docs/development/llama-star/idea-arch.key": {
        "sha256": "32dede0548e6501b4b60d89b4afc3445a9a45c5df6fcee0c2bb9fe75592908c9",
        "entries": 57,
        "uncompressed_bytes": 479903,
        "suffixes": {"", ".iwa", ".jpg", ".jpeg", ".png", ".plist"},
    },
}


def parse_external_lockfile(lock):
    """Return external IDs mapped to (upstream URL, commit), plus duplicate IDs."""
    pins = {}
    duplicates = set()
    row_pattern = re.compile(
        r"^\|\s*([^|]+?)\s*\|\s*([^|]+?)\s*\|\s*`?([0-9a-f]{40})`?\s*\|",
        re.IGNORECASE,
    )
    if not lock.exists():
        return pins, duplicates
    for line in lock.read_text(errors="replace").splitlines():
        match = row_pattern.match(line)
        if not match:
            continue
        repo_id, upstream, commit = (value.strip() for value in match.groups())
        repo_id = repo_id.lower()
        if repo_id in pins:
            duplicates.add(repo_id)
        else:
            pins[repo_id] = (upstream, commit.lower())
    return pins, duplicates


def check_licenses(findings, rows):
    ext = [e for e in REGISTRY if e["kind"] == "external"]
    lock = ROOT / "external" / "LOCKFILE.md"
    pins, duplicates = parse_external_lockfile(lock)
    if not lock.exists():
        findings.append("external/LOCKFILE.md missing (run: python3 agent_codebase.py unlock)")
    for e in ext:
        p = ROOT / e["path"]
        lic = next((x.name for x in p.iterdir() if x.name.upper().startswith(("LICENSE", "LICENCE", "COPYING"))), None) if p.is_dir() else None
        head = git_head(p) if p.is_dir() else "MISSING"
        pin = pins.get(e["id"])
        reasons = []
        if not lic:
            reasons.append("root license missing")
        if e["id"] in duplicates:
            reasons.append("duplicate lockfile rows")
        if pin is None:
            reasons.append("pinned upstream/commit missing from lockfile")
        else:
            upstream, expected_commit = pin
            if upstream != e["url"]:
                reasons.append("lockfile upstream does not match registry")
            if head != expected_commit:
                reasons.append(f"HEAD {head} does not match lockfile pin {expected_commit}")
        status = "AUTHORIZED (license + pin)" if not reasons else "FINDING"
        if reasons:
            findings.append(f"{e['id']}: " + "; ".join(reasons))
        expected = pin[1][:12] if pin else "MISSING"
        rows.append((e["id"], status,
                     f"license={lic or 'NONE'} pinned={expected} actual={head[:12]} access={e['access']}"))


def check_local_sources(findings, rows):
    hits = []
    for p in sorted(list(ROOT.glob("*.py")) + list(ROOT.glob("*.md"))):
        text = p.read_text(errors="ignore")
        for m in SECRET_RE.finditer(text):
            hits.append(f"{p.name}: secret-shaped string ({m.group(0)[:24]}…)")
        # agent_server.py is the documented local HTTP/UDP endpoint for the Android
        # client; it is secret-scanned above but excluded from the agent network scan.
        if p.suffix == ".py" and p.name != "agent_server.py":
            for node in ast.walk(ast.parse(text)):
                if isinstance(node, ast.Import):
                    mods = [a.name.split(".")[0] for a in node.names]
                elif isinstance(node, ast.ImportFrom) and node.module:
                    # agent_server.py is the documented local HTTP endpoint for the
                    # Android client; its http.server import is server-side only and
                    # is not an outbound/API dependency of any agent.
                    if p.name == "agent_server.py" and node.module == "http.server":
                        continue
                    mods = [node.module.split(".")[0]]
                else:
                    continue
                for mod in mods:
                    if mod in NETWORK_MODULES:
                        hits.append(f"{p.name}: network/API import '{mod}'")
    if hits:
        findings.extend(hits)
        rows.append(("local sources", "FINDINGS", "; ".join(hits[:3])))
    else:
        rows.append(("local sources", "AUTHORIZED", "no secrets; no outbound/API imports in local agents (agent_server.py local endpoint excluded)"))


def is_reviewed_noncredential_archive(path, relative_path):
    """Allow only the exact audited archive bytes and expected safe ZIP shape."""
    review = REVIEWED_NONCREDENTIAL_ARCHIVES.get(relative_path.as_posix())
    if review is None:
        return False
    digest = hashlib.sha256()
    try:
        with path.open("rb") as source:
            for chunk in iter(lambda: source.read(1024 * 1024), b""):
                digest.update(chunk)
        if digest.hexdigest() != review["sha256"]:
            return False
        with zipfile.ZipFile(path) as archive:
            infos = archive.infolist()
            if len(infos) != review["entries"]:
                return False
            if sum(info.file_size for info in infos) != review["uncompressed_bytes"]:
                return False
            suffixes = set()
            for info in infos:
                name = info.filename
                parts = Path(name).parts
                if name.startswith("/") or "\\" in name or ".." in parts:
                    return False
                suffixes.add(Path(name).suffix.lower())
            if suffixes != review["suffixes"] or archive.testzip() is not None:
                return False
    except (OSError, zipfile.BadZipFile, RuntimeError, ValueError):
        return False
    return True


def check_credential_files(findings, rows):
    bad = []
    reviewed = []
    for p in ROOT.rglob("*"):
        if not p.is_file():
            continue
        rel = p.relative_to(ROOT)
        if rel.parts[0] in (".git", "external"):
            continue
        if CRED_NAME_RE.match(p.name):
            if is_reviewed_noncredential_archive(p, rel):
                reviewed.append(str(rel))
            else:
                bad.append(str(rel))
    if bad:
        findings.extend(f"credential file present: {b}" for b in bad)
        detail = ", ".join(bad)
        if reviewed:
            detail += "; exact-hash reviewed noncredential archive: " + ", ".join(reviewed)
        rows.append(("credential files", "FINDINGS", detail))
    elif reviewed:
        rows.append(("credential files", "AUTHORIZED",
                     "no credentials; exact-hash reviewed noncredential archive: " + ", ".join(reviewed)))
    else:
        rows.append(("credential files", "AUTHORIZED", "none found (.git/external excluded)"))


def main():
    findings, rows = [], []
    print("AI USAGE GATE — authorized usage unlock check (policy: AI_USAGE.md)")
    print("=" * 78)
    print("Scope: THIS codebase only. Nothing third-party is unlocked or bypassed.\n")
    check_licenses(findings, rows)
    check_local_sources(findings, rows)
    check_credential_files(findings, rows)

    lines = ["| item | verdict | detail |", "|------|---------|--------|"]
    for item, status, detail in rows:
        print(f"{item:22s} {status:28s} {detail}")
        lines.append(f"| {item} | {status} | {detail} |")

    report = ROOT / "results" / "ai_usage_report.md"
    report.parent.mkdir(exist_ok=True)
    if findings:
        verdict = "FAIL — unauthorized-usage findings present; authorized unlock withheld"
        lines += ["", "## Findings (unauthorized usage remains LOCKED)"] + [f"- {f}" for f in findings]
    else:
        verdict = "PASS — AUTHORIZED AI USAGE UNLOCKED for the items above; unauthorized usage remains locked"
        lines += ["", "No unauthorized-usage findings in scope. External use remains bound by each",
                  "repo's LICENSE and upstream terms (see AI_USAGE.md)."]
    header = "# AI Usage Gate report\n\n" + verdict + "\n\n"
    report.write_text(header + "\n".join(lines) + "\n")

    print("=" * 78)
    print(verdict)
    print(f"report: {report.relative_to(ROOT)}")
    return 1 if findings else 0


if __name__ == "__main__":
    raise SystemExit(main())
