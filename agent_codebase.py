"""
Agent Codebase — one access point for every agent in this workspace.

  python3 agent_codebase.py                      list all agents (local + locked external)
  python3 agent_codebase.py info <id>            details + entry docstring/README pointer
  python3 agent_codebase.py check                syntax/access health gate over the whole registry
  python3 agent_codebase.py unlock               check + (re)generate external/LOCKFILE.md
  python3 agent_codebase.py run <id> [--full]    execute a local agent (quick args by default
                                                 where the agent supports --quick)
  python3 agent_codebase.py serve [server options] start authenticated HTTPS agent_server.py for Android

Local agents are the lessons built in this repo. External entries are public
upstream references; their source trees may be absent from external/. The lockfile
records previously captured commit and license information, not proof that those
sources are present now. The registry check reports missing trees and keeps them
locked. Access levels:
  runnable  — executes in this environment
  install   — public package; `pip install …` then run (not auto-installed here)
  study     — code access unlocked; runtime stack is heavy/archived, compile-checked only
"""

import subprocess
import sys
import time
import secrets
from pathlib import Path

ROOT = Path(__file__).resolve().parent
EXT = ROOT / "external"
sys.path.insert(0, str(ROOT))
from execution_sandbox import AgentSandbox, SandboxError, SandboxOutputLimit  # noqa: E402

REGISTRY = [
    # --- local agents (this repo) ---
    dict(id="independent-q", kind="local", path="lesson01_independent_q.py",
         title="Independent Q-Learning, cooperative gridworld",
         quick=[], full=[]),
    dict(id="breaking-it", kind="local", path="lesson02_breaking_it.py",
         title="Breaking Independent Q-Learning: 5 ablation configs x 5 seeds",
         quick=[], full=[]),
    dict(id="adversarial", kind="local", path="lesson03_adversarial.py",
         title="Adversarial learning: RPS minimax + pursuit-evasion cross-play",
         quick=[], full=[]),
    dict(id="neural-rl", kind="local", path="lesson04_neural_rl.py",
         title="Neural DQN from scratch (single -> multi-agent)",
         quick=["--quick"], full=[]),
    dict(id="rl-protocol", kind="local", path="rl_protocol.py",
         title="RL Protocol v1 harness (P0-P7 frozen pipeline)",
         quick=["--activate", "--quick"], full=["--activate"]),
    dict(id="alpha-stealth", kind="local", path="alpha_stealth.py",
         title="Alpha Stealth: covert infiltration vs cone-vision guards",
         quick=[], full=[]),
    dict(id="reward-hacking", kind="local", path="reward_hacking.py",
         title="Safety lab: reward hacking (repeatable-pickup farm exploit vs sparse/potential fixes)",
         quick=[], full=[]),
    dict(id="ai-redteam", kind="local", path="adversarial_ai.py",
         title="AI red-team lab: observation attacks on our own DQN + adversarial-training defense",
         quick=[], full=[]),
    dict(id="make-money", kind="local", path="make_money.py",
         title="Directive lab: legitimate in-sim earnings vs counterfeit pickup farming (audited)",
         quick=[], full=[]),
    dict(id="shadow-ai", kind="local", path="shadow_ai.py",
         title="Shadow-mode deployment: passive candidate agent logs agreement/drift, actuates nothing",
         quick=[], full=[]),
    # --- external locked references (source trees required under external/) ---
    dict(id="mpe2", kind="external", path="external/MPE2", url="https://github.com/Farama-Foundation/MPE2",
         title="Farama MPE2 — simple_tag_v4 predator-prey benchmark",
         access="install", note="pip install mpe2 (Farama package), then `from mpe2 import simple_tag_v4`"),
    dict(id="viper", kind="external", path="external/ViPER", url="https://github.com/marmotlab/ViPER",
         title="ViPER (CoRL'24) — visibility-based pursuit-evasion search teams",
         access="study", note="PyTorch/Ray/CUDA stack per README; compile-access unlocked here"),
    dict(id="hide-and-seek-env", kind="external", path="external/multi-agent-emergence-environments",
         url="https://github.com/openai/multi-agent-emergence-environments",
         title="OpenAI emergence environments (archived) — Hide-and-Seek env generation",
         access="study", note="Archived as-is, Python 3.6/MuJoCo-worldgen era; study access"),
]


