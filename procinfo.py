# SPDX-License-Identifier: Apache-2.0
# Copyright 2026 ChronoRixun
"""Read the running processes and their CPU time straight from Windows, without starting PowerShell.

Starting PowerShell for a process list costs about a second of CPU each time, and the board asks for one on every
call. These functions ask Windows directly (ctypes), which takes a few milliseconds. Everything here returns None
when Windows refuses or this is not Windows, and the caller falls back to its old way.

A process this user may not open (a system service, another user's program) is still listed, by name, with no path
or command line, as PowerShell's own listing shows it to an unelevated user.
"""
import ctypes
import os

TH32CS_SNAPPROCESS = 0x00000002
PROCESS_QUERY_LIMITED_INFORMATION = 0x1000
PROCESS_TERMINATE = 0x0001
PROCESS_COMMAND_LINE_INFORMATION = 60            # NtQueryInformationProcess class, Windows 8.1 and later
STATUS_INFO_LENGTH_MISMATCH = 0xC0000004
INVALID_HANDLE_VALUE = ctypes.c_void_p(-1).value

_api = None

if os.name == "nt":
    from ctypes import wintypes

    class _ProcessEntry(ctypes.Structure):
        _fields_ = [("dwSize", wintypes.DWORD), ("cntUsage", wintypes.DWORD), ("th32ProcessID", wintypes.DWORD),
                    ("th32DefaultHeapID", ctypes.c_size_t), ("th32ModuleID", wintypes.DWORD),
                    ("cntThreads", wintypes.DWORD), ("th32ParentProcessID", wintypes.DWORD),
                    ("pcPriClassBase", ctypes.c_long), ("dwFlags", wintypes.DWORD),
                    ("szExeFile", ctypes.c_wchar * 260)]

    class _UnicodeString(ctypes.Structure):
        _fields_ = [("Length", ctypes.c_ushort), ("MaximumLength", ctypes.c_ushort), ("Buffer", ctypes.c_void_p)]

    def _load():
        global _api
        if _api is None:
            k32 = ctypes.WinDLL("kernel32", use_last_error=True)
            ntdll = ctypes.WinDLL("ntdll")
            k32.CreateToolhelp32Snapshot.restype = wintypes.HANDLE
            k32.CreateToolhelp32Snapshot.argtypes = (wintypes.DWORD, wintypes.DWORD)
            for fn in (k32.Process32FirstW, k32.Process32NextW):
                fn.restype = wintypes.BOOL
                fn.argtypes = (wintypes.HANDLE, ctypes.POINTER(_ProcessEntry))
            k32.OpenProcess.restype = wintypes.HANDLE
            k32.OpenProcess.argtypes = (wintypes.DWORD, wintypes.BOOL, wintypes.DWORD)
            k32.QueryFullProcessImageNameW.restype = wintypes.BOOL
            k32.QueryFullProcessImageNameW.argtypes = (wintypes.HANDLE, wintypes.DWORD, wintypes.LPWSTR,
                                                       ctypes.POINTER(wintypes.DWORD))
            k32.GetProcessTimes.restype = wintypes.BOOL
            k32.GetProcessTimes.argtypes = (wintypes.HANDLE,) + (ctypes.POINTER(ctypes.c_ulonglong),) * 4
            k32.CloseHandle.restype = wintypes.BOOL
            k32.CloseHandle.argtypes = (wintypes.HANDLE,)
            k32.TerminateProcess.restype = wintypes.BOOL
            k32.TerminateProcess.argtypes = (wintypes.HANDLE, wintypes.UINT)
            ntdll.NtQueryInformationProcess.restype = ctypes.c_ulong
            ntdll.NtQueryInformationProcess.argtypes = (wintypes.HANDLE, ctypes.c_int, ctypes.c_void_p,
                                                        ctypes.c_ulong, ctypes.POINTER(ctypes.c_ulong))
            _api = (k32, ntdll)
        return _api

    def _image_path(k32, handle):
        size = wintypes.DWORD(32768)
        buf = ctypes.create_unicode_buffer(size.value)
        return buf.value if k32.QueryFullProcessImageNameW(handle, 0, buf, ctypes.byref(size)) else ""

    def _command_line(ntdll, handle):
        need = ctypes.c_ulong(0)
        size = 4096
        for _ in range(3):
            buf = ctypes.create_string_buffer(size)
            status = ntdll.NtQueryInformationProcess(handle, PROCESS_COMMAND_LINE_INFORMATION, buf, size,
                                                     ctypes.byref(need))
            if status == STATUS_INFO_LENGTH_MISMATCH and need.value > size:
                size = need.value
                continue
            if status != 0:
                return None
            text = _UnicodeString.from_buffer(buf)
            return ctypes.wstring_at(text.Buffer, text.Length // 2) if text.Buffer else ""
        return None


def list_processes(command_lines=False):
    """[[pid, name, path], ...] (pid as text, path "" when unreadable), with the command line as a fourth item
    when asked (None when unreadable); None when the list cannot be read this way. `command_lines` may be a set of
    program names (letter case and .exe ignored): then only those programs' command lines are read, which is much
    quicker than reading every one."""
    wanted = ({str(n).casefold().removesuffix(".exe") for n in command_lines}
              if command_lines and not isinstance(command_lines, bool) else None)
    if os.name != "nt":
        return None
    try:
        k32, ntdll = _load()
        snap = k32.CreateToolhelp32Snapshot(TH32CS_SNAPPROCESS, 0)
        if not snap or snap == INVALID_HANDLE_VALUE:
            return None
        found = []
        try:
            entry = _ProcessEntry()
            entry.dwSize = ctypes.sizeof(_ProcessEntry)
            more = k32.Process32FirstW(snap, ctypes.byref(entry))
            while more:
                pid = entry.th32ProcessID
                path, cmd = "", None
                handle = k32.OpenProcess(PROCESS_QUERY_LIMITED_INFORMATION, False, pid) if pid else None
                if handle:
                    try:
                        path = _image_path(k32, handle)
                        if command_lines and (wanted is None
                                              or entry.szExeFile.casefold().removesuffix(".exe") in wanted):
                            cmd = _command_line(ntdll, handle)
                    finally:
                        k32.CloseHandle(handle)
                row = [str(pid), entry.szExeFile, path]
                if command_lines:
                    row.append(cmd)
                found.append(row)
                more = k32.Process32NextW(snap, ctypes.byref(entry))
        finally:
            k32.CloseHandle(snap)
        return found
    except (OSError, AttributeError, ValueError):
        return None


def cpu_seconds(pids):
    """{pid text: CPU seconds used so far} for the processes that can be read; None off Windows."""
    if os.name != "nt":
        return None
    try:
        k32, _ = _load()
    except (OSError, AttributeError):
        return None
    found = {}
    for pid in pids:
        handle = k32.OpenProcess(PROCESS_QUERY_LIMITED_INFORMATION, False, int(pid))
        if not handle:
            continue
        try:
            times = [ctypes.c_ulonglong() for _ in range(4)]
            if k32.GetProcessTimes(handle, *(ctypes.byref(t) for t in times)):
                found[str(int(pid))] = (times[2].value + times[3].value) / 1e7     # kernel + user, 100 ns units
        finally:
            k32.CloseHandle(handle)
    return found


GIB = 1024 ** 3


def free_ram_gib():
    """RAM free for new programs right now, in GiB (Windows' available physical memory; Linux MemAvailable), or
    None when it cannot be read."""
    if os.name == "nt":
        from ctypes import wintypes

        class _MemoryStatus(ctypes.Structure):
            _fields_ = [("dwLength", wintypes.DWORD), ("dwMemoryLoad", wintypes.DWORD),
                        ("ullTotalPhys", ctypes.c_ulonglong), ("ullAvailPhys", ctypes.c_ulonglong),
                        ("ullTotalPageFile", ctypes.c_ulonglong), ("ullAvailPageFile", ctypes.c_ulonglong),
                        ("ullTotalVirtual", ctypes.c_ulonglong), ("ullAvailVirtual", ctypes.c_ulonglong),
                        ("ullAvailExtendedVirtual", ctypes.c_ulonglong)]
        try:
            status = _MemoryStatus()
            status.dwLength = ctypes.sizeof(_MemoryStatus)
            if ctypes.WinDLL("kernel32").GlobalMemoryStatusEx(ctypes.byref(status)):
                return status.ullAvailPhys / GIB
        except (OSError, AttributeError):
            return None
        return None
    try:
        with open("/proc/meminfo", encoding="ascii") as f:
            for line in f:
                if line.startswith("MemAvailable:"):
                    return int(line.split()[1]) * 1024 / GIB
    except (OSError, ValueError):
        pass
    return None


def free_vram_gib(timeout=10):
    """Free memory of the graphics card with the least free memory, in GiB, from nvidia-smi; None when there is no
    NVIDIA card or the tool cannot be run."""
    import shutil
    import subprocess
    exe = shutil.which("nvidia-smi")
    if not exe:
        return None
    try:
        out = subprocess.run([exe, "--query-gpu=memory.free", "--format=csv,noheader,nounits"], capture_output=True,
                             text=True, timeout=timeout, creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0)).stdout
        values = [float(v) for v in out.split() if v.strip()]
    except (OSError, ValueError, subprocess.SubprocessError):
        return None
    return min(values) / 1024 if values else None          # nvidia-smi reports MiB


