"""Linux UI path: AudioLabWindow driving the native PipeWire backend."""

from PySide6.QtWidgets import QMessageBox

import audiolab.ui.main_window as main_window
from audiolab.integrations import pipewire as pipewire_backend
from audiolab.models.profile import EqualizerProfile

HARDWARE_SINK = "alsa_output.usb-SteelSeries_Arctis_Nova_7-00.analog-stereo"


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


def _install_backend(monkeypatch, backend):
    monkeypatch.setattr(pipewire_backend, "get_pipewire_status", backend.status)
    monkeypatch.setattr(pipewire_backend, "apply_profile", backend.apply)
    monkeypatch.setattr(pipewire_backend, "bypass_engine", backend.bypass)
    monkeypatch.setattr(
        pipewire_backend,
        "diagnose_pipewire",
        lambda: {"ok": True, "tools": {"pipewire": "/usr/bin/pipewire", "pw-dump": "/usr/bin/pw-dump",
                                       "wpctl": "/usr/bin/wpctl"},
                 "pipewire_version": "PipeWire 1.6.12", "status": backend.status()},
    )


def _window(qtbot, monkeypatch):
    monkeypatch.setenv("AUDIOLAB_BACKEND", "pipewire")
    backend = FakePipeWire()
    _install_backend(monkeypatch, backend)
    window = main_window.AudioLabWindow()
    qtbot.addWidget(window)
    return window, backend


def test_window_uses_pipewire_backend_and_hides_windows_only_controls(qtbot, monkeypatch):
    window, backend = _window(qtbot, monkeypatch)

    assert window.apply_btn.text() == "Apply to PipeWire"
    assert window.measure_btn.isHidden()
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


def test_ab_test_applies_obvious_profile_and_restores(qtbot, monkeypatch):
    window, backend = _window(qtbot, monkeypatch)
    window.profile.name = "Music"
    window.sliders[2].setValue(4)
    window.apply_btn.click()

    window._toggle_ab_test()

    assert window._ab_test_active is True
    assert max(backend.applied[-1].graphic_gains) == 12.0
    assert window.ab_test_btn.text() == "Stop A/B test (restore)"

    window._toggle_ab_test()

    assert window._ab_test_active is False
    assert backend.applied[-1].name == "Music"
    assert backend.applied[-1].graphic_gains[2] == 4.0
    assert window.ab_test_btn.text() == "A/B test sound (obvious)"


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
