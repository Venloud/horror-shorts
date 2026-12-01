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
    """Voice the story. With config voice_target_wpm (owner 2026-11-30: human narration pace, ~150-160 words a
    minute including pauses) and no speed forced by the caller, the first take is measured and, if it is more than
    4% off, voiced once more at a corrected speed."""
    narr = _narrate_once(story, outdir, speed)
    target = CONFIG.get("voice_target_wpm")
    if target and speed is None and narr["duration"] > 5:
        tries = [(narr["speed"], len(narr["words"]) / narr["duration"] * 60)]
        for _ in range(2):  # pauses don't scale with speed: secant steps, then keep the closest take
            s_, w_ = tries[-1]
            if abs(w_ / float(target) - 1) <= 0.03:
                break
            if len(tries) > 1 and tries[-1][1] != tries[-2][1]:
                (s0, w0), (s1, w1) = tries[-2], tries[-1]
                new = s1 + (float(target) - w1) * (s1 - s0) / (w1 - w0)
            else:
                new = s_ * float(target) / w_
            new = round(min(1.25, max(0.7, new)), 3)
            log(f"Pace {w_:.0f} wpm vs target {target}: re-voicing at speed {new}")
            narr = _narrate_once(story, outdir, new)
            tries.append((new, len(narr["words"]) / narr["duration"] * 60))
        best = min(tries, key=lambda x: abs(x[1] - float(target)))
        if best[0] != tries[-1][0]:
            narr = _narrate_once(story, outdir, best[0])
        narr["wpm"] = round(len(narr["words"]) / narr["duration"] * 60)
        log(f"Pace: {narr['wpm']} words per minute")
    return narr


def _narrate_once(story: dict, outdir: Path, speed: float | None = None) -> dict:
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
    delivery: list[dict] = []

    for i, scene in enumerate(story["scenes"]):
        text = _clean(scene["narration"])
        scene_start = t
        nxt_scene = story["scenes"][i + 1]["narration"] if i + 1 < len(story["scenes"]) else ""
        lines = _groups(_sentences(text)) if human else [text]
        for li, line in enumerate(lines):
          line, tags = _read_tags(line) if human else (line, {})
          if not line:
              continue
          plan = _line_plan(line, k_global, rng, speed, tags, last=i == len(story["scenes"]) - 1) if human \
              else {"speed": speed}
          if human:
              delivery.append({"line": line, **{k: plan[k] for k in ("emotion", "pitch", "speed", "gain_db",
                                                                      "emphasis")}})
          if human and k_global and since_breath >= 3 and len(line.split()) >= 10:
              br = _breath(rng)  # a soft inhale before a long line, never two lines in a row
              pieces.append(br)
              t += len(br) / SR
              since_breath = 0
          since_breath += 1
          for result in pipe(line, voice=voice, speed=plan["speed"] / plan.get("pitch", 1.0),
                             split_pattern=r"\n+"):
            audio = result.audio
            if audio is None:
                continue
            audio = audio.detach().cpu().numpy() if hasattr(audio, "detach") else np.asarray(audio)
            audio = audio.astype(np.float32).flatten()
            trim = 0.0
            if len(audio):  # cut dead air (owner 2026-11-29): the TTS's own silence around every chunk
                loud = np.flatnonzero(np.abs(audio) > 0.02 * (float(np.max(np.abs(audio))) or 1.0))
                edge = 0.08 if human else MAX_PAUSE / 2  # humanized: the designed pause below replaces it
                keep_lead = 0.02 if not words else edge
                cut = max(0, int(loud[0]) - int(keep_lead * SR)) if len(loud) else 0
                end = min(len(audio), int(loud[-1]) + int(edge * SR)) if len(loud) else len(audio)
                audio, trim = audio[cut:end], cut / SR
            chunk_words = _tokens_to_words(getattr(result, "tokens", None), t - trim)
            for w in chunk_words:
                w["start"], w["end"] = max(0.0, w["start"]), max(0.05, w["end"])
            if not chunk_words:
                chunk_words = _proportional_words(getattr(result, "graphemes", text) or text, t, len(audio) / SR)
            if human:
                audio, chunk_words = _tone(audio, chunk_words, t, plan.get("pitch", 1.0))
                audio = _shape(audio, plan)
                audio, chunk_words = _emphasize(audio, chunk_words, t, plan.get("emphasis"))
            dur = len(audio) / SR
            for w in chunk_words:
                w["scene"] = i
            words.extend(chunk_words)
            pieces.append(audio)
            t += dur
          if human:
              last = i == len(story["scenes"]) - 1 and li == len(lines) - 1
              nxt = lines[li + 1] if li + 1 < len(lines) else (_sentences(_clean(nxt_scene)) or [""])[0]
              pause = 0.0 if last else _pause_after(line, nxt, rng, scene_end=li + 1 == len(lines)) + (
                  0.3 if plan.get("pause") else 0.0)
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
    if delivery:
        story["voice_delivery"] = delivery  # the per-line tone plan, for review
        log("Delivery: " + " | ".join(f"{d['emotion']}{'*' + d['emphasis'] if d['emphasis'] else ''}"
                                       for d in delivery))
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


