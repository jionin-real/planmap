"""What differs between operating systems: links, opening, replacing and locking files.

A link here is anything that leads elsewhere: a symbolic link, and on Windows also a
junction or any other reparse point.

Windows refuses to rename, replace or open a file for the moment someone else is
doing the same, so these calls try again for a while. Elsewhere that never happens
and the first answer is final.
"""

from __future__ import annotations

import contextlib
import errno
import os
import random
import sys
import time

WINDOWS = sys.platform == "win32"
_BUSY = {5, 32, 33}  # Windows: access denied, sharing violation, lock violation
# "This folder cannot be synced" (some shared folders, FUSE, network file systems): not a failure.
_NO_DIRECTORY_SYNC = {errno.EINVAL, errno.ENOTSUP, getattr(errno, "EOPNOTSUPP", errno.ENOTSUP)}
READ_PATIENCE = 5.0
WRITE_PATIENCE = 15.0


class IsLink(OSError):
    """The path to be opened is a link."""


def _pauses():
    """Growing pauses, uneven so that two waiting processes do not keep step."""
    delay = 0.001
    while True:
        yield delay * (0.5 + random.random())
        delay = min(delay * 2, 0.02)


def _patiently(action, seconds: float):
    deadline = time.monotonic() + seconds
    for pause in _pauses():
        try:
            return action()
        except OSError as error:
            if getattr(error, "winerror", None) not in _BUSY or time.monotonic() >= deadline:
                raise
        time.sleep(pause)


def replace(source, target) -> None:
    _patiently(lambda: os.replace(source, target), WRITE_PATIENCE)
    sync_directory(os.path.dirname(target))


def sync_directory(path) -> None:
    """On POSIX, make a rename or link inside the folder durable. Windows has no such call.

    A file system that cannot sync a folder (EINVAL, ENOTSUP) is skipped silently: the
    file is already in place. Any other error (EIO, ENOSPC, ...) is still a failure.
    """
    if WINDOWS:
        return
    handle = os.open(path or ".", os.O_RDONLY | getattr(os, "O_DIRECTORY", 0))
    try:
        os.fsync(handle)
    except OSError as error:
        if error.errno not in _NO_DIRECTORY_SYNC:
            raise
    finally:
        os.close(handle)


def unlink(path) -> None:
    _patiently(lambda: os.unlink(path), WRITE_PATIENCE)


if not WINDOWS:
    import fcntl

    def is_link(path) -> bool:
        return os.path.islink(path)

    def _open(path, flags: int) -> int:
        try:
            return os.open(path, flags | os.O_NOFOLLOW, 0o644)
        except OSError as error:
            if os.path.islink(path):
                raise IsLink(error.errno, "symbolic links are not followed") from None
            raise

    def open_read(path) -> int:
        """A descriptor of the file itself, never of what a link points to. Does not block on a pipe."""
        return _open(path, os.O_RDONLY | os.O_NONBLOCK)

    def open_lock(path) -> int:
        return _open(path, os.O_RDWR | os.O_CREAT)

    def open_append(path) -> int:
        """The file itself, created if missing, every write going to its end; never a link."""
        return _open(path, os.O_RDWR | os.O_CREAT | os.O_APPEND)

    @contextlib.contextmanager
    def locked(handle: int):
        """Wait for the exclusive lock. The system frees it if the holder dies."""
        fcntl.flock(handle, fcntl.LOCK_EX)
        yield