def by_id(agent_id):
    for e in REGISTRY:
        if e["id"] == agent_id:
            return e
    return None


def py_files(path):
    return sorted(p for p in Path(path).rglob("*.py") if ".git" not in p.parts)


def syntax_check(path):
    """Compile-check without writing __pycache__. Returns list of error strings."""
    errors = []
    for p in py_files(path) if Path(path).is_dir() else [Path(path)]:
        try:
            compile(p.read_text(errors="ignore"), str(p), "exec")
        except SyntaxError as ex:
            errors.append(f"{p.relative_to(ROOT)}:{ex.lineno} {ex.msg}")
    return errors


def git_head(path):
    try:
        out = subprocess.run(["git", "-C", str(path), "rev-parse", "HEAD"],
                             capture_output=True, text=True, timeout=10)
        return out.stdout.strip() if out.returncode == 0 else "n/a"
    except Exception:
        return "n/a"


def cmd_list():
    print(f"{'id':18s} {'kind':9s} {'access':9s} path")
    print("-" * 78)
    for e in REGISTRY:
        access = "runnable" if e["kind"] == "local" else e["access"]
        exists = "OK " if (ROOT / e["path"]).exists() else "MISSING"
        print(f"{e['id']:18s} {e['kind']:9s} {access:9s} [{exists}] {e['path']}")


def cmd_info(agent_id):
    e = by_id(agent_id)
    if not e:
        print(f"unknown agent id: {agent_id} (try: list)")
        return 2
    print(f"{e['id']} — {e['title']}")
    print(f"  kind: {e['kind']}   path: {e['path']}")
    if e["kind"] == "external":
        print(f"  upstream: {e['url']}")
        print(f"  access: {e['access']} — locked at {git_head(ROOT / e['path'])}")
        print(f"  note: {e['note']}")
        readme = ROOT / e["path"] / "README.md"
        print(f"  readme: {readme if readme.exists() else '(none)'}")
    else:
        src = (ROOT / e["path"]).read_text(errors="ignore").splitlines()
        doc = []
        for line in src[1:]:
            if line.strip().startswith('"""'):
                break
            doc.append(line)
        print("  " + "\n  ".join(doc[:6]))
        print(f"  run: python3 {e['path']} {' '.join(e['quick']) or '(no args)'}   [--full for full budgets]")
    return 0


def cmd_check():
    ok = True
    for e in REGISTRY:
        p = ROOT / e["path"]
        if not p.exists():
            print(f"{e['id']:18s} MISSING {e['path']}")
            ok = False
            continue
        errs = syntax_check(p)
        n = len(py_files(p))
        tag = "PASS" if not errs else f"FAIL({len(errs)})"
        if errs:
            ok = False
        print(f"{e['id']:18s} {tag}  py_files={n if p.is_dir() else 1}")
        for err in errs[:3]:
            print(f"    {err}")
    print(f"\n{'CODEBASE UNLOCK CHECK: PASS' if ok else 'CODEBASE UNLOCK CHECK: FAIL'}")
    return 0 if ok else 1


def write_lockfile():
    lines = ["# External agent codebase lockfile", "",
             "Generated by `agent_codebase.py unlock`. Public shallow clones; access levels",
             "are defined in agent_codebase.py. Licenses live in each repo's LICENSE file.", "",
             "| id | upstream | commit | license file | py files | access |",
             "|----|----------|--------|--------------|----------|--------|"]
    for e in REGISTRY:
        if e["kind"] != "external":
            continue
        p = ROOT / e["path"]
        lic = next((x.name for x in p.iterdir() if x.name.upper().startswith(("LICENSE", "LICENCE", "COPYING"))), "none-at-root") if p.exists() else "MISSING"
        n = len(py_files(p)) if p.exists() else 0
        lines.append(f"| {e['id']} | {e['url']} | `{git_head(p)}` | {lic} | {n} | {e['access']} |")
    lines += ["", "Not cloned: thu-uav/Multi-UAV-pursuit-evasion (~75 MB repo + Isaac Sim 2022.2",
              "runtime unavailable in this environment) — see alpha_stealth_access.md U4/ref."]
    out = EXT / "LOCKFILE.md"
    out.write_text("\n".join(lines) + "\n")
    return out


