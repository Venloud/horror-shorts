"""Write-ahead story bank (owner-approved 2026-11-24).

Stories used to be written only at render time (two daily runs). When Gemini was overloaded at that moment, the lite
model wrote the story: 50 of the last 60 videos (Nov 2026). story_bank.yml now calls fill() every few hours with
NF_STRONG_WRITERS_ONLY=1, so only the strong writers (strong Gemini, NVIDIA, OpenRouter, ModelScope, Groq) can bank
a story, and the daily run takes the best banked story before writing one on the spot.

data/story_bank/<story_id>.json is written ONLY by story_bank.yml. main.py only reads it; a story it took is
recognised later by its story id (history, parked in data/failed_stories, buffered) and pruned by the next fill().
"""
from __future__ import annotations

import copy
import json
import os
from datetime import datetime, timedelta, timezone

from common import CONFIG, ROOT, log

BANK = ROOT / "data" / "story_bank"


def settings() -> dict:
    return {"enabled": True, "target": 3, "max_age_days": 21, **(CONFIG.get("story_bank") or {})}


def _now() -> datetime:
    return datetime.now(timezone.utc)


def _load_all() -> list[tuple]:
    out = []
    for f in sorted(BANK.glob("*.json")) if BANK.exists() else []:
        try:
            out.append((f, json.loads(f.read_text(encoding="utf-8"))))
        except (OSError, ValueError):
            log(f"Story bank: {f.name} is unreadable, ignored")
    return out


def _lite(story: dict) -> bool:
    return "lite" in str(story.get("model") or story.get("writer") or "")


def _why_unusable(story: dict, history: list[dict], buffered: set | None = None) -> str | None:
    """Why a banked story can't be made (already used, parked, too old, lite-written), or None."""
    from native_release import reserved
    if reserved(story):
        return "native-only release"
    import checkpoint
    sid = story.get("story_id") or checkpoint.story_id(story)
    used = {h.get("story_id") for h in history} | {(h.get("title"), h.get("mode")) for h in history}
    if sid in used or (story.get("title"), story.get("mode")) in used:
        return "already made"
    if story.get("mode") == "inbox-script" and story.get("source") in {h.get("source") for h in history}:
        return "already made"
    if sid in (buffered or set()):
        return "already buffered"
    # status "requeued" = put back by hand after a bot bug; a new park() sets it to "parked" again
    if (checkpoint.FAILED / sid).exists() and checkpoint._status(sid) != "requeued":
        return "parked in data/failed_stories"
    if _lite(story):
        return "written by a lite model"
    try:
        age = _now() - datetime.fromisoformat(story.get("banked_at"))
        if age > timedelta(days=float(settings()["max_age_days"])):
            return f"older than {settings()['max_age_days']} days"
    except (TypeError, ValueError):
        pass
    return None


def _rank(item: tuple) -> tuple:
    story = item[1]
    score = story.get("critic_score") or story.get("score") or 0
    try:
        score = float(score)
    except (TypeError, ValueError):
        score = 0.0
    return (-score, story.get("banked_at") or "")  # best critic score first, then the oldest


def _parked_sources() -> list[dict]:
    """Sources of stories parked after 3 failed runs, as history-like entries: the inbox must not hand them out again."""
    import checkpoint
    out = []
    for f in checkpoint.FAILED.glob("*/story.json") if checkpoint.FAILED.exists() else []:
        try:
            src = json.loads(f.read_text(encoding="utf-8")).get("source")
        except (OSError, ValueError):
            continue
        if src and checkpoint._status(f.parent.name) == "parked":
            out.append({"source": src})
    return out


def inbox_script(history: list[dict], buffered: set | None = None) -> dict | None:
    """The owner's finished inbox script (SCRIPT files), made before any banked story (owner 2026-12-24), or None.
    Any problem returns None, so the daily run still gets a banked story."""
    import sources
    from story import _final_problem, write_story
    try:
        used = history + _parked_sources()
        item = sources.next_inbox(used)
        if not item or item.get("kind") != "script":
            return None
        for _, banked in _load_all():  # fill() may have planned this script already: use that copy, never make both
            if banked.get("source") == item["key"] and not (_why_unusable(banked, history, buffered)
                                                              or _final_problem(banked, history)):
                return {**copy.deepcopy(banked), "from_story_bank": True}
        story = write_story(used)
    except Exception as e:  # noqa: BLE001
        log(f"Inbox script not made this time ({type(e).__name__}: {str(e)[:200]}): trying the story bank")
        return None
    if story.get("source") != item["key"]:  # planning failed and another story was written: the bank's are better
        log(f"Inbox script {item['key']} not made this time: trying the story bank")
        return None
    log(f"Inbox script {item['key']} goes before the story bank")
    return story


