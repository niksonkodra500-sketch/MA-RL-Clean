"""Fail-closed Linux isolation for server-owned MA-RL local agents.

Only a small filtered source projection is visible to the child. The project
snapshot is read-only; each run gets a private results mount, HOME and /tmp.
The runner clears inherited environment, creates user/network/PID namespaces,
drops capabilities, and applies kernel resource limits before starting Python.
Unsupported hosts or unavailable namespace support are rejected without an
unsandboxed fallback. Optional delegated cgroup v2 limits are established before
the agent launcher is released; strict operator configuration fails closed.
Windows Job Object support only owns process trees; it is not an OS sandbox.
Windows remains unavailable until a distinct AppContainer backend is implemented
and validated on a native Windows host.
"""

from __future__ import annotations

import os
import re
import select
import shutil
import stat
import subprocess
import sys
import tempfile
from pathlib import Path

from execution_cgroups import CgroupError, CgroupV2Lease

PROJECT_MOUNT = Path("/workspace/project")
MAX_SOURCE_FILE_BYTES = 5 * 1024 * 1024
MAX_SOURCE_TOTAL_BYTES = 32 * 1024 * 1024
MAX_SOURCE_FILES = 2500
MAX_OUTPUT_BYTES = 64 * 1024 * 1024
MAX_OUTPUT_FILES = 256
MAX_AGENT_ADDRESS_SPACE = 2 * 1024 * 1024 * 1024
MAX_AGENT_CPU_SECONDS = 900
MAX_AGENT_FILE_DESCRIPTORS = 128
TMPFS_BYTES = 128 * 1024 * 1024
HOME_TMPFS_BYTES = 64 * 1024 * 1024
RUN_ID_RE = re.compile(r"^[A-Za-z0-9_-]{1,96}$")
ALLOWED_SOURCE_SUFFIXES = {
    ".py", ".md", ".txt", ".json", ".java", ".kt", ".xml", ".gradle",
    ".properties", ".toml", ".yaml", ".yml", ".sh", ".rst", ".cfg", ".csv",
}
SKIP_DIRS = {
    ".git", ".gradle", ".idea", "__pycache__", "build", "out", "target",
    "external", "third_party", "native", "assets", "releases", "results",
    "android-app", "tools", "artifacts", "coverage", "logs",
    "venv", ".venv", "node_modules", "dist", "vendor", "models", "checkpoints",
}
SENSITIVE_NAME_PARTS = (".env", "secret", "credential", "token", "private", "id_rsa")
SENSITIVE_CONTENT_PATTERNS = (
    re.compile(rb"-----BEGIN [^-]*PRIVATE KEY-----"),
    re.compile(rb"(?i)\b(?:api[_-]?key|access[_-]?token|password|secret|credential)\s*[:=]\s*['\"]?[A-Za-z0-9_./+=-]{8,}"),
    re.compile(rb"(?i)\bBearer\s+[A-Za-z0-9._~+/-]{12,}"),
    re.compile(rb"\bsk-[A-Za-z0-9]{20,}\b"),
)

# Executed as PID 1 in the private PID namespace. A child process gets its own
# session so cancellation can be forwarded to its whole process group. Exiting
# PID 1 also causes the kernel to kill any descendants the agent left behind.
_PID1_RUNNER = r'''
import os, signal, subprocess, sys
child = None
def forward(sig, frame):
    if child is not None and child.poll() is None:
        try:
            os.killpg(child.pid, sig)
        except OSError:
            try:
                child.send_signal(sig)
            except OSError:
                pass
for sig in (signal.SIGTERM, signal.SIGINT, signal.SIGHUP):
    signal.signal(sig, forward)
script, *args = sys.argv[1:]
child = subprocess.Popen([sys.executable, script, *args], cwd="/workspace/project",
                         stdin=subprocess.DEVNULL, start_new_session=True, close_fds=True)
code = child.wait()
raise SystemExit(code if code >= 0 else 128 - code)
'''