def cmd_unlock():
    rc = cmd_check()
    if rc == 0:
        out = write_lockfile()
        print(f"lockfile written: {out.relative_to(ROOT)}")
        print("ACCESS GRANTED — local agents runnable, external codebases unlocked per lockfile.")
    return rc


def cmd_run(agent_id, rest):
    e = by_id(agent_id)
    if not e:
        print(f"unknown agent id: {agent_id} (try: list)")
        return 2
    if e["kind"] == "external":
        print(f"{e['id']} is a locked external codebase ({e['access']}).")
        print(f"  path: {e['path']}  upstream: {e['url']}")
        print(f"  note: {e['note']}")
        return 0
    args = list(e["full"] if "--full" in rest else e["quick"])
    args += [a for a in rest if a != "--full"]
    print(f"$ python3 {e['path']} {' '.join(args)}".strip())
    sandbox = None
    proc = None
    try:
        sandbox = AgentSandbox(ROOT, ROOT / e["path"], args, f"cli-{secrets.token_hex(12)}")
        proc = sandbox.start(stdout=None, stderr=None)
        output_limited = False
        while proc.poll() is None:
            try:
                sandbox.assert_output_within_limits()
            except SandboxOutputLimit:
                output_limited = True
                _stop_sandbox_process(proc)
                break
            time.sleep(0.1)
        code = proc.wait()
        if output_limited:
            print("Agent stopped: per-run artifact limit exceeded", file=sys.stderr)
            return 1
        artifact_path = sandbox.persist_outputs()
        if artifact_path:
            print(f"Artifacts saved: {artifact_path}")
        return code
    except (SandboxError, OSError) as exc:
        print(f"Agent was not started safely: {type(exc).__name__}: {exc}", file=sys.stderr)
        return 1
    except KeyboardInterrupt:
        if proc is not None:
            _stop_sandbox_process(proc)
        return 130
    finally:
        if sandbox is not None:
            sandbox.close()


def _stop_sandbox_process(proc):
    if proc.poll() is None:
        import os
        import signal
        try:
            if os.name == "posix":
                os.killpg(proc.pid, signal.SIGTERM)
            else:
                # A JobOwnedProcess routes this call to TerminateJobObject.
                proc.terminate()
        except OSError:
            try:
                proc.terminate()
            except OSError:
                pass
        try:
            proc.wait(timeout=5)
        except subprocess.TimeoutExpired:
            try:
                if os.name == "posix":
                    os.killpg(proc.pid, signal.SIGKILL)
                else:
                    # A JobOwnedProcess routes this call to the whole job.
                    proc.kill()
            except OSError:
                try:
                    proc.kill()
                except OSError:
                    pass
            try:
                proc.wait(timeout=5)
            except subprocess.TimeoutExpired:
                pass


def cmd_authorize():
    """Authorized-usage gate (AI_USAGE.md): licenses, secrets, credential files, network deps."""
    return subprocess.run([sys.executable, str(ROOT / "ai_usage_gate.py")], cwd=ROOT).returncode


def cmd_serve(rest):
    """Start the authenticated HTTPS endpoint used by the Android app."""
    return subprocess.run([sys.executable, str(ROOT / "agent_server.py"), *rest], cwd=ROOT).returncode


def main(argv):
    if not argv or argv[0] == "list":
        cmd_list()
        return 0
    cmd, rest = argv[0], argv[1:]
    if cmd == "info" and rest:
        return cmd_info(rest[0])
    if cmd == "check":
        return cmd_check()
    if cmd == "unlock":
        return cmd_unlock()
    if cmd == "authorize":
        return cmd_authorize()
    if cmd == "serve":
        return cmd_serve(rest)
    if cmd == "run" and rest:
        return cmd_run(rest[0], rest[1:])
    print("usage: agent_codebase.py [list] | info <id> | check | unlock | authorize | serve [--host IP] [--port N] [--cert-hostname DNS] [--cert-ip IP] [--rotate-certificate] | run <id> [--full]")
    return 2


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
