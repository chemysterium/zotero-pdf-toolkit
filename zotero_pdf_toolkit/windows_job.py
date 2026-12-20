"""Own a Windows processing job and its descendant processes."""

import ctypes
from ctypes import wintypes

CREATE_SUSPENDED = 0x00000004


class ThreadEntry(ctypes.Structure):
    _fields_ = [
        ("size", wintypes.DWORD),
        ("usage", wintypes.DWORD),
        ("thread_id", wintypes.DWORD),
        ("owner_pid", wintypes.DWORD),
        ("base_priority", wintypes.LONG),
        ("delta_priority", wintypes.LONG),
        ("flags", wintypes.DWORD),
    ]


def _function(kernel, name, args, result):
    function = getattr(kernel, name)
    function.argtypes, function.restype = args, result
    return function


class WindowsJob:
    def __init__(self, pid: int):
        kernel = ctypes.WinDLL("kernel32", use_last_error=True)
        handle, boolean, dword = wintypes.HANDLE, wintypes.BOOL, wintypes.DWORD
        create = _function(kernel, "CreateJobObjectW", (wintypes.LPVOID, wintypes.LPCWSTR), handle)
        open_process = _function(kernel, "OpenProcess", (dword, boolean, dword), handle)
        assign = _function(kernel, "AssignProcessToJobObject", (handle, handle), boolean)
        self._terminate = _function(kernel, "TerminateJobObject", (handle, wintypes.UINT), boolean)
        self._close = _function(kernel, "CloseHandle", (handle,), boolean)

        self.handle = create(None, None)
        if not self.handle:
            raise ctypes.WinError(ctypes.get_last_error())
        try:
            # AssignProcessToJobObject needs both rights on the process handle.
            process_set_quota, process_terminate = 0x0100, 0x0001
            process = open_process(process_set_quota | process_terminate, False, pid)
            if not process:
                raise ctypes.WinError(ctypes.get_last_error())
            try:
                if not assign(self.handle, process):
                    raise ctypes.WinError(ctypes.get_last_error())
            finally:
                self._close(process)
            self._resume(kernel, pid)
        except OSError:
            self.close()
            raise

    def _resume(self, kernel, pid):
        # Popen closes the primary thread handle. A suspended process has yet
        # to run any code, so it has a single thread to resume after assignment.
        handle, boolean, dword = wintypes.HANDLE, wintypes.BOOL, wintypes.DWORD
        snapshot = _function(kernel, "CreateToolhelp32Snapshot", (dword, dword), handle)
        entry_args = (handle, ctypes.POINTER(ThreadEntry))
        first = _function(kernel, "Thread32First", entry_args, boolean)
        following = _function(kernel, "Thread32Next", entry_args, boolean)
        open_thread = _function(kernel, "OpenThread", (dword, boolean, dword), handle)
        resume = _function(kernel, "ResumeThread", (handle,), dword)

        thread_snapshot = 0x00000004
        threads = snapshot(thread_snapshot, 0)
        if threads == ctypes.c_void_p(-1).value:
            raise ctypes.WinError(ctypes.get_last_error())
        try:
            entry = ThreadEntry(size=ctypes.sizeof(ThreadEntry))
            found = first(threads, ctypes.byref(entry))
            while found and entry.owner_pid != pid:
                found = following(threads, ctypes.byref(entry))
            if not found:
                raise OSError("Cannot find the initial process thread.")
            thread_suspend_resume = 0x0002
            thread = open_thread(thread_suspend_resume, False, entry.thread_id)
            if not thread:
                raise ctypes.WinError(ctypes.get_last_error())
            try:
                if resume(thread) == 0xFFFFFFFF:
                    raise ctypes.WinError(ctypes.get_last_error())
            finally:
                self._close(thread)
        finally:
            self._close(threads)

    def terminate(self):
        if not self._terminate(self.handle, 1):
            raise ctypes.WinError(ctypes.get_last_error())

    def close(self):
        self._close(self.handle)
