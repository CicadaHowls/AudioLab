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

    # All 10 graphic bands are always rendered (zero-gain included) so the
    # filter layout is stable for in-place updates; enabled parametric bands
    # follow, disabled parametric bands are omitted.
    assert '"Freq" = 31 "Q" = 1.4 "Gain" = 3' in text
    assert '"Freq" = 1000 "Q" = 1.4 "Gain" = 0' in text  # zero-gain graphic band still rendered
    assert '"Freq" = 250 "Q" = 2 "Gain" = -2.5' in text
    assert '"Freq" = 2000 "Q" = 1 "Gain" = 0' in text  # enabled zero-gain parametric band
    assert '"Freq" = 500 "Q" = 1.4 "Gain" = 0' in text  # 500 Hz graphic band (Q 1.4)
    assert '"Freq" = 500 "Q" = 1 ' not in text  # disabled parametric band (Q 1.0) omitted
    assert "name = band_10" in text
    assert "name = band_11" in text and "name = band_12" in text
    assert "name = band_13" not in text
    assert text.count("label = bq_peaking") == 12
    assert '{ output = "preamp:Out" input = "band_1:In" }' in text
    assert '{ output = "band_1:Out" input = "band_2:In" }' in text
    assert "Active peaking bands: 2" in text


def test_flat_profile_renders_unity_gain_bands_for_stable_layout():
    text = pipewire.render_filter_chain(EqualizerProfile("Flat", "device"))
    # Unity-gain placeholder bands keep the chain layout identical to any
    # other 10-band profile (needed for in-place gain updates).
    assert text.count("label = bq_peaking") == 10
    assert "name = band_1" in text and "name = band_10" in text and "name = band_11" not in text
    assert text.count('"Gain" = 0') == 10
    assert '{ output = "preamp:Out" input = "band_1:In" }' in text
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
    assert "ExecStartPre=/bin/sh -c '" in text
    assert "pw-cli info 0" in text and "wpctl status" in text
    assert text.index("ExecStartPre=") < text.index("ExecStart=")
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
        applied.append((profile.name, kwargs.get("target_sink")))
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
    assert applied == [
        ("Personal [measure quiet]", hardware),
        ("Personal [measure loud]", hardware),
        ("Personal", hardware),
    ]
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
    assert '"band_6:Gain" 0.0' in band_command[4] and '"band_10:Gain" 0.0' in band_command[4]
    assert flat["ok"] is True and flat["flat"] is True
    assert flat["bands"] == 10
    assert flat["preamp_db"] == -2.0
    assert flat["target_preamp_db"] == 0.0
    assert flat["output_volume"] == 1.258925
    assert pipewire.get_pipewire_status()["running"] is True

    state["commands"].clear()
    eq = pipewire.set_running_eq(profile, flat=False)

    band_command, volume_command = state["commands"]
    # All 10 graphic bands are addressed at their fixed positions (band_6 = 1 kHz).
    assert '"band_1:Gain" 2.0' in band_command[4] and '"band_6:Gain" -12.0' in band_command[4]
    assert '"band_2:Gain" 0.0' in band_command[4] and '"band_10:Gain" 0.0' in band_command[4]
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


# ---------------------------------------------------------------------------
# In-place apply, output devices and moving streams
# ---------------------------------------------------------------------------


def _ten_band(name, first=0.0, last=0.0, preamp_db=0.0):
    return EqualizerProfile(name, "arctis_nova_7", [first] + [0.0] * 8 + [last], preamp_db=preamp_db)


