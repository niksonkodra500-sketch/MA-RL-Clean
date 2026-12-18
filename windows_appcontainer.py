"""Source-only AppContainer launch transaction coordinator.

This module is intentionally not wired into execution_sandbox.py and has no
Win32 adapter. It is a testable orchestration boundary for future native work;
it cannot start a process on its own and does not establish Windows isolation.
Keep readiness_validation.windows_os_sandbox at "not_implemented" until a
native adapter is integrated and validated on a supported Windows host.
"""
from __future__ import annotations

import re
import stat
import threading
from dataclasses import dataclass
from pathlib import Path
from typing import Protocol

RUN_ID_RE = re.compile(r"^[A-Za-z0-9_-]{1,96}$")
_ALLOWED_ENV = frozenset({
    "PATH", "HOME", "TEMP", "TMP", "USERPROFILE", "SYSTEMROOT", "WINDIR",
    "LANG", "LC_ALL", "TZ", "PYTHONUNBUFFERED", "PYTHONDONTWRITEBYTECODE",
    "PYTHONNOUSERSITE", "OPENBLAS_NUM_THREADS", "OMP_NUM_THREADS",
})
_ALLOWED_STANDARD_HANDLES = frozenset({"stdin", "stdout", "stderr"})
CLEANUP_WAIT_SECONDS = 5.0


class WindowsAppContainerError(RuntimeError):
    """The source-only AppContainer plan or transaction was rejected."""


class AppContainerRecoveryError(WindowsAppContainerError):
    """A failed launch needs a retained recovery object for another cleanup attempt."""

    def __init__(self, message: str, recovery: "LaunchRecovery"):
        super().__init__(message)
        self.recovery = recovery


@dataclass(frozen=True)
class JobLimits:
    active_process_limit: int
    job_memory_limit_bytes: int
    cpu_rate_percent: int

    def __post_init__(self):
        values = (self.active_process_limit, self.job_memory_limit_bytes, self.cpu_rate_percent)
        if any(not isinstance(value, int) or isinstance(value, bool) for value in values):
            raise WindowsAppContainerError("Job Object limits must be integers")
        if self.active_process_limit < 1:
            raise WindowsAppContainerError("active process limit must be positive")
        if self.job_memory_limit_bytes < 1:
            raise WindowsAppContainerError("Job Object memory limit must be positive")
        if not 1 <= self.cpu_rate_percent <= 100:
            raise WindowsAppContainerError("CPU rate must be between 1 and 100 percent")


@dataclass(frozen=True)
class AclGrant:
    path: Path
    rights: frozenset[str]
    descendants: bool = True


@dataclass(frozen=True)
class WindowsAppContainerPlan:
    run_id: str
    workspace_root: Path
    source_root: Path
    runtime_root: Path
    home_root: Path
    temp_root: Path
    output_root: Path
    executable: Path
    script: Path
    arguments: tuple[str, ...]
    environment: tuple[tuple[str, str], ...]
    capabilities: tuple[str, ...]
    job_limits: JobLimits
    acl_grants: tuple[AclGrant, ...]
    inherited_handle_policy: str = "explicit_standard_handles_only"

    @property
    def command(self) -> tuple[str, ...]:
        return (str(self.executable), str(self.script), *self.arguments)


@dataclass(frozen=True)
class ProfileEvidence:
    handle: object
    sid: str
    capabilities: tuple[str, ...]


@dataclass(frozen=True)
class AclEvidence:
    effective_grants: tuple[AclGrant, ...]
    verified: bool


@dataclass(frozen=True)
class JobEvidence:
    handle: object
    identity: str
    kill_on_close: bool
    breakaway_allowed: bool
    limits: JobLimits


@dataclass(frozen=True)
class ProcessEvidence:
    handle: object
    primary_thread: object
    identity: str
    appcontainer_sid: str
    capabilities: tuple[str, ...]
    created_suspended: bool
    inherited_handles: frozenset[str]


@dataclass(frozen=True)
class AssignmentEvidence:
    job_identity: str
    process_identity: str
    assigned: bool


