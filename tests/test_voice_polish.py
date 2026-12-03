import sys
from pathlib import Path

import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "pipeline"))
import voice  # noqa: E402


def test_polish_keeps_length_and_is_finite():
    sr = voice.SR
    t = np.arange(sr) / sr
    wav = (0.3 * np.sin(2 * np.pi * 220 * t)).astype(np.float32)
    out = voice._polish(wav)
    assert out.shape == wav.shape
    assert np.isfinite(out).all()


def test_polish_off(monkeypatch):
    monkeypatch.setitem(voice.CONFIG, "voice_polish", False)
    wav = np.ones(100, dtype=np.float32)
    assert voice._polish(wav) is wav
