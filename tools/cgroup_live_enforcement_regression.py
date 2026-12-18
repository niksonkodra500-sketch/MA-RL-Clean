#!/usr/bin/env python3
"""Opt-in live cgroup-v2 enforcement checks for an operator-delegated subtree.

This harness is never invoked automatically. It requires both
MA_RL_CGROUP_ROOT and MA_RL_REQUIRE_CGROUP_LIMITS=1, plus an explicit command
flag. The memory check temporarily lowers only its disposable test cgroup to
128 MiB and deliberately triggers a cgroup OOM. The CPU check verifies the
configured one-core limit, then temporarily lowers only its disposable test
cgroup to 20% for at most 2.5 seconds to observe kernel throttling. Neither
test changes the delegated root or a production run's limits. Run only in a
dedicated subtree with room for 64 tasks and at least 128 MiB of memory.
"""
from __future__ import annotations

import argparse
import os
import select
import subprocess
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
import execution_cgroups as cg

MEMORY_TEST_LIMIT = 128 * 1024 * 1024
MEMORY_TEST_ALLOCATION = 256 * 1024 * 1024
CPU_TEST_QUOTA_US = 20_000

_PIDS_WORKER = r'''import errno, subprocess, sys
print("READY", flush=True)
if sys.stdin.buffer.read(1) != b"R":
    raise SystemExit(125)
children = []
for _ in range(int(sys.argv[1])):
    try:
        children.append(subprocess.Popen(
            [sys.executable, "-c", "import time; time.sleep(300)"],
            stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL, close_fds=True))
    except OSError as exc:
        if exc.errno in (errno.EAGAIN, errno.ENOMEM):
            print("PIDS_LIMIT_REACHED", len(children), flush=True)
            break
        raise
else:
    print("PIDS_LIMIT_NOT_REACHED", len(children), flush=True)
# Keep the parent in the cgroup while the controller observes kernel counters.
sys.stdin.buffer.read(1)
'''

_MEMORY_WORKER = r'''import sys, time
print("READY", flush=True)
if sys.stdin.buffer.read(1) != b"R":
    raise SystemExit(125)
try:
    data = bytearray(int(sys.argv[1]))
    for offset in range(0, len(data), 4096):
        data[offset] = 1
    print("MEMORY_ALLOCATION_COMPLETED", flush=True)
except MemoryError:
    print("PYTHON_MEMORY_ERROR", flush=True)
    time.sleep(300)
else:
    time.sleep(300)
'''

_CPU_WORKER = r'''import sys
print("READY", flush=True)
if sys.stdin.buffer.read(1) != b"R":
    raise SystemExit(125)
value = 1
while True:
    value = (value * 3 + 1) % 1000000007
'''


def require(condition: bool, message: str) -> None:
    if not condition:
        raise RuntimeError(message)
    print(f"PASS: {message}")


def _read_line(proc: subprocess.Popen, timeout: float) -> str:
    if proc.stdout is None:
        raise RuntimeError("worker stdout is unavailable")
    readable, _, _ = select.select([proc.stdout], [], [], timeout)
    if not readable:
        raise RuntimeError(f"worker did not report status within {timeout:g}s")
    line = proc.stdout.readline()
    if not line:
        raise RuntimeError(f"worker exited before reporting status (exit={proc.poll()})")
    return line.strip()


def _start_gated_worker(lease: cg.CgroupV2Lease, code: str, *args: str) -> subprocess.Popen:
    proc = subprocess.Popen(
        [sys.executable, "-u", "-c", code, *args],
        stdin=subprocess.PIPE,
        stdout=subprocess.PIPE,
        stderr=subprocess.STDOUT,
        text=True,
        bufsize=1,
        close_fds=True,
        cwd="/",
        env={},
    )
    try:
        require(_read_line(proc, 5) == "READY", "worker stays behind a start barrier")
        lease.attach_pid(proc.pid)
        require(proc.stdin is not None, "worker start barrier input is available")
        proc.stdin.write("R")
        proc.stdin.flush()
        return proc
    except Exception:
        try:
            proc.kill()
            proc.wait(timeout=5)
        except Exception:
            pass
        raise


def _close_lease(lease: cg.CgroupV2Lease, proc: subprocess.Popen | None) -> None:
    lease.close(timeout=10)
    if proc is not None:
        try:
            proc.wait(timeout=5)
        except subprocess.TimeoutExpired:
            raise RuntimeError("worker remained alive after cgroup-wide cleanup") from None
    require(lease.closed, "per-run cgroup is empty and removed after cleanup")


def check_pids(run_id: str) -> None:
    lease = cg.CgroupV2Lease.from_environment(run_id)
    if lease is None:
        raise RuntimeError("strict cgroup configuration unexpectedly returned no lease")
    proc = None
    try:
        maximum = int(cg._read_control(lease.path / "pids.max"))
        require(maximum == cg.MAX_AGENT_CGROUP_PIDS, "live pids.max matches the configured per-run cap")
        before = lease.limit_events().get("pids.events", {}).get("max")
        require(isinstance(before, int), "live pids.events counter is readable")
        attempts = maximum + 8
        proc = _start_gated_worker(lease, _PIDS_WORKER, str(attempts))
        result = _read_line(proc, 20)
        count_text = result.rsplit(" ", 1)[-1]
        count = int(count_text) if count_text.isdigit() else -1
        require(result.startswith("PIDS_LIMIT_REACHED "), "kernel denies task creation at the per-run pids limit")
        require(0 <= count < attempts, "worker task creation stops below its bounded attempt count")
        after = lease.limit_events().get("pids.events", {}).get("max", before)
        require(after > before, "kernel pids.events max counter records the denied task creation")
    finally:
        _close_lease(lease, proc)