def take(history: list[dict], buffered: set | None = None) -> dict | None:
    """The best usable banked story (a copy; the file stays until fill() prunes it), or None."""
    if not settings()["enabled"]:
        return None
    from story import _final_problem
    import owner_images  # a banked story with uploaded pictures goes first
    no_pictures = lambda item: not owner_images.find(item[1].get("story_id"))
    for f, story in sorted(_load_all(), key=lambda item: (no_pictures(item), _rank(item))):
        why = _why_unusable(story, history, buffered) or _final_problem(story, history)
        if why:
            log(f"Story bank: skipping '{story.get('title')}' ({why})")
            continue
        log(f"Story bank: using '{story.get('title')}' ({story.get('story_id')}, written by "
            f"{story.get('writer') or story.get('model')} at {story.get('banked_at')})")
        story = copy.deepcopy(story)
        story["from_story_bank"] = True
        return story
    return None


def prune(history: list[dict]) -> int:
    removed = 0
    for f, story in _load_all():
        why = _why_unusable(story, history)
        if why == "native-only release":
            continue  # preserve the reviewed script without consuming it
        if why:
            log(f"Story bank: removing '{story.get('title')}' ({why})")
            f.unlink()
            removed += 1
    return removed


def fill() -> int:
    """Prune used stories, then write ONE story with strong writers only if the bank is below target.
    Returns 0 always (a writer outage just means nothing is banked this time)."""
    os.environ["NF_STRONG_WRITERS_ONLY"] = "1"
    from common import apply_length, load_history
    import checkpoint
    s = settings()
    history = load_history()
    prune(history)
    stock = [story for _, story in _load_all()]
    if not s["enabled"]:
        log("Story bank: disabled in config (story_bank.enabled)")
        return 0
    if len(stock) >= int(s["target"]):
        log(f"Story bank: {len(stock)} stories in stock (target {s['target']}): nothing to write")
        return 0
    from story import write_story
    try:
        story = write_story(history + stock)  # banked stories count as used topics: no two of the same
    except Exception as e:  # noqa: BLE001
        log(f"Story bank: nothing banked this time ({type(e).__name__}: {str(e)[:300]})")
        return 0
    from native_release import reserved
    if reserved(story):
        return 0
    if _lite(story):
        log(f"Story bank: '{story.get('title')}' came from {story.get('model')}: not banked")
        return 0
    length = apply_length(story)
    lo, hi = CONFIG.get("story_words", [80, 92])
    words = sum(len(sc.get("narration", "").split()) for sc in story.get("scenes", []))
    if story.get("mode") != "inbox-script" and not lo * 0.9 <= words <= hi * 1.1:
        # Fit the script to the video length now, while a strong writer answers (the render-time resize is what
        # failed on Nov 24). A failed resize keeps the story: the daily run's fit_duration still tries.
        from common import env
        from story import resize_story
        try:
            story = resize_story(story, env("GEMINI_API_KEY", required=False) or "", round((lo + hi) / 2))
            log(f"Story bank: resized {words} -> "
                f"{sum(len(sc.get('narration', '').split()) for sc in story.get('scenes', []))} words ({length})")
        except Exception as e:  # noqa: BLE001
            log(f"Story bank: resize failed ({type(e).__name__}: {str(e)[:150]}); the daily run will fit it")
    import explainer
    if explainer.style_for(story) == "explainer" and not story.get("explainer_adapted"):
        story = explainer.adapt(story)  # the second LLM pass also happens now, while a strong writer answers
    story["story_id"] = story.get("story_id") or checkpoint.story_id(story)
    if reserved(story):
        return 0
    story["banked_at"] = _now().isoformat(timespec="seconds")
    story["banked_length"] = length
    BANK.mkdir(parents=True, exist_ok=True)
    (BANK / f"{story['story_id']}.json").write_text(json.dumps(story, indent=2, ensure_ascii=False), encoding="utf-8")
    log(f"Story bank: banked '{story.get('title')}' ({story['story_id']}, {story.get('mode')}, written by "
        f"{story.get('writer') or story.get('model')}); {len(stock) + 1} in stock")
    return 0


if __name__ == "__main__":
    raise SystemExit(fill())
