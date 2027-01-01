"""Windows process-tree stop helper for paired.py, smoke.py and serverctl.py."""
import os
import signal
import subprocess
import time


def pid_alive(pid):
    """True when a process with this pid is still running."""
    if not isinstance(pid, int) or pid <= 0:
        return False
    try:
        import ctypes
        kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
        kernel32.OpenProcess.argtypes = [ctypes.c_ulong, ctypes.c_int, ctypes.c_ulong]
        kernel32.OpenProcess.restype = ctypes.c_void_p
        kernel32.WaitForSingleObject.argtypes = [ctypes.c_void_p, ctypes.c_ulong]
        kernel32.WaitForSingleObject.restype = ctypes.c_ulong
        kernel32.CloseHandle.argtypes = [ctypes.c_void_p]
        kernel32.CloseHandle.restype = ctypes.c_int
        handle = kernel32.OpenProcess(0x00100000 | 0x1000, 0, pid)
        if not handle:
            return False
        try:
            return kernel32.WaitForSingleObject(handle, 0) == 0x102
        finally:
            kernel32.CloseHandle(handle)
    except (OSError, AttributeError):
        return False


def process_start_stamp(pid):
    """A value that identifies one process start, so a reused pid is not mistaken for ours."""
    if not isinstance(pid, int) or pid <= 0:
        return None
    try:
        import ctypes
        kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
        kernel32.OpenProcess.argtypes = [ctypes.c_ulong, ctypes.c_int, ctypes.c_ulong]
        kernel32.OpenProcess.restype = ctypes.c_void_p
        kernel32.GetProcessTimes.argtypes = [ctypes.c_void_p, ctypes.c_void_p, ctypes.c_void_p,
                                             ctypes.c_void_p, ctypes.c_void_p]
        kernel32.GetProcessTimes.restype = ctypes.c_int
        kernel32.CloseHandle.argtypes = [ctypes.c_void_p]
        kernel32.CloseHandle.restype = ctypes.c_int
        handle = kernel32.OpenProcess(0x1000, 0, pid)  # PROCESS_QUERY_LIMITED_INFORMATION
        if not handle:
            return None
        try:
            created, exited, kernel, user = (ctypes.c_ulonglong() for _ in range(4))
            if not kernel32.GetProcessTimes(handle, ctypes.byref(created), ctypes.byref(exited),
                                            ctypes.byref(kernel), ctypes.byref(user)):
                return None
            return f"win:{created.value}"
        finally:
            kernel32.CloseHandle(handle)
    except (OSError, AttributeError):
        return None


def stop_pid(pid, timeout=8, send_signal=None):
    """Stop a whole process tree found by pid."""
    if not pid_alive(pid):
        return True
    return _windows_stop_tree(pid, timeout, send_signal)


def _windows_tree_pids(pid):
    """Return pid and every descendant pid from a Windows process snapshot."""
    import ctypes

    class PROCESSENTRY32W(ctypes.Structure):
        _fields_ = [
            ("dwSize", ctypes.c_ulong),
            ("cntUsage", ctypes.c_ulong),
            ("th32ProcessID", ctypes.c_ulong),
            ("th32DefaultHeapID", ctypes.c_size_t),
            ("th32ModuleID", ctypes.c_ulong),
            ("cntThreads", ctypes.c_ulong),
            ("th32ParentProcessID", ctypes.c_ulong),
            ("pcPriClassBase", ctypes.c_long),
            ("dwFlags", ctypes.c_ulong),
            ("szExeFile", ctypes.c_wchar * 260),
        ]

    kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
    kernel32.CreateToolhelp32Snapshot.argtypes = [ctypes.c_ulong, ctypes.c_ulong]
    kernel32.CreateToolhelp32Snapshot.restype = ctypes.c_void_p
    kernel32.Process32FirstW.argtypes = [ctypes.c_void_p, ctypes.POINTER(PROCESSENTRY32W)]
    kernel32.Process32FirstW.restype = ctypes.c_int
    kernel32.Process32NextW.argtypes = [ctypes.c_void_p, ctypes.POINTER(PROCESSENTRY32W)]
    kernel32.Process32NextW.restype = ctypes.c_int
    kernel32.CloseHandle.argtypes = [ctypes.c_void_p]
    kernel32.CloseHandle.restype = ctypes.c_int
    snap = kernel32.CreateToolhelp32Snapshot(0x00000002, 0)
    if not snap or snap == ctypes.c_void_p(-1).value:
        return [pid]
    children = {}
    try:
        entry = PROCESSENTRY32W()
        entry.dwSize = ctypes.sizeof(PROCESSENTRY32W)
        ok = kernel32.Process32FirstW(snap, ctypes.byref(entry))
        while ok:
            children.setdefault(entry.th32ParentProcessID, []).append(entry.th32ProcessID)
            ok = kernel32.Process32NextW(snap, ctypes.byref(entry))
    finally:
        kernel32.CloseHandle(snap)
    out = [pid]
    seen = {pid}
    stack = [pid]
    while stack:
        parent = stack.pop()
        for child in children.get(parent, []):
            if child not in seen:
                seen.add(child)
                out.append(child)
                stack.append(child)
    return out


