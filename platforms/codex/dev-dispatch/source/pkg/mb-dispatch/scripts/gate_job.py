"""Keep Windows gate descendants inside a kill-on-close Job Object.

Microsoft Learn: /windows/win32/procthread/job-objects and
/windows/win32/api/winnt/ns-winnt-jobobject_extended_limit_information.
Create the gate suspended, assign its entire tree (including venv launchers) to
an unshared job, then resume its sole initial thread. No child inherits the job
handle; parent death closes its last handle and terminates the protected tree.
"""
import ctypes
import os
import subprocess


def _kernel():
    from ctypes import wintypes as w
    k = ctypes.WinDLL("kernel32", use_last_error=True)
    for name, args, result in (
        ("CreateJobObjectW", [ctypes.c_void_p, w.LPCWSTR], w.HANDLE),
        ("SetInformationJobObject", [w.HANDLE, ctypes.c_int, ctypes.c_void_p, w.DWORD], w.BOOL),
        ("AssignProcessToJobObject", [w.HANDLE, w.HANDLE], w.BOOL),
        ("TerminateJobObject", [w.HANDLE, w.UINT], w.BOOL),
        ("CreateToolhelp32Snapshot", [w.DWORD, w.DWORD], w.HANDLE),
        ("Thread32First", [w.HANDLE, ctypes.c_void_p], w.BOOL),
        ("Thread32Next", [w.HANDLE, ctypes.c_void_p], w.BOOL),
        ("OpenThread", [w.DWORD, w.BOOL, w.DWORD], w.HANDLE),
        ("ResumeThread", [w.HANDLE], w.DWORD),
        ("CloseHandle", [w.HANDLE], w.BOOL),
    ):
        fn = getattr(k, name)
        fn.argtypes, fn.restype = args, result
    return k


def _check(result):
    if not result:
        raise ctypes.WinError(ctypes.get_last_error())
    return result


def _resume(k, pid):
    from ctypes import wintypes as w
    class ThreadEntry(ctypes.Structure):
        _fields_ = [("size", w.DWORD), ("usage", w.DWORD), ("tid", w.DWORD),
                    ("owner", w.DWORD), ("base", w.LONG), ("delta", w.LONG), ("flags", w.DWORD)]
    snapshot = k.CreateToolhelp32Snapshot(4, 0)  # TH32CS_SNAPTHREAD
    if snapshot == ctypes.c_void_p(-1).value:
        raise ctypes.WinError(ctypes.get_last_error())
    try:
        entry = ThreadEntry()
        entry.size = ctypes.sizeof(entry)
        found = k.Thread32First(snapshot, ctypes.byref(entry))
        while found:
            if entry.owner == pid:
                thread = _check(k.OpenThread(2, False, entry.tid))  # THREAD_SUSPEND_RESUME
                try:
                    if k.ResumeThread(thread) != 1:
                        raise RuntimeError("gate initial thread was not suspended once")
                    return
                finally:
                    k.CloseHandle(thread)
            found = k.Thread32Next(snapshot, ctypes.byref(entry))
        raise RuntimeError("gate initial thread unavailable")
    finally:
        k.CloseHandle(snapshot)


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
        timeout = kwargs.pop("timeout", None)
        if kwargs.pop("capture_output", False):
            kwargs.update(stdout=subprocess.PIPE, stderr=subprocess.PIPE)
        with subprocess.Popen(command, creationflags=4, close_fds=True, **kwargs) as proc:
            try:
                _check(k.AssignProcessToJobObject(job, int(proc._handle)))
                _resume(k, proc.pid)
                stdout, stderr = proc.communicate(timeout=timeout)
                return subprocess.CompletedProcess(command, proc.returncode, stdout, stderr)
            except BaseException:
                k.TerminateJobObject(job, 1)
                proc.kill()  # Also covers assignment failure of the suspended child.
                proc.communicate()
                raise
    finally:
        k.CloseHandle(job)
