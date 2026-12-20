"""Native Linux system-wide EQ backend built on PipeWire's filter-chain module.

AudioLab owns the profile/preset model and renders a validated profile into a
standalone PipeWire filter-chain configuration.  The engine runs as a normal
user process (no root daemon), publishes an ``Audio/Sink`` that applications
play into, and streams the processed audio to the sink that was the default
before AudioLab was applied.

The module is intentionally self-contained (standard library only) so it can be
used by the PySide6 UI, a headless CLI, or tests.
"""

from __future__ import annotations

import argparse
from datetime import datetime
import json
import math
import os
from pathlib import Path
import shutil
import signal
import subprocess
import sys
import time
from typing import Any

from audiolab.models.native_contract import NativeEngineConfig
from audiolab.models.profile import EqualizerProfile
from audiolab.services.storage import config_path

ENGINE_DESCRIPTION = "AudioLab Equalizer"
ENGINE_INPUT_NODE = "audiolab.eq_input"
ENGINE_OUTPUT_NODE = "audiolab.eq_output"
ENGINE_CONFIG_FILENAME = "audiolab-eq.conf"
ENGINE_STATE_FILENAME = "state.json"
ENGINE_LOG_FILENAME = "engine.log"
ENGINE_START_TIMEOUT = 5.0
ENGINE_STOP_TIMEOUT = 3.0


class PipeWireError(RuntimeError):
    """Raised when the PipeWire backend cannot apply, inspect, or stop safely."""


# Processes launched by this Python process.  Keeping the Popen objects lets us
# reap them instead of leaving zombies when the profile is replaced or bypassed.
_ENGINE_PROCESSES: dict[int, subprocess.Popen] = {}


def _state_dir() -> Path:
    # Reuse AudioLab's existing config root (%APPDATA%/AudioLab on Windows,
    # ~/.config/AudioLab elsewhere) so tests and portable profiles stay in one
    # place.  Linux still does not need anything under /etc.
    return config_path().parent / "pipewire"


def engine_config_path() -> Path:
    return _state_dir() / ENGINE_CONFIG_FILENAME


def engine_state_path() -> Path:
    return _state_dir() / ENGINE_STATE_FILENAME


def engine_log_path() -> Path:
    return _state_dir() / ENGINE_LOG_FILENAME


def _runtime_env() -> dict[str, str]:
    env = os.environ.copy()
    if not env.get("XDG_RUNTIME_DIR"):
        candidate = f"/run/user/{os.getuid()}"
        if os.path.isdir(candidate):
            env["XDG_RUNTIME_DIR"] = candidate
    return env


def _run_command(command: list[str], *, timeout: float = 10.0, check: bool = True) -> subprocess.CompletedProcess:
    try:
        result = subprocess.run(
            command,
            capture_output=True,
            text=True,
            timeout=timeout,
            env=_runtime_env(),
        )
    except FileNotFoundError as error:
        raise PipeWireError(f"{command[0]} is not installed") from error
    except subprocess.TimeoutExpired as error:
        raise PipeWireError(f"{' '.join(command)} timed out after {timeout:g}s") from error
    if check and result.returncode != 0:
        detail = (result.stderr or result.stdout).strip()
        if len(detail) > 400:
            detail = detail[-400:]
        raise PipeWireError(f"{' '.join(command)} failed ({result.returncode}): {detail}")
    return result


def pipewire_available() -> bool:
    """Return True when the tools needed to run and inspect the engine exist."""
    return all(shutil.which(tool) for tool in ("pipewire", "pw-dump", "wpctl"))


def _require_available() -> None:
    missing = [tool for tool in ("pipewire", "pw-dump", "wpctl") if not shutil.which(tool)]
    if missing:
        raise PipeWireError(
            "PipeWire backend unavailable; missing: " + ", ".join(missing)
        )


def _format_number(value: float) -> str:
    return f"{value:.9g}"


