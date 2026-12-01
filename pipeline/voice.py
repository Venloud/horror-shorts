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

    human = bool(CONFIG.get("voice_humanize"))
    rng = np.random.default_rng(int.from_bytes((story.get("title") or "x").encode()[:8].ljust(8, b"_"), "big"))
    k_global, since_breath = 0, 9

    for i, scene in enumerate(story["scenes"]):
        text = _clean(scene["narration"])
        scene_start = t
        lines = _sentences(text) if human else [text]
        for li, line in enumerate(lines):
          plan = _line_plan(line, k_global, rng, speed) if human else {"speed": speed}
          if human and k_global and since_breath >= 2 and len(line.split()) >= 9:
              br = _breath(rng)  # a soft inhale before a long line, never two lines in a row
              pieces.append(br)
              t += len(br) / SR
              since_breath = 0
          since_breath += 1
          for result in pipe(line, voice=voice, speed=plan["speed"], split_pattern=r"\n+"):
            audio = result.audio
            if audio is None:
                continue
            audio = audio.detach().cpu().numpy() if hasattr(audio, "detach") else np.asarray(audio)
            audio = audio.astype(np.float32).flatten()
            trim = 0.0
            if len(audio):  # cut dead air (owner 2026-11-29): the TTS's own silence around every chunk
                loud = np.flatnonzero(np.abs(audio) > 0.02 * (float(np.max(np.abs(audio))) or 1.0))
                edge = 0.03 if human else MAX_PAUSE / 2  # humanized: the designed pause below replaces it
                keep_lead = 0.02 if not words else edge
                cut = max(0, int(loud[0]) - int(keep_lead * SR)) if len(loud) else 0
                end = min(len(audio), int(loud[-1]) + int(edge * SR)) if len(loud) else len(audio)
                audio, trim = audio[cut:end], cut / SR
            if human:
                audio = _shape(audio, plan)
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
          if human:
              last = i == len(story["scenes"]) - 1 and li == len(lines) - 1
              nxt = lines[li + 1] if li + 1 < len(lines) else ""
              pause = 0.0 if last else _pause_after(line, nxt, rng)
              pieces.append(np.zeros(int(pause * SR), dtype=np.float32))
              t += pause
          k_global += 1
        gap = (SCENE_GAP if i < len(story["scenes"]) - 1 else 0.0) if not human else 0.0
        pieces.append(np.zeros(int(gap * SR), dtype=np.float32))
        t += gap
        scene_times.append((scene_start, t))

    wav = np.concatenate(pieces)
    peak = float(np.max(np.abs(wav))) or 1.0
    wav = wav / peak * 0.9
    path = outdir / "narration.wav"
    sf.write(path, wav, SR)
    log(f"Narration: {t:.1f}s at speed {speed:.2f}, {len(words)} words timed")
    return {"path": path, "duration": t, "words": words, "scene_times": scene_times, "speed": speed, "voice": voice}

# ---------------------------------------------------------------- humanized delivery (owner 2026-11-30)
# Kokoro reads every line with the same flat energy. With config voice_humanize, each SENTENCE is voiced on its own
# so the delivery can breathe like a person: pauses sized by punctuation and what comes next, a soft inhale before
# some long lines, small speed and volume changes per line, a natural fall in loudness at the end of a statement,
# and a lift on the hook, questions and short punch lines. Small, imperfect variation on purpose.

_REVEAL = re.compile(r"^(it's called|here's|but|then|and the|now|so|that's why|remember|the trick)\b", re.IGNORECASE)


def _sentences(text: str) -> list[str]:
    parts = re.findall(r"[^.!?…]+(?:[.!?…]+[\"')\]]*|$)", text)
    return [p.strip() for p in parts if p.strip()]


def _line_plan(line: str, k: int, rng, base: float) -> dict:
    n = len(line.split())
    gain_db = float(rng.uniform(-1.2, 0.6))
    speed = base * float(rng.uniform(0.97, 1.03))
    if k == 0:  # the hook: a touch louder, steady pace
        gain_db, speed = 1.5, base
    elif line.endswith("?"):
        gain_db += 0.8
    elif n <= 5:  # short punch line ("It's called a forward slip."): slower and a little louder
        speed, gain_db = base * 0.94, gain_db + 1.0
    return {"speed": round(speed, 3), "gain_db": gain_db, "question": line.endswith("?"), "words": n}


def _shape(audio, plan: dict):
    """Volume per line + a gentle fall over the last third of a statement (questions keep their energy)."""
    g = 10 ** (plan.get("gain_db", 0.0) / 20)
    env = np.ones(len(audio), dtype=np.float32)
    if not plan.get("question") and len(audio) > SR // 2:
        k = len(audio) // 3
        env[-k:] = np.linspace(1.0, 10 ** (-1.8 / 20), k, dtype=np.float32)
    return (audio * env * g).astype(np.float32)


def _pause_after(line: str, nxt: str, rng) -> float:
    end = line.rstrip("\"')]")[-1:] if line else "."
    base = {"?": 0.42, "!": 0.32, "…": 0.45, ":": 0.34}.get(end, 0.27)
    if _REVEAL.match(nxt or ""):  # a beat before the turn / the answer
        base += 0.12
    if len(line.split()) <= 4:  # let a punch line land
        base += 0.08
    return round(base + float(rng.uniform(-0.05, 0.06)), 3)


def _breath(rng):
    """A soft synthetic inhale (shaped band-limited noise, about -32 dB under the voice peak), 0.22-0.3 s."""
    n = int(float(rng.uniform(0.22, 0.30)) * SR)
    noise = rng.standard_normal(n).astype(np.float32)
    spec = np.fft.rfft(noise)
    f = np.fft.rfftfreq(n, 1 / SR)
    spec *= ((f > 400) & (f < 3500)) * (1 / np.sqrt(np.maximum(f, 1) / 400))
    x = np.fft.irfft(spec, n).astype(np.float32)
    x /= (np.max(np.abs(x)) or 1.0)
    env = np.sin(np.linspace(0, np.pi, n)) ** 1.5
    return (x * env * 0.03).astype(np.float32)