@dataclass(frozen=True)
class ResumeEvidence:
    resumed: bool
    previous_suspend_count: int


def _resolved(path, label: str, *, directory: bool) -> Path:
    candidate = Path(path)
    if not candidate.is_absolute():
        raise WindowsAppContainerError(f"{label} must be an absolute path")
    # Read-only preflight only. Detect POSIX symlinks and Windows reparse-point
    # attributes (including junctions); a native adapter must still bind ACL and
    # process operations to stable handles to close path races.
    current = Path(candidate.anchor)
    for component in candidate.parts[1:]:
        current = current / component
        try:
            info = current.lstat()
        except OSError as exc:
            raise WindowsAppContainerError(
                f"{label} path component cannot be inspected"
            ) from exc
        reparse_flag = getattr(stat, "FILE_ATTRIBUTE_REPARSE_POINT", 0x400)
        if (stat.S_ISLNK(info.st_mode)
                or bool(getattr(info, "st_file_attributes", 0) & reparse_flag)):
            raise WindowsAppContainerError(f"{label} contains a reparse-point component")
    try:
        result = candidate.resolve(strict=True)
    except OSError as exc:
        raise WindowsAppContainerError(f"{label} does not resolve to an existing path") from exc
    if directory and not result.is_dir():
        raise WindowsAppContainerError(f"{label} is not a directory")
    if not directory and not result.is_file():
        raise WindowsAppContainerError(f"{label} is not a regular file")
    return result


def _within(path: Path, root: Path) -> bool:
    try:
        path.relative_to(root)
        return True
    except ValueError:
        return False


def build_plan(
    *,
    run_id: str,
    workspace_root,
    source_root,
    runtime_root,
    home_root,
    temp_root,
    output_root,
    executable,
    script,
    arguments=(),
    job_limits: JobLimits,
) -> WindowsAppContainerPlan:
    """Preflight paths with read-only filesystem checks; performs no writes or Win32 calls."""
    if not isinstance(run_id, str) or not RUN_ID_RE.fullmatch(run_id):
        raise WindowsAppContainerError("invalid AppContainer run identifier")
    if not isinstance(arguments, (list, tuple)) or len(arguments) > 64:
        raise WindowsAppContainerError("invalid fixed agent argument list")
    if any(not isinstance(arg, str) or "\x00" in arg or len(arg) > 4096 for arg in arguments):
        raise WindowsAppContainerError("invalid fixed agent argument")
    try:
        limits = JobLimits(
            job_limits.active_process_limit,
            job_limits.job_memory_limit_bytes,
            job_limits.cpu_rate_percent,
        )
    except (AttributeError, TypeError) as exc:
        raise WindowsAppContainerError("explicit Job Object resource limits are required") from exc

    workspace = _resolved(workspace_root, "workspace root", directory=True)
    roots = {
        "source": _resolved(source_root, "source root", directory=True),
        "runtime": _resolved(runtime_root, "runtime root", directory=True),
        "home": _resolved(home_root, "private home root", directory=True),
        "temp": _resolved(temp_root, "private temp root", directory=True),
        "output": _resolved(output_root, "output root", directory=True),
    }
    for label, root in roots.items():
        if root == workspace or not _within(root, workspace):
            raise WindowsAppContainerError(f"{label} root must be a strict child of the run workspace")
    root_items = list(roots.items())
    for index, (left_name, left) in enumerate(root_items):
        for right_name, right in root_items[index + 1:]:
            if _within(left, right) or _within(right, left):
                raise WindowsAppContainerError(f"{left_name} and {right_name} roots must not overlap")

    exe = _resolved(executable, "agent runtime executable", directory=False)
    script_path = _resolved(script, "agent script", directory=False)
    if not _within(exe, roots["runtime"]):
        raise WindowsAppContainerError("agent runtime executable must be inside the staged runtime")
    if not _within(script_path, roots["source"]):
        raise WindowsAppContainerError("agent script must be inside the filtered source projection")

    environment = {
        "PATH": str(roots["runtime"]),
        "HOME": str(roots["home"]),
        "USERPROFILE": str(roots["home"]),
        "TEMP": str(roots["temp"]),
        "TMP": str(roots["temp"]),
        "LANG": "C",
        "LC_ALL": "C",
        "TZ": "UTC",
        "PYTHONUNBUFFERED": "1",
        "PYTHONDONTWRITEBYTECODE": "1",
        "PYTHONNOUSERSITE": "1",
        "OPENBLAS_NUM_THREADS": "1",
        "OMP_NUM_THREADS": "1",
    }
    if any(key not in _ALLOWED_ENV or "\x00" in value for key, value in environment.items()):
        raise WindowsAppContainerError("sanitized environment contains an unsupported value")

    read_execute = frozenset({"read", "list", "execute"})
    private_write = frozenset({"read", "write", "create", "delete", "list"})
    grants = (
        AclGrant(roots["source"], read_execute),
        AclGrant(roots["runtime"], read_execute),
        AclGrant(roots["home"], private_write),
        AclGrant(roots["temp"], private_write),
        AclGrant(roots["output"], private_write),
    )
    return WindowsAppContainerPlan(
        run_id=run_id,
        workspace_root=workspace,
        source_root=roots["source"],
        runtime_root=roots["runtime"],
        home_root=roots["home"],
        temp_root=roots["temp"],
        output_root=roots["output"],
        executable=exe,
        script=script_path,
        arguments=tuple(arguments),
        environment=tuple(sorted(environment.items())),
        capabilities=(),
        job_limits=limits,
        acl_grants=grants,
    )