def test_apply_profile_updates_running_engine_in_place(monkeypatch):
    state, _ = _install_fake_service(monkeypatch)
    monkeypatch.setattr(pipewire.shutil, "which", lambda tool: f"/usr/bin/{tool}")
    first = _ten_band("First", first=2.0, last=-2.0, preamp_db=-2.0)
    initial = pipewire.apply_profile(first, wait_seconds=0.5)
    assert initial["ok"] is True and "in_place" not in initial
    saved = json.loads(pipewire.engine_state_path().read_text())
    assert saved["engine_preamp_db"] == -2.0
    assert len(saved["bands_layout"]) == 10
    state["commands"].clear()

    second = _ten_band("Second", first=-3.0, last=1.0, preamp_db=-3.0)
    second.graphic_gains[5] = 4.0
    updated = pipewire.apply_profile(second, wait_seconds=0.5)

    assert updated["ok"] is True and updated["in_place"] is True
    assert updated["pid"] == 5150 == initial["pid"]
    assert updated["profile"] == "Second"
    commands = state["commands"]
    assert len(commands) == 2
    assert all(command[0] == "pw-cli" for command in commands)
    band_command, volume_command = commands
    assert band_command[:3] == ("pw-cli", "set-param", "107")
    assert '"band_1:Gain" -3.0' in band_command[4]
    assert '"band_6:Gain" 4.0' in band_command[4]
    assert '"band_10:Gain" 1.0' in band_command[4]
    assert volume_command[:3] == ("pw-cli", "set-param", "108")
    assert volume_command[4] == "{ volume = 0.891251 }"  # 10^(-1/20): -3 dB vs -2 dB engine preamp

    text = pipewire.engine_config_path().read_text()
    assert "# Profile: Second" in text
    assert text.count("label = bq_peaking") == 10
    assert "Second" in pipewire.engine_unit_path().read_text()
    saved = json.loads(pipewire.engine_state_path().read_text())
    assert saved["in_place"] is True and saved["pid"] == 5150
    assert saved["engine_preamp_db"] == -2.0  # the engine's built-in preamp never changed
    assert saved["preamp_db"] == -3.0
    assert saved["profile_dict"]["name"] == "Second"
    assert pipewire.get_pipewire_status()["profile"] == "Second"


def test_in_place_apply_raises_preamp_via_stream_volume(monkeypatch):
    state, _ = _install_fake_service(monkeypatch)
    monkeypatch.setattr(pipewire.shutil, "which", lambda tool: f"/usr/bin/{tool}")
    pipewire.apply_profile(_ten_band("Quiet", first=1.0, preamp_db=-2.0), wait_seconds=0.5)
    state["commands"].clear()

    updated = pipewire.apply_profile(_ten_band("Loud", first=1.0, preamp_db=0.0), wait_seconds=0.5)

    assert updated["in_place"] is True
    _, volume_command = state["commands"]
    assert volume_command[4] == "{ volume = 1.258925 }"  # +2 dB compensates the -2 dB engine preamp
    saved = json.loads(pipewire.engine_state_path().read_text())
    assert saved["engine_preamp_db"] == -2.0 and saved["preamp_db"] == 0.0


def test_in_place_apply_restores_audiolab_default_when_user_switched(monkeypatch):
    state, _ = _install_fake_service(monkeypatch)
    monkeypatch.setattr(pipewire.shutil, "which", lambda tool: f"/usr/bin/{tool}")
    pipewire.apply_profile(_ten_band("First", first=1.0), wait_seconds=0.5)
    state["default_id"] = 47
    state["commands"].clear()

    updated = pipewire.apply_profile(_ten_band("Second", first=-1.0), wait_seconds=0.5)

    assert updated["in_place"] is True
    assert state["commands"][0] == ("wpctl", "set-default", "107")
    assert state["default_id"] == 107
    assert all(command[0] == "pw-cli" for command in state["commands"][1:])


def test_in_place_apply_falls_back_when_layout_changes(monkeypatch):
    state, _ = _install_fake_service(monkeypatch)
    monkeypatch.setattr(pipewire.shutil, "which", lambda tool: f"/usr/bin/{tool}")
    pipewire.apply_profile(_ten_band("Plain", first=1.0), wait_seconds=0.5)
    state["commands"].clear()

    with_parametric = EqualizerProfile(
        "Parametric", "arctis_nova_7", [1.0] + [0.0] * 9,
        parametric_bands=[PeakingBand(250.0, 2.0, 2.0)],
    )
    updated = pipewire.apply_profile(with_parametric, wait_seconds=0.5)

    assert "in_place" not in updated
    assert ("systemctl", "--user", "restart", pipewire.ENGINE_UNIT_NAME) in state["commands"]
    text = pipewire.engine_config_path().read_text()
    assert text.count("label = bq_peaking") == 11


