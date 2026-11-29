"""Private launcher worker. The Qt process stays responsive during setup."""
import json
import os
from pathlib import Path
import signal
import subprocess
import sys
import threading

from nfshp2 import Installation, QUICK_BUILD, SetupError, load_script, read_settings, validate_runner_args


def status(phase, **details):
    print("@nfshp2 " + json.dumps({"phase": phase, **details}), flush=True)


def clean_environment():
    env = os.environ.copy()
    if getattr(sys, "frozen", False) and os.name != "nt":
        original = env.pop("LD_LIBRARY_PATH_ORIG", None)
        if original is None:
            env.pop("LD_LIBRARY_PATH", None)
        else:
            env["LD_LIBRARY_PATH"] = original
    return env


def windows_process_tree():
    """Own all descendants so closing the worker also cancels Bash and Ninja."""
    import ctypes
    from ctypes import wintypes

    kernel = ctypes.WinDLL("kernel32", use_last_error=True)
    if getattr(sys, "frozen", False):
        # PyInstaller changes DLL search for its own process and children.
        kernel.SetDllDirectoryW(None)
    kernel.CreateJobObjectW.argtypes = (ctypes.c_void_p, wintypes.LPCWSTR)
    kernel.CreateJobObjectW.restype = wintypes.HANDLE
    kernel.GetCurrentProcess.restype = wintypes.HANDLE
    kernel.SetInformationJobObject.argtypes = (wintypes.HANDLE, ctypes.c_int, ctypes.c_void_p, wintypes.DWORD)
    kernel.AssignProcessToJobObject.argtypes = (wintypes.HANDLE, wintypes.HANDLE)
    kernel.CloseHandle.argtypes = (wintypes.HANDLE,)

    class BasicLimits(ctypes.Structure):
        _fields_ = [
            ("per_process_time", ctypes.c_int64), ("per_job_time", ctypes.c_int64),
            ("flags", wintypes.DWORD), ("min_working_set", ctypes.c_size_t),
            ("max_working_set", ctypes.c_size_t), ("active_process_limit", wintypes.DWORD),
            ("affinity", ctypes.c_size_t), ("priority", wintypes.DWORD), ("scheduling", wintypes.DWORD),
        ]

    class ExtendedLimits(ctypes.Structure):
        _fields_ = [
            ("basic", BasicLimits), ("io_counters", ctypes.c_uint64 * 6),
            ("process_memory", ctypes.c_size_t), ("job_memory", ctypes.c_size_t),
            ("peak_process_memory", ctypes.c_size_t), ("peak_job_memory", ctypes.c_size_t),
        ]

    limits = ExtendedLimits()
    limits.basic.flags = 0x2000  # JOB_OBJECT_LIMIT_KILL_ON_JOB_CLOSE
    job = kernel.CreateJobObjectW(None, None)
    if not job:
        raise ctypes.WinError(ctypes.get_last_error())
    if not kernel.SetInformationJobObject(job, 9, ctypes.byref(limits), ctypes.sizeof(limits)) or (
            not kernel.AssignProcessToJobObject(job, kernel.GetCurrentProcess())):
        error = ctypes.get_last_error()
        kernel.CloseHandle(job)
        raise ctypes.WinError(error)
    # Leave the handle open until OS process teardown, including on cancellation.


def attach_windows_pipes():
    """Expose QProcess pipes to Python in a windowed frozen executable."""
    import ctypes
    import msvcrt
    from ctypes import wintypes

    kernel = ctypes.WinDLL("kernel32", use_last_error=True)
    kernel.GetStdHandle.argtypes = (wintypes.DWORD,)
    kernel.GetStdHandle.restype = wintypes.HANDLE
    for name, handle_id, mode in (("stdin", -10, "r"), ("stdout", -11, "w"), ("stderr", -12, "w")):
        if getattr(sys, name) is None:
            handle = kernel.GetStdHandle(handle_id)
            if not handle or handle == ctypes.c_void_p(-1).value:
                raise SetupError("Could not open the launcher worker pipe.")
            fd = msvcrt.open_osfhandle(handle, os.O_RDONLY if mode == "r" else os.O_WRONLY)
            setattr(sys, name, open(fd, mode, encoding="utf-8", errors="replace", closefd=False))


def cancel(pid):
    """Signal the worker session on Linux. Windows QProcess kills its job owner."""
    if os.name == "nt" or not pid:
        return False
    try:
        os.killpg(pid, signal.SIGKILL)
    except ProcessLookupError:
        return False
    return True