def validate_plan(plan: WindowsAppContainerPlan) -> WindowsAppContainerPlan:
    """Rebuild and compare every security-relevant plan field before adapter calls."""
    if not isinstance(plan, WindowsAppContainerPlan):
        raise WindowsAppContainerError("a validated AppContainer plan is required")
    try:
        expected = build_plan(
            run_id=plan.run_id,
            workspace_root=plan.workspace_root,
            source_root=plan.source_root,
            runtime_root=plan.runtime_root,
            home_root=plan.home_root,
            temp_root=plan.temp_root,
            output_root=plan.output_root,
            executable=plan.executable,
            script=plan.script,
            arguments=plan.arguments,
            job_limits=plan.job_limits,
        )
    except WindowsAppContainerError:
        raise
    except (AttributeError, TypeError, ValueError) as exc:
        raise WindowsAppContainerError("malformed AppContainer plan") from exc
    if expected != plan:
        raise WindowsAppContainerError(
            "AppContainer plan differs from the canonical least-privilege plan"
        )
    return expected


class NativeAppContainerApi(Protocol):
    """Future adapter contract; it must verify native state and normalize cleanup outcomes.

    Profile/ACL/job/process methods must return evidence read back from Windows,
    not merely echo requested settings. Any creation operation that cannot return
    evidence must unwind its partial native state before raising. Cleanup methods
    must be idempotent at this interface: success confirms the transition; an error
    must not lose the handle or recovery state, and retries must normalize already-
    completed native cleanup rather than exposing an unsafe double-close.
    """

    def create_profile(self, run_id: str) -> ProfileEvidence: ...
    def apply_and_verify_acls(self, profile: ProfileEvidence, plan: WindowsAppContainerPlan) -> AclEvidence: ...
    def revoke_acls(self, profile: ProfileEvidence, plan: WindowsAppContainerPlan) -> None: ...
    def create_kill_on_close_job(self, limits: JobLimits) -> JobEvidence: ...
    def create_process_suspended(self, profile: ProfileEvidence, plan: WindowsAppContainerPlan) -> ProcessEvidence: ...
    def assign_process_to_job(self, job: JobEvidence, process: ProcessEvidence) -> AssignmentEvidence: ...
    def resume_primary_thread(self, process: ProcessEvidence) -> ResumeEvidence: ...
    def terminate_job(self, job: JobEvidence) -> None: ...
    def close_job(self, job: JobEvidence) -> None: ...
    def terminate_and_reap_process(self, process: ProcessEvidence, timeout: float) -> bool: ...
    def wait_process(self, process: ProcessEvidence, timeout: float) -> bool: ...
    def close_process(self, process: ProcessEvidence) -> None: ...
    def delete_profile(self, profile: ProfileEvidence) -> None: ...