def test_in_place_apply_falls_back_when_preamp_delta_too_large(monkeypatch):
    state, _ = _install_fake_service(monkeypatch)
    monkeypatch.setattr(pipewire.shutil, "which", lambda tool: f"/usr/bin/{tool}")
    pipewire.apply_profile(_ten_band("Deep", preamp_db=-12.0), wait_seconds=0.5)
    state["commands"].clear()

    updated = pipewire.apply_profile(_ten_band("Boost", preamp_db=12.0), wait_seconds=0.5)

    # 24 dB of preamp change is beyond the stream volume range (max +20 dB): restart instead.
    assert "in_place" not in updated
    assert ("systemctl", "--user", "restart", pipewire.ENGINE_UNIT_NAME) in state["commands"]


def test_in_place_apply_falls_back_when_state_has_no_layout(monkeypatch):
    state, _ = _install_fake_service(monkeypatch)
    monkeypatch.setattr(pipewire.shutil, "which", lambda tool: f"/usr/bin/{tool}")
    pipewire.apply_profile(_ten_band("Old", first=1.0), wait_seconds=0.5)
    saved = json.loads(pipewire.engine_state_path().read_text())
    saved.pop("bands_layout")
    saved.pop("engine_preamp_db")
    pipewire.engine_state_path().write_text(json.dumps(saved))
    state["commands"].clear()

    updated = pipewire.apply_profile(_ten_band("New", first=-1.0), wait_seconds=0.5)

    assert "in_place" not in updated
    assert ("systemctl", "--user", "restart", pipewire.ENGINE_UNIT_NAME) in state["commands"]
    saved = json.loads(pipewire.engine_state_path().read_text())
    assert "bands_layout" in saved and saved["profile"] == "New"


def test_in_place_apply_falls_back_when_controls_fail(monkeypatch):
    state, _ = _install_fake_service(monkeypatch)
    monkeypatch.setattr(pipewire.shutil, "which", lambda tool: f"/usr/bin/{tool}")
    pipewire.apply_profile(_ten_band("First", first=1.0), wait_seconds=0.5)
    real_run = pipewire._run_command

    def failing_pw_cli(command, *, timeout=10.0, check=True):
        if command and command[0] == "pw-cli":
            state["commands"].append(tuple(command))
            raise pipewire.PipeWireError("pw-cli failed")
        return real_run(command, timeout=timeout, check=check)

    monkeypatch.setattr(pipewire, "_run_command", failing_pw_cli)
    state["commands"].clear()

    updated = pipewire.apply_profile(_ten_band("Second", first=-2.0), wait_seconds=0.5)

    assert "in_place" not in updated
    assert ("systemctl", "--user", "restart", pipewire.ENGINE_UNIT_NAME) in state["commands"]
    saved = json.loads(pipewire.engine_state_path().read_text())
    assert saved["profile"] == "Second" and not saved.get("in_place")
    assert updated["running"] is True


def test_list_output_devices_excludes_audiolab_and_puts_default_first():
    dump = [
        _node(47, "alsa_output.usb-headset", "Audio/Sink"),
        _node(141, "alsa_output.hdmi", "Audio/Sink"),
        _node(73, pipewire.ENGINE_INPUT_NODE, "Audio/Sink"),
        _node(108, pipewire.ENGINE_OUTPUT_NODE, "Stream/Output/Audio"),
        _node(60, pipewire.ENGINE_INPUT_NODE, "Audio/Source"),
        _metadata("alsa_output.hdmi"),
    ]
    devices = pipewire.list_output_devices(dump)
    assert [device["name"] for device in devices] == ["alsa_output.hdmi", "alsa_output.usb-headset"]
    assert devices[0]["is_default"] is True and devices[1]["is_default"] is False
    assert devices[0]["description"] == "alsa_output.hdmi"


def test_status_reports_target_presence_and_output_link(monkeypatch):
    state, hardware = _install_fake_pipewire(monkeypatch)
    pipewire.apply_profile(_ten_band("Game", first=2.0), wait_seconds=0.5)

    status = pipewire.get_pipewire_status()
    assert status["target_sink"] == hardware
    assert status["target_present"] is True
    assert status["output_link_targets"] == [hardware]
    assert status["output_linked"] is True

    # Simulate the output device (USB dongle) disappearing.
    state["sinks"].pop(47)
    missing = pipewire.get_pipewire_status()
    assert missing["running"] is True
    assert missing["target_present"] is False
    assert missing["output_linked"] is False

    # ...and coming back.
    state["sinks"][47] = hardware
    back = pipewire.get_pipewire_status()
    assert back["target_present"] is True
    assert back["output_link_targets"] == [hardware]
    assert back["output_linked"] is True