_CGROUP_LAUNCHER = r'''
import os, sys
ready_fd = int(sys.argv[1])
command = sys.argv[2:]
if not command:
    raise SystemExit(125)
if os.write(ready_fd, b"R") != 1:
    raise SystemExit(125)
os.close(ready_fd)
if sys.stdin.buffer.read(1) != b"\x01":
    raise SystemExit(125)
fd = os.open(os.devnull, os.O_RDONLY)
os.dup2(fd, 0)
if fd != 0:
    os.close(fd)
os.execv(command[0], command)
'''


class SandboxError(RuntimeError):
    """Sandbox setup, execution, or artifact handling failed."""


class SandboxUnavailable(SandboxError):
    """The operating system cannot provide the required isolation."""


class SandboxOutputLimit(SandboxError):
    """An agent exceeded its per-run output budget."""


def _mount_runtime_args():
    if not Path("/usr").is_dir():
        raise SandboxUnavailable("required system runtime mount /usr is missing")
    result = ["--ro-bind", "/usr", "/usr"]
    for path in ("/lib", "/lib64"):
        if os.path.exists(path):
            result.extend(["--ro-bind", path, path])
    interpreter = Path(sys.executable).resolve()
    if _is_relative_to(interpreter, Path("/usr")):
        pass
    elif _is_relative_to(interpreter, Path("/opt/manus/python")):
        runtime_root = Path("/opt/manus/python")
        if not runtime_root.is_dir():
            raise SandboxUnavailable("configured Python runtime is missing")
        result.extend(["--dir", "/opt", "--dir", "/opt/manus",
                       "--ro-bind", str(runtime_root), str(runtime_root)])
    else:
        raise SandboxUnavailable("Python interpreter is outside supported read-only runtime mounts")
    return result, str(interpreter)


def _is_relative_to(path, parent):
    try:
        path.relative_to(parent)
        return True
    except ValueError:
        return False


def check_runtime():
    """Verify Linux, bubblewrap namespaces, and the resource-limit launcher."""
    if sys.platform != "linux" or os.name != "posix":
        raise SandboxUnavailable(
            "no validated OS-sandbox backend for this platform; only Linux bubblewrap is supported"
        )
    bwrap = shutil.which("bwrap")
    prlimit = shutil.which("prlimit")
    if not bwrap:
        raise SandboxUnavailable("bubblewrap is unavailable; agent execution is blocked")
    if not prlimit:
        raise SandboxUnavailable("prlimit is unavailable; agent execution is blocked")
    trusted_bins = (Path("/usr/bin"), Path("/bin"))
    for name, executable in (("bubblewrap", bwrap), ("prlimit", prlimit)):
        resolved = Path(executable).resolve()
        if not any(_is_relative_to(resolved, directory.resolve()) for directory in trusted_bins):
            raise SandboxUnavailable(f"{name} resolved outside trusted system binary directories")
    bwrap = str(Path(bwrap).resolve())
    prlimit = str(Path(prlimit).resolve())
    runtime_args, _ = _mount_runtime_args()
    probe = [bwrap, "--unshare-all", "--cap-drop", "ALL", "--as-pid-1",
             "--die-with-parent", *runtime_args,
             "--proc", "/proc", "--dev", "/dev",
             "--size", str(TMPFS_BYTES), "--tmpfs", "/tmp",
             "--size", str(HOME_TMPFS_BYTES), "--tmpfs", "/home",
             "--dir", "/home/agent", "--clearenv", "--", "/usr/bin/true"]
    try:
        result = subprocess.run(probe, stdin=subprocess.DEVNULL, stdout=subprocess.PIPE,
                                stderr=subprocess.PIPE, env={}, timeout=8, check=False)
    except (OSError, subprocess.TimeoutExpired) as exc:
        raise SandboxUnavailable(f"bubblewrap isolation probe failed: {type(exc).__name__}") from None
    if result.returncode != 0:
        raise SandboxUnavailable("bubblewrap user/network/PID namespace setup failed")
    return {"bwrap": bwrap, "prlimit": prlimit, "runtime_args": runtime_args}


