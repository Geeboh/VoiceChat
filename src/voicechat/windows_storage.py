"""Native Windows NTFS primitives; imported only on Windows.

All persisted data must be beneath the installer's dedicated private ACL roots.
Reparse checks cover each ancestor and CreateFileW opens the final entry itself.
Owner-controlled directory handles deny replacement while qualification reads.
"""
from __future__ import annotations

import contextlib
import ctypes as C
from ctypes import wintypes as W
import errno
import os
import stat

from .platform_storage import UnsafeFileError

K = C.WinDLL("kernel32", use_last_error=True)
A = C.WinDLL("advapi32", use_last_error=True)


def bind(lib, name, args, result):
    fn = getattr(lib, name)
    fn.argtypes, fn.restype = args, result
    return fn


CreateFile = bind(K, "CreateFileW", [W.LPCWSTR, W.DWORD, W.DWORD, W.LPVOID, W.DWORD, W.DWORD, W.HANDLE], W.HANDLE)
Close = bind(K, "CloseHandle", [W.HANDLE], W.BOOL)
Info = bind(K, "GetFileInformationByHandleEx", [W.HANDLE, C.c_int, W.LPVOID, W.DWORD], W.BOOL)
FileType = bind(K, "GetFileType", [W.HANDLE], W.DWORD)
Move = bind(K, "MoveFileExW", [W.LPCWSTR, W.LPCWSTR, W.DWORD], W.BOOL)
LocalFree = bind(K, "LocalFree", [W.LPVOID], W.LPVOID)
CurrentProcess = bind(K, "GetCurrentProcess", [], W.HANDLE)
OpenToken = bind(A, "OpenProcessToken", [W.HANDLE, W.DWORD, C.POINTER(W.HANDLE)], W.BOOL)
TokenInfo = bind(A, "GetTokenInformation", [W.HANDLE, C.c_int, W.LPVOID, W.DWORD, C.POINTER(W.DWORD)], W.BOOL)
GetSecurityInfo = bind(A, "GetSecurityInfo", [W.HANDLE, C.c_int, W.DWORD, C.POINTER(W.LPVOID), W.LPVOID,
                                            C.POINTER(W.LPVOID), W.LPVOID, C.POINTER(W.LPVOID)], W.DWORD)
EqualSid = bind(A, "EqualSid", [W.LPVOID, W.LPVOID], W.BOOL)
IsValidSid = bind(A, "IsValidSid", [W.LPVOID], W.BOOL)
StringSid = bind(A, "ConvertStringSidToSidW", [W.LPCWSTR, C.POINTER(W.LPVOID)], W.BOOL)
GetAce = bind(A, "GetAce", [W.LPVOID, W.DWORD, C.POINTER(W.LPVOID)], W.BOOL)


class Attributes(C.Structure):
    _fields_ = [("attributes", W.DWORD), ("tag", W.DWORD)]


class AclHeader(C.Structure):
    _fields_ = [("revision", W.BYTE), ("reserved", W.BYTE), ("size", W.WORD),
                ("ace_count", W.WORD), ("reserved2", W.WORD)]


class AceHeader(C.Structure):
    _fields_ = [("type", W.BYTE), ("flags", W.BYTE), ("size", W.WORD)]


def _open(path, *, access=0x80000000, share=1, create=3, directory=False):
    # FILE_FLAG_OPEN_REPARSE_POINT | FILE_FLAG_BACKUP_SEMANTICS. No FILE_SHARE_DELETE.
    handle = CreateFile(str(path), access, share, None, create, 0x00200000 | 0x02000000, None)
    if handle == C.c_void_p(-1).value:
        raise C.WinError(C.get_last_error())
    try:
        info = Attributes()
        if not Info(handle, 9, C.byref(info), C.sizeof(info)):
            raise C.WinError(C.get_last_error())
        if info.attributes & 0x400 or bool(info.attributes & 0x10) != directory or FileType(handle) != 1:
            raise UnsafeFileError(errno.EINVAL, "Expected a plain NTFS file or directory")
        return handle
    except BaseException:
        Close(handle)
        raise


