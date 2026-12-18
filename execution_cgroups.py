"""Optional aggregate resource enforcement for MA-RL agent runs.

The service operator may provide a delegated cgroup v2 subtree with
MA_RL_CGROUP_ROOT. Each run receives its own cgroup with hard memory and task
limits, optional CPU quota, and cgroup.kill cleanup. If the operator sets
MA_RL_REQUIRE_CGROUP_LIMITS=1, missing or invalid delegation fails closed.
The configured subtree and its ancestors must remain operator-controlled and
stable during runs; memory/pids child controls, memory.oom.group, and cgroup.kill
must be available. The shared sandbox additionally requires Linux pidfd support.
"""

from __future__ import annotations

import os
import re
import secrets
import stat
import time
from pathlib import Path

MAX_AGENT_CGROUP_MEMORY_BYTES = 2 * 1024 * 1024 * 1024
MAX_AGENT_CGROUP_PIDS = 64
CPU_PERIOD_US = 100_000
CPU_QUOTA_US = 100_000  # one aggregate CPU core when the cpu controller is delegated
REQUIRED_CONTROLLERS = {"memory", "pids"}
REQUIRED_CGROUP_FILES = {
    "cgroup.procs", "cgroup.events", "cgroup.kill", "memory.max",
    "memory.swap.max", "memory.oom.group", "pids.max",
}


class CgroupError(RuntimeError):
    """Aggregate resource limits could not be established or cleaned up."""


class CgroupUnavailable(CgroupError):
    """No suitable delegated cgroup v2 subtree is available."""


def _is_relative_to(path: Path, parent: Path) -> bool:
    try:
        path.relative_to(parent)
        return True
    except ValueError:
        return False


def _unescape_mount_field(value: str) -> str:
    return re.sub(r"\\([0-7]{3})", lambda match: chr(int(match.group(1), 8)), value)


def _cgroup2_mounts(mountinfo_path=Path("/proc/self/mountinfo")):
    """Yield (mountpoint, hierarchy-root) for visible cgroup v2 mounts."""
    try:
        lines = mountinfo_path.read_text(encoding="utf-8", errors="replace").splitlines()
    except OSError:
        return
    for line in lines:
        before, separator, after = line.partition(" - ")
        if not separator:
            continue
        left, right = before.split(), after.split()
        if len(left) < 5 or not right or right[0] != "cgroup2":
            continue
        mount_root = Path(_unescape_mount_field(left[3]))
        mountpoint = Path(_unescape_mount_field(left[4]))
        yield mountpoint, mount_root


def _find_cgroup2_mount(root: Path, mountinfo_path=Path("/proc/self/mountinfo")):
    target = root.resolve(strict=True)
    matches = []
    for mountpoint, mount_root in _cgroup2_mounts(mountinfo_path):
        try:
            resolved_mountpoint = mountpoint.resolve(strict=True)
            target.relative_to(resolved_mountpoint)
        except (OSError, ValueError):
            continue
        matches.append((resolved_mountpoint, mount_root))
    if matches:
        return max(matches, key=lambda item: len(item[0].parts))
    raise CgroupUnavailable("configured resource root is not on a visible cgroup v2 mount")


def _current_cgroup_path(mountpoint: Path, mount_root: Path,
                         cgroup_file=Path("/proc/self/cgroup")) -> Path:
    try:
        entries = cgroup_file.read_text(encoding="utf-8").splitlines()
    except OSError:
        raise CgroupUnavailable("the current cgroup path cannot be determined") from None
    current = next((line.split(":", 2)[2] for line in entries
                    if line.startswith("0::")), None)
    if current is None:
        raise CgroupUnavailable("the current process is not in a unified cgroup v2 hierarchy")
    current_path = Path(current)
    if not current_path.is_absolute() or any(part in {".", ".."} for part in current_path.parts):
        raise CgroupUnavailable("the current cgroup path is malformed")
    try:
        relative = current_path.relative_to(mount_root)
    except ValueError:
        raise CgroupUnavailable("the cgroup mount does not contain the current process") from None
    try:
        return (mountpoint / relative).resolve(strict=True)
    except OSError:
        raise CgroupUnavailable("the current cgroup directory is unavailable") from None


def _write_control(path: Path, value: str):
    flags = os.O_WRONLY | getattr(os, "O_CLOEXEC", 0) | getattr(os, "O_NOFOLLOW", 0)
    try:
        fd = os.open(path, flags | os.O_TRUNC)
        try:
            data = value.encode("ascii")
            written = os.write(fd, data)
            if written != len(data):
                raise OSError("short cgroup control write")
        finally:
            os.close(fd)
    except OSError as exc:
        raise CgroupUnavailable(f"aggregate resource control could not be set ({type(exc).__name__})") from None


def _read_control(path: Path) -> str:
    try:
        return path.read_text(encoding="ascii").strip()
    except OSError as exc:
        raise CgroupUnavailable(f"aggregate resource control could not be read ({type(exc).__name__})") from None


def _parse_events(path: Path):
    values = {}
    for line in _read_control(path).splitlines():
        parts = line.split()
        if len(parts) == 2 and parts[1].isdigit():
            values[parts[0]] = int(parts[1])
    return values