def check_memory_oom(run_id: str) -> None:
    lease = cg.CgroupV2Lease.from_environment(run_id)
    if lease is None:
        raise RuntimeError("strict cgroup configuration unexpectedly returned no lease")
    proc = None
    try:
        cg._write_control(lease.path / "memory.max", str(MEMORY_TEST_LIMIT))
        require(cg._read_control(lease.path / "memory.max") == str(MEMORY_TEST_LIMIT),
                "disposable test cgroup accepts the 128 MiB test-only memory cap")
        before = lease.limit_events().get("memory.events", {}).get("oom_kill")
        require(isinstance(before, int), "live memory.events oom_kill counter is readable")
        proc = _start_gated_worker(lease, _MEMORY_WORKER, str(MEMORY_TEST_ALLOCATION))
        deadline = time.monotonic() + 20
        after = before
        while time.monotonic() < deadline:
            after = lease.limit_events().get("memory.events", {}).get("oom_kill", before)
            if after > before:
                break
            if proc.poll() is not None:
                break
            time.sleep(0.05)
        require(after > before, "kernel memory cgroup OOM counter records the bounded allocation")
        require(not lease.populated(), "memory.oom.group terminates the test cgroup as a unit")
    finally:
        _close_lease(lease, proc)


def check_cpu_quota(run_id: str) -> None:
    lease = cg.CgroupV2Lease.from_environment(run_id)
    if lease is None:
        raise RuntimeError("strict cgroup configuration unexpectedly returned no lease")
    proc = None
    try:
        require(lease.cpu_limited, "delegated CPU controller applies the configured quota")
        expected = f"{cg.CPU_QUOTA_US} {cg.CPU_PERIOD_US}"
        require(cg._read_control(lease.path / "cpu.max") == expected,
                "live cpu.max matches the configured one-core quota")
        before = lease.limit_events().get("cpu.stat", {})
        before_throttled = before.get("nr_throttled")
        before_usec = before.get("throttled_usec")
        require(isinstance(before_throttled, int) and isinstance(before_usec, int),
                "live cpu.stat throttling counters are readable")

        test_limit = f"{CPU_TEST_QUOTA_US} {cg.CPU_PERIOD_US}"
        cg._write_control(lease.path / "cpu.max", test_limit)
        require(cg._read_control(lease.path / "cpu.max") == test_limit,
                "disposable test cgroup accepts the temporary 20% CPU quota")
        proc = _start_gated_worker(lease, _CPU_WORKER)
        deadline = time.monotonic() + 2.5
        after = before
        while time.monotonic() < deadline:
            after = lease.limit_events().get("cpu.stat", {})
            if after.get("nr_throttled", before_throttled) > before_throttled:
                break
            time.sleep(0.05)
        require(after.get("nr_throttled", before_throttled) > before_throttled,
                "kernel cpu.stat records quota throttling under a contained busy worker")
        require(after.get("throttled_usec", before_usec) > before_usec,
                "kernel cpu.stat records nonzero time spent throttled")
    finally:
        _close_lease(lease, proc)


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--pids", action="store_true", help="exercise the 64-task cap and cgroup.kill cleanup")
    parser.add_argument("--memory-oom", action="store_true", help="trigger a bounded OOM in a disposable 128 MiB test cgroup")
    parser.add_argument("--cpu", action="store_true", help="observe throttling on a temporary 20% test quota for at most 2.5 seconds")
    args = parser.parse_args()
    if not args.pids and not args.memory_oom and not args.cpu:
        parser.error("choose an explicit live test: --pids, --memory-oom, and/or --cpu")
    if sys.platform != "linux":
        parser.error("live cgroup-v2 checks require Linux")
    if not os.environ.get("MA_RL_CGROUP_ROOT", "").strip():
        parser.error("set MA_RL_CGROUP_ROOT to an operator-delegated subtree")
    if os.environ.get("MA_RL_REQUIRE_CGROUP_LIMITS", "").strip().lower() not in {"1", "true", "yes"}:
        parser.error("set MA_RL_REQUIRE_CGROUP_LIMITS=1 to require strict live enforcement")

    stamp = f"{os.getpid()}-{time.time_ns()}"
    if args.pids:
        check_pids(f"live-pids-{stamp}")
    if args.memory_oom:
        check_memory_oom(f"live-memory-{stamp}")
    if args.cpu:
        check_cpu_quota(f"live-cpu-{stamp}")
    print("Live cgroup-v2 enforcement checks passed for the selected tests.")
    return 0


if __name__ == "__main__":
    try:
        raise SystemExit(main())
    except (cg.CgroupError, OSError, RuntimeError, ValueError) as exc:
        print(f"FAIL live cgroup-v2 enforcement regression: {type(exc).__name__}: {exc}", file=sys.stderr)
        raise SystemExit(1)
