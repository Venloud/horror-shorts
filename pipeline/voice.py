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
    target = CONFIG.get("voice_target_wpm")
    if CONFIG.get("voice_humanize") and CONFIG.get("voice_one_take", True):
        # one take: the speech keeps its natural speed (slowing Kokoro drags the words); the pace comes from the
        # pauses, scaled until the whole narration lands near the target words per minute
        # Kokoro's speed jumps in steps, so the bot tries a few (speed, pause) settings and keeps the take closest
        # to the target words per minute (owner 2026-11-30: 165)
        story["_pause_scale"] = float(CONFIG.get("voice_pause_scale", 1.15))
        forced = speed is not None
        narr = _narrate_once(story, outdir, speed)
        if target and not forced and narr["duration"] > 5:
            pace = lambda n: len(n["words"]) / n["duration"] * 60  # noqa: E731
            best = (abs(pace(narr) - float(target)), narr["speed"])
            for sp in CONFIG.get("voice_speed_steps", [0.84, 0.82, 0.8, 0.79]):
                if best[0] <= float(target) * 0.02:
                    break
                log(f"Pace {pace(narr):.0f} wpm vs target {target}: trying speed {sp}")
                narr = _narrate_once(story, outdir, sp)
                if abs(pace(narr) - float(target)) < best[0]:
                    best = (abs(pace(narr) - float(target)), sp)
            if narr["speed"] != best[1]:
                narr = _narrate_once(story, outdir, best[1])
            narr["wpm"] = round(pace(narr))
            log(f"Pace: {narr['wpm']} words per minute (speed {narr['speed']})")
        return narr
    narr = _narrate_once(story, outdir, speed)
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
    if CONFIG.get("voice_humanize") and CONFIG.get("voice_one_take", True):
        return _narrate_flow(story, outdir, speed)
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
        text = _clean(scene.get("voice_text") or scene["narration"]) if human else _clean(scene["narration"])
        scene_start = t
        nxt_scene = strip_tags(story["scenes"][i + 1]["narration"]) if i + 1 < len(story["scenes"]) else ""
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
          if human and tags.get("sound"):  # [sigh] / [breath] / [inhale] from the script
              snd = _breath(rng, sigh=tags["sound"] == "sigh")
              pieces.append(snd)
              t += len(snd) / SR
              since_breath = 0
          elif human and k_global and since_breath >= 3 and len(line.split()) >= 10:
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
                  plan.get("pause_s", 0.0))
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
    finish = CONFIG.get("voice_finish")
    if finish:  # owner 2026-11-30 "level 1": warmth + small room, never vibrato
        import subprocess
        tmp = path.with_name("narration_finish.wav")
        try:
            subprocess.run(["ffmpeg", "-v", "error", "-y", "-i", str(path), "-af", finish, "-ar", str(SR), "-ac", "1",
                            str(tmp)], check=True)
            tmp.replace(path)
        except Exception as e:  # noqa: BLE001  the plain voice is still fine
            log(f"Voice finish skipped ({str(e)[:120]})")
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
    text = _PAUSE_TAG.sub(lambda m: m.group(0) + "\n", text or "")  # a pause tag ends the piece there
    out = []
    for chunk in text.split("\n"):
        parts = re.findall(r"[^.!?…]+(?:[.!?…]+[\"')\]]*|$)", chunk)
        out += [p.strip() for p in parts if p.strip()]
    merged: list[str] = []
    for p_ in out:  # a lone tag (e.g. "[pause]" right after a full stop) belongs to the piece before it
        if merged and not strip_tags(p_):
            merged[-1] = f"{merged[-1]} {p_}"
        else:
            merged.append(p_)
    return merged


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
# ElevenLabs-style audio tags (owner 2026-11-30). Kokoro has no real acting, so each tag maps to what we can do:
#   tone      [excited] [curious] [serious] [warm] [neutral]
#   pace      [slow] [fast]                 volume  [louder] [softer]
#   pauses    [short pause] [pause] [beat] [long pause]  (mid-sentence too: the line is cut there)
#   sounds    [sigh] [breath] [inhale]      stress  *word*
PAUSES = {"short pause": 0.18, "pause": 0.35, "beat": 0.35, "long pause": 0.7}
_PAUSE_TAG = re.compile(r"\[(short pause|long pause|pause|beat)\]", re.IGNORECASE)
_ALL_TAGS = re.compile(r"\[(?:excited|curious|serious|warm|neutral|slow|fast|louder|softer|short pause|long pause|"
                       r"pause|beat|sigh|breath|inhale|laughs?|chuckles?|whispers?)\]", re.IGNORECASE)


