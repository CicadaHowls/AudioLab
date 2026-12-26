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
from array import array
from datetime import datetime
import json
import math
import os
from pathlib import Path
import shutil
import signal
import subprocess
import sys
import tempfile
import time
from typing import Any

from audiolab.models.native_contract import NativeEngineConfig
from audiolab.models.profile import EqualizerProfile, GRAPHIC_FREQUENCIES
from audiolab.services.storage import config_path

ENGINE_DESCRIPTION = "AudioLab Equalizer"
ENGINE_INPUT_NODE = "audiolab.eq_input"
ENGINE_OUTPUT_NODE = "audiolab.eq_output"
ENGINE_CONFIG_FILENAME = "audiolab-eq.conf"
ENGINE_STATE_FILENAME = "state.json"
ENGINE_LOG_FILENAME = "engine.log"
ENGINE_LOG_MAX_BYTES = 512 * 1024
ENGINE_LOG_BACKUPS = 2
ENGINE_START_TIMEOUT = 5.0
ENGINE_STOP_TIMEOUT = 3.0
ENGINE_UNIT_NAME = "audiolab-eq.service"
POSTSTART_WAIT_SECONDS = 5.0
OUTPUT_LINK_TIMEOUT = 2.0
TONE_HZ = 1000.0
MEASURE_TONE_SECONDS = 2.0
MEASURE_TONE_GAIN_DB = 3.0
MEASURE_QUIET_GAIN_DB = -12.0
MEASURE_LOUD_GAIN_DB = 12.0
MEASURE_PREAMP_DB = -3.0
MEASURE_PASS_DIFFERENCE_DB = 8.0
MEASURE_RECORD_LEAD_SECONDS = 0.6
MEASURE_RECORD_TAIL_SECONDS = 0.5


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


def engine_unit_path() -> Path:
    base = Path(os.environ.get("XDG_CONFIG_HOME") or (Path.home() / ".config"))
    return base / "systemd" / "user" / ENGINE_UNIT_NAME


def _runtime_env() -> dict[str, str]:
    env = os.environ.copy()
    if not env.get("XDG_RUNTIME_DIR"):
        candidate = f"/run/user/{os.getuid()}"
        if os.path.isdir(candidate):
            env["XDG_RUNTIME_DIR"] = candidate
    runtime = env.get("XDG_RUNTIME_DIR")
    if runtime and not env.get("DBUS_SESSION_BUS_ADDRESS"):
        bus = Path(runtime) / "bus"
        if bus.exists():
            env["DBUS_SESSION_BUS_ADDRESS"] = f"unix:path={bus}"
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


def _service_cmd(arguments: list[str], *, timeout: float = 15.0, check: bool = True) -> subprocess.CompletedProcess:
    return _run_command(["systemctl", "--user", *arguments], timeout=timeout, check=check)


def systemd_user_available() -> bool:
    """Return True when the systemd user manager is reachable for this user."""
    if not shutil.which("systemctl"):
        return False
    if os.environ.get("AUDIOLAB_PIPEWIRE_NO_SERVICE", "").strip().lower() in {"1", "true", "yes", "on"}:
        return False
    try:
        result = _service_cmd(["show-environment"], timeout=5.0, check=False)
    except PipeWireError:
        return False
    return result.returncode == 0


def _service_active() -> bool:
    try:
        result = _service_cmd(["is-active", ENGINE_UNIT_NAME], timeout=5.0, check=False)
    except PipeWireError:
        return False
    return result.stdout.strip() == "active"


def _service_enabled() -> bool:
    try:
        result = _service_cmd(["is-enabled", ENGINE_UNIT_NAME], timeout=5.0, check=False)
    except PipeWireError:
        return False
    return result.stdout.strip() == "enabled"


def _service_main_pid() -> int | None:
    try:
        result = _service_cmd(["show", "-p", "MainPID", "--value", ENGINE_UNIT_NAME], timeout=5.0, check=False)
    except PipeWireError:
        return None
    text = result.stdout.strip()
    if text.isdigit() and int(text) > 0:
        return int(text)
    return None


def _service_query() -> dict[str, Any]:
    """Read ActiveState, UnitFileState and MainPID with a single systemctl call."""
    info: dict[str, Any] = {"active": False, "enabled": False, "main_pid": None}
    try:
        result = _service_cmd(
            ["show", "-p", "ActiveState", "-p", "UnitFileState", "-p", "MainPID", ENGINE_UNIT_NAME],
            timeout=5.0,
            check=False,
        )
    except PipeWireError:
        return info
    for line in result.stdout.splitlines():
        key, _, value = line.partition("=")
        value = value.strip()
        if key == "ActiveState":
            info["active"] = value == "active"
        elif key == "UnitFileState":
            info["enabled"] = value == "enabled"
        elif key == "MainPID" and value.isdigit() and int(value) > 0:
            info["main_pid"] = int(value)
    return info


def _unit_quote(value: str) -> str:
    escaped = value.replace("\\", "\\\\").replace('"', '\\"').replace("%", "%%")
    return f'"{escaped}"'


def render_service_unit(profile_name: str = "AudioLab") -> str:
    """Render the systemd user unit that hosts the AudioLab PipeWire engine.

    The unit is kept under the user's config directory and needs no root.  It
    is enabled on apply and disabled on bypass, so bypassed audio never comes
    back through EQ after the next login.
    """
    pipewire_bin = shutil.which("pipewire") or "/usr/bin/pipewire"
    python_bin = sys.executable
    src_root = Path(__file__).resolve().parents[2]
    config_file = engine_config_path()
    log_file = engine_log_path()
    label = " ".join(str(profile_name).splitlines()).strip() or "AudioLab"
    pythonpath = str(src_root).replace("%", "%%")
    return f"""# Generated by AudioLab's PipeWire backend. Overwritten on each apply.
# Profile: {label}
[Unit]
Description=AudioLab PipeWire EQ engine
Documentation=https://github.com/CicadaHowls/AudioLab
After=pipewire.service wireplumber.service
Wants=pipewire.service wireplumber.service
PartOf=pipewire.service

[Service]
Type=simple
Environment=PYTHONPATH={pythonpath}
# Wait (up to ~8 s, never fatal) for the main PipeWire/WirePlumber daemons to
# answer before connecting this separate pipewire instance; starting the
# filter-chain while the session daemon is still booting can wedge the graph.
ExecStartPre=/bin/sh -c 'for i in 1 2 3 4 5 6 7 8 9 10 11 12 13 14 15 16; do timeout 1 pw-cli info 0 >/dev/null 2>&1 && timeout 1 wpctl status >/dev/null 2>&1 && exit 0; sleep 0.5; done; exit 0'
ExecStart={_unit_quote(pipewire_bin)} -c {_unit_quote(str(config_file))}
ExecStartPost={_unit_quote(python_bin)} -m audiolab.integrations.pipewire poststart
Restart=on-failure
RestartSec=1
StandardOutput=append:{log_file}
StandardError=append:{log_file}

[Install]
WantedBy=default.target
"""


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
    active_bands = config.rendered_bands()
    active_count = len(config.active_bands())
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
# Active peaking bands: {active_count}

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


