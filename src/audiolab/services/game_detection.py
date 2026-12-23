"""Match game rules to the focused window and running processes.

Detection has two layers:

* **Focus** — the active window (KWin/X11/XWayland via ``xprop``, ``kdotool`` for
  KDE Wayland, or the Win32 foreground window) resolves to a PID and/or window
  class/title. A game owning the focused window wins over everything else.
* **Processes** — ``/proc`` on Linux (comm, cmdline, parent and Steam environment
  IDs) or a Toolhelp snapshot on Windows, used for identity and as the fallback
  when focus information is unavailable or the game is only in the background.

The legacy ``game_executable`` profile matching helpers are kept for
un-migrated profiles and older callers.
"""
from __future__ import annotations

import ctypes
from ctypes import wintypes
from dataclasses import dataclass
import ntpath
import os
from pathlib import Path
import re
import shutil
import subprocess

from audiolab.models.profile import EqualizerProfile


def normalize_executable_name(value: str) -> str:
    name = ntpath.basename(value.strip().replace("/", "\\")).casefold()
    if name and not name.endswith(".exe"):
        name += ".exe"
    return name


def normalize_process_names(values) -> set[str]:
    return {normalized for value in values
            if (normalized := normalize_executable_name(value))}


def _linux_process_names() -> set[str]:
    """Read process names from /proc (comm and argv[0] basenames)."""
    proc = Path("/proc")
    if not proc.is_dir():
        raise RuntimeError("Automatic game detection is not available on this platform")
    names: set[str] = set()
    for entry in proc.iterdir():
        if not entry.name.isdigit():
            continue
        try:
            comm = (entry / "comm").read_text(encoding="utf-8", errors="replace").strip()
        except OSError:
            continue
        if comm:
            names.add(normalize_executable_name(comm))
        try:
            argv = (entry / "cmdline").read_bytes().split(b"\0")
        except OSError:
            continue
        for part in argv[:2]:
            if not part:
                continue
            base = os.path.basename(part.decode("utf-8", "replace"))
            if base:
                names.add(normalize_executable_name(base))
    return names


def running_process_names() -> set[str]:
    """Read process image names (Windows Tool Help APIs, or /proc on Linux), without a subprocess."""
    if os.name != "nt":
        return _linux_process_names()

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


# ---------------------------------------------------------------------------
# Rich process snapshots

@dataclass(frozen=True)
class RunningProcess:
    pid: int
    ppid: int = 0
    comm: str = ""
    cmdline: tuple[str, ...] = ()
    exe_names: frozenset[str] = frozenset()
    steam_appids: frozenset[str] = frozenset()
    native_wine: bool = False


@dataclass(frozen=True)
class FocusedWindow:
    pid: int | None = None
    wm_class: str = ""
    title: str = ""


@dataclass(frozen=True)
class GameDetection:
    focused_rule: object | None = None
    background_rule: object | None = None
    focused_pid: int | None = None

    @property
    def rule(self):
        return self.focused_rule or self.background_rule

    @property
    def focused(self) -> bool:
        return self.focused_rule is not None


def _extract_pid_names_and_appids(pid: int, comm: str, argv: list[str],
                                  environ: bytes) -> tuple[set[str], set[str], bool]:
    exe_names: set[str] = set()
    if comm:
        exe_names.add(normalize_executable_name(comm))
    wine_env = False
    steam_ids: set[str] = set()
    for index, token in enumerate(argv):
        if not token:
            continue
        cleaned = token.strip().strip('"').strip("'")
        if not cleaned:
            continue
        lowered = cleaned.casefold()
        if lowered in ("wine", "wine64", "wine64-preloader", "wineserver", "proton"):
            wine_env = True
        base = ntpath.basename(cleaned.replace("/", "\\"))
        if base.casefold().endswith(".exe"):
            exe_names.add(normalize_executable_name(base))
        elif index == 0:
            # Native Linux executable / script name.
            unix_base = os.path.basename(cleaned)
            if unix_base and not unix_base.startswith("-"):
                exe_names.add(normalize_executable_name(unix_base))
        # Steam launch argument: `steam -applaunch 1172470`
        if lowered in ("-applaunch", "--applaunch") and index + 1 < len(argv):
            candidate = argv[index + 1].strip()
            if candidate.isdigit():
                steam_ids.add(candidate)
        match = re.search(r"steam_app_(\d+)", lowered)
        if match:
            steam_ids.add(match.group(1))
        if "steamapps/common/" in lowered.replace("\\", "/"):
            wine_env = True
    for line in environ.split(b"\0") if environ else ():
        if b"=" not in line:
            continue
        key, _, value = line.partition(b"=")
        key_text = key.decode("utf-8", "replace")
        if key_text in ("SteamAppId", "SteamGameId", "SteamOverlayGameId"):
            value_text = value.decode("utf-8", "replace").strip()
            if value_text.isdigit() and value_text != "0":
                steam_ids.add(value_text)
        elif key_text in ("WINEPREFIX", "STEAM_COMPAT_DATA_PATH"):
            wine_env = True
    return exe_names, steam_ids, wine_env


