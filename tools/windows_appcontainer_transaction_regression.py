#!/usr/bin/env python3
"""Source-only tests for the unintegrated AppContainer launch coordinator."""
from __future__ import annotations

import sys
import stat
import tempfile
from dataclasses import replace
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from windows_appcontainer import (
    AclEvidence,
    AppContainerLaunchCoordinator,
    AppContainerRecoveryError,
    AssignmentEvidence,
    JobEvidence,
    JobLimits,
    ProcessEvidence,
    ProfileEvidence,
    ResumeEvidence,
    WindowsAppContainerError,
    _resolved,
    build_plan,
)


def check(condition, message):
    if not condition:
        raise AssertionError(message)
    print(f"PASS {message}")


def check_path_preflight_rejects_links_and_junctions():
    with tempfile.TemporaryDirectory(prefix="ma-rl-appcontainer-reparse-") as temporary:
        root = Path(temporary)
        target = root / "target"
        target.mkdir()
        link = root / "source-link"
        try:
            link.symlink_to(target, target_is_directory=True)
        except OSError:
            pass
        else:
            try:
                _resolved(link, "source root", directory=True)
            except WindowsAppContainerError:
                check(True, "AppContainer path preflight rejects symbolic-link components")
            else:
                raise AssertionError("symbolic-link component was accepted")

        junction = root / "simulated-junction"
        junction.mkdir()
        original_lstat = Path.lstat

        def fake_lstat(path, *args, **kwargs):
            if path == junction:
                return SimpleNamespace(
                    st_mode=stat.S_IFDIR | 0o755,
                    st_file_attributes=0x400,
                )
            return original_lstat(path, *args, **kwargs)

        with mock.patch.object(Path, "lstat", new=fake_lstat):
            try:
                _resolved(junction, "source root", directory=True)
            except WindowsAppContainerError:
                check(True, "AppContainer path preflight rejects Windows reparse-point junctions")
            else:
                raise AssertionError("simulated Windows reparse-point junction was accepted")


class FakeApi:
    def __init__(self, *, fail_once=(), bad_evidence=None):
        self.calls = []
        self.fail_once = set(fail_once)
        self.failed = set()
        self.bad_evidence = bad_evidence or {}
        self.resumed = False

    def _record(self, operation):
        self.calls.append(operation)
        if operation in self.fail_once and operation not in self.failed:
            self.failed.add(operation)
            raise RuntimeError(f"synthetic failure at {operation}")

    def create_profile(self, run_id):
        self._record("profile.create")
        return self.bad_evidence.get(
            "profile", ProfileEvidence("profile-handle", "S-1-15-2-test", ())
        )

    def apply_and_verify_acls(self, profile, plan):
        self._record("acl.apply_verify")
        assert isinstance(profile, ProfileEvidence)
        assert plan.capabilities == ()
        return self.bad_evidence.get("acl", AclEvidence(plan.acl_grants, True))

    def revoke_acls(self, profile, plan):
        self._record("acl.revoke")

    def create_kill_on_close_job(self, limits):
        self._record("job.create_configured")
        return self.bad_evidence.get(
            "job", JobEvidence("job-handle", "job-identity", True, False, limits)
        )

    def create_process_suspended(self, profile, plan):
        self._record("process.create_suspended")
        return self.bad_evidence.get(
            "process",
            ProcessEvidence(
                "process-handle", "thread-handle", "process-identity", profile.sid,
                (), True, frozenset({"stdin", "stdout", "stderr"}),
            ),
        )

    def assign_process_to_job(self, job, process):
        self._record("job.assign")
        return self.bad_evidence.get(
            "assignment", AssignmentEvidence(job.identity, process.identity, True)
        )

    def resume_primary_thread(self, process):
        self._record("thread.resume")
        evidence = self.bad_evidence.get("resume", ResumeEvidence(True, 1))
        self.resumed = evidence.resumed
        return evidence

    def terminate_job(self, job):
        self._record("job.terminate")

    def close_job(self, job):
        self._record("job.close")

    def terminate_and_reap_process(self, process, timeout):
        self._record("process.terminate_reap")
        return True

    def wait_process(self, process, timeout):
        self._record("process.wait")
        return True

    def close_process(self, process):
        self._record("process.close")

    def delete_profile(self, profile):
        self._record("profile.delete")


