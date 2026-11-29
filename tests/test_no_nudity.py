"""No-nudity guard (2026-11-26): TikTok removed the Ciguapa video (first warning) because the cast sheet said
"nude woman" and the AI pictures showed a near-nude figure. Every image prompt now goes through images.modest()."""
import sys
import unittest
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "pipeline"))

import images  # noqa: E402

CIGUAPA = {
    "characters": [{"name": "ciguapa", "look": "nude woman, golden skin, knee-length hair, back-footed, "
                                               "carries a walking stick"}],
    "locations": [{"name": "mountain forest", "look": "dense mountain forest of El Cibao at night, moonlight"}],
    "scenes": [{"image_prompt": "silhouette of a seductive nude woman with knee-length hair, standing among trees",
                "image_location": "mountain forest", "image_cast": ["ciguapa"]}],
}


class NoNudityTest(unittest.TestCase):
    def test_ciguapa_prompt_is_clothed(self):
        with mock.patch("set_builder.composition", return_value=""):
            p = images.build_prompt(CIGUAPA, 0, CIGUAPA["scenes"][0]["image_prompt"], style="dark painterly")
        out = images.modest(p).lower()
        for word in ("nude", "naked", "seductive"):
            self.assertNotIn(word, out)
        self.assertIn(images.CLOTHED, out)
        self.assertLess(out.index(images.CLOTHED), 120, "the clothing phrase must survive the 2000-char cut")

    def test_sexual_words_removed(self):
        out = images.modest("a topless witch in lingerie, bare-breasted, alluring pose, by the river").lower()
        for word in ("topless", "lingerie", "bare-breasted", "alluring"):
            self.assertNotIn(word, out)
        self.assertIn(images.CLOTHED, out)

    def test_no_false_matches_inside_words(self):
        # "bra" in "brave"/"branches", "he" in "the", "her" in "there": word boundaries only.
        out = images.modest("an empty cabin, the brave branches sway over there")
        self.assertIn("brave branches", out)
        self.assertNotIn(images.CLOTHED, out)  # no person: no clothing phrase

    def test_object_shot_unchanged(self):
        self.assertEqual(images.modest("close-up of a rusted lantern on wet stones"),
                         "close-up of a rusted lantern on wet stones")

    def test_idempotent(self):
        once = images.modest("a nude ghost woman in the hallway")
        self.assertEqual(images.modest(once), once)

    def test_providers_use_guard(self):
        src = (ROOT / "pipeline" / "images.py").read_text(encoding="utf-8")
        for fn in ("def _cloudflare", "def _hf_space", "def _local_sd"):
            body = src.split(fn, 1)[1][:1200]
            self.assertIn("prompt = modest(prompt)", body, fn)
        broker = (ROOT / "pipeline" / "image_provider_broker.py").read_text(encoding="utf-8")
        self.assertIn('namespace["modest"](prompt)', broker)

    def test_qa_rejects_nudity(self):
        self.assertIn("nude", images.QA_QUESTION)
        self.assertIn("nude", images.REAL_QA_QUESTION)
        self.assertIn("nudity", images.NEGATIVE)


if __name__ == "__main__":
    unittest.main()
