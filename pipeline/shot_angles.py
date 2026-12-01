"""Shot angles for still pictures (owner, 2026-11-28): Night Files uses still images, so "camera direction" means
each picture is DRAWN from a different, motivated angle, like a directed film's coverage, not the same eye-level
view again and again. Runs once over the story before images are made: every shot prompt gets one angle phrase
chosen from what its narration and prompt describe, the opening shot establishes the place, and the same angle
never appears twice in a row. Any angle words the writer already put in the prompt are replaced."""
import re

ANGLES = {
    "establishing": "wide establishing shot from a distance, the whole place visible, figures small in the frame",
    "low": "low angle shot looking up, looming over the viewer",
    "high": "high angle shot looking down, the figure small and vulnerable",
    "closeup": "extreme close-up, filling the frame",
    "ots": "shot past a dark foreground silhouette at the frame edge, looking toward what they see",
    "pov": "point-of-view shot through the character's eyes",
    "medium": "medium shot at eye level",
    "wide": "wide shot, figure in the middle distance",
    "dutch": "tilted dutch angle shot, unsettling",
    "profile": "side profile shot, silhouette against the light",
}

_CUES = [  # (angle, cue) in priority order
    ("closeup", r"\b(close-up|footprint\w*|tracks?|hand\w*|eyes?|face|letter|note|photo\w*|key|blood|mark\w*|"
                r"wound\w*|bite|claw\w*|lantern|candle|knife|ring|feet|foot)\b"),
    ("low", r"\b(creature|monster|beast|spirit|demon|tower\w*|loom\w*|giant|tall|above|hover\w*|wings?|"
            r"rose up|stood over)\b"),
    ("pov", r"\b(saw|spotted|noticed|peer\w*|look(?:ed)? (?:in|through|out)|window|doorway|keyhole|"
            r"in the distance|ahead)\b"),
    ("ots", r"\b(watch\w*|stared|followed|behind (?:him|her|them)|hunter|villagers?)\b"),
    ("high", r"\b(alone|trapped|cornered|lying|fell|fallen|body|victim|child|small|lost|helpless)\b"),
    ("dutch", r"\b(scream\w*|panic\w*|ran|fled|chase\w*|attack\w*|struck|vanish\w*)\b"),
    ("wide", r"\b(village|town|forest|woods|field|road|river|mountain\w*|house|farm|clearing|valley|shore)\b"),
]
_RX = [(a, re.compile(c, re.IGNORECASE)) for a, c in _CUES]
MAX_EACH = 3  # no angle dominates a video (a 16-shot story had 5 close-ups before this cap)
ROTATION = ["medium", "low", "high", "ots", "wide", "profile", "closeup", "pov"]
_OLD = re.compile(r"\b(extreme close-up|medium close-up|close-up|close up|medium shot|wide establishing shot|"
                  r"establishing shot|wide shot|long shot|full shot|over-the-shoulder(?: shot)?|low[- ]angle(?: shot)?|"
                  r"high[- ]angle(?: shot)?|eye[- ]level(?: shot)?|bird's-eye view|top-down(?: view)?|profile shot|"
                  r"two-shot|point-of-view(?: shot)?|pov(?: shot)?|dutch angle|tilted angle)\b,?\s*", re.IGNORECASE)


def choose(text: str, last: str, used: dict) -> str:
    for angle, rx in _RX:
        if rx.search(text) and angle != last and used.get(angle, 0) < MAX_EACH:
            return angle
    return min((a for a in ROTATION if a != last), key=lambda a: (used.get(a, 0), ROTATION.index(a)))


def plan(story: dict, keys=("image_prompt", "image_prompt_2", "image_prompt_3", "image_prompt_4")) -> list[str]:
    """Rewrites each shot prompt to start with its angle; returns the angle names in shot order."""
    last, used, out, first = "", {}, [], True
    for scene in story.get("scenes") or []:
        scene.pop("camera", None)  # the per-shot angle replaces one camera for the whole scene
        for key in keys:
            shot = (scene.get(key) or "").strip()
            if not shot:
                continue
            done = (scene.get("shot_angles") or {}).get(key)
            if done:  # resumed story: already planned, keep it
                last, first = done, False
                out.append(done)
                continue
            body = _OLD.sub("", shot).strip(" ,")
            angle = "establishing" if first else choose(f"{scene.get('narration', '')} {body}", last, used)
            first = False
            scene[key] = f"{ANGLES[angle]}, {body}"
            scene.setdefault("shot_angles", {})[key] = angle
            used[angle] = used.get(angle, 0) + 1
            out.append(angle)
            last = angle
    return out
