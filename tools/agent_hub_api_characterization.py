#!/usr/bin/env python3
"""Characterize the local Agent Hub API without touching the configured server.

Run from the repository root (or invoke by absolute path):
    python3 tools/agent_hub_api_characterization.py

The harness starts its own HTTPS server bound only to 127.0.0.1, with discovery
turned off, a test-only bearer token, and TLS identity files in a temporary HOME.
It uses a direct, proxy-free client and never connects to a LAN/Tailscale address.
"""

import json
import os
import secrets
import socket
import ssl
import subprocess
import sys
import tempfile
import time
import urllib.error
import urllib.request
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
SERVER = ROOT / "agent_server.py"
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))
from windows_job_process import spawn_process_in_job

TEST_TOKEN = "agent-hub-characterization-test-token-2026-local-only"
POLL_TIMEOUT_SECONDS = 45
STARTUP_TIMEOUT_SECONDS = 12


class CheckFailure(RuntimeError):
    pass


def require(condition, message):
    if not condition:
        raise CheckFailure(message)


def free_loopback_port():
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as sock:
        sock.bind(("127.0.0.1", 0))
        return sock.getsockname()[1]


def make_client(certificate_path):
    # Trust only the ephemeral self-signed certificate created by this test
    # server, and verify its 127.0.0.1 subject alternative name.
    context = ssl.create_default_context(cafile=str(certificate_path))
    context.check_hostname = True
    context.verify_mode = ssl.CERT_REQUIRED
    opener = urllib.request.build_opener(
        urllib.request.ProxyHandler({}),
        urllib.request.HTTPSHandler(context=context),
    )
    return opener


def request(opener, base_url, method, path, *, token=None, body=None,
            content_type="application/json", extra_headers=None):
    headers = {}
    if token is not None:
        headers["Authorization"] = "Bearer " + token
    if extra_headers:
        headers.update(extra_headers)
    data = None
    if body is not None:
        data = body if isinstance(body, bytes) else json.dumps(body).encode("utf-8")
        if content_type:
            headers["Content-Type"] = content_type
    req = urllib.request.Request(base_url + path, data=data, headers=headers, method=method)
    try:
        with opener.open(req, timeout=5) as response:
            status, raw = response.status, response.read()
    except urllib.error.HTTPError as exc:
        status, raw = exc.code, exc.read()
    parsed = None
    if raw:
        try:
            parsed = json.loads(raw.decode("utf-8"))
        except (UnicodeDecodeError, json.JSONDecodeError):
            parsed = raw.decode("utf-8", errors="replace")
    return status, parsed


def start_local_server(temp_home, port, log_file):
    env = os.environ.copy()
    env.update({
        "HOME": str(temp_home),
        "MA_RL_AGENT_TOKEN": TEST_TOKEN,
        "MA_RL_EXECUTIONER_ONLINE_SEARCH": "0",
        "MA_RL_EXECUTIONER_PLANNER": "0",
        "PYTHONDONTWRITEBYTECODE": "1",
    })
    for name in ("MA_RL_OPENROUTER_API_KEY", "OPENROUTER_API_KEY",
                 "MA_RL_OPENROUTER_MODEL", "MA_RL_OPENROUTER_PLANNER_MODEL",
                 "MA_RL_OPENROUTER_SEARCH_ENGINE"):
        env.pop(name, None)
    # An explicit loopback address and --no-discovery keep all server sockets
    # local; a temporary HOME prevents reuse or modification of user credentials.
    command = [sys.executable, str(SERVER), "--host", "127.0.0.1", "--port", str(port),
               "--no-discovery"]
    popen_kwargs = dict(
        cwd=str(ROOT),
        env=env,
        stdin=subprocess.DEVNULL,
        stdout=log_file,
        stderr=subprocess.STDOUT,
        close_fds=True,
    )
    if os.name == "nt":
        return spawn_process_in_job(command, **popen_kwargs)
    return subprocess.Popen(command, start_new_session=True, **popen_kwargs)


def wait_for_server(process, opener, base_url, timeout_seconds):
    deadline = time.monotonic() + timeout_seconds
    last_error = "server did not become ready"
    while time.monotonic() < deadline:
        if process.poll() is not None:
            raise CheckFailure("isolated loopback server exited during startup")
        try:
            status, payload = request(opener, base_url, "GET", "/api/health",
                                      token=TEST_TOKEN)
            if status == 200 and isinstance(payload, dict) and payload.get("ok") is True:
                return
            last_error = f"startup health response was HTTP {status}"
        except (OSError, ssl.SSLError, urllib.error.URLError, TimeoutError) as exc:
            last_error = f"startup probe: {type(exc).__name__}"
        time.sleep(0.05)
    raise CheckFailure(last_error)


