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
    window.sliders[2].setValue(40)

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
    window.sliders[0].setValue(50)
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
    window.sliders[1].setValue(30)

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
    window.sliders[2].setValue(40)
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
    window.sliders[5].setValue(60)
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
    window.sliders[5].setValue(60)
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

    window.sliders[0].setValue(30)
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
    window.sliders[3].setValue(-30)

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


def test_game_rule_focused_applies_curve_and_restores(qtbot, monkeypatch):
    from audiolab.services.game_detection import FocusedWindow, RunningProcess
    from audiolab.services.game_rules import GameRule

    base = EqualizerProfile("Personal listening profile", "arctis_nova_7", [0.5] * 10, preamp_db=-1.0)
    main_window.ProfileStore().save([base])
    window, backend = _window(qtbot, monkeypatch)
    rule = GameRule("fortnite", "Fortnite", executables=["fortnite.exe"],
                    offsets_db=[1.0] * 10, preamp_trim_db=-2.0)
    window.game_rules = [rule]
    window._refresh_game_rule_choices(rule.id)
    state = {
        "procs": [RunningProcess(pid=50, comm="fortnite.exe",
                                 exe_names=frozenset({"fortnite.exe"}))],
        "focus": FocusedWindow(pid=50),
    }
    monkeypatch.setattr(main_window, "running_process_names", lambda: set())
    monkeypatch.setattr(main_window, "scan_running_processes", lambda: state["procs"])
    monkeypatch.setattr(main_window, "get_focused_window", lambda: state["focus"])
    monkeypatch.setattr(main_window, "get_spotify_playback", lambda: None)
    monkeypatch.setattr(QMessageBox, "question", lambda *a, **k: QMessageBox.Yes)

    window.auto_game_switch.setChecked(True)

    assert window.profile.name == "Fortnite"
    assert window.profile.source == "game_auto"
    assert window.profile.graphic_gains == [1.5] * 10
    assert window.profile.preamp_db == -3.0
    assert backend.applied[-1].name == "Fortnite"
    assert window._active_game_focused is True
    assert "Active game profile: Fortnite (focused)" in window.game_status.text()

    # Game closed: restore the base profile.
    state["procs"] = []
    state["focus"] = FocusedWindow(pid=1)
    window._poll_game_profiles()
    assert window.profile == base
    assert backend.applied[-1] == base
    assert window._active_game_profile is None
    assert "Game closed; restored the previous profile." in window.game_status.text()
    window.game_timer.stop()


def test_spotify_beats_background_game_but_focused_game_beats_spotify(qtbot, monkeypatch):
    from audiolab.services.game_detection import FocusedWindow, RunningProcess
    from audiolab.services.game_rules import GameRule
    from audiolab.services.spotify_mpris import SpotifyPlayback

    playback = [SpotifyPlayback("Playing", ("Daft Punk",), "One More Time")]
    window, backend, base, tagged, mapped, calls = _spotify_window(qtbot, monkeypatch, playback[0])
    monkeypatch.setattr(main_window, "get_spotify_playback", lambda: playback[0])
    rule = GameRule("fortnite", "Fortnite", executables=["fortnite.exe"], offsets_db=[1.0] * 10)
    window.game_rules = [rule]
    window._refresh_game_rule_choices(rule.id)
    proc = RunningProcess(pid=50, comm="fortnite.exe", exe_names=frozenset({"fortnite.exe"}))
    state = {"procs": [proc], "focus": FocusedWindow(pid=999)}
    monkeypatch.setattr(main_window, "running_process_names", lambda: set())
    monkeypatch.setattr(main_window, "scan_running_processes", lambda: state["procs"])
    monkeypatch.setattr(main_window, "get_focused_window", lambda: state["focus"])
    monkeypatch.setattr(QMessageBox, "question", lambda *a, **k: QMessageBox.Yes)
    window.auto_spotify_switch.setChecked(True)
    assert window.profile == mapped
    window.auto_game_switch.setChecked(True)

    # Background game does not steal the engine from Spotify.
    assert window.profile == mapped
    assert window._active_game_profile is None
    assert "Spotify has priority" in window.game_status.text()

    # A focused game outranks Spotify, and Spotify waits.
    state["focus"] = FocusedWindow(pid=50)
    window._poll_game_profiles()
    assert window.profile.name == "Fortnite"
    assert window._active_game_focused is True
    applied_before = len(backend.applied)
    window._poll_spotify_profile()
    assert len(backend.applied) == applied_before
    assert "paused while game profile 'Fortnite' is active" in window.spotify_status.text()

    # Unfocus the game while Spotify keeps playing: the Spotify poll sees the
    # fresh focus itself and takes over without waiting for a manual reset.
    state["focus"] = FocusedWindow(pid=999)
    window._poll_spotify_profile()
    assert window.profile == mapped
    assert window._active_game_profile is None
    assert window._active_game_focused is False

    # Pause Spotify while the background game is still running: the game rule
    # becomes active via the next game poll.
    playback[0] = SpotifyPlayback("Paused", ("Daft Punk",), "One More Time")
    window._poll_spotify_profile()
    window._poll_game_profiles()
    assert window.profile.name == "Fortnite"
    assert window._active_game_focused is False
    window.spotify_timer.stop()
    window.game_timer.stop()


