"""Free narration with Kokoro TTS, plus word-level timings for captions."""
import re
import secrets
from pathlib import Path

import numpy as np
import soundfile as sf

from common import CONFIG, log

SR = 24000
SCENE_GAP = 0.2    # seconds of silence between scenes (owner 2026-11-29: cut dead air)
MAX_PAUSE = 0.24   # longest pause the TTS may keep between its chunks
LEAD_IN = 0.0      # first word at 0.0 s: the hook must be heard instantly


def _polish(wav: np.ndarray) -> np.ndarray:
    """Studio-style voice chain (homebeacon audio-fx voice_polish, 2026-12-02): cut rumble, lift presence, even out
    the level, a touch of room. Same length and sample rate, so word timings stay exact. Off or failing = raw voice."""
    if not CONFIG.get("voice_polish", True):
        return wav
    try:
        from pedalboard import Compressor, HighpassFilter, PeakFilter, Pedalboard, Reverb
        board = Pedalboard([
            HighpassFilter(cutoff_frequency_hz=80),
            PeakFilter(cutoff_frequency_hz=3500, gain_db=2.5, q=0.8),
            Compressor(threshold_db=-20, ratio=3, attack_ms=5, release_ms=120),
            Reverb(room_size=0.12, wet_level=0.06, dry_level=0.94),
        ])
        out = board(wav.astype(np.float32), SR)
        return out[: len(wav)] if len(out) >= len(wav) else np.pad(out, (0, len(wav) - len(out)))
    except Exception as e:  # noqa: BLE001
        log(f"Voice polish skipped ({type(e).__name__}: {str(e)[:120]})")
        return wav


def _clean(text: str) -> str:
    text = text.replace("—", ", ").replace("–", ", ").replace("...", "…")
    return re.sub(r"\s+", " ", text).strip()


def _proportional_words(text: str, start: float, dur: float) -> list[dict]:
    """Fallback timing: spread words over the chunk by character length."""
    words = text.split()
    if not words:
        return []
    weights = [len(w) + 2 for w in words]
    total = sum(weights)
    out, t = [], start
    for w, wt in zip(words, weights):
        d = dur * wt / total
        out.append({"word": w, "start": t, "end": t + d})
        t += d
    return out


def _tokens_to_words(tokens, offset: float) -> list[dict]:
    """Merge Kokoro tokens (punctuation is separate) into caption words."""
    words: list[dict] = []
    for tok in tokens or []:
        text = getattr(tok, "text", "") or ""
        st, et = getattr(tok, "start_ts", None), getattr(tok, "end_ts", None)
        if not text.strip():
            continue
        is_punct = not re.search(r"[A-Za-z0-9]", text)
        if is_punct and words:
            words[-1]["word"] += text
            continue
        if st is None or et is None:
            return []  # timings missing -> caller falls back
        words.append({"word": text, "start": offset + float(st), "end": offset + float(et)})
    return words


_PIPE = {}


def narrate(story: dict, outdir: Path, speed: float | None = None) -> dict:
    from kokoro import KPipeline  # heavy import, keep local

    if "pipe" not in _PIPE:  # re-voicing at another speed reuses the loaded model
        _PIPE["pipe"] = KPipeline(lang_code=CONFIG.get("voice_lang", "a"))
    pipe = _PIPE["pipe"]
    # One randomly chosen eligible voice per NEW story; persisted on the story for resumes.
    # Do not change the voice when adjusting speech speed or regenerating narration.
    if not story.get("narrator_voice"):
        candidates = list(dict.fromkeys(CONFIG.get("voice_test_pool") or
            ["af_heart", "am_michael", "af_bella", "am_adam"]))
        if not candidates:
            raise ValueError("No narrator voices configured")
        previous = (story.get("_previous_narrator_voice") or CONFIG.get("voice_previous") or "").strip()
        choices = [v for v in candidates if v != previous] or candidates
        story["narrator_voice"] = secrets.choice(choices)
    voice = story["narrator_voice"]
    log(f"Narrator voice: {voice}")
    speed = float(speed or CONFIG.get("voice_speed", 1.0))

    pieces = [np.zeros(int(LEAD_IN * SR), dtype=np.float32)]
    t = LEAD_IN
    words: list[dict] = []
    scene_times: list[tuple[float, float]] = []

    for i, scene in enumerate(story["scenes"]):
        text = _clean(scene["narration"])
        scene_start = t
        for result in pipe(text, voice=voice, speed=speed, split_pattern=r"\n+"):
            audio = result.audio
            if audio is None:
                continue
            audio = audio.detach().cpu().numpy() if hasattr(audio, "detach") else np.asarray(audio)
            audio = audio.astype(np.float32).flatten()
            trim = 0.0
            if len(audio):  # cut dead air (owner 2026-11-29): the TTS's own silence around every chunk
                loud = np.flatnonzero(np.abs(audio) > 0.02 * (float(np.max(np.abs(audio))) or 1.0))
                keep_lead = 0.02 if not words else MAX_PAUSE / 2
                cut = max(0, int(loud[0]) - int(keep_lead * SR)) if len(loud) else 0
                end = min(len(audio), int(loud[-1]) + int(MAX_PAUSE / 2 * SR)) if len(loud) else len(audio)
                audio, trim = audio[cut:end], cut / SR
            dur = len(audio) / SR
            chunk_words = _tokens_to_words(getattr(result, "tokens", None), t - trim)
            for w in chunk_words:
                w["start"], w["end"] = max(0.0, w["start"]), max(0.05, w["end"])
            if not chunk_words:
                chunk_words = _proportional_words(getattr(result, "graphemes", text) or text, t, dur)
            for w in chunk_words:
                w["scene"] = i
            words.extend(chunk_words)
            pieces.append(audio)
            t += dur
        gap = SCENE_GAP if i < len(story["scenes"]) - 1 else 0.0
        pieces.append(np.zeros(int(gap * SR), dtype=np.float32))
        t += gap
        scene_times.append((scene_start, t))

    wav = _polish(np.concatenate(pieces))
    peak = float(np.max(np.abs(wav))) or 1.0
    wav = wav / peak * 0.9
    path = outdir / "narration.wav"
    sf.write(path, wav, SR)
    log(f"Narration: {t:.1f}s at speed {speed:.2f}, {len(words)} words timed")
    return {"path": path, "duration": t, "words": words, "scene_times": scene_times, "speed": speed, "voice": voice}
