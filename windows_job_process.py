"""Fail-closed Windows Job Object ownership for child process trees.

This module does not provide an OS sandbox. MA-RL agent execution remains
Linux-only until a separately validated Windows isolation backend exists.
When used, a process is created suspended, assigned to a kill-on-close Job
Object, and only then resumed so user code cannot launch unowned descendants.
"""
from __future__ import annotations

import ctypes
import os
import signal
import subprocess
import threading
import time

CREATE_SUSPENDED = 0x00000004
JOB_OBJECT_LIMIT_KILL_ON_JOB_CLOSE = 0x00002000
JOB_OBJECT_EXTENDED_LIMIT_INFORMATION = 9
PROCESS_TERMINATE = 0x0001
PROCESS_SET_QUOTA = 0x0100
THREAD_SUSPEND_RESUME = 0x0002
TH32CS_SNAPTHREAD = 0x00000004
ERROR_NO_MORE_FILES = 18


class WindowsJobError(OSError):
    """Windows process-tree ownership could not be established or maintained."""


class _IoCounters(ctypes.Structure):
    _fields_ = [
        ("ReadOperationCount", ctypes.c_uint64),
        ("WriteOperationCount", ctypes.c_uint64),
        ("OtherOperationCount", ctypes.c_uint64),
        ("ReadTransferCount", ctypes.c_uint64),
        ("WriteTransferCount", ctypes.c_uint64),
        ("OtherTransferCount", ctypes.c_uint64),
    ]


class _JobBasicLimitInformation(ctypes.Structure):
    _fields_ = [
        ("PerProcessUserTimeLimit", ctypes.c_int64),
        ("PerJobUserTimeLimit", ctypes.c_int64),
        ("LimitFlags", ctypes.c_uint32),
        ("MinimumWorkingSetSize", ctypes.c_size_t),
        ("MaximumWorkingSetSize", ctypes.c_size_t),
        ("ActiveProcessLimit", ctypes.c_uint32),
        ("Affinity", ctypes.c_size_t),
        ("PriorityClass", ctypes.c_uint32),
        ("SchedulingClass", ctypes.c_uint32),
    ]


class _JobExtendedLimitInformation(ctypes.Structure):
    _fields_ = [
        ("BasicLimitInformation", _JobBasicLimitInformation),
        ("IoInfo", _IoCounters),
        ("ProcessMemoryLimit", ctypes.c_size_t),
        ("JobMemoryLimit", ctypes.c_size_t),
        ("PeakProcessMemoryUsed", ctypes.c_size_t),
        ("PeakJobMemoryUsed", ctypes.c_size_t),
    ]


class _ThreadEntry32(ctypes.Structure):
    _fields_ = [
        ("dwSize", ctypes.c_uint32),
        ("cntUsage", ctypes.c_uint32),
        ("th32ThreadID", ctypes.c_uint32),
        ("th32OwnerProcessID", ctypes.c_uint32),
        ("tpBasePri", ctypes.c_int32),
        ("tpDeltaPri", ctypes.c_int32),
        ("dwFlags", ctypes.c_uint32),
    ]


def _win_error(operation: str) -> WindowsJobError:
    get_last_error = getattr(ctypes, "get_last_error", None)
    code = get_last_error() if get_last_error is not None else 0
    return WindowsJobError(f"{operation} failed (Windows error {code})")


