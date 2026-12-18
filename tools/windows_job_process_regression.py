#!/usr/bin/env python3
"""Mocked contract tests for Windows Job Object ownership; no Windows process is launched."""
from __future__ import annotations

import os
import subprocess
import sys
from unittest import mock

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)

import agent_codebase
import execution_sandbox
import windows_job_process as wjp


def check(condition, message):
    if not condition:
        raise AssertionError(message)
    print("PASS:", message)


class FakeProcess:
    def __init__(self, calls, pid=4242):
        self.calls = calls
        self.pid = pid
        self.returncode = None

    def poll(self):
        return self.returncode

    def wait(self, timeout=None):
        self.calls.append(("process.wait", timeout))
        if self.returncode is None:
            self.returncode = 0
        return self.returncode

    def terminate(self):
        self.calls.append(("process.terminate",))
        self.returncode = -15

    def kill(self):
        self.calls.append(("process.kill",))
        self.returncode = -9

    def communicate(self, input=None, timeout=None):
        self.calls.append(("process.communicate", input, timeout))
        self.returncode = 0
        return b"", b""


class FakeApi:
    def __init__(self, calls, fail_at=None):
        self.calls = calls
        self.fail_at = fail_at

    def _record(self, operation, *args):
        self.calls.append((operation, *args))
        if self.fail_at == operation:
            raise wjp.WindowsJobError(f"synthetic {operation} failure")

    def create_kill_on_close_job(self):
        self._record("job.create_kill_on_close")
        return 9001

    def assign_process(self, job_handle, pid):
        self._record("job.assign", job_handle, pid)

    def resume_initial_thread(self, pid):
        self._record("thread.resume", pid)

    def terminate_job(self, job_handle, exit_code=1):
        self._record("job.terminate", job_handle, exit_code)

    def close_handle(self, handle):
        self._record("handle.close", handle)


def fake_popen_factory(calls, process, captured):
    def popen(args, **kwargs):
        calls.append(("process.create", args))
        captured.update(kwargs)
        return process
    return popen


def check_launch_order_and_job_termination():
    calls = []
    captured = {}
    process = FakeProcess(calls)
    api = FakeApi(calls)
    owned = wjp._spawn_with_job_api(
        ["fixture.exe"], api, fake_popen_factory(calls, process, captured),
        cwd="C:/fixture", creationflags=0x00000200)
    operations = [entry[0] for entry in calls]
    check(captured["creationflags"] & wjp.CREATE_SUSPENDED,
          "process creation requests CREATE_SUSPENDED")
    check(operations.index("process.create") < operations.index("job.create_kill_on_close")
          < operations.index("job.assign") < operations.index("thread.resume"),
          "Job Object assignment occurs before the initial thread is resumed")

    owned.terminate()
    check(("job.terminate", 9001, 1) in calls and ("process.terminate",) not in calls,
          "termination targets the whole Job Object rather than only the parent")
    process.returncode = -1
    owned.wait(timeout=2)
    check(calls[-1] == ("handle.close", 9001),
          "waiting for the parent closes the kill-on-close Job Object")


def check_normal_exit_closes_job():
    calls = []
    captured = {}
    process = FakeProcess(calls)
    api = FakeApi(calls)
    owned = wjp._spawn_with_job_api(
        ["fixture.exe"], api, fake_popen_factory(calls, process, captured))
    process.returncode = 0
    with owned:
        pass
    check(("handle.close", 9001) in calls and ("process.wait", 5) in calls,
          "normal parent exit closes the job and context-manager exit reaps the parent")


def check_assignment_and_resume_failures_kill_suspended_process():
    for failing_operation in ("job.assign", "thread.resume"):
        calls = []
        captured = {}
        process = FakeProcess(calls)
        api = FakeApi(calls, fail_at=failing_operation)
        try:
            wjp._spawn_with_job_api(
                ["fixture.exe"], api, fake_popen_factory(calls, process, captured))
        except wjp.WindowsJobError:
            pass
        else:
            raise AssertionError(f"{failing_operation} failure did not abort launch")
        operations = [entry[0] for entry in calls]
        check("thread.resume" not in operations if failing_operation == "job.assign"
              else operations.index("job.assign") < operations.index("thread.resume"),
              f"{failing_operation} failure does not resume an unowned process")
        check(("process.kill",) in calls and ("process.wait", 5) in calls
              and ("handle.close", 9001) in calls,
              f"{failing_operation} failure kills and reaps the suspended process and closes the job")


def check_windows_cli_stop_uses_process_tree_hooks():
    class StopProcess:
        def __init__(self, force=False):
            self.calls = []
            self.alive = True
            self.force = force

        def poll(self):
            return None if self.alive else 0

        def terminate(self):
            self.calls.append("terminate")
            if not self.force:
                self.alive = False

        def kill(self):
            self.calls.append("kill")
            self.alive = False

        def wait(self, timeout=None):
            self.calls.append(("wait", timeout))
            if self.alive:
                raise subprocess.TimeoutExpired("fixture", timeout)
            return 0

    with mock.patch.object(os, "name", "nt"):
        graceful = StopProcess()
        agent_codebase._stop_sandbox_process(graceful)
        check(graceful.calls[0] == "terminate" and "kill" not in graceful.calls,
              "Windows CLI cleanup calls the managed process terminate hook without os.killpg")

        forced = StopProcess(force=True)
        agent_codebase._stop_sandbox_process(forced)
        check(forced.calls == ["terminate", ("wait", 5), "kill", ("wait", 5)],
              "Windows CLI cleanup escalates through the managed process kill hook")


def check_windows_sandbox_gate_is_still_closed():
    with mock.patch.object(execution_sandbox.sys, "platform", "win32"), \
         mock.patch.object(execution_sandbox.subprocess, "Popen",
                           side_effect=AssertionError("Windows gate attempted to spawn")):
        try:
            execution_sandbox.check_runtime()
        except execution_sandbox.SandboxUnavailable:
            pass
        else:
            raise AssertionError("Windows sandbox no longer fails closed")
    check(True, "Windows sandbox remains fail-closed before any process launch")

    with mock.patch.object(execution_sandbox.sys, "platform", "win32"), \
         mock.patch.object(execution_sandbox.subprocess, "Popen",
                           side_effect=AssertionError("AgentSandbox attempted to spawn")):
        try:
            execution_sandbox.AgentSandbox(
                ROOT, os.path.join(ROOT, "agent_codebase.py"), [], "windows-gate")
        except execution_sandbox.SandboxUnavailable:
            pass
        else:
            raise AssertionError("AgentSandbox constructed without a Windows OS-sandbox backend")
    check(True, "shared AgentSandbox rejects Windows before source projection or process launch")

    if os.name != "nt":
        try:
            wjp.spawn_process_in_job(["must-not-run.exe"])
        except wjp.WindowsJobError:
            pass
        else:
            raise AssertionError("native Windows Job Object launcher ran on a non-Windows host")
        check(True, "native Job Object launch refuses non-Windows hosts")


def main():
    check_launch_order_and_job_termination()
    check_normal_exit_closes_job()
    check_assignment_and_resume_failures_kill_suspended_process()
    check_windows_cli_stop_uses_process_tree_hooks()
    check_windows_sandbox_gate_is_still_closed()
    print("Windows Job Object regression: all mocked checks passed; native Windows behavior is unverified.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
