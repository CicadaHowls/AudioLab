"""Linux UI path: AudioLabWindow driving the native PipeWire backend."""

from PySide6.QtWidgets import QMessageBox

import audiolab.ui.main_window as main_window
from audiolab.integrations import pipewire as pipewire_backend
from audiolab.models.profile import EqualizerProfile

HARDWARE_SINK = "alsa_output.usb-SteelSeries_Arctis_Nova_7-00.analog-stereo"
HDMI_SINK = "alsa_output.pci-0000_01_00.1.hdmi-stereo"


class FakeSignal:
    def __init__(self):
        self.slots = []

    def connect(self, slot):
        self.slots.append(slot)

    def emit(self, *args):
        for slot in list(self.slots):
            slot(*args)


class FakeQProcess:
    """Stands in for the pw-play QProcess used by the Linux tone A/B test."""

    instances = []

    def __init__(self, parent=None):
        self.finished = FakeSignal()
        self.errorOccurred = FakeSignal()
        self.program = None
        self.args = []
        self.killed = False
        FakeQProcess.instances.append(self)

    def start(self, program, args):
        self.program = program
        self.args = list(args)

    def kill(self):
        self.killed = True

    def waitForFinished(self, timeout=0):
        return True

    def deleteLater(self):
        pass


class FakePipeWire:
    """In-memory stand-in for the PipeWire engine module."""

    def __init__(self):
        self.running = False
        self.profile = None
        self.applied = []
        self.bypassed = 0
        self.fail = None
        self.service_enabled = True
        self.previous_default = HARDWARE_SINK
        self.target_sink = HARDWARE_SINK
        self.target_present = True
        self.devices = [
            {"id": 47, "name": HARDWARE_SINK, "description": "Arctis Nova 7", "is_default": True},
            {"id": 141, "name": HDMI_SINK, "description": "HDMI / DisplayPort", "is_default": False},
        ]
        self.live_calls = []
        self.live_fail = None
        self.apply_calls = []
        self.move_result = {"ok": True, "moved": [], "failed": [], "count": 0}
        self.move_calls = 0
        self.live_apply = False

    def status(self):
        running = self.running
        output_linked = running and self.target_present
        return {
            "available": True,
            "running": running,
            "pid": 4242 if running else None,
            "mode": "service",
            "service_available": True,
            "service_active": running,
            "service_enabled": self.service_enabled,
            "unit_path": "/home/user/.config/systemd/user/audiolab-eq.service",
            "config_path": "/home/user/.config/AudioLab/pipewire/audiolab-eq.conf",
            "state_path": "/home/user/.config/AudioLab/pipewire/state.json",
            "log_path": "/home/user/.config/AudioLab/pipewire/engine.log",
            "profile": self.profile.name if running and self.profile else None,
            "profile_dict": self.profile.to_dict() if running and self.profile else None,
            "device_id": self.profile.device_id if running and self.profile else None,
            "preamp_db": self.profile.preamp_db if running and self.profile else None,
            "active_bands": 1 if running else None,
            "previous_default_sink": self.previous_default if running else None,
            "target_sink": self.target_sink if running else None,
            "make_default": True if running else None,
            "applied_at": None,
            "default_sink": pipewire_backend.ENGINE_INPUT_NODE if running else self.previous_default,
            "is_default_sink": running,
            "input_node_present": running,
            "output_node_present": running,
            "target_present": self.target_present if running else None,
            "output_link_targets": [self.target_sink] if output_linked else [],
            "output_linked": output_linked,
            "nodes": [],
        }

    def list_devices(self):
        return [dict(device) for device in self.devices]

    def apply(self, profile, **kwargs):
        self.applied.append(profile)
        self.apply_calls.append(dict(kwargs))
        if self.fail:
            raise pipewire_backend.PipeWireError(self.fail)
        self.running = True
        self.profile = profile
        if kwargs.get("target_sink"):
            self.target_sink = kwargs["target_sink"]
        result = {"ok": True, **self.status()}
        if self.live_apply:
            result["in_place"] = True
        return result

    def bypass(self):
        self.bypassed += 1
        self.running = False
        return {"ok": True, "stopped": True, "restored_default_sink": self.previous_default,
                "available": True}

    def move_streams(self):
        self.move_calls += 1
        if isinstance(self.move_result, Exception):
            raise self.move_result
        return dict(self.move_result)

    def set_running_eq(self, profile, *, flat=False):
        """In-place engine update (no restart, no stream interruption)."""
        self.live_calls.append((profile, bool(flat)))
        if self.live_fail:
            raise pipewire_backend.PipeWireError(self.live_fail)
        if not self.running:
            raise pipewire_backend.PipeWireError("AudioLab's PipeWire engine is not running.")
        return {"ok": True, "flat": bool(flat), "bands": 1, "output_volume": 1.0,
                "preamp_db": 0.0, "target_preamp_db": 0.0}


def _install_backend(monkeypatch, backend):
    monkeypatch.setattr(pipewire_backend, "get_pipewire_status", backend.status)
    monkeypatch.setattr(pipewire_backend, "apply_profile", backend.apply)
    monkeypatch.setattr(pipewire_backend, "bypass_engine", backend.bypass)
    monkeypatch.setattr(pipewire_backend, "set_running_eq", backend.set_running_eq)
    monkeypatch.setattr(pipewire_backend, "list_output_devices", backend.list_devices)
    monkeypatch.setattr(pipewire_backend, "move_streams_to_audiolab", backend.move_streams)
    monkeypatch.setattr(
        pipewire_backend,
        "diagnose_pipewire",
        lambda: {"ok": True, "tools": {"pipewire": "/usr/bin/pipewire", "pw-dump": "/usr/bin/pw-dump",
                                       "wpctl": "/usr/bin/wpctl"},
                 "pipewire_version": "PipeWire 1.6.12", "status": backend.status()},
    )


def _window(qtbot, monkeypatch, running_profile=None):
    monkeypatch.setenv("AUDIOLAB_BACKEND", "pipewire")
    FakeQProcess.instances = []
    monkeypatch.setattr(main_window, "QProcess", FakeQProcess)
    backend = FakePipeWire()
    if running_profile is not None:
        backend.running = True
        backend.profile = running_profile
    _install_backend(monkeypatch, backend)
    window = main_window.AudioLabWindow()
    qtbot.addWidget(window)
    return window, backend