def list_output_devices(dump: list[dict[str, Any]] | None = None) -> list[dict[str, Any]]:
    """Return the output devices (hardware/virtual sinks) a profile can target.

    AudioLab's own EQ sink is excluded.  The current hardware default (when
    AudioLab is not the default) is listed first, then the rest by description.
    """
    dump = _pw_dump() if dump is None else dump
    default = get_default_sink(dump)
    devices: list[dict[str, Any]] = []
    for obj in dump:
        entry = _node_entry(obj)
        if entry is None or entry["media_class"] != "Audio/Sink":
            continue
        if entry["name"] == ENGINE_INPUT_NODE:
            continue
        devices.append({
            "id": entry["id"],
            "name": entry["name"],
            "description": str(entry["description"]),
            "is_default": entry["name"] == default,
        })
    devices.sort(key=lambda device: (not device["is_default"], device["description"].lower(), device["name"]))
    return devices


def _stream_link_targets(dump: list[dict[str, Any]], node_id: int) -> set[str]:
    """Node names that ``node_id`` currently sends audio to."""
    node_names = {
        int(entry["id"]): str(entry["name"])
        for entry in (_node_entry(obj) for obj in dump)
        if entry is not None and entry.get("id") is not None
    }
    targets: set[str] = set()
    for obj in dump:
        if obj.get("type") != "PipeWire:Interface:Link":
            continue
        info = obj.get("info") or {}
        if info.get("output-node-id") != node_id:
            continue
        peer = node_names.get(info.get("input-node-id"))
        if peer:
            targets.add(peer)
    return targets


# ---------------------------------------------------------------------------
# State, process and default-sink management
# ---------------------------------------------------------------------------


def _output_link_targets(dump: list[dict[str, Any]], source_name: str) -> set[str]:
    """Return the node names that ``source_name`` currently sends audio to."""
    source = _find_node(dump, source_name)
    if source is None or source.get("id") is None:
        return set()
    source_id = int(source["id"])
    node_names: dict[int, str] = {}
    for obj in dump:
        if obj.get("type") != "PipeWire:Interface:Node":
            continue
        entry = _node_entry(obj)
        if entry is not None:
            node_names[int(entry["id"])] = str(entry["name"])
    targets: set[str] = set()
    for obj in dump:
        if obj.get("type") != "PipeWire:Interface:Link":
            continue
        info = obj.get("info") or {}
        if info.get("output-node-id") != source_id:
            continue
        peer = node_names.get(info.get("input-node-id"))
        if peer:
            targets.add(peer)
    return targets


def _wait_for_output_links(
    output_node: str,
    target_sink: str,
    wait_seconds: float = OUTPUT_LINK_TIMEOUT,
) -> None:
    """Ensure the engine output is linked to ``target_sink`` and nothing else.

    WirePlumber can silently reroute a stream whose target it considers
    handled by another "smart filter" (for example EasyEffects with "Process
    all outputs" enabled).  If that happens to AudioLab's engine output while
    EasyEffects' own output follows the default sink, the result is a feedback
    loop, so this is treated as an apply failure and rolled back.
    """
    deadline = time.monotonic() + wait_seconds
    while True:
        try:
            dump = _pw_dump()
        except PipeWireError:
            dump = []
        targets = _output_link_targets(dump, output_node)
        wrong = sorted(name for name in targets if name != target_sink)
        if wrong:
            raise PipeWireError(
                f"AudioLab's engine output was routed to {', '.join(wrong)} instead of {target_sink}. "
                "Another audio filter (for example EasyEffects with 'Process all outputs', or another "
                "virtual sink) intercepted it; stop that app and apply again."
            )
        if target_sink in targets:
            return
        if time.monotonic() >= deadline:
            raise PipeWireError(
                f"AudioLab's engine output is not linked to {target_sink}; no playback link appeared. "
                "Check that the output device is present and try again."
            )
        time.sleep(0.1)


