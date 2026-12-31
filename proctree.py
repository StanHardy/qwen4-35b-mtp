"""Small cross-platform process-tree stop helper for paired.py and smoke.py."""
import os
import signal
import subprocess
import time


def pid_alive(pid):
    """True when a process with this pid is still running."""
    if not isinstance(pid, int) or pid <= 0:
        return False
    if os.name == "nt":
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
    try:
        os.kill(pid, 0)
    except ProcessLookupError:
        return False
    except PermissionError:
        return True
    except OSError:
        return False
    return True


def process_start_stamp(pid):
    """A value that identifies one process start, so a reused pid is not mistaken for ours."""
    if not isinstance(pid, int) or pid <= 0:
        return None
    if os.name == "nt":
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
    try:
        stat = open(f"/proc/{pid}/stat", encoding="ascii", errors="replace").read()
        rest = stat.rsplit(")", 1)[1].split()
        return f"proc:{rest[19]}"  # field 22: starttime in clock ticks
    except (OSError, IndexError):
        pass
    try:
        out = subprocess.run(["ps", "-o", "lstart=", "-p", str(pid)],
                             capture_output=True, text=True, timeout=5)
        value = out.stdout.strip()
        return f"ps:{value}" if out.returncode == 0 and value else None
    except (OSError, subprocess.SubprocessError):
        return None


def stop_pid(pid, timeout=8, send_signal=None):
    """Stop a whole process tree found by pid."""
    if not pid_alive(pid):
        return True
    if os.name == "nt":
        return _windows_stop_tree(pid, timeout, send_signal)
    pgid = None
    try:
        pgid = os.getpgid(pid)
    except OSError:
        pass
    if pgid == pid:
        try:
            os.killpg(pgid, signal.SIGTERM)
        except OSError:
            pass
    else:
        try:
            os.kill(pid, signal.SIGTERM)
        except OSError:
            pass
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        if not pid_alive(pid):
            return True
        time.sleep(0.05)
    if pgid == pid:
        try:
            os.killpg(pgid, signal.SIGKILL)
        except OSError:
            pass
    try:
        os.kill(pid, signal.SIGKILL)
    except OSError:
        pass
    deadline = time.monotonic() + max(float(timeout), 5.0)
    while time.monotonic() < deadline:
        if not pid_alive(pid):
            return True
        time.sleep(0.05)
    return not pid_alive(pid)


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


def stop_popen(proc, timeout=8):
    """Stop a Popen child tree and return True once the process has exited."""
    if proc.poll() is not None:
        if os.name != "nt":
            # The parent may have exited first; its process group can still hold children.
            try:
                os.killpg(proc.pid, 0)
            except OSError:
                return True
            try:
                os.killpg(proc.pid, signal.SIGTERM)
            except OSError:
                return True
            deadline = time.monotonic() + timeout
            while time.monotonic() < deadline:
                try:
                    os.killpg(proc.pid, 0)
                except OSError:
                    return True
                time.sleep(0.05)
            try:
                os.killpg(proc.pid, signal.SIGKILL)
            except OSError:
                pass
        return True
    if os.name == "nt":
        ok = _windows_stop_tree(
            proc.pid, timeout,
            lambda: proc.send_signal(getattr(signal, "CTRL_BREAK_EVENT", signal.SIGTERM)))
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
        return ok and proc.poll() is not None
    pgid = None
    try:
        pgid = os.getpgid(proc.pid)
    except OSError:
        pass
    if pgid == proc.pid:
        try:
            os.killpg(pgid, signal.SIGTERM)
        except OSError:
            pass
    else:
        try:
            proc.terminate()
        except OSError:
            pass
    try:
        proc.wait(timeout=timeout)
        return True
    except subprocess.TimeoutExpired:
        pass
    if pgid == proc.pid:
        try:
            os.killpg(pgid, signal.SIGKILL)
        except OSError:
            pass
    try:
        proc.kill()
    except OSError:
        pass
    try:
        proc.wait(timeout=5)
        return True
    except subprocess.TimeoutExpired:
        return proc.poll() is not None