def test_window_uses_pipewire_backend_and_hides_windows_only_controls(qtbot, monkeypatch):
    window, backend = _window(qtbot, monkeypatch)

    assert window.apply_btn.text() == "Apply to PipeWire"
    # Linux gets its own measured check (tone through the PipeWire engine).
    assert not window.measure_btn.isHidden()
    assert window.measure_btn.text() == "Measure effect (tone)"
    assert window.start_with_windows.isHidden()
    assert window.native_bridge.isHidden()
    assert "bypassed" in window.apo_status.text()
    assert hasattr(window, "pw_paths_label")
    assert "audiolab-eq.conf" in window.pw_paths_label.text()


def test_apply_button_starts_engine_with_current_profile(qtbot, monkeypatch):
    window, backend = _window(qtbot, monkeypatch)
    window.sliders[2].setValue(4)

    window.apply_btn.click()

    assert backend.running is True
    assert backend.applied[-1].graphic_gains[2] == 4.0
    status = window.apo_status.text()
    assert "running" in status and "user service" in status
    assert "Applied" in status
    assert "default output" in status


def test_apply_failure_keeps_profile_and_reports_error(qtbot, monkeypatch):
    window, backend = _window(qtbot, monkeypatch)
    window.profile.name = "Music"
    backend.fail = "engine exited early with code 1"

    window.apply_btn.click()

    assert backend.running is False
    assert window.profile.name == "Music"
    assert window.apo_status.text().startswith("PipeWire apply failed: engine exited early")
    assert "#fdecea" in window.apo_status.styleSheet()  # error colour
    assert window.bypass_btn.text() == "Bypass EQ"


def test_bypass_stops_engine_and_restore_reapplies_profile(qtbot, monkeypatch):
    window, backend = _window(qtbot, monkeypatch)
    window.profile.name = "Game"
    window.sliders[0].setValue(5)
    window.preamp_spin.setValue(-2.0)
    window.apply_btn.click()
    original = window.profile.graphic_gains[:]

    window._toggle_bypass()

    assert backend.bypassed == 1 and backend.running is False
    assert window.profile.source == "bypass"
    assert window.profile.graphic_gains == [0.0] * 10
    assert window.profile.preamp_db == 0.0
    assert window.bypass_btn.text() == "Restore EQ"
    assert "bypass" in window.apo_status.text().lower()
    assert HARDWARE_SINK in window.apo_status.text()

    window._toggle_bypass()

    assert backend.running is True
    assert backend.applied[-1].name == "Game"
    assert backend.applied[-1].graphic_gains == original
    assert backend.applied[-1].preamp_db == -2.0
    assert window.profile.name == "Game"
    assert window.profile.source != "bypass"
    assert window.bypass_btn.text() == "Bypass EQ"


def test_restore_failure_keeps_restore_button(qtbot, monkeypatch):
    window, backend = _window(qtbot, monkeypatch)
    window.apply_btn.click()
    window._toggle_bypass()
    backend.fail = "service failed to start"

    window._toggle_bypass()

    assert window.bypass_btn.text() == "Restore EQ"
    assert window._bypass_restore_profile is not None
    assert window._bypass_restore_profile.name == window.profile.name.replace(" (bypass)", "")


def test_diagnostics_report_pipewire_state(qtbot, monkeypatch):
    window, backend = _window(qtbot, monkeypatch)
    window.profile.name = "Music"
    window.sliders[1].setValue(3)

    text, ok = window._diagnostics_text()
    assert ok is False
    assert "PipeWire EQ" not in text  # diagnostics wording: engine stopped
    assert "Engine: stopped" in text
    assert "not running" in text

    window.apply_btn.click()
    text, ok = window._diagnostics_text()
    assert ok is True
    assert "Engine: running" in text
    assert "AudioLab sink is default: True" in text
    assert "PipeWire (PipeWire 1.6.12)" in text


def test_diagnostics_flag_conflicting_smart_filter(qtbot, monkeypatch):
    window, backend = _window(qtbot, monkeypatch)
    window.apply_btn.click()
    original = pipewire_backend.diagnose_pipewire

    def diagnose_with_easyeffects():
        diag = original()
        diag["conflicting_filters"] = ["Easy Effects Sink"]
        return diag

    monkeypatch.setattr(pipewire_backend, "diagnose_pipewire", diagnose_with_easyeffects)

    text, ok = window._diagnostics_text()

    assert ok is False
    assert "[CHECK] Easy Effects Sink is running" in text
    assert "Quit EasyEffects" in text


def test_tone_ab_test_alternates_loud_and_quiet_tones_then_restores(qtbot, monkeypatch):
    window, backend = _window(qtbot, monkeypatch)
    window.profile.name = "Music"
    window.sliders[2].setValue(4)
    window.apply_btn.click()

    window._toggle_ab_test()

    assert window._ab_test_active is True
    assert max(backend.applied[-1].graphic_gains) == 12.0
    assert backend.applied[-1].name.endswith("[A/B LOUD]")
    assert window.ab_test_btn.text() == "Stop A/B test (restore)"
    # The banner is in the always-visible Status box and names the current state.
    assert not window.ab_banner.isHidden()
    assert "LOUD (+12 dB @ 1 kHz)" in window.ab_banner.text()
    assert "round 1 of" in window.ab_banner.text()
    assert "A/B TEST RUNNING" in window.apo_status.text()
    # A real tone is played into the AudioLab sink (pw-play --target audiolab.eq_input <wav>).
    proc = FakeQProcess.instances[-1]
    assert proc.program == "pw-play"
    assert proc.args[:2] == ["--target", pipewire_backend.ENGINE_INPUT_NODE]
    assert proc.args[2].endswith("ab-test-1000hz.wav")

    # Tone 1 ends -> quiet round 2 is applied and another tone starts.
    proc.finished.emit(0, None)
    qtbot.waitUntil(lambda: len(backend.applied) >= 3, timeout=2000)
    assert backend.applied[-1].name.endswith("[A/B QUIET]")
    assert min(backend.applied[-1].graphic_gains) == -12.0
    assert "QUIET (-12 dB @ 1 kHz)" in window.ab_banner.text()
    assert "round 2 of" in window.ab_banner.text()

    # Stopping mid-test restores the original profile and resets the UI.
    window._toggle_ab_test()
    assert window._ab_test_active is False
    assert backend.applied[-1].name == "Music"
    assert backend.applied[-1].graphic_gains[2] == 4.0
    assert window.ab_test_btn.text() == "A/B test sound (obvious)"
    assert "A/B test ended" in window.ab_banner.text()
    assert "A/B test" in window.apo_status.text() or "PipeWire EQ: running" in window.apo_status.text()


