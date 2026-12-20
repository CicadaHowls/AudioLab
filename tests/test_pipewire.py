import json
import math
import re
import subprocess

import pytest

from audiolab.integrations import pipewire
from audiolab.models.profile import EqualizerProfile, PeakingBand


def _node(node_id, name, media_class):
    return {
        "id": node_id,
        "type": "PipeWire:Interface:Node",
        "info": {
            "props": {
                "node.name": name,
                "media.class": media_class,
                "node.description": name,
            }
        },
    }


def _metadata(sink_name):
    return {
        "id": 40,
        "type": "PipeWire:Interface:Metadata",
        "props": {"metadata.name": "default"},
        "metadata": [
            {"key": "default.audio.source", "value": {"name": "hw-source"}},
            {"key": "default.audio.sink", "value": {"name": sink_name}},
        ],
    }


def test_render_builds_preamp_active_bands_and_links():
    profile = EqualizerProfile(
        "Gaming",
        "arctis_nova_7",
        [3.0] + [0.0] * 9,
        parametric_bands=[
            PeakingBand(250.0, -2.5, 2.0),
            PeakingBand(500.0, 4.0, 1.0, enabled=False),
            PeakingBand(2000.0, 0.0, 1.0),
        ],
        preamp_db=-6.0,
    )
    text = pipewire.render_filter_chain(profile)

    assert "libpipewire-module-filter-chain" in text
    assert "libpipewire-module-protocol-native" in text
    assert f'node.name        = "{pipewire.ENGINE_INPUT_NODE}"' in text
    assert f'node.name        = "{pipewire.ENGINE_OUTPUT_NODE}"' in text
    assert f'media.class      = "Audio/Sink"' in text
    assert "node.passive     = true" in text

    assert "name = preamp" in text
    assert "label = bq_raw" in text
    match = re.search(r"b0 = ([0-9.eE+-]+)", text)
    assert match is not None
    assert float(match.group(1)) == pytest.approx(10.0 ** (-6.0 / 20.0), rel=1e-6)

    # 31 Hz graphic band, 250 Hz parametric band; zero-gain and disabled bands omitted.
    assert '"Freq" = 31 "Q" = 1.4 "Gain" = 3' in text
    assert '"Freq" = 250 "Q" = 2 "Gain" = -2.5' in text
    assert '"Freq" = 500' not in text
    assert '"Freq" = 2000' not in text
    assert "name = band_2" in text
    assert "name = band_3" not in text
    assert '{ output = "preamp:Out" input = "band_1:In" }' in text
    assert '{ output = "band_1:Out" input = "band_2:In" }' in text
    assert "Active peaking bands: 2" in text


def test_flat_profile_is_unity_gain_without_peaking_nodes():
    text = pipewire.render_filter_chain(EqualizerProfile("Flat", "device"))
    assert "label = bq_peaking" not in text
    assert "name = band_" not in text
    assert "links = [" not in text
    match = re.search(r"b0 = ([0-9.eE+-]+)", text)
    assert match is not None
    assert float(match.group(1)) == pytest.approx(1.0)
    assert "Active peaking bands: 0" in text


def test_target_sink_is_escaped_and_pins_playback():
    profile = EqualizerProfile("Test", "device")
    target = 'alsa_output.usb-"quoted"'
    text = pipewire.render_filter_chain(profile, target_sink=target)
    assert f"target.object    = {json.dumps(target)}" in text
    assert "target.object" not in pipewire.render_filter_chain(profile)


def test_render_validates_profile_ranges_and_shape():
    with pytest.raises(ValueError, match="graphic_gains"):
        pipewire.render_filter_chain(EqualizerProfile("Bad", "device", [0.0] * 9))
    with pytest.raises(ValueError, match="graphic gain"):
        pipewire.render_filter_chain(EqualizerProfile("Bad", "device", [13.0] + [0.0] * 9))
    with pytest.raises(ValueError, match="preamp_db"):
        pipewire.render_filter_chain(EqualizerProfile("Bad", "device", preamp_db=13.0))
    with pytest.raises(ValueError, match="q"):
        pipewire.render_filter_chain(
            EqualizerProfile("Bad", "device", parametric_bands=[PeakingBand(1000, 2, 11.0)])
        )


def test_make_flat_profile_keeps_device_and_removes_gains():
    original = EqualizerProfile(
        "Mine",
        "momentum_5",
        [2.0] * 10,
        parametric_bands=[PeakingBand(1000, 2.0)],
        preamp_db=-4.0,
    )
    flat = pipewire.make_flat_profile(original)
    assert flat.name == "Mine (bypass)"
    assert flat.device_id == "momentum_5"
    assert flat.preamp_db == 0.0
    assert flat.graphic_gains == [0.0] * 10
    assert flat.parametric_bands == []