def test_focused_game_handoff_to_spotify_works_from_either_poll(qtbot, monkeypatch):
    from audiolab.services.game_detection import FocusedWindow, RunningProcess
    from audiolab.services.game_rules import GameRule
    from audiolab.services.spotify_mpris import SpotifyPlayback

    playback = [SpotifyPlayback("Playing", ("Daft Punk",), "One More Time")]
    window, backend, base, tagged, mapped, calls = _spotify_window(qtbot, monkeypatch, playback[0])
    monkeypatch.setattr(main_window, "get_spotify_playback", lambda: playback[0])
    rule = GameRule("fortnite", "Fortnite", executables=["fortnite.exe"], offsets_db=[1.0] * 10)
    window.game_rules = [rule]
    window._refresh_game_rule_choices(rule.id)
    proc = RunningProcess(pid=50, comm="fortnite.exe", exe_names=frozenset({"fortnite.exe"}))
    state = {"procs": [proc], "focus": FocusedWindow(pid=50)}
    monkeypatch.setattr(main_window, "running_process_names", lambda: set())
    monkeypatch.setattr(main_window, "scan_running_processes", lambda: state["procs"])
    monkeypatch.setattr(main_window, "get_focused_window", lambda: state["focus"])
    monkeypatch.setattr(QMessageBox, "question", lambda *a, **k: QMessageBox.Yes)
    window.auto_spotify_switch.setChecked(True)
    window.auto_game_switch.setChecked(True)
    assert window.profile.name == "Fortnite"
    assert window._active_game_focused is True

    # Focus lost, game still running in background: the game poll itself hands
    # the engine to Spotify and clears the stale focused state.
    state["focus"] = FocusedWindow(pid=999)
    window._poll_game_profiles()
    assert window.profile == mapped
    assert window._active_game_profile is None
    assert window._active_game_focused is False
    assert "Spotify has priority" in window.game_status.text()
    assert window.spotify_status.text().startswith("Active Spotify profile: Daft Punk")

    # Refocus the game, then hand off again with only the Spotify poll running.
    state["focus"] = FocusedWindow(pid=50)
    window._poll_game_profiles()
    assert window.profile.name == "Fortnite"
    state["focus"] = FocusedWindow(pid=999)
    window._poll_spotify_profile()
    assert window.profile == mapped
    assert window._active_game_profile is None

    # Pausing Spotify returns to the background game rule, not the base curve.
    playback[0] = SpotifyPlayback("Paused", ("Daft Punk",), "One More Time")
    window._poll_spotify_profile()
    window._poll_game_profiles()
    assert window.profile.name == "Fortnite"
    assert window._active_game_focused is False
    window.spotify_timer.stop()
    window.game_timer.stop()


def test_window_migrates_legacy_game_profiles_into_shared_rules(qtbot, monkeypatch):
    base = EqualizerProfile("Personal listening profile", "arctis_nova_7", [0.0] * 10)
    legacy = EqualizerProfile("Demo - Open-world RPG / story immersion", "arctis_nova_7",
                              [1.0] * 10, preamp_db=-1.5, source="game_template",
                              game_executable="demo.exe")
    main_window.ProfileStore().save([base, legacy])

    window, backend = _window(qtbot, monkeypatch)

    assert [p.name for p in window.profiles] == ["Personal listening profile"]
    assert len(window.game_rules) == 1
    rule = window.game_rules[0]
    assert rule.name == "Demo"
    assert "demo.exe" in rule.executables
    assert rule.device_curves["arctis_nova_7"] == {"gains": [1.0] * 10, "preamp_db": -1.5}
    assert main_window.GameRuleStore().path.exists()
    assert main_window.ProfileStore().path.with_name("profiles-pre-game-rules.json").exists()
    assert "Demo" in window.game_profiles_status.text()