def test_tone_ab_test_finishes_after_all_rounds_and_restores(qtbot, monkeypatch):
    window, backend = _window(qtbot, monkeypatch)
    window.profile.name = "Music"
    window.apply_btn.click()

    window._toggle_ab_test()
    for round_index in range(window.AB_TONE_ROUNDS):
        proc = FakeQProcess.instances[-1]
        proc.finished.emit(0, None)
        if round_index < window.AB_TONE_ROUNDS - 1:
            qtbot.waitUntil(lambda: FakeQProcess.instances[-1] is not proc, timeout=2000)
    qtbot.waitUntil(lambda: not window._ab_test_active, timeout=2000)
    assert backend.applied[-1].name == "Music"
    assert window.ab_test_btn.text() == "A/B test sound (obvious)"


def test_live_ab_test_switches_music_in_place_without_restart(qtbot, monkeypatch):
    window, backend = _window(qtbot, monkeypatch)
    window.profile.name = "Music"
    window.sliders[5].setValue(6)
    window.apply_btn.click()
    applied_after_apply = len(backend.applied)

    window._toggle_live_ab_test()

    assert window._ab_test_active is True
    assert window.live_ab_btn.text() == "Stop live A/B (restore)"
    # YOUR EQ is the profile the engine is already running: first phase only
    # confirms/normalises the live controls, with no restart.
    assert len(backend.live_calls) == 1
    assert backend.live_calls[0][1] is False
    assert len(backend.applied) == applied_after_apply
    assert not window.ab_banner.isHidden()
    assert "YOUR EQ" in window.ab_banner.text()
    assert "switching to FLAT (no EQ)" in window.ab_banner.text()
    assert "(no restart)" in window.ab_banner.text()
    assert "A/B TEST RUNNING" in window.apo_status.text()

    # Next live step (what the 5 s timer calls) updates the running engine in place
    # to flat: no engine restart means the music keeps playing without a gap.
    window._ab_test_timer.stop()
    window._pw_ab_live_step()
    assert len(backend.applied) == applied_after_apply  # no apply/restart happened
    assert len(backend.live_calls) == 2
    profile, flat = backend.live_calls[-1]
    assert profile.name == "Music" and flat is True
    assert backend.running is True  # engine was never stopped
    assert "now playing your music with FLAT (no EQ)" in window.ab_banner.text()
    assert "switching to YOUR EQ" in window.ab_banner.text()
    assert "(no restart)" in window.ab_banner.text()

    # One more step goes back to the user's EQ in place.
    window._ab_test_timer.stop()
    window._pw_ab_live_step()
    assert len(backend.applied) == applied_after_apply
    assert backend.live_calls[-1][1] is False

    # Stopping also restores in place (no restart gap) and resets the UI.
    window._toggle_live_ab_test()
    assert window._ab_test_active is False
    assert len(backend.applied) == applied_after_apply
    assert backend.live_calls[-1][1] is False
    assert len(backend.live_calls) == 4  # eq, flat, eq, restore
    assert window.live_ab_btn.text() == "Live A/B (your music)"
    assert "A/B test ended" in window.ab_banner.text()


def test_live_ab_test_falls_back_to_restarting_apply(qtbot, monkeypatch):
    window, backend = _window(qtbot, monkeypatch)
    window.profile.name = "Music"
    window.sliders[5].setValue(6)
    window.apply_btn.click()
    backend.live_fail = "pw-cli is not installed"

    window._toggle_live_ab_test()
    window._ab_test_timer.stop()
    window._pw_ab_live_step()

    assert backend.applied[-1].name.endswith("[A/B FLAT]")
    assert backend.applied[-1].graphic_gains == [0.0] * 10
    assert "(no restart)" not in window.ab_banner.text()

    window._toggle_live_ab_test()

    assert backend.applied[-1].name == "Music"
    assert backend.applied[-1].graphic_gains[5] == 6.0
    assert window._ab_test_active is False


def test_ab_test_restores_engine_profile_even_if_editor_differs(qtbot, monkeypatch):
    window, backend = _window(qtbot, monkeypatch)
    running = EqualizerProfile("Personal listening", "arctis_nova_7", [0.0, 1.0, 0.0, 0.0, 0.0, -0.5, -1.0, 0.0, 0.0, 0.0], preamp_db=-2.0)
    backend.running = True
    backend.profile = running
    # Editor shows a different (flat "Default") profile.
    window.profile = EqualizerProfile("Default", "arctis_nova_7")

    window._toggle_ab_test()
    assert window._ab_test_active is True
    window._toggle_ab_test()

    assert backend.applied[-1].name == "Personal listening"
    assert backend.applied[-1].preamp_db == -2.0
    assert backend.applied[-1].graphic_gains[1] == 1.0


def test_ab_test_requires_running_engine(qtbot, monkeypatch):
    window, backend = _window(qtbot, monkeypatch)

    window._toggle_ab_test()

    assert window._ab_test_active is False
    assert backend.applied == []
    assert not window.ab_banner.isHidden()
    assert "needs the EQ engine running" in window.ab_banner.text()
    assert "needs the EQ engine running" in window.apo_status.text()


def test_apply_during_ab_test_replaces_the_test(qtbot, monkeypatch):
    window, backend = _window(qtbot, monkeypatch)
    window.profile.name = "Music"
    window.apply_btn.click()
    window._toggle_ab_test()
    assert window._ab_test_active is True

    window.sliders[0].setValue(3)
    window.apply_btn.click()

    assert window._ab_test_active is False
    assert window.ab_test_btn.text() == "A/B test sound (obvious)"
    assert window.ab_banner.isHidden()
    assert backend.applied[-1].name == "Music"
    assert backend.applied[-1].graphic_gains[0] == 3.0


def test_auto_apply_is_paused_during_ab_test(qtbot, monkeypatch):
    window, backend = _window(qtbot, monkeypatch)
    window.profile.name = "Music"
    window.apply_btn.click()
    window._toggle_live_ab_test()
    applied_before = len(backend.applied)

    window._apply_pending_auto_apo()

    assert len(backend.applied) == applied_before
    assert "Auto-apply paused" in window.apo_status.text()

    window._toggle_live_ab_test()


def test_show_diagnostics_puts_verdict_in_status_box(qtbot, monkeypatch):
    window, backend = _window(qtbot, monkeypatch)
    window.apply_btn.click()

    window._show_diagnostics()

    assert window.stack.currentIndex() == 3
    assert "Engine: running" in window.diag_details.toPlainText()
    assert "Audio check PASS" in window.apo_status.text()
    assert window._status_sticky is not None
    # The 5 s periodic refresh keeps the verdict instead of hiding it.
    window._refresh_pipewire_status()
    assert "Audio check PASS" in window.apo_status.text()

    # An explicit action clears the sticky verdict.
    window._refresh_pipewire_status("Applied Music")
    assert "Applied Music" in window.apo_status.text()