def strip_tags(text: str) -> str:
    """The spoken words without any delivery tag or *stress* mark (captions, word counts, checks)."""
    text = _ALL_TAGS.sub("", text or "")
    text = re.sub(r"\*([^*]+)\*", r"\1", text)
    return re.sub(r"\s+", " ", text).strip()


def _read_tags(line: str) -> tuple[str, dict]:
    """Tags of one line -> (clean line, {emotion, emphasis, pause_s, speed, gain, sound})."""
    tags: dict = {}
    m = _TAG.search(line)
    if m:
        tags["emotion"] = m.group(1).lower()
    e = re.search(r"\*([^*]+)\*", line)
    if e:
        tags["emphasis"] = e.group(1).strip()
    pz = _PAUSE_TAG.findall(line)
    if pz:
        tags["pause_s"] = max(PAUSES[x.lower()] for x in pz)
    if re.search(r"\[slow\]", line, re.IGNORECASE):
        tags["speed"] = 0.9
    if re.search(r"\[fast\]", line, re.IGNORECASE):
        tags["speed"] = 1.08
    if re.search(r"\[louder\]", line, re.IGNORECASE):
        tags["gain"] = 2.0
    if re.search(r"\[softer\]", line, re.IGNORECASE):
        tags["gain"] = -2.5
    snd = re.search(r"\[(sigh|breath|inhale)\]", line, re.IGNORECASE)
    if snd:
        tags["sound"] = "sigh" if snd.group(1).lower() == "sigh" else "breath"
    return strip_tags(line), tags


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
    speed *= tags.get("speed", 1.0)
    gain_db += tags.get("gain", 0.0)
    return {"speed": round(speed, 3), "pitch": 1.0,
            "gain_db": round(gain_db, 2), "question": line.endswith("?"), "words": n, "emotion": emotion,
            "emphasis": tags.get("emphasis") or _emphasis_word(line), "pause_s": tags.get("pause_s", 0.0)}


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
        return ("answer", 0.48) if n_next <= 10 else ("beat", 0.24)  # measured gap ~0.8 s, like the reference
    if _JOIN.match(nxt) and not line.endswith("?"):  # "...say. But the moment..." runs straight on
        return "flow", 0.0
    if len(line.split()) <= 5:
        return "process", 0.3
    if _TURN.match(nxt):
        return "beat", 0.16
    if _FACT.search(line) and n_next >= 4:
        return "process", 0.28
    return "flow", 0.0


def _groups(sentences: list[str]) -> list[str]:
    """Sentences that flow into each other are voiced together, in one breath (the voice keeps its intonation
    across them); a new group starts only where a real pause belongs."""
    out: list[str] = []
    for s_ in sentences:
        if out and not _PAUSE_TAG.search(out[-1]) and not re.search(r"\[(sigh|breath|inhale)\]", s_, re.I) \
                and _boundary(strip_tags(_sentences(out[-1])[-1]), strip_tags(s_))[0] == "flow":
            out[-1] = f"{out[-1]} {s_}"
        else:
            out.append(s_)
    return out