def test_creating_game_rule_saves_shared_rule_and_headset_curve(qtbot, monkeypatch):
    base = EqualizerProfile("Personal listening profile", "arctis_nova_7", [0.5] * 10, preamp_db=-1.0)
    main_window.ProfileStore().save([base])
    window, backend = _window(qtbot, monkeypatch)

    window.game_name.setText("Demo Game")
    window.game_executable.setText(r"C:\Games\DemoGame\Demo.exe")
    window.game_steam_appid.setText("12345, 67890")
    window.game_goal.setCurrentIndex(window.game_goal.findData("competitive"))
    window.game_use_current_curve.setChecked(True)
    window.create_game_rule()

    assert len(window.game_rules) == 1
    rule = window.game_rules[0]
    assert rule.name == "Demo Game"
    assert "demo.exe" in rule.executables
    assert rule.steam_appids == ["12345", "67890"]
    assert rule.device_curves["arctis_nova_7"]["gains"] == [0.5] * 10
    assert rule.device_curves["arctis_nova_7"]["preamp_db"] == -1.0
    saved = main_window.GameRuleStore().load()
    assert len(saved) == 1 and saved[0].name == "Demo Game"
    assert "Game rule saved: Demo Game" in window.game_status.text()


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


def test_selecting_headset_switches_output_device_and_applies_its_profile(qtbot, monkeypatch):
    JBL_SINK = "bluez_output.28_FA_19_BD_D1_D2.1"
    arctis = EqualizerProfile("Personal listening profile", "arctis_nova_7", [0.0] * 10, preamp_db=-1.0)
    jbl = EqualizerProfile("Personal listening profile", "jbl_flip_6", [1.7, 1.6, 0.7] + [0.0] * 7)
    main_window.ProfileStore().save([arctis, jbl])
    window, backend = _window(qtbot, monkeypatch, running_profile=arctis)
    backend.devices.append({"id": 121, "name": JBL_SINK, "description": "Party Pill", "is_default": False})
    window._refresh_pipewire_devices()

    assert window.device.currentData() == "arctis_nova_7"
    assert window.pw_output_combo.currentData() == HARDWARE_SINK

    window.device.setCurrentIndex(window.device.findData("jbl_flip_6"))

    assert window.profile.device_id == "jbl_flip_6"
    assert backend.applied[-1].device_id == "jbl_flip_6"
    assert backend.apply_calls[-1]["target_sink"] == JBL_SINK
    assert backend.target_sink == JBL_SINK
    assert window.pw_output_combo.currentData() == JBL_SINK
    assert "Output switched to Party Pill" in window.apo_status.text()

    window.device.setCurrentIndex(window.device.findData("arctis_nova_7"))

    assert backend.applied[-1].device_id == "arctis_nova_7"
    assert backend.apply_calls[-1]["target_sink"] == HARDWARE_SINK
    assert window.pw_output_combo.currentData() == HARDWARE_SINK


def test_selecting_headset_with_engine_stopped_sets_picker_target_only(qtbot, monkeypatch):
    JBL_SINK = "bluez_output.28_FA_19_BD_D1_D2.1"
    main_window.ProfileStore().save([
        EqualizerProfile("Personal listening profile", "arctis_nova_7"),
        EqualizerProfile("Personal listening profile", "jbl_flip_6"),
    ])
    window, backend = _window(qtbot, monkeypatch)
    backend.devices.append({"id": 121, "name": JBL_SINK, "description": "Party Pill", "is_default": False})
    window._refresh_pipewire_devices()

    window.device.setCurrentIndex(window.device.findData("jbl_flip_6"))

    assert backend.applied == []
    assert window.pw_output_combo.currentData() == JBL_SINK
    assert "Output device set to Party Pill" in window.apo_status.text()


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

    window.sliders[1].setValue(30)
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
    assert window.sliders[0].value() == 20 and window.sliders[8].value() == -20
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
    assert window.profile_choice.currentText() == "Listening"
    assert "Spotify stopped; restored the previous profile." in window.spotify_status.text()
    window.spotify_timer.stop()