def run_checks(opener, base_url):
    passed = []

    status, _ = request(opener, base_url, "GET", "/api/health")
    require(status == 401, f"unauthorized health request returned HTTP {status}, expected 401")
    passed.append("unauthorized request rejected (401)")

    status, _ = request(opener, base_url, "GET", "/api/health", token="wrong-test-token")
    require(status == 401, f"wrong-token health request returned HTTP {status}, expected 401")
    passed.append("incorrect bearer token rejected (401)")

    status, health = request(opener, base_url, "GET", "/api/health", token=TEST_TOKEN)
    require(status == 200 and isinstance(health, dict), "authenticated health endpoint failed")
    require(health.get("ok") is True and health.get("service") == "agent-codebase",
            "health payload did not identify a healthy agent-codebase service")
    require(isinstance(health.get("agents"), list)
            and health.get("agent_count") == len(health["agents"]),
            "health payload agent list/count are inconsistent")
    require("independent-q" in health["agents"], "health payload omits independent-q")
    require(health.get("planner") is False and health.get("online_search") is False,
            "optional online capabilities were not disabled in the isolated test server")
    passed.append("authenticated health endpoint and catalog summary")

    status, planner_info = request(opener, base_url, "GET", "/api/planner", token=TEST_TOKEN)
    require(status == 200 and planner_info.get("enabled") is False
            and planner_info.get("project_snippets_shared") is False
            and planner_info.get("separate_run_approval_required") is True,
            "disabled planner disclosure is incomplete")
    status, disabled_draft = request(opener, base_url, "POST", "/api/tasks/draft",
                                     token=TEST_TOKEN,
                                     body={"goal": "must not be sent", "confirm_external_model": True},
                                     extra_headers={"Idempotency-Key": "api-disabled-planner-key-01"})
    require(status == 503 and isinstance(disabled_draft, dict),
            "disabled model planner accepted an outbound request")
    passed.append("provider-disabled behavior and disclosure are explicit; no planner call is possible")

    status, catalog = request(opener, base_url, "GET", "/api/agents", token=TEST_TOKEN)
    require(status == 200 and isinstance(catalog, list), "authenticated agent catalog failed")
    by_id = {entry.get("id"): entry for entry in catalog if isinstance(entry, dict)}
    require(len(by_id) == len(catalog), "catalog contains duplicate or malformed agent entries")
    require("independent-q" in by_id, "catalog omits independent-q")
    local_entries = [entry for entry in catalog if entry.get("kind") == "local"]
    external_entries = [entry for entry in catalog if entry.get("kind") == "external"]
    require(local_entries and all(entry.get("access") == "runnable" for entry in local_entries),
            "one or more local entries are not marked runnable")
    require(external_entries and all(entry.get("access") in ("install", "study")
                                     for entry in external_entries),
            "external entries are not consistently marked reference-only")
    require(by_id.get("mpe2", {}).get("kind") == "external",
            "expected external reference entry mpe2 is missing")
    passed.append(f"authenticated catalog ({len(local_entries)} runnable, "
                  f"{len(external_entries)} reference-only)")

    status, payload = request(opener, base_url, "POST", "/api/run", token=TEST_TOKEN,
                              body=b"{invalid-json", content_type="application/json")
    require(status == 400 and isinstance(payload, dict)
            and payload.get("error") == "invalid JSON body",
            f"malformed JSON behavior was HTTP {status}: {payload!r}")
    passed.append("malformed JSON rejected (400)")

    status, payload = request(opener, base_url, "POST", "/api/run", token=TEST_TOKEN,
                              body={"id": "agent-hub-characterization-no-such-agent"})
    require(status == 404 and isinstance(payload, dict)
            and payload.get("error") == "unknown agent id",
            f"unknown agent behavior was HTTP {status}: {payload!r}")
    passed.append("unknown agent rejected (404)")

    status, payload = request(opener, base_url, "GET", "/api/jobs/agent-hub-characterization-no-such-job",
                              token=TEST_TOKEN)
    require(status == 404 and isinstance(payload, dict)
            and payload.get("error") == "no such job",
            f"unknown job behavior was HTTP {status}: {payload!r}")
    passed.append("unknown job rejected (404)")

    status, payload = request(opener, base_url, "POST", "/api/run", token=TEST_TOKEN,
                              body={"id": "mpe2", "full": False})
    require(status == 400 and isinstance(payload, dict)
            and payload.get("error") == "agent is not runnable by this server",
            f"reference-only execution was HTTP {status}: {payload!r}")
    passed.append("reference-only execution blocked (400)")

    status, payload = request(opener, base_url, "POST", "/api/run", token=TEST_TOKEN,
                              body={"id": "independent-q", "full": True})
    require(status == 400 and isinstance(payload, dict)
            and payload.get("error") == "full runs are disabled in this pilot",
            f"full-budget execution was HTTP {status}: {payload!r}")
    status, jobs = request(opener, base_url, "GET", "/api/jobs", token=TEST_TOKEN)
    require(status == 200 and jobs == [],
            f"full-budget request unexpectedly created a job: HTTP {status}, {jobs!r}")
    passed.append("full-budget execution blocked before job creation (400)")

    status, started = request(opener, base_url, "POST", "/api/run", token=TEST_TOKEN,
                              body={"id": "independent-q", "full": False})
    require(status == 202 and isinstance(started, dict)
            and started.get("agent") == "independent-q"
            and isinstance(started.get("job"), str) and started["job"],
            f"valid independent-q run was not accepted: HTTP {status}, {started!r}")
    job_id = started["job"]
    passed.append("valid independent-q run accepted (202)")

    observed_states = []
    deadline = time.monotonic() + POLL_TIMEOUT_SECONDS
    terminal = None
    while time.monotonic() < deadline:
        status, job = request(opener, base_url, "GET", "/api/jobs/" + job_id,
                              token=TEST_TOKEN)
        require(status == 200 and isinstance(job, dict),
                f"job poll failed: HTTP {status}, {job!r}")
        state = job.get("status")
        if state not in observed_states:
            observed_states.append(state)
        if state in ("done", "failed", "cancelled"):
            terminal = job
            break
        require(state in ("queued", "running"), f"unexpected job state: {state!r}")
        time.sleep(0.05)
    require(terminal is not None, f"job {job_id} did not reach a terminal state in time")
    require(terminal.get("status") == "done", f"job ended in {terminal.get('status')!r}")
    require(terminal.get("exit_code") == 0,
            f"independent-q exited with {terminal.get('exit_code')!r}")
    output = terminal.get("output")
    require(isinstance(output, str) and output.strip(), "completed job has no output")
    expected_output = (
        "Lesson 1 — Independent Q-Learning, cooperative gridworld",
        "ep  6000",
        "Greedy evaluation:",
        "RESULT: coordination learned",
    )
    missing = [marker for marker in expected_output if marker not in output]
    require(not missing, f"independent-q output is missing expected markers: {missing!r}")
    passed.append("polled job through terminal done state; exit code 0 and deterministic output verified")

    status, capabilities = request(opener, base_url, "GET", "/api/capabilities", token=TEST_TOKEN)
    require(status == 200 and isinstance(capabilities, list), "capability catalog request failed")
    capability_ids = {item.get("id") for item in capabilities if isinstance(item, dict)}
    require("project.search" in capability_ids and "agent.quick.independent-q" in capability_ids,
            "capability catalog omits project search or the fixed quick agent")
    require(not any(item.get("kind") == "external" for item in capabilities),
            "reference-only external entries were exposed as capabilities")
    require(all("path" not in item and "quick" not in item for item in capabilities),
            "capability catalog leaked internal paths or command presets")
    passed.append("typed capability catalog exposes only approved local capabilities")

    status, knowledge = request(opener, base_url, "GET", "/api/knowledge/search?q=Agent%20Hub&limit=2",
                                token=TEST_TOKEN)
    require(status == 200 and isinstance(knowledge, dict)
            and isinstance(knowledge.get("results"), list) and knowledge["results"],
            f"local project knowledge search failed: HTTP {status}, {knowledge!r}")
    passed.append("authenticated project knowledge search returns bounded local source snippets")

    bad_plan = {"steps": [{"id": "unsafe", "capability_id": "agent.quick.independent-q",
                            "input": {"command": "id"}}]}
    status, payload = request(opener, base_url, "POST", "/api/tasks", token=TEST_TOKEN,
                              body=bad_plan, extra_headers={"Idempotency-Key": "api-invalid-task-key-01"})
    require(status == 400 and isinstance(payload, dict),
            f"caller-supplied agent arguments were not rejected: HTTP {status}, {payload!r}")
    passed.append("task plan rejects arbitrary quick-agent arguments")

    task_plan = {"max_parallel": 2, "steps": [{
        "id": "knowledge", "capability_id": "project.search",
        "input": {"query": "Executioner", "max_results": 2}, "depends_on": [],
    }]}
    idempotency_key = "api-characterization-task-2026-01"
    status, submitted = request(opener, base_url, "POST", "/api/tasks", token=TEST_TOKEN,
                                body=task_plan, extra_headers={"Idempotency-Key": idempotency_key})
    require(status == 201 and isinstance(submitted, dict) and submitted.get("created") is True,
            f"valid task plan was not accepted: HTTP {status}, {submitted!r}")
    task_id = submitted["task"]["id"]
    require(submitted["task"].get("status") == "awaiting_approval",
            "new task did not wait for explicit approval")
    status, repeated = request(opener, base_url, "POST", "/api/tasks", token=TEST_TOKEN,
                               body=task_plan, extra_headers={"Idempotency-Key": idempotency_key})
    require(status == 200 and repeated.get("created") is False
            and repeated.get("task", {}).get("id") == task_id,
            "an identical idempotent retry created a second task")
    passed.append("task creation is approval-gated and safe to retry with one idempotency key")

    status, approved = request(opener, base_url, "POST", f"/api/tasks/{task_id}/approve",
                               token=TEST_TOKEN, body=b"", content_type=None)
    require(status == 202 and isinstance(approved, dict),
            f"explicit task approval failed: HTTP {status}, {approved!r}")
    task = None
    deadline = time.monotonic() + 10
    while time.monotonic() < deadline:
        status, task = request(opener, base_url, "GET", f"/api/tasks/{task_id}", token=TEST_TOKEN)
        require(status == 200 and isinstance(task, dict), f"task poll failed: HTTP {status}, {task!r}")
        if task.get("status") in ("succeeded", "failed", "partial", "cancelled", "expired", "interrupted"):
            break
        time.sleep(0.05)
    require(task and task.get("status") == "succeeded",
            f"approved project-search task did not succeed: {task!r}")
    require(task["steps"][0].get("status") == "succeeded"
            and "path" in task["steps"][0].get("output_tail", ""),
            "task result omitted the bounded project-search output")
    passed.append("approved task reports terminal per-step progress and result")

    return passed, observed_states, output


