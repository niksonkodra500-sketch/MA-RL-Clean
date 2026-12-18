#!/usr/bin/env python3
"""Isolated regression tests for the MA-RL Executioner core.

All test agents are temporary scripts inside a temporary directory. No project
agent is launched, no network socket is opened, and no user server state is read.
Run from the project root: python3 tools/executioner_regression.py
"""

import json
import hashlib
import re
import sqlite3
import sys
import tempfile
import time
from pathlib import Path
from threading import BoundedSemaphore

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from executioner import (Executioner, ExecutionerError, IdempotencyConflict,
                         search_project)


def require(condition, message):
    if not condition:
        raise AssertionError(message)


def make_registry(root):
    scripts = {
        "agent_a.py": (
            "import time\n"
            "print('START:' + str(time.monotonic()), flush=True)\n"
            "time.sleep(0.7)\n"
            "print('END:' + str(time.monotonic()), flush=True)\n"
        ),
        "agent_b.py": (
            "import time\n"
            "print('START:' + str(time.monotonic()), flush=True)\n"
            "time.sleep(0.7)\n"
            "print('END:' + str(time.monotonic()), flush=True)\n"
        ),
        "agent_fail.py": "raise SystemExit(7)\n",
        "agent_slow.py": "import time\ntime.sleep(20)\nprint('SHOULD_NOT_FINISH')\n",
        "agent_next.py": "print('NEXT_RAN')\n",
        "agent_artifact.py": (
            "import os\n"
            "try:\n"
            "    open(__file__, 'w').write('changed')\n"
            "    print('SOURCE_WRITABLE')\n"
            "except OSError:\n"
            "    print('SOURCE_READ_ONLY')\n"
            "os.makedirs('results', exist_ok=True)\n"
            "open('results/artifact.txt', 'w').write('executioner artifact')\n"
            "print('ARTIFACT_CREATED', flush=True)\n"
        ),
    }
    for name, source in scripts.items():
        (root / name).write_text(source, encoding="utf-8")
    return [
        {"id": "test-a", "kind": "local", "path": "agent_a.py", "title": "test A", "quick": []},
        {"id": "test-b", "kind": "local", "path": "agent_b.py", "title": "test B", "quick": []},
        {"id": "test-fail", "kind": "local", "path": "agent_fail.py", "title": "failing test", "quick": []},
        {"id": "test-slow", "kind": "local", "path": "agent_slow.py", "title": "slow test", "quick": []},
        {"id": "test-next", "kind": "local", "path": "agent_next.py", "title": "dependent test", "quick": []},
        {"id": "test-artifact", "kind": "local", "path": "agent_artifact.py", "title": "artifact test", "quick": []},
        {"id": "reference-only", "kind": "external", "path": "external/reference", "title": "locked reference", "access": "study"},
    ]


def wait_terminal(executioner, task_id, timeout=10):
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        task = executioner.get_task(task_id)
        if task["status"] in {"succeeded", "failed", "partial", "cancelled", "expired", "interrupted"}:
            return task
        time.sleep(0.04)
    raise AssertionError(f"task {task_id} did not reach a terminal state")