def test_show_diagnostics_summarises_first_failing_check(qtbot, monkeypatch):
    window, backend = _window(qtbot, monkeypatch)

    window._show_diagnostics()

    assert window.stack.currentIndex() == 3
    assert "Audio check NEEDS ATTENTION" in window.apo_status.text()
    assert "EQ engine is not running" in window.apo_status.text()
    assert "EQ engine is not running" in window.diag_details.toPlainText()


def test_measured_check_on_linux_reports_pass_and_shows_result(qtbot, monkeypatch):
    window, backend = _window(qtbot, monkeypatch)
    window.apply_btn.click()
    calls = []

    def fake_verify(profile, progress=None):
        calls.append(profile.name)
        if progress:
            progress("Measuring...", 50)
        return {
            "ok": True, "passed": True, "quiet_db": -45.0, "loud_db": -21.0,
            "difference_db": 24.0, "threshold_db": 8.0, "target_sink": HARDWARE_SINK,
            "profile": "Music", "restored": True,
        }

    monkeypatch.setattr(pipewire_backend, "verify_pipewire_effect", fake_verify)

    window.measure_btn.click()
    qtbot.waitUntil(lambda: window._measure_worker is None, timeout=3000)

    assert calls == ["Default"]
    assert window.stack.currentIndex() == 3
    text = window.diag_details.toPlainText()
    assert text.startswith("Measured check (PipeWire engine): PASS")
    assert "Difference: 24.0 dB" in text
    assert "PASS" in window.apo_status.text() and "24.0 dB" in window.apo_status.text()
    assert window._status_sticky is not None
    assert window.measure_btn.isEnabled()


def test_measured_check_failure_is_reported(qtbot, monkeypatch):
    window, backend = _window(qtbot, monkeypatch)
    window.apply_btn.click()

    def fake_verify(profile, progress=None):
        raise pipewire_backend.PipeWireError("AudioLab's PipeWire engine is not running")

    monkeypatch.setattr(pipewire_backend, "verify_pipewire_effect", fake_verify)

    window.measure_btn.click()
    qtbot.waitUntil(lambda: window._measure_worker is None, timeout=3000)

    assert "Measured check failed" in window.diag_details.toPlainText()
    assert "Measured check failed" in window.apo_status.text()
    assert window.stack.currentIndex() == 3


def test_measured_check_needs_running_engine(qtbot, monkeypatch):
    window, backend = _window(qtbot, monkeypatch)
    called = []
    monkeypatch.setattr(pipewire_backend, "verify_pipewire_effect", lambda *a, **k: called.append(1))

    window.measure_btn.click()

    assert called == []
    assert "needs the EQ engine running" in window.apo_status.text()
    assert "cannot run" in window.diag_details.toPlainText()


def test_auto_apply_reapplies_through_pipewire(qtbot, monkeypatch):
    window, backend = _window(qtbot, monkeypatch)
    window.auto_apply_apo.setChecked(True)
    window.sliders[3].setValue(-3)

    window._apply_pending_auto_apo()

    assert backend.running is True
    assert backend.applied[-1].graphic_gains[3] == -3.0


def test_game_auto_switch_uses_pipewire_backend(qtbot, monkeypatch):
    window, backend = _window(qtbot, monkeypatch)
    base = EqualizerProfile("Listening", "arctis_nova_7", [0.0] * 10)
    game = EqualizerProfile("Open World RPG", "arctis_nova_7", [1.0] * 10,
                            source="game_template", game_executable="demo.exe")
    window.profiles = [base, game]
    window.profile = base
    window._refresh_profile_choices(base.name)
    window.apply_btn.click()
    monkeypatch.setattr(main_window, "running_process_names", lambda: {"demo.exe", "python3"})
    monkeypatch.setattr(QMessageBox, "question", lambda *args, **kwargs: QMessageBox.Yes)

    window.auto_game_switch.setChecked(True)

    assert window.profile == game
    assert backend.applied[-1].name == "Open World RPG"
    assert "Active game profile" in window.game_status.text()

    monkeypatch.setattr(main_window, "running_process_names", lambda: set())
    window._poll_game_profiles()

    assert window.profile == base
    assert backend.applied[-1].name == "Listening"
    assert "Game closed" in window.game_status.text()
    window.game_timer.stop()


def test_output_device_picker_selects_target_for_apply(qtbot, monkeypatch):
    window, backend = _window(qtbot, monkeypatch)
    combo = window.pw_output_combo

    assert [combo.itemText(i) for i in range(combo.count())] == ["Arctis Nova 7", "HDMI / DisplayPort"]
    assert combo.currentData() == HARDWARE_SINK

    combo.setCurrentIndex(combo.findData(HDMI_SINK))

    assert backend.applied == []  # engine is stopped: nothing to apply yet
    assert "Output device set to HDMI / DisplayPort" in window.apo_status.text()

    window.apply_btn.click()

    assert backend.apply_calls[-1]["target_sink"] == HDMI_SINK
    assert backend.target_sink == HDMI_SINK
    assert window.pw_output_combo.currentData() == HDMI_SINK
    assert "hdmi-stereo" in window.apo_status.text()


def test_output_device_picker_moves_running_engine(qtbot, monkeypatch):
    window, backend = _window(qtbot, monkeypatch)
    window.apply_btn.click()
    applied_before = len(backend.applied)

    window.pw_output_combo.setCurrentIndex(window.pw_output_combo.findData(HDMI_SINK))

    assert len(backend.applied) == applied_before + 1
    assert backend.applied[-1].name == window.profile.name
    assert backend.apply_calls[-1]["target_sink"] == HDMI_SINK
    assert backend.running is True and backend.target_sink == HDMI_SINK
    assert window.pw_output_combo.currentData() == HDMI_SINK
    assert "Output device set to HDMI / DisplayPort" in window.apo_status.text()
    assert "hdmi-stereo" in window.apo_status.text()


