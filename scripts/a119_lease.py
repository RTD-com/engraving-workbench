"""Installed application lease held for child process lifetime; no PID guessing."""
from contextlib import contextmanager
import ctypes
import os
from pathlib import Path
import stat


class LeaseError(RuntimeError):
    pass


@contextmanager
def lease(path, *, exclusive=False, expected=None):
    path = Path(path)
    before = path.lstat()
    if not stat.S_ISREG(before.st_mode) or before.st_nlink != 1 or getattr(before, "st_file_attributes", 0) & 0x400:
        raise LeaseError("Invalid installation lease.")
    flags = os.O_RDWR | getattr(os, "O_BINARY", 0) | getattr(os, "O_NOFOLLOW", 0)
    fd = os.open(path, flags)
    try:
        held = os.fstat(fd)
        identity = (held.st_dev, held.st_ino, stat.S_IFMT(held.st_mode))
        if (held.st_dev, held.st_ino) != (before.st_dev, before.st_ino) or (expected is not None and identity != tuple(expected)):
            raise LeaseError("Installation lease changed.")
        if os.name == "nt":
            from ctypes import wintypes
            import msvcrt
            class OVERLAPPED(ctypes.Structure):
                _fields_ = [("Internal", ctypes.c_size_t), ("InternalHigh", ctypes.c_size_t),
                            ("Offset", wintypes.DWORD), ("OffsetHigh", wintypes.DWORD),
                            ("hEvent", wintypes.HANDLE)]
            kernel = ctypes.WinDLL("kernel32", use_last_error=True)
            lock, unlock = kernel.LockFileEx, kernel.UnlockFileEx
            lock.argtypes = [wintypes.HANDLE, wintypes.DWORD, wintypes.DWORD,
                             wintypes.DWORD, wintypes.DWORD, ctypes.POINTER(OVERLAPPED)]
            lock.restype = wintypes.BOOL
            unlock.argtypes = [wintypes.HANDLE, wintypes.DWORD, wintypes.DWORD,
                               wintypes.DWORD, ctypes.POINTER(OVERLAPPED)]
            unlock.restype = wintypes.BOOL
            handle, ol = msvcrt.get_osfhandle(fd), OVERLAPPED()
            if not lock(handle, 0x1 | (0x2 if exclusive else 0), 0, 1, 0, ctypes.byref(ol)):
                raise LeaseError("Installation is in use.")
            try:
                yield
            finally:
                unlock(handle, 0, 1, 0, ctypes.byref(ol))
        else:
            import fcntl
            try:
                fcntl.flock(fd, (fcntl.LOCK_EX if exclusive else fcntl.LOCK_SH) | fcntl.LOCK_NB)
            except BlockingIOError as exc:
                raise LeaseError("Installation is in use.") from exc
            try:
                yield
            finally:
                fcntl.flock(fd, fcntl.LOCK_UN)
    finally:
        os.close(fd)