class _NativeWin32Api:
    """Small ctypes boundary; instantiation is allowed only on Windows."""

    def __init__(self):
        if os.name != "nt" or not hasattr(ctypes, "WinDLL"):
            raise WindowsJobError("Windows Job Objects are available only on Windows")
        self.kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
        self._configure_signatures()

    def _configure_signatures(self):
        kernel = self.kernel32
        handle = ctypes.c_void_p
        kernel.CreateJobObjectW.argtypes = [handle, ctypes.c_wchar_p]
        kernel.CreateJobObjectW.restype = handle
        kernel.SetInformationJobObject.argtypes = [handle, ctypes.c_int, handle, ctypes.c_uint32]
        kernel.SetInformationJobObject.restype = ctypes.c_int
        kernel.OpenProcess.argtypes = [ctypes.c_uint32, ctypes.c_int, ctypes.c_uint32]
        kernel.OpenProcess.restype = handle
        kernel.AssignProcessToJobObject.argtypes = [handle, handle]
        kernel.AssignProcessToJobObject.restype = ctypes.c_int
        kernel.TerminateJobObject.argtypes = [handle, ctypes.c_uint32]
        kernel.TerminateJobObject.restype = ctypes.c_int
        kernel.CloseHandle.argtypes = [handle]
        kernel.CloseHandle.restype = ctypes.c_int
        kernel.CreateToolhelp32Snapshot.argtypes = [ctypes.c_uint32, ctypes.c_uint32]
        kernel.CreateToolhelp32Snapshot.restype = handle
        kernel.Thread32First.argtypes = [handle, ctypes.POINTER(_ThreadEntry32)]
        kernel.Thread32First.restype = ctypes.c_int
        kernel.Thread32Next.argtypes = [handle, ctypes.POINTER(_ThreadEntry32)]
        kernel.Thread32Next.restype = ctypes.c_int
        kernel.OpenThread.argtypes = [ctypes.c_uint32, ctypes.c_int, ctypes.c_uint32]
        kernel.OpenThread.restype = handle
        kernel.ResumeThread.argtypes = [handle]
        kernel.ResumeThread.restype = ctypes.c_uint32

    def close_handle(self, handle):
        if handle and not self.kernel32.CloseHandle(handle):
            raise _win_error("CloseHandle")

    def create_kill_on_close_job(self):
        handle = self.kernel32.CreateJobObjectW(None, None)
        if not handle:
            raise _win_error("CreateJobObjectW")
        info = _JobExtendedLimitInformation()
        info.BasicLimitInformation.LimitFlags = JOB_OBJECT_LIMIT_KILL_ON_JOB_CLOSE
        if not self.kernel32.SetInformationJobObject(
                handle, JOB_OBJECT_EXTENDED_LIMIT_INFORMATION,
                ctypes.byref(info), ctypes.sizeof(info)):
            error = _win_error("SetInformationJobObject")
            try:
                self.close_handle(handle)
            except OSError:
                pass
            raise error
        return handle

    def assign_process(self, job_handle, pid: int):
        rights = PROCESS_SET_QUOTA | PROCESS_TERMINATE
        process_handle = self.kernel32.OpenProcess(rights, False, pid)
        if not process_handle:
            raise _win_error("OpenProcess")
        try:
            if not self.kernel32.AssignProcessToJobObject(job_handle, process_handle):
                raise _win_error("AssignProcessToJobObject")
        finally:
            self.close_handle(process_handle)

    def resume_initial_thread(self, pid: int):
        snapshot = self.kernel32.CreateToolhelp32Snapshot(TH32CS_SNAPTHREAD, 0)
        invalid_handle = ctypes.c_void_p(-1).value
        if not snapshot or snapshot == invalid_handle:
            raise _win_error("CreateToolhelp32Snapshot")
        try:
            entry = _ThreadEntry32()
            entry.dwSize = ctypes.sizeof(entry)
            if not self.kernel32.Thread32First(snapshot, ctypes.byref(entry)):
                raise _win_error("Thread32First")
            thread_ids = []
            while True:
                if entry.th32OwnerProcessID == pid:
                    thread_ids.append(entry.th32ThreadID)
                entry.dwSize = ctypes.sizeof(entry)
                if self.kernel32.Thread32Next(snapshot, ctypes.byref(entry)):
                    continue
                get_last_error = getattr(ctypes, "get_last_error", None)
                code = get_last_error() if get_last_error is not None else ERROR_NO_MORE_FILES
                if code != ERROR_NO_MORE_FILES:
                    raise WindowsJobError(f"Thread32Next failed (Windows error {code})")
                break
            if len(thread_ids) != 1:
                raise WindowsJobError(
                    f"expected one suspended primary thread, found {len(thread_ids)}")
            thread_handle = self.kernel32.OpenThread(
                THREAD_SUSPEND_RESUME, False, thread_ids[0])
            if not thread_handle:
                raise _win_error("OpenThread")
            try:
                previous_count = self.kernel32.ResumeThread(thread_handle)
                if previous_count == 0xFFFFFFFF:
                    raise _win_error("ResumeThread")
                if previous_count != 1:
                    raise WindowsJobError(
                        f"primary thread had unexpected suspend count {previous_count}")
            finally:
                self.close_handle(thread_handle)
        finally:
            self.close_handle(snapshot)

    def terminate_job(self, job_handle, exit_code: int = 1):
        if job_handle and not self.kernel32.TerminateJobObject(job_handle, exit_code):
            raise _win_error("TerminateJobObject")


