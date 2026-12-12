"""Preserve access controls on a staged replacement for a library file."""

import errno
import os
import stat
from contextlib import contextmanager


def preserve_file_access(original, staged):
    if os.name == "nt":
        _preserve_windows_access(original, staged)
        return

    original_stat = original.stat()
    staged_stat = staged.stat()
    owner = (original_stat.st_uid, original_stat.st_gid)
    mode = stat.S_IMODE(original_stat.st_mode)
    # chown can clear special permission bits, so set the mode afterwards.
    if owner != (staged_stat.st_uid, staged_stat.st_gid):
        os.chown(staged, *owner)
    os.chmod(staged, mode)
    if hasattr(os, "getxattr"):
        _preserve_access_attributes(original, staged)
    final = staged.stat()
    if (final.st_uid, final.st_gid, stat.S_IMODE(final.st_mode)) != (*owner, mode):
        raise OSError("replacement file ownership or mode differs")


def _access_attribute(path, name):
    try:
        return os.getxattr(path, name)
    except OSError as exc:
        if exc.errno in (errno.ENODATA, errno.ENOTSUP):
            return None
        raise


def _preserve_access_attributes(original, staged):
    for name in ("system.posix_acl_access", "system.nfs4_acl", "security.selinux"):
        expected = _access_attribute(original, name)
        if _access_attribute(staged, name) != expected:
            if expected is None:
                os.removexattr(staged, name)
            else:
                os.setxattr(staged, name, expected)
        if _access_attribute(staged, name) != expected:
            raise OSError(f"replacement file access control differs: {name}")


def _preserve_windows_access(original, staged):
    import ctypes
    from ctypes import wintypes

    advapi32 = ctypes.WinDLL("advapi32", use_last_error=True)
    get_security = advapi32.GetNamedSecurityInfoW
    pointer = ctypes.POINTER(wintypes.LPVOID)
    get_security.argtypes = (wintypes.LPCWSTR, wintypes.DWORD, wintypes.DWORD, pointer, pointer, pointer, pointer, pointer)
    get_security.restype = wintypes.DWORD
    set_security = advapi32.SetNamedSecurityInfoW
    set_security.argtypes = (
        wintypes.LPCWSTR,
        wintypes.DWORD,
        wintypes.DWORD,
        wintypes.LPVOID,
        wintypes.LPVOID,
        wintypes.LPVOID,
        wintypes.LPVOID,
    )
    set_security.restype = wintypes.DWORD
    to_sddl = advapi32.ConvertSecurityDescriptorToStringSecurityDescriptorW
    to_sddl.argtypes = (
        wintypes.LPVOID,
        wintypes.DWORD,
        wintypes.DWORD,
        ctypes.POINTER(wintypes.LPWSTR),
        ctypes.POINTER(wintypes.DWORD),
    )
    to_sddl.restype = wintypes.BOOL
    local_free = ctypes.WinDLL("kernel32", use_last_error=True).LocalFree
    local_free.argtypes = (wintypes.LPVOID,)
    local_free.restype = wintypes.LPVOID

    owner_information = 0x1
    group_information = 0x2
    dacl_information = 0x4
    label_information = 0x10
    sacl_information = 0x8
    access_fields = (owner_information, group_information, dacl_information, label_information)
    access_information = owner_information | group_information | dacl_information | label_information

    file_object = 1  # SE_FILE_OBJECT

    @contextmanager
    def read_security(path):
        owner, group, acl, label, descriptor = (wintypes.LPVOID() for _ in range(5))
        error = get_security(
            str(path),
            file_object,
            access_information,
            ctypes.byref(owner),
            ctypes.byref(group),
            ctypes.byref(acl),
            ctypes.byref(label),
            ctypes.byref(descriptor),
        )
        if error:
            raise ctypes.WinError(error)
        try:
            yield descriptor, owner, group, acl, label
        finally:
            local_free(descriptor)

    def describe(descriptor, field):
        text = wintypes.LPWSTR()
        # LABEL_SECURITY_INFORMATION queries only the mandatory label ACE.
        # Serialize that returned portion with the SDDL SACL flag.
        sddl_field = sacl_information if field == label_information else field
        if not to_sddl(descriptor, 1, sddl_field, ctypes.byref(text), None):
            raise ctypes.WinError(ctypes.get_last_error())
        try:
            return text.value
        finally:
            local_free(text)

    with read_security(original) as (source, owner, group, acl, label), read_security(staged) as (target, *_):
        expected = {field: describe(source, field) for field in access_fields}
        changes = 0
        for field, value in expected.items():
            if describe(target, field) != value:
                changes |= field
        if changes & dacl_information:
            protected_dacl = 0x80000000
            unprotected_dacl = 0x20000000
            changes |= protected_dacl if expected[dacl_information].startswith("D:P") else unprotected_dacl
        if changes:
            error = set_security(str(staged), file_object, changes, owner, group, acl, label)
            if error:
                raise ctypes.WinError(error)
    with read_security(staged) as (target, *_):
        if any(describe(target, field) != value for field, value in expected.items()):
            raise OSError("replacement file owner, group, DACL or integrity label differs")