def _created(k32, handle):
    """A process's creation time (FILETIME, 100 ns units) through an open handle, or None."""
    times = [ctypes.c_ulonglong() for _ in range(4)]
    return times[0].value if k32.GetProcessTimes(handle, *(ctypes.byref(t) for t in times)) else None


def snapshot():
    """{pid: (parent pid, creation time or None, name)} for every running process; None when it cannot be read.
    The parent pid is only what Windows recorded at start: that process may have ended long ago, and its number may
    since belong to another process. A creation time tells them apart: a child is never older than its parent."""
    if os.name != "nt":
        return None
    try:
        k32, _ntdll = _load()
        snap = k32.CreateToolhelp32Snapshot(TH32CS_SNAPPROCESS, 0)
        if not snap or snap == INVALID_HANDLE_VALUE:
            return None
        found = {}
        try:
            entry = _ProcessEntry()
            entry.dwSize = ctypes.sizeof(_ProcessEntry)
            more = k32.Process32FirstW(snap, ctypes.byref(entry))
            while more:
                pid, created = entry.th32ProcessID, None
                handle = k32.OpenProcess(PROCESS_QUERY_LIMITED_INFORMATION, False, pid) if pid else None
                if handle:
                    try:
                        created = _created(k32, handle)
                    finally:
                        k32.CloseHandle(handle)
                found[pid] = (entry.th32ParentProcessID, created, entry.szExeFile)
                more = k32.Process32NextW(snap, ctypes.byref(entry))
        finally:
            k32.CloseHandle(snap)
        return found
    except (OSError, AttributeError, ValueError):
        return None


