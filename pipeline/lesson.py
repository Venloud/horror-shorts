"""Pilot lesson videos (owner 2026-11-30, reference @pilotslifedaily): one accurate aviation lesson per video,
told to "you" (the student pilot), with a fixed cast (the student + the CFI instructor) and whiteboard lesson cards
drawn by code (cutout.draw_screen kind "whiteboard").

Topics: data/pilot_lessons.json (title, Wikipedia page, career level, optional key points). Each topic once.
Facts only from the Wikipedia source (+ research); story.fact_check corrects any number or name not in it.
"""
from __future__ import annotations

import json

from common import CONFIG, ROOT, log

LESSONS = ROOT / "data" / "pilot_lessons.json"

CAST = [  # word-for-word in every shot (cutout poses are drawn from these looks)
    {"name": "student", "look": "young adult student pilot, friendly round face, backwards beige baseball cap, "
                                "blue hoodie, dark jeans, aviation headset around the neck"},
    {"name": "instructor", "look": "adult flight instructor, navy blue baseball cap, dark sunglasses, white pilot "
                                   "shirt with gold stripes on the shoulders, black tie, dark trousers"},
]
LOCATIONS = [
    {"name": "cockpit", "look": "inside a small four-seat training airplane cockpit, round analog gauges, two yokes, "
                                "windshield view of a sunny airport runway with palm trees"},
    {"name": "classroom", "look": "bright flight-school classroom, big blank whiteboard, wooden desks, window "
                                  "with a view of a control tower and parked small airplanes"},
    {"name": "ramp", "look": "sunny airport ramp, small white training airplanes parked in a row, blue sky, "
                             "control tower and palm trees in the distance"},
]

PROMPT = """You write ONE short vertical video for "{channel}", an aviation channel that follows a student pilot
"from student pilot to airline pilot". Calm, friendly, confident male narrator over bright cartoon pictures of two
recurring characters: the student (the viewer, "you") and the instructor (a CFI).

TODAY: {title}   (career level: {level}, format: {format})
{key}
SOURCE. Your ONLY source of facts. Every number, name, rule and value must come from it:
\"\"\"
{facts}
\"\"\"

THE CHANNEL'S PATTERN (studied line by line from its 9 best reels; copy the pattern, never their sentences)
- Pace: 140-180 words per minute; short spoken lines of 4-12 words, often a phrase per line.
- FORMAT "lesson" (one skill or rule):
  1. Hook = a relatable question or comparison, max 14 words: "Ever wonder why pilots...?", "Ever been on final
     and realized you're too high?", "You know what's more intimidating than X? Y."
  2. Name it in one short line: "It's called a forward slip."
  3. "Here's how it works." / "Here's a trick that makes it easier." then the steps in order, plain words.
  4. ONE memory aid when the source supports it: a named rule, a mnemonic or a shape ("the five W's",
     "the 3-152 rule", "the triangle method"), then the items one by one.
  5. ONE concrete example: a real radio call, a real airplane type (Cessna 172, Piper Warrior) or a real number.
  6. ONE light, relatable joke line ("why is my airplane flying sideways?", "your bank account starts sweating").
  7. A safety or wisdom line ("If something doesn't feel right, go around.").
  8. Close: "Follow for more aviation tips." (long topics may end "We'll cover that in part two.")
- FORMAT "journey" (an episode of the student's path, second person, present tense):
  "You finally made it to flight school." -> the steps of that day in order, each with its feeling ("suddenly your
  mind goes completely blank") -> the honest struggle ("Sounds easy until you're the one controlling the
  airplane.") -> end on a forward line ("And the crazy part? This is only the beginning." / "one step closer to
  your first solo").
- Always "you" (the student pilot); the instructor is "your instructor".

DELIVERY TAGS (like ElevenLabs audio tags; the narrator performs them, viewers never see them). Use them SPARINGLY,
only where a real narrator would change delivery, at most 1 per scene:
  tone [excited] [curious] [serious] [warm] at the start of a line; pace [slow] [fast]; volume [louder] [softer];
  pauses [short pause] [pause] [long pause] (also mid-sentence, e.g. "And the crazy part? [pause] This is only the
  beginning."); sounds [sigh] [breath]; *word* = the one word to stress.
  Example: "[serious] Things can go wrong *really* fast."

STRUCTURE
- 6 to 9 scenes, {words} words of narration in total.
- Exactly ONE scene is the lesson card: its "board_title" (max 6 words) and "board_items" (2 to 5 items, max 4
  words each, the exact list the narration of THAT scene says in the same order) are drawn on a whiteboard (the
  memory aid in a lesson; the day's checklist in a journey). Every other scene: board_title "", board_items [].

RULES
- Accurate: if the source doesn't support a detail, leave it out. Never contradict FAA rules.
- "characters" = exactly these two, names and looks word for word: {cast}
- "locations" = exactly: {locations}; each scene's "location" is one of these names.
- IMAGE PROMPTS: two per scene ("image_prompt", "image_prompt_2"), different pictures. Name "the student" and/or
  "the instructor" in most shots; simple, eye-level, one clear action (pointing at a gauge, talking on the radio,
  walking around the plane). No readable text in pictures (the whiteboard is drawn by code). image_source "ai",
  image_query a 2-4 word search, image_location / image_location_2 = the shot's location name.
  Leave image_prompt_3 / image_prompt_4 empty and their locations "none".
- "sfx": "none" on almost every scene; at most 2 scenes may name ONE fitting sound from: {sfx_list}
- fact_ledger: one "label: value" line per number, name or rule you use, copied from the source.
- title: 3-7 words. hook_overlay: 2-5 words. twist_scene: the index of the lesson-card scene.
- caption: line 1 = what people search ("How do pilots talk to ATC?"), line 2 = a question for comments.
- hashtags: 5 without # (topic + aviation words), never fyp/viral.
- description: 3-4 sentences that explain the lesson in full for the video description.
- pinned_comment: a question about the lesson.
"""


