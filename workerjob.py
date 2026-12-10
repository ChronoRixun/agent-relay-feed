# SPDX-License-Identifier: Apache-2.0
# Copyright 2026 ChronoRixun
"""Keep every process a worker starts together, so stopping the worker stops them all (Windows).

On Windows a process whose parent has exited is no longer part of its parent's process tree: a
worker that starts a game with `nohup ... &` from a shell that then ends leaves that game outside
the tree `taskkill /T` stops. A job object has no such gap. Every process started inside it stays
in it, so the runner starts an unsandboxed worker suspended, puts it in a job object of its own and
only then lets it run. Stopping the job ends every process in it, and so does closing the job:
when the job is over, or when the runner itself dies, nothing the worker started is left behind.

Breaking away is not allowed: Git Bash's runtime asks to leave any job that allows it, so a
`nohup ... &` from a worker's shell would escape. The bridge's own `run` and `bg` still start
independent jobs from inside a worker, through WMI, as they do from inside Claude Code (whose job
object forbids breaking away too).

Elsewhere a worker already runs in a process group of its own, which the runner stops as a whole;
there, and whenever Windows refuses, `start` returns no job and the caller works as before.
"""
import ctypes
import os
import subprocess

CREATE_SUSPENDED = 0x00000004
JOB_OBJECT_LIMIT_KILL_ON_JOB_CLOSE = 0x00002000
JOB_OBJECT_EXTENDED_LIMIT_INFORMATION_CLASS = 9


if os.name == "nt":
    from ctypes import wintypes

    class _IoCounters(ctypes.Structure):
        _fields_ = [(name, ctypes.c_ulonglong) for name in (
            "ReadOperationCount", "WriteOperationCount", "OtherOperationCount",
            "ReadTransferCount", "WriteTransferCount", "OtherTransferCount")]

    class _BasicLimits(ctypes.Structure):
        _fields_ = [("PerProcessUserTimeLimit", ctypes.c_longlong), ("PerJobUserTimeLimit", ctypes.c_longlong),
                    ("LimitFlags", wintypes.DWORD), ("MinimumWorkingSetSize", ctypes.c_size_t),
                    ("MaximumWorkingSetSize", ctypes.c_size_t), ("ActiveProcessLimit", wintypes.DWORD),
                    ("Affinity", ctypes.c_size_t), ("PriorityClass", wintypes.DWORD),
                    ("SchedulingClass", wintypes.DWORD)]

    class _ExtendedLimits(ctypes.Structure):
        _fields_ = [("BasicLimitInformation", _BasicLimits), ("IoInfo", _IoCounters),
                    ("ProcessMemoryLimit", ctypes.c_size_t), ("JobMemoryLimit", ctypes.c_size_t),
                    ("PeakProcessMemoryUsed", ctypes.c_size_t), ("PeakJobMemoryUsed", ctypes.c_size_t)]

    def _kernel32():
        k32 = ctypes.WinDLL("kernel32", use_last_error=True)
        k32.CreateJobObjectW.restype = wintypes.HANDLE
        k32.CreateJobObjectW.argtypes = (ctypes.c_void_p, wintypes.LPCWSTR)
        k32.SetInformationJobObject.restype = wintypes.BOOL
        k32.SetInformationJobObject.argtypes = (wintypes.HANDLE, ctypes.c_int, ctypes.c_void_p, wintypes.DWORD)
        k32.AssignProcessToJobObject.restype = wintypes.BOOL
        k32.AssignProcessToJobObject.argtypes = (wintypes.HANDLE, wintypes.HANDLE)
        k32.TerminateJobObject.restype = wintypes.BOOL
        k32.TerminateJobObject.argtypes = (wintypes.HANDLE, wintypes.UINT)
        k32.CloseHandle.restype = wintypes.BOOL
        k32.CloseHandle.argtypes = (wintypes.HANDLE,)
        k32.QueryInformationJobObject.restype = wintypes.BOOL
        k32.QueryInformationJobObject.argtypes = (wintypes.HANDLE, ctypes.c_int, ctypes.c_void_p, wintypes.DWORD,
                                                  ctypes.c_void_p)
        return k32

    class _Accounting(ctypes.Structure):
        _fields_ = [("TotalUserTime", ctypes.c_longlong), ("TotalKernelTime", ctypes.c_longlong),
                    ("ThisPeriodTotalUserTime", ctypes.c_longlong), ("ThisPeriodTotalKernelTime", ctypes.c_longlong),
                    ("TotalPageFaultCount", wintypes.DWORD), ("TotalProcesses", wintypes.DWORD),
                    ("ActiveProcesses", wintypes.DWORD), ("TotalTerminatedProcesses", wintypes.DWORD)]

    def _resume(process_handle):
        ntdll = ctypes.WinDLL("ntdll")
        ntdll.NtResumeProcess.restype = ctypes.c_long
        ntdll.NtResumeProcess.argtypes = (wintypes.HANDLE,)
        return ntdll.NtResumeProcess(process_handle) == 0


class WorkerJob:
    """A Windows job object holding one worker and everything it starts."""

    def __init__(self, handle, kernel32):
        self._handle, self._k32 = handle, kernel32

    @classmethod
    def start(cls, cmd, **popen_kw):
        """subprocess.Popen(cmd, **popen_kw), inside a new job object where possible. Returns
        (process, job); job is None when there is no job object (not Windows, or Windows refused),
        and the process then runs exactly as a plain Popen would."""
        if os.name != "nt":
            return subprocess.Popen(cmd, **popen_kw), None
        try:
            k32 = _kernel32()
            handle = k32.CreateJobObjectW(None, None)
        except (OSError, AttributeError):
            return subprocess.Popen(cmd, **popen_kw), None
        if not handle:
            return subprocess.Popen(cmd, **popen_kw), None
        info = _ExtendedLimits()
        info.BasicLimitInformation.LimitFlags = JOB_OBJECT_LIMIT_KILL_ON_JOB_CLOSE
        if not k32.SetInformationJobObject(handle, JOB_OBJECT_EXTENDED_LIMIT_INFORMATION_CLASS,
                                           ctypes.byref(info), ctypes.sizeof(info)):
            k32.CloseHandle(handle)
            return subprocess.Popen(cmd, **popen_kw), None
        flags = popen_kw.pop("creationflags", 0)
        try:
            proc = subprocess.Popen(cmd, creationflags=flags | CREATE_SUSPENDED, **popen_kw)
        except BaseException:
            k32.CloseHandle(handle)
            raise
        # suspended: nothing has run yet, so nothing it starts can be outside the job
        assigned = bool(k32.AssignProcessToJobObject(handle, int(proc._handle)))
        if not _resume(int(proc._handle)):
            proc.kill()             # it would wait suspended forever
            k32.CloseHandle(handle)
            raise OSError("could not resume the worker process after putting it in its job object")
        if not assigned:
            k32.CloseHandle(handle)
            return proc, None
        return proc, cls(handle, k32)

    def active(self):
        """How many processes are still running in the job (None if it cannot be read)."""
        if not self._handle:
            return 0
        info = _Accounting()
        if not self._k32.QueryInformationJobObject(self._handle, 1, ctypes.byref(info), ctypes.sizeof(info), None):
            return None
        return int(info.ActiveProcesses)

    def stop(self):
        """End every process in the job now."""
        if self._handle:
            self._k32.TerminateJobObject(self._handle, 1)

    def close(self):
        """Let go of the job. Anything still running in it is ended (the job kills on close)."""
        if self._handle:
            self._k32.CloseHandle(self._handle)
            self._handle = None