def test_dongle_replug_reapplies_engine_automatically(qtbot, monkeypatch):
    window, backend = _window(qtbot, monkeypatch)
    profile = EqualizerProfile(
        "Personal listening", main_window.HEADPHONES[0].id,
        [2.0, 2.0, 1.0, 0.0, -0.2, -0.5, -1.0, -1.0, -2.0, -2.0], preamp_db=-2.0)
    backend.running = True
    backend.profile = profile
    window._refresh_pipewire_status()
    applied_before = len(backend.applied)
    assert window.pw_output_combo.currentText() == "Arctis Nova 7"

    # Unplug the USB dongle: the target sink vanishes from PipeWire.
    backend.target_present = False
    backend.devices = [d for d in backend.devices if d["name"] != HARDWARE_SINK]
    window._refresh_pipewire_status()

    assert "NOT connected" in window.apo_status.text()
    assert "plug it back in" in window.apo_status.text()
    assert len(backend.applied) == applied_before  # no pointless apply while unplugged
    assert window._pw_target_missing is True
    assert window.pw_output_combo.currentText() == f"(not connected) {HARDWARE_SINK}"

    # Plug it back in: AudioLab re-applies the running profile to the device.
    backend.target_present = True
    backend.devices = [
        {"id": 47, "name": HARDWARE_SINK, "description": "Arctis Nova 7", "is_default": True},
        {"id": 141, "name": HDMI_SINK, "description": "HDMI / DisplayPort", "is_default": False},
    ]
    window._refresh_pipewire_status()

    assert len(backend.applied) == applied_before + 1
    assert backend.applied[-1].name == "Personal listening"
    assert backend.applied[-1].graphic_gains == profile.graphic_gains
    assert backend.apply_calls[-1]["target_sink"] == HARDWARE_SINK
    assert backend.running is True and backend.target_sink == HARDWARE_SINK
    assert "Output device reconnected" in window.apo_status.text()
    assert "not connected" not in window.apo_status.text().lower()
    assert window._pw_target_missing is False
    assert window.pw_output_combo.currentText() == "Arctis Nova 7"


def test_dongle_replug_retries_if_reapply_fails(qtbot, monkeypatch):
    window, backend = _window(qtbot, monkeypatch)
    backend.running = True
    backend.profile = EqualizerProfile("Music", main_window.HEADPHONES[0].id, [1.0] + [0.0] * 9)
    window._refresh_pipewire_status()
    backend.target_present = False
    window._refresh_pipewire_status()

    backend.target_present = True
    backend.fail = "engine busy"
    window._refresh_pipewire_status()

    assert window._pw_target_missing is True  # retry on the next status check
    assert "PipeWire apply failed: engine busy" in window.apo_status.text()

    backend.fail = None
    window._refresh_pipewire_status()

    assert window._pw_target_missing is False
    assert backend.running is True
    assert backend.applied[-1].name == "Music"
    assert "Output device reconnected" in window.apo_status.text()


def test_move_streams_button_reports_result_and_keeps_verdict_visible(qtbot, monkeypatch):
    window, backend = _window(qtbot, monkeypatch)
    window.apply_btn.click()

    backend.move_result = {"ok": True, "moved": ["Spotify", "Firefox"], "failed": [], "count": 2}
    window._move_streams_to_audiolab()

    assert backend.move_calls == 1
    assert "Moved through AudioLab Equalizer: Spotify, Firefox" in window.apo_status.text()
    window._refresh_pipewire_status()  # survives the periodic status refresh
    assert "Moved through AudioLab Equalizer: Spotify, Firefox" in window.apo_status.text()

    backend.move_result = {"ok": True, "moved": [], "failed": [], "count": 0}
    window._move_streams_to_audiolab()
    assert "No playing apps needed moving" in window.apo_status.text()

    backend.move_result = {
        "ok": True, "moved": ["Spotify"], "failed": [{"name": "mpv", "error": "move failed"}], "count": 1,
    }
    window._move_streams_to_audiolab()
    assert "Moved through AudioLab Equalizer: Spotify" in window.apo_status.text()
    assert "could not move: mpv (move failed)" in window.apo_status.text()

    backend.move_result = pipewire_backend.PipeWireError("AudioLab's PipeWire engine is not running.")
    window._move_streams_to_audiolab()
    assert "Move apps failed: AudioLab's PipeWire engine is not running." in window.apo_status.text()
    assert "#fdecea" in window.apo_status.styleSheet()


def test_in_place_apply_is_reported_without_restart(qtbot, monkeypatch):
    window, backend = _window(qtbot, monkeypatch)
    window.apply_btn.click()
    backend.live_apply = True

    window.sliders[1].setValue(3)
    window.apply_btn.click()

    assert "Applied" in window.apo_status.text()
    assert "(no restart)" in window.apo_status.text()
    assert backend.running is True


def test_window_loads_running_engine_profile_on_startup(qtbot, monkeypatch):
    profile = EqualizerProfile(
        "Personal listening", main_window.HEADPHONES[0].id,
        [2.0, 2.0, 1.0, 0.0, -0.2, -0.5, -1.0, -1.0, -2.0, -2.0], preamp_db=-2.0)
    main_window.ProfileStore().save([profile])

    window, backend = _window(qtbot, monkeypatch, running_profile=profile)

    assert window.profile.name == "Personal listening"
    assert window.profile.graphic_gains == profile.graphic_gains
    assert window.preamp_spin.value() == -2.0
    assert window.sliders[0].value() == 2 and window.sliders[8].value() == -2
    assert window.profile_choice.currentText() == "Personal listening"
    assert window.device.currentData() == profile.device_id
    assert backend.applied == []  # opening the window does not re-apply the profile


def _spotify(monkeypatch, playback):
    """Make the UI read the given SpotifyPlayback (or exception) instead of D-Bus."""
    calls = []

    def fake():
        calls.append(1)
        if isinstance(playback, Exception):
            raise playback
        return playback

    monkeypatch.setattr(main_window, "get_spotify_playback", fake)
    return calls


def _spotify_window(qtbot, monkeypatch, playback):
    from audiolab.services.spotify_mpris import SpotifyPlayback

    base = EqualizerProfile("Listening", "arctis_nova_7", [0.0] * 10)
    tagged = EqualizerProfile("Spotify Chill", "arctis_nova_7", [1.0] * 10, spotify_profile=True)
    mapped = EqualizerProfile("Daft Punk", "arctis_nova_7", [-1.0] * 10, spotify_artists=["Daft Punk"])
    window, backend = _window(qtbot, monkeypatch, running_profile=base)
    window.profiles = [base, tagged, mapped]
    window._refresh_profile_choices(base.name)
    calls = _spotify(monkeypatch, playback)
    return window, backend, base, tagged, mapped, calls


