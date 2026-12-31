#!/usr/bin/env python3
"""Background control for ./rtx-3060/serve.sh.

Start serve.sh detached, check its health, inspect its state or log, and stop the
whole process tree later.

Usage:
    python3 serverctl.py start [--wait-timeout SECS] [serve.sh args...]
    python3 serverctl.py status
    python3 serverctl.py stop [--timeout SECS]
    python3 serverctl.py logs [--lines N]

Commands:
    start     start serve.sh in the background, wait for the serving line and a
              healthy /health response, then print its pid, URL and log path
    status    check the saved pid and /health; exit 0 only when healthy
    stop      stop the whole process tree and remove the state file (idempotent)
    logs      print the log path and the last N lines (default 40)

Options:
    --wait-timeout SECS  seconds start waits for serve.sh to become ready (default 1800)
    --timeout SECS       seconds stop waits before force killing (default 8)
    --lines N            number of log lines logs prints (default 40, 0 prints only the path)
    -h, --help           show this help

Environment:
    QWEN4_SERVERCTL_DIR  state and log folder (default ~/.cache/qwen4-35b-mtp/serverctl)
"""
import json
import os
import re
import shutil
import signal
import subprocess
import sys
import time
import urllib.error
import urllib.parse
import urllib.request
from datetime import datetime, timezone
from pathlib import Path

import proctree

ROOT = Path(__file__).resolve().parent
SERVE = ROOT / "rtx-3060" / "serve.sh"
BASH = shutil.which("bash") or "bash"
DEFAULT_WAIT_TIMEOUT = 1800
DEFAULT_STOP_TIMEOUT = 8
DEFAULT_LOG_LINES = 40


class CtlError(RuntimeError):
    """A clear runtime failure while starting or checking the server."""


def usage_error(message):
    print(f"serverctl.py: {message} (see --help)", file=sys.stderr)
    raise SystemExit(2)


def die(message):
    print(f"serverctl.py: {message}", file=sys.stderr)
    raise SystemExit(1)


def state_dir():
    raw = os.environ.get("QWEN4_SERVERCTL_DIR")
    base = Path(raw).expanduser() if raw else Path.home() / ".cache" / "qwen4-35b-mtp" / "serverctl"
    return base


def state_file():
    return state_dir() / "server.json"


def default_log_file():
    return state_dir() / "server.log"


def number_arg(flag, value, minimum, maximum=None):
    try:
        number = int(value)
    except (TypeError, ValueError):
        usage_error(f"{flag} takes a whole number, not {value!r}")
    if number < minimum or (maximum is not None and number > maximum):
        if maximum is None:
            usage_error(f"{flag} must be at least {minimum}, not {number}")
        usage_error(f"{flag} must be {minimum} to {maximum}, not {number}")
    return number


def parse_start(args):
    wait_timeout = DEFAULT_WAIT_TIMEOUT
    i = 0
    while i < len(args):
        a = args[i]
        if a == "--":
            i += 1
            break
        if a in ("-h", "--help"):
            print(__doc__.strip())
            raise SystemExit(0)
        if a == "--wait-timeout":
            if i + 1 >= len(args):
                usage_error("--wait-timeout needs SECS")
            wait_timeout = number_arg(a, args[i + 1], 1)
            i += 2
            continue
        break
    return wait_timeout, list(args[i:])


def parse_stop(args):
    timeout = DEFAULT_STOP_TIMEOUT
    i = 0
    while i < len(args):
        a = args[i]
        if a in ("-h", "--help"):
            print(__doc__.strip())
            raise SystemExit(0)
        if a == "--timeout":
            if i + 1 >= len(args):
                usage_error("--timeout needs SECS")
            timeout = number_arg(a, args[i + 1], 1)
            i += 2
            continue
        usage_error(f"unexpected argument {a}")
    return timeout


def parse_logs(args):
    lines = DEFAULT_LOG_LINES
    i = 0
    while i < len(args):
        a = args[i]
        if a in ("-h", "--help"):
            print(__doc__.strip())
            raise SystemExit(0)
        if a == "--lines":
            if i + 1 >= len(args):
                usage_error("--lines needs a number")
            lines = number_arg(a, args[i + 1], 0, 1000000)
            i += 2
            continue
        usage_error(f"unexpected argument {a}")
    return lines


def read_log(path):
    try:
        return Path(path).read_text(encoding="utf-8", errors="replace")
    except OSError:
        return ""


def tail(text, lines):
    if lines <= 0:
        return ""
    kept = text.splitlines()[-lines:]
    return "\n".join(kept)


def load_state():
    path = state_file()
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None
    if not isinstance(data, dict) or not isinstance(data.get("pid"), int) or data["pid"] <= 0:
        return None
    return data


def discard_state():
    try:
        state_file().unlink()
    except OSError:
        pass


