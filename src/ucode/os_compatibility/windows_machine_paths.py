"""Validate shared Windows runtimes and administrator-controlled publication paths."""

from __future__ import annotations

import json
import os
import stat
import sys
from pathlib import Path

from ucode.os_compatibility import subprocess_cross_os, system_cross_os

_TRUSTED_SIDS = frozenset(
    {
        "S-1-5-18",
        "S-1-5-32-544",
        "S-1-5-80-956008885-3418522649-1831038044-1853292631-2271478464",
    }
)
# Same write/modify/take-ownership/change-permissions mask as _CHECK_ACLS below.
_WRITE_RIGHTS_MASK = 0x500D0156
_SE_FILE_OBJECT = 1
_OWNER_SECURITY_INFORMATION = 0x00000001
_DACL_SECURITY_INFORMATION = 0x00000004
_ACL_SIZE_INFORMATION_CLASS = 2
_ACCESS_ALLOWED_ACE_TYPE = 0x00
_ACCESS_DENIED_ACE_TYPE = 0x01
_ACCESS_DENIED_OBJECT_ACE_TYPE = 0x06
_INHERIT_ONLY_ACE = 0x08

_TRUSTED_SIDS_PS = ", ".join(f"'{sid}'" for sid in sorted(_TRUSTED_SIDS))
_CHECK_ACLS = (
    "$ErrorActionPreference = 'Stop'\n"
    f"$trusted = @({_TRUSTED_SIDS_PS})\n"
    "$readers = @('S-1-1-0', 'S-1-5-11', 'S-1-5-32-545')\n"
    "foreach ($path in (ConvertFrom-Json ([Console]::In.ReadToEnd()))) {\n"
    "    $acl = Get-Acl -LiteralPath $path\n"
    "    $owner = $acl.GetOwner([Security.Principal.SecurityIdentifier]).Value\n"
    '    if ($owner -notin $trusted) { throw "Shared path must be owned by Administrators or SYSTEM: $path" }\n'
    "    $read = 0\n"
    "    foreach ($rule in $acl.GetAccessRules($true, $true, [Security.Principal.SecurityIdentifier])) {\n"
    "        if ($rule.PropagationFlags -band [Security.AccessControl.PropagationFlags]::InheritOnly) { continue }\n"
    "        $sid = $rule.IdentityReference.Value\n"
    "        $rights = [int]$rule.FileSystemRights\n"
    "        if ($rule.AccessControlType -eq [Security.AccessControl.AccessControlType]::Allow) {\n"
    f"            if (($rights -band 0x{_WRITE_RIGHTS_MASK:08X}) -and $sid -notin $trusted) {{\n"
    '                throw "Shared path is writable by a non-administrator: $path ($sid)"\n'
    "            }\n"
    "            if ($sid -in $readers) { $read = $read -bor $rights }\n"
    "        } elseif ($sid -in $readers -and ($rights -band 0xA9)) {\n"
    '            throw "Shared path denies access to device users: $path"\n'
    "        }\n"
    "    }\n"
    '    if (($read -band 0xA9) -ne 0xA9) { throw "Shared path must allow device users read and execute access: $path" }\n'
    "}\n"
)


def reject_links(path: Path) -> None:
    for candidate in (path, *path.parents):
        try:
            info = candidate.lstat()
        except FileNotFoundError:
            continue
        if stat.S_ISLNK(info.st_mode) or getattr(info, "st_file_attributes", 0) & (
            stat.FILE_ATTRIBUTE_REPARSE_POINT
        ):
            raise RuntimeError(f"Refusing linked machine path: {candidate}")
        if not (stat.S_ISREG(info.st_mode) or stat.S_ISDIR(info.st_mode)):
            raise RuntimeError(f"Not a regular machine path: {candidate}")
        # Hard links are allowed: uv links installed packages from its cache, and a link shares
        # its target's ACL, which validate() checks.


def validate(path: Path, *, required: bool = False) -> None:
    root = system_cross_os.windows_program_files_dir()
    if not path.is_absolute() or not path.is_relative_to(root):
        raise RuntimeError(f"Install shared Windows runtimes under {root}: {path}")
    reject_links(path)
    if required and not path.exists():
        raise RuntimeError(f"Shared machine path is missing: {path}")
    paths = [p for p in (path, *path.parents) if p.is_relative_to(root) and p.exists()]
    powershell = system_cross_os.windows_system32_dir() / "WindowsPowerShell/v1.0/powershell.exe"
    result = subprocess_cross_os.run(
        [str(powershell), "-NoProfile", "-NonInteractive", "-Command", _CHECK_ACLS],
        env={**os.environ, "PSModulePath": str(powershell.parent / "Modules")},
        input=json.dumps([str(p) for p in paths]),
        text=True,
        capture_output=True,
        timeout=30,
        check=False,
    )
    if result.returncode:
        raise PermissionError(f"Unsafe shared Windows path: {path}. {result.stderr.strip()}")


def validate_tree(root: Path) -> None:
    reject_links(root)
    if not root.exists():
        return
    for path in root.rglob("*"):
        reject_links(path)


def _ace_allows_untrusted_write(ace_type: int, ace_flags: int, mask: int, sid: str | None) -> bool:
    """True when an effective DACL ACE grants write-like rights to a non-admin SID (or is unknown)."""
    if ace_flags & _INHERIT_ONLY_ACE:
        return False
    if ace_type in (_ACCESS_DENIED_ACE_TYPE, _ACCESS_DENIED_OBJECT_ACE_TYPE):
        return False
    if ace_type == _ACCESS_ALLOWED_ACE_TYPE:
        return bool(mask & _WRITE_RIGHTS_MASK) and sid not in _TRUSTED_SIDS
    # Fail closed on unrecognized allow ACE types (object/callback ACEs).
    return True


