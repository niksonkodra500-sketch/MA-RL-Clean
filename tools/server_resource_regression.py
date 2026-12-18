#!/usr/bin/env python3
"""Deterministic checks for MA-RL server authorization and resource bounds."""
from pathlib import Path
import http.client
import json
import os
import signal
import sys
import threading
import tempfile
import time

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import agent_server


def check(condition, message):
    if not condition:
        raise AssertionError(message)
    print(f"PASS: {message}")


def main():
    check(agent_server.is_runnable_entry({"kind": "local", "id": "local"}),
          "local entries without an override retain the runnable default")
    check(not agent_server.is_runnable_entry({"kind": "local", "access": "install"}),
          "local entries marked install cannot execute")
    check(not agent_server.is_runnable_entry({"kind": "local", "access": "study"}),
          "local entries marked study cannot execute")
    check(not agent_server.is_runnable_entry({"kind": "external", "access": "runnable"}),
          "external entries cannot execute even if mislabeled runnable")
    try:
        agent_server._graceful_stop_signal(signal.SIGTERM, None)
    except KeyboardInterrupt:
        check(True, "SIGTERM enters the same graceful cleanup path as Ctrl-C")
    else:
        raise AssertionError("SIGTERM handler did not request graceful cleanup")

    original_limit = agent_server.MAX_RETAINED_JOBS
    try:
        agent_server.MAX_RETAINED_JOBS = 3
        agent_server.JOBS.clear()
        agent_server.JOBS.update({
            "old": {"status": "done"},
            "active": {"status": "running"},
            "recent": {"status": "done"},
        })
        with agent_server.LOCK:
            room_made = agent_server._make_room_for_job_locked()
        check(room_made and "old" not in agent_server.JOBS,
              "job history evicts the oldest terminal record first")
        check("active" in agent_server.JOBS and "recent" in agent_server.JOBS,
              "job history never evicts active work or newer completed work first")
        agent_server.JOBS.clear()
        agent_server.JOBS.update({"one": {"status": "running"}, "two": {"status": "queued"},
                                  "three": {"status": "running"}})
        with agent_server.LOCK:
            no_room = not agent_server._make_room_for_job_locked()
        check(no_room and len(agent_server.JOBS) == 3,
              "job admission refuses to evict active work when the history is full")
    finally:
        agent_server.MAX_RETAINED_JOBS = original_limit
        agent_server.JOBS.clear()

    original_root = agent_server.ROOT
    try:
        with tempfile.TemporaryDirectory(prefix="ma-rl-output-test-") as temporary:
            root = Path(temporary)
            agent_server.ROOT = root
            host_control = root.parent / f"{root.name}-host-control.txt"
            host_control.write_text("host-only control", encoding="utf-8")
            script = r'''import os, socket, sys
sys.stdout.write("BEGIN" + "x" * 500000 + "TAILMARKER\n")
try:
    with open(__file__, "w", encoding="utf-8") as source:
        source.write("changed")
    print("SOURCE_WRITABLE")
except OSError:
    print("SOURCE_READ_ONLY")
print("ENV_SECRET=" + str(os.environ.get("SANDBOX_TEST_SECRET", "<missing>")))
try:
    with open(__HOST_CONTROL_PATH__, "r", encoding="utf-8") as control:
        control.read()
    print("HOST_CONTROL_READABLE")
except OSError:
    print("HOST_CONTROL_BLOCKED")
print("ONLY_LOOPBACK=" + str(all(name == "lo" for _, name in socket.if_nameindex())))
cap_eff = next(line.split()[1] for line in open("/proc/self/status") if line.startswith("CapEff:"))
print("CAPS_DROPPED=" + str(int(cap_eff, 16) == 0))
try:
    socket.create_connection(("1.1.1.1", 53), timeout=0.25)
except OSError:
    print("NETWORK_BLOCKED")
else:
    print("NETWORK_AVAILABLE")
os.makedirs("results", exist_ok=True)
open("results/legacy.txt", "w", encoding="utf-8").write("legacy artifact")
'''.replace("__HOST_CONTROL_PATH__", repr(str(host_control)))
            (root / "emit.py").write_text(script, encoding="utf-8")
            job_id = "bounded-output"
            agent_server.JOBS[job_id] = {
                "id": job_id, "agent": "fixture", "status": "queued", "output": "",
                "exit_code": None, "started": 0, "finished": None,
            }
            previous_secret = os.environ.get("SANDBOX_TEST_SECRET")
            had_secret = "SANDBOX_TEST_SECRET" in os.environ
            os.environ["SANDBOX_TEST_SECRET"] = "host-only-canary"
            try:
                agent_server.run_job(job_id, {"path": "emit.py", "quick": [], "full": []}, False)
            finally:
                if had_secret:
                    os.environ["SANDBOX_TEST_SECRET"] = previous_secret
                else:
                    os.environ.pop("SANDBOX_TEST_SECRET", None)
                host_control.unlink(missing_ok=True)
            output = agent_server.JOBS[job_id]["output"]
            check(agent_server.JOBS[job_id]["status"] == "done"
                  and agent_server.JOBS[job_id]["exit_code"] == 0,
                  "bounded output fixture completes as a normal job")
            check(len(output.encode("utf-8")) <= agent_server.MAX_JOB_OUTPUT_BYTES,
                  "captured output remains within the configured byte limit")
            check("TAILMARKER" in output and "BEGIN" not in output,
                  "capture retains the useful tail instead of buffering all stdout")
            required = ["SOURCE_READ_ONLY", "ENV_SECRET=<missing>", "HOST_CONTROL_BLOCKED",
                        "ONLY_LOOPBACK=True", "CAPS_DROPPED=True", "NETWORK_BLOCKED"]
            missing = [item for item in required if item not in output]
            check(not missing,
                  f"legacy /api/run enforces source, environment, host, capability, and network isolation (missing={missing})")
            check((root / "emit.py").read_text(encoding="utf-8") == script,
                  "legacy /api/run cannot modify its registered agent source")
            artifact_dirs = list((root / "results" / "agent-hub-runs").glob("job-bounded-output"))
            check(len(artifact_dirs) == 1
                  and (artifact_dirs[0] / "legacy.txt").read_text(encoding="utf-8") == "legacy artifact"
                  and "Artifacts saved: results/agent-hub-runs/job-bounded-output" in output,
                  "legacy API runner persists artifacts under a unique per-run path")
    finally:
        agent_server.ROOT = original_root
        agent_server.JOBS.clear()

    if os.name == "posix":
        original_root = agent_server.ROOT
        try:
            with tempfile.TemporaryDirectory(prefix="ma-rl-child-cleanup-test-") as temporary:
                root = Path(temporary)
                agent_server.ROOT = root
                (root / "spawn.py").write_text(
                    "import subprocess, sys\n"
                    "subprocess.Popen([sys.executable, '-c', 'import time; marker=\"MA_RL_SANDBOX_CHILD_CLEANUP\"; time.sleep(60)'])\n"
                    "print('CHILD_STARTED', flush=True)\n",
                    encoding="utf-8")
                job_id = "orphan-child-cleanup"
                agent_server.JOBS[job_id] = {
                    "id": job_id, "agent": "fixture", "status": "queued", "output": "",
                    "exit_code": None, "started": 0, "finished": None,
                }
                agent_server.run_job(job_id, {"path": "spawn.py", "quick": [], "full": []}, False)
                leaked_reader = any(thread.name == f"job-output-{job_id}"
                                    for thread in threading.enumerate())
                check(not leaked_reader,
                      "job cleanup terminates descendant processes that retain stdout")
                marker = b"MA_RL_SANDBOX_CHILD_CLEANUP"
                lingering = []
                for process in Path("/proc").glob("[0-9]*"):
                    try:
                        if marker in (process / "cmdline").read_bytes():
                            lingering.append(process.name)
                    except OSError:
                        pass
                check(not lingering,
                      "PID-namespace teardown reaps detached descendants after the agent exits")
        finally:
            agent_server.ROOT = original_root
            agent_server.JOBS.clear()

    original_root = agent_server.ROOT
    try:
        with tempfile.TemporaryDirectory(prefix="ma-rl-shutdown-test-") as temporary:
            root = Path(temporary)
            agent_server.ROOT = root
            (root / "slow.py").write_text(
                "import os, time\n"
                "os.makedirs('results', exist_ok=True)\n"
                "open('results/started.txt', 'w').write('started')\n"
                "print('AGENT_STARTED', flush=True)\n"
                "time.sleep(60)\n"
                "print('SHOULD_NOT_FINISH', flush=True)\n",
                encoding="utf-8")
            job_id = "graceful-shutdown"
            cancel_event = threading.Event()
            worker = threading.Thread(target=agent_server.run_job,
                                      args=(job_id, {"path": "slow.py", "quick": [], "full": []},
                                            False, cancel_event), daemon=True)
            agent_server.JOBS[job_id] = {
                "id": job_id, "agent": "fixture", "status": "queued", "output": "",
                "exit_code": None, "started": 0, "finished": None,
            }
            agent_server.JOB_CANCEL_EVENTS[job_id] = cancel_event
            agent_server.JOB_WORKERS[job_id] = worker
            worker.start()
            deadline = time.monotonic() + 5
            while time.monotonic() < deadline and agent_server.JOBS[job_id]["status"] != "running":
                time.sleep(0.02)
            time.sleep(0.5)
            check(agent_server.JOBS[job_id]["status"] == "running",
                  "graceful-shutdown fixture entered its isolated agent run")
            remaining = agent_server.shutdown_active_work(timeout=8)
            result = agent_server.JOBS[job_id]
            check(not remaining and not worker.is_alive()
                  and result["status"] == "done"
                  and "INTERRUPTED: server shutdown requested" in result["output"]
                  and "SHOULD_NOT_FINISH" not in result["output"],
                  "graceful shutdown stops the legacy run and records an interrupted result")
            artifact_dirs = list((root / "results" / "agent-hub-runs").glob("job-graceful-shutdown"))
            check(len(artifact_dirs) == 1
                  and (artifact_dirs[0] / "started.txt").read_text(encoding="utf-8") == "started",
                  "a cancelled run retains its isolated partial artifact without overwriting project results")
            check(job_id not in agent_server.JOB_CANCEL_EVENTS
                  and job_id not in agent_server.JOB_WORKERS,
                  "graceful shutdown removes completed job-control handles")
    finally:
        agent_server.ROOT = original_root
        agent_server.JOBS.clear()
        agent_server.JOB_CANCEL_EVENTS.clear()
        agent_server.JOB_WORKERS.clear()
        agent_server.SHUTTING_DOWN = False

    server = agent_server.LanHTTPServer(("127.0.0.1", 0), agent_server.Handler, "test-token")
    try:
        acquired = [server._request_slots.acquire(blocking=False)
                    for _ in range(agent_server.MAX_HTTP_WORKERS)]
        check(all(acquired), "HTTP server admits its configured worker capacity")
        check(not server._request_slots.acquire(blocking=False),
              "HTTP server worker semaphore rejects excess concurrent handlers")
        for _ in acquired:
            server._request_slots.release()
    finally:
        server.server_close()
    server = agent_server.LanHTTPServer(("127.0.0.1", 0), agent_server.Handler, "test-token")
    server_thread = threading.Thread(target=server.serve_forever, daemon=True)
    server_thread.start()
    try:
        entry = next(item for item in agent_server.REGISTRY if agent_server.is_runnable_entry(item))
        with agent_server.LOCK:
            agent_server.SHUTTING_DOWN = True
            jobs_before = len(agent_server.JOBS)
        connection = http.client.HTTPConnection("127.0.0.1", server.server_address[1], timeout=3)
        body = json.dumps({"id": entry["id"]})
        connection.request("POST", "/api/run", body=body, headers={
            "Authorization": "Bearer test-token", "Content-Type": "application/json",
        })
        response = connection.getresponse()
        payload = json.loads(response.read().decode("utf-8"))
        connection.close()
        with agent_server.LOCK:
            no_new_job = len(agent_server.JOBS) == jobs_before
        check(response.status == 503 and "no new run was started" in payload.get("error", "")
              and no_new_job,
              "authenticated run API rejects new work after graceful shutdown begins")
    finally:
        with agent_server.LOCK:
            agent_server.SHUTTING_DOWN = False
        server.shutdown()
        server.server_close()
        server_thread.join(timeout=3)

    print("Server resource regression: all checks passed.")


if __name__ == "__main__":
    main()