def test_spotify_auto_switch_requires_a_tagged_profile(qtbot, monkeypatch):
    window, backend = _window(qtbot, monkeypatch)
    window.profiles = [EqualizerProfile("Listening", "arctis_nova_7", [0.0] * 10)]
    window._refresh_profile_choices("Listening")

    window.auto_spotify_switch.setChecked(True)

    assert window.auto_spotify_switch.isChecked() is False
    assert not window.spotify_timer.isActive()
    assert "Automatic Spotify switching is off." in window.spotify_status.text()


def test_spotify_switches_to_artist_profile_and_restores_when_paused(qtbot, monkeypatch):
    from audiolab.services.spotify_mpris import SpotifyPlayback

    playback = [SpotifyPlayback("Playing", ("Daft Punk", "The Weeknd"), "One More Time")]
    window, backend, base, tagged, mapped, calls = _spotify_window(qtbot, monkeypatch, playback[0])

    def dynamic():
        calls.append(1)
        return playback[0]

    monkeypatch.setattr(main_window, "get_spotify_playback", dynamic)
    window.auto_spotify_switch.setChecked(True)

    assert window.spotify_timer.isActive()
    assert window.profile == mapped
    assert backend.applied[-1] is mapped
    assert backend.apply_calls[-1].get("target_sink") == HARDWARE_SINK
    assert "Active Spotify profile: Daft Punk" in window.spotify_status.text()
    assert "One More Time" in window.spotify_status.text()

    # Paused: restore the profile that was active before Spotify started.
    playback[0] = SpotifyPlayback("Paused", ("Daft Punk",), "One More Time")
    window._poll_spotify_profile()

    assert window.profile == base
    # Startup sync copies the running profile from state, so compare by value.
    assert backend.applied[-1] == base
    assert "Spotify stopped; restored the previous profile." in window.spotify_status.text()
    window.spotify_timer.stop()


def test_spotify_uses_plain_tag_when_artist_does_not_match(qtbot, monkeypatch):
    from audiolab.services.spotify_mpris import SpotifyPlayback

    window, backend, base, tagged, mapped, calls = _spotify_window(
        qtbot, monkeypatch, SpotifyPlayback("Playing", ("Someone Else",), "Song"))

    window.auto_spotify_switch.setChecked(True)

    assert window.profile == tagged
    assert backend.applied[-1] is tagged
    assert "Active Spotify profile: Spotify Chill" in window.spotify_status.text()
    window.spotify_timer.stop()


def test_spotify_does_nothing_when_not_playing_or_not_running(qtbot, monkeypatch):
    from audiolab.services.spotify_mpris import SpotifyPlayback

    window, backend, base, tagged, mapped, calls = _spotify_window(
        qtbot, monkeypatch, SpotifyPlayback("Paused", (), "Song"))
    window.auto_spotify_switch.setChecked(True)
    window._poll_spotify_profile()

    assert window.profile == base
    assert backend.applied == []
    assert window.spotify_status.text() == "Spotify paused."

    window._spotify_return_profile = None
    calls_before = len(calls)
    window.auto_spotify_switch.setChecked(False)
    window.auto_spotify_switch.setChecked(True)
    monkeypatch.setattr(main_window, "get_spotify_playback", lambda: None)
    window._poll_spotify_profile()

    assert backend.applied == []
    assert window.spotify_status.text() == "Spotify is not running."
    window.spotify_timer.stop()


def test_spotify_switching_pauses_while_game_profile_is_active(qtbot, monkeypatch):
    from audiolab.services.spotify_mpris import SpotifyPlayback

    window, backend, base, tagged, mapped, calls = _spotify_window(
        qtbot, monkeypatch, SpotifyPlayback("Playing", ("Daft Punk",), "One More Time"))
    game = EqualizerProfile("Open World RPG", "arctis_nova_7", [2.0] * 10, game_executable="demo.exe")
    window.profiles = [base, tagged, mapped, game]
    window._refresh_profile_choices(base.name)
    window.auto_spotify_switch.setChecked(True)
    assert window.profile == mapped
    window._active_spotify_profile = None

    # A game profile takes priority: Spotify must not steal the engine.
    window.auto_game_switch.blockSignals(True)
    window.auto_game_switch.setChecked(True)
    window.auto_game_switch.blockSignals(False)
    window._active_game_profile = game
    applied_before = len(backend.applied)
    window._poll_spotify_profile()

    assert len(backend.applied) == applied_before
    assert "paused while game profile 'Open World RPG' is active" in window.spotify_status.text()

    window._active_game_profile = None
    window._poll_spotify_profile()
    assert backend.applied[-1] is mapped
    window.spotify_timer.stop()
    window.game_timer.stop()


def test_spotify_switching_pauses_during_ab_and_bypass(qtbot, monkeypatch):
    from audiolab.services.spotify_mpris import SpotifyPlayback

    window, backend, base, tagged, mapped, calls = _spotify_window(
        qtbot, monkeypatch, SpotifyPlayback("Playing", ("Daft Punk",), "One More Time"))
    window.auto_spotify_switch.setChecked(True)
    window._active_spotify_profile = None
    window.profile = base
    backend.profile = base
    window._refresh_pipewire_status()
    applied_before = len(backend.applied)

    window._ab_test_active = True
    window._poll_spotify_profile()
    assert len(backend.applied) == applied_before
    assert "paused while A/B, measurement, bypass or output-device recovery is active" in window.spotify_status.text()
    window._ab_test_active = False

    backend.running = False
    window._refresh_pipewire_status()
    window._poll_spotify_profile()
    assert len(backend.applied) == applied_before
    assert "paused while the EQ engine is off" in window.spotify_status.text()
    window.spotify_timer.stop()


def test_spotify_apply_failure_is_reported_and_retried(qtbot, monkeypatch):
    from audiolab.services.spotify_mpris import SpotifyPlayback

    window, backend, base, tagged, mapped, calls = _spotify_window(
        qtbot, monkeypatch, SpotifyPlayback("Playing", ("Daft Punk",), "One More Time"))
    backend.fail = "engine exploded"
    window.auto_spotify_switch.setChecked(True)

    assert window._active_spotify_profile is None
    assert "Could not apply Daft Punk through PipeWire" in window.spotify_status.text()

    backend.fail = None
    window._poll_spotify_profile()

    assert window._active_spotify_profile is mapped
    assert backend.applied[-1] is mapped
    assert "Active Spotify profile: Daft Punk" in window.spotify_status.text()
    window.spotify_timer.stop()