def _linux_running_processes() -> list[RunningProcess]:
    proc = Path("/proc")
    if not proc.is_dir():
        return []
    processes: list[RunningProcess] = []
    for entry in proc.iterdir():
        if not entry.name.isdigit():
            continue
        try:
            pid = int(entry.name)
        except ValueError:
            continue
        try:
            comm = (entry / "comm").read_text(encoding="utf-8", errors="replace").strip()
        except OSError:
            comm = ""
        try:
            raw_cmdline = (entry / "cmdline").read_bytes()
        except OSError:
            raw_cmdline = b""
        argv = [part.decode("utf-8", "replace") for part in raw_cmdline.split(b"\0") if part]
        if not argv and not comm:
            continue
        ppid = 0
        try:
            stat = (entry / "stat").read_text(encoding="utf-8", errors="replace")
            close = stat.rfind(")")
            fields = stat[close + 2:].split() if close >= 0 else []
            if len(fields) > 1 and fields[1].isdigit():
                ppid = int(fields[1])
        except OSError:
            pass
        try:
            environ = (entry / "environ").read_bytes()[:65536]
        except OSError:
            environ = b""
        exe_names, steam_ids, wine_env = _extract_pid_names_and_appids(pid, comm, argv, environ)
        if not exe_names and not steam_ids:
            continue
        processes.append(RunningProcess(
            pid=pid,
            ppid=ppid,
            comm=comm,
            cmdline=tuple(argv[:12]),
            exe_names=frozenset(exe_names),
            steam_appids=frozenset(steam_ids),
            native_wine=wine_env,
        ))
    return processes


def _windows_running_processes() -> list[RunningProcess]:
    from ctypes import wintypes  # noqa: F401  (used inside the class below)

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
        return []
    processes: list[RunningProcess] = []
    try:
        entry = ProcessEntry32W()
        entry.dwSize = ctypes.sizeof(entry)
        if not kernel32.Process32FirstW(snapshot, ctypes.byref(entry)):
            return []
        while True:
            name = normalize_executable_name(entry.szExeFile)
            if name:
                processes.append(RunningProcess(
                    pid=int(entry.th32ProcessID),
                    ppid=int(entry.th32ParentProcessID),
                    comm=str(entry.szExeFile),
                    exe_names=frozenset({name}),
                ))
            if not kernel32.Process32NextW(snapshot, ctypes.byref(entry)):
                break
    finally:
        kernel32.CloseHandle(snapshot)
    return processes


def scan_running_processes() -> list[RunningProcess]:
    """Return running processes with names, parent PIDs and Steam IDs where available."""
    if os.name == "nt":
        return _windows_running_processes()
    return _linux_running_processes()


# ---------------------------------------------------------------------------
# Focused window

def _run_tool(arguments: list[str], timeout: float = 1.0) -> str:
    try:
        completed = subprocess.run(arguments, capture_output=True, text=True,
                                   timeout=timeout, check=False)
    except (OSError, subprocess.TimeoutExpired):
        return ""
    return completed.stdout or ""


def _xprop_focus() -> FocusedWindow | None:
    if not os.environ.get("DISPLAY"):
        return None
    xprop = shutil.which("xprop")
    if not xprop:
        return None
    root = _run_tool([xprop, "-root", "_NET_ACTIVE_WINDOW"])
    match = re.search(r"window id #\s*(0x[0-9a-fA-F]+)", root)
    if not match:
        return None
    window = match.group(1)
    if window.casefold() == "0x0":
        return None
    info = _run_tool([xprop, "-id", window, "_NET_WM_PID", "WM_CLASS", "_NET_WM_NAME"])
    if not info.strip():
        return None
    pid = None
    pid_match = re.search(r"_NET_WM_PID\(CARDINAL\)\s*=\s*(\d+)", info)
    if pid_match:
        pid = int(pid_match.group(1))
    classes = re.findall(r'"([^"]*)"', info.split("WM_CLASS", 1)[1].splitlines()[0]) if "WM_CLASS" in info else []
    title_match = re.search(r'_NET_WM_NAME\([^)]*\)\s*=\s*"((?:[^"\\]|\\.)*)"', info)
    title = title_match.group(1) if title_match else ""
    return FocusedWindow(pid=pid, wm_class=" ".join(c for c in classes if c), title=title)


def _kdotool_focus() -> FocusedWindow | None:
    kdotool = shutil.which("kdotool")
    if not kdotool:
        return None
    window = _run_tool([kdotool, "getactivewindow"]).strip()
    if not window:
        return None
    pid_text = _run_tool([kdotool, "getwindowpid", window]).strip()
    title = _run_tool([kdotool, "getwindowname", window]).strip()
    wm_class = _run_tool([kdotool, "getwindowclassname", window]).strip()
    pid = int(pid_text) if pid_text.isdigit() else None
    if pid is None and not title and not wm_class:
        return None
    return FocusedWindow(pid=pid, wm_class=wm_class, title=title)