def _path_is_admin_owned_win32(path: Path) -> bool:
    """Verify via Win32 GetNamedSecurityInfoW that ``path`` is admin-owned and not user-writable."""
    if sys.platform != "win32":
        return False
    import ctypes
    from ctypes import wintypes

    class _AclSizeInformation(ctypes.Structure):
        _fields_ = (
            ("AceCount", wintypes.DWORD),
            ("AclBytesInUse", wintypes.DWORD),
            ("AclBytesFree", wintypes.DWORD),
        )

    class _AceHeader(ctypes.Structure):
        _fields_ = (
            ("AceType", wintypes.BYTE),
            ("AceFlags", wintypes.BYTE),
            ("AceSize", wintypes.WORD),
        )

    class _AccessAllowedAce(ctypes.Structure):
        _fields_ = (
            ("Header", _AceHeader),
            ("Mask", wintypes.DWORD),
            ("SidStart", wintypes.DWORD),
        )

    advapi32 = ctypes.WinDLL("advapi32", use_last_error=True)
    kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
    advapi32.GetNamedSecurityInfoW.argtypes = (
        wintypes.LPCWSTR,
        wintypes.DWORD,
        wintypes.DWORD,
        ctypes.POINTER(ctypes.c_void_p),
        ctypes.POINTER(ctypes.c_void_p),
        ctypes.POINTER(ctypes.c_void_p),
        ctypes.POINTER(ctypes.c_void_p),
        ctypes.POINTER(ctypes.c_void_p),
    )
    advapi32.GetNamedSecurityInfoW.restype = wintypes.DWORD
    advapi32.ConvertSidToStringSidW.argtypes = (ctypes.c_void_p, ctypes.POINTER(ctypes.c_void_p))
    advapi32.ConvertSidToStringSidW.restype = wintypes.BOOL
    advapi32.GetAclInformation.argtypes = (
        ctypes.c_void_p,
        ctypes.c_void_p,
        wintypes.DWORD,
        wintypes.DWORD,
    )
    advapi32.GetAclInformation.restype = wintypes.BOOL
    advapi32.GetAce.argtypes = (ctypes.c_void_p, wintypes.DWORD, ctypes.POINTER(ctypes.c_void_p))
    advapi32.GetAce.restype = wintypes.BOOL
    kernel32.LocalFree.argtypes = (ctypes.c_void_p,)
    kernel32.LocalFree.restype = ctypes.c_void_p

    def _sid_to_str(sid_ptr: int) -> str | None:
        if not sid_ptr:
            return None
        str_ptr = ctypes.c_void_p()
        if not advapi32.ConvertSidToStringSidW(sid_ptr, ctypes.byref(str_ptr)) or not str_ptr.value:
            return None
        try:
            return ctypes.wstring_at(str_ptr.value)
        finally:
            kernel32.LocalFree(str_ptr)

    owner_sid = ctypes.c_void_p()
    dacl = ctypes.c_void_p()
    sd = ctypes.c_void_p()
    status = advapi32.GetNamedSecurityInfoW(
        str(path),
        _SE_FILE_OBJECT,
        _OWNER_SECURITY_INFORMATION | _DACL_SECURITY_INFORMATION,
        ctypes.byref(owner_sid),
        None,
        ctypes.byref(dacl),
        None,
        ctypes.byref(sd),
    )
    if status != 0 or not sd.value:
        return False
    try:
        owner = _sid_to_str(owner_sid.value or 0)
        if owner not in _TRUSTED_SIDS:
            return False
        # A NULL DACL grants Everyone full control.
        if not dacl.value:
            return False
        size_info = _AclSizeInformation()
        if not advapi32.GetAclInformation(
            dacl,
            ctypes.byref(size_info),
            ctypes.sizeof(size_info),
            _ACL_SIZE_INFORMATION_CLASS,
        ):
            return False
        for index in range(size_info.AceCount):
            ace_ptr = ctypes.c_void_p()
            if not advapi32.GetAce(dacl, index, ctypes.byref(ace_ptr)) or not ace_ptr.value:
                return False
            header = _AceHeader.from_address(ace_ptr.value)
            if header.AceType == _ACCESS_ALLOWED_ACE_TYPE:
                ace = _AccessAllowedAce.from_address(ace_ptr.value)
                sid = _sid_to_str(ace_ptr.value + _AccessAllowedAce.SidStart.offset)
                if _ace_allows_untrusted_write(header.AceType, header.AceFlags, ace.Mask, sid):
                    return False
            elif _ace_allows_untrusted_write(header.AceType, header.AceFlags, 0, None):
                return False
        return True
    finally:
        kernel32.LocalFree(sd)


def is_admin_owned(path: Path) -> bool:
    """Whether ``path`` (and its parent folder) are unlinked, admin-owned, and non-user-writable.

    Used on the hot path (such as reading the published-agent-config marker on every CLI startup),
    so it queries Win32 security descriptors directly instead of spawning PowerShell.
    """
    if sys.platform != "win32":
        return False
    try:
        reject_links(path)
        return _path_is_admin_owned_win32(path) and _path_is_admin_owned_win32(path.parent)
    except (RuntimeError, OSError, ValueError):
        return False