def test_default_sink_parsing_accepts_object_or_json_string():
    dump_obj = [
        {"type": "PipeWire:Interface:Metadata", "props": {"metadata.name": "other"},
         "metadata": [{"key": "default.audio.sink", "value": {"name": "wrong"}}]},
        _metadata("alsa_output.usb-headset"),
    ]
    assert pipewire.get_default_sink(dump_obj) == "alsa_output.usb-headset"

    dump_str = [
        {"type": "PipeWire:Interface:Metadata", "props": {"metadata.name": "default"},
         "metadata": [{"key": "default.audio.sink", "value": '{"name": "alsa_output.hdmi"}'}]},
    ]
    assert pipewire.get_default_sink(dump_str) == "alsa_output.hdmi"


def test_find_nodes_filters_by_name_and_media_class():
    dump = [
        _node(1, pipewire.ENGINE_INPUT_NODE, "Audio/Sink"),
        _node(2, pipewire.ENGINE_OUTPUT_NODE, "Stream/Output/Audio"),
        _node(3, pipewire.ENGINE_INPUT_NODE, "Audio/Source"),
    ]
    assert pipewire._find_node(dump, pipewire.ENGINE_INPUT_NODE, "Audio/Sink")["id"] == 1
    assert len(pipewire._find_nodes(dump, pipewire.ENGINE_INPUT_NODE)) == 2
    assert pipewire._find_node(dump, pipewire.ENGINE_OUTPUT_NODE)["id"] == 2


class _FakeProc:
    def __init__(self, pid=4242):
        self.pid = pid
        self.returncode = None

    def poll(self):
        return self.returncode

    def terminate(self):
        self.returncode = -15

    def kill(self):
        self.returncode = -9

    def wait(self, timeout=None):
        return self.returncode


def _install_fake_pipewire(monkeypatch, *, fail_default_wait=False, fail_launch=False):
    """Fake just enough of PipeWire for apply/bypass tests without touching audio."""
    hardware = "alsa_output.usb-headset"
    state = {
        "default_id": 47,
        "procs": {},
        "commands": [],
        "configs": [],
    }
    names_by_id = {47: hardware, 107: pipewire.ENGINE_INPUT_NODE}

    def fake_dump():
        active = [proc for proc in state["procs"].values() if proc.poll() is None]
        objects = []
        if active:
            objects.append(_node(107, pipewire.ENGINE_INPUT_NODE, "Audio/Sink"))
            objects.append(_node(108, pipewire.ENGINE_OUTPUT_NODE, "Stream/Output/Audio"))
        objects.append(_node(47, hardware, "Audio/Sink"))
        objects.append(_metadata(names_by_id[state["default_id"]]))
        return objects

    def fake_run(command, *, timeout=10.0, check=True):
        state["commands"].append(tuple(command))
        if command[:2] == ["wpctl", "set-default"]:
            state["default_id"] = int(command[2])
            return subprocess.CompletedProcess(command, 0, "", "")
        if command[:2] == ["pipewire", "--version"]:
            return subprocess.CompletedProcess(command, 0, "pipewire\nCompiled with libpipewire 1.6.12\n", "")
        return subprocess.CompletedProcess(command, 0, "", "")

    def fake_launch(config_path, log_path, profile_name):
        state["configs"].append(config_path.read_text(encoding="utf-8"))
        if fail_launch:
            proc = _FakeProc(pid=4242)
            proc.returncode = 1
            state["procs"][proc.pid] = proc
            return proc
        proc = _FakeProc()
        state["procs"][proc.pid] = proc
        pipewire._ENGINE_PROCESSES[proc.pid] = proc
        return proc

    def fake_is_our_engine(pid, config_path_override=None):
        proc = state["procs"].get(pid)
        return bool(proc is not None and proc.poll() is None)

    monkeypatch.setattr(pipewire, "_require_available", lambda: None)
    monkeypatch.setattr(pipewire, "pipewire_available", lambda: True)
    monkeypatch.setattr(pipewire, "_pw_dump", fake_dump)
    monkeypatch.setattr(pipewire, "_run_command", fake_run)
    monkeypatch.setattr(pipewire, "_launch_engine", fake_launch)
    monkeypatch.setattr(pipewire, "_is_our_engine", fake_is_our_engine)
    if fail_default_wait:
        real_wait = pipewire._wait_for_default_sink

        def fake_wait(expected, wait_seconds):
            if expected == pipewire.ENGINE_INPUT_NODE:
                raise pipewire.PipeWireError("simulated default switch failure")
            return real_wait(expected, wait_seconds)

        monkeypatch.setattr(pipewire, "_wait_for_default_sink", fake_wait)
    return state, hardware