def test_spotify_mpris_error_is_shown_without_changing_profile(qtbot, monkeypatch):
    from audiolab.services.spotify_mpris import SpotifyMprisError, SpotifyPlayback

    window, backend, base, tagged, mapped, calls = _spotify_window(
        qtbot, monkeypatch, SpotifyPlayback("Playing", ("Daft Punk",), "One More Time"))
    monkeypatch.setattr(main_window, "get_spotify_playback",
                        lambda: (_ for _ in ()).throw(SpotifyMprisError("busctl is not installed")))
    window.auto_spotify_switch.setChecked(True)

    assert backend.applied == []
    assert "Could not read Spotify playback: busctl is not installed" in window.spotify_status.text()
    window.spotify_timer.stop()


def test_turning_spotify_switching_off_restores_previous_profile(qtbot, monkeypatch):
    from audiolab.services.spotify_mpris import SpotifyPlayback

    window, backend, base, tagged, mapped, calls = _spotify_window(
        qtbot, monkeypatch, SpotifyPlayback("Playing", ("Daft Punk",), "One More Time"))
    window.auto_spotify_switch.setChecked(True)
    assert window.profile == mapped

    window.auto_spotify_switch.setChecked(False)

    assert not window.spotify_timer.isActive()
    assert window.profile == base
    assert backend.applied[-1] == base
    assert window._active_spotify_profile is None
    assert window.spotify_status.text() == "Automatic Spotify switching is off."


def test_spotify_profile_tag_controls_edit_current_profile(qtbot, monkeypatch):
    window, backend = _window(qtbot, monkeypatch)
    profile = window.profile

    window.spotify_profile_check.setChecked(True)
    window.spotify_artists_edit.setText("The Weeknd, Daft Punk")
    window._spotify_artists_changed(window.spotify_artists_edit.text())

    assert profile.spotify_profile is True
    assert profile.spotify_artists == ["The Weeknd", "Daft Punk"]

    other = EqualizerProfile("Other", profile.device_id, [0.0] * 10, spotify_profile=False, spotify_artists=["X"])
    window._load_profile_into_ui(other)
    assert window.spotify_profile_check.isChecked() is False
    assert window.spotify_artists_edit.text() == "X"

    window._load_profile_into_ui(profile)
    assert window.spotify_profile_check.isChecked() is True
    assert window.spotify_artists_edit.text() == "The Weeknd, Daft Punk"


def test_spotify_logs_into_engine_status_through_in_place_apply(qtbot, monkeypatch):
    """The Spotify watcher reuses the same apply path (in place when the engine allows it)."""
    from audiolab.services.spotify_mpris import SpotifyPlayback

    window, backend, base, tagged, mapped, calls = _spotify_window(
        qtbot, monkeypatch, SpotifyPlayback("Playing", ("Daft Punk",), "One More Time"))
    backend.live_apply = True

    window.auto_spotify_switch.setChecked(True)

    assert backend.profile is mapped
    assert "output: " + HARDWARE_SINK in window.apo_status.text()
    assert window.profile_choice.currentText() == "Daft Punk"
    window.spotify_timer.stop()


class FakeGenreWorker:
    """Stands in for the background Spotify Web API genre lookup thread."""

    instances = []
    auto_result = None  # (genres, error): finish synchronously during start()

    def __init__(self, key, playback, parent=None):
        self.key = key
        self.playback = playback
        self.done = FakeSignal()
        self.started = False
        FakeGenreWorker.instances.append(self)

    def start(self):
        self.started = True
        if FakeGenreWorker.auto_result is not None:
            genres, error = FakeGenreWorker.auto_result
            self.finish(genres, error)

    def finish(self, genres, error=None):
        self.done.emit(self.key, genres, error)

    def isRunning(self):
        return False


def _genre_window(qtbot, monkeypatch, playback, extra_profiles=()):
    from audiolab.services.spotify_mpris import SpotifyPlayback

    base = EqualizerProfile("Listening", "arctis_nova_7", [0.0] * 10)
    plain = EqualizerProfile("Spotify - Pop", "arctis_nova_7", [1.0] * 10, spotify_profile=True)
    rock = EqualizerProfile("Spotify - Rock", "arctis_nova_7", [2.0] * 10, spotify_genres=["rock"])
    jazz = EqualizerProfile("Spotify - Jazz", "arctis_nova_7", [-2.0] * 10, spotify_genres=["jazz", "bebop"])
    window, backend = _window(qtbot, monkeypatch, running_profile=base)
    window.profiles = [base, plain, rock, jazz, *extra_profiles]
    window._refresh_profile_choices(base.name)
    FakeGenreWorker.instances = []
    FakeGenreWorker.auto_result = None
    monkeypatch.setattr(main_window, "_SpotifyGenreWorker", FakeGenreWorker)
    current = [playback]

    def fake_playback():
        calls.append(1)
        return current[0]

    calls = []
    monkeypatch.setattr(main_window, "get_spotify_playback", fake_playback)
    window._genre_playback = current
    return window, backend, base, plain, rock, jazz, calls


def test_spotify_genre_lookup_waits_then_applies_genre_profile(qtbot, monkeypatch):
    from audiolab.services.spotify_mpris import SpotifyPlayback

    playback = SpotifyPlayback("Playing", ("Some Band",), "Song", "track-1")
    window, backend, base, plain, rock, jazz, calls = _genre_window(qtbot, monkeypatch, playback)

    window.auto_spotify_switch.setChecked(True)

    # A genre lookup is in flight: wait instead of applying the plain-tag profile.
    assert len(FakeGenreWorker.instances) == 1
    worker = FakeGenreWorker.instances[-1]
    assert worker.started and worker.key == "track-1" and worker.playback == playback
    assert backend.applied == []
    assert "Looking up genres..." in window.spotify_status.text()
    assert "Spotify: Song - Some Band" in window.spotify_status.text()

    # A timer tick while the lookup is still running does not start another worker.
    window._poll_spotify_profile()
    assert len(FakeGenreWorker.instances) == 1
    assert backend.applied == []

    worker.finish(["hard rock", "alternative rock"])

    assert window.profile is rock
    assert backend.applied[-1] is rock
    assert backend.apply_calls[-1].get("target_sink") == HARDWARE_SINK
    assert "Active Spotify profile: Spotify - Rock (genre: rock)" in window.spotify_status.text()
    window.spotify_timer.stop()