def main():
    passed = []
    with tempfile.TemporaryDirectory(prefix="ma-rl-executioner-test-") as temp:
        root = Path(temp)
        (root / "README.md").write_text(
            "Executioner knowledge retrieval uses approved local project documentation.\n",
            encoding="utf-8")
        registry = make_registry(root)
        db_path = root / "private" / "executioner.sqlite3"
        executioner = Executioner(db_path, root, registry, BoundedSemaphore(2))

        legacy_db_path = root / "private" / "legacy.sqlite3"
        legacy_plan = {"max_parallel": 1, "steps": [{
            "id": "legacy", "capability_id": "project.search",
            "input": {"query": "Executioner", "max_results": 5}, "depends_on": [],
        }]}
        legacy_plan_json = json.dumps(legacy_plan, separators=(",", ":"), sort_keys=True)
        with sqlite3.connect(legacy_db_path) as legacy_db:
            legacy_db.executescript("""
                CREATE TABLE tasks (
                    task_id TEXT PRIMARY KEY, idempotency_key TEXT NOT NULL UNIQUE,
                    plan_hash TEXT NOT NULL, plan_json TEXT NOT NULL, status TEXT NOT NULL,
                    approval_state TEXT NOT NULL, created_at REAL NOT NULL, updated_at REAL NOT NULL,
                    started_at REAL, finished_at REAL
                );
                CREATE TABLE steps (
                    task_id TEXT NOT NULL, step_id TEXT NOT NULL, capability_id TEXT NOT NULL,
                    depends_on_json TEXT NOT NULL, status TEXT NOT NULL,
                    output_tail TEXT NOT NULL DEFAULT '', exit_code INTEGER,
                    started_at REAL, finished_at REAL, PRIMARY KEY(task_id, step_id)
                );
            """)
            legacy_db.execute(
                "INSERT INTO tasks VALUES(?,?,?,?,?,?,?,?,?,?)",
                ("aabbccddeeff", "legacy-migration-key-001", hashlib.sha256(
                    legacy_plan_json.encode("utf-8")).hexdigest(), legacy_plan_json, "succeeded",
                 "approved", 1.0, 1.0, 1.0, 1.0))
            legacy_db.execute(
                "INSERT INTO steps VALUES(?,?,?,?,?,?,?,?,?)",
                ("aabbccddeeff", "legacy", "project.search", "[]", "succeeded", "legacy output", 0, 1.0, 1.0))
        migrated = Executioner(legacy_db_path, root, registry, BoundedSemaphore(2))
        legacy_task = migrated.get_task("aabbccddeeff")
        require(legacy_task["status"] == "succeeded"
                and legacy_task["steps"][0]["input_bindings"] == []
                and legacy_task["steps"][0]["resolved_input"] is None,
                "pre-dataflow task database migration lost or changed an existing task")
        passed.append("existing task databases migrate to resolved-input storage without losing task history")

        search = search_project(root, "Executioner knowledge", 3)
        require(search["results"] and search["results"][0]["path"] == "README.md",
                "project knowledge search failed to rank a matching README")
        passed.append("project knowledge search is local, bounded, and ranked")

        bad_requests = [
            {"steps": [{"id": "x", "capability_id": "agent.quick.test-a", "input": {"command": "id"}}]},
            {"steps": [{"id": "x", "capability_id": "agent.quick.reference-only", "input": {}}]},
            {"steps": [{"id": "x", "capability_id": "agent.quick.test-a", "input": {}, "depends_on": ["y"]}]},
            {"steps": [
                {"id": "x", "capability_id": "agent.quick.test-a", "input": {}, "depends_on": ["y"]},
                {"id": "y", "capability_id": "agent.quick.test-b", "input": {}, "depends_on": ["x"]},
            ]},
            {"steps": [{"id": "x", "capability_id": "agent.quick.test-a", "input": {}}], "max_parallel": 99},
            {"steps": [{"id": "x", "capability_id": "agent.quick.test-a", "input": {}, "command": "id"}]},
            {"steps": [
                {"id": "source", "capability_id": "project.search", "input": {"query": "Executioner"}},
                {"id": "target", "capability_id": "project.search", "input": {},
                 "input_bindings": [{"target": "query", "source_step": "source",
                                     "source_field": "top_result_path"}]},
            ]},
            {"steps": [
                {"id": "source", "capability_id": "project.search", "input": {"query": "Executioner"}},
                {"id": "target", "capability_id": "project.search", "input": {}, "depends_on": ["source"],
                 "input_bindings": [{"target": "query", "source_step": "source",
                                     "source_field": "snippet"}]},
            ]},
            {"steps": [
                {"id": "source", "capability_id": "project.search", "input": {"query": "Executioner"}},
                {"id": "target", "capability_id": "agent.quick.test-next", "input": {},
                 "depends_on": ["source"],
                 "input_bindings": [{"target": "query", "source_step": "source",
                                     "source_field": "top_result_path"}]},
            ]},
        ]
        for request in bad_requests:
            try:
                executioner.create_task(request, "validation-test-key-0001")
            except ExecutionerError:
                continue
            raise AssertionError(f"unsafe or invalid request accepted: {request!r}")
        passed.append("unknown/reference capabilities, arbitrary args, malformed dependencies, cycles, and excessive parallelism rejected")

        dataflow_plan = {"max_parallel": 2, "steps": [
            {"id": "seed", "capability_id": "project.search",
             "input": {"query": "Executioner", "max_results": 3}, "depends_on": []},
            {"id": "follow", "capability_id": "project.search", "input": {"max_results": 2},
             "depends_on": ["seed"],
             "input_bindings": [{"target": "query", "source_step": "seed",
                                 "source_field": "top_result_path"}]},
        ]}
        dataflow_task, _ = executioner.create_task(dataflow_plan, "dataflow-plan-key-0001")
        require(dataflow_task["status"] == "awaiting_approval"
                and dataflow_task["steps"][1]["resolved_input"] is None
                and dataflow_task["steps"][1]["input_bindings"][0]["source_field"] == "top_result_path",
                "dataflow was not held for review or its source binding was not persisted")
        executioner.approve_task(dataflow_task["id"])
        dataflow_result = wait_terminal(executioner, dataflow_task["id"])
        require(dataflow_result["status"] == "succeeded"
                and dataflow_result["steps"][1]["resolved_input"] == {
                    "query": "README.md", "max_results": 2},
                "validated output was not resolved, persisted, and used by the dependent search")
        passed.append("direct-dependency search output is resolved, revalidated, and persisted for local dataflow")

        missing_source_plan = {"max_parallel": 1, "steps": [
            {"id": "seed", "capability_id": "project.search",
             "input": {"query": "absentmarker"}, "depends_on": []},
            {"id": "follow", "capability_id": "project.search", "input": {},
             "depends_on": ["seed"],
             "input_bindings": [{"target": "query", "source_step": "seed",
                                 "source_field": "top_result_path"}]},
        ]}
        missing_task, _ = executioner.create_task(missing_source_plan, "dataflow-empty-key-0001")
        executioner.approve_task(missing_task["id"])
        missing_result = wait_terminal(executioner, missing_task["id"])
        require(missing_result["status"] == "partial"
                and missing_result["steps"][1]["status"] == "failed"
                and "resolved project.search query" in missing_result["steps"][1]["output_tail"],
                "empty binding value did not fail before dispatching the dependent search")
        passed.append("missing or out-of-range bound values fail before dependent dispatch")

        plan = {"max_parallel": 2, "steps": [
            {"id": "a", "capability_id": "agent.quick.test-a", "input": {}, "depends_on": []},
            {"id": "b", "capability_id": "agent.quick.test-b", "input": {}, "depends_on": []},
        ]}
        task, created = executioner.create_task(plan, "parallel-plan-key-0001")
        require(created and task["status"] == "awaiting_approval",
                "new task was not held for explicit approval")
        duplicate, duplicate_created = executioner.create_task(plan, "parallel-plan-key-0001")
        require(not duplicate_created and duplicate["id"] == task["id"],
                "same idempotency key and plan created a duplicate task")
        changed_plan = {"max_parallel": 1, "steps": plan["steps"][:1]}
        try:
            executioner.create_task(changed_plan, "parallel-plan-key-0001")
        except IdempotencyConflict:
            pass
        else:
            raise AssertionError("reused idempotency key with a different plan was accepted")
        require(all(step["status"] == "pending" for step in task["steps"]),
                "agent ran before explicit approval")
        passed.append("task creation is approval-gated and idempotent")

        executioner.approve_task(task["id"])
        completed = wait_terminal(executioner, task["id"])
        require(completed["status"] == "succeeded", f"parallel task ended as {completed['status']}")
        outputs = [step["output_tail"] for step in completed["steps"]]
        starts = [float(value) for output in outputs for value in re.findall(r"START:([0-9.]+)", output)]
        ends = [float(value) for output in outputs for value in re.findall(r"END:([0-9.]+)", output)]
        require(len(starts) == 2 and len(ends) == 2 and max(starts) < min(ends),
                "independent allowed agents did not overlap in execution")
        passed.append("two independent allowed agents ran concurrently and their bounded results were aggregated")

        existing_results = root / "results"
        existing_results.mkdir(exist_ok=True)
        (existing_results / "prior.txt").write_text("keep", encoding="utf-8")
        artifact_source = (root / "agent_artifact.py").read_text(encoding="utf-8")
        artifact_task, _ = executioner.create_task({"max_parallel": 1, "steps": [
            {"id": "artifact", "capability_id": "agent.quick.test-artifact", "input": {}, "depends_on": []},
        ]}, "artifact-plan-key-0001")
        executioner.approve_task(artifact_task["id"])
        artifact_result = wait_terminal(executioner, artifact_task["id"])
        artifact_step = artifact_result["steps"][0]
        match = re.search(r"Artifacts saved: (results/agent-hub-runs/[A-Za-z0-9_-]+)",
                          artifact_step["output_tail"])
        require(artifact_result["status"] == "succeeded" and match
                and "SOURCE_READ_ONLY" in artifact_step["output_tail"]
                and "SOURCE_WRITABLE" not in artifact_step["output_tail"],
                "Executioner capability did not run in the read-only sandbox or return an artifact path")
        artifact_path = root / match.group(1) / "artifact.txt"
        require(artifact_path.read_text(encoding="utf-8") == "executioner artifact"
                and (existing_results / "prior.txt").read_text(encoding="utf-8") == "keep"
                and (root / "agent_artifact.py").read_text(encoding="utf-8") == artifact_source,
                "sandboxed Executioner artifact handling modified prior results or source")
        passed.append("Executioner capabilities run read-only and retain output in isolated, non-overwriting per-run artifact paths")

        dependency_plan = {"max_parallel": 2, "steps": [
            {"id": "fails", "capability_id": "agent.quick.test-fail", "input": {}, "depends_on": []},
            {"id": "blocked", "capability_id": "agent.quick.test-next", "input": {}, "depends_on": ["fails"]},
        ]}
        dependent_task, _ = executioner.create_task(dependency_plan, "dependency-plan-key-0001")
        executioner.approve_task(dependent_task["id"])
        dependent_result = wait_terminal(executioner, dependent_task["id"])
        step_states = {step["id"]: step["status"] for step in dependent_result["steps"]}
        require(dependent_result["status"] == "failed"
                and step_states == {"fails": "failed", "blocked": "skipped"},
                f"dependency failure was not handled safely: {step_states!r}")
        passed.append("failed dependency prevents downstream dispatch")

        slow_task, _ = executioner.create_task({"max_parallel": 1, "steps": [
            {"id": "slow", "capability_id": "agent.quick.test-slow", "input": {}, "depends_on": []},
        ]}, "cancel-plan-key-0001")
        executioner.approve_task(slow_task["id"])
        deadline = time.monotonic() + 4
        while time.monotonic() < deadline:
            state = executioner.get_task(slow_task["id"])
            if state["status"] == "running":
                break
            time.sleep(0.02)
        executioner.cancel_task(slow_task["id"])
        cancelled = wait_terminal(executioner, slow_task["id"])
        require(cancelled["status"] == "cancelled", f"cancellation ended as {cancelled['status']}")
        require("SHOULD_NOT_FINISH" not in cancelled["steps"][0]["output_tail"],
                "cancelled process continued to normal completion")
        passed.append("cancellation stops a running process group and returns a terminal state")

        shutdown_task, _ = executioner.create_task({"max_parallel": 1, "steps": [
            {"id": "shutdown", "capability_id": "agent.quick.test-slow", "input": {}, "depends_on": []},
        ]}, "shutdown-plan-key-0001")
        executioner.approve_task(shutdown_task["id"])
        deadline = time.monotonic() + 4
        while time.monotonic() < deadline:
            if executioner.get_task(shutdown_task["id"])["status"] == "running":
                break
            time.sleep(0.02)
        lingering = executioner.shutdown(timeout=8)
        interrupted = wait_terminal(executioner, shutdown_task["id"])
        require(not lingering and interrupted["status"] == "interrupted"
                and interrupted["steps"][0]["status"] == "interrupted"
                and "SHOULD_NOT_FINISH" not in interrupted["steps"][0]["output_tail"],
                "graceful shutdown did not stop and record its active agent process")
        require(any(event["event"] == "server_shutdown_requested" for event in interrupted["events"]),
                "graceful shutdown request was not recorded in the task audit trail")
        passed.append("graceful shutdown terminates active work and persists an interrupted, non-resumed task")

        restored = Executioner(db_path, root, registry, BoundedSemaphore(2))
        require(restored.get_task(task["id"])["status"] == "succeeded",
                "terminal task state did not persist across Executioner restart")
        require(restored.get_task(shutdown_task["id"])["status"] == "interrupted",
                "interrupted task was automatically restarted after service reconstruction")
        require(any(event["event"] == "plan_approved" for event in restored.get_task(task["id"])["events"]),
                "metadata audit events were not persisted")
        passed.append("task state and metadata-only audit events persist across service restart")

    for item in passed:
        print("PASS:", item)
    print(f"PASS: {len(passed)} Executioner regression groups completed")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
