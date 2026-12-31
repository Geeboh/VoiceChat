"""OS-specific filesystem primitives for the shared backend.

Linux retains no-follow descriptors, modes, directory fsync and flock. Windows
uses NTFS reparse-point refusal, native handles, byte-range locks, inherited
private ACLs and write-through rename. Windows ACLs are not POSIX mode bits.
"""
from __future__ import annotations

import contextlib
import errno
import os
from pathlib import Path
import re
import stat
import time

WINDOWS = os.name == "nt"


class UnsafeFileError(OSError):
    pass


def linked(path):
    try:
        info = Path(path).lstat()
    except FileNotFoundError:
        return False
    return stat.S_ISLNK(info.st_mode) or bool(getattr(info, "st_file_attributes", 0) & 0x400)


def plain_path(path):
    path = Path(path).absolute()
    if WINDOWS and (not re.fullmatch(r"[A-Za-z]:", path.drive)
                    or any(":" in part or part in (".", "..") for part in path.parts[1:])):
        raise UnsafeFileError(errno.EINVAL, "Expected a dedicated local drive path")
    if any(linked(part) for part in (path, *path.parents)):
        raise UnsafeFileError(errno.EINVAL, "Refusing a symlink or reparse-point path")
    return path


def canonical_plain_path(path):
    """Normalize benign Windows 8.3 names without following reparse points.

    A resolved path can differ in spelling on NTFS even when it identifies
    the same object. Validate both chains and match the deepest existing
    ancestor by filesystem identity, including the exact missing suffix.
    """
    original = plain_path(path)
    if not WINDOWS:
        return original
    resolved = plain_path(original.resolve(strict=False))
    before, after = original, resolved
    while True:
        try:
            before.lstat()
            break
        except FileNotFoundError:
            if (before == before.parent or after == after.parent
                    or before.name.casefold() != after.name.casefold()):
                raise UnsafeFileError(errno.EINVAL, "Unexpected normalized path suffix")
            before, after = before.parent, after.parent
    if not os.path.samefile(before, after):
        raise UnsafeFileError(errno.EINVAL, "Normalized path changed filesystem identity")
    plain_path(original)
    return plain_path(resolved)


def open_regular_fd(path, *, private=False):
    if WINDOWS:
        from .windows_storage import regular_fd
        return regular_fd(plain_path(path), private=private)
    fd = os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
    if not stat.S_ISREG(os.fstat(fd).st_mode):
        os.close(fd)
        raise UnsafeFileError(errno.EINVAL, "Expected a regular file")
    return fd


def private_mode(fd, mode=0o600):
    if WINDOWS:
        import msvcrt
        from .windows_storage import verify_acl
        verify_acl(msvcrt.get_osfhandle(fd))
    else:
        os.fchmod(fd, mode)


def private_directory(path):
    """Check Windows inherited ACL; keep existing POSIX chmod semantics."""
    if WINDOWS:
        with private_directory_scope(path):
            pass
    else:
        os.chmod(path, 0o700)


@contextlib.contextmanager
def private_directory_scope(path):
    if WINDOWS:
        from .windows_storage import checked_directory
        with checked_directory(plain_path(path)):
            yield Path(path)
    else:
        fd = os.open(path, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW)
        try:
            yield fd
        finally:
            os.close(fd)


def private_mkdir(path, *, parents=False, exist_ok=False):
    """Create private state using the native platform's ownership contract.

    Recent CPython gives Windows mode=0o700 special ACL semantics. Use NTFS
    inheritance from a verified private parent instead of Python's synthetic
    DACL; verify the new child before any content is written.
    """
    if not WINDOWS:
        Path(path).mkdir(mode=0o700, parents=parents, exist_ok=exist_ok)
        return
    path = plain_path(path)
    if path.exists():
        if not exist_ok:
            raise FileExistsError(errno.EEXIST, "Private directory already exists", str(path))
        private_directory(path)
        return
    if parents and not path.parent.exists():
        private_mkdir(path.parent, parents=True, exist_ok=True)
    with private_directory_scope(path.parent):
        try:
            path.mkdir(mode=0o777)
        except FileExistsError:
            if not exist_ok:
                raise
        private_directory(path)


def replace_file(source, destination):
    if WINDOWS:
        from .windows_storage import move_write_through
        source, destination = plain_path(source), plain_path(destination)
        if source.parent != destination.parent:
            raise UnsafeFileError(errno.EINVAL, "Private replacement must remain in its directory")
        move_write_through(source, destination)
    else:
        os.replace(source, destination)


def sync_directory(path):
    if WINDOWS:
        # Files were flushed and renamed with MOVEFILE_WRITE_THROUGH. Windows
        # does not document an equivalent POSIX directory fsync contract.
        # Validate the destination directory instead of simulating fsync.
        plain_path(path)
        return
    fd = os.open(path, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW)
    try:
        os.fsync(fd)
    finally:
        os.close(fd)


def lock_open(path):
    if WINDOWS:
        from .windows_storage import lock_fd
        return lock_fd(plain_path(path))
    return os.open(path, os.O_CREAT | os.O_RDWR | os.O_NOFOLLOW, 0o600)


def lock_exclusive(fd):
    if WINDOWS:
        import msvcrt
        deadline = time.monotonic() + 30
        while True:
            try:
                os.lseek(fd, 0, os.SEEK_SET)
                msvcrt.locking(fd, msvcrt.LK_NBLCK, 1)
                return
            except OSError:
                if time.monotonic() >= deadline:
                    raise
                time.sleep(0.05)
    else:
        import fcntl
        fcntl.flock(fd, fcntl.LOCK_EX)


def lock_release(fd):
    if WINDOWS:
        import msvcrt
        os.lseek(fd, 0, os.SEEK_SET)
        msvcrt.locking(fd, msvcrt.LK_UNLCK, 1)
    else:
        import fcntl
        fcntl.flock(fd, fcntl.LOCK_UN)