def write_state(state):
    sdir = state_dir()
    sdir.mkdir(parents=True, exist_ok=True)
    tmp = sdir / f".server.json.{os.getpid()}.tmp"
    try:
        tmp.write_text(json.dumps(state, indent=2) + "\n", encoding="utf-8")
        os.replace(tmp, state_file())
    finally:
        try:
            if tmp.exists():
                tmp.unlink()
        except OSError:
            pass


def pid_alive(pid):
    """True when a process with this pid is still running."""
    return proctree.pid_alive(pid)


def state_alive(state):
    """True when the saved pid is alive and is the same process start we saved."""
    if not state or not pid_alive(state.get("pid")):
        return False
    saved = state.get("identity")
    if saved:
        current = proctree.process_start_stamp(state["pid"])
        if current is not None and current != saved:
            return False
    return True


def http_ok(url, timeout=2):
    try:
        with urllib.request.urlopen(url, timeout=timeout) as response:
            return getattr(response, "status", None) == 200
    except (urllib.error.URLError, OSError, ValueError):
        return False


def parse_serving_url(text):
    """Return (server_url, base_url, health_url) from serve.sh's serving line."""
    for line in text.splitlines():
        if not line.startswith("serving "):
            continue
        for token in line.split():
            if token.startswith(("http://", "https://")):
                server_url = token.rstrip(",;")
                base_url = re.sub(r"/v1/?$", "", server_url).rstrip("/")
                return server_url, base_url, base_url + "/health"
    return None


def wait_ready(log_path, proc, timeout):
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        rc = proc.poll()
        if rc is not None:
            raise CtlError(f"serve.sh exited with code {rc} before it was ready")
        found = parse_serving_url(read_log(log_path))
        if found and http_ok(found[2]):
            return found
        time.sleep(0.1)
    raise CtlError(f"serve.sh wasn't ready after {timeout:g} seconds")


def _windows_flags():
    return getattr(subprocess, "CREATE_NEW_PROCESS_GROUP", 0) | getattr(subprocess, "CREATE_NO_WINDOW", 0)


def _windows_make_kill_job():
    """Create a job object that kills its processes when its last handle closes."""
    if os.name != "nt":
        return None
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
    kernel32.SetInformationJobObject.argtypes = [ctypes.c_void_p, ctypes.c_int, ctypes.c_void_p, ctypes.c_ulong]
    kernel32.SetInformationJobObject.restype = ctypes.c_int
    kernel32.AssignProcessToJobObject.argtypes = [ctypes.c_void_p, ctypes.c_void_p]
    kernel32.AssignProcessToJobObject.restype = ctypes.c_int
    kernel32.GetCurrentProcess.restype = ctypes.c_void_p
    kernel32.CloseHandle.argtypes = [ctypes.c_void_p]
    kernel32.CloseHandle.restype = ctypes.c_int
    job = kernel32.CreateJobObjectW(None, None)
    if not job:
        return None
    info = JOBOBJECT_EXTENDED_LIMIT_INFORMATION()
    info.BasicLimitInformation.LimitFlags = 0x00002000  # JOB_OBJECT_LIMIT_KILL_ON_JOB_CLOSE
    ok = kernel32.SetInformationJobObject(job, 9, ctypes.byref(info), ctypes.sizeof(info))
    assign = kernel32.AssignProcessToJobObject(job, kernel32.GetCurrentProcess()) if ok else 0
    if not ok or not assign:
        kernel32.CloseHandle(job)
        return None
    return job


def cmd_keep(args):
    """Internal detached keeper: hold a Windows job and run the server command."""
    if "--" not in args:
        return 2
    cmd = args[args.index("--") + 1:]
    if not cmd:
        return 2
    job = _windows_make_kill_job() if os.name == "nt" else None
    try:
        proc = subprocess.Popen(cmd, cwd=str(ROOT), stdin=subprocess.DEVNULL)
    except OSError as e:
        print(f"serverctl.py: can't start serve.sh: {e}", file=sys.stderr)
        return 1
    try:
        return proc.wait()
    except KeyboardInterrupt:
        stop_proc(proc, 5)
        return 130


def stop_proc(proc, timeout):
    """Stop a Popen child tree and wait for it to exit."""
    return proctree.stop_popen(proc, timeout)


def stop_pid(pid, timeout):
    """Stop a detached process tree found by pid."""
    return proctree.stop_pid(
        pid, timeout,
        (lambda: os.kill(pid, signal.CTRL_BREAK_EVENT)) if os.name == "nt" else None)


