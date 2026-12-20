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


def _link(output_node_id, input_node_id):
    return {
        "id": 900 + output_node_id,
        "type": "PipeWire:Interface:Link",
        "info": {"output-node-id": output_node_id, "input-node-id": input_node_id, "state": "active"},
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


def _install_fake_pipewire(monkeypatch, *, fail_default_wait=False, fail_launch=False, link_to=None):
    """Fake just enough of PipeWire for apply/bypass tests without touching audio."""
    hardware = "alsa_output.usb-headset"
    state = {
        "default_id": 47,
        "procs": {},
        "commands": [],
        "configs": [],
        "sinks": {47: hardware, 60: "audiolab_test_null", 77: "easyeffects_sink"},
        "link_to": 47 if link_to is None else link_to,
    }
    names_by_id = {47: hardware, 107: pipewire.ENGINE_INPUT_NODE}

    def fake_dump():
        active = [proc for proc in state["procs"].values() if proc.poll() is None]
        objects = []
        if active:
            objects.append(_node(107, pipewire.ENGINE_INPUT_NODE, "Audio/Sink"))
            objects.append(_node(108, pipewire.ENGINE_OUTPUT_NODE, "Stream/Output/Audio"))
            if state["link_to"]:
                objects.append(_link(108, state["link_to"]))
        for sink_id, sink_name in state["sinks"].items():
            objects.append(_node(sink_id, sink_name, "Audio/Sink"))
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
    monkeypatch.setattr(pipewire, "systemd_user_available", lambda: False)
    monkeypatch.setattr(pipewire, "_pw_dump", fake_dump)
    monkeypatch.setattr(pipewire, "_run_command", fake_run)
    monkeypatch.setattr(pipewire, "_launch_engine", fake_launch)
    monkeypatch.setattr(pipewire, "_is_our_engine", fake_is_our_engine)
    monkeypatch.setattr(pipewire, "_find_engine_pids", lambda *args, **kwargs: [])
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
    state, hardware = _install_fake_pipewire(monkeypatch, link_to=60)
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


def test_apply_fails_when_engine_output_is_intercepted(monkeypatch):
    """A smart filter (e.g. EasyEffects) grabbing the output must abort apply."""
    state, _ = _install_fake_pipewire(monkeypatch, link_to=77)
    profile = EqualizerProfile("Loop", "device", [1.0] + [0.0] * 9)

    with pytest.raises(pipewire.PipeWireError, match="intercepted"):
        pipewire.apply_profile(profile, wait_seconds=0.5)

    assert state["default_id"] == 47
    assert ("wpctl", "set-default", "107") not in state["commands"]
    assert not pipewire.engine_state_path().exists()
    assert all(proc.poll() is not None for proc in state["procs"].values())


def test_apply_fails_when_output_link_never_appears(monkeypatch):
    state, _ = _install_fake_pipewire(monkeypatch, link_to=0)  # no link at all
    profile = EqualizerProfile("Unlinked", "device", [1.0] + [0.0] * 9)

    with pytest.raises(pipewire.PipeWireError, match="not linked"):
        pipewire.apply_profile(
            profile, make_default=False, target_sink="missing-sink", wait_seconds=0.2
        )

    assert not pipewire.engine_state_path().exists()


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


def _install_fake_service(monkeypatch, *, fail_restart=False):
    """Fake the systemd user service lifecycle without touching the real manager."""
    hardware = "alsa_output.usb-headset"
    state = {
        "active": False,
        "enabled": False,
        "pid": 5150,
        "default_id": 47,
        "commands": [],
    }

    def fake_dump():
        objects = []
        if state["active"]:
            objects.append(_node(107, pipewire.ENGINE_INPUT_NODE, "Audio/Sink"))
            objects.append(_node(108, pipewire.ENGINE_OUTPUT_NODE, "Stream/Output/Audio"))
            objects.append(_link(108, 47))
        objects.append(_node(47, hardware, "Audio/Sink"))
        default_name = pipewire.ENGINE_INPUT_NODE if state["default_id"] == 107 else hardware
        objects.append(_metadata(default_name))
        return objects

    def fake_run(command, *, timeout=10.0, check=True):
        state["commands"].append(tuple(command))
        returncode, out, err = 0, "", ""
        if command[:2] == ["wpctl", "set-default"]:
            state["default_id"] = int(command[2])
        elif command[:3] == ["systemctl", "--user", "restart"]:
            if fail_restart:
                returncode, err = 1, "Job for audiolab-eq.service failed."
            else:
                state["active"] = True
        elif command[:3] == ["systemctl", "--user", "stop"]:
            state["active"] = False
        elif command[:3] == ["systemctl", "--user", "enable"]:
            state["enabled"] = True
        elif command[:4] == ["systemctl", "--user", "disable", "--now"]:
            state["active"] = False
            state["enabled"] = False
        if check and returncode != 0:
            raise pipewire.PipeWireError(f"{' '.join(command)} failed ({returncode}): {err}")
        return subprocess.CompletedProcess(command, returncode, out, err)

    def fake_is_our_engine(pid, config_path_override=None):
        return bool(state["active"] and pid == state["pid"])

    monkeypatch.setattr(pipewire, "_require_available", lambda: None)
    monkeypatch.setattr(pipewire, "pipewire_available", lambda: True)
    monkeypatch.setattr(pipewire, "systemd_user_available", lambda: True)
    monkeypatch.setattr(pipewire, "_service_active", lambda: state["active"])
    monkeypatch.setattr(pipewire, "_service_enabled", lambda: state["enabled"])
    monkeypatch.setattr(
        pipewire,
        "_service_main_pid",
        lambda: state["pid"] if state["active"] else None,
    )
    monkeypatch.setattr(
        pipewire,
        "_service_query",
        lambda: {
            "active": state["active"],
            "enabled": state["enabled"],
            "main_pid": state["pid"] if state["active"] else None,
        },
    )
    monkeypatch.setattr(pipewire, "_pw_dump", fake_dump)
    monkeypatch.setattr(pipewire, "_run_command", fake_run)
    monkeypatch.setattr(pipewire, "_is_our_engine", fake_is_our_engine)
    monkeypatch.setattr(pipewire, "_find_engine_pids", lambda *args, **kwargs: [])

    def fail_launch(*args, **kwargs):
        raise AssertionError("direct process launch must not be used in service mode")

    monkeypatch.setattr(pipewire, "_launch_engine", fail_launch)
    return state, hardware


def test_render_service_unit_runs_engine_and_hook():
    pipewire.engine_config_path().parent.mkdir(parents=True, exist_ok=True)
    text = pipewire.render_service_unit("My Profile")
    assert "Description=AudioLab PipeWire EQ engine" in text
    assert f"ExecStart=\"{pytest.importorskip('shutil').which('pipewire') or '/usr/bin/pipewire'}\"" in text
    assert f"-c \"{pipewire.engine_config_path()}\"" in text
    assert "ExecStartPost=" in text and "-m audiolab.integrations.pipewire poststart" in text
    assert "Restart=on-failure" in text
    assert "WantedBy=default.target" in text
    assert "PartOf=pipewire.service" in text
    assert "Environment=PYTHONPATH=" in text


def test_apply_and_bypass_with_systemd_service(monkeypatch):
    state, hardware = _install_fake_service(monkeypatch)
    profile = EqualizerProfile("Service Game", "arctis_nova_7", [2.0] + [0.0] * 9, preamp_db=-2.0)

    status = pipewire.apply_profile(profile, wait_seconds=0.5)

    assert status["ok"] is True
    assert status["running"] is True
    assert status["pid"] == 5150
    assert status["mode"] == "service"
    assert status["service_active"] is True
    assert status["service_enabled"] is True
    assert pipewire.engine_unit_path().exists()
    unit = pipewire.engine_unit_path().read_text(encoding="utf-8")
    assert "<disabled>" not in unit
    assert "Service Game" in unit
    saved = json.loads(pipewire.engine_state_path().read_text(encoding="utf-8"))
    assert saved["mode"] == "service" and saved["pid"] == 5150
    log_text = pipewire.engine_log_path().read_text(encoding="utf-8")
    assert "# AudioLab PipeWire engine started" in log_text
    assert "# Profile: Service Game (systemd user service)" in log_text
    assert f"journalctl --user -u {pipewire.ENGINE_UNIT_NAME}" in log_text
    assert state["active"] and state["enabled"]
    assert ("systemctl", "--user", "daemon-reload") in state["commands"]
    assert ("systemctl", "--user", "enable", pipewire.ENGINE_UNIT_NAME) in state["commands"]
    assert ("systemctl", "--user", "restart", pipewire.ENGINE_UNIT_NAME) in state["commands"]

    result = pipewire.bypass_engine()

    assert result["stopped"] is True
    assert result["restored_default_sink"] == hardware
    assert ("systemctl", "--user", "disable", "--now", pipewire.ENGINE_UNIT_NAME) in state["commands"]
    assert not state["active"] and not state["enabled"]
    assert state["default_id"] == 47
    assert not pipewire.engine_state_path().exists()
    after = pipewire.get_pipewire_status()
    assert after["running"] is False and after["service_active"] is False


def test_service_apply_failure_disables_unit_and_clears_state(monkeypatch):
    state, _ = _install_fake_service(monkeypatch, fail_restart=True)
    profile = EqualizerProfile("Broken", "device", [1.0] + [0.0] * 9)

    with pytest.raises(pipewire.PipeWireError, match="failed"):
        pipewire.apply_profile(profile, wait_seconds=0.5)

    assert ("systemctl", "--user", "disable", "--now", pipewire.ENGINE_UNIT_NAME) in state["commands"]
    assert not state["active"] and not state["enabled"]
    assert state["default_id"] == 47
    assert not pipewire.engine_state_path().exists()


def test_service_status_tracks_main_pid_after_restart(monkeypatch):
    state, _ = _install_fake_service(monkeypatch)
    pipewire._atomic_write_text(
        pipewire.engine_state_path(),
        json.dumps({"pid": 9999, "mode": "service", "profile": "Old", "make_default": True,
                    "previous_default_sink": "alsa_output.usb-headset"}),
    )
    state["active"] = True
    status = pipewire.get_pipewire_status()
    assert status["running"] is True
    assert status["pid"] == 5150
    assert status["profile"] == "Old"


def test_poststart_restores_default_only_when_expected(monkeypatch):
    state, hardware = _install_fake_service(monkeypatch)
    state["active"] = True
    pipewire._atomic_write_text(
        pipewire.engine_state_path(),
        json.dumps({
            "pid": 5150, "mode": "service", "profile": "P", "make_default": True,
            "previous_default_sink": hardware, "target_sink": hardware,
        }),
    )

    assert pipewire.poststart() == 0
    assert state["default_id"] == 107
    assert ("wpctl", "set-default", "107") in state["commands"]

    # If the user chose a different sink meanwhile, poststart must not override it.
    state["commands"].clear()
    state["default_id"] = 47
    other = "alsa_output.hdmi"
    original_dump = pipewire._pw_dump

    def dump_with_other_default():
        dump = original_dump()
        for item in dump:
            if item.get("type") == "PipeWire:Interface:Metadata":
                for entry in item.get("metadata", []):
                    if entry.get("key") == "default.audio.sink":
                        entry["value"] = {"name": other}
        return dump

    monkeypatch.setattr(pipewire, "_pw_dump", dump_with_other_default)
    assert pipewire.poststart() == 0
    assert not any(cmd[:2] == ("wpctl", "set-default") for cmd in state["commands"])


def test_diagnose_reports_conflicting_smart_filter(monkeypatch):
    monkeypatch.setattr(pipewire.shutil, "which", lambda name: f"/usr/bin/{name}")
    monkeypatch.setattr(
        pipewire,
        "_run_command",
        lambda command, **kwargs: subprocess.CompletedProcess(command, 0, "PipeWire 1.6.12\n", ""),
    )
    monkeypatch.setattr(
        pipewire,
        "get_pipewire_status",
        lambda: {"available": True, "running": False, "default_sink": "alsa_output.usb-headset"},
    )
    easyeffects = _node(77, "easyeffects_sink", "Audio/Sink")
    easyeffects["info"]["props"]["application.id"] = "com.github.wwmm.easyeffects"
    monkeypatch.setattr(
        pipewire,
        "_pw_dump",
        lambda: [easyeffects, _node(47, "alsa_output.usb-headset", "Audio/Sink")],
    )

    diag = pipewire.diagnose_pipewire()

    assert diag["ok"] is True
    assert diag["conflicting_filters"] == ["easyeffects_sink"]

    monkeypatch.setattr(pipewire, "_pw_dump", lambda: [_node(47, "alsa_output.usb-headset", "Audio/Sink")])
    assert pipewire.diagnose_pipewire()["conflicting_filters"] == []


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


def test_goertzel_measures_sine_amplitude():
    samples = [0.1 * math.sin(2 * math.pi * 1000 * i / 48000) for i in range(19200)]

    assert pipewire._goertzel_amplitude(samples, 1000.0, 48000) == pytest.approx(0.1, rel=0.02)
    assert pipewire._goertzel_amplitude(samples, 400.0, 48000) < 0.005


def test_make_measurement_profile_sets_single_1k_band():
    base = EqualizerProfile("Music", "arctis_nova_7", [1.0] * 10, preamp_db=-2.0)

    quiet = pipewire.make_measurement_profile(base, -12.0, "measure quiet")
    loud = pipewire.make_measurement_profile(base, 12.0, "measure loud")
    index = pipewire.GRAPHIC_FREQUENCIES.index(1000)

    assert quiet.name == "Music [measure quiet]"
    assert quiet.graphic_gains[index] == -12.0
    assert sum(1 for gain in quiet.graphic_gains if gain) == 1
    assert loud.graphic_gains[index] == 12.0
    assert quiet.preamp_db == pipewire.MEASURE_PREAMP_DB
    assert loud.source == "pipewire_measurement"
    assert base.graphic_gains == [1.0] * 10


def test_apply_profile_saves_profile_dict_in_state(monkeypatch):
    _install_fake_service(monkeypatch)
    profile = EqualizerProfile("Music Pop", "arctis_nova_7", [1.0] * 5 + [0.0] * 5, preamp_db=-1.5)

    status = pipewire.apply_profile(profile)

    saved = json.loads(pipewire.engine_state_path().read_text())
    assert saved["profile_dict"]["name"] == "Music Pop"
    assert saved["profile_dict"]["graphic_gains"][0] == 1.0
    assert saved["profile_dict"]["preamp_db"] == -1.5
    assert status["profile_dict"]["name"] == "Music Pop"


def test_verify_pipewire_effect_measures_quiet_loud_and_restores(monkeypatch):
    _, hardware = _install_fake_service(monkeypatch)
    original = EqualizerProfile("Personal", "arctis_nova_7", [0.0, 2.0] + [0.0] * 8, preamp_db=-2.0)
    pipewire.apply_profile(original)
    applied = []
    real_apply = pipewire.apply_profile

    def tracking_apply(profile, **kwargs):
        applied.append(profile.name)
        return real_apply(profile, **kwargs)

    levels = iter([-44.0, -20.0])
    captured = []
    monkeypatch.setattr(pipewire, "apply_profile", tracking_apply)
    monkeypatch.setattr(pipewire.shutil, "which", lambda tool: f"/usr/bin/{tool}")
    monkeypatch.setattr(
        pipewire, "_measure_tone_through_engine",
        lambda target_sink, tone_path, raw_path: captured.append((target_sink, tone_path.name)) or next(levels),
    )

    result = pipewire.verify_pipewire_effect(EqualizerProfile("Fallback", "arctis_nova_7"))

    assert result["passed"] is True
    assert result["quiet_db"] == -44.0
    assert result["loud_db"] == -20.0
    assert result["difference_db"] == 24.0
    assert result["threshold_db"] == pipewire.MEASURE_PASS_DIFFERENCE_DB
    assert result["target_sink"] == hardware
    assert result["profile"] == "Personal"
    assert result["restored"] is True
    assert applied == ["Personal [measure quiet]", "Personal [measure loud]", "Personal"]
    assert captured == [(hardware, "verify-1000hz.wav"), (hardware, "verify-1000hz.wav")]
    saved = json.loads(pipewire.engine_state_path().read_text())
    assert saved["profile_dict"]["name"] == "Personal"
    assert saved["profile_dict"]["preamp_db"] == -2.0
    assert pipewire.get_pipewire_status()["running"] is True


def test_verify_pipewire_effect_fails_when_engine_not_running(monkeypatch):
    _install_fake_service(monkeypatch)
    monkeypatch.setattr(pipewire.shutil, "which", lambda tool: f"/usr/bin/{tool}")

    with pytest.raises(pipewire.PipeWireError, match="not running"):
        pipewire.verify_pipewire_effect(EqualizerProfile("Fallback", "arctis_nova_7"))


def test_verify_pipewire_effect_restores_after_capture_failure(monkeypatch):
    _install_fake_service(monkeypatch)
    original = EqualizerProfile("Personal", "arctis_nova_7", [0.0, 2.0] + [0.0] * 8, preamp_db=-2.0)
    pipewire.apply_profile(original)
    monkeypatch.setattr(pipewire.shutil, "which", lambda tool: f"/usr/bin/{tool}")

    def broken_capture(target_sink, tone_path, raw_path):
        raise pipewire.PipeWireError("the test tone could not be captured from the output device")

    monkeypatch.setattr(pipewire, "_measure_tone_through_engine", broken_capture)

    with pytest.raises(pipewire.PipeWireError, match="could not be captured"):
        pipewire.verify_pipewire_effect(EqualizerProfile("Fallback", "arctis_nova_7"))

    saved = json.loads(pipewire.engine_state_path().read_text())
    assert saved["profile_dict"]["name"] == "Personal"
    assert saved["preamp_db"] == -2.0
    assert pipewire.get_pipewire_status()["running"] is True


def test_set_running_eq_updates_band_gains_and_volume_in_place(monkeypatch):
    state, _ = _install_fake_service(monkeypatch)
    profile = EqualizerProfile(
        "Music", "arctis_nova_7",
        [2.0, 0.0, 0.0, 0.0, 0.0, -12.0, 0.0, 0.0, 0.0, 0.0],
        preamp_db=-2.0,
    )
    pipewire.apply_profile(profile)
    state["commands"].clear()

    flat = pipewire.set_running_eq(profile, flat=True)

    commands = state["commands"]
    # Only pw-cli set-param calls: no restart, no service change, no apply.
    assert all(command[0] == "pw-cli" for command in commands)
    assert len(commands) == 2
    band_command, volume_command = commands
    assert band_command[:3] == ("pw-cli", "set-param", "107")  # audiolab.eq_input (controls)
    assert band_command[3] == "Props"
    assert '"band_1:Gain" 0.0' in band_command[4] and '"band_2:Gain" 0.0' in band_command[4]
    assert volume_command[:3] == ("pw-cli", "set-param", "108")  # audiolab.eq_output (volume)
    assert volume_command[4] == "{ volume = 1.258925 }"  # cancels the -2 dB engine preamp
    assert flat["ok"] is True and flat["flat"] is True
    assert flat["bands"] == 2
    assert flat["preamp_db"] == -2.0
    assert flat["target_preamp_db"] == 0.0
    assert flat["output_volume"] == 1.258925
    assert pipewire.get_pipewire_status()["running"] is True

    state["commands"].clear()
    eq = pipewire.set_running_eq(profile, flat=False)

    band_command, volume_command = state["commands"]
    assert '"band_1:Gain" 2.0' in band_command[4] and '"band_2:Gain" -12.0' in band_command[4]
    assert volume_command[4] == "{ volume = 1.0 }"
    assert eq["output_volume"] == 1.0
    assert eq["flat"] is False


def test_set_running_eq_requires_running_engine(monkeypatch):
    _install_fake_service(monkeypatch)
    profile = EqualizerProfile("Music", "arctis_nova_7", [1.0] + [0.0] * 9)

    with pytest.raises(pipewire.PipeWireError, match="not running"):
        pipewire.set_running_eq(profile, flat=True)


def test_set_running_eq_requires_pw_cli(monkeypatch):
    _install_fake_service(monkeypatch)
    profile = EqualizerProfile("Music", "arctis_nova_7", [1.0] + [0.0] * 9)
    pipewire.apply_profile(profile)
    real_which = pipewire.shutil.which

    def without_pw_cli(tool):
        return None if tool == "pw-cli" else real_which(tool)

    monkeypatch.setattr(pipewire.shutil, "which", without_pw_cli)

    with pytest.raises(pipewire.PipeWireError, match="pw-cli is not installed"):
        pipewire.set_running_eq(profile, flat=True)