def _pause_after(line: str, nxt: str, rng, scene_end: bool = False) -> float:
    last = strip_tags((_sentences(line) or [line])[-1])
    kind, sec = _boundary(last, strip_tags((_sentences(nxt) or [""])[0]))
    if kind == "flow":
        sec = 0.1 if scene_end else 0.04  # a scene cut still needs a breath
    return round(max(0.0, sec + float(rng.uniform(-0.04, 0.05))), 3)


def _breath(rng, sigh: bool = False):
    """A soft synthetic inhale (shaped band-limited noise, about -32 dB under the voice peak), 0.22-0.3 s;
    sigh=True: a longer, lower, slightly louder exhale (0.5-0.65 s)."""
    n = int(float(rng.uniform(0.5, 0.65) if sigh else rng.uniform(0.22, 0.30)) * SR)
    noise = rng.standard_normal(n).astype(np.float32)
    spec = np.fft.rfft(noise)
    f = np.fft.rfftfreq(n, 1 / SR)
    hi = 2200 if sigh else 3500
    spec *= ((f > 250) & (f < hi)) * (1 / np.sqrt(np.maximum(f, 1) / 300))
    x = np.fft.irfft(spec, n).astype(np.float32)
    x /= (np.max(np.abs(x)) or 1.0)
    env = np.sin(np.linspace(0, np.pi, n)) ** (1.2 if sigh else 1.5)
    if sigh:  # an exhale fades out slowly
        env *= np.linspace(1.0, 0.35, n)
    return (x * env * (0.045 if sigh else 0.03)).astype(np.float32)


# ---------------------------------------------------------------- one-take narration (owner 2026-11-30)
# "I feel like each sentence gets generated separately": the whole script is now voiced in ONE pass, so the
# intonation runs on like one person talking. The designed delivery is then cut into that single take using the
# word timings: each gap between two sentences is stretched (let it land / wait for the answer) or tightened (the
# thought flows on), a sigh/breath goes into a gap, and volume/stress are shaped per sentence with soft ramps.

def _voice_for(story: dict) -> str:
    if not story.get("narrator_voice"):
        candidates = list(dict.fromkeys(CONFIG.get("voice_test_pool") or ["am_adam", "am_michael"]))
        previous = (story.get("_previous_narrator_voice") or CONFIG.get("voice_previous") or "").strip()
        choices = [v for v in candidates if v != previous] or candidates
        story["narrator_voice"] = secrets.choice(choices)
    return story["narrator_voice"]


def _letters(text: str) -> str:
    return re.sub(r"[^a-z0-9]", "", (text or "").lower())