EMOTIONS = {  # pitch factor (tone), speed factor (pace), gain dB (volume). Owner 2026-11-30: never slower or lower
    "excited": (1.04, 1.04, 1.8),    # than the voice itself (stretching / lowering sounded like a tape slowing down)
    "curious": (1.025, 1.02, 0.8),
    "serious": (1.0, 0.99, 0.6),
    "warm": (1.0, 1.0, -0.3),
    "neutral": (1.0, 1.0, 0.0),
}
_SERIOUS = re.compile(r"\b(danger\w*|careful|never|emergency|wrong|crash\w*|stall\w*|fatal|scary|must|"
                      r"invisible|upside down|too (?:high|low|fast|slow)|go around)\b", re.IGNORECASE)
_EXCITED = re.compile(r"\b(finally|you're flying|amazing|first solo|hooked|cleared for|made it|congrat\w*)\b",
                      re.IGNORECASE)
_TAG = re.compile(r"\[(excited|curious|serious|warm|neutral)\]", re.IGNORECASE)


def _read_tags(line: str) -> tuple[str, dict]:
    """Optional script tags: [excited]/[curious]/[serious]/[warm]/[neutral] set the line's tone, *word* marks
    the word to stress, [pause] adds a beat. Tags are removed before the voice reads the line."""
    tags = {}
    m = _TAG.search(line)
    if m:
        tags["emotion"] = m.group(1).lower()
    e = re.search(r"\*([^*]+)\*", line)
    if e:
        tags["emphasis"] = e.group(1).strip()
    if re.search(r"\[(pause|beat)\]", line, re.IGNORECASE):
        tags["pause"] = True
    clean = re.sub(r"\[(?:excited|curious|serious|warm|neutral|pause|beat)\]", "", line, flags=re.IGNORECASE)
    clean = re.sub(r"\*([^*]+)\*", r"\1", clean)
    return re.sub(r"\s+", " ", clean).strip(), tags


_STOP = set("a an the and or but so to of in on at for with is are was were be it its this that you your i we "
            "they he she my our their what when where who how why there here then just".split())


def _emphasis_word(line: str) -> str | None:
    """The one word a speaker would lean on: a number, the named thing after 'called', a capitalized term, else
    the longest content word of a short punch line."""
    m = re.search(r"\bcalled (?:an? |the )?([\w'-]+)", line, re.IGNORECASE)
    if m:
        return m.group(1)
    m = re.search(r"\b(\d[\d,]*|one|two|three|four|five|six|seven|eight|nine|ten|hundred|thousand)\b", line,
                  re.IGNORECASE)
    if m:
        return m.group(1)
    caps = [w for w in re.findall(r"(?<!^)(?<![.!?] )\b[A-Z][\w'-]+", line) if w.lower() not in _STOP]
    if caps:
        return caps[0]
    words = [w for w in re.findall(r"[\w'-]+", line) if w.lower() not in _STOP]
    if len(line.split()) <= 7 and words:
        return max(words, key=len)
    return None


def _line_plan(line: str, k: int, rng, base: float, tags: dict | None = None, last: bool = False) -> dict:
    tags = tags or {}
    n = len(line.split())
    emotion = tags.get("emotion") or (
        "excited" if k == 0 or _EXCITED.search(line) else "curious" if line.endswith("?")
        else "warm" if last or re.search(r"\bfollow for\b", line, re.IGNORECASE)
        else "serious" if _SERIOUS.search(line) else "neutral")
    pitch, pace, gain = EMOTIONS[emotion]
    speed = base * pace * float(rng.uniform(0.99, 1.03))
    gain_db = gain + float(rng.uniform(-0.8, 0.5))
    if n <= 5 and k:  # short punch line: a little louder (no slow-down)
        gain_db += 0.8
    return {"speed": round(speed, 3), "pitch": 1.0,
            "gain_db": round(gain_db, 2), "question": line.endswith("?"), "words": n, "emotion": emotion,
            "emphasis": tags.get("emphasis") or _emphasis_word(line), "pause": bool(tags.get("pause"))}


