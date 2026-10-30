"""Keep Windows gate descendants inside a kill-on-close Job Object.

Microsoft Learn: /windows/win32/procthread/job-objects and
/windows/win32/api/winnt/ns-winnt-jobobject_extended_limit_information.
The child inherits the job handle, joins before running the gate, then closes its
copy. Even parent death before child initialization cannot orphan an active gate.
"""
import ctypes
import os
from pathlib import Path
import runpy
import subprocess
import sys


def _kernel():
    from ctypes import wintypes as w
    k = ctypes.WinDLL("kernel32", use_last_error=True)
    for name, args, result in (
        ("CreateJobObjectW", [ctypes.c_void_p, w.LPCWSTR], w.HANDLE),
        ("SetInformationJobObject", [w.HANDLE, ctypes.c_int, ctypes.c_void_p, w.DWORD], w.BOOL),
        ("AssignProcessToJobObject", [w.HANDLE, w.HANDLE], w.BOOL),
        ("GetCurrentProcess", [], w.HANDLE),
        ("SetHandleInformation", [w.HANDLE, w.DWORD, w.DWORD], w.BOOL),
        ("CloseHandle", [w.HANDLE], w.BOOL),
    ):
        fn = getattr(k, name)
        fn.argtypes, fn.restype = args, result
    return k


def _check(result):
    if not result:
        raise ctypes.WinError(ctypes.get_last_error())
    return result


def run(command, **kwargs):
    if os.name != "nt":
        return subprocess.run(command, **kwargs)
    from ctypes import wintypes as w

    class Basic(ctypes.Structure):
        _fields_ = [("process_time", ctypes.c_int64), ("job_time", ctypes.c_int64),
                    ("flags", w.DWORD), ("min_ws", ctypes.c_size_t), ("max_ws", ctypes.c_size_t),
                    ("active", w.DWORD), ("affinity", ctypes.c_size_t),
                    ("priority", w.DWORD), ("scheduling", w.DWORD)]

    class Extended(ctypes.Structure):
        _fields_ = [("basic", Basic), ("io", ctypes.c_uint64 * 6),
                    ("memory", ctypes.c_size_t * 4)]

    k = _kernel()
    job = _check(k.CreateJobObjectW(None, None))
    try:
        info = Extended()
        info.basic.flags = 0x2000  # JOB_OBJECT_LIMIT_KILL_ON_JOB_CLOSE
        _check(k.SetInformationJobObject(job, 9, ctypes.byref(info), ctypes.sizeof(info)))
        _check(k.SetHandleInformation(job, 1, 1))  # HANDLE_FLAG_INHERIT
        startup = subprocess.STARTUPINFO()
        startup.lpAttributeList = {"handle_list": [job]}
        return subprocess.run(
            [command[0], str(Path(__file__).resolve()), "--child", str(job), *command[1:]],
            startupinfo=startup, close_fds=True, **kwargs)
    finally:
        # Closing kills descendants on timeout/exception too, before the gate lock
        # can be released by _run_gates. No job handle is inherited by descendants.
        k.CloseHandle(job)


def main():
    if len(sys.argv) < 4 or sys.argv[1] != "--child":
        raise SystemExit("gate_job is an internal gate launcher")
    k, job = _kernel(), int(sys.argv[2])
    _check(k.AssignProcessToJobObject(job, k.GetCurrentProcess()))
    _check(k.CloseHandle(job))
    args = sys.argv[3:]
    if args[0] == "-m":
        sys.argv = args[1:]
        sys.path[0] = os.getcwd()
        runpy.run_module(args[1], run_name="__main__", alter_sys=True)
    else:
        sys.argv = args
        sys.path[0] = str(Path(args[0]).resolve().parent)
        runpy.run_path(args[0], run_name="__main__")


if __name__ == "__main__":
    main()