def make_plan(root: Path, *, output_root=None, runtime_root=None, script=None, arguments=()):
    workspace = root / "workspace"
    workspace.mkdir()
    source = workspace / "source"
    runtime = runtime_root or workspace / "runtime"
    home = workspace / "home"
    temp = workspace / "temp"
    output = output_root or workspace / "output"
    for directory in (source, runtime, home, temp, output):
        directory.mkdir(parents=True, exist_ok=True)
    agent_script = script or source / "agent.py"
    agent_script.write_text("print('fixture')\n", encoding="utf-8")
    executable = runtime / "python.exe"
    executable.write_bytes(b"fixture-runtime")
    return build_plan(
        run_id="test-run-1",
        workspace_root=workspace,
        source_root=source,
        runtime_root=runtime,
        home_root=home,
        temp_root=temp,
        output_root=output,
        executable=executable,
        script=agent_script,
        arguments=arguments,
        job_limits=JobLimits(32, 2 * 1024 * 1024 * 1024, 80),
    )


def check_plan_is_least_privilege():
    with tempfile.TemporaryDirectory(prefix="ma-rl-appcontainer-plan-") as temporary:
        plan = make_plan(Path(temporary))
        grants = {grant.path: grant.rights for grant in plan.acl_grants}
        check(plan.capabilities == (), "launch plan grants no AppContainer capabilities by default")
        check("write" not in grants[plan.source_root] and "write" not in grants[plan.runtime_root],
              "projected source and staged runtime are read-only in the ACL plan")
        check("write" in grants[plan.output_root] and "write" in grants[plan.home_root]
              and "write" in grants[plan.temp_root],
              "only per-run output, home, and temp roots receive write rights")
        environment = dict(plan.environment)
        check(environment["PATH"] == str(plan.runtime_root)
              and environment["HOME"] == str(plan.home_root)
              and environment["TEMP"] == environment["TMP"] == str(plan.temp_root)
              and "OPENAI_API_KEY" not in environment,
              "child environment is constructed from a fixed allowlist without inherited secrets")
        check(plan.command[:2] == (str(plan.executable), str(plan.script)),
              "launch command uses the staged runtime and filtered script")


def expect_rejected_plan(plan, message):
    api = FakeApi()
    try:
        AppContainerLaunchCoordinator(api).start(plan)
    except WindowsAppContainerError:
        check(not api.calls, message)
    else:
        raise AssertionError(f"forged plan was accepted: {message}")


def check_plan_rejects_escape_overlap_and_forgery():
    with tempfile.TemporaryDirectory(prefix="ma-rl-appcontainer-plan-") as temporary:
        root = Path(temporary)
        outside = root / "outside-runtime"
        outside.mkdir()
        try:
            make_plan(root, runtime_root=outside)
        except WindowsAppContainerError:
            check(True, "runtime path outside the private workspace is rejected")
        else:
            raise AssertionError("runtime path escape was accepted")

    with tempfile.TemporaryDirectory(prefix="ma-rl-appcontainer-plan-") as temporary:
        root = Path(temporary)
        workspace = root / "workspace"
        source = workspace / "source"
        source.mkdir(parents=True)
        script = source / "agent.py"
        script.write_text("pass\n", encoding="utf-8")
        runtime = workspace / "runtime"
        runtime.mkdir()
        (runtime / "python.exe").write_bytes(b"runtime")
        home = workspace / "home"
        temp = workspace / "temp"
        home.mkdir()
        temp.mkdir()
        try:
            build_plan(
                run_id="test-run-2", workspace_root=workspace, source_root=source,
                runtime_root=runtime, home_root=home, temp_root=temp,
                output_root=source, executable=runtime / "python.exe", script=script,
                job_limits=JobLimits(4, 64 * 1024 * 1024, 50),
            )
        except WindowsAppContainerError:
            check(True, "output root overlapping source projection is rejected")
        else:
            raise AssertionError("overlapping output root was accepted")

    with tempfile.TemporaryDirectory(prefix="ma-rl-appcontainer-plan-") as temporary:
        root = Path(temporary)
        plan = make_plan(root)
        outside = root / "outside"
        outside.mkdir()
        forged_limit = object.__new__(JobLimits)
        object.__setattr__(forged_limit, "active_process_limit", 0)
        object.__setattr__(forged_limit, "job_memory_limit_bytes", 100)
        object.__setattr__(forged_limit, "cpu_rate_percent", 50)
        forged_plans = [
            replace(plan, capabilities=("internetClient",)),
            replace(plan, environment=plan.environment + (("OPENAI_API_KEY", "secret"),)),
            replace(plan, acl_grants=plan.acl_grants + (plan.acl_grants[0],)),
            replace(plan, inherited_handle_policy="inherit_everything"),
            replace(plan, arguments=("x" * 4097,)),
            replace(plan, runtime_root=outside),
            replace(plan, job_limits=forged_limit),
        ]
        labels = [
            "forged capabilities", "injected environment secret", "extra ACL grant",
            "forged handle policy", "oversized argument", "forged root containment",
            "forged resource limit",
        ]
        for forged, label in zip(forged_plans, labels):
            expect_rejected_plan(forged, f"start-time canonical revalidation rejects {label} before API calls")

    with tempfile.TemporaryDirectory(prefix="ma-rl-appcontainer-plan-") as temporary:
        try:
            make_plan(Path(temporary), arguments=("bad\x00argument",))
        except WindowsAppContainerError:
            check(True, "NUL-containing agent arguments are rejected")
        else:
            raise AssertionError("NUL-containing agent argument was accepted")


