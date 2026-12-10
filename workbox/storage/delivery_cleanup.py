"""Release a committed working copy only after a lossless NTFS archive readback."""

import ctypes
import os
from ctypes import wintypes

from workbox.storage.native_files import ZipLease, _api, _windows_path, hash_stream, identity, plain_path


def _compress_once(path):
    attributes = getattr(path.stat(), "st_file_attributes", None)
    if attributes is None:
        raise OSError("Windows file compression is not available")
    if attributes & 0x800:
        return
    api = _api()
    handle = api.CreateFileW(_windows_path(path), 0xC0000000, 1, None, 3, 0x00200000, None)
    if handle == ctypes.c_void_p(-1).value:
        raise ctypes.WinError(ctypes.get_last_error())
    try:
        control = api.DeviceIoControl
        control.argtypes = [wintypes.HANDLE, wintypes.DWORD, ctypes.c_void_p, wintypes.DWORD,
                            ctypes.c_void_p, wintypes.DWORD, ctypes.POINTER(wintypes.DWORD), ctypes.c_void_p]
        compression, written = ctypes.c_ushort(1), wintypes.DWORD()
        if not control(handle, 0x9C040, ctypes.byref(compression), 2, None, 0, ctypes.byref(written), None):
            raise ctypes.WinError(ctypes.get_last_error())
    finally:
        api.CloseHandle(handle)


def release_verified_working_copy(source, archived, expected_identity, row, *, commit_removal=None):
    """Caller supplies registered, disjoint roots and a committed immutable manifest row."""
    try:
        source, archived = plain_path(source), plain_path(archived)
        if not source.exists():
            return "absent"
        if source.samefile(archived) or archived.stat().st_nlink != 1 or row.get("streams"):
            return "retained"
        _compress_once(archived)
        with ZipLease(archived, movable=False) as backup, ZipLease(source) as working:
            original, saved = os.fstat(working.stream.fileno()), os.fstat(backup.stream.fileno())
            if (identity(original) != expected_identity or original.st_nlink != 1 or saved.st_nlink != 1
                    or not getattr(archived.stat(), "st_file_attributes", 0) & 0x800
                    or backup.named_stream_names() or working.named_stream_names()):
                return "retained"
            expected = row["sha256"], row["size"]
            if hash_stream(backup.stream) != expected or hash_stream(working.stream) != expected:
                return "retained"
            def remove_checked():
                if (identity(source.stat()) != expected_identity or identity(os.fstat(working.stream.fileno())) != expected_identity
                        or identity(archived.stat()) != identity(saved)):
                    raise ValueError("Material identity changed before releasing working copy")
                working.remove_after_verified_commit()
            if commit_removal is not None:
                if not commit_removal(remove_checked):
                    return "retained"
            else:
                remove_checked()
        return "released"
    except (OSError, ValueError, RuntimeError):
        return "retained"