class LaunchRecovery:
    """Retains every native handle/profile until termination and cleanup are confirmed."""

    def __init__(self, api, plan, profile, acl_touched, job, process, assigned):
        self.api = api
        self.plan = plan
        self.profile = profile
        self.acl_touched = acl_touched
        self.job = job
        self.process = process
        self.assigned = assigned
        self.job_closed = job is None
        self.process_reaped = process is None
        self.process_handle_closed = process is None
        self.acls_revoked = not acl_touched or profile is None
        self.profile_deleted = profile is None
        self.complete = False
        self.last_errors: list[BaseException] = []
        self.warnings: list[BaseException] = []
        self._lock = threading.RLock()

    def retry_cleanup(self) -> bool:
        with self._lock:
            if self.complete:
                return True
            errors = []

            def attempt(label, operation, *args):
                try:
                    return True, operation(*args)
                except BaseException as exc:
                    errors.append((label, exc))
                    return False, None

            if self.process is not None and not self.process_reaped:
                if self.assigned and self.job is not None:
                    if not self.job_closed:
                        ok, _ = attempt("terminate_job", self.api.terminate_job, self.job)
                        if not ok:
                            self.warnings.append(errors[-1][1])
                        ok, _ = attempt("close_job", self.api.close_job, self.job)
                        if ok:
                            self.job_closed = True
                    if self.job_closed:
                        ok, stopped = attempt(
                            "wait_process", self.api.wait_process, self.process, CLEANUP_WAIT_SECONDS
                        )
                        if ok and stopped:
                            self.process_reaped = True
                        elif ok:
                            errors.append(("wait_process", WindowsAppContainerError(
                                "process remains alive after Job Object close")))
                else:
                    ok, stopped = attempt(
                        "terminate_and_reap_process", self.api.terminate_and_reap_process,
                        self.process, CLEANUP_WAIT_SECONDS,
                    )
                    if ok and stopped:
                        self.process_reaped = True
                    elif ok:
                        errors.append(("terminate_and_reap_process", WindowsAppContainerError(
                            "unassigned process was not confirmed terminated and reaped")))

            assigned_process_cleanup = (
                self.process is not None and self.assigned and not self.process_reaped
            )
            if self.job is not None and not self.job_closed and not assigned_process_cleanup:
                ok, _ = attempt("close_job", self.api.close_job, self.job)
                if ok:
                    self.job_closed = True

            if self.process_reaped and self.process is not None and not self.process_handle_closed:
                ok, _ = attempt("close_process", self.api.close_process, self.process)
                if ok:
                    self.process_handle_closed = True

            if self.process_reaped and self.job_closed:
                if self.acl_touched and self.profile is not None and not self.acls_revoked:
                    ok, _ = attempt("revoke_acls", self.api.revoke_acls, self.profile, self.plan)
                    if ok:
                        self.acls_revoked = True
                if self.profile is not None and self.acls_revoked and not self.profile_deleted:
                    ok, _ = attempt("delete_profile", self.api.delete_profile, self.profile)
                    if ok:
                        self.profile_deleted = True

            self.complete = (
                self.job_closed and self.process_reaped and self.process_handle_closed
                and self.acls_revoked and self.profile_deleted
            )
            self.last_errors = [exc for _, exc in errors]
            return self.complete

    def failure_summary(self) -> str:
        if not self.last_errors:
            return "cleanup remains incomplete"
        return "; ".join(f"{type(error).__name__}: {error}" for error in self.last_errors)


class AppContainerLease:
    """Owns the process/job/profile after the suspended launch barrier succeeds."""

    def __init__(self, recovery: LaunchRecovery):
        self.recovery = recovery

    def close(self) -> None:
        if not self.recovery.retry_cleanup():
            raise AppContainerRecoveryError(
                f"AppContainer teardown incomplete; retry cleanup: {self.recovery.failure_summary()}",
                self.recovery,
            )