def check_structured_evidence_is_required():
    for key, evidence, label in (
        ("profile", ProfileEvidence("p", "S-1-15-2-test", ("internetClient",)), "zero capabilities"),
        ("acl", AclEvidence((), True), "exact effective ACL grants"),
        ("job", JobEvidence("j", "j1", False, False, JobLimits(32, 100, 80)), "kill-on-close Job Object"),
        ("process", ProcessEvidence("p", "t", "p1", "S-1-15-2-test", (), False,
                                      frozenset({"stdin", "stdout", "stderr"})), "suspended process state"),
        ("assignment", AssignmentEvidence("wrong-job", "wrong-process", True), "verified job membership"),
        ("resume", ResumeEvidence(False, 0), "verified primary-thread resume state"),
    ):
        with tempfile.TemporaryDirectory(prefix="ma-rl-appcontainer-evidence-") as temporary:
            plan = make_plan(Path(temporary))
            api = FakeApi(bad_evidence={key: evidence})
            try:
                AppContainerLaunchCoordinator(api).start(plan)
            except WindowsAppContainerError:
                check(not api.resumed, f"launch aborts when adapter evidence does not verify {label}")
            else:
                raise AssertionError(f"inaccurate {label} evidence was accepted")


def check_launch_barrier_and_retryable_lease_cleanup():
    with tempfile.TemporaryDirectory(prefix="ma-rl-appcontainer-plan-") as temporary:
        plan = make_plan(Path(temporary))
        api = FakeApi()
        lease = AppContainerLaunchCoordinator(api).start(plan)
        expected = [
            "profile.create", "acl.apply_verify", "job.create_configured",
            "process.create_suspended", "job.assign", "thread.resume",
        ]
        check(api.calls == expected and api.resumed,
              "effective ACL and Job Object membership evidence precede thread resume")
        lease.close()
        first_close = len(api.calls)
        lease.close()
        check(len(api.calls) == first_close, "completed lease cleanup is idempotent")
        tail = api.calls[len(expected):]
        check(tail == [
            "job.terminate", "job.close", "process.wait", "process.close",
            "acl.revoke", "profile.delete",
        ], "teardown confirms Job Object shutdown and process reaping before profile cleanup")

    with tempfile.TemporaryDirectory(prefix="ma-rl-appcontainer-retry-") as temporary:
        plan = make_plan(Path(temporary))
        api = FakeApi(fail_once={"job.terminate"})
        lease = AppContainerLaunchCoordinator(api).start(plan)
        lease.close()
        check(lease.recovery.complete and len(lease.recovery.warnings) == 1,
              "kill-on-close provides the fallback when explicit job termination reports an error")


