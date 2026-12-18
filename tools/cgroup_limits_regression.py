#!/usr/bin/env python3
"""Unit regressions for cgroup-v2 resource configuration and lifecycle."""
import os
import tempfile
from pathlib import Path
from unittest import mock

import sys
ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
import execution_cgroups as cg


def check(condition, message):
    if not condition:
        raise AssertionError(message)
    print("PASS:", message)


def expect_unavailable(call, message):
    try:
        call()
    except cg.CgroupUnavailable:
        check(True, message)
    else:
        raise AssertionError(message)


def make_fake_controls(path, cpu=True):
    initial = {
        "cgroup.procs": "",
        "cgroup.events": "populated 0\nfrozen 0\n",
        "cgroup.kill": "",
        "memory.max": "max\n",
        "memory.swap.max": "max\n",
        "memory.oom.group": "0\n",
        "pids.max": "max\n",
        "memory.events": "low 0\nhigh 0\nmax 0\noom 0\noom_kill 0\n",
        "pids.events": "max 0\n",
        "cpu.stat": "usage_usec 0\nuser_usec 0\nsystem_usec 0\n",
    }
    if cpu:
        initial["cpu.max"] = "max 100000\n"
    for name, content in initial.items():
        (path / name).write_text(content, encoding="ascii")


def main():
    no_config = {"MA_RL_REQUIRE_CGROUP_LIMITS": "0"}
    check(cg.CgroupV2Lease.from_environment("test-run", no_config) is None,
          "aggregate cgroups remain optional until a delegated subtree is configured")
    expect_unavailable(
        lambda: cg.CgroupV2Lease.from_environment(
            "test-run", {"MA_RL_REQUIRE_CGROUP_LIMITS": "1"}),
        "strict aggregate mode fails closed when no cgroup root is configured")
    expect_unavailable(
        lambda: cg.CgroupV2Lease.from_environment(
            "test-run", {"MA_RL_REQUIRE_CGROUP_LIMITS": "maybe"}),
        "invalid strict-mode configuration is rejected")

    with tempfile.TemporaryDirectory(prefix="ma-rl-cgroup-path-test-") as temporary:
        temp = Path(temporary)
        mountinfo = temp / "mountinfo"
        mountinfo.write_text(
            "29 23 0:26 /service.slice /sys/fs/cgroup\\040worker rw - cgroup2 cgroup2 rw\n",
            encoding="utf-8")
        mounts = list(cg._cgroup2_mounts(mountinfo))
        check(mounts == [(Path("/sys/fs/cgroup worker"), Path("/service.slice"))],
              "cgroup v2 mount parsing recognizes hierarchy roots and escaped mount paths")
        mount = temp / "mounted-cgroup"
        current = mount / "worker"
        current.mkdir(parents=True)
        cgroup_file = temp / "self-cgroup"
        cgroup_file.write_text("0::/service/worker\n", encoding="ascii")
        check(cg._current_cgroup_path(mount, Path("/service"), cgroup_file)
              == current,
              "current cgroup path is resolved relative to the visible mount root")
        outer_mount = temp / "outer-mount"
        inner_mount = outer_mount / "namespace-view"
        target = inner_mount / "service"
        target.mkdir(parents=True)
        with mock.patch.object(cg, "_cgroup2_mounts", return_value=[
                (outer_mount, Path("/")), (inner_mount, Path("/nested"))]):
            check(cg._find_cgroup2_mount(target) == (inner_mount, Path("/nested")),
                  "nested cgroup mounts select the most-specific visible hierarchy")

    with tempfile.TemporaryDirectory(prefix="ma-rl-cgroup-test-") as temporary:
        mount = Path(temporary) / "sys" / "fs" / "cgroup"
        root = mount / "service"
        root.mkdir(parents=True)
        (root / "cgroup.controllers").write_text("cpu memory pids\n", encoding="ascii")
        env = {"MA_RL_CGROUP_ROOT": str(root), "MA_RL_REQUIRE_CGROUP_LIMITS": "1"}
        original_mkdir = Path.mkdir
        leases = []

        def fake_mkdir(path, *args, **kwargs):
            result = original_mkdir(path, *args, **kwargs)
            if path.parent == root and path.name.startswith("ma-rl-"):
                make_fake_controls(path, cpu=True)
            return result

        with mock.patch.object(cg, "_find_cgroup2_mount", return_value=(mount, Path("/"))), \
             mock.patch.object(cg, "_current_cgroup_path", return_value=root.parent):
            expect_unavailable(
                lambda: cg.CgroupV2Lease.from_environment("escape-check", env),
                "configured subtree outside the current service cgroup is rejected")
        (root / "cgroup.controllers").write_text("pids\n", encoding="ascii")
        with mock.patch.object(cg, "_find_cgroup2_mount", return_value=(mount, Path("/"))), \
             mock.patch.object(cg, "_current_cgroup_path", return_value=root):
            expect_unavailable(
                lambda: cg.CgroupV2Lease.from_environment("missing-controller", env),
                "delegation missing a mandatory resource controller is rejected")
        (root / "cgroup.controllers").write_text("cpu memory pids\n", encoding="ascii")
        symlink_root = Path(temporary) / "service-alias"
        symlink_root.symlink_to(root, target_is_directory=True)
        expect_unavailable(
            lambda: cg.CgroupV2Lease.from_environment(
                "symlink-check", {"MA_RL_CGROUP_ROOT": str(symlink_root)}),
            "symlinked delegated roots are rejected even when aggregate mode is optional")
        expect_unavailable(
            lambda: cg.CgroupV2Lease.from_environment(
                "invalid-config", {"MA_RL_CGROUP_ROOT": str(root / "missing")}),
            "a configured but invalid root fails closed instead of silently dropping limits")

        with mock.patch.object(cg, "_find_cgroup2_mount", return_value=(mount, Path("/"))), \
             mock.patch.object(cg, "_current_cgroup_path", return_value=root), \
             mock.patch.object(Path, "mkdir", new=fake_mkdir):
            lease = cg.CgroupV2Lease.from_environment("task-123-step-a", env)
            leases.append(lease)
            check(cg._read_control(lease.path / "memory.max") == str(cg.MAX_AGENT_CGROUP_MEMORY_BYTES),
                  "each run receives a hard aggregate memory limit")
            check(cg._read_control(lease.path / "memory.swap.max") == "0"
                  and cg._read_control(lease.path / "memory.oom.group") == "1",
                  "swap is disabled for the run and aggregate OOM kills the whole cgroup")
            check(cg._read_control(lease.path / "pids.max") == str(cg.MAX_AGENT_CGROUP_PIDS),
                  "forked descendants share a bounded aggregate process-count limit")
            check(lease.cpu_limited
                  and cg._read_control(lease.path / "cpu.max")
                  == f"{cg.CPU_QUOTA_US} {cg.CPU_PERIOD_US}",
                  "delegated CPU controller receives a one-core aggregate quota")
            lease.attach_pid(12345)
            check("12345" in cg._read_control(lease.path / "cgroup.procs").split(),
                  "the gated launcher is attached and membership is verified before exec")
            check(lease.limit_events()["memory.events"]["oom_kill"] == 0,
                  "kernel memory and process-limit counters can be read for run diagnostics")

            populated_values = iter((True, False, False))
            with mock.patch.object(lease, "populated", side_effect=lambda: next(populated_values)), \
                 mock.patch.object(cg, "_write_control", wraps=cg._write_control) as write_control:
                original_rmdir = Path.rmdir

                def remove_fake_cgroup_files(path):
                    if path == lease.path:
                        for entry in path.iterdir():
                            entry.unlink()
                    return original_rmdir(path)

                with mock.patch.object(Path, "rmdir", new=remove_fake_cgroup_files):
                    lease.close()
                check(any(call.args[0] == lease.path / "cgroup.kill" and call.args[1] == "1"
                          for call in write_control.call_args_list),
                      "shutdown writes cgroup.kill before releasing the per-run resource group")
                check(lease.closed, "per-run cgroup lease closes cleanly after descendants are gone")

    with tempfile.TemporaryDirectory(prefix="ma-rl-cgroup-no-cpu-") as temporary:
        root = Path(temporary)
        original_mkdir = Path.mkdir

        def fake_mkdir_no_cpu(path, *args, **kwargs):
            result = original_mkdir(path, *args, **kwargs)
            if path.parent == root and path.name.startswith("ma-rl-"):
                make_fake_controls(path, cpu=False)
            return result

        with mock.patch.object(Path, "mkdir", new=fake_mkdir_no_cpu):
            lease = cg.CgroupV2Lease._create(root, "without-cpu", {"memory", "pids"})
            check(not lease.cpu_limited,
                  "memory and process hard limits remain available when CPU controller is not delegated")
            original_rmdir = Path.rmdir

            def remove_fake_cgroup_files(path):
                if path == lease.path:
                    for entry in path.iterdir():
                        entry.unlink()
                return original_rmdir(path)

            with mock.patch.object(Path, "rmdir", new=remove_fake_cgroup_files):
                lease.close()

    with tempfile.TemporaryDirectory(prefix="ma-rl-cgroup-cpu-failure-") as temporary:
        root = Path(temporary)
        original_mkdir = Path.mkdir

        def fake_cpu_mkdir(path, *args, **kwargs):
            result = original_mkdir(path, *args, **kwargs)
            if path.parent == root and path.name.startswith("ma-rl-"):
                make_fake_controls(path, cpu=True)
            return result

        original_write = cg._write_control

        def reject_cpu_quota(path, value):
            if path.name == "cpu.max":
                raise cg.CgroupUnavailable("synthetic CPU quota rejection")
            return original_write(path, value)

        original_rmdir = Path.rmdir

        def remove_fake_controls(path):
            if path.parent == root and path.name.startswith("ma-rl-"):
                for entry in path.iterdir():
                    entry.unlink()
            return original_rmdir(path)

        with mock.patch.object(Path, "mkdir", new=fake_cpu_mkdir), \
             mock.patch.object(cg, "_write_control", side_effect=reject_cpu_quota), \
             mock.patch.object(Path, "rmdir", new=remove_fake_controls):
            expect_unavailable(
                lambda: cg.CgroupV2Lease._create(root, "cpu-write-failure", {"memory", "pids", "cpu"}),
                "advertised CPU quota setup failure fails closed instead of running uncapped")
        check(not list(root.glob("ma-rl-*")),
              "failed cgroup setup removes the empty per-run group when rollback succeeds")

    with tempfile.TemporaryDirectory(prefix="ma-rl-cgroup-rollback-failure-") as temporary:
        root = Path(temporary)
        original_mkdir = Path.mkdir

        def fake_rollback_mkdir(path, *args, **kwargs):
            result = original_mkdir(path, *args, **kwargs)
            if path.parent == root and path.name.startswith("ma-rl-"):
                make_fake_controls(path, cpu=True)
            return result

        original_write = cg._write_control

        def reject_quota_during_setup(path, value):
            if path.name == "cpu.max":
                raise cg.CgroupUnavailable("synthetic CPU quota rejection")
            return original_write(path, value)

        original_rmdir = Path.rmdir

        def refuse_cgroup_rollback(path):
            if path.parent == root and path.name.startswith("ma-rl-"):
                raise PermissionError("synthetic per-run cgroup removal denial")
            return original_rmdir(path)

        with mock.patch.object(Path, "mkdir", new=fake_rollback_mkdir), \
             mock.patch.object(cg, "_write_control", side_effect=reject_quota_during_setup), \
             mock.patch.object(Path, "rmdir", new=refuse_cgroup_rollback):
            try:
                cg.CgroupV2Lease._create(root, "rollback-failure", {"memory", "pids", "cpu"})
            except cg.CgroupUnavailable as exc:
                check("setup failed" in str(exc) and "cleanup failed" in str(exc),
                      "setup and cgroup rollback failures are both surfaced")
            else:
                raise AssertionError("failed cgroup rollback was reported as successful setup cleanup")
            check(len(list(root.glob("ma-rl-*"))) == 1,
                  "an orphaned per-run group remains observable when rollback is denied")

    with tempfile.TemporaryDirectory(prefix="ma-rl-cgroup-cleanup-test-") as temporary:
        root = Path(temporary)
        original_mkdir = Path.mkdir

        def fake_cleanup_mkdir(path, *args, **kwargs):
            result = original_mkdir(path, *args, **kwargs)
            if path.parent == root and path.name.startswith("ma-rl-"):
                make_fake_controls(path, cpu=False)
            return result

        with mock.patch.object(Path, "mkdir", new=fake_cleanup_mkdir):
            lease = cg.CgroupV2Lease._create(root, "cleanup-retry", {"memory", "pids"})
            with mock.patch.object(lease, "populated", return_value=True):
                try:
                    lease.close(timeout=0)
                except cg.CgroupError:
                    pass
                else:
                    raise AssertionError("still-populated cgroup was reported as cleaned")
            check(not lease.closed,
                  "failed cleanup leaves the cgroup lease open for an explicit retry")
            with mock.patch.object(lease, "populated", return_value=False):
                original_rmdir = Path.rmdir

                def remove_fake_cgroup_files(path):
                    if path == lease.path:
                        for entry in path.iterdir():
                            entry.unlink()
                    return original_rmdir(path)

            with mock.patch.object(Path, "rmdir", new=remove_fake_cgroup_files):
                lease.close()
            check(lease.closed, "an empty cgroup can be retried and cleaned after a prior failure")

    with tempfile.TemporaryDirectory(prefix="ma-rl-cgroup-missing-control-") as temporary:
        root = Path(temporary)
        original_mkdir = Path.mkdir

        def fake_missing_control_mkdir(path, *args, **kwargs):
            result = original_mkdir(path, *args, **kwargs)
            if path.parent == root and path.name.startswith("ma-rl-"):
                make_fake_controls(path, cpu=False)
            return result

        with mock.patch.object(Path, "mkdir", new=fake_missing_control_mkdir):
            lease = cg.CgroupV2Lease._create(root, "missing-kill-control", {"memory", "pids"})
            (lease.path / "cgroup.kill").unlink()
            with mock.patch.object(lease, "populated", return_value=True):
                try:
                    lease.close(timeout=0)
                except cg.CgroupError:
                    pass
                else:
                    raise AssertionError("missing cgroup.kill was reported as successful teardown")
            check(not lease.closed and lease.path.is_dir(),
                  "missing cgroup.kill leaves cleanup explicitly failed and the lease directory retained")

    print("Cgroup limit regression: all checks passed.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