def _ramp_gain(audio, a: int, b: int, gain: float, ramp: int = 240):
    """Multiply audio[a:b] by gain with short linear ramps at both ends (no clicks between sentences)."""
    if b - a <= 2 or abs(gain - 1.0) < 1e-3:
        return
    g = np.full(b - a, gain, dtype=np.float32)
    r = min(ramp, (b - a) // 2)
    if r:
        g[:r] = np.linspace(1.0, gain, r)
        g[-r:] = np.linspace(gain, 1.0, r)
    audio[a:b] *= g


def _narrate_flow(story: dict, outdir: Path, speed: float | None = None) -> dict:
    from kokoro import KPipeline
    if "pipe" not in _PIPE:
        _PIPE["pipe"] = KPipeline(lang_code=CONFIG.get("voice_lang", "a"))
    pipe = _PIPE["pipe"]
    voice = _voice_for(story)
    log(f"Narrator voice: {voice} (one take)")
    speed = float(speed or CONFIG.get("voice_speed", 1.0))
    rng = np.random.default_rng(int.from_bytes((story.get("title") or "x").encode()[:8].ljust(8, b"_"), "big"))

    # 1) the sentences (pieces) with their tags, in order
    pieces = []
    n_scenes = len(story["scenes"])
    for i, scene in enumerate(story["scenes"]):
        for raw in _sentences(_clean(scene.get("voice_text") or scene["narration"])):
            line, tags = _read_tags(raw)
            if line:
                pieces.append({"scene": i, "line": line, "tags": tags})
    for k, pc in enumerate(pieces):
        pc["plan"] = _line_plan(pc["line"], k, rng, speed, pc["tags"], last=pc["scene"] == n_scenes - 1)

    # 2) ONE take of the whole script
    full = " ".join(pc["line"] for pc in pieces)
    chunks, words, t = [], [], 0.0
    for result in pipe(full, voice=voice, speed=speed, split_pattern=None):
        if result.audio is None:
            continue
        a = result.audio.detach().cpu().numpy() if hasattr(result.audio, "detach") else np.asarray(result.audio)
        a = a.astype(np.float32).flatten()
        ws = _tokens_to_words(getattr(result, "tokens", None), t) or \
            _proportional_words(getattr(result, "graphemes", "") or "", t, len(a) / SR)
        words += ws
        chunks.append(a)
        t += len(a) / SR
    audio = np.concatenate(chunks) if chunks else np.zeros(1, np.float32)
    if not words:
        raise RuntimeError("one-take narration produced no word timings")

    # 3) which words belong to which piece (by letters, robust to how the voice splits "what's")
    ends, acc = [], 0
    for pc in pieces:
        acc += len(_letters(pc["line"]))
        ends.append(acc)
    owner, acc, k = [], 0, 0
    for w in words:
        acc += len(_letters(w["word"]))
        while k < len(ends) - 1 and acc > ends[k] + 1:
            k += 1
        owner.append(k)
    first = {}
    for wi, k in enumerate(owner):
        first.setdefault(k, wi)
    last = {k: wi for wi, k in enumerate(owner)}

    # 4) cut points in the natural gaps; rebuild with the designed pauses
    out, new_words, scene_start, cursor_t = [], [], {}, 0.0
    lead = max(0, int((words[0]["start"] - 0.02) * SR))
    prev_cut = lead
    for k, pc in enumerate(pieces):
        if k not in first:
            continue
        nxt = next((j for j in range(k + 1, len(pieces)) if j in first), None)
        end_w = words[last[k]]
        if nxt is not None:
            gap_a, gap_b = end_w["end"], words[first[nxt]]["start"]
            cut = int(((gap_a + gap_b) / 2) * SR)
        else:
            gap_a = gap_b = end_w["end"]
            cut = min(len(audio), int((end_w["end"] + 0.12) * SR))
        seg = audio[prev_cut:cut].copy()
        seg_t0 = prev_cut / SR
        plan = pc["plan"]
        if pc["tags"].get("sound"):  # [sigh] / [breath] before this sentence
            snd = _breath(rng, sigh=pc["tags"]["sound"] == "sigh")
            out.append(snd)
            cursor_t += len(snd) / SR
        _ramp_gain(seg, 0, len(seg), 10 ** (plan.get("gain_db", 0.0) / 20))
        my_words = [dict(w) for w in words[first[k]:last[k] + 1]]
        # owner 2026-11-30 (waveform vs the reference): a person's loudness rises and falls word by word - a softer
        # start, a lift through the middle, a lighter end, and every word a little different
        nw = len(my_words)
        for j, w in enumerate(my_words):
            x = j / max(1, nw - 1)
            arc = -2.5 * (1 - x) ** 3 + 1.0 * np.sin(np.pi * x) - 4.0 * x ** 3  # dB: soft in, lift, tapering out (like the reference)
            g_db = arc + float(rng.normal(0, 1.3))
            a = int((w["start"] - seg_t0) * SR)
            b = int((w["end"] - seg_t0) * SR)
            if 0 <= a < b <= len(seg):
                _ramp_gain(seg, a, b, 10 ** (g_db / 20), ramp=360)
        # stress one word: +2.5 dB on it and a 60 ms beat before it
        target = plan.get("emphasis")
        if target:
            key = _letters(target.split()[0])
            hit = next((j for j, w in enumerate(my_words) if _letters(w["word"]) == key), None)
            if hit:
                a = int((my_words[hit]["start"] - seg_t0) * SR)
                b = int((my_words[hit]["end"] - seg_t0) * SR)
                if 0 < a < b <= len(seg):
                    _ramp_gain(seg, a, b, 10 ** (2.5 / 20))
                    seg = np.concatenate([seg[:a], np.zeros(int(0.06 * SR), np.float32), seg[a:]])
                    for w in my_words[hit:]:
                        w["start"] += 0.06
                        w["end"] += 0.06
        # the gap after this sentence: stretch or tighten to the designed pause
        if nxt is not None:
            natural = max(0.0, gap_b - gap_a)
            kind, want = _boundary(pc["line"], pieces[nxt]["line"])
            if kind == "flow":
                want = 0.14 if pieces[nxt]["scene"] != pc["scene"] else max(0.08, min(natural, 0.12))
            scale = float(story.get("_pause_scale", 1.0))
            want = max(0.03, (want + float(rng.uniform(-0.03, 0.04))) * (scale if kind != "flow" else 1.0),
                       plan.get("pause_s", 0.0))  # a tagged pause sets the length, it never stacks on top
            half = natural / 2  # the cut sits mid-gap: this segment ends with half the natural gap
            tail_keep = int(min(half, want / 2) * SR)
            speech_end = int((gap_a - seg_t0) * SR) + (int(0.06 * SR) if target else 0)
            seg = seg[:max(speech_end + tail_keep, 1)]
            pad = want - (tail_keep / SR) - min(half, want / 2)
            if pad > 0:
                seg = np.concatenate([seg, np.zeros(int(pad * SR), np.float32)])
            next_head_cut = int(max(0.0, half - min(half, want / 2)) * SR)  # trim the next segment's leading gap
        else:
            next_head_cut = 0
        fade = min(len(seg), int(0.015 * SR))
        if fade:
            seg[-fade:] *= np.linspace(1.0, 0.0, fade, dtype=np.float32)
        shift = cursor_t - seg_t0
        for w in my_words:
            w["start"], w["end"], w["scene"] = w["start"] + shift, w["end"] + shift, pc["scene"]
        scene_start.setdefault(pc["scene"], cursor_t)
        new_words += my_words
        out.append(seg)
        cursor_t += len(seg) / SR
        prev_cut = cut + next_head_cut

    wav = np.concatenate(out)
    peak = float(np.max(np.abs(wav))) or 1.0
    wav = wav / peak * 0.95
    total = len(wav) / SR
    starts = [scene_start.get(i) for i in range(n_scenes)]
    for i in range(n_scenes):  # a scene with no words keeps the previous scene's end
        if starts[i] is None:
            starts[i] = starts[i - 1] if i else 0.0
    scene_times = [(starts[i], starts[i + 1] if i + 1 < n_scenes else total) for i in range(n_scenes)]
    story["voice_delivery"] = [{"line": pc["line"], "emotion": pc["plan"]["emotion"], "gain_db": pc["plan"]["gain_db"],
                                "emphasis": pc["plan"].get("emphasis")} for pc in pieces]
    path = outdir / "narration.wav"
    sf.write(path, wav, SR)
    _finish(path)
    log(f"Narration (one take): {total:.1f}s at speed {speed:.2f}, {len(new_words)} words timed")
    return {"path": path, "duration": total, "words": new_words, "scene_times": scene_times, "speed": speed,
            "voice": voice}


def _finish(path: Path) -> None:
    finish = CONFIG.get("voice_finish")
    if not finish:
        return
    import subprocess
    tmp = path.with_name("narration_finish.wav")
    try:
        subprocess.run(["ffmpeg", "-v", "error", "-y", "-i", str(path), "-af", finish, "-ar", str(SR), "-ac", "1",
                        str(tmp)], check=True)
        tmp.replace(path)
    except Exception as e:  # noqa: BLE001  the plain voice is still fine
        log(f"Voice finish skipped ({str(e)[:120]})")
