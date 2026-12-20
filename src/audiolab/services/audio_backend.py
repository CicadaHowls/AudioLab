"""Select which system-wide audio backend AudioLab drives.

Windows keeps the Equalizer APO bridge; Linux uses the native PipeWire
filter-chain backend.  ``AUDIOLAB_BACKEND=apo|pipewire`` overrides the choice
(used by tests and for explicit troubleshooting).
"""

from __future__ import annotations

import os
import sys

BACKEND_APO = "apo"
BACKEND_PIPEWIRE = "pipewire"


def audio_backend() -> str:
    value = os.environ.get("AUDIOLAB_BACKEND", "").strip().lower()
    if value in {BACKEND_APO, BACKEND_PIPEWIRE}:
        return value
    return BACKEND_PIPEWIRE if sys.platform.startswith("linux") else BACKEND_APO


def uses_pipewire() -> bool:
    return audio_backend() == BACKEND_PIPEWIRE