def render_filter_chain(
    profile: EqualizerProfile | NativeEngineConfig,
    *,
    target_sink: str | None = None,
) -> str:
    """Render a validated AudioLab profile as a standalone PipeWire config.

    The returned text is a complete config for ``pipewire -c <file>``.  It does
    not modify the user's PipeWire configuration directory.
    """
    config = profile if isinstance(profile, NativeEngineConfig) else NativeEngineConfig.from_profile(profile)
    active_bands = config.active_bands()
    preamp_linear = 10.0 ** (config.preamp_db / 20.0)
    profile_label = " ".join(str(config.profile_name).splitlines()).strip() or "Unnamed"

    nodes = [
        f"""                    {{
                        type = builtin
                        name = preamp
                        label = bq_raw
                        config = {{
                            coefficients = [
                                {{ rate = 48000 b0 = {_format_number(preamp_linear)} b1 = 0 b2 = 0 a0 = 1 a1 = 0 a2 = 0 }}
                            ]
                        }}
                    }}"""
    ]
    node_names = ["preamp"]
    for index, band in enumerate(active_bands, start=1):
        name = f"band_{index}"
        node_names.append(name)
        nodes.append(
            f"""                    {{
                        type = builtin
                        name = {name}
                        label = bq_peaking
                        control = {{ "Freq" = {_format_number(band.frequency_hz)} "Q" = {_format_number(band.q)} "Gain" = {_format_number(band.gain_db)} }}
                    }}"""
        )

    links = [
        f'                    {{ output = "{left}:Out" input = "{right}:In" }}'
        for left, right in zip(node_names, node_names[1:])
    ]
    links_block = ""
    if links:
        links_block = "                links = [\n" + "\n".join(links) + "\n                ]\n"

    playback_target = ""
    if target_sink:
        playback_target = f"\n                target.object    = {json.dumps(str(target_sink))}"

    return f"""# Generated by AudioLab's PipeWire backend. Do not edit; it is overwritten
# whenever a profile is applied or bypassed.
# Profile: {profile_label}
# Preamp: {_format_number(config.preamp_db)} dB
# Active peaking bands: {len(active_bands)}

context.properties = {{
    log.level = 2
}}

context.spa-libs = {{
    audio.convert.* = audioconvert/libspa-audioconvert
    support.*       = support/libspa-support
}}

context.modules = [
    {{ name = libpipewire-module-protocol-native }}
    {{ name = libpipewire-module-client-node }}
    {{ name = libpipewire-module-adapter }}
    {{ name = libpipewire-module-filter-chain
        args = {{
            node.description = {json.dumps(ENGINE_DESCRIPTION + " (" + profile_label + ")")}
            media.name       = {json.dumps(ENGINE_DESCRIPTION)}
            audio.channels   = 2
            audio.position   = [ FL FR ]
            filter.graph = {{
                nodes = [
{chr(10).join(nodes)}
                ]
{links_block}            }}
            capture.props = {{
                node.name        = {json.dumps(ENGINE_INPUT_NODE)}
                node.description = {json.dumps(ENGINE_DESCRIPTION)}
                media.class      = "Audio/Sink"
                audio.channels   = 2
                audio.position   = [ FL FR ]
            }}
            playback.props = {{
                node.name        = {json.dumps(ENGINE_OUTPUT_NODE)}
                node.description = {json.dumps(ENGINE_DESCRIPTION + " Output")}
                node.passive     = true{playback_target}
                audio.channels   = 2
                audio.position   = [ FL FR ]
            }}
        }}
    }}
]
"""


def make_flat_profile(profile: EqualizerProfile) -> EqualizerProfile:
    """Return a bypassed (flat, unity preamp) copy of a profile."""
    return EqualizerProfile(
        name=f"{profile.name} (bypass)",
        device_id=profile.device_id,
        preamp_db=0.0,
        source="pipewire_bypass",
        notes=profile.notes,
    )


# ---------------------------------------------------------------------------
# PipeWire object / metadata inspection
# ---------------------------------------------------------------------------


def _pw_dump() -> list[dict[str, Any]]:
    result = _run_command(["pw-dump"], timeout=15.0)
    try:
        data = json.loads(result.stdout)
    except json.JSONDecodeError as error:
        raise PipeWireError(f"could not parse pw-dump output: {error}") from error
    if not isinstance(data, list):
        raise PipeWireError("unexpected pw-dump output")
    return data


def _parse_metadata_value(raw: Any) -> Any:
    if isinstance(raw, str):
        try:
            return json.loads(raw)
        except json.JSONDecodeError:
            return raw
    return raw