def _port(port_id, node_id, name, direction):
    return {
        "id": port_id,
        "type": "PipeWire:Interface:Port",
        "info": {"props": {"node.id": node_id, "port.name": name, "port.direction": direction}},
    }


def _stream_dump(*, with_ports=False):
    dump = [
        _node(47, "alsa_output.usb-headset", "Audio/Sink"),
        _node(73, pipewire.ENGINE_INPUT_NODE, "Audio/Sink"),
        _node(108, pipewire.ENGINE_OUTPUT_NODE, "Stream/Output/Audio"),
        _node(200, "Spotify", "Stream/Output/Audio"),
        _node(201, "mpv", "Stream/Output/Audio"),
        _node(202, "pavucontrol", "Stream/Input/Audio"),
        _link(108, 47),
        _link(200, 47),
        {**_link(200, 47), "id": 1101},  # second channel link of the same stream
        {**_link(201, 73), "id": 1102},
    ]
    if with_ports:
        dump.extend([
            _port(301, 200, "output_FL", "out"),
            _port(302, 200, "output_FR", "out"),
            _port(311, 73, "playback_FL", "in"),
            _port(312, 73, "playback_FR", "in"),
            _port(313, 73, "monitor_FL", "out"),
        ])
    return dump


def _install_fake_stream_env(monkeypatch, dump, *, pactl=True, apply_moves=True):
    commands = []

    def relink(stream_id):
        dump[:] = [
            obj for obj in dump
            if not (obj.get("type") == "PipeWire:Interface:Link"
                    and (obj.get("info") or {}).get("output-node-id") == stream_id)
        ]
        dump.append({
            "id": 1500 + stream_id,
            "type": "PipeWire:Interface:Link",
            "info": {"output-node-id": stream_id, "input-node-id": 73, "state": "active"},
        })

    def fake_run(command, *, timeout=10.0, check=True):
        commands.append(tuple(command))
        if command[:3] == ["pactl", "list", "sink-inputs"]:
            listing = (
                'Sink Input #55\n\tSink: 1491\n\tProperties:\n'
                '\t\tmedia.name = "Gaming Music"\n\t\tobject.id = "200"\n'
            )
            return subprocess.CompletedProcess(command, 0, listing, "")
        if apply_moves and command[:2] == ["pactl", "move-sink-input"]:
            relink(200)
        elif apply_moves and command[:2] == ["pw-link", "-d"]:
            dump[:] = [obj for obj in dump if obj.get("id") != int(command[2])]
        elif apply_moves and command[0] == "pw-link" and len(command) == 3:
            dump.append({
                "id": 2100 + len(commands),
                "type": "PipeWire:Interface:Link",
                "info": {"output-node-id": 200, "input-node-id": 73, "state": "active"},
            })
        return subprocess.CompletedProcess(command, 0, "", "")

    def fake_which(tool):
        if tool == "pactl" and not pactl:
            return None
        return f"/usr/bin/{tool}"

    monkeypatch.setattr(pipewire, "_require_available", lambda: None)
    monkeypatch.setattr(pipewire, "pipewire_available", lambda: True)
    monkeypatch.setattr(pipewire, "get_pipewire_status", lambda: {"running": True})
    # Each call returns a snapshot, like the real pw-dump subprocess does.
    monkeypatch.setattr(pipewire, "_pw_dump", lambda: [dict(obj) for obj in dump])
    monkeypatch.setattr(pipewire, "_run_command", fake_run)
    monkeypatch.setattr(pipewire.shutil, "which", fake_which)
    return commands


def test_move_streams_to_audiolab_uses_pactl_for_pulse_streams(monkeypatch):
    commands = _install_fake_stream_env(monkeypatch, _stream_dump())
    result = pipewire.move_streams_to_audiolab()

    assert result["ok"] is True
    assert result["count"] == 1 and result["moved"] == ["Spotify"] and result["failed"] == []
    # mpv is already on AudioLab, pavucontrol is a capture stream and the engine
    # output is AudioLab's own stream: none of them are touched.
    assert commands == [
        ("pactl", "list", "sink-inputs"),
        ("pactl", "move-sink-input", "55", pipewire.ENGINE_INPUT_NODE),
    ]


