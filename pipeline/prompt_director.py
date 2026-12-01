"""Art-director pass for picture prompts (owner, 2026-11-30: "better picture description prompts for best generation").

One LLM call per story, before shot_angles adds the camera angle. Every shot prompt is rewritten into one fixed recipe
that image models follow well:
  1. the subject and the visible action (who, by their exact character name, doing what), in the first 12 words;
  2. the ONE key object or clue of that moment;
  3. 3-5 concrete setting details (era, materials, weather);
  4. the light: its source, direction and colour (lantern from the left, cold moonlight from above...);
  5. depth: something dark in the foreground, the subject in the middle, a detail in the background;
  6. one mood word.
Guards (any failure keeps that shot's original prompt): 25-70 words, every character name the original used is still
there, no new character names, no readable-text requests, no angle words (shot_angles adds the angle afterwards).
Never raises; a story that was already directed (resume) is left alone.
"""
from __future__ import annotations

import re

from common import CONFIG, log

KEYS = ("image_prompt", "image_prompt_2", "image_prompt_3", "image_prompt_4")
TEXTY = re.compile(r"\b(text|words?|lettering|letters|written|writing|caption|title|headline|sign reading|"
                   r"that says|labeled|labelled)\b", re.IGNORECASE)
ANGLE = re.compile(r"\b(close-up|close up|medium shot|wide shot|establishing shot|long shot|over-the-shoulder|"
                   r"low[- ]angle|high[- ]angle|eye[- ]level|bird's-eye|top-down|dutch angle|point-of-view|pov)\b",
                   re.IGNORECASE)

PROMPT = """You are the art director of a horror / true-mystery Shorts channel. Rewrite each picture description so an
image AI draws exactly the moment the narration describes, as one strong, readable frame.

Write every prompt in this order, as plain comma-separated description (no labels, no full sentences needed):
1. the subject and the visible action first (people by their EXACT character name from the list), within the first
   12 words; one clear subject;
2. the ONE key object or clue of this moment;
3. 3-5 concrete setting details (era, materials, weather, time of night);
4. the light: its source, direction and colour (e.g. "warm lantern light from the left, cold blue moonlight behind");
5. depth: a dark shape in the foreground, the subject in the middle, one detail in the background;
6. one mood word.
Rules: 30-60 words each. Keep the facts and the people of the original; never add a person who is not in it; never use
a character name that is not in the list. Do NOT write any camera angle or shot size (added later). Never ask for text,
words, letters or signs with writing; screens, papers and signs stay blank. No gore, no bodies of real victims, no
nudity: everyone fully clothed. Faces expressive, adult proportions.

CHARACTERS: {characters}

SHOTS (id | narration of its scene | current description):
{shots}

Return JSON: {{"shots": [{{"id": "<id>", "prompt": "<new description>"}}, ...]}} with every id once."""


def _names(story: dict) -> list[str]:
    return [str(c.get("name", "")).strip() for c in story.get("characters") or [] if str(c.get("name", "")).strip()]


def _problem(old: str, new: str, names: list[str]) -> str | None:
    n = len(new.split())
    if not 25 <= n <= 70:
        return f"{n} words"
    low_old, low_new = old.lower(), new.lower()
    lost = [x for x in names if x.lower() in low_old and x.lower() not in low_new]
    if lost:
        return f"dropped {lost}"
    added = [x for x in names if x.lower() in low_new and x.lower() not in low_old]
    if added:
        return f"added {added}"
    if TEXTY.search(new) and not TEXTY.search(old):
        return "asks for text"
    return None


def direct(story: dict) -> int:
    """Rewrite the story's shot prompts in place; returns how many shots changed."""
    if not CONFIG.get("prompt_director", True) or story.get("prompt_directed"):
        return 0
    names = _names(story)
    shots, index = [], {}
    for i, sc in enumerate(story.get("scenes") or []):
        for key in KEYS:
            text = (sc.get(key) or "").strip()
            if text and (sc.get(key.replace("image_prompt", "image_source")) or "ai") == "ai":
                sid = f"{i}.{key[-1] if key[-1].isdigit() else '1'}"
                index[sid] = (sc, key)
                shots.append(f"{sid} | {sc.get('narration', '')[:220]} | {text}")
    if not shots:
        return 0
    chars = "; ".join(f"{c.get('name')}: {c.get('look', '')}" for c in story.get("characters") or []) or "none"
    try:
        from common import env
        from story import _json_call
        out = _json_call(PROMPT.format(characters=chars, shots="\n".join(shots)),
                         env("GEMINI_API_KEY", required=False) or "", temperature=0.4, light=False)
    except Exception as e:  # noqa: BLE001
        log(f"Prompt director: skipped ({type(e).__name__}: {str(e)[:150]})")
        return 0
    changed, kept = 0, []
    for item in out.get("shots") or []:
        sid = str(item.get("id", "")).strip()
        new = re.sub(r"\s+", " ", str(item.get("prompt") or "")).strip().strip('"')
        if sid not in index or not new:
            continue
        sc, key = index[sid]
        new = ANGLE.sub("", new).strip(" ,")
        why = _problem(sc[key], new, names)
        if why:
            kept.append(f"{sid} ({why})")
            continue
        sc.setdefault("prompts_before_director", {})[key] = sc[key]
        sc[key] = new
        changed += 1
    story["prompt_directed"] = True
    log(f"Prompt director: {changed}/{len(shots)} shot prompts rewritten"
        + (f"; kept originals: {', '.join(kept)}" if kept else ""))
    return changed