def cmd_start(args):
    wait_timeout, serve_args = parse_start(args)
    if not SERVE.is_file():
        die(f"serve.sh not found: {SERVE}")
    old = load_state()
    if old is not None and state_alive(old):
        sys.exit(f"serverctl.py: already running (pid {old['pid']}); run stop first")
    if state_file().exists():
        discard_state()
    sdir = state_dir()
    try:
        sdir.mkdir(parents=True, exist_ok=True)
    except OSError as e:
        die(f"can't create state folder {sdir}: {e}")
    log_path = default_log_file()
    cmd = [BASH, str(SERVE), *serve_args]
    kwargs = {"cwd": str(ROOT), "stdin": subprocess.DEVNULL}
    launch = cmd
    if os.name == "nt":
        kwargs["creationflags"] = _windows_flags()
        launch = [sys.executable, str(Path(__file__).resolve()), "__keep", "--", *cmd]
    else:
        kwargs["start_new_session"] = True
    try:
        with open(log_path, "wb") as fh:
            proc = subprocess.Popen(launch, stdout=fh, stderr=subprocess.STDOUT, **kwargs)
    except OSError as e:
        die(f"can't start serve.sh: {e}")
    state = {
        "pid": proc.pid,
        "identity": proctree.process_start_stamp(proc.pid),
        "command": cmd,
        "log": str(log_path),
        "started": datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
        "url": None,
        "port": None,
        "health_url": None,
    }
    try:
        write_state(state)
    except OSError as e:
        stop_proc(proc, 8)
        die(f"can't write state file: {e}")
    try:
        server_url, base_url, health_url = wait_ready(log_path, proc, wait_timeout)
    except CtlError as e:
        stop_proc(proc, 8)
        discard_state()
        text = read_log(log_path)
        msg = str(e)
        if text.strip():
            msg += f"\n--- serve.sh output ---\n{tail(text, 30)}"
        die(msg)
    except KeyboardInterrupt:
        stop_proc(proc, 8)
        discard_state()
        die("interrupted")
    try:
        port = urllib.parse.urlparse(base_url).port
    except ValueError:
        port = None
    state.update({"url": server_url, "port": port, "health_url": health_url})
    try:
        write_state(state)
    except OSError as e:
        stop_proc(proc, 8)
        discard_state()
        die(f"can't write state file: {e}")
    print(f"running pid {proc.pid}")
    print(f"url     {server_url}")
    print(f"log     {log_path}")
    return 0


def cmd_status(args):
    if args:
        if args[0] in ("-h", "--help"):
            print(__doc__.strip())
            return 0
        usage_error(f"status takes no arguments, got {args[0]}")
    state = load_state()
    if state is None:
        if state_file().exists():
            discard_state()
        print("stopped")
        return 1
    pid = state["pid"]
    if not state_alive(state):
        discard_state()
        print("stopped")
        return 1
    url = state.get("url") or ""
    health_url = state.get("health_url")
    if not health_url and url:
        base = re.sub(r"/v1/?$", "", url).rstrip("/")
        health_url = base + "/health"
    healthy = bool(health_url) and http_ok(health_url, timeout=2)
    log_path = state.get("log") or str(default_log_file())
    if healthy:
        print(f"running pid {pid}")
        if url:
            print(f"url     {url}")
        print(f"log     {log_path}")
        return 0
    print(f"unhealthy pid {pid}")
    if url:
        print(f"url     {url}")
    print(f"log     {log_path}")
    return 1


def cmd_stop(args):
    timeout = parse_stop(args)
    state = load_state()
    if state is None:
        if state_file().exists():
            discard_state()
        print("not running")
        return 0
    pid = state["pid"]
    if not state_alive(state):
        discard_state()
        print("not running")
        return 0
    if not stop_pid(pid, timeout):
        die(f"process {pid} did not stop after {timeout} seconds")
    discard_state()
    print(f"stopped pid {pid}")
    return 0


def cmd_logs(args):
    lines = parse_logs(args)
    state = load_state()
    if state is not None and state.get("log"):
        log_path = Path(str(state["log"]))
    else:
        log_path = default_log_file()
    try:
        text = log_path.read_text(encoding="utf-8", errors="replace")
    except OSError as e:
        die(f"can't read log {log_path}: {e}")
    print(f"log     {log_path}")
    if lines:
        kept = tail(text, lines)
        if kept:
            print(kept)
    return 0


def main(argv=None):
    argv = sys.argv[1:] if argv is None else list(argv)
    if not argv:
        usage_error("missing command (start, status, stop or logs)")
    if argv[0] in ("-h", "--help"):
        print(__doc__.strip())
        return 0
    command, rest = argv[0], argv[1:]
    if command == "start":
        return cmd_start(rest)
    if command == "status":
        return cmd_status(rest)
    if command == "stop":
        return cmd_stop(rest)
    if command == "logs":
        return cmd_logs(rest)
    if command == "__keep":
        return cmd_keep(rest)
    usage_error(f"unknown command {command}")


if __name__ == "__main__":
    sys.exit(main())
