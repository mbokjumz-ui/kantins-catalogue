"""Win32 drive discovery and catalog path validation."""
import ctypes
import os
import stat
from ctypes import wintypes
from pathlib import Path

kernel = ctypes.WinDLL("kernel32", use_last_error=True)


def bind(name, result, *arguments):
    function = getattr(kernel, name)
    function.restype = result
    function.argtypes = arguments
    return function


drive_strings = bind("GetLogicalDriveStringsW", wintypes.DWORD, wintypes.DWORD, wintypes.LPWSTR)
drive_type = bind("GetDriveTypeW", wintypes.UINT, wintypes.LPCWSTR)
volume_path = bind("GetVolumePathNameW", wintypes.BOOL, wintypes.LPCWSTR, wintypes.LPWSTR, wintypes.DWORD)
volume_info = bind("GetVolumeInformationW", wintypes.BOOL, wintypes.LPCWSTR, wintypes.LPWSTR,
                   wintypes.DWORD, ctypes.POINTER(wintypes.DWORD), ctypes.POINTER(wintypes.DWORD),
                   ctypes.POINTER(wintypes.DWORD), wintypes.LPWSTR, wintypes.DWORD)
error_mode = bind("SetThreadErrorMode", wintypes.BOOL, wintypes.DWORD, ctypes.POINTER(wintypes.DWORD))
DRIVES = {2: "Lepasan", 3: "Lokal", 5: "CD/DVD", 6: "RAM"}
RESERVED_NAMES = {"CON", "PRN", "AUX", "NUL", "CONIN$", "CONOUT$"}
RESERVED_NAMES.update(f"{device}{digit}" for device in ("COM", "LPT") for digit in "123456789¹²³")


def volume_details(root):
    label, fmt = ctypes.create_unicode_buffer(261), ctypes.create_unicode_buffer(261)
    serial = wintypes.DWORD()
    previous = wintypes.DWORD()
    changed = error_mode(1, ctypes.byref(previous))  # Suppress native empty-drive dialogs.
    try:
        if not volume_info(root, label, len(label), ctypes.byref(serial), None, None, fmt, len(fmt)):
            raise ctypes.WinError(ctypes.get_last_error())
    finally:
        if changed:
            error_mode(previous.value, None)
    return label.value, fmt.value, serial.value


def mounted_volume(path):
    path = Path(path)
    if not path.is_absolute() or not path.drive or path.drive.startswith("\\\\"):
        raise OSError("Pilih lokasi pada drive Windows lokal atau media lepasan.")
    mount = ctypes.create_unicode_buffer(32768)
    if not volume_path(str(path), mount, len(mount)) or drive_type(mount.value) not in DRIVES:
        raise OSError("Volume lokal Windows tidak dapat dikenali.")
    _, fmt, serial = volume_details(mount.value)
    return os.path.normcase(mount.value), f"win32:{fmt}:{serial:08x}"


def drives():
    size = drive_strings(0, None)
    if not size:
        raise ctypes.WinError(ctypes.get_last_error())
    buffer = ctypes.create_unicode_buffer(size)
    count = drive_strings(size, buffer)
    if not count or count >= size:
        raise OSError("Daftar drive berubah. Coba muat ulang.")
    for root in buffer[:count].split("\0"):
        kind = drive_type(root) if root else 0
        if kind not in DRIVES:
            continue
        try:
            label, fmt, _ = volume_details(root)
        except OSError:
            yield root, DRIVES[kind], "", "", False
        else:
            yield root, DRIVES[kind], label, fmt, True


def is_reparse(info):
    return bool(info.st_file_attributes & stat.FILE_ATTRIBUTE_REPARSE_POINT)


def indexed_path(root, key):
    """Convert a portable BLOB key to a local path without Win32 name aliases."""
    path = root
    if not key:
        return path
    try:
        parts = key.decode("utf-8").split("/")
    except UnicodeDecodeError as error:
        raise OSError("Nama dari katalog tidak dapat digunakan di Windows.") from error
    for part in parts:
        stem = part.partition(".")[0].rstrip(" ").upper()
        if (not part or part.endswith((" ", ".")) or stem in RESERVED_NAMES
                or any(char in '<>:"\\|?*' or ord(char) < 32 for char in part)):
            raise OSError("Nama dari katalog tidak dapat digunakan di Windows.")
        path = path / part
    return path


def checked_path(root, key):
    target = indexed_path(root, key)
    path = root
    for part in target.relative_to(root).parts:
        path = path / part
        if is_reparse(path.lstat()):
            raise OSError("Titik reparse Windows dilewati.")
    return target
