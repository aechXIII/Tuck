"""Tell whether a video changed from what the file system records, without reading it.

NTFS and ReFS give every file a change journal number (USN) that moves on every write, and a
change time; Linux's main file systems keep a change time that only the kernel sets. Either,
with the file's identity, size and modification time, tells an edit that kept the size and
time apart from an untouched file in microseconds, where hashing a long recording takes
seconds. Drives without such a record (FAT, exFAT, network shares) get None, and Tuck reads
the whole file instead.
"""

from __future__ import annotations

import hashlib
import os
import sys
import time
from pathlib import Path

RECORD_PREFIX = "file:"
# a change time this close to now could still be shared by a write that comes next (Linux
# keeps it in coarse clock ticks, or whole seconds on old ext4), so such a file is read whole
RECENT_NS = 2_000_000_000

# file systems whose change time moves on every write (statfs f_type)
_LINUX_FILE_SYSTEMS = frozenset(
    {
        0xEF53,  # ext2, ext3, ext4
        0x9123683E,  # btrfs
        0x58465342,  # xfs
        0xF2F52010,  # f2fs
        0xCA451A4E,  # bcachefs
        0x2FC12FC1,  # zfs
        0x01021994,  # tmpfs
    }
)


def change_signature(path: Path) -> str | None:
    """`file:` and a hash of what the file system changes on every write, or None without one."""
    record = _windows_record(path) if sys.platform == "win32" else _linux_record(path)
    if record is None:
        return None
    return RECORD_PREFIX + hashlib.sha256(repr(record).encode()).hexdigest()


def _recent(change_ns: int) -> bool:
    return time.time_ns() - change_ns < RECENT_NS


def _linux_record(path: Path) -> tuple[int, ...] | None:
    if not sys.platform.startswith("linux") or _linux_file_system(path) not in _LINUX_FILE_SYSTEMS:
        return None
    stat = path.stat()
    if _recent(stat.st_ctime_ns):
        return None
    return (stat.st_dev, stat.st_ino, stat.st_size, stat.st_mtime_ns, stat.st_ctime_ns)


def _linux_file_system(path: Path) -> int | None:
    import ctypes

    libc = ctypes.CDLL(None, use_errno=True)
    # struct statfs starts with f_type as a long; the rest only needs room
    buffer = ctypes.create_string_buffer(256)
    if libc.statfs(os.fsencode(path), buffer) != 0:
        return None
    return ctypes.c_long.from_buffer(buffer).value & 0xFFFFFFFF


def _windows_record(path: Path) -> tuple[int, ...] | None:
    if sys.platform != "win32":
        return None
    import ctypes
    from ctypes import wintypes

    kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
    kernel32.CreateFileW.restype = wintypes.HANDLE
    kernel32.CreateFileW.argtypes = [
        wintypes.LPCWSTR,
        wintypes.DWORD,
        wintypes.DWORD,
        ctypes.c_void_p,
        wintypes.DWORD,
        wintypes.DWORD,
        wintypes.HANDLE,
    ]
    generic_read, share_read, share_delete, open_existing = 0x80000000, 0x1, 0x4, 3
    sharing_violation = 32
    # reading with others allowed only to read: a program still writing the file (a recording
    # in progress) makes this fail, so a write can't hide in a change record left half updated
    handle = kernel32.CreateFileW(
        str(path), generic_read, share_read | share_delete, None, open_existing, 0, None
    )
    if handle == wintypes.HANDLE(-1).value:
        error = ctypes.get_last_error()
        if error == sharing_violation:
            return None
        raise ctypes.WinError(error)
    try:

        class BasicInfo(ctypes.Structure):
            _fields_ = [
                ("creation", ctypes.c_int64),
                ("access", ctypes.c_int64),
                ("write", ctypes.c_int64),
                ("change", ctypes.c_int64),
                ("attributes", wintypes.DWORD),
            ]

        class StandardInfo(ctypes.Structure):
            _fields_ = [
                ("allocation", ctypes.c_int64),
                ("size", ctypes.c_int64),
                ("links", wintypes.DWORD),
                ("delete_pending", ctypes.c_ubyte),
                ("directory", ctypes.c_ubyte),
            ]

        class IdInfo(ctypes.Structure):
            _fields_ = [("volume", ctypes.c_uint64), ("file", ctypes.c_ubyte * 16)]

        basic, standard, ids = BasicInfo(), StandardInfo(), IdInfo()
        for kind, info in ((0, basic), (1, standard), (18, ids)):
            if not kernel32.GetFileInformationByHandleEx(
                handle, kind, ctypes.byref(info), ctypes.sizeof(info)
            ):
                return None
        # versions 2 to 3 of the record; 3 holds the 128-bit file numbers of ReFS
        request = (wintypes.WORD * 2)(2, 3)
        record = (ctypes.c_ubyte * 1024)()
        returned = wintypes.DWORD()
        fsctl_read_file_usn_data = 0x000900EB
        if not kernel32.DeviceIoControl(
            handle,
            fsctl_read_file_usn_data,
            request,
            ctypes.sizeof(request),
            record,
            ctypes.sizeof(record),
            ctypes.byref(returned),
            None,
        ):
            return None
        major = int.from_bytes(bytes(record[4:6]), "little")
        offset = {2: 24, 3: 40}.get(major)
        if offset is None:
            return None
        usn = int.from_bytes(bytes(record[offset : offset + 8]), "little", signed=True)
        # 0 means the volume keeps no change journal, so nothing moves the number on a write
        if usn <= 0:
            return None
        # FILETIME counts 100 ns steps from 1601; the clock comparison needs Unix time
        change_ns = (basic.change - 116_444_736_000_000_000) * 100
        if _recent(change_ns) or standard.directory:
            return None
        return (
            ids.volume,
            int.from_bytes(bytes(ids.file), "little"),
            standard.size,
            basic.write,
            basic.change,
            usn,
        )
    finally:
        kernel32.CloseHandle(handle)