def get_default_sink(dump: list[dict[str, Any]] | None = None) -> str | None:
    """Return the current default audio sink name from WirePlumber metadata."""
    dump = _pw_dump() if dump is None else dump
    for obj in dump:
        if obj.get("type") != "PipeWire:Interface:Metadata":
            continue
        props = obj.get("props") or (obj.get("info") or {}).get("props") or {}
        if props.get("metadata.name") != "default":
            continue
        for item in obj.get("metadata", []):
            if item.get("key") != "default.audio.sink":
                continue
            value = _parse_metadata_value(item.get("value"))
            if isinstance(value, dict):
                name = value.get("name")
                return str(name) if name else None
            if isinstance(value, str) and value:
                return value
    return None


def _node_entry(obj: dict[str, Any]) -> dict[str, Any] | None:
    if obj.get("type") != "PipeWire:Interface:Node":
        return None
    props = (obj.get("info") or {}).get("props") or {}
    name = props.get("node.name")
    if not name:
        return None
    return {
        "id": obj.get("id"),
        "name": name,
        "media_class": props.get("media.class"),
        "description": props.get("node.description") or props.get("media.name") or name,
        "client_id": props.get("client.id"),
    }


def _find_nodes(dump: list[dict[str, Any]], name: str, media_class: str | None = None) -> list[dict[str, Any]]:
    found: list[dict[str, Any]] = []
    for obj in dump:
        entry = _node_entry(obj)
        if entry is None or entry["name"] != name:
            continue
        if media_class is not None and entry["media_class"] != media_class:
            continue
        found.append(entry)
    return found


def _find_node(dump: list[dict[str, Any]], name: str, media_class: str | None = None) -> dict[str, Any] | None:
    nodes = _find_nodes(dump, name, media_class)
    return nodes[0] if nodes else None


def _find_sink_by_name(dump: list[dict[str, Any]], name: str) -> dict[str, Any] | None:
    return _find_node(dump, name, "Audio/Sink")


# ---------------------------------------------------------------------------
# State, process and default-sink management
# ---------------------------------------------------------------------------