def next_lesson(history: list[dict]) -> dict:
    used = {h.get("lesson") for h in history if h.get("lesson")}
    pool = [x for x in json.loads(LESSONS.read_text(encoding="utf-8")) if x["title"] not in used]
    if not pool:
        raise RuntimeError("All pilot lessons have been used. Add more to data/pilot_lessons.json.")
    return pool[0]  # in order: the list climbs from student to airline pilot


def lesson_story(history: list[dict], api_key: str, sfx_list: str) -> dict:
    import research
    import sources
    from story import _run_models, fact_check, mark_source
    item = next_lesson(history)
    facts = sources.wiki_text(item.get("wiki") or item["title"])
    holder: dict = {}
    try:
        facts = research.add_to(facts, holder, item["title"], "aviation lesson", item.get("key", ""))
    except Exception as e:  # noqa: BLE001  research is a bonus; the Wikipedia text is enough
        log(f"Lesson research skipped ({str(e)[:120]})")
    prompt = PROMPT.format(
        channel=CONFIG["channel_name"], title=item["title"], level=item.get("level", "student"),
        format=item.get("format", "lesson"),
        key=f"KEY POINTS TO COVER: {item['key']}" if item.get("key") else "", facts=mark_source(facts[:9000]),
        words="{} to {}".format(*CONFIG.get("story_words", [138, 152])),
        cast=json.dumps(CAST), locations=json.dumps(LOCATIONS), sfx_list=sfx_list)
    story = _run_models(prompt, api_key, temperature=0.5)
    story = fact_check(story, facts, api_key)
    finish(story, item, facts)
    story["sources"] = holder.get("sources", [])
    log(f"Lesson '{story['title']}' ({len(story['scenes'])} scenes) via {story.get('model')}")
    return story


def finish(story: dict, item: dict, facts: str = "") -> dict:
    """Fixed cast + places (whatever the model returned), the mode tags, and at most one valid lesson card."""
    story["characters"] = [dict(c) for c in CAST]
    import voice
    for sc in story.get("scenes") or []:  # the tagged line is for the voice; captions and checks get clean words
        raw = sc.get("narration", "")
        clean = voice.strip_tags(raw)
        if clean != raw:
            sc["voice_text"], sc["narration"] = raw, clean
    story["locations"] = [dict(l) for l in LOCATIONS]
    names = {l["name"] for l in LOCATIONS}
    story.update({"mode": "lesson", "lesson": item["title"], "subgenre": f"pilot lesson ({item.get('level', '')})",
                  "true_story": False, "case": item["title"]})
    if facts:
        story["_fact_source"] = facts[:20000]
    card = False
    for sc in story.get("scenes") or []:
        if sc.get("location") not in names:
            sc["location"] = "cockpit"
        items = [str(x).strip() for x in sc.get("board_items") or [] if str(x).strip()][:5]
        if card or not sc.get("board_title") or len(items) < 2:
            sc["board_title"], sc["board_items"] = "", []
            continue
        sc["board_title"], sc["board_items"], card = str(sc["board_title"]).strip()[:40], items, True
    return story