else:
    import ctypes
    import msvcrt
    from ctypes import wintypes

    _GENERIC_READ, _GENERIC_WRITE = 0x80000000, 0x40000000
    _SHARE_READ, _SHARE_WRITE, _SHARE_DELETE = 1, 2, 4
    _OPEN_EXISTING, _OPEN_ALWAYS = 3, 4
    _NORMAL, _DIRECTORY, _REPARSE_POINT = 0x80, 0x10, 0x400
    _BACKUP_SEMANTICS, _OPEN_REPARSE_POINT = 0x02000000, 0x00200000
    _NO_ATTRIBUTES = 0xFFFFFFFF
    _INVALID_HANDLE = wintypes.HANDLE(-1).value

    class _Information(ctypes.Structure):  # BY_HANDLE_FILE_INFORMATION
        _fields_ = [
            ("attributes", wintypes.DWORD),
            ("times", wintypes.FILETIME * 3),
            ("numbers", wintypes.DWORD * 6),
        ]

    _kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
    _kernel32.CreateFileW.argtypes = [
        wintypes.LPCWSTR, wintypes.DWORD, wintypes.DWORD, wintypes.LPVOID,
        wintypes.DWORD, wintypes.DWORD, wintypes.HANDLE,
    ]
    _kernel32.CreateFileW.restype = wintypes.HANDLE
    _kernel32.GetFileInformationByHandle.argtypes = [wintypes.HANDLE, ctypes.POINTER(_Information)]
    _kernel32.GetFileInformationByHandle.restype = wintypes.BOOL
    _kernel32.GetFileAttributesW.argtypes = [wintypes.LPCWSTR]
    _kernel32.GetFileAttributesW.restype = wintypes.DWORD
    _kernel32.CloseHandle.argtypes = [wintypes.HANDLE]
    _kernel32.CloseHandle.restype = wintypes.BOOL

    def is_link(path) -> bool:
        attributes = _kernel32.GetFileAttributesW(os.fspath(path))
        return attributes != _NO_ATTRIBUTES and bool(attributes & _REPARSE_POINT)

    def _open(path, access: int, share: int, disposition: int, flags: int) -> int:
        # OPEN_REPARSE_POINT opens a link itself, so what is checked is what is open.
        # BACKUP_SEMANTICS lets a folder be opened and then named for what it is.
        handle = _kernel32.CreateFileW(
            os.fspath(path), access, share, None, disposition,
            _NORMAL | _OPEN_REPARSE_POINT | _BACKUP_SEMANTICS, None,
        )
        if handle == _INVALID_HANDLE:
            raise ctypes.WinError(ctypes.get_last_error())
        try:
            information = _Information()
            if not _kernel32.GetFileInformationByHandle(handle, ctypes.byref(information)):
                raise ctypes.WinError(ctypes.get_last_error())
            if information.attributes & _REPARSE_POINT:
                raise IsLink(errno.ELOOP, "symbolic links and junctions are not followed")
            if information.attributes & _DIRECTORY:
                raise IsADirectoryError(errno.EISDIR, "not a regular file")
            return msvcrt.open_osfhandle(handle, flags | os.O_BINARY)
        except BaseException:
            _kernel32.CloseHandle(handle)
            raise

    def open_read(path) -> int:
        """A descriptor of the file itself, never of what a link points to.

        Sharing everything, deletion included, keeps a reader out of a writer's way.
        """
        share = _SHARE_READ | _SHARE_WRITE | _SHARE_DELETE
        return _patiently(
            lambda: _open(path, _GENERIC_READ, share, _OPEN_EXISTING, os.O_RDONLY), READ_PATIENCE)

    def open_lock(path) -> int:
        return _patiently(
            lambda: _open(path, _GENERIC_READ | _GENERIC_WRITE, _SHARE_READ | _SHARE_WRITE,
                          _OPEN_ALWAYS, os.O_RDWR),
            WRITE_PATIENCE)

    def open_append(path) -> int:
        """The file itself, created if missing, every write going to its end; never a link."""
        share = _SHARE_READ | _SHARE_WRITE | _SHARE_DELETE
        return _patiently(
            lambda: _open(path, _GENERIC_READ | _GENERIC_WRITE, share, _OPEN_ALWAYS, os.O_RDWR | os.O_APPEND),
            WRITE_PATIENCE)

    @contextlib.contextmanager
    def locked(handle: int):
        """Wait for the exclusive lock on the first byte. The system frees it if the holder dies."""
        for pause in _pauses():
            os.lseek(handle, 0, os.SEEK_SET)
            try:
                msvcrt.locking(handle, msvcrt.LK_NBLCK, 1)  # LK_LOCK would give up after 10 s
                break
            except OSError as error:
                if error.errno not in (errno.EACCES, errno.EDEADLK):
                    raise
            time.sleep(pause)
        try:
            yield
        finally:
            os.lseek(handle, 0, os.SEEK_SET)
            msvcrt.locking(handle, msvcrt.LK_UNLCK, 1)