def _tone(audio, words: list[dict], t0: float, pitch: float):
    """Raise/lower the line's pitch by resampling (the voice was asked for speed/pitch, so the pace stays as
    planned); word times scale with it."""
    if abs(pitch - 1.0) < 0.003 or len(audio) < 10:
        return audio, words
    n = max(1, int(round(len(audio) / pitch)))
    out = np.interp(np.linspace(0, len(audio) - 1, n), np.arange(len(audio)), audio).astype(np.float32)
    for w in words:
        w["start"] = t0 + (w["start"] - t0) / pitch
        w["end"] = t0 + (w["end"] - t0) / pitch
    return out, words


def _emphasize(audio, words: list[dict], t0: float, target: str | None):
    """Lean on one word: a 70 ms beat before it and +2.5 dB on it (smooth edges); later word times shift."""
    if not target:
        return audio, words
    key = re.sub(r"[^\w]", "", target.split()[0]).lower()
    hit = next((k for k, w in enumerate(words) if re.sub(r"[^\w]", "", w["word"]).lower() == key), None)
    if hit is None or hit == 0:
        return audio, words
    a, b = int((words[hit]["start"] - t0) * SR), int((words[hit]["end"] - t0) * SR)
    a, b = max(0, min(a, len(audio))), max(0, min(b, len(audio)))
    if b - a < 200:
        return audio, words
    gain = np.ones(b - a, dtype=np.float32)
    ramp = min(240, (b - a) // 4)
    boost = 10 ** (2.5 / 20)
    gain[:] = boost
    gain[:ramp] = np.linspace(1, boost, ramp)
    gain[-ramp:] = np.linspace(boost, 1, ramp)
    audio = audio.copy()
    audio[a:b] *= gain
    beat = 0.07
    audio = np.concatenate([audio[:a], np.zeros(int(beat * SR), np.float32), audio[a:]])
    for w in words[hit:]:
        w["start"] += beat
        w["end"] += beat
    return audio, words


def _shape(audio, plan: dict):
    """Volume per line. No fall at the end (owner 2026-11-30: it made the last sound drag); just a 30 ms fade-out
    so the trimmed tail never clicks."""
    g = 10 ** (plan.get("gain_db", 0.0) / 20)
    env = np.ones(len(audio), dtype=np.float32)
    k = min(len(audio), int(0.03 * SR))
    if k:
        env[-k:] = np.linspace(1.0, 0.0, k, dtype=np.float32)
    return (audio * env * g).astype(np.float32)


_TURN = re.compile(r"^(here's|here is|it's called|that's why|remember|the trick|wait|turns out)\b", re.IGNORECASE)
_JOIN = re.compile(r"^(but|so|then|and|now|because|until|before you know it|suddenly)\b", re.IGNORECASE)
_FACT = re.compile(r"\b(\d|one|two|three|four|five|six|seven|eight|nine|ten|hundred|thousand|feet|miles|knots|"
                   r"percent|called|means|rule|always|never|must)\b", re.IGNORECASE)


def _boundary(line: str, nxt: str) -> tuple[str, float]:
    """How a speaker moves from one sentence to the next (owner 2026-11-30: not a stop after every sentence).
    answer  - a question the next line answers: wait as if for the viewer's reply
    process - a fact, number, definition or punch line: let it land
    beat    - a turn ("But...", "Here's...", "It's called..."): a short breath of a pause
    flow    - the same thought continues: read straight on, no stop"""
    if not nxt:
        return "beat", 0.25
    end = line.rstrip("\"')]")[-1:]
    n_next = len(nxt.split())
    if end == "?" and not nxt.rstrip().endswith("?"):
        return ("answer", 0.62) if n_next <= 10 else ("beat", 0.3)
    if _JOIN.match(nxt) and not line.endswith("?"):  # "...say. But the moment..." runs straight on
        return "flow", 0.0
    if len(line.split()) <= 5:
        return "process", 0.36
    if _TURN.match(nxt):
        return "beat", 0.16
    if _FACT.search(line) and n_next >= 4:
        return "process", 0.34
    return "flow", 0.0


def _groups(sentences: list[str]) -> list[str]:
    """Sentences that flow into each other are voiced together, in one breath (the voice keeps its intonation
    across them); a new group starts only where a real pause belongs."""
    out: list[str] = []
    for s_ in sentences:
        if out and _boundary(_sentences(out[-1])[-1], s_)[0] == "flow":
            out[-1] = f"{out[-1]} {s_}"
        else:
            out.append(s_)
    return out


def _pause_after(line: str, nxt: str, rng, scene_end: bool = False) -> float:
    last = (_sentences(line) or [line])[-1]
    kind, sec = _boundary(last, (_sentences(nxt) or [""])[0])
    if kind == "flow":
        sec = 0.1 if scene_end else 0.04  # a scene cut still needs a breath
    return round(max(0.0, sec + float(rng.uniform(-0.04, 0.05))), 3)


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