def test_move_streams_to_audiolab_falls_back_to_pw_link(monkeypatch):
    dump = _stream_dump(with_ports=True)
    commands = _install_fake_stream_env(monkeypatch, dump, pactl=False)
    result = pipewire.move_streams_to_audiolab()

    assert result["count"] == 1 and result["moved"] == ["Spotify"]
    assert commands == [
        ("pw-link", "-d", "1100"),
        ("pw-link", "-d", "1101"),
        ("pw-link", "Spotify:output_FL", f"{pipewire.ENGINE_INPUT_NODE}:playback_FL"),
        ("pw-link", "Spotify:output_FR", f"{pipewire.ENGINE_INPUT_NODE}:playback_FR"),
    ]


def test_move_streams_to_audiolab_noop_when_everything_already_routed(monkeypatch):
    dump = [
        _node(47, "alsa_output.usb-headset", "Audio/Sink"),
        _node(73, pipewire.ENGINE_INPUT_NODE, "Audio/Sink"),
        _node(108, pipewire.ENGINE_OUTPUT_NODE, "Stream/Output/Audio"),
        _node(201, "mpv", "Stream/Output/Audio"),
        _link(108, 47),
        _link(201, 73),
    ]
    commands = _install_fake_stream_env(monkeypatch, dump)
    result = pipewire.move_streams_to_audiolab()
    assert result == {"ok": True, "moved": [], "failed": [], "count": 0}
    assert commands == []


def test_move_streams_to_audiolab_requires_running_engine(monkeypatch):
    monkeypatch.setattr(pipewire, "_require_available", lambda: None)
    monkeypatch.setattr(pipewire, "pipewire_available", lambda: True)
    monkeypatch.setattr(pipewire, "get_pipewire_status", lambda: {"running": False})

    with pytest.raises(pipewire.PipeWireError, match="not running"):
        pipewire.move_streams_to_audiolab()


def test_parse_pactl_sink_inputs_handles_several_streams():
    text = (
        'Sink Input #55\n\tSink: 1491\n\tProperties:\n'
        '\t\tmedia.name = "Spotify"\n\t\tobject.id = "200"\n'
        'Sink Input #56\n\tSink: 12364\n\tProperties:\n'
        '\t\tobject.id = "201"\n'
    )
    records = pipewire._parse_pactl_sink_inputs(text)
    assert records == [
        {"index": "55", "node_id": 200, "name": "Spotify"},
        {"index": "56", "node_id": 201, "name": "stream 201"},
    ]


def test_cli_devices_lists_output_devices(monkeypatch, capsys):
    monkeypatch.setattr(pipewire, "list_output_devices", lambda: [
        {"id": 47, "name": "alsa_output.usb-headset", "description": "Headset", "is_default": True},
    ])
    assert pipewire.main(["devices"]) == 0
    out = json.loads(capsys.readouterr().out)
    assert out == [{"id": 47, "name": "alsa_output.usb-headset", "description": "Headset", "is_default": True}]


def test_move_streams_reports_streams_that_did_not_move(monkeypatch):
    monkeypatch.setattr(pipewire, "STREAM_MOVE_TIMEOUT", 0.15)
    _install_fake_stream_env(monkeypatch, _stream_dump(), apply_moves=False)

    result = pipewire.move_streams_to_audiolab()

    assert result["ok"] is True
    assert result["moved"] == [] and result["count"] == 0
    assert result["failed"] == [
        {"name": "Spotify", "error": "stream is still routed to alsa_output.usb-headset"},
    ]


def test_wait_for_stream_target_polls_until_rerouted(monkeypatch):
    dumps = [
        _stream_dump(),
        [obj for obj in _stream_dump() if not (obj.get("type") == "PipeWire:Interface:Link"
                                               and (obj.get("info") or {}).get("output-node-id") == 200)]
        + [_link(200, 73)],
    ]
    monkeypatch.setattr(pipewire, "_pw_dump", lambda: dumps.pop(0) if len(dumps) > 1 else dumps[0])
    monkeypatch.setattr(pipewire.time, "sleep", lambda seconds: None)

    targets = pipewire._wait_for_stream_target(200, pipewire.ENGINE_INPUT_NODE, 1.0)

    assert targets == {pipewire.ENGINE_INPUT_NODE}


