"""Owner 2026-11-30: one art-director recipe for every picture prompt, with guards that keep the original."""
import sys
import unittest
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "pipeline"))
import prompt_director  # noqa: E402

GOOD = ("the relief keeper stepping into the silent lighthouse kitchen, a table set for three with untouched plates, "
        "stone walls, oil lamp, December 1900 storm outside, warm lamp light from the left, cold grey window light "
        "behind, dark doorframe in the foreground, empty chairs in the background, dread")


def story():
    return {"characters": [{"name": "the relief keeper", "look": "bearded man"}], "scenes": [
        {"narration": "He found the table set.", "image_prompt": "the relief keeper finding a table set"},
        {"narration": "A coat hung on a hook.", "image_prompt": "an oilskin coat on a hook", "image_source": "stock_video"}]}


class Director(unittest.TestCase):
    def test_rewrites_and_strips_angle(self):
        s = story()
        with patch("story._json_call", return_value={"shots": [{"id": "0.1", "prompt": "close-up, " + GOOD}]}):
            self.assertEqual(prompt_director.direct(s), 1)
        self.assertTrue(s["scenes"][0]["image_prompt"].startswith("the relief keeper"))
        self.assertEqual(s["scenes"][1]["image_prompt"], "an oilskin coat on a hook")  # stock shot untouched
        self.assertEqual(prompt_director.direct(s), 0)  # resume: not directed twice

    def test_guards_keep_original(self):
        for bad in ("a table, dread", GOOD.replace("the relief keeper", "a man"),
                    GOOD + ", a sign with the words KEEP OUT"):
            s = story()
            with patch("story._json_call", return_value={"shots": [{"id": "0.1", "prompt": bad}]}):
                prompt_director.direct(s)
            self.assertEqual(s["scenes"][0]["image_prompt"], "the relief keeper finding a table set", bad)


if __name__ == "__main__":
    unittest.main()