def family(processes, root):
    """(members, strangers) of root's process tree in a snapshot: members are root and, level by level, the
    processes that name a member as parent AND started after it; strangers name a member as parent but are older
    than it, so their real parent ended and the number was given out again. `taskkill /T` takes those too: it once
    closed the owner's browser, whose long-gone parent had the number a job's process had later. Members come parent
    first; a process with no readable creation time is never a member below the root."""
    if root not in processes:
        return [], []
    members, strangers, level = [root], [], [root]
    while level:
        nxt = []
        for parent in level:
            born = processes[parent][1]
            for pid, (ppid, created, _name) in processes.items():
                if ppid != parent or pid == parent or pid in members:
                    continue
                if born is not None and created is not None and created >= born:
                    members.append(pid)
                    nxt.append(pid)
                elif pid not in strangers:
                    strangers.append(pid)
        level = nxt
    return members, strangers


def end_family(root, root_created=None):
    """End root and the processes proven to be its own (see family), each through a handle that is first checked
    to be the very process the snapshot saw (same creation time), so a number given out again is never ended.
    root_created (FILETIME) is the creation time the caller knows root by; when it differs, nothing is ended.
    Returns dict(ended=[(pid, name)], spared=[(pid, name)], failed=[(pid, name)]), or None when Windows cannot
    be asked (the caller falls back to its old way)."""
    processes = snapshot()
    if processes is None:
        return None
    result = dict(ended=[], spared=[], failed=[])
    if root not in processes:
        return result
    if root_created is not None and processes[root][1] != root_created:
        result["spared"].append((root, processes[root][2]))
        return result
    members, strangers = family(processes, root)
    result["spared"] = [(pid, processes[pid][2]) for pid in strangers]
    k32, _ntdll = _load()
    for pid in members:             # parent first, so nothing new is started meanwhile
        _ppid, created, name = processes[pid]
        handle = k32.OpenProcess(PROCESS_TERMINATE | PROCESS_QUERY_LIMITED_INFORMATION, False, pid)
        if not handle:
            result["failed"].append((pid, name))
            continue
        try:
            if created is None or _created(k32, handle) != created:
                result["spared"].append((pid, name))        # gone, and its number given out again
            elif k32.TerminateProcess(handle, 1):
                result["ended"].append((pid, name))
            else:
                result["failed"].append((pid, name))
        finally:
            k32.CloseHandle(handle)
    return result