class JobOwnedProcess:
    """Popen-compatible wrapper whose Job Object owns the process tree."""

    def __init__(self, process, job_handle, api):
        self._process = process
        self._job_handle = job_handle
        self._api = api
        self._lock = threading.RLock()

    def __getattr__(self, name):
        return getattr(self._process, name)

    def _release_job(self, terminate=False):
        with self._lock:
            handle = self._job_handle
            if handle is None:
                return
            termination_error = None
            if terminate:
                try:
                    self._api.terminate_job(handle, 1)
                except OSError as exc:
                    termination_error = exc
            try:
                # KILL_ON_JOB_CLOSE terminates any surviving descendants.
                self._api.close_handle(handle)
            except OSError:
                if termination_error is not None:
                    raise termination_error
                raise
            self._job_handle = None
            if termination_error is not None:
                raise termination_error

    def poll(self):
        result = self._process.poll()
        if result is not None:
            self._release_job()
        return result

    def wait(self, timeout=None):
        result = self._process.wait(timeout=timeout)
        self._release_job()
        return result

    def communicate(self, input=None, timeout=None):
        result = {}
        errors = []

        def run_communicate():
            try:
                result["value"] = self._process.communicate(input=input, timeout=timeout)
            except BaseException as exc:
                errors.append(exc)

        worker = threading.Thread(target=run_communicate, name="ma-rl-job-communicate", daemon=True)
        worker.start()
        while worker.is_alive():
            if self._process.poll() is not None:
                self._release_job()
            worker.join(timeout=0.05)
        if errors:
            raise errors[0]
        self._release_job()
        return result.get("value")

    def terminate(self):
        if self._job_handle is not None:
            self._api.terminate_job(self._job_handle, 1)
        elif self._process.poll() is None:
            self._process.terminate()

    def kill(self):
        if self._job_handle is not None:
            self._api.terminate_job(self._job_handle, 1)
        elif self._process.poll() is None:
            self._process.kill()

    def send_signal(self, sig):
        if sig in (getattr(signal, "SIGTERM", None), getattr(signal, "SIGKILL", None)):
            self.terminate()
        else:
            self._process.send_signal(sig)

    def close(self):
        self._release_job(terminate=True)

    def __enter__(self):
        return self

    def __exit__(self, exc_type, exc_value, traceback):
        if self.poll() is None:
            self.close()
        try:
            self.wait(timeout=5)
        except subprocess.TimeoutExpired:
            pass
        return False

    def __del__(self):
        try:
            self._release_job()
        except Exception:
            pass


def _spawn_with_job_api(args, api, popen_factory, **kwargs) -> JobOwnedProcess:
    flags = kwargs.pop("creationflags", 0)
    kwargs["creationflags"] = flags | CREATE_SUSPENDED
    process = popen_factory(args, **kwargs)
    job_handle = None
    try:
        job_handle = api.create_kill_on_close_job()
        api.assign_process(job_handle, process.pid)
        # User code is still suspended until the job owns the process.
        api.resume_initial_thread(process.pid)
        return JobOwnedProcess(process, job_handle, api)
    except BaseException:
        if job_handle is not None:
            try:
                api.terminate_job(job_handle, 1)
            except Exception:
                pass
        try:
            process.kill()
        except Exception:
            pass
        try:
            process.wait(timeout=5)
        except Exception:
            pass
        if job_handle is not None:
            try:
                api.close_handle(job_handle)
            except Exception:
                pass
        raise


def spawn_process_in_job(args, **kwargs) -> JobOwnedProcess:
    """Start a Windows process suspended and attach it before user code resumes."""
    if os.name != "nt":
        raise WindowsJobError("Windows Job Object process launch is available only on Windows")
    api = _NativeWin32Api()
    return _spawn_with_job_api(args, api, subprocess.Popen, **kwargs)
