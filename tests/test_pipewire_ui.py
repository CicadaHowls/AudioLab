"""Linux UI path: AudioLabWindow driving the native PipeWire backend."""

from PySide6.QtWidgets import QMessageBox

import audiolab.ui.main_window as main_window
from audiolab.integrations import pipewire as pipewire_backend
from audiolab.models.profile import EqualizerProfile

HARDWARE_SINK = "alsa_output.usb-SteelSeries_Arctis_Nova_7-00.analog-stereo"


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
        self.live_calls = []
        self.live_fail = None

    def status(self):
        running = self.running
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
            "target_sink": self.previous_default if running else None,
            "make_default": True if running else None,
            "applied_at": None,
            "default_sink": pipewire_backend.ENGINE_INPUT_NODE if running else self.previous_default,
            "is_default_sink": running,
            "input_node_present": running,
            "output_node_present": running,
            "nodes": [],
        }

    def apply(self, profile, **kwargs):
        self.applied.append(profile)
        if self.fail:
            raise pipewire_backend.PipeWireError(self.fail)
        self.running = True
        self.profile = profile
        return {"ok": True, **self.status()}

    def bypass(self):
        self.bypassed += 1
        self.running = False
        return {"ok": True, "stopped": True, "restored_default_sink": self.previous_default,
                "available": True}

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
    monkeypatch.setattr(
        pipewire_backend,
        "diagnose_pipewire",
        lambda: {"ok": True, "tools": {"pipewire": "/usr/bin/pipewire", "pw-dump": "/usr/bin/pw-dump",
                                       "wpctl": "/usr/bin/wpctl"},
                 "pipewire_version": "PipeWire 1.6.12", "status": backend.status()},
    )


def _window(qtbot, monkeypatch):
    monkeypatch.setenv("AUDIOLAB_BACKEND", "pipewire")
    FakeQProcess.instances = []
    monkeypatch.setattr(main_window, "QProcess", FakeQProcess)
    backend = FakePipeWire()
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