def test_spotify_restore_updates_dropdown_and_preamp_for_engine_synced_profile(qtbot, monkeypatch):
    from audiolab.services.spotify_mpris import SpotifyPlayback

    base = EqualizerProfile("Personal listening profile", "arctis_nova_7", [1.7, 1.6, 0.7] + [0.0] * 7,
                            preamp_db=-1.7)
    mapped = EqualizerProfile("Spotify - Synthwave", "arctis_nova_7", [2.0, 2.0, 1.0] + [0.0] * 7,
                              preamp_db=-1.0, spotify_artists=["Daft Punk"])
    playback = [SpotifyPlayback("Playing", ("Daft Punk",), "One More Time")]
    window, backend = _window(qtbot, monkeypatch, running_profile=base)
    window.profiles = [base, mapped]
    window._refresh_profile_choices(base.name)
    monkeypatch.setattr(main_window, "get_spotify_playback", lambda: playback[0])
    window.auto_spotify_switch.setChecked(True)

    assert window.profile_choice.currentText() == "Spotify - Synthwave"
    assert window.preamp_spin.value() == -1.0

    playback[0] = SpotifyPlayback("Paused", ("Daft Punk",), "One More Time")
    window._poll_spotify_profile()

    assert window.profile == base
    assert window.profile_choice.currentText() == "Personal listening profile"
    assert window.preamp_spin.value() == -1.7
    assert backend.applied[-1] == base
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
    window._active_game_focused = True
    applied_before = len(backend.applied)
    window._poll_spotify_profile()

    assert len(backend.applied) == applied_before
    assert "paused while game profile 'Open World RPG' is active" in window.spotify_status.text()

    window._active_game_profile = None
    window._active_game_focused = False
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


def test_band_sliders_use_tenth_db_steps_and_keep_fractional_gains(qtbot, monkeypatch):
    profile = EqualizerProfile(
        "Fine", main_window.HEADPHONES[0].id,
        [1.5, 1.5, 0.5, 0.0, 0.0, -0.5, 0.3, 0.8, 1.2, 0.8], preamp_db=-1.0)
    main_window.ProfileStore().save([profile])

    window, backend = _window(qtbot, monkeypatch, running_profile=profile)

    # Fractional gains load exactly into the sliders (0.1 dB per step) and no
    # spurious auto-apply happens while the sliders are populated.
    assert [s.value() for s in window.sliders] == [15, 15, 5, 0, 0, -5, 3, 8, 12, 8]
    assert window.profile.graphic_gains == profile.graphic_gains
    assert window.sliders[6].minimum() == -120 and window.sliders[6].maximum() == 120
    assert backend.applied == []

    window.sliders[6].setValue(35)
    assert window.profile.graphic_gains[6] == 3.5
    assert window.slider_value_labels[6].text() == "+3.5 dB"

    window._nudge_bands([0], -1)
    assert window.profile.graphic_gains[0] == 0.5
    assert window.sliders[0].value() == 5


def test_engine_drift_warning_shows_and_reapply_clears_it(qtbot, monkeypatch):
    window, backend = _window(qtbot, monkeypatch)
    window.apply_btn.click()
    assert window.pw_drift_label.isHidden()
    applied_before = len(backend.applied)

    # Simulate the engine output being intercepted by another filter sink.
    healthy_status = backend.status

    def drifted_status():
        status = healthy_status()
        status["output_linked"] = False
        status["output_link_targets"] = [HDMI_SINK]
        return status

    monkeypatch.setattr(pipewire_backend, "get_pipewire_status", drifted_status)
    window._refresh_pipewire_status()

    assert not window.pw_drift_label.isHidden()
    text = window.pw_drift_label.text()
    assert "Engine check:" in text
    assert f"routed to {HDMI_SINK} instead of {HARDWARE_SINK}" in text
    assert "Re-apply current profile" in text

    # The existing Re-apply button repairs it; a healthy status hides the warning.
    monkeypatch.setattr(pipewire_backend, "get_pipewire_status", backend.status)
    window.pw_reapply_btn.click()

    assert len(backend.applied) == applied_before + 1
    assert window.pw_drift_label.isHidden()