def verify_acl(handle):
    """Refuse non-private DACLs: only current user, SYSTEM and local admins.

    Reject null DACLs and all unfamiliar ACE types instead of guessing their
    effective permissions. Treat those three principals as the owner trust domain.
    """
    token = W.HANDLE()
    if not OpenToken(CurrentProcess(), 0x0008, C.byref(token)):
        raise C.WinError(C.get_last_error())
    descriptor = W.LPVOID()
    allocated = []
    try:
        length = W.DWORD()
        TokenInfo(token, 1, None, 0, C.byref(length))
        if not length.value:
            raise C.WinError(C.get_last_error())
        data = C.create_string_buffer(length.value)
        if not TokenInfo(token, 1, data, length, C.byref(length)):
            raise C.WinError(C.get_last_error())
        user_sid = C.cast(data, C.POINTER(W.LPVOID))[0]
        trusted = [user_sid]
        for s in ("S-1-5-18", "S-1-5-32-544"):
            sid = W.LPVOID()
            if not StringSid(s, C.byref(sid)):
                raise C.WinError(C.get_last_error())
            allocated.append(sid)
            trusted.append(sid)
        owner, dacl = W.LPVOID(), W.LPVOID()
        code = GetSecurityInfo(handle, 1, 0x1 | 0x4, C.byref(owner), None,
                               C.byref(dacl), None, C.byref(descriptor))
        if code:
            raise C.WinError(code)
        def allowed(sid):
            return bool(sid and IsValidSid(sid) and any(EqualSid(sid, item) for item in trusted))
        if not allowed(owner) or not dacl:
            raise UnsafeFileError(errno.EACCES, "Managed NTFS object has untrusted owner or null DACL")
        header = C.cast(dacl, C.POINTER(AclHeader)).contents
        for index in range(header.ace_count):
            ace = W.LPVOID()
            if not GetAce(dacl, index, C.byref(ace)):
                raise C.WinError(C.get_last_error())
            entry = C.cast(ace, C.POINTER(AceHeader)).contents
            # Standard allow/deny ACEs have a DWORD mask then the SID.
            if entry.size < 16 or entry.type not in (0, 1):
                raise UnsafeFileError(errno.EACCES, "Unsupported ACL entry on managed NTFS object")
            if entry.type == 0 and not allowed(ace.value + 8):
                raise UnsafeFileError(errno.EACCES, "Managed NTFS object grants access outside owner trust domain")
    finally:
        for sid in allocated:
            LocalFree(sid)
        if descriptor:
            LocalFree(descriptor)
        Close(token)


def _fd(handle, flags, private):
    import msvcrt
    try:
        if private:
            verify_acl(handle)
        fd = msvcrt.open_osfhandle(handle, flags | os.O_BINARY)
        handle = None
        try:
            if not stat.S_ISREG(os.fstat(fd).st_mode):
                raise UnsafeFileError(errno.EINVAL, "Expected a regular file")
            return fd
        except BaseException:
            os.close(fd)
            raise
    finally:
        if handle is not None:
            Close(handle)


def regular_fd(path, *, private=False):
    return _fd(_open(path), os.O_RDONLY, private)


def lock_fd(path):
    handle = _open(path, access=0xC0000000, share=3, create=4)
    return _fd(handle, os.O_RDWR, True)


@contextlib.contextmanager
def checked_directory(path):
    # READ_CONTROL + FILE_READ_ATTRIBUTES; share read/write but not delete.
    handle = _open(path, access=0x00020080, share=3, directory=True)
    try:
        verify_acl(handle)
        yield
    finally:
        Close(handle)


def move_write_through(source, destination):
    # MOVEFILE_REPLACE_EXISTING | MOVEFILE_WRITE_THROUGH, never cross-volume copy.
    if not Move(str(source), str(destination), 0x1 | 0x8):
        raise C.WinError(C.get_last_error())