def main():
    if not SERVER.is_file():
        print(f"FAIL: expected server source at {SERVER}", file=sys.stderr)
        return 1
    if len(TEST_TOKEN.encode("utf-8")) < 32:
        print("FAIL: test token does not meet the server's minimum length", file=sys.stderr)
        return 1

    process = None
    with tempfile.TemporaryDirectory(prefix="ma-rl-agent-hub-api-test-") as temp_dir:
        temp_root = Path(temp_dir)
        temp_home = temp_root / "home"
        temp_home.mkdir(mode=0o700)
        log_path = temp_root / "server.log"
        port = free_loopback_port()
        base_url = f"https://127.0.0.1:{port}"
        cert_path = temp_home / ".ma-rl-agent-server" / "tls-cert.pem"

        with log_path.open("w", encoding="utf-8") as log_file:
            process = start_local_server(temp_home, port, log_file)
            try:
                deadline = time.monotonic() + STARTUP_TIMEOUT_SECONDS
                while time.monotonic() < deadline and process.poll() is None and not cert_path.is_file():
                    time.sleep(0.05)
                require(process.poll() is None, "isolated loopback server exited during startup")
                require(cert_path.is_file(), "isolated server did not create its temporary TLS certificate")
                opener = make_client(cert_path)
                wait_for_server(process, opener, base_url, STARTUP_TIMEOUT_SECONDS)
                passed, states, output = run_checks(opener, base_url)
            except Exception as exc:
                print(f"FAIL: {exc}", file=sys.stderr)
                if process.poll() is not None:
                    log_file.flush()
                    log = log_path.read_text(encoding="utf-8", errors="replace").strip()
                    if log:
                        print("--- isolated server log ---", file=sys.stderr)
                        print(log, file=sys.stderr)
                return 1
            finally:
                if process.poll() is None:
                    process.terminate()
                    try:
                        process.wait(timeout=5)
                    except subprocess.TimeoutExpired:
                        process.kill()
                        process.wait(timeout=5)

    for check in passed:
        print(f"PASS: {check}")
    print("Observed job states: " + " -> ".join(str(state) for state in states))
    print("Output summary: " + " | ".join(line.strip() for line in output.splitlines()
                                           if line.startswith(("Greedy evaluation:", "RESULT:"))))
    print(f"PASS: Agent Hub API characterization completed on {base_url}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