def test_apply_and_bypass_lifecycle(monkeypatch):
    state, hardware = _install_fake_pipewire(monkeypatch)
    profile = EqualizerProfile("Game", "arctis_nova_7", [2.0] + [0.0] * 9, preamp_db=-2.0)

    status = pipewire.apply_profile(profile, make_default=True, wait_seconds=0.5)

    assert status["ok"] is True
    assert status["running"] is True
    assert status["pid"] == 4242
    assert status["profile"] == "Game"
    assert status["previous_default_sink"] == hardware
    assert status["default_sink"] == pipewire.ENGINE_INPUT_NODE
    assert status["is_default_sink"] is True
    assert status["input_node_present"] and status["output_node_present"]
    assert len(status["nodes"]) == 2

    config_text = pipewire.engine_config_path().read_text(encoding="utf-8")
    assert "Profile: Game" in config_text
    assert f'target.object    = "{hardware}"' in config_text
    assert ("wpctl", "set-default", "107") in state["commands"]

    saved = json.loads(pipewire.engine_state_path().read_text(encoding="utf-8"))
    assert saved["pid"] == 4242
    assert saved["previous_default_sink"] == hardware
    assert saved["active_bands"] == 1

    result = pipewire.bypass_engine()

    assert result == {"ok": True, "stopped": True, "restored_default_sink": hardware}
    assert pipewire.get_default_sink(pipewire._pw_dump()) == hardware
    assert ("wpctl", "set-default", "47") in state["commands"]
    assert not pipewire.engine_state_path().exists()
    assert pipewire.get_pipewire_status()["running"] is False
    assert pipewire.get_pipewire_status()["default_sink"] == hardware


def test_reapply_preserves_original_previous_default(monkeypatch):
    state, hardware = _install_fake_pipewire(monkeypatch)
    first = EqualizerProfile("One", "device", preamp_db=-2.0)
    second = EqualizerProfile("Two", "device", [1.0] + [0.0] * 9)

    pipewire.apply_profile(first, wait_seconds=0.5)
    status = pipewire.apply_profile(second, wait_seconds=0.5)

    assert state["default_id"] == 107
    assert status["previous_default_sink"] == hardware
    assert pipewire.engine_state_path().exists()
    config_text = pipewire.engine_config_path().read_text(encoding="utf-8")
    assert "Profile: Two" in config_text
    assert f'target.object    = "{hardware}"' in config_text

    result = pipewire.bypass_engine()
    assert result["restored_default_sink"] == hardware
    assert state["default_id"] == 47


def test_apply_explicit_target_keeps_default_unchanged(monkeypatch):
    state, hardware = _install_fake_pipewire(monkeypatch)
    profile = EqualizerProfile("Testing", "device", [1.0] + [0.0] * 9)

    status = pipewire.apply_profile(
        profile,
        make_default=False,
        target_sink="audiolab_test_null",
        wait_seconds=0.5,
    )

    assert status["ok"] is True
    assert status["default_sink"] == hardware
    assert status["is_default_sink"] is False
    assert status["previous_default_sink"] == hardware
    config_text = pipewire.engine_config_path().read_text(encoding="utf-8")
    assert 'target.object    = "audiolab_test_null"' in config_text
    assert ("wpctl", "set-default", "107") not in state["commands"]

    result = pipewire.bypass_engine()
    assert result["stopped"] is True
    assert result["restored_default_sink"] is None
    assert state["default_id"] == 47


def test_apply_rejects_own_sink_as_target(monkeypatch):
    _install_fake_pipewire(monkeypatch)
    with pytest.raises(pipewire.PipeWireError, match="own sink"):
        pipewire.apply_profile(
            EqualizerProfile("Loop", "device"),
            make_default=False,
            target_sink=pipewire.ENGINE_INPUT_NODE,
            wait_seconds=0.5,
        )


def test_apply_failure_restores_default_and_clears_state(monkeypatch):
    state, hardware = _install_fake_pipewire(monkeypatch, fail_default_wait=True)
    profile = EqualizerProfile("Broken", "device", [1.0] + [0.0] * 9)

    with pytest.raises(pipewire.PipeWireError, match="simulated default switch failure"):
        pipewire.apply_profile(profile, wait_seconds=0.5)

    assert state["default_id"] == 47
    assert not pipewire.engine_state_path().exists()
    assert all(proc.poll() is not None for proc in state["procs"].values())


def test_apply_early_engine_exit_reports_error_without_state(monkeypatch):
    state, _ = _install_fake_pipewire(monkeypatch, fail_launch=True)
    profile = EqualizerProfile("Broken", "device", [1.0] + [0.0] * 9)

    with pytest.raises(pipewire.PipeWireError, match="exited early with code 1"):
        pipewire.apply_profile(profile, wait_seconds=0.5)

    assert not pipewire.engine_state_path().exists()
    assert all(proc.poll() is not None for proc in state["procs"].values())


def test_status_reports_missing_tools_gracefully(monkeypatch):
    monkeypatch.setattr(pipewire, "pipewire_available", lambda: False)
    status = pipewire.get_pipewire_status()
    assert status["available"] is False
    assert status["running"] is False
    assert status["default_sink"] is None
    assert pipewire.bypass_engine() == {
        "ok": True,
        "stopped": False,
        "restored_default_sink": None,
        "available": False,
    }