class AppContainerLaunchCoordinator:
    """Mock-testable launch barrier; not a native backend and not wired to AgentSandbox."""

    def __init__(self, api: NativeAppContainerApi | None = None):
        if api is None:
            raise WindowsAppContainerError(
                "native Win32 AppContainer adapter is not implemented; Windows execution stays disabled"
            )
        self.api = api
        self.pending_recoveries: list[LaunchRecovery] = []
        self._lock = threading.RLock()

    def start(self, plan: WindowsAppContainerPlan) -> AppContainerLease:
        plan = validate_plan(plan)
        profile = None
        acl_touched = False
        job = None
        process = None
        assigned = False
        try:
            profile = self.api.create_profile(plan.run_id)
            if not isinstance(profile, ProfileEvidence) or profile.handle is None:
                raise WindowsAppContainerError("profile API returned incomplete identity evidence")
            if not isinstance(profile.sid, str) or not profile.sid or profile.capabilities != ():
                raise WindowsAppContainerError("AppContainer profile must have a SID and zero capabilities")

            acl_touched = True
            acl_evidence = self.api.apply_and_verify_acls(profile, plan)
            if not isinstance(acl_evidence, AclEvidence) or not acl_evidence.verified:
                raise WindowsAppContainerError("effective ACL verification did not pass")
            if acl_evidence.effective_grants != plan.acl_grants:
                raise WindowsAppContainerError("effective ACLs differ from the exact least-privilege plan")

            job = self.api.create_kill_on_close_job(plan.job_limits)
            if not isinstance(job, JobEvidence) or job.handle is None or not job.identity:
                raise WindowsAppContainerError("Job Object API returned incomplete evidence")
            if not job.kill_on_close or job.breakaway_allowed or job.limits != plan.job_limits:
                raise WindowsAppContainerError("Job Object kill-on-close, breakaway, or limits did not verify")

            process = self.api.create_process_suspended(profile, plan)
            if not isinstance(process, ProcessEvidence) or process.handle is None or process.primary_thread is None:
                raise WindowsAppContainerError("process API returned incomplete suspended-process evidence")
            if (not process.identity or process.appcontainer_sid != profile.sid
                    or process.capabilities != () or not process.created_suspended
                    or process.inherited_handles != _ALLOWED_STANDARD_HANDLES):
                raise WindowsAppContainerError(
                    "process token, capabilities, suspended state, or inherited handles did not verify"
                )

            assignment = self.api.assign_process_to_job(job, process)
            if (not isinstance(assignment, AssignmentEvidence) or not assignment.assigned
                    or assignment.job_identity != job.identity
                    or assignment.process_identity != process.identity):
                raise WindowsAppContainerError("Job Object membership did not verify before resume")
            assigned = True

            resumed = self.api.resume_primary_thread(process)
            if (not isinstance(resumed, ResumeEvidence) or not resumed.resumed
                    or resumed.previous_suspend_count != 1):
                raise WindowsAppContainerError("primary thread resume state did not verify")

            recovery = LaunchRecovery(self.api, plan, profile, True, job, process, True)
            return AppContainerLease(recovery)
        except BaseException as exc:
            recovery = LaunchRecovery(self.api, plan, profile, acl_touched, job, process, assigned)
            if not recovery.retry_cleanup():
                with self._lock:
                    self.pending_recoveries.append(recovery)
                raise AppContainerRecoveryError(
                    f"AppContainer setup failed ({type(exc).__name__}); recovery retained: "
                    f"{recovery.failure_summary()}",
                    recovery,
                ) from exc
            raise

    def retry_pending_recoveries(self) -> int:
        """Retry retained rollback states; return how many remain incomplete."""
        with self._lock:
            pending = list(self.pending_recoveries)
        for recovery in pending:
            recovery.retry_cleanup()
        with self._lock:
            self.pending_recoveries = [item for item in self.pending_recoveries if not item.complete]
            return len(self.pending_recoveries)