def _windows_terminate_pids(pids):
    """Terminate each living pid directly, including MSYS children taskkill /T missed."""
    import ctypes
    kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
    kernel32.OpenProcess.argtypes = [ctypes.c_ulong, ctypes.c_int, ctypes.c_ulong]
    kernel32.OpenProcess.restype = ctypes.c_void_p
    kernel32.TerminateProcess.argtypes = [ctypes.c_void_p, ctypes.c_uint]
    kernel32.TerminateProcess.restype = ctypes.c_int
    kernel32.CloseHandle.argtypes = [ctypes.c_void_p]
    kernel32.CloseHandle.restype = ctypes.c_int
    me = os.getpid()
    for p in pids:
        if p <= 0 or p == me:
            continue
        handle = kernel32.OpenProcess(0x0001, 0, p)
        if not handle:
            continue
        try:
            kernel32.TerminateProcess(handle, 1)
        finally:
            kernel32.CloseHandle(handle)


def _windows_stop_tree(pid, timeout, send_signal=None):
    pids = _windows_tree_pids(pid)
    if send_signal is not None:
        sent = False
        try:
            send_signal()
            sent = True
        except (OSError, ValueError, SystemError):
            pass
        if sent:
            deadline = time.monotonic() + min(float(timeout), 1.0)
            while time.monotonic() < deadline:
                if not any(pid_alive(p) for p in pids):
                    return True
                time.sleep(0.05)
    try:
        subprocess.run(["taskkill", "/PID", str(pid), "/T", "/F"],
                       capture_output=True, timeout=30)
    except (OSError, subprocess.SubprocessError):
        pass
    remaining = [p for p in pids if pid_alive(p)]
    if remaining:
        _windows_terminate_pids(remaining)
    deadline = time.monotonic() + max(float(timeout), 5.0)
    while time.monotonic() < deadline:
        if not any(pid_alive(p) for p in pids):
            time.sleep(0.15)  # let Windows release the killed tree's inherited file handles
            return True
        time.sleep(0.05)
    return False


def _windows_create_job():
    """Create an unassigned job object that kills its processes when closed."""
    try:
        import ctypes

        class JOBOBJECT_BASIC_LIMIT_INFORMATION(ctypes.Structure):
            _fields_ = [
                ("PerProcessUserTimeLimit", ctypes.c_longlong),
                ("PerJobUserTimeLimit", ctypes.c_longlong),
                ("LimitFlags", ctypes.c_ulong),
                ("MinimumWorkingSetSize", ctypes.c_size_t),
                ("MaximumWorkingSetSize", ctypes.c_size_t),
                ("ActiveProcessLimit", ctypes.c_ulong),
                ("Affinity", ctypes.c_size_t),
                ("PriorityClass", ctypes.c_ulong),
                ("SchedulingClass", ctypes.c_ulong),
            ]

        class IO_COUNTERS(ctypes.Structure):
            _fields_ = [
                ("ReadOperationCount", ctypes.c_ulonglong),
                ("WriteOperationCount", ctypes.c_ulonglong),
                ("OtherOperationCount", ctypes.c_ulonglong),
                ("ReadTransferCount", ctypes.c_ulonglong),
                ("WriteTransferCount", ctypes.c_ulonglong),
                ("OtherTransferCount", ctypes.c_ulonglong),
            ]

        class JOBOBJECT_EXTENDED_LIMIT_INFORMATION(ctypes.Structure):
            _fields_ = [
                ("BasicLimitInformation", JOBOBJECT_BASIC_LIMIT_INFORMATION),
                ("IoInfo", IO_COUNTERS),
                ("ProcessMemoryLimit", ctypes.c_size_t),
                ("JobMemoryLimit", ctypes.c_size_t),
                ("PeakProcessMemoryUsed", ctypes.c_size_t),
                ("PeakJobMemoryUsed", ctypes.c_size_t),
            ]

        kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
        kernel32.CreateJobObjectW.argtypes = [ctypes.c_void_p, ctypes.c_wchar_p]
        kernel32.CreateJobObjectW.restype = ctypes.c_void_p
        kernel32.SetInformationJobObject.argtypes = [ctypes.c_void_p, ctypes.c_int,
                                                     ctypes.c_void_p, ctypes.c_ulong]
        kernel32.SetInformationJobObject.restype = ctypes.c_int
        kernel32.CloseHandle.argtypes = [ctypes.c_void_p]
        kernel32.CloseHandle.restype = ctypes.c_int
        job = kernel32.CreateJobObjectW(None, None)
        if not job:
            return None
        info = JOBOBJECT_EXTENDED_LIMIT_INFORMATION()
        info.BasicLimitInformation.LimitFlags = 0x00002000  # KILL_ON_JOB_CLOSE
        if not kernel32.SetInformationJobObject(job, 9, ctypes.byref(info), ctypes.sizeof(info)):
            kernel32.CloseHandle(job)
            return None
        return job
    except (OSError, AttributeError):
        return None