def check_every_setup_failure_rolls_back_without_release():
    expected_rollbacks = {
        "profile.create": [],
        "acl.apply_verify": ["acl.revoke", "profile.delete"],
        "job.create_configured": ["acl.revoke", "profile.delete"],
        "process.create_suspended": ["job.close", "acl.revoke", "profile.delete"],
        "job.assign": ["process.terminate_reap", "job.close", "process.close",
                       "acl.revoke", "profile.delete"],
        "thread.resume": ["job.terminate", "job.close", "process.wait",
                          "process.close", "acl.revoke", "profile.delete"],
    }
    for failure, expected_tail in expected_rollbacks.items():
        with tempfile.TemporaryDirectory(prefix="ma-rl-appcontainer-plan-") as temporary:
            plan = make_plan(Path(temporary))
            api = FakeApi(fail_once={failure})
            try:
                AppContainerLaunchCoordinator(api).start(plan)
            except RuntimeError:
                pass
            except WindowsAppContainerError:
                pass
            else:
                raise AssertionError(f"{failure} failure did not abort AppContainer launch")
            tail = api.calls[api.calls.index(failure) + 1:] if failure in api.calls else []
            check(tail == expected_tail,
                  f"{failure} failure performs the expected fail-closed rollback")
            check(not api.resumed,
                  f"{failure} failure never releases agent code from the suspended state")


def check_partial_cleanup_retains_handles_and_retries():
    cleanup_failures = (
        ("job.close", "thread.resume", "Job Object close failure retains process/job and retries"),
        ("process.wait", "thread.resume", "process wait failure retains handles and retries reaping"),
        ("process.close", "thread.resume", "process handle close failure remains retryable"),
        ("acl.revoke", "thread.resume", "ACL revoke failure prevents profile deletion until retry"),
        ("profile.delete", "thread.resume", "profile deletion failure remains retryable"),
        ("process.terminate_reap", "job.assign", "unassigned process termination failure retains recovery state"),
    )
    for cleanup_failure, setup_failure, label in cleanup_failures:
        with tempfile.TemporaryDirectory(prefix="ma-rl-appcontainer-recovery-") as temporary:
            plan = make_plan(Path(temporary))
            api = FakeApi(fail_once={cleanup_failure, setup_failure})
            coordinator = AppContainerLaunchCoordinator(api)
            try:
                coordinator.start(plan)
            except AppContainerRecoveryError as exc:
                recovery = exc.recovery
            else:
                raise AssertionError(f"{cleanup_failure} failure did not retain recovery state")
            check(not recovery.complete and coordinator.pending_recoveries == [recovery],
                  f"{label}: recovery object retains incomplete cleanup state")
            if cleanup_failure == "process.wait":
                check(not recovery.process_handle_closed and not recovery.acls_revoked,
                      "process handle and ACL/profile remain while process reaping is unproven")
            if cleanup_failure == "acl.revoke":
                check("profile.delete" not in api.calls,
                      "profile is not deleted while its ACL may remain")
            check(recovery.retry_cleanup(), f"{label}: a later cleanup retry completes")
            check(recovery.complete and recovery.process_handle_closed,
                  f"{label}: process/job/profile state is fully cleaned after retry")
            check(coordinator.retry_pending_recoveries() == 0,
                  f"{label}: completed recovery is removed from coordinator queue")


def check_native_adapter_is_not_available_by_default():
    try:
        AppContainerLaunchCoordinator()
    except WindowsAppContainerError as exc:
        check("native Win32 AppContainer adapter is not implemented" in str(exc),
              "coordinator cannot launch without an explicit native adapter")
    else:
        raise AssertionError("coordinator unexpectedly enabled without a native adapter")


def main():
    check_path_preflight_rejects_links_and_junctions()
    check_plan_is_least_privilege()
    check_plan_rejects_escape_overlap_and_forgery()
    check_structured_evidence_is_required()
    check_launch_barrier_and_retryable_lease_cleanup()
    check_every_setup_failure_rolls_back_without_release()
    check_partial_cleanup_retains_handles_and_retries()
    check_native_adapter_is_not_available_by_default()
    print("AppContainer transaction regression: source-only mocks passed; native backend remains unimplemented.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
