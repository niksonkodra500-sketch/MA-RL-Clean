#!/usr/bin/env python3
"""Synthetic OS-sandbox regressions; no production MA-RL agent is launched."""
import os
import select
import signal
import sys
import tempfile
import threading
import time
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
import execution_sandbox
import agent_codebase
from execution_sandbox import AgentSandbox, SandboxError, SandboxUnavailable


def check(condition, message):
    if not condition:
        raise AssertionError(message)
    print("PASS:", message)


def run_synthetic(root, run_id, script_name="probe.py"):
    sandbox = AgentSandbox(root, root / script_name, [], run_id)
    try:
        proc = sandbox.start()
        output, _ = proc.communicate(timeout=20)
        text = output.decode("utf-8", errors="replace")
        check(proc.returncode == 0, f"sandbox process exits cleanly ({text[-500:]!r})")
        return sandbox, text
    except Exception:
        sandbox.close()
        raise


def main():
    with tempfile.TemporaryDirectory(prefix="ma-rl-sandbox-test-") as temporary:
        root = Path(temporary) / "project"
        root.mkdir()
        (root / "README.md").write_text("visible project source\n", encoding="utf-8")
        (root / ".env").write_text("SERVICE_TOKEN=must-not-be-visible\n", encoding="utf-8")
        (root / "external").mkdir()
        (root / "external" / "leak.py").write_text("hidden = True\n", encoding="utf-8")
        (root / "models").mkdir()
        (root / "models" / "weights.csv").write_text("private model input\n", encoding="utf-8")
        (root / "android-app").mkdir()
        (root / "android-app" / "source.java").write_text("must stay out\n", encoding="utf-8")
        (root / "tools").mkdir()
        (root / "tools" / "harness.py").write_text("must stay out\n", encoding="utf-8")
        outside_secret = Path(temporary) / "outside-secret.py"
        outside_secret.write_text("secret = True\n", encoding="utf-8")
        try:
            (root / "linked.py").symlink_to(outside_secret)
        except OSError:
            pass
        (root / "results").mkdir()
        (root / "results" / "keep.txt").write_text("prior result stays\n", encoding="utf-8")
        script = r'''import os, socket, resource
print("SOURCE=" + open("README.md", encoding="utf-8").read().strip())
try:
    open(__file__, "w", encoding="utf-8").write("changed")
    print("SOURCE_WRITABLE")
except OSError:
    print("SOURCE_READ_ONLY")
print("ENV_SECRET=" + str(os.environ.get("SANDBOX_TEST_SECRET", "<missing>")))
print("SANITIZED_HOME=" + str(os.environ.get("HOME")))
print("HOST_CONTROL_VISIBLE=" + str(os.path.exists(HOST_CONTROL_PATH_PLACEHOLDER)))
print("HIDDEN_ENV=" + str(os.path.exists(".env")))
print("HIDDEN_EXTERNAL=" + str(os.path.exists("external/leak.py")))
print("HIDDEN_MODEL=" + str(os.path.exists("models/weights.csv")))
print("HIDDEN_ANDROID=" + str(os.path.exists("android-app/source.java")))
print("HIDDEN_TOOLS=" + str(os.path.exists("tools/harness.py")))
print("HIDDEN_SYMLINK=" + str(os.path.lexists("linked.py")))
print("ONLY_LOOPBACK=" + str(all(name == "lo" for _, name in socket.if_nameindex())))
cap_eff = next(line.split()[1] for line in open("/proc/self/status") if line.startswith("CapEff:"))
print("CAPS_DROPPED=" + str(int(cap_eff, 16) == 0))
as_limit = resource.getrlimit(resource.RLIMIT_AS)[0]
print("ADDRESS_SPACE_BOUNDED=" + str(0 < as_limit <= 2 * 1024 * 1024 * 1024))
file_limit = resource.getrlimit(resource.RLIMIT_FSIZE)[0]
print("FILE_SIZE_BOUNDED=" + str(0 < file_limit <= 64 * 1024 * 1024))
try:
    socket.create_connection(("1.1.1.1", 53), timeout=0.25)
except OSError:
    print("NETWORK_BLOCKED")
else:
    print("NETWORK_AVAILABLE")
print("SCRATCH_EMPTY=" + str(not os.listdir("results")))
os.makedirs("results/reports", exist_ok=True)
open("results/reports/result.txt", "w", encoding="utf-8").write("sandbox artifact\n")
'''
        script = script.replace("HOST_CONTROL_PATH_PLACEHOLDER", repr(str(outside_secret)))
        (root / "probe.py").write_text(script, encoding="utf-8")
        os.environ["SANDBOX_TEST_SECRET"] = "host-only-canary"
        first, text = run_synthetic(root, "isolation-check")
        try:
            required = [
                "SOURCE=visible project source", "SOURCE_READ_ONLY", "ENV_SECRET=<missing>",
                "SANITIZED_HOME=/home/agent", "HOST_CONTROL_VISIBLE=False",
                "HIDDEN_ENV=False", "HIDDEN_EXTERNAL=False", "HIDDEN_MODEL=False",
                "HIDDEN_ANDROID=False", "HIDDEN_TOOLS=False", "HIDDEN_SYMLINK=False",
                "ONLY_LOOPBACK=True", "CAPS_DROPPED=True", "ADDRESS_SPACE_BOUNDED=True",
                "FILE_SIZE_BOUNDED=True", "NETWORK_BLOCKED", "SCRATCH_EMPTY=True",
            ]
            missing = [item for item in required if item not in text]
            check(not missing, f"source, environment, network, and excluded-file isolation hold (missing={missing})")
            check((root / "probe.py").read_text(encoding="utf-8") == script,
                  "agent cannot modify project source")
            artifact_path = first.persist_outputs()
            expected = root / artifact_path / "reports" / "result.txt"
            check(expected.read_text(encoding="utf-8") == "sandbox artifact\n",
                  "writable output is retained under a unique per-run artifact directory")
            check((root / "results" / "keep.txt").read_text(encoding="utf-8") == "prior result stays\n",
                  "existing project results remain untouched")
        finally:
            first.close()
            os.environ.pop("SANDBOX_TEST_SECRET", None)

        second, second_text = run_synthetic(root, "isolation-check-2")
        try:
            check("SCRATCH_EMPTY=True" in second_text,
                  "one run cannot see another run's writable output")
            artifact_path = second.persist_outputs()
            check((root / artifact_path / "reports" / "result.txt").is_file(),
                  "a second run receives and retains a separate artifact path")
        finally:
            second.close()

        (root / "results" / "agent-hub-runs").mkdir(parents=True, exist_ok=True)
        collision = root / "results" / "agent-hub-runs" / "collision"
        collision.mkdir()
        (collision / "keep.txt").write_text("do not overwrite", encoding="utf-8")
        blocked, _ = run_synthetic(root, "collision")
        try:
            try:
                blocked.persist_outputs()
            except SandboxError:
                pass
            else:
                raise AssertionError("existing artifact destination was overwritten")
            check((collision / "keep.txt").read_text(encoding="utf-8") == "do not overwrite",
                  "artifact collision fails without replacing prior output")
        finally:
            blocked.close()

        (root / "gate_probe.py").write_text(
            "print('CGROUP_GATED_AGENT_RAN', flush=True)\n", encoding="utf-8")
        class FakeCgroupLease:
            def __init__(self):
                self.attached_pid = None
                self.closed = False
                self.attach_entered = threading.Event()
                self.release_attach = threading.Event()

            def attach_pid(self, pid):
                self.attached_pid = pid
                self.attach_entered.set()
                if not self.release_attach.wait(5):
                    raise TimeoutError("test did not release attachment barrier")

            def close(self):
                self.closed = True
                self.release_attach.set()

        fake_lease = FakeCgroupLease()
        with mock.patch.object(execution_sandbox.CgroupV2Lease, "from_environment",
                               return_value=fake_lease):
            gated = AgentSandbox(root, root / "gate_probe.py", [], "cgroup-gated-check")
            start_result = {}

            def start_gated():
                try:
                    start_result["proc"] = gated.start()
                except Exception as exc:
                    start_result["error"] = exc

            starter = threading.Thread(target=start_gated)
            try:
                starter.start()
                check(fake_lease.attach_entered.wait(5),
                      "launcher reaches the cgroup attachment callback before agent execution")
                readable, _, _ = select.select([gated.proc.stdout], [], [], 0.2)
                check(not readable,
                      "agent remains blocked at the launch barrier while cgroup attachment is pending")
                fake_lease.release_attach.set()
                starter.join(timeout=10)
                check(not starter.is_alive() and "error" not in start_result,
                      "launcher resumes only after the cgroup attachment callback succeeds")
                gated_proc = start_result["proc"]
                gated_output, _ = gated_proc.communicate(timeout=20)
                check(gated_proc.returncode == 0
                      and b"CGROUP_GATED_AGENT_RAN" in gated_output
                      and fake_lease.attached_pid == gated_proc.pid,
                      "cgroup-attached launcher runs the isolated agent after release")
            finally:
                fake_lease.release_attach.set()
                starter.join(timeout=10)
                gated.close()
        check(fake_lease.closed, "sandbox shutdown closes its per-run cgroup lease")

        rejected_start_cases = (
            ({"unsupported_option": True}, "unsupported start options"),
            ({"stdin": execution_sandbox.subprocess.PIPE}, "cgroup-mode stdin"),
        )
        for index, (start_options, label) in enumerate(rejected_start_cases):
            rejected_lease = FakeCgroupLease()
            with mock.patch.object(execution_sandbox.CgroupV2Lease, "from_environment",
                                   return_value=rejected_lease):
                rejected = AgentSandbox(
                    root, root / "gate_probe.py", [], f"rejected-start-{index}")
                snapshot_root = rejected.snapshot_root
                output_root = rejected.output_root
                try:
                    try:
                        rejected.start(**start_options)
                    except SandboxError:
                        pass
                    else:
                        raise AssertionError(f"{label} was accepted")
                    check(rejected_lease.closed and not snapshot_root.exists()
                          and not output_root.exists(),
                          f"{label} rejection closes the cgroup lease and removes run scratch")
                finally:
                    rejected.close()

        (root / "linger_probe.py").write_text(
            "import time\nprint('CGROUP_LINGER_READY', flush=True)\ntime.sleep(30)\n",
            encoding="utf-8")

        class ImmediateCgroupLease:
            def __init__(self):
                self.closed = False

            def attach_pid(self, pid):
                self.pid = pid

            def close(self):
                self.closed = True

        active_lease = ImmediateCgroupLease()
        with mock.patch.object(execution_sandbox.CgroupV2Lease, "from_environment",
                               return_value=active_lease):
            active = AgentSandbox(root, root / "linger_probe.py", [], "cgroup-close-active")
            active_proc = active.start()
            try:
                ready_line = active_proc.stdout.readline()
                check(ready_line == b"CGROUP_LINGER_READY\n" and active_proc.poll() is None,
                      "active cgroup-gated agent is running before cancellation cleanup")
            finally:
                active.close()
            check(active_lease.closed and active_proc.poll() is not None,
                  "closing an active cgroup sandbox terminates and reaps its launcher")

        no_cgroup_marker = "MA_RL_NO_CGROUP_CLOSE_DESCENDANT"
        child_code = f"import time; marker={no_cgroup_marker!r}; time.sleep(60)"
        (root / "no_cgroup_linger_probe.py").write_text(
            "import subprocess, sys, time\n"
            f"subprocess.Popen([sys.executable, '-c', {child_code!r}])\n"
            "print('NO_CGROUP_READY', flush=True)\n"
            "time.sleep(30)\n",
            encoding="utf-8")

        def find_no_cgroup_children():
            matches = []
            marker_bytes = no_cgroup_marker.encode("ascii")
            for process in Path("/proc").glob("[0-9]*"):
                try:
                    if marker_bytes in (process / "cmdline").read_bytes():
                        matches.append(int(process.name))
                except OSError:
                    pass
            return matches

        with mock.patch.object(execution_sandbox.CgroupV2Lease, "from_environment", return_value=None):
            no_cgroup = AgentSandbox(root, root / "no_cgroup_linger_probe.py", [], "close-no-cgroup")
            no_cgroup_proc = no_cgroup.start()
            try:
                ready_line = no_cgroup_proc.stdout.readline()
                check(ready_line == b"NO_CGROUP_READY\n" and no_cgroup_proc.poll() is None,
                      "no-cgroup fixture is active before close")
                no_cgroup.close()
                check(no_cgroup_proc.poll() is not None,
                      "closing an active sandbox without cgroups terminates and reaps its launcher")
                deadline = time.monotonic() + 2
                lingering = find_no_cgroup_children()
                while lingering and time.monotonic() < deadline:
                    time.sleep(0.05)
                    lingering = find_no_cgroup_children()
                check(not lingering,
                      "closing a no-cgroup sandbox tears down its isolated descendants")
            finally:
                if no_cgroup_proc.poll() is None:
                    no_cgroup_proc.kill()
                    no_cgroup_proc.wait(timeout=5)
                for pid in find_no_cgroup_children():
                    try:
                        os.kill(pid, signal.SIGKILL)
                    except ProcessLookupError:
                        pass
                no_cgroup.close()

        class CleanupSentinel:
            def __init__(self):
                self.cleaned = False

            def cleanup(self):
                self.cleaned = True

        class StubbornProcess:
            def poll(self):
                return None

            def kill(self):
                pass

            def wait(self, timeout):
                raise execution_sandbox.subprocess.TimeoutExpired("stubborn-fixture", timeout)

        incomplete = object.__new__(AgentSandbox)
        incomplete.cgroup = None
        incomplete.proc = StubbornProcess()
        incomplete._snapshot = CleanupSentinel()
        incomplete._output = CleanupSentinel()
        try:
            incomplete.close()
        except SandboxError:
            pass
        else:
            raise AssertionError("unconfirmed process cleanup removed its run directories")
        check(not incomplete._snapshot.cleaned and not incomplete._output.cleaned,
              "temporary source and output remain until process termination is confirmed")

        class RefusingCgroupLease:
            def __init__(self):
                self.close_attempts = 0

            def close(self):
                self.close_attempts += 1
                raise execution_sandbox.CgroupError("synthetic cgroup teardown refusal")

        class ReapableProcess:
            def __init__(self):
                self.killed = False
                self.waited = False

            def poll(self):
                return -9 if self.killed and self.waited else None

            def kill(self):
                self.killed = True

            def wait(self, timeout):
                self.waited = True
                return -9

        refusing_lease = RefusingCgroupLease()
        cgroup_incomplete = object.__new__(AgentSandbox)
        cgroup_incomplete.cgroup = refusing_lease
        cgroup_incomplete.proc = ReapableProcess()
        cgroup_incomplete._snapshot = CleanupSentinel()
        cgroup_incomplete._output = CleanupSentinel()
        try:
            cgroup_incomplete.close()
        except SandboxError:
            pass
        else:
            raise AssertionError("failed cgroup teardown was reported as complete")
        check(refusing_lease.close_attempts == 2 and cgroup_incomplete.proc.waited,
              "cgroup teardown is retried after the launcher is killed and reaped")
        check(cgroup_incomplete.cgroup is refusing_lease
              and not cgroup_incomplete._snapshot.cleaned
              and not cgroup_incomplete._output.cleaned,
              "failed cgroup teardown retains the lease and temporary run artifacts")

        class FailingCgroupLease:
            def __init__(self):
                self.closed = False

            def attach_pid(self, pid):
                raise RuntimeError("synthetic attachment rejection")

            def close(self):
                self.closed = True

        failing_lease = FailingCgroupLease()
        with mock.patch.object(execution_sandbox.CgroupV2Lease, "from_environment",
                               return_value=failing_lease):
            failed_gate = AgentSandbox(root, root / "gate_probe.py", [], "cgroup-attach-failure")
            try:
                try:
                    failed_gate.start()
                except SandboxUnavailable:
                    pass
                else:
                    raise AssertionError("failed cgroup attachment released the sandboxed agent")
                failed_output, _ = failed_gate.proc.communicate(timeout=5)
                check(b"CGROUP_GATED_AGENT_RAN" not in failed_output and failing_lease.closed,
                      "attachment rejection kills the blocked launcher and closes its cgroup lease")
            finally:
                failed_gate.close()

    with mock.patch.object(execution_sandbox.sys, "platform", "darwin"):
        try:
            execution_sandbox.check_runtime()
        except SandboxUnavailable:
            pass
        else:
            raise AssertionError("unsupported OS did not fail closed")
    check(True, "unsupported platforms fail closed before launching an agent")

    with mock.patch.object(execution_sandbox.sys, "platform", "win32"), \
         mock.patch.object(execution_sandbox.os, "name", "nt"), \
         mock.patch.object(execution_sandbox.subprocess, "Popen") as popen, \
         mock.patch.object(execution_sandbox.subprocess, "run") as run:
        try:
            AgentSandbox("/tmp", "/tmp/agent.py", [], "windows-disabled")
        except SandboxUnavailable:
            pass
        else:
            raise AssertionError("simulated Windows allowed AgentSandbox construction")
        check(not popen.called and not run.called,
              "simulated Windows remains fail-closed before any child or platform probe launch")

    with mock.patch.object(execution_sandbox.shutil, "which", return_value=None):
        try:
            execution_sandbox.check_runtime()
        except SandboxUnavailable:
            pass
        else:
            raise AssertionError("missing bubblewrap did not fail closed")
    check(True, "missing bubblewrap fails closed without an unsandboxed fallback")

    with mock.patch.object(execution_sandbox.shutil, "which", side_effect=lambda name: "/usr/bin/" + name), \
         mock.patch.object(execution_sandbox.subprocess, "run",
                           return_value=type("ProbeResult", (), {"returncode": 1})()):
        try:
            execution_sandbox.check_runtime()
        except SandboxUnavailable:
            pass
        else:
            raise AssertionError("failed namespace preflight did not fail closed")
    check(True, "unavailable namespace setup fails closed before agent launch")

    with tempfile.TemporaryDirectory(prefix="ma-rl-cli-sandbox-test-") as temporary:
        root = Path(temporary)
        script = root / "cli_fixture.py"
        script.write_text(
            "import os\n"
            "os.makedirs('results', exist_ok=True)\n"
            "open('results/cli.txt', 'w').write('cli artifact')\n"
            "print('CLI_SANDBOX_OK', flush=True)\n",
            encoding="utf-8")
        original_root = agent_codebase.ROOT
        entry = {"id": "sandbox-cli-fixture", "kind": "local", "path": "cli_fixture.py",
                 "title": "sandbox CLI fixture", "quick": [], "full": []}
        agent_codebase.ROOT = root
        agent_codebase.REGISTRY.append(entry)
        try:
            code = agent_codebase.cmd_run("sandbox-cli-fixture", [])
            artifact_dirs = list((root / "results" / "agent-hub-runs").glob("cli-*"))
            check(code == 0 and len(artifact_dirs) == 1
                  and (artifact_dirs[0] / "cli.txt").read_text(encoding="utf-8") == "cli artifact",
                  "direct CLI agent execution is sandboxed and returns its per-run artifact")
        finally:
            agent_codebase.REGISTRY.pop()
            agent_codebase.ROOT = original_root
    print("Sandbox regression: all checks passed.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
