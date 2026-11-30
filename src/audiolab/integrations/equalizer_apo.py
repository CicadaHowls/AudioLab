from pathlib import Path
from audiolab.models.profile import EqualizerProfile, GRAPHIC_FREQUENCIES


def render_config(profile: EqualizerProfile) -> str:
    lines = [f"# AudioLab profile: {profile.name}", "# Review before importing into Equalizer APO.",
             f"Preamp: {profile.preamp_db:.2f} dB"]
    for frequency, gain in zip(GRAPHIC_FREQUENCIES, profile.graphic_gains):
        if gain:
            lines.append(f"Filter: ON PK Fc {frequency} Hz Gain {gain:.2f} dB Q 1.4")
    for band in profile.parametric_bands:
        if band.enabled and band.gain_db:
            lines.append(f"Filter: ON PK Fc {band.frequency:g} Hz Gain {band.gain_db:.2f} dB Q {band.q:g}")
    return "\n".join(lines) + "\n"


def export_config(profile: EqualizerProfile, path: Path) -> None:
    path.write_text(render_config(profile), encoding="utf-8")
