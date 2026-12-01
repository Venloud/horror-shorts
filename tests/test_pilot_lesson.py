"""Pilot channel (owner 2026-11-30): lesson mode, fixed cast, one whiteboard card, aviation packaging."""
import json
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "pipeline"))

import cutout  # noqa: E402
import lesson  # noqa: E402
import yt_packaging  # noqa: E402


def story():
    return {"title": "Talking to ATC", "scenes": [
        {"narration": "You key the mic for the first time.", "location": "tower", "board_title": "",
         "board_items": []},
        {"narration": "Who, who, where, what, with what.", "location": "classroom",
         "board_title": "The 5 W's", "board_items": ["Who", "Who you are", "Where", "What", "With what"]},
        {"narration": "Again.", "location": "cockpit", "board_title": "Extra", "board_items": ["a", "b"]}],
        "characters": [{"name": "someone else", "look": "x"}]}


class PilotLesson(unittest.TestCase):
    def test_lessons_list(self):
        items = json.loads((ROOT / "data" / "pilot_lessons.json").read_text(encoding="utf-8"))
        self.assertGreaterEqual(len(items), 90)
        self.assertEqual(len({i["title"] for i in items}), len(items))
        self.assertEqual(lesson.next_lesson([{"lesson": items[0]["title"]}])["title"], items[1]["title"])

    def test_finish_fixes_cast_and_one_card(self):
        s = lesson.finish(story(), {"title": "ATC", "level": "student"})
        self.assertEqual([c["name"] for c in s["characters"]], ["student", "instructor"])
        self.assertEqual(s["scenes"][0]["location"], "cockpit")  # unknown place -> cockpit
        self.assertEqual([bool(sc["board_items"]) for sc in s["scenes"]], [False, True, False])
        self.assertEqual(s["mode"], "lesson")
        self.assertFalse(s["true_story"])

    def test_whiteboard_drawn(self):
        with tempfile.TemporaryDirectory() as t:
            out = cutout.draw_screen({"kind": "whiteboard", "title": "The 5 W's of ATC",
                                      "items": ["Who", "Who you are", "Where", "What", "With what"]},
                                     Path(t) / "board.png")
            from PIL import Image
            with Image.open(out) as im:
                self.assertEqual(im.size, (cutout.W, cutout.H))

    def test_packaging_kind(self):
        s = lesson.finish(story(), {"title": "ATC"})
        self.assertEqual(yt_packaging._kind(s), "lesson")
        self.assertEqual(yt_packaging._label(s), "")  # never "Fictional story."


if __name__ == "__main__":
    unittest.main()