class CgroupV2Lease:
    """A per-run cgroup whose lifecycle is owned by one AgentSandbox."""

    def __init__(self, root: Path, path: Path, cpu_limited: bool):
        self.root = root
        self.path = path
        self.cpu_limited = cpu_limited
        self.closed = False

    @classmethod
    def from_environment(cls, run_id: str, environ=None):
        env = os.environ if environ is None else environ
        required_value = env.get("MA_RL_REQUIRE_CGROUP_LIMITS", "").strip().lower()
        if required_value not in {"", "0", "1", "false", "true", "no", "yes"}:
            raise CgroupUnavailable("MA_RL_REQUIRE_CGROUP_LIMITS must be 0 or 1")
        required = required_value in {"1", "true", "yes"}
        raw_root = env.get("MA_RL_CGROUP_ROOT", "").strip()
        if not raw_root:
            if required:
                raise CgroupUnavailable(
                    "aggregate cgroup limits are required but MA_RL_CGROUP_ROOT is not configured")
            return None
        requested = Path(raw_root)
        if not requested.is_absolute() or requested.is_symlink():
            raise CgroupUnavailable("MA_RL_CGROUP_ROOT must be an absolute, non-symlink directory")
        try:
            root = requested.resolve(strict=True)
        except OSError:
            raise CgroupUnavailable("configured aggregate resource root is unavailable") from None
        if root != requested or not root.is_dir():
            raise CgroupUnavailable("configured aggregate resource root must be canonical and a directory")
        mountpoint, mount_root = _find_cgroup2_mount(root)
        if root == mountpoint:
            raise CgroupUnavailable("the cgroup filesystem root cannot be used as the delegated subtree")
        current = _current_cgroup_path(mountpoint, mount_root)
        if not _is_relative_to(root, current):
            raise CgroupUnavailable("the delegated cgroup subtree must be inside the current service cgroup")
        try:
            available = set(_read_control(root / "cgroup.controllers").split())
        except CgroupError:
            raise CgroupUnavailable("delegated cgroup controllers cannot be read") from None
        if not REQUIRED_CONTROLLERS.issubset(available):
            missing = ", ".join(sorted(REQUIRED_CONTROLLERS - available))
            raise CgroupUnavailable(f"delegated cgroup is missing required controllers: {missing}")
        if not os.access(root, os.W_OK | os.X_OK):
            raise CgroupUnavailable("delegated cgroup subtree is not writable by the service user")
        return cls._create(root, run_id, available)

    @classmethod
    def _create(cls, root: Path, run_id: str, available_controllers):
        safe_id = re.sub(r"[^A-Za-z0-9_-]", "_", run_id)[:48] or "run"
        path = root / f"ma-rl-{safe_id}-{secrets.token_hex(6)}"
        try:
            path.mkdir(mode=0o700)
        except OSError as exc:
            raise CgroupUnavailable(f"per-run aggregate cgroup could not be created ({type(exc).__name__})") from None
        try:
            missing_files = sorted(name for name in REQUIRED_CGROUP_FILES if not (path / name).exists())
            if missing_files:
                raise CgroupUnavailable(
                    "delegated subtree does not expose required memory/process controls: "
                    + ", ".join(missing_files))
            limits = {
                "memory.max": str(MAX_AGENT_CGROUP_MEMORY_BYTES),
                "memory.swap.max": "0",
                "memory.oom.group": "1",
                "pids.max": str(MAX_AGENT_CGROUP_PIDS),
            }
            cpu_limited = "cpu" in available_controllers and (path / "cpu.max").exists()
            if cpu_limited:
                limits["cpu.max"] = f"{CPU_QUOTA_US} {CPU_PERIOD_US}"
            for name, value in limits.items():
                _write_control(path / name, value)
                if _read_control(path / name) != value:
                    raise CgroupUnavailable(f"aggregate resource control {name} did not retain its limit")
            return cls(root, path, cpu_limited)
        except Exception as setup_error:
            try:
                path.rmdir()
            except OSError as cleanup_error:
                raise CgroupUnavailable(
                    "aggregate resource setup failed and per-run cgroup cleanup failed "
                    f"({type(setup_error).__name__}/{type(cleanup_error).__name__})"
                ) from None
            raise

    def attach_pid(self, pid: int):
        if self.closed or isinstance(pid, bool) or not isinstance(pid, int) or pid <= 0:
            raise CgroupError("invalid per-run cgroup attachment")
        _write_control(self.path / "cgroup.procs", str(pid))
        try:
            members = {int(value) for value in _read_control(self.path / "cgroup.procs").split()
                       if value.isdigit()}
        except CgroupError:
            raise CgroupError("per-run cgroup membership could not be verified") from None
        if pid not in members:
            raise CgroupError("sandbox launcher did not enter its per-run cgroup")

    def populated(self):
        return bool(_parse_events(self.path / "cgroup.events").get("populated", 0))

    def limit_events(self):
        """Return kernel counters useful for diagnosing cgroup-killed runs."""
        result = {}
        for name in ("memory.events", "pids.events", "cpu.stat"):
            path = self.path / name
            if path.exists():
                try:
                    result[name] = _parse_events(path)
                except CgroupError:
                    result[name] = {}
        return result

    def close(self, timeout=3.0):
        if self.closed:
            return
        self.closed = True
        try:
            if self.populated():
                _write_control(self.path / "cgroup.kill", "1")
                deadline = time.monotonic() + timeout
                while self.populated() and time.monotonic() < deadline:
                    time.sleep(0.02)
            if self.populated():
                raise CgroupError("sandbox descendants remained after cgroup kill")
            self.path.rmdir()
        except FileNotFoundError:
            self.closed = False
            raise CgroupError("per-run cgroup cleanup failed (missing path or control)") from None
        except CgroupError:
            self.closed = False
            raise
        except OSError as exc:
            self.closed = False
            raise CgroupError(f"per-run cgroup cleanup failed ({type(exc).__name__})") from None
