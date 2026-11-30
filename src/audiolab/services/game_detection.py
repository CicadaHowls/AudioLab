"""Match saved game profiles to running Windows process names."""
import ctypes
import ntpath
import os
from ctypes import wintypes
from audiolab.models.profile import EqualizerProfile


def normalize_executable_name(value: str) -> str:
    name = ntpath.basename(value.strip()).casefold()
    if name and not name.endswith(".exe"):
        name += ".exe"
    return name


def normalize_process_names(values) -> set[str]:
    return {normalized for value in values
            if (normalized := normalize_executable_name(value))}


def running_process_names() -> set[str]:
    """Read process image names using Windows Tool Help APIs, without a subprocess."""
    if os.name != "nt":
        raise RuntimeError("Automatic game detection is available on Windows only")

    class ProcessEntry32W(ctypes.Structure):
        _fields_ = [
            ("dwSize", wintypes.DWORD),
            ("cntUsage", wintypes.DWORD),
            ("th32ProcessID", wintypes.DWORD),
            ("th32DefaultHeapID", ctypes.c_size_t),
            ("th32ModuleID", wintypes.DWORD),
            ("cntThreads", wintypes.DWORD),
            ("th32ParentProcessID", wintypes.DWORD),
            ("pcPriClassBase", wintypes.LONG),
            ("dwFlags", wintypes.DWORD),
            ("szExeFile", wintypes.WCHAR * 260),
        ]

    kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
    kernel32.CreateToolhelp32Snapshot.argtypes = (wintypes.DWORD, wintypes.DWORD)
    kernel32.CreateToolhelp32Snapshot.restype = wintypes.HANDLE
    kernel32.Process32FirstW.argtypes = (wintypes.HANDLE, ctypes.POINTER(ProcessEntry32W))
    kernel32.Process32FirstW.restype = wintypes.BOOL
    kernel32.Process32NextW.argtypes = (wintypes.HANDLE, ctypes.POINTER(ProcessEntry32W))
    kernel32.Process32NextW.restype = wintypes.BOOL
    kernel32.CloseHandle.argtypes = (wintypes.HANDLE,)
    kernel32.CloseHandle.restype = wintypes.BOOL

    snapshot = kernel32.CreateToolhelp32Snapshot(0x00000002, 0)
    if snapshot == ctypes.c_void_p(-1).value:
        error = ctypes.get_last_error()
        raise OSError(error, ctypes.FormatError(error))
    names = set()
    try:
        entry = ProcessEntry32W()
        entry.dwSize = ctypes.sizeof(entry)
        if not kernel32.Process32FirstW(snapshot, ctypes.byref(entry)):
            error = ctypes.get_last_error()
            raise OSError(error, ctypes.FormatError(error))
        while True:
            name = normalize_executable_name(entry.szExeFile)
            if name:
                names.add(name)
            if not kernel32.Process32NextW(snapshot, ctypes.byref(entry)):
                break
    finally:
        kernel32.CloseHandle(snapshot)
    return names


def find_running_game_profile(
    profiles: list[EqualizerProfile], process_names: set[str], device_id: str | None = None
) -> EqualizerProfile | None:
    active_names = {normalize_executable_name(name) for name in process_names}
    for profile in profiles:
        if device_id is not None and profile.device_id != device_id:
            continue
        expected = normalize_executable_name(profile.game_executable)
        if profile.source == "game_template" and expected and expected in active_names:
            return profile
    return None