def _sensitive_name(name):
    lowered = name.lower()
    return any(part in lowered for part in SENSITIVE_NAME_PARTS)


def _excluded_directory(name):
    lowered = name.lower()
    return (name.startswith(".") or lowered in SKIP_DIRS or _sensitive_name(lowered))


def _contains_sensitive_content(data):
    return any(pattern.search(data) for pattern in SENSITIVE_CONTENT_PATTERNS)


def _copy_source_file(source, destination, size):
    flags = os.O_RDONLY | getattr(os, "O_CLOEXEC", 0) | getattr(os, "O_NOFOLLOW", 0)
    fd = os.open(source, flags)
    try:
        info = os.fstat(fd)
        if not stat.S_ISREG(info.st_mode) or info.st_size != size:
            return None
        chunks = []
        seen = 0
        while True:
            chunk = os.read(fd, min(1024 * 1024, MAX_SOURCE_FILE_BYTES + 1 - seen))
            if not chunk:
                break
            chunks.append(chunk)
            seen += len(chunk)
            if seen > MAX_SOURCE_FILE_BYTES:
                return None
        data = b"".join(chunks)
        if _contains_sensitive_content(data):
            return None
        destination.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
        out_flags = os.O_WRONLY | os.O_CREAT | os.O_EXCL | getattr(os, "O_CLOEXEC", 0)
        out_fd = os.open(destination, out_flags, 0o444)
        try:
            view = memoryview(data)
            while view:
                written = os.write(out_fd, view)
                view = view[written:]
        finally:
            os.close(out_fd)
        return seen
    finally:
        os.close(fd)