def _atomic_write_text(path: Path, text: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    temp = path.with_name(f"{path.name}.{os.getpid()}.tmp")
    temp.write_text(text, encoding="utf-8")
    temp.replace(path)


def _load_state() -> dict[str, Any]:
    try:
        data = json.loads(engine_state_path().read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return {}
    return data if isinstance(data, dict) else {}


def _save_state(state: dict[str, Any]) -> None:
    _atomic_write_text(engine_state_path(), json.dumps(state, indent=2) + "\n")


def _clear_state() -> None:
    try:
        engine_state_path().unlink()
    except FileNotFoundError:
        pass


def _pid_alive(pid: int) -> bool:
    stat = Path(f"/proc/{pid}/stat")
    try:
        fields = stat.read_text(encoding="utf-8", errors="replace").rsplit(")", 1)[1].split()
        return bool(fields) and fields[0] != "Z"
    except (OSError, IndexError):
        pass
    try:
        os.kill(pid, 0)
    except ProcessLookupError:
        return False
    except PermissionError:
        return True
    return True


def _is_our_engine(pid: int, config_path_override: Path | None = None) -> bool:
    proc = _ENGINE_PROCESSES.get(pid)
    if proc is not None:
        return proc.poll() is None
    try:
        raw = Path(f"/proc/{pid}/cmdline").read_bytes()
    except OSError:
        return False
    args = [part.decode("utf-8", "replace") for part in raw.split(b"\0") if part]
    if not args or os.path.basename(args[0]) != "pipewire":
        return False
    expected = str(config_path_override or engine_config_path())
    return "-c" in args and expected in args


def _find_engine_pids(config_path_override: Path | None = None) -> list[int]:
    """Find AudioLab ``pipewire -c <config>`` processes, including orphans."""
    expected = str(config_path_override or engine_config_path())
    pids: list[int] = []
    proc_root = Path("/proc")
    try:
        entries = list(proc_root.iterdir())
    except OSError:
        return pids
    for entry in entries:
        if not entry.name.isdigit():
            continue
        pid = int(entry.name)
        if pid == os.getpid():
            continue
        try:
            raw = (entry / "cmdline").read_bytes()
        except OSError:
            continue
        args = [part.decode("utf-8", "replace") for part in raw.split(b"\0") if part]
        if (
            args
            and os.path.basename(args[0]) == "pipewire"
            and "-c" in args
            and expected in args
            and _pid_alive(pid)
        ):
            pids.append(pid)
    return pids


def _read_log_tail(path: Path, lines: int = 12) -> str:
    try:
        content = path.read_text(encoding="utf-8", errors="replace").splitlines()
    except OSError:
        return ""
    tail = "\n".join(content[-lines:]).strip()
    return f" Engine log:\n{tail}" if tail else ""


def _wait_for_nodes(proc: subprocess.Popen, log_path: Path, wait_seconds: float) -> list[dict[str, Any]]:
    deadline = time.monotonic() + wait_seconds
    last_error = ""
    while time.monotonic() < deadline:
        if proc.poll() is not None:
            raise PipeWireError(
                f"PipeWire engine exited early with code {proc.returncode}.{_read_log_tail(log_path)}"
            )
        try:
            dump = _pw_dump()
        except PipeWireError as error:
            last_error = str(error)
            time.sleep(0.1)
            continue
        if _find_node(dump, ENGINE_INPUT_NODE) and _find_node(dump, ENGINE_OUTPUT_NODE):
            return dump
        time.sleep(0.1)
    detail = f" Last inspection error: {last_error}." if last_error else ""
    raise PipeWireError(
        f"Timed out after {wait_seconds:g}s waiting for AudioLab PipeWire nodes.{detail}"
        f"{_read_log_tail(log_path)}"
    )


def _wait_for_default_sink(expected: str, wait_seconds: float) -> None:
    deadline = time.monotonic() + wait_seconds
    last_default: str | None = None
    while time.monotonic() < deadline:
        last_default = get_default_sink(_pw_dump())
        if last_default == expected:
            return
        time.sleep(0.1)
    raise PipeWireError(
        f"PipeWire default sink did not switch to {expected!r} (still {last_default!r})."
    )


def _set_default_sink(name: str, *, wait_seconds: float = 2.0) -> int:
    dump = _pw_dump()
    node = _find_sink_by_name(dump, name)
    if node is None or node.get("id") is None:
        raise PipeWireError(f"Audio sink {name!r} was not found in PipeWire.")
    _run_command(["wpctl", "set-default", str(node["id"])], timeout=10.0)
    _wait_for_default_sink(name, wait_seconds)
    return int(node["id"])


def _restore_default_sink(previous: str | None) -> bool:
    if not previous or previous == ENGINE_INPUT_NODE:
        return False
    try:
        _set_default_sink(previous, wait_seconds=2.0)
    except PipeWireError:
        return False
    return True


def _launch_engine(config_path: Path, log_path: Path, profile_name: str) -> subprocess.Popen:
    pipewire = shutil.which("pipewire")
    if not pipewire:
        raise PipeWireError("pipewire is not installed")
    config_path.parent.mkdir(parents=True, exist_ok=True)
    log_path.parent.mkdir(parents=True, exist_ok=True)
    log_file = open(log_path, "wb")
    try:
        log_file.write(
            f"# AudioLab PipeWire engine started {datetime.now().isoformat(timespec='seconds')}\n"
            f"# Profile: {profile_name}\n".encode("utf-8")
        )
        log_file.flush()
        proc = subprocess.Popen(
            [pipewire, "-c", str(config_path)],
            stdin=subprocess.DEVNULL,
            stdout=log_file,
            stderr=subprocess.STDOUT,
            start_new_session=True,
            close_fds=True,
            env=_runtime_env(),
        )
    finally:
        log_file.close()
    _ENGINE_PROCESSES[proc.pid] = proc
    return proc


def _abort_process(proc: subprocess.Popen, wait_seconds: float = ENGINE_STOP_TIMEOUT) -> None:
    _ENGINE_PROCESSES.pop(proc.pid, None)
    if proc.poll() is not None:
        return
    proc.terminate()
    try:
        proc.wait(timeout=wait_seconds)
    except subprocess.TimeoutExpired:
        proc.kill()
        try:
            proc.wait(timeout=1.0)
        except subprocess.TimeoutExpired:
            pass


def _terminate_tracked_pid(pid: int, config_path_override: Path | None = None) -> bool:
    if not _is_our_engine(pid, config_path_override):
        return False
    proc = _ENGINE_PROCESSES.pop(pid, None)
    if proc is not None:
        _abort_process(proc)
        return True
    try:
        os.kill(pid, signal.SIGTERM)
    except ProcessLookupError:
        return False
    deadline = time.monotonic() + ENGINE_STOP_TIMEOUT
    while time.monotonic() < deadline:
        if not _pid_alive(pid) or not _is_our_engine(pid, config_path_override):
            return True
        time.sleep(0.05)
    try:
        os.kill(pid, signal.SIGKILL)
    except ProcessLookupError:
        return True
    return True


def _wait_for_nodes_gone(node_names: tuple[str, ...], wait_seconds: float = 1.5) -> None:
    deadline = time.monotonic() + wait_seconds
    while time.monotonic() < deadline:
        try:
            dump = _pw_dump()
        except PipeWireError:
            return
        if not any(_find_node(dump, name) for name in node_names):
            return
        time.sleep(0.05)


def _stop_engine_internal(*, restore_default: bool) -> dict[str, Any]:
    state = _load_state()
    pid = state.get("pid")
    config_override = Path(state["config_path"]) if state.get("config_path") else None
    targets: dict[int, Path | None] = {}
    if isinstance(pid, int) and pid > 0:
        targets[pid] = config_override
    if config_override is not None:
        for candidate in _find_engine_pids(config_override):
            targets.setdefault(candidate, config_override)
    for candidate in _find_engine_pids():
        targets.setdefault(candidate, None)
    stopped = False
    for candidate, override in targets.items():
        if _terminate_tracked_pid(candidate, override):
            stopped = True
    if stopped:
        _wait_for_nodes_gone((ENGINE_INPUT_NODE, ENGINE_OUTPUT_NODE))

    restored_sink: str | None = None
    if restore_default:
        previous = state.get("previous_default_sink")
        if isinstance(previous, str) and previous and previous != ENGINE_INPUT_NODE:
            try:
                dump = _pw_dump()
                current = get_default_sink(dump)
                # Only touch the default if AudioLab's sink is still the active
                # default; never override a choice the user made in the meantime.
                if current == ENGINE_INPUT_NODE and _find_sink_by_name(dump, previous):
                    _restore_default_sink(previous)
                    restored_sink = previous
            except PipeWireError:
                restored_sink = None
    _clear_state()
    return {
        "ok": True,
        "stopped": stopped,
        "restored_default_sink": restored_sink,
    }


# ---------------------------------------------------------------------------
# Public API
# ---------------------------------------------------------------------------


def apply_profile(
    profile: EqualizerProfile | NativeEngineConfig,
    *,
    make_default: bool = True,
    target_sink: str | None = None,
    wait_seconds: float = ENGINE_START_TIMEOUT,
) -> dict[str, Any]:
    """Apply a profile through a fresh AudioLab PipeWire filter-chain engine.

    The engine output is pinned to the sink that was default before applying so
    that switching the default to AudioLab's sink cannot create a feedback loop.
    ``target_sink`` can override that output target for explicit routing or
    testing; it does not change the sink restored on bypass.

    On failure the process is stopped, the previous default is restored when
    needed, and ``PipeWireError`` is raised.
    """
    _require_available()
    if wait_seconds <= 0:
        raise ValueError("wait_seconds must be greater than zero")
    config = profile if isinstance(profile, NativeEngineConfig) else NativeEngineConfig.from_profile(profile)

    previous_state = _load_state()
    dump = _pw_dump()
    current_default = get_default_sink(dump)

    if current_default == ENGINE_INPUT_NODE:
        previous_default = previous_state.get("previous_default_sink") or None
    else:
        previous_default = current_default or previous_state.get("previous_default_sink")
    if previous_default == ENGINE_INPUT_NODE:
        previous_default = None
    output_target = target_sink or previous_default
    if output_target == ENGINE_INPUT_NODE:
        raise PipeWireError("AudioLab's own sink cannot be used as the engine output target.")

    # Replace any running AudioLab engine (including an orphan whose state file
    # was lost) without restoring the old default; the new engine becomes
    # default again below.
    old_pid = previous_state.get("pid")
    old_config = Path(previous_state["config_path"]) if previous_state.get("config_path") else None
    if isinstance(old_pid, int) and _is_our_engine(old_pid, old_config):
        _terminate_tracked_pid(old_pid, old_config)
    for orphan_pid in _find_engine_pids():
        _terminate_tracked_pid(orphan_pid)
    _wait_for_nodes_gone((ENGINE_INPUT_NODE, ENGINE_OUTPUT_NODE))
    _clear_state()

    config_path_file = engine_config_path()
    log_path = engine_log_path()
    _atomic_write_text(
        config_path_file,
        render_filter_chain(config, target_sink=output_target if output_target else None),
    )

    proc: subprocess.Popen | None = None
    try:
        proc = _launch_engine(config_path_file, log_path, config.profile_name)
        dump = _wait_for_nodes(proc, log_path, wait_seconds)
        if make_default:
            input_node = _find_node(dump, ENGINE_INPUT_NODE, "Audio/Sink")
            if input_node is None or input_node.get("id") is None:
                raise PipeWireError("AudioLab EQ sink appeared without a valid object id.")
            _run_command(["wpctl", "set-default", str(input_node["id"])], timeout=10.0)
            _wait_for_default_sink(ENGINE_INPUT_NODE, min(2.0, wait_seconds))
    except Exception as error:
        if proc is not None:
            _abort_process(proc)
        if make_default:
            try:
                dump = _pw_dump()
                if get_default_sink(dump) == ENGINE_INPUT_NODE:
                    _restore_default_sink(previous_default)
            except PipeWireError:
                pass
        try:
            _wait_for_nodes_gone((ENGINE_INPUT_NODE, ENGINE_OUTPUT_NODE), 0.8)
        except PipeWireError:
            pass
        if isinstance(error, PipeWireError):
            raise
        raise PipeWireError(str(error)) from error

    state = {
        "pid": proc.pid,
        "config_path": str(config_path_file),
        "log_path": str(log_path),
        "profile": config.profile_name,
        "device_id": config.device_id,
        "preamp_db": config.preamp_db,
        "active_bands": len(config.active_bands()),
        "previous_default_sink": previous_default,
        "target_sink": output_target,
        "make_default": bool(make_default),
        "applied_at": datetime.now().isoformat(timespec="seconds"),
    }
    _save_state(state)
    status = get_pipewire_status()
    status["ok"] = True
    return status


def bypass_engine() -> dict[str, Any]:
    """Stop the AudioLab engine and restore the sink that was default before."""
    if not pipewire_available():
        # Still clear a stale state file so the app does not think the engine
        # is running when PipeWire tools are missing.
        _clear_state()
        return {"ok": True, "stopped": False, "restored_default_sink": None, "available": False}
    return _stop_engine_internal(restore_default=True)


def get_pipewire_status() -> dict[str, Any]:
    """Inspect the backend, engine process, nodes and default sink."""
    available = pipewire_available()
    state = _load_state()
    pid = state.get("pid")
    running = bool(isinstance(pid, int) and pid > 0 and _is_our_engine(pid))
    result: dict[str, Any] = {
        "available": available,
        "running": running,
        "pid": pid if running else None,
        "config_path": str(engine_config_path()),
        "state_path": str(engine_state_path()),
        "log_path": str(engine_log_path()),
        "profile": state.get("profile") if running else None,
        "device_id": state.get("device_id") if running else None,
        "preamp_db": state.get("preamp_db") if running else None,
        "active_bands": state.get("active_bands") if running else None,
        "previous_default_sink": state.get("previous_default_sink") if running else None,
        "make_default": state.get("make_default") if running else None,
        "applied_at": state.get("applied_at") if running else None,
        "default_sink": None,
        "is_default_sink": False,
        "input_node_present": False,
        "output_node_present": False,
        "nodes": [],
    }
    if not available:
        return result
    try:
        dump = _pw_dump()
    except PipeWireError as error:
        result["error"] = str(error)
        return result
    result["default_sink"] = get_default_sink(dump)
    input_node = _find_node(dump, ENGINE_INPUT_NODE)
    output_node = _find_node(dump, ENGINE_OUTPUT_NODE)
    result["input_node_present"] = input_node is not None
    result["output_node_present"] = output_node is not None
    result["is_default_sink"] = result["default_sink"] == ENGINE_INPUT_NODE
    result["nodes"] = [node for node in (input_node, output_node) if node is not None]
    return result


def diagnose_pipewire() -> dict[str, Any]:
    """Return tool availability, PipeWire version and current engine status."""
    tools = {
        name: shutil.which(name)
        for name in ("pipewire", "pw-dump", "wpctl", "pw-cli", "pw-link")
    }
    version: str | None = None
    if tools["pipewire"]:
        try:
            result = _run_command(["pipewire", "--version"], timeout=5.0, check=False)
            version = "\n".join(part for part in (result.stdout.strip(), result.stderr.strip()) if part).strip() or None
        except PipeWireError:
            version = None
    return {
        "ok": bool(tools["pipewire"] and tools["pw-dump"] and tools["wpctl"]),
        "tools": tools,
        "pipewire_version": version,
        "status": get_pipewire_status(),
    }


# ---------------------------------------------------------------------------
# CLI
# ---------------------------------------------------------------------------


def _load_profile_file(path_arg: str, profile_name: str | None = None) -> EqualizerProfile:
    if path_arg == "-":
        text = sys.stdin.read()
    else:
        text = Path(path_arg).read_text(encoding="utf-8-sig")
    data = json.loads(text)
    if isinstance(data, list):
        if profile_name is not None:
            matches = [item for item in data if isinstance(item, dict) and str(item.get("name")) == profile_name]
            if not matches:
                raise ValueError(f"no profile named {profile_name!r} in {path_arg}")
            data = matches[0]
        elif len(data) == 1:
            data = data[0]
        else:
            raise ValueError("profile file contains multiple profiles; pass --profile-name")
    if not isinstance(data, dict):
        raise ValueError("profile file must contain a JSON profile object or list of profiles")
    return EqualizerProfile.from_dict(data)


def _print_json(data: Any) -> None:
    print(json.dumps(data, indent=2, sort_keys=True))


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        prog="python -m audiolab.integrations.pipewire",
        description="AudioLab native PipeWire system-wide EQ backend",
    )
    sub = parser.add_subparsers(dest="command", required=True)

    sub.add_parser("status", help="show engine and default-sink status")
    sub.add_parser("diagnose", help="show available PipeWire tools and version")

    apply_parser = sub.add_parser("apply", help="apply a profile and start/replace the EQ engine")
    apply_parser.add_argument("profile", help="exported AudioLab profile JSON (or - for stdin)")
    apply_parser.add_argument("--profile-name", help="select a profile when the JSON file is a profiles list")
    apply_parser.add_argument("--no-default", action="store_true", help="do not make AudioLab's sink the default")
    apply_parser.add_argument("--target-sink", help="pin processed audio to this sink instead of the previous default")
    apply_parser.add_argument("--wait", type=float, default=ENGINE_START_TIMEOUT, help="seconds to wait for engine nodes")

    sub.add_parser("bypass", help="stop the engine and restore the previous default sink")

    render_parser = sub.add_parser("render", help="print the generated PipeWire config without applying it")
    render_parser.add_argument("profile", help="exported AudioLab profile JSON (or - for stdin)")
    render_parser.add_argument("--profile-name", help="select a profile when the JSON file is a profiles list")
    render_parser.add_argument("--target-sink", help="pin playback to this sink name")

    args = parser.parse_args(argv)
    try:
        if args.command == "status":
            _print_json(get_pipewire_status())
        elif args.command == "diagnose":
            _print_json(diagnose_pipewire())
        elif args.command == "apply":
            profile = _load_profile_file(args.profile, args.profile_name)
            _print_json(
                apply_profile(
                    profile,
                    make_default=not args.no_default,
                    target_sink=args.target_sink,
                    wait_seconds=args.wait,
                )
            )
        elif args.command == "bypass":
            _print_json(bypass_engine())
        elif args.command == "render":
            profile = _load_profile_file(args.profile, args.profile_name)
            sys.stdout.write(render_filter_chain(profile, target_sink=args.target_sink))
    except (PipeWireError, ValueError, OSError, json.JSONDecodeError) as error:
        print(f"error: {error}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