def _atomic_write_text(path: Path, text: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    temp = path.with_name(f"{path.name}.{os.getpid()}.tmp")
    temp.write_text(text, encoding="utf-8")
    temp.replace(path)


def rotate_engine_log(
    log_path: Path | None = None,
    *,
    max_bytes: int = ENGINE_LOG_MAX_BYTES,
    backups: int = ENGINE_LOG_BACKUPS,
) -> bool:
    """Keep ``engine.log`` bounded by shifting large logs to ``engine.log.1`` etc.

    Called before the log is rewritten or the engine is (re)started, so a
    crash-looping service cannot grow the log forever and the previous run's
    log stays available for diagnostics.  Returns True when a rotation happened.
    """
    path = log_path or engine_log_path()
    try:
        size = path.stat().st_size
    except OSError:
        return False
    if size < max_bytes or backups < 1:
        return False
    try:
        for index in range(backups, 1, -1):
            older = path.with_name(f"{path.name}.{index - 1}")
            target = path.with_name(f"{path.name}.{index}")
            if older.exists():
                older.replace(target)
        path.replace(path.with_name(f"{path.name}.1"))
    except OSError:
        return False
    return True


def detect_engine_drift(status: dict[str, Any]) -> list[str]:
    """Describe ways the engine's live audio path differs from what was applied.

    The UI shows these as a warning next to the engine's "Re-apply current
    profile" button; nothing here changes audio on its own.
    """
    issues: list[str] = []
    if not status.get("available"):
        return issues
    if not status.get("running"):
        if status.get("service_active"):
            issues.append("The engine service is active but its process was not recognised.")
        return issues
    if not status.get("input_node_present") or not status.get("output_node_present"):
        issues.append("The engine process is alive but its AudioLab Equalizer nodes are missing from PipeWire.")
    target = status.get("target_sink")
    if target and status.get("target_present") is False:
        issues.append(f"Output device '{target}' is not connected. Plug it in and AudioLab re-applies automatically.")
    elif (target and status.get("output_node_present") and status.get("output_linked") is False):
        targets = [str(name) for name in (status.get("output_link_targets") or [])]
        if targets:
            issues.append(
                f"The engine output is routed to {', '.join(targets)} instead of {target} "
                "(another audio filter may be intercepting it)."
            )
        else:
            issues.append(f"The engine output is not linked to {target}.")
    if status.get("mode") == "service" and not status.get("service_enabled"):
        issues.append("The user service is not enabled, so the EQ will not start after login.")
    if (status.get("make_default") and not status.get("is_default_sink")
            and status.get("default_sink")):
        issues.append(f"Default output is '{status['default_sink']}', not AudioLab Equalizer.")
    return issues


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


def _wait_for_nodes(
    proc: subprocess.Popen | None,
    log_path: Path,
    wait_seconds: float,
) -> list[dict[str, Any]]:
    """Wait until both AudioLab nodes exist.

    ``proc`` is the directly launched process, or ``None`` when the engine is
    hosted by the systemd user service.
    """
    deadline = time.monotonic() + wait_seconds
    last_error = ""
    while time.monotonic() < deadline:
        if proc is not None:
            if proc.poll() is not None:
                raise PipeWireError(
                    f"PipeWire engine exited early with code {proc.returncode}.{_read_log_tail(log_path)}"
                )
        elif not _service_active():
            raise PipeWireError(
                f"AudioLab PipeWire service is not active.{_read_log_tail(log_path)}"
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
    rotate_engine_log(log_path)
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
    stopped = False
    unit_path = engine_unit_path()
    use_service = state.get("mode") == "service" or (
        unit_path.exists() and systemd_user_available()
    )
    if use_service and unit_path.exists() and systemd_user_available():
        was_active = _service_active()
        try:
            # Disable as well as stop: a bypassed engine must not come back
            # with the old profile after the next login.
            _service_cmd(["disable", "--now", ENGINE_UNIT_NAME], timeout=15.0, check=False)
        except PipeWireError:
            pass
        if was_active:
            stopped = True
            _wait_for_nodes_gone((ENGINE_INPUT_NODE, ENGINE_OUTPUT_NODE))

    targets: dict[int, Path | None] = {}
    if isinstance(pid, int) and pid > 0:
        targets[pid] = config_override
    if config_override is not None:
        for candidate in _find_engine_pids(config_override):
            targets.setdefault(candidate, config_override)
    for candidate in _find_engine_pids():
        targets.setdefault(candidate, None)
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
                elif current == previous and state.get("make_default"):
                    # AudioLab's sink was the default until the engine stopped;
                    # WirePlumber already fell back to the previous device, so
                    # report that outcome instead of "nothing restored".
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
    use_service: bool | None = None,
) -> dict[str, Any]:
    """Apply a profile through a fresh AudioLab PipeWire filter-chain engine.

    The engine output is pinned to the sink that was default before applying so
    that switching the default to AudioLab's sink cannot create a feedback loop.
    ``target_sink`` can override that output target for explicit routing or
    testing; it does not change the sink restored on bypass.

    When the systemd user manager is available (the default on Linux desktop
    sessions), the engine is hosted by the ``audiolab-eq.service`` user unit so
    it survives AudioLab restarts and starts again on login with the last
    applied profile.  Set ``use_service=False`` to launch a direct child process
    instead (useful for tests and for sessions without systemd).

    On failure the engine is stopped/disabled, the previous default is restored
    when needed, state is cleared, and ``PipeWireError`` is raised.
    """
    _require_available()
    if wait_seconds <= 0:
        raise ValueError("wait_seconds must be greater than zero")
    config = profile if isinstance(profile, NativeEngineConfig) else NativeEngineConfig.from_profile(profile)
    if use_service is None:
        use_service = systemd_user_available()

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

    in_place = _try_apply_in_place(
        profile, config, previous_state=previous_state, dump=dump,
        output_target=output_target, current_default=current_default, make_default=make_default,
    )
    if in_place is not None:
        return in_place

    unit_path = engine_unit_path()
    # Replace any running AudioLab engine (service or direct process, including
    # an orphan whose state file was lost) without restoring the old default;
    # the new engine becomes default again below.
    if unit_path.exists() and systemd_user_available():
        try:
            _service_cmd(["stop", ENGINE_UNIT_NAME], timeout=15.0, check=False)
        except PipeWireError:
            pass
        _wait_for_nodes_gone((ENGINE_INPUT_NODE, ENGINE_OUTPUT_NODE))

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

    state: dict[str, Any] = {
        "pid": None,
        "mode": "service" if use_service else "process",
        "config_path": str(config_path_file),
        "log_path": str(log_path),
        "profile": config.profile_name,
        "profile_dict": profile.to_dict() if isinstance(profile, EqualizerProfile) else None,
        "device_id": config.device_id,
        "preamp_db": config.preamp_db,
        "active_bands": len(config.active_bands()),
        "previous_default_sink": previous_default,
        "target_sink": output_target,
        "make_default": bool(make_default),
        "applied_at": datetime.now().isoformat(timespec="seconds"),
        # Laid down at engine launch; runtime preamp changes are compensated
        # through the playback stream volume (see _try_apply_in_place).
        "engine_preamp_db": config.preamp_db,
        "bands_layout": [list(item) for item in config.band_layout()],
    }

    proc: subprocess.Popen | None = None
    service_started_unit = False
    try:
        if use_service:
            # The service appends pipewire's own stdout/stderr to this file
            # (empty on a clean start); refresh the header so diagnostics never
            # show a stale log from an earlier run or profile. Keep a large
            # previous log as engine.log.1 before replacing it.
            rotate_engine_log(log_path)
            _atomic_write_text(
                log_path,
                f"# AudioLab PipeWire engine started {datetime.now().isoformat(timespec='seconds')}\n"
                f"# Profile: {config.profile_name} (systemd user service)\n"
                f"# Service log: journalctl --user -u {ENGINE_UNIT_NAME}\n",
            )
            # Write the unit and provisional state before starting: the
            # service's ExecStartPost hook reads the state to restore the
            # default sink at login.
            _atomic_write_text(unit_path, render_service_unit(config.profile_name))
            service_started_unit = True
            _save_state(state)
            _service_cmd(["daemon-reload"])
            _service_cmd(["enable", ENGINE_UNIT_NAME])
            _service_cmd(["restart", ENGINE_UNIT_NAME])
        else:
            proc = _launch_engine(config_path_file, log_path, config.profile_name)
        dump = _wait_for_nodes(proc, log_path, wait_seconds)
        if output_target:
            # Never make AudioLab's sink default unless the engine output is
            # really linked to the chosen device: WirePlumber may hand the
            # stream to another "smart filter" (EasyEffects) instead, which
            # combined with that filter following the default = feedback loop.
            _wait_for_output_links(
                ENGINE_OUTPUT_NODE, output_target, min(OUTPUT_LINK_TIMEOUT, wait_seconds)
            )
        if make_default:
            input_node = _find_node(dump, ENGINE_INPUT_NODE, "Audio/Sink")
            if input_node is None or input_node.get("id") is None:
                raise PipeWireError("AudioLab EQ sink appeared without a valid object id.")
            _run_command(["wpctl", "set-default", str(input_node["id"])], timeout=10.0)
            _wait_for_default_sink(ENGINE_INPUT_NODE, min(2.0, wait_seconds))
        if use_service:
            pid = _service_main_pid()
            if pid is None:
                raise PipeWireError("AudioLab service started without a main process id.")
            state["pid"] = pid
        else:
            state["pid"] = proc.pid
    except Exception as error:
        if proc is not None:
            _abort_process(proc)
        if use_service and service_started_unit:
            try:
                _service_cmd(["disable", "--now", ENGINE_UNIT_NAME], timeout=15.0, check=False)
            except PipeWireError:
                pass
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
        _clear_state()
        if isinstance(error, PipeWireError):
            raise
        raise PipeWireError(str(error)) from error

    _save_state(state)
    status = get_pipewire_status()
    status["ok"] = True
    return status


def _write_running_eq_controls(
    config: NativeEngineConfig,
    *,
    gain_override: float | None,
    target_volume: float,
    input_node_id: int,
    output_node_id: int,
) -> None:
    """Push band gains and playback-stream volume to the running engine."""

    def value_for(band: NativeFilterBand) -> float:
        if gain_override is not None:
            return gain_override
        return float(band.gain_db)

    controls = [
        (f"band_{index}:Gain", value_for(band))
        for index, band in enumerate(config.rendered_bands(), start=1)
    ]
    if controls:
        items = " ".join(
            f'"{name}" {json.dumps(round(float(value), 6))}' for name, value in controls
        )
        _run_command(
            ["pw-cli", "set-param", str(input_node_id), "Props", "{ params = [ " + items + " ] }"],
            timeout=5.0,
        )
    _run_command(
        ["pw-cli", "set-param", str(output_node_id), "Props",
         "{ volume = " + json.dumps(round(float(target_volume), 6)) + " }"],
        timeout=5.0,
    )


def _try_apply_in_place(
    profile: EqualizerProfile | NativeEngineConfig,
    config: NativeEngineConfig,
    *,
    previous_state: dict[str, Any],
    dump: list[dict[str, Any]],
    output_target: str | None,
    current_default: str | None,
    make_default: bool,
) -> dict[str, Any] | None:
    """Update a running engine's EQ without restarting it when possible.

    Returns the new status on success, or ``None`` when a full (restarting)
    apply is needed: engine not running, different output target, a different
    filter layout (number/frequency of bands), an unavailable band control
    interface, a preamp change that cannot be compensated through the stream
    volume, or a broken/foreign output link.
    """
    if not previous_state.get("profile_dict"):
        return None
    if previous_state.get("target_sink") != output_target:
        return None
    try:
        running_layout = [list(item) for item in previous_state.get("bands_layout") or []]
    except TypeError:
        return None
    if running_layout != [list(item) for item in config.band_layout()]:
        return None
    engine_preamp = previous_state.get("engine_preamp_db")
    if not isinstance(engine_preamp, (int, float)):
        engine_preamp = previous_state.get("preamp_db")
    if not isinstance(engine_preamp, (int, float)):
        return None
    volume = 10.0 ** ((config.preamp_db - float(engine_preamp)) / 20.0)
    if not 0.0 < volume <= 10.0:  # PipeWire stream volume parameter max is 10.0 (+20 dB)
        return None
    status = get_pipewire_status()
    if not status.get("running"):
        return None
    if not shutil.which("pw-cli"):
        return None
    input_node = _find_node(dump, ENGINE_INPUT_NODE, "Audio/Sink")
    output_node = _find_node(dump, ENGINE_OUTPUT_NODE)
    if input_node is None or output_node is None:
        return None
    try:
        input_id = int(input_node["id"])
        output_id = int(output_node["id"])
    except (KeyError, TypeError, ValueError):
        return None
    if output_target:
        targets = _output_link_targets(dump, ENGINE_OUTPUT_NODE)
        if targets != {output_target}:
            return None
    if make_default and current_default != ENGINE_INPUT_NODE:
        try:
            _run_command(["wpctl", "set-default", str(input_id)], timeout=10.0)
            _wait_for_default_sink(ENGINE_INPUT_NODE, min(2.0, ENGINE_START_TIMEOUT))
        except PipeWireError:
            return None
    try:
        _write_running_eq_controls(
            config, gain_override=None, target_volume=volume,
            input_node_id=input_id, output_node_id=output_id,
        )
    except PipeWireError:
        return None

    config_path_file = engine_config_path()
    _atomic_write_text(
        config_path_file,
        render_filter_chain(config, target_sink=output_target if output_target else None),
    )
    state = dict(previous_state)
    state.update({
        "config_path": str(config_path_file),
        "profile": config.profile_name,
        "profile_dict": profile.to_dict() if isinstance(profile, EqualizerProfile) else None,
        "device_id": config.device_id,
        "preamp_db": config.preamp_db,
        "active_bands": len(config.active_bands()),
        "make_default": bool(state.get("make_default") or make_default),
        "applied_at": datetime.now().isoformat(timespec="seconds"),
        "in_place": True,
    })
    if state.get("mode") == "service":
        try:
            _atomic_write_text(engine_unit_path(), render_service_unit(config.profile_name))
        except OSError:
            pass
        try:
            rotate_engine_log()
            _atomic_write_text(
                engine_log_path(),
                f"# AudioLab PipeWire engine started {previous_state.get('applied_at') or 'earlier'}\n"
                f"# Profile: {config.profile_name} (systemd user service, updated in place)\n"
                f"# Service log: journalctl --user -u {ENGINE_UNIT_NAME}\n",
            )
        except OSError:
            pass
    _save_state(state)
    updated = get_pipewire_status()
    updated["ok"] = True
    updated["in_place"] = True
    return updated


def bypass_engine() -> dict[str, Any]:
    """Stop the AudioLab engine and restore the sink that was default before."""
    if not pipewire_available():
        # Still clear a stale state file so the app does not think the engine
        # is running when PipeWire tools are missing.
        _clear_state()
        return {"ok": True, "stopped": False, "restored_default_sink": None, "available": False}
    return _stop_engine_internal(restore_default=True)


def get_pipewire_status() -> dict[str, Any]:
    """Inspect the backend, engine process/service, nodes and default sink."""
    available = pipewire_available()
    state = _load_state()
    unit_path = engine_unit_path()
    service_mode = state.get("mode") == "service" or unit_path.exists()
    service_available = available and systemd_user_available()
    service_active = False
    service_enabled = False
    pid = state.get("pid")
    if service_mode and service_available:
        info = _service_query()
        service_active = bool(info["active"])
        service_enabled = bool(info["enabled"])
        if service_active and info.get("main_pid") is not None:
            pid = info["main_pid"]
    running = bool(isinstance(pid, int) and pid > 0 and _is_our_engine(pid))
    result: dict[str, Any] = {
        "available": available,
        "running": running,
        "pid": pid if running else None,
        "mode": "service" if service_mode else "process",
        "service_available": service_available,
        "service_active": service_active,
        "service_enabled": service_enabled,
        "unit_path": str(unit_path),
        "config_path": str(engine_config_path()),
        "state_path": str(engine_state_path()),
        "log_path": str(engine_log_path()),
        "profile": state.get("profile") if running else None,
        "profile_dict": state.get("profile_dict") if running else None,
        "device_id": state.get("device_id") if running else None,
        "preamp_db": state.get("preamp_db") if running else None,
        "active_bands": state.get("active_bands") if running else None,
        "previous_default_sink": state.get("previous_default_sink") if running else None,
        "target_sink": state.get("target_sink") if running else None,
        "make_default": state.get("make_default") if running else None,
        "applied_at": state.get("applied_at") if running else None,
        "default_sink": None,
        "is_default_sink": False,
        "input_node_present": False,
        "output_node_present": False,
        "target_present": None,
        "output_link_targets": [],
        "output_linked": False,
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
    target_sink = result["target_sink"]
    if running and target_sink:
        result["target_present"] = _find_sink_by_name(dump, str(target_sink)) is not None
        targets = _stream_link_targets(dump, int(output_node["id"])) if output_node and output_node.get("id") is not None else set()
        result["output_link_targets"] = sorted(targets)
        result["output_linked"] = target_sink in targets
    return result


def poststart() -> int:
    """Service hook: restore the AudioLab default sink for a service start.

    Runs as ``ExecStartPost`` of the systemd unit (and at login).  It only
    switches the default when the state says the applied profile should be the
    default and the current default is not some other device the user chose.
    Never raises; a failure here must not block the engine from running.
    """
    try:
        state = _load_state()
        if state.get("mode") != "service" or not state.get("make_default"):
            return 0
        if not pipewire_available():
            return 0
        allowed = {
            value
            for value in (
                state.get("previous_default_sink"),
                state.get("target_sink"),
                ENGINE_INPUT_NODE,
            )
            if value
        }
        deadline = time.monotonic() + POSTSTART_WAIT_SECONDS
        node_id: int | None = None
        current_default: str | None = None
        while time.monotonic() < deadline:
            try:
                dump = _pw_dump()
            except PipeWireError:
                time.sleep(0.1)
                continue
            node = _find_node(dump, ENGINE_INPUT_NODE, "Audio/Sink")
            if node is not None and node.get("id") is not None:
                node_id = int(node["id"])
                current_default = get_default_sink(dump)
                break
            time.sleep(0.1)
        if node_id is None:
            return 0
        if current_default == ENGINE_INPUT_NODE:
            return 0
        if current_default is not None and current_default not in allowed:
            # User picked another sink in the meantime; don't override it.
            return 0
        _run_command(["wpctl", "set-default", str(node_id)], timeout=10.0, check=False)
    except Exception:
        return 0
    return 0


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
    conflicting_filters: list[str] = []
    if tools["pw-dump"]:
        try:
            dump = _pw_dump()
        except PipeWireError:
            dump = []
        for obj in dump:
            entry = _node_entry(obj)
            if entry is None or entry["media_class"] != "Audio/Sink":
                continue
            props = (obj.get("info") or {}).get("props") or {}
            app = str(props.get("application.id") or props.get("application.name") or "")
            haystack = f"{entry['name']} {app}".lower()
            if "easyeffects" in haystack:
                conflicting_filters.append(str(entry["description"] or entry["name"]))
    return {
        "ok": bool(tools["pipewire"] and tools["pw-dump"] and tools["wpctl"]),
        "tools": tools,
        "pipewire_version": version,
        "conflicting_filters": sorted(set(conflicting_filters)),
        "status": get_pipewire_status(),
    }


def set_running_eq(profile: EqualizerProfile, *, flat: bool = False) -> dict[str, Any]:
    """Change the EQ of the *running* engine in place, without restarting it.

    PipeWire's filter-chain exposes every band's controls on the live sink node
    (``band_N:Gain`` ...) so streams keep playing with no gap.  The engine's
    built-in preamp cannot be changed at runtime; instead the playback stream
    volume is scaled by the preamp delta so the net level matches the requested
    preamp (``flat=True`` = 0 dB bands and the engine preamp cancelled).

    ``profile`` must be the profile the engine was started with (its active
    bands map 1:1 to the ``band_N`` nodes in the generated config).  Raises
    :class:`PipeWireError` when the engine is not running or its nodes/controls
    are unavailable; callers can then fall back to a full (restarting) apply.
    """
    _require_available()
    if not shutil.which("pw-cli"):
        raise PipeWireError("pw-cli is not installed; cannot update the running engine in place")
    status = get_pipewire_status()
    if not status.get("running"):
        raise PipeWireError("AudioLab's PipeWire engine is not running.")
    config = NativeEngineConfig.from_profile(profile)
    bands = config.rendered_bands()
    target_preamp = 0.0 if flat else config.preamp_db
    output_volume = 10.0 ** ((target_preamp - config.preamp_db) / 20.0)
    dump = _pw_dump()
    input_node = _find_node(dump, ENGINE_INPUT_NODE, "Audio/Sink")
    output_node = _find_node(dump, ENGINE_OUTPUT_NODE)
    if input_node is None or input_node.get("id") is None:
        raise PipeWireError("AudioLab's EQ sink is not present in PipeWire.")
    if output_node is None or output_node.get("id") is None:
        raise PipeWireError("AudioLab's engine output is not present in PipeWire.")
    controls = [
        (f"band_{index}:Gain", 0.0 if flat else band.gain_db)
        for index, band in enumerate(bands, start=1)
    ]
    if controls:
        items = " ".join(
            f'"{name}" {json.dumps(round(float(value), 6))}' for name, value in controls
        )
        _run_command(
            ["pw-cli", "set-param", str(int(input_node["id"])), "Props", "{ params = [ " + items + " ] }"],
            timeout=5.0,
        )
    _run_command(
        ["pw-cli", "set-param", str(int(output_node["id"])), "Props",
         "{ volume = " + json.dumps(round(float(output_volume), 6)) + " }"],
        timeout=5.0,
    )
    return {
        "ok": True,
        "flat": bool(flat),
        "bands": len(controls),
        "preamp_db": config.preamp_db,
        "target_preamp_db": target_preamp,
        "output_volume": round(float(output_volume), 6),
        "input_node_id": int(input_node["id"]),
        "output_node_id": int(output_node["id"]),
    }


def _parse_pactl_sink_inputs(text: str) -> list[dict[str, Any]]:
    """Parse ``pactl list sink-inputs`` into index/node-id records."""
    records: list[dict[str, Any]] = []
    for block in text.split("Sink Input #")[1:]:
        lines = block.splitlines()
        index = lines[0].strip()
        node_id: int | None = None
        name: str | None = None
        for line in lines[1:]:
            stripped = line.strip()
            if stripped.startswith("object.id ="):
                raw = stripped.split("=", 1)[1].strip().strip('"')
                if raw.isdigit():
                    node_id = int(raw)
            elif stripped.startswith("media.name =") and name is None:
                name = stripped.split("=", 1)[1].strip().strip('"')
        if index.isdigit() and node_id is not None:
            records.append({"index": index, "node_id": node_id, "name": name or f"stream {node_id}"})
    return records


def _node_ports(dump: list[dict[str, Any]], node_id: int) -> list[dict[str, Any]]:
    """Return the ports belonging to ``node_id`` in pw-dump order."""
    ports: list[dict[str, Any]] = []
    for obj in dump:
        if obj.get("type") != "PipeWire:Interface:Port":
            continue
        info = obj.get("info") or {}
        props = info.get("props") or {}
        try:
            owner = int(props.get("node.id"))
        except (TypeError, ValueError):
            continue
        if owner != node_id:
            continue
        ports.append({
            "id": obj.get("id"),
            "name": str(props.get("port.name") or ""),
            "direction": props.get("port.direction") or info.get("direction"),
        })
    return ports


def _link_streams_with_pw_link(
    dump: list[dict[str, Any]],
    stream: dict[str, Any],
    input_id: int,
) -> None:
    """Re-route one stream to AudioLab's sink by rewriting its PipeWire links."""
    stream_id = int(stream["id"])
    for obj in dump:
        if obj.get("type") != "PipeWire:Interface:Link":
            continue
        info = obj.get("info") or {}
        if info.get("output-node-id") != stream_id or info.get("input-node-id") == input_id:
            continue
        if obj.get("id") is not None:
            _run_command(["pw-link", "-d", str(obj["id"])], timeout=5.0)
    out_ports = [p for p in _node_ports(dump, stream_id) if p["direction"] == "out" and p["name"]]
    in_ports = [p for p in _node_ports(dump, input_id) if p["direction"] == "in" and p["name"]]
    if not out_ports or not in_ports:
        raise PipeWireError("AudioLab's EQ sink has no input ports to link the stream to.")

    def suffix(port_name: str) -> str:
        return port_name.rsplit("_", 1)[-1]

    by_suffix = {suffix(port["name"]): port["name"] for port in in_ports}
    for position, port in enumerate(out_ports):
        target_name = by_suffix.get(suffix(port["name"]))
        if target_name is None and position < len(in_ports):
            target_name = in_ports[position]["name"]
        if target_name is None:
            continue
        _run_command(
            ["pw-link", f"{stream['name']}:{port['name']}", f"{ENGINE_INPUT_NODE}:{target_name}"],
            timeout=5.0,
        )


STREAM_MOVE_TIMEOUT = 1.5


def _wait_for_stream_target(
    stream_id: int,
    target: str,
    wait_seconds: float | None = None,
) -> set[str]:
    """Wait until a moved stream is linked only to ``target``; return its final targets.

    WirePlumber re-routes a moved stream asynchronously (the old links are
    dropped and new ones created shortly after ``pactl move-sink-input``
    returns), so confirm the result instead of trusting the request.
    """
    if wait_seconds is None:
        wait_seconds = STREAM_MOVE_TIMEOUT
    deadline = time.monotonic() + wait_seconds
    while True:
        try:
            dump = _pw_dump()
        except PipeWireError:
            dump = []
        targets = _stream_link_targets(dump, stream_id)
        if targets == {target} or time.monotonic() >= deadline:
            return targets
        time.sleep(0.1)


def move_streams_to_audiolab() -> dict[str, Any]:
    """Route playback streams that sit on another sink through AudioLab's EQ.

    Streams already linked to AudioLab's sink are left alone.  PulseAudio-
    compatible streams (most desktop apps and games) are moved through
    ``pactl move-sink-input`` so WirePlumber's own routing policy follows;
    other PipeWire-native streams are re-linked with ``pw-link``.
    """
    _require_available()
    if not pipewire_available():
        return {"ok": True, "moved": [], "failed": [], "count": 0, "available": False}
    status = get_pipewire_status()
    if not status.get("running"):
        raise PipeWireError("AudioLab's PipeWire engine is not running.")
    dump = _pw_dump()
    input_node = _find_node(dump, ENGINE_INPUT_NODE, "Audio/Sink")
    if input_node is None or input_node.get("id") is None:
        raise PipeWireError("AudioLab's EQ sink is not present in PipeWire.")
    input_id = int(input_node["id"])
    output_node = _find_node(dump, ENGINE_OUTPUT_NODE)
    engine_output_id = int(output_node["id"]) if output_node and output_node.get("id") is not None else None

    candidates: list[dict[str, Any]] = []
    for obj in dump:
        entry = _node_entry(obj)
        if entry is None or entry["media_class"] != "Stream/Output/Audio":
            continue
        if entry.get("id") is None or int(entry["id"]) == engine_output_id:
            continue
        targets = _stream_link_targets(dump, int(entry["id"]))
        if not targets or targets == {ENGINE_INPUT_NODE}:
            continue
        candidates.append(entry)
    if not candidates:
        return {"ok": True, "moved": [], "failed": [], "count": 0}

    by_node: dict[int, dict[str, Any]] = {}
    if shutil.which("pactl"):
        try:
            listing = _run_command(["pactl", "list", "sink-inputs"], timeout=10.0, check=False)
        except PipeWireError:
            listing = None
        if listing is not None and listing.returncode == 0:
            for record in _parse_pactl_sink_inputs(listing.stdout):
                by_node[record["node_id"]] = record

    moved: list[str] = []
    failed: list[dict[str, str]] = []
    for stream in candidates:
        node_id = int(stream["id"])
        label = str(stream.get("description") or stream["name"])
        record = by_node.get(node_id)
        try:
            if record is not None:
                _run_command(["pactl", "move-sink-input", record["index"], ENGINE_INPUT_NODE], timeout=10.0)
            else:
                _link_streams_with_pw_link(dump, stream, input_id)
        except PipeWireError as error:
            failed.append({"name": label, "error": str(error)})
            continue
        targets = _wait_for_stream_target(node_id, ENGINE_INPUT_NODE)
        if targets == {ENGINE_INPUT_NODE}:
            moved.append(label)
        else:
            where = ", ".join(sorted(targets)) or "nowhere"
            failed.append({"name": label, "error": f"stream is still routed to {where}"})
    return {"ok": True, "moved": moved, "failed": failed, "count": len(moved)}


# ---------------------------------------------------------------------------
# Measured verification
# ---------------------------------------------------------------------------


def make_measurement_profile(base: EqualizerProfile, gain_db: float, label: str) -> EqualizerProfile:
    """Flat profile with a single 1 kHz band at ``gain_db`` (quiet/loud test)."""
    profile = EqualizerProfile(
        name=f"{base.name} [{label}]",
        device_id=base.device_id,
        graphic_gains=[0.0] * len(GRAPHIC_FREQUENCIES),
        parametric_bands=[],
        preamp_db=MEASURE_PREAMP_DB,
        source="pipewire_measurement",
        notes=base.notes,
    )
    index = min(range(len(GRAPHIC_FREQUENCIES)), key=lambda i: abs(GRAPHIC_FREQUENCIES[i] - TONE_HZ))
    profile.graphic_gains[index] = float(gain_db)
    return profile


def _goertzel_amplitude(samples: list[float], frequency: float, sample_rate: int) -> float:
    """Narrow-band amplitude of ``frequency`` in a real signal (Goertzel)."""
    count = len(samples)
    if count == 0:
        return 0.0
    k = round(frequency * count / sample_rate)
    omega = 2.0 * math.pi * k / count
    coeff = 2.0 * math.cos(omega)
    s1 = 0.0
    s2 = 0.0
    for value in samples:
        s0 = value + coeff * s1 - s2
        s2 = s1
        s1 = s0
    power = max(0.0, s1 * s1 + s2 * s2 - coeff * s1 * s2)
    return 2.0 * math.sqrt(power) / count


def _measure_tone_through_engine(target_sink: str, tone_path: Path, raw_path: Path) -> float:
    """Play the tone into AudioLab's sink, capture ``target_sink``'s monitor, return 1 kHz level in dBFS."""
    if raw_path.exists():
        raw_path.unlink()
    record_command = [
        "pw-cat", "--record", "--raw", "--target", target_sink,
        "--format", "f32", "--rate", "48000", "--channels", "2",
        "-P", "{ stream.capture.sink=true }", str(raw_path),
    ]
    with open(raw_path, "wb") as output, open(os.devnull, "wb") as devnull:
        recorder = subprocess.Popen(record_command, stdout=output, stderr=devnull, env=_runtime_env())
        try:
            time.sleep(MEASURE_RECORD_LEAD_SECONDS)
            try:
                subprocess.run(
                    ["pw-play", "--target", ENGINE_INPUT_NODE, str(tone_path)],
                    stdout=devnull, stderr=devnull, timeout=15.0, env=_runtime_env(),
                )
            except subprocess.TimeoutExpired as error:
                raise PipeWireError("playing the test tone timed out") from error
            time.sleep(MEASURE_RECORD_TAIL_SECONDS)
        finally:
            recorder.terminate()
            try:
                recorder.wait(timeout=3.0)
            except subprocess.TimeoutExpired:
                recorder.kill()
                recorder.wait(timeout=2.0)
    samples = array("f")
    with open(raw_path, "rb") as handle:
        samples.frombytes(handle.read())
    left = samples[0::2]  # stereo interleaved capture, left channel
    frames = len(left)
    block = 4800  # 0.1 s at 48 kHz
    if frames < block * 2:
        raise PipeWireError("the test tone could not be captured from the output device")
    best_start = 0
    best_energy = -1.0
    for start in range(0, frames - block, block):
        segment = left[start:start + block]
        energy = 0.0
        for value in segment:
            energy += value * value
        if energy > best_energy:
            best_energy = energy
            best_start = start
    window = 19200  # 0.4 s analysis window around the loudest part of the tone
    start = min(best_start + block, max(0, frames - window))
    analysis = [float(value) for value in left[start:start + window]]
    amplitude = _goertzel_amplitude(analysis, TONE_HZ, 48000)
    if amplitude <= 0.0:
        return -120.0
    return 20.0 * math.log10(amplitude)


def verify_pipewire_effect(
    base_profile: EqualizerProfile,
    *,
    progress: Any = None,
) -> dict[str, Any]:
    """Measure that AudioLab's PipeWire engine actually changes audio reaching the device.

    Applies a quiet (-12 dB @ 1 kHz) and a loud (+12 dB @ 1 kHz) test profile
    through the running engine, plays a 1 kHz tone into AudioLab's sink and
    captures the output device's monitor for each. A large level difference
    proves the engine is in the signal path. The profile that was running is
    restored afterwards (from the engine state, falling back to ``base_profile``).
    """
    _require_available()
    missing = [tool for tool in ("pw-play", "pw-cat") if not shutil.which(tool)]
    if missing:
        raise PipeWireError("PipeWire playback/capture tools missing: " + ", ".join(missing))

    def report(message: str, value: int) -> None:
        if progress is not None:
            try:
                progress(message, value)
            except Exception:
                pass

    status = get_pipewire_status()
    if not status.get("running"):
        raise PipeWireError(
            "AudioLab's PipeWire engine is not running. Click 'Apply to PipeWire' first, then measure again."
        )
    conflicting = diagnose_pipewire().get("conflicting_filters") or []
    if conflicting:
        raise PipeWireError(
            f"{', '.join(conflicting)} is running and may intercept AudioLab's engine output. "
            "Quit EasyEffects before measuring."
        )
    target_sink = status.get("target_sink")
    if not target_sink or target_sink == ENGINE_INPUT_NODE:
        raise PipeWireError("AudioLab's engine has no hardware output target to measure.")
    if _find_node(_pw_dump(), target_sink, "Audio/Sink") is None:
        raise PipeWireError(f"Output device '{target_sink}' is not present in PipeWire.")

    state = _load_state()
    original: EqualizerProfile | None = None
    if isinstance(state.get("profile_dict"), dict):
        try:
            original = EqualizerProfile.from_dict(state["profile_dict"])
        except (KeyError, TypeError, ValueError):
            original = None
    if original is None:
        original = EqualizerProfile.from_dict(base_profile.to_dict())

    results: dict[str, float] = {}
    failure: Exception | None = None
    restore_error: str | None = None
    report("Preparing measured check...", 5)
    try:
        with tempfile.TemporaryDirectory(prefix="audiolab-verify-") as directory:
            tone_path = Path(directory) / "verify-1000hz.wav"
            from audiolab.services.calibration import write_test_tone

            write_test_tone(tone_path, int(TONE_HZ), MEASURE_TONE_GAIN_DB, seconds=MEASURE_TONE_SECONDS)
            for label, gain, value in (
                ("quiet", MEASURE_QUIET_GAIN_DB, 20),
                ("loud", MEASURE_LOUD_GAIN_DB, 60),
            ):
                report(f"Applying {label} test profile ({gain:+.0f} dB @ 1 kHz)...", value - 10)
                apply_profile(make_measurement_profile(original, gain, f"measure {label}"), target_sink=target_sink)
                report(f"Playing a 1 kHz tone ({label}) and capturing the output device...", value)
                results[label] = _measure_tone_through_engine(
                    target_sink, tone_path, Path(directory) / f"capture-{label}.raw"
                )
    except Exception as error:
        failure = error
    finally:
        report("Restoring your profile...", 90)
        try:
            # Keep the device the check ran against; without target_sink the
            # restore falls back to whatever PipeWire made default while the
            # engine was restarting (e.g. HDMI instead of the tested speaker).
            apply_profile(original, target_sink=target_sink)
        except Exception as error:
            restore_error = str(error)
    if restore_error:
        raise PipeWireError(
            f"Measured check finished but failed to restore your profile: {restore_error}"
        )
    if failure is not None:
        if isinstance(failure, PipeWireError):
            raise failure
        raise PipeWireError(str(failure)) from failure
    difference = results["loud"] - results["quiet"]
    report("Done", 100)
    return {
        "ok": True,
        "passed": difference >= MEASURE_PASS_DIFFERENCE_DB,
        "quiet_db": round(results["quiet"], 2),
        "loud_db": round(results["loud"], 2),
        "difference_db": round(difference, 2),
        "threshold_db": MEASURE_PASS_DIFFERENCE_DB,
        "target_sink": target_sink,
        "profile": original.name,
        "restored": True,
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
    apply_parser.add_argument("--no-service", action="store_true", help="run a direct child process instead of the systemd user service")

    sub.add_parser("bypass", help="stop the engine and restore the previous default sink")
    sub.add_parser("poststart", help="systemd hook: restore AudioLab's default sink after a service start")
    sub.add_parser("devices", help="list output devices a profile can target")
    sub.add_parser("move-streams", help="move playing apps that use another sink through AudioLab's EQ")

    verify_parser = sub.add_parser(
        "verify", help="play a 1 kHz tone and measure that the running engine changes it"
    )
    verify_parser.add_argument(
        "profile", nargs="?",
        help="fallback profile JSON to restore when the engine state has none (or - for stdin)",
    )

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
                    use_service=False if args.no_service else None,
                )
            )
        elif args.command == "bypass":
            _print_json(bypass_engine())
        elif args.command == "poststart":
            return poststart()
        elif args.command == "devices":
            _print_json(list_output_devices())
        elif args.command == "move-streams":
            _print_json(move_streams_to_audiolab())
        elif args.command == "verify":
            fallback = _load_profile_file(args.profile) if args.profile else EqualizerProfile("Default", "unknown")
            result = verify_pipewire_effect(
                fallback,
                progress=lambda message, value: print(f"[{value:3d}%] {message}", file=sys.stderr),
            )
            _print_json(result)
            return 0 if result.get("passed") else 2
        elif args.command == "render":
            profile = _load_profile_file(args.profile, args.profile_name)
            sys.stdout.write(render_filter_chain(profile, target_sink=args.target_sink))
    except (PipeWireError, ValueError, OSError, json.JSONDecodeError) as error:
        print(f"error: {error}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