def _windows_assign_job(job, pid):
    if not job:
        return False
    try:
        import ctypes
        kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
        kernel32.OpenProcess.argtypes = [ctypes.c_ulong, ctypes.c_int, ctypes.c_ulong]
        kernel32.OpenProcess.restype = ctypes.c_void_p
        kernel32.AssignProcessToJobObject.argtypes = [ctypes.c_void_p, ctypes.c_void_p]
        kernel32.AssignProcessToJobObject.restype = ctypes.c_int
        kernel32.CloseHandle.argtypes = [ctypes.c_void_p]
        kernel32.CloseHandle.restype = ctypes.c_int
        handle = kernel32.OpenProcess(0x0100 | 0x0001, 0, int(pid))
        if not handle:
            return False
        try:
            return bool(kernel32.AssignProcessToJobObject(job, handle))
        finally:
            kernel32.CloseHandle(handle)
    except (OSError, AttributeError, ValueError, TypeError):
        return False


def close_kill_job(handle):
    """Close a Windows job handle; a no-op for None."""
    if not handle:
        return
    try:
        import ctypes
        kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
        kernel32.CloseHandle.argtypes = [ctypes.c_void_p]
        kernel32.CloseHandle.restype = ctypes.c_int
        kernel32.CloseHandle(handle)
    except (OSError, AttributeError, TypeError, ValueError):
        pass


def _windows_terminate_job(handle):
    if not handle:
        return
    try:
        import ctypes
        kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
        kernel32.TerminateJobObject.argtypes = [ctypes.c_void_p, ctypes.c_uint]
        kernel32.TerminateJobObject.restype = ctypes.c_int
        kernel32.TerminateJobObject(handle, 1)
    except (OSError, AttributeError, TypeError, ValueError):
        pass


def start_popen(cmd, **kwargs):
    """Start a process in a Windows kill-on-close job."""
    flags = kwargs.pop("creationflags", 0)
    flags |= getattr(subprocess, "CREATE_NEW_PROCESS_GROUP", 0)
    flags |= getattr(subprocess, "CREATE_NO_WINDOW", 0)
    job = _windows_create_job()
    try:
        proc = subprocess.Popen(cmd, creationflags=flags, **kwargs)
    except BaseException:
        close_kill_job(job)
        raise
    if job is not None and not _windows_assign_job(job, proc.pid):
        close_kill_job(job)
        job = None
    proc._proctree_job = job
    return proc


def snapshot_descendants(pid):
    """Return the pids in a process tree captured right after spawn."""
    if not isinstance(pid, int) or pid <= 0:
        return set()
    try:
        return set(_windows_tree_pids(pid))
    except (OSError, AttributeError, ValueError):
        return {pid}


def _windows_stop_popen(proc, timeout, known):
    pids = set(known)
    pids.add(proc.pid)
    try:
        pids.update(_windows_tree_pids(proc.pid))
    except (OSError, AttributeError, ValueError):
        pass
    job = getattr(proc, "_proctree_job", None)
    if not isinstance(job, int):
        job = None
    try:
        try:
            if proc.poll() is None:
                proc.send_signal(getattr(signal, "CTRL_BREAK_EVENT", signal.SIGTERM))
                deadline = time.monotonic() + min(float(timeout), 1.0)
                while time.monotonic() < deadline:
                    if not any(pid_alive(p) for p in pids if p != os.getpid()):
                        time.sleep(0.15)
                        return True
                    time.sleep(0.05)
        except (OSError, ValueError, SystemError):
            pass
        if job is not None:
            _windows_terminate_job(job)
        else:
            try:
                subprocess.run(["taskkill", "/PID", str(proc.pid), "/T", "/F"],
                               capture_output=True, timeout=30)
            except (OSError, subprocess.SubprocessError):
                pass
        remaining = [p for p in pids if p != os.getpid() and pid_alive(p)]
        if remaining:
            _windows_terminate_pids(remaining)
        try:
            proc.wait(timeout=5)
        except subprocess.TimeoutExpired:
            try:
                proc.kill()
            except OSError:
                pass
            try:
                proc.wait(timeout=5)
            except subprocess.TimeoutExpired:
                pass
        deadline = time.monotonic() + max(float(timeout), 5.0)
        while time.monotonic() < deadline:
            if not any(pid_alive(p) for p in pids if p != os.getpid()):
                time.sleep(0.15)  # let Windows release the killed tree's inherited file handles
                return True
            time.sleep(0.05)
        return not any(pid_alive(p) for p in pids if p != os.getpid())
    finally:
        if job is not None:
            close_kill_job(job)
        try:
            proc._proctree_job = None
        except (AttributeError, TypeError):
            pass


def stop_popen(proc, timeout=8, known_pids=()):
    """Stop a Popen process tree and wait until its pids are gone."""
    known = set()
    for p in known_pids or ():
        try:
            p = int(p)
        except (TypeError, ValueError):
            continue
        if p > 0 and p != os.getpid():
            known.add(p)
    return _windows_stop_popen(proc, timeout, known)
