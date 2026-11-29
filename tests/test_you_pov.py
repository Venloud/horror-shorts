"""Owner 2026-11-29: you_pov hook style rewrites the whole script in second person, never inventing numbers."""
import sys
import unittest
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "pipeline"))
import hook_style  # noqa: E402


def story():
    return {"mode": "mystery", "true_story": True, "scenes": [
        {"narration": "In December 1900 three keepers vanished from Flannan Isle lighthouse."},
        {"narration": "The lamp had been dark for eleven days when the relief boat came."}]}


class YouPov(unittest.TestCase):
    def test_whole_script_rewritten(self):
        out = {"scenes": ["You keep the Flannan Isle light in December 1900, and three of you vanish.",
                          "You have left the lamp dark eleven days when the relief boat comes."], "hook_overlay": "You vanish"}
        with patch("story._json_call", return_value=out), patch.object(hook_style, "pick", return_value="you_pov"):
            s = hook_style.apply(story(), [])
        self.assertEqual(s["hook_style"], "you_pov")
        self.assertTrue(all(sc["narration"].startswith("You") for sc in s["scenes"]))

    def test_invented_number_rejected(self):
        out = {"scenes": ["You keep the light in December 1900 with 4 men.", "You wait eleven days for the boat."]}
        with patch("story._json_call", return_value=out), patch.object(hook_style, "pick", return_value="you_pov"):
            s = hook_style.apply(story(), [])
        self.assertEqual(s["hook_style"], "control")
        self.assertIn("three keepers", s["scenes"][0]["narration"])


if __name__ == "__main__":
    unittest.main()