def test_rotate_engine_log_shifts_large_logs_and_keeps_recent_small_ones():
    log_path = pipewire.engine_log_path()
    log_path.parent.mkdir(parents=True, exist_ok=True)
    first = b"first run\n" * 20
    second = b"second run\n" * 20
    log_path.write_bytes(first)

    assert pipewire.rotate_engine_log(log_path, max_bytes=50) is True
    assert not log_path.exists()  # rotated away, ready for a fresh log
    backup1 = log_path.with_name(f"{log_path.name}.1")
    assert backup1.read_bytes() == first
    assert not log_path.with_name(f"{log_path.name}.2").exists()

    log_path.write_bytes(second)
    assert pipewire.rotate_engine_log(log_path, max_bytes=50) is True
    assert backup1.read_bytes() == second
    assert log_path.with_name(f"{log_path.name}.2").read_bytes() == first

    small = b"small log\n"
    log_path.write_bytes(small)
    assert pipewire.rotate_engine_log(log_path, max_bytes=1024) is False
    assert log_path.read_bytes() == small
    assert backup1.read_bytes() == second  # untouched


def test_apply_service_rotates_a_large_engine_log(monkeypatch):
    state, _hardware = _install_fake_service(monkeypatch)
    log_path = pipewire.engine_log_path()
    log_path.parent.mkdir(parents=True, exist_ok=True)
    old_text = "# old engine run\n" + ("detail line\n" * 60000)
    log_path.write_text(old_text, encoding="utf-8")
    assert log_path.stat().st_size > pipewire.ENGINE_LOG_MAX_BYTES
    profile = EqualizerProfile("Rotated", "arctis_nova_7", [1.0] + [0.0] * 9)

    status = pipewire.apply_profile(profile, wait_seconds=0.5)

    assert status["ok"] is True and state["active"]
    new_text = log_path.read_text(encoding="utf-8")
    assert "# Profile: Rotated (systemd user service)" in new_text
    assert "detail line" not in new_text
    backup = log_path.with_name(f"{log_path.name}.1")
    assert backup.exists() and backup.read_text(encoding="utf-8") == old_text


def _healthy_drift_status():
    return {
        "available": True,
        "running": True,
        "mode": "service",
        "service_active": True,
        "service_enabled": True,
        "input_node_present": True,
        "output_node_present": True,
        "target_sink": "bluez_output.80_C3_BA_B7_4E_FA.1",
        "target_present": True,
        "output_link_targets": ["bluez_output.80_C3_BA_B7_4E_FA.1"],
        "output_linked": True,
        "make_default": True,
        "is_default_sink": True,
        "default_sink": pipewire.ENGINE_INPUT_NODE,
    }


def test_detect_engine_drift_is_quiet_for_a_healthy_engine():
    assert pipewire.detect_engine_drift(_healthy_drift_status()) == []
    assert pipewire.detect_engine_drift({"available": False}) == []


def test_detect_engine_drift_reports_common_mismatches():
    status = _healthy_drift_status()
    status["input_node_present"] = False
    assert any("nodes are missing" in issue for issue in pipewire.detect_engine_drift(status))

    status = _healthy_drift_status()
    status["target_present"] = False
    assert any("not connected" in issue for issue in pipewire.detect_engine_drift(status))

    status = _healthy_drift_status()
    status["output_linked"] = False
    status["output_link_targets"] = ["easyeffects_sink"]
    issues = pipewire.detect_engine_drift(status)
    assert any("routed to easyeffects_sink" in issue and "instead of" in issue for issue in issues)

    status = _healthy_drift_status()
    status["output_linked"] = False
    status["output_link_targets"] = []
    assert any("not linked to" in issue for issue in pipewire.detect_engine_drift(status))

    status = _healthy_drift_status()
    status["service_enabled"] = False
    assert any("not enabled" in issue for issue in pipewire.detect_engine_drift(status))

    status = _healthy_drift_status()
    status["is_default_sink"] = False
    status["default_sink"] = "alsa_output.pci-hdmi"
    issues = pipewire.detect_engine_drift(status)
    assert any("Default output is 'alsa_output.pci-hdmi'" in issue for issue in issues)

    # A deliberately selected non-AudioLab default is only a drift when the
    # applied profile asked to be the default.
    status["make_default"] = False
    assert pipewire.detect_engine_drift(status) == []

    assert pipewire.detect_engine_drift(
        {"available": True, "running": False, "service_active": True}
    ) == ["The engine service is active but its process was not recognised."]