def test_spotify_genre_result_delivered_synchronously_still_applies(qtbot, monkeypatch):
    from audiolab.services.spotify_mpris import SpotifyPlayback

    window, backend, base, plain, rock, jazz, calls = _genre_window(
        qtbot, monkeypatch, SpotifyPlayback("Playing", ("Trio",), "Live", "track-j"))
    FakeGenreWorker.auto_result = (["bebop", "jazz"], None)
    try:
        window.auto_spotify_switch.setChecked(True)
    finally:
        FakeGenreWorker.auto_result = None

    assert window.profile is jazz
    assert "Active Spotify profile: Spotify - Jazz (genre: jazz)" in window.spotify_status.text()
    window.spotify_timer.stop()


def test_spotify_genre_lookup_runs_without_spotify_development_app(qtbot, monkeypatch):
    """Genres come from iTunes using MPRIS artist/title, so no developer app is required."""
    from audiolab.services.spotify_mpris import SpotifyPlayback

    playback = SpotifyPlayback("Playing", ("Some Band",), "Song", "track-1")
    window, backend, base, plain, rock, jazz, calls = _genre_window(qtbot, monkeypatch, playback)
    monkeypatch.setattr(main_window.spotify_genres, "web_api_configured", lambda: False)

    window.auto_spotify_switch.setChecked(True)

    assert len(FakeGenreWorker.instances) == 1
    worker = FakeGenreWorker.instances[-1]
    assert worker.key == "track-1" and worker.playback == playback
    assert "Looking up genres..." in window.spotify_status.text()
    assert backend.applied == []

    worker.finish(["rock"])
    assert window.profile is rock
    assert "Active Spotify profile: Spotify - Rock (genre: rock)" in window.spotify_status.text()
    window.spotify_timer.stop()


def test_spotify_genre_lookup_runs_even_without_track_id(qtbot, monkeypatch):
    """MPRIS artist/title alone are enough for the iTunes genre lookup."""
    from audiolab.services.spotify_mpris import SpotifyPlayback

    window, backend, base, plain, rock, jazz, calls = _genre_window(
        qtbot, monkeypatch, SpotifyPlayback("Playing", ("Some Band",), "Song"))
    window.auto_spotify_switch.setChecked(True)

    assert len(FakeGenreWorker.instances) == 1
    assert FakeGenreWorker.instances[-1].key == "Some Band|Song"
    FakeGenreWorker.instances[-1].finish(["jazz"])
    assert window.profile is jazz
    window.spotify_timer.stop()


def test_spotify_genre_lookup_does_not_run_while_paused(qtbot, monkeypatch):
    from audiolab.services.spotify_mpris import SpotifyPlayback

    window, backend, base, plain, rock, jazz, calls = _genre_window(
        qtbot, monkeypatch, SpotifyPlayback("Paused", ("Some Band",), "Song", "track-1"))
    window.auto_spotify_switch.setChecked(True)

    assert FakeGenreWorker.instances == []
    assert backend.applied == []
    window.spotify_timer.stop()


def test_spotify_genre_result_for_old_track_is_ignored(qtbot, monkeypatch):
    from audiolab.services.spotify_mpris import SpotifyPlayback

    window, backend, base, plain, rock, jazz, calls = _genre_window(
        qtbot, monkeypatch, SpotifyPlayback("Playing", ("A",), "First", "track-1"))
    window.auto_spotify_switch.setChecked(True)
    first_worker = FakeGenreWorker.instances[-1]

    # The track changes before the first lookup returns.
    window._genre_playback[0] = SpotifyPlayback("Playing", ("B",), "Second", "track-2")
    window._poll_spotify_profile()
    assert len(FakeGenreWorker.instances) == 2
    second_worker = FakeGenreWorker.instances[-1]
    first_worker.finish(["rock"])
    assert backend.applied == []  # stale result ignored, still waiting for track-2
    assert "Looking up genres..." in window.spotify_status.text()

    second_worker.finish(["jazz"])
    assert window.profile is jazz
    assert "track" not in window.spotify_status.text()
    assert "(genre: jazz)" in window.spotify_status.text()
    window.spotify_timer.stop()


def test_spotify_genre_failure_falls_back_to_plain_tag_and_reports(qtbot, monkeypatch):
    from audiolab.services.spotify_mpris import SpotifyPlayback

    window, backend, base, plain, rock, jazz, calls = _genre_window(
        qtbot, monkeypatch, SpotifyPlayback("Playing", ("A",), "Song", "track-1"))
    window.auto_spotify_switch.setChecked(True)
    worker = FakeGenreWorker.instances[-1]

    worker.finish([], "Spotify Web API rate limit reached - try again shortly.")

    assert window.profile is plain
    assert "Active Spotify profile: Spotify - Pop | Spotify: Song - A" in window.spotify_status.text()
    assert "genre lookup failed: Spotify Web API rate limit reached" in window.spotify_status.text()
    # The failed track is not looked up again on every poll.
    window._poll_spotify_profile()
    assert len(FakeGenreWorker.instances) == 1
    window.spotify_timer.stop()


def test_spotify_genre_tags_controls_and_web_status(qtbot, monkeypatch):
    window, backend = _window(qtbot, monkeypatch)
    profile = window.profile

    window.spotify_genres_edit.setText("Rock, Metal")
    window._spotify_genres_changed(window.spotify_genres_edit.text())
    assert profile.spotify_genres == ["Rock", "Metal"]
    assert "spotify_web_api.json" in window.spotify_web_status.text()
    assert "Genre lookup: on" in window.spotify_web_status.text()
    assert "iTunes Search API" in window.spotify_web_status.text()
    assert "Optional" in window.spotify_web_status.text()

    monkeypatch.setattr(main_window.spotify_genres, "web_api_configured", lambda: True)
    other = EqualizerProfile("Rock", profile.device_id, [0.0] * 10, spotify_genres=["rock", "hard rock"])
    window._load_profile_into_ui(other)
    assert window.spotify_genres_edit.text() == "rock, hard rock"
    assert "artist names from your Spotify developer app" in window.spotify_web_status.text()
    assert "Optional" not in window.spotify_web_status.text()


def test_spotify_auto_switch_can_be_enabled_with_only_genre_tags(qtbot, monkeypatch):
    window, backend = _window(qtbot, monkeypatch)
    rock = EqualizerProfile("Spotify - Rock", "arctis_nova_7", [2.0] * 10, spotify_genres=["rock"])
    window.profiles = [EqualizerProfile("Listening", "arctis_nova_7", [0.0] * 10), rock]
    window._refresh_profile_choices("Listening")
    monkeypatch.setattr(main_window, "get_spotify_playback", lambda: None)

    window.auto_spotify_switch.setChecked(True)

    assert window.auto_spotify_switch.isChecked() is True
    assert window.spotify_timer.isActive()
    window.spotify_timer.stop()