def _windows_focus() -> FocusedWindow | None:
    from ctypes import wintypes

    user32 = ctypes.WinDLL("user32", use_last_error=True)
    kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
    user32.GetForegroundWindow.restype = wintypes.HWND
    hwnd = user32.GetForegroundWindow()
    if not hwnd:
        return None
    pid = wintypes.DWORD(0)
    user32.GetWindowThreadProcessId(hwnd, ctypes.byref(pid))
    title_buffer = ctypes.create_unicode_buffer(512)
    user32.GetWindowTextW(hwnd, title_buffer, 512)
    class_buffer = ctypes.create_unicode_buffer(256)
    user32.GetClassNameW(hwnd, class_buffer, 256)
    window_pid = int(pid.value) if pid.value else None
    wm_class = class_buffer.value
    if window_pid is not None:
        # Resolve the Win32 process image for PID-based rule matching.
        process_handle = kernel32.OpenProcess(0x1000, False, window_pid)
        if process_handle:
            try:
                image = ctypes.create_unicode_buffer(1024)
                size = wintypes.DWORD(1024)
                if kernel32.QueryFullProcessImageNameW(process_handle, 0, image, ctypes.byref(size)):
                    wm_class = (wm_class + " " + os.path.basename(image.value)).strip()
            finally:
                kernel32.CloseHandle(process_handle)
    return FocusedWindow(pid=window_pid, wm_class=wm_class, title=title_buffer.value)


def get_focused_window() -> FocusedWindow | None:
    """Return the active window's PID/class/title, or ``None`` if unavailable."""
    try:
        if os.name == "nt":
            return _windows_focus()
        try:
            from audiolab.services.focus_bridge import get_latest_focus
            payload = get_latest_focus()
        except Exception:
            payload = None
        if payload is not None:
            pid = int(payload.get("pid") or 0)
            wm_class = str(payload.get("wm_class") or "")
            title = str(payload.get("title") or "")
            if pid <= 0 and not wm_class and not title:
                return None
            return FocusedWindow(pid=pid if pid > 0 else None,
                                 wm_class=wm_class, title=title)
        focus = _xprop_focus()
        if focus is not None and (focus.pid is not None or focus.wm_class or focus.title):
            return focus
        return _kdotool_focus()
    except Exception:
        return None


# ---------------------------------------------------------------------------
# Rule matching

def _normalize_rule_exe(value: str) -> str:
    return normalize_executable_name(str(value or ""))


def process_matches_rule(rule, process: RunningProcess) -> bool:
    if rule.executables:
        wanted = {_normalize_rule_exe(exe) for exe in rule.executables if exe}
        if wanted and process.exe_names & wanted:
            return True
    if rule.steam_appids:
        wanted_ids = {str(appid) for appid in rule.steam_appids}
        if process.steam_appids & wanted_ids:
            return True
    return False


def _wm_class_matches(wm_class: str, wanted: str) -> bool:
    """Match a WM class token exactly (never as a substring of a longer class).

    Window classes can contain several tokens (xprop joins both WM_CLASS
    strings, and Windows focus appends the exe name). Matching whole tokens
    keeps ``steam_app_20`` (Team Fortress Classic) from matching
    ``steam_app_2050650`` (Resident Evil 4).
    """
    wanted = str(wanted or "").casefold().strip()
    if not wanted:
        return False
    haystack = str(wm_class or "").casefold().strip()
    if not haystack:
        return False
    tokens = {token for token in re.split(r'[\s,"]+', haystack) if token}
    return wanted == haystack or wanted in tokens


def focus_matches_rule(rule, focus: FocusedWindow | None) -> bool:
    if focus is None:
        return False
    if rule.wm_classes and focus.wm_class:
        if any(_wm_class_matches(focus.wm_class, cls) for cls in rule.wm_classes if cls):
            return True
    if rule.title_patterns and focus.title:
        for pattern in rule.title_patterns:
            if not pattern:
                continue
            try:
                if re.search(pattern, focus.title, flags=re.IGNORECASE):
                    return True
            except re.error:
                continue
    return False


def detect_game(rules, processes: list[RunningProcess] | None = None,
                focus: FocusedWindow | None = None) -> GameDetection:
    """Return the focused game rule (if any) and the best background rule."""
    rules = [r for r in (rules or []) if getattr(r, "has_matchers", lambda: True)()]
    if not rules:
        return GameDetection()
    if processes is None:
        processes = scan_running_processes()
    by_pid = {p.pid: p for p in processes}
    focused_rule = None
    focused_pid = None

    if focus is not None:
        focused_process = by_pid.get(focus.pid) if focus.pid is not None else None
        for rule in rules:
            if focused_process is not None and process_matches_rule(rule, focused_process):
                focused_rule = rule
                focused_pid = focused_process.pid
                break
            if focus_matches_rule(rule, focus):
                focused_rule = rule
                focused_pid = focus.pid
                break
    background_rule = None
    for rule in rules:
        if any(process_matches_rule(rule, process) for process in processes):
            background_rule = rule
            break
    return GameDetection(focused_rule=focused_rule,
                         background_rule=background_rule,
                         focused_pid=focused_pid)


# ---------------------------------------------------------------------------
# Legacy profile matching (kept for un-migrated profiles)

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