class AgentSandbox:
    """Prepared isolated run; callers own process polling and cancellation."""

    def __init__(self, project_root, script_path, args, run_id):
        if not isinstance(run_id, str) or not RUN_ID_RE.fullmatch(run_id):
            raise SandboxError("invalid sandbox run identifier")
        if not isinstance(args, (list, tuple)) or len(args) > 64:
            raise SandboxError("invalid fixed agent arguments")
        if any(not isinstance(arg, str) or "\x00" in arg or len(arg) > 4096 for arg in args):
            raise SandboxError("invalid fixed agent argument")
        self.runtime = check_runtime()
        self.root = Path(project_root).resolve(strict=True)
        if not self.root.is_dir():
            raise SandboxError("project root is not a directory")
        candidate = Path(script_path)
        if not candidate.is_absolute():
            candidate = self.root / candidate
        if candidate.is_symlink():
            raise SandboxError("registered agent script may not be a symlink")
        self.script_path = candidate.resolve(strict=True)
        if not _is_relative_to(self.script_path, self.root) or self.script_path == self.root:
            raise SandboxError("registered agent script is outside the project")
        if not self.script_path.is_file() or self.script_path.suffix.lower() != ".py":
            raise SandboxError("registered agent script is not a Python source file")
        self.relative_script = self.script_path.relative_to(self.root)
        self.args = tuple(args)
        self.run_id = run_id
        self._snapshot = None
        self._output = None
        self.proc = None
        self.cgroup = None
        try:
            self.cgroup = CgroupV2Lease.from_environment(run_id)
        except CgroupError as exc:
            raise SandboxUnavailable(f"aggregate cgroup isolation unavailable: {exc}") from None
        try:
            self._snapshot = tempfile.TemporaryDirectory(prefix="ma-rl-agent-source-")
            self._output = tempfile.TemporaryDirectory(prefix="ma-rl-agent-output-", dir="/dev/shm")
            self.snapshot_root = Path(self._snapshot.name)
            self.output_root = Path(self._output.name)
            self._make_snapshot()
            self._command = self._build_command()
        except Exception:
            self.close()
            raise

    def _make_snapshot(self):
        total_bytes = 0
        file_count = 0
        for current, dirs, files in os.walk(self.root, topdown=True, followlinks=False):
            current_path = Path(current)
            safe_dirs = []
            for name in sorted(dirs):
                path = current_path / name
                try:
                    is_link = path.is_symlink()
                except OSError:
                    is_link = True
                if not is_link and not _excluded_directory(name):
                    safe_dirs.append(name)
            dirs[:] = safe_dirs
            for name in sorted(files):
                if name.startswith(".") or _sensitive_name(name):
                    continue
                source = current_path / name
                if source.suffix.lower() not in ALLOWED_SOURCE_SUFFIXES:
                    continue
                try:
                    info = source.lstat()
                except OSError:
                    continue
                if not stat.S_ISREG(info.st_mode) or info.st_size > MAX_SOURCE_FILE_BYTES:
                    continue
                if file_count >= MAX_SOURCE_FILES or total_bytes + info.st_size > MAX_SOURCE_TOTAL_BYTES:
                    raise SandboxError("filtered source projection exceeded its size budget")
                relative = source.relative_to(self.root)
                copied = _copy_source_file(source, self.snapshot_root / relative, info.st_size)
                if copied is None:
                    continue
                total_bytes += copied
                file_count += 1
        (self.snapshot_root / "results").mkdir(mode=0o555)
        projected_script = self.snapshot_root / self.relative_script
        if not projected_script.is_file():
            raise SandboxError("registered agent was excluded from the safe source projection")
        for current, dirs, files in os.walk(self.snapshot_root, topdown=False):
            for name in files:
                try:
                    (Path(current) / name).chmod(0o444)
                except OSError:
                    pass
            for name in dirs:
                try:
                    (Path(current) / name).chmod(0o555)
                except OSError:
                    pass
        self.snapshot_root.chmod(0o555)

    def _build_command(self):
        bwrap = self.runtime["bwrap"]
        prlimit = self.runtime["prlimit"]
        runtime_args, interpreter = _mount_runtime_args()
        sandbox_script = str(PROJECT_MOUNT / self.relative_script.as_posix())
        bwrap_args = [bwrap, "--unshare-all", "--cap-drop", "ALL", "--as-pid-1",
                      "--die-with-parent", "--hostname", "ma-rl-agent",
                      *runtime_args, "--proc", "/proc", "--dev", "/dev",
                      "--size", str(TMPFS_BYTES), "--tmpfs", "/tmp",
                      "--size", str(HOME_TMPFS_BYTES), "--tmpfs", "/home",
                      "--dir", "/home/agent", "--dir", "/workspace",
                      "--ro-bind", str(self.snapshot_root), str(PROJECT_MOUNT),
                      "--bind", str(self.output_root), str(PROJECT_MOUNT / "results"),
                      "--chdir", str(PROJECT_MOUNT), "--clearenv",
                      "--setenv", "PATH", "/usr/bin:/bin:/opt/manus/python/bin",
                      "--setenv", "HOME", "/home/agent",
                      "--setenv", "TMPDIR", "/tmp",
                      "--setenv", "LANG", "C.UTF-8",
                      "--setenv", "LC_ALL", "C.UTF-8",
                      "--setenv", "TZ", "UTC",
                      "--setenv", "PYTHONDONTWRITEBYTECODE", "1",
                      "--setenv", "PYTHONUNBUFFERED", "1",
                      "--setenv", "OPENBLAS_NUM_THREADS", "1",
                      "--setenv", "OMP_NUM_THREADS", "1",
                      "--setenv", "MKL_NUM_THREADS", "1",
                      "--setenv", "NUMEXPR_NUM_THREADS", "1",
                      "--setenv", "VECLIB_MAXIMUM_THREADS", "1",
                      "--", interpreter, "-c", _PID1_RUNNER, sandbox_script, *self.args]
        limits = [f"--cpu={MAX_AGENT_CPU_SECONDS}:{MAX_AGENT_CPU_SECONDS + 1}",
                  f"--as={MAX_AGENT_ADDRESS_SPACE}", f"--fsize={MAX_OUTPUT_BYTES}",
                  f"--nofile={MAX_AGENT_FILE_DESCRIPTORS}", "--core=0", "--memlock=0"]
        return [prlimit, *limits, "--", *bwrap_args]

    def start(self, **popen_kwargs):
        if self.proc is not None:
            raise SandboxError("sandbox process has already been started")
        allowed = {"stdin", "stdout", "stderr", "bufsize", "text", "encoding",
                   "errors", "universal_newlines"}
        if set(popen_kwargs) - allowed:
            self.close()
            raise SandboxError("unsupported sandbox process options")
        command = self._command
        ready_read = None
        ready_write = None
        pidfd = None
        if self.cgroup is not None:
            requested_stdin = popen_kwargs.pop("stdin", subprocess.DEVNULL)
            if requested_stdin != subprocess.DEVNULL:
                self.close()
                raise SandboxError("cgroup-gated sandbox launch does not accept agent input")
            if not hasattr(os, "pidfd_open"):
                self.close()
                raise SandboxUnavailable("cgroup-gated launch requires Linux pidfd support")
            try:
                ready_read, ready_write = os.pipe()
                os.set_inheritable(ready_write, True)
            except OSError as exc:
                for fd in (ready_read, ready_write):
                    if fd is not None:
                        try:
                            os.close(fd)
                        except OSError:
                            pass
                self.close()
                raise SandboxUnavailable(
                    f"cgroup launcher barrier could not be created ({type(exc).__name__})") from None
            popen_kwargs["stdin"] = subprocess.PIPE
            popen_kwargs["pass_fds"] = (ready_write,)
            command = [sys.executable, "-c", _CGROUP_LAUNCHER,
                       str(ready_write), *self._command]
        else:
            popen_kwargs.setdefault("stdin", subprocess.DEVNULL)
        popen_kwargs.setdefault("stdout", subprocess.PIPE)
        popen_kwargs.setdefault("stderr", subprocess.STDOUT)
        try:
            # This object is only constructed after the Linux backend's namespace
            # probe succeeds. Do not route its Linux command through the separate
            # Windows Job Object helper: process-tree ownership is not OS isolation.
            self.proc = subprocess.Popen(command, cwd="/", env={}, close_fds=True,
                                         start_new_session=True, **popen_kwargs)
            if self.cgroup is not None:
                try:
                    os.close(ready_write)
                    ready_write = None
                    ready, _, _ = select.select([ready_read], [], [], 5)
                    if not ready or os.read(ready_read, 1) != b"R":
                        raise SandboxUnavailable("sandbox launcher did not reach its attachment barrier")
                    os.close(ready_read)
                    ready_read = None
                    pidfd = os.pidfd_open(self.proc.pid, 0)
                    process_poll = select.poll()
                    process_poll.register(pidfd, select.POLLIN | select.POLLHUP | select.POLLERR)
                    if process_poll.poll(0):
                        raise SandboxUnavailable("sandbox launcher exited before cgroup attachment")
                    self.cgroup.attach_pid(self.proc.pid)
                    if process_poll.poll(0):
                        raise SandboxUnavailable("sandbox launcher exited during cgroup attachment")
                    self.proc.stdin.write(b"\x01")
                    self.proc.stdin.flush()
                    self.proc.stdin.close()
                    self.proc.stdin = None
                except Exception as exc:
                    try:
                        if self.proc.stdin is not None:
                            self.proc.stdin.close()
                            self.proc.stdin = None
                    except Exception:
                        pass
                    try:
                        self.proc.kill()
                        self.proc.wait(timeout=5)
                    except Exception:
                        pass
                    self.close()
                    raise SandboxUnavailable(
                        f"sandbox launcher could not complete its aggregate cgroup handshake ({type(exc).__name__})") from None
        except OSError as exc:
            self.close()
            raise SandboxUnavailable(f"isolated agent process could not start: {type(exc).__name__}") from None
        finally:
            for fd in (ready_read, ready_write, pidfd):
                if fd is not None:
                    try:
                        os.close(fd)
                    except OSError:
                        pass
        return self.proc

    def assert_output_within_limits(self):
        total = 0
        count = 0
        for current, dirs, files in os.walk(self.output_root, topdown=True, followlinks=False):
            current_path = Path(current)
            dirs[:] = [name for name in dirs if not (current_path / name).is_symlink()]
            for name in files:
                path = current_path / name
                try:
                    info = path.lstat()
                except OSError:
                    continue
                if not stat.S_ISREG(info.st_mode):
                    continue
                total += info.st_size
                count += 1
                if total > MAX_OUTPUT_BYTES or count > MAX_OUTPUT_FILES:
                    raise SandboxOutputLimit("per-run artifact limit exceeded")
        return total, count

    def persist_outputs(self):
        total, count = self.assert_output_within_limits()
        if not count:
            return None
        results_root = self.root / "results"
        runs_root = results_root / "agent-hub-runs"
        for directory in (results_root, runs_root):
            try:
                info = directory.lstat()
            except FileNotFoundError:
                directory.mkdir(mode=0o700)
            else:
                if not stat.S_ISDIR(info.st_mode):
                    raise SandboxError("artifact destination contains a non-directory or symlink")
        destination = runs_root / self.run_id
        try:
            destination.mkdir(mode=0o700)
        except FileExistsError:
            raise SandboxError("artifact destination already exists; refusing to overwrite it") from None
        try:
            for current, dirs, files in os.walk(self.output_root, topdown=True, followlinks=False):
                current_path = Path(current)
                dirs[:] = [name for name in sorted(dirs) if not (current_path / name).is_symlink()]
                for name in sorted(files):
                    source = current_path / name
                    try:
                        info = source.lstat()
                    except OSError:
                        continue
                    if not stat.S_ISREG(info.st_mode):
                        continue
                    relative = source.relative_to(self.output_root)
                    target = destination / relative
                    target.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
                    in_flags = os.O_RDONLY | getattr(os, "O_CLOEXEC", 0) | getattr(os, "O_NOFOLLOW", 0)
                    in_fd = os.open(source, in_flags)
                    out_flags = os.O_WRONLY | os.O_CREAT | os.O_EXCL | getattr(os, "O_CLOEXEC", 0)
                    out_fd = None
                    try:
                        in_info = os.fstat(in_fd)
                        if not stat.S_ISREG(in_info.st_mode) or in_info.st_size > MAX_OUTPUT_BYTES:
                            raise SandboxOutputLimit("artifact changed while it was being collected")
                        out_fd = os.open(target, out_flags, 0o600)
                        copied = 0
                        while True:
                            chunk = os.read(in_fd, min(1024 * 1024, MAX_OUTPUT_BYTES + 1 - copied))
                            if not chunk:
                                break
                            copied += len(chunk)
                            if copied > MAX_OUTPUT_BYTES:
                                raise SandboxOutputLimit("artifact changed while it was being collected")
                            view = memoryview(chunk)
                            while view:
                                written = os.write(out_fd, view)
                                view = view[written:]
                    finally:
                        os.close(in_fd)
                        if out_fd is not None:
                            os.close(out_fd)
        except Exception:
            shutil.rmtree(destination, ignore_errors=True)
            raise
        return str(destination.relative_to(self.root))

    def close(self):
        lease_error = None
        if self.cgroup is not None:
            lease = self.cgroup
            try:
                lease.close()
                self.cgroup = None
            except CgroupError as exc:
                lease_error = exc

        process_error = None
        if self.proc is not None:
            try:
                if self.proc.poll() is None:
                    self.proc.kill()
                self.proc.wait(timeout=5)
            except Exception as exc:
                process_error = exc

        if self.cgroup is not None:
            try:
                self.cgroup.close()
                self.cgroup = None
                lease_error = None
            except CgroupError as exc:
                lease_error = exc

        process_alive = False
        if self.proc is not None:
            try:
                process_alive = self.proc.poll() is None
            except Exception as exc:
                process_alive = True
                process_error = process_error or exc
        if self.cgroup is not None or process_alive:
            cleanup_error = lease_error or process_error or "process or cgroup remains active"
            raise SandboxError(f"sandbox cleanup failed: {cleanup_error}") from None

        if self._snapshot is not None:
            self._snapshot.cleanup()
            self._snapshot = None
        if self._output is not None:
            self._output.cleanup()
            self._output = None