class Supervision:
    """The GUI keeps the control pipe open until cancellation or its own exit."""
    def __init__(self, pipe):
        self.pipe = pipe
        self.lock = threading.Lock()
        self.game = False
        self.parent_lost = False

    def watch(self):
        while os.read(self.pipe.fileno(), 4096):
            pass
        with self.lock:
            self.parent_lost = True
            if self.game:
                return
            if os.name == "nt":
                # Process teardown closes the job handle and kills descendants.
                os._exit(130)
            cancel(os.getpid())

    def handoff(self):
        with self.lock:
            if self.parent_lost:
                raise SetupError("The launcher closed before game startup.")
            self.game = True


def run(root, action, argument=None, *, request=None, supervision=None):
    setup = Installation(root=root, env=clean_environment(), hide_console=True)
    if action in ("inspect", "login") and request:
        read_settings(setup.settings, request["revision"])
    if action == "inspect":
        image = Path(argument)
        status("inspecting")
        setup.inspect_disc(image)
        status("validated")
        return 0
    if action == "login":
        if setup.windows:
            raise SetupError("RetroAchievements is available in the Linux runner.")
        login = load_script(root / "scripts/ra-login.py")
        username, password = request["credentials"] if request else json.load(sys.stdin)
        try:
            with setup.lock():
                login.login(setup.data / "ra-credentials", username, password)
        except login.LoginError as error:
            raise SetupError(str(error)) from None
        status("signed-in")
        return 0

    expected = request.get("revision") if request else None
    prefs = read_settings(setup.settings, expected)
    if not prefs.image:
        raise SetupError("Choose and validate an ISO before building.")
    validate_runner_args(prefs.arguments)
    if action not in ("build", "rebuild", "play", "probe"):
        raise SetupError("Unknown launcher operation.")
    with setup.lock() as locks:
        ready = setup.ready(prefs.image, prefs.options, QUICK_BUILD)
        if action == "probe":
            status("readiness", ready=ready)
            return 0
        if action == "rebuild" or not ready:
            status("building")
            setup.build(prefs.image, prefs.options, QUICK_BUILD, held=True)
        status("readiness", ready=True)
        if action != "play":
            return 0
        if supervision:
            supervision.handoff()
        try:
            status("running")
        except BrokenPipeError:
            pass
        if supervision:
            # A game keeps its installation lock and can save after GUI death.
            # Its output must not depend on the lifetime of the GUI's pipe.
            with (setup.data / "launcher-run.log").open("wb") as log:
                code = setup.play(prefs.options, prefs.arguments, prefs.variables, locks=locks, checked=True,
                                  stdout=log, stderr=subprocess.STDOUT)
            if not supervision.parent_lost:
                with (setup.data / "launcher-run.log").open("rb") as log:
                    log.seek(max(0, log.seek(0, os.SEEK_END) - 64 * 1024))
                    try:
                        print(log.read().decode("utf-8", errors="replace"), flush=True)
                    except BrokenPipeError:
                        pass
        else:
            code = setup.play(prefs.options, prefs.arguments, prefs.variables, locks=locks, checked=True)
        if code:
            raise SetupError(f"The game exited with code {code}. See launcher-run.log and the runner's logs.")
    return 0


def main(root, args):
    supervised = args[:1] == ["--supervised"]
    if supervised:
        args = args[1:]
    login = args[:1] == ["login"]
    try:
        if os.name == "nt":
            attach_windows_pipes()
            windows_process_tree()
        else:
            os.setsid()
        for stream in (sys.stdout, sys.stderr):
            stream.reconfigure(encoding="utf-8", errors="replace", line_buffering=True)
        if not supervised:
            return run(root, *args)
        request = json.loads(sys.stdin.readline(1 << 20))
        supervision = Supervision(sys.stdin.buffer)
        threading.Thread(target=supervision.watch, daemon=True).start()
        return run(root, *args, request=request, supervision=supervision)
    except subprocess.CalledProcessError as error:
        status("error", message=f"{Path(error.cmd[0]).name} failed (exit {error.returncode}). Check the preceding output.")
    except (OSError, ValueError, SetupError) as error:
        message = str(error)
        if login and not isinstance(error, SetupError):
            message = "Sign-in could not save its result. Check the data directory and try again."
        status("error", message=message)
    return 1
