import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "pipeline"))
import render


class PlannedPictures(unittest.TestCase):
    """Cutout shot plans are held to the QA gate's picture rules before the video is rendered."""

    def problems(self, pictures, seconds=6.0):
        with tempfile.TemporaryDirectory() as d:
            rows = []
            for i, content in enumerate(pictures):
                p = Path(d) / f"scene_{i:02d}a.png"
                p.write_bytes(content.encode())
                rows.append([p])
            narration = {"duration": seconds * len(rows), "words": [],
                         "scene_times": [(i * seconds, (i + 1) * seconds) for i in range(len(rows))]}
            with mock.patch.object(render, "tail_for", return_value=0.0), \
                 mock.patch.dict(render.CONFIG, {"qa_max_visual_share": 0.2, "qa_min_visuals": 8}):
                return render.planned_picture_problems(rows, narration)

    def test_varied_plan_passes(self):
        self.assertEqual(self.problems("abcdefghij"), [])

    def test_enough_pictures_but_one_held_too_long(self):  # run 49117956996: 8 pictures, one on screen 50%
        got = self.problems("aaaaaaabcdefgh", 4.0)
        self.assertEqual(len(got), 1)
        self.assertIn("one picture (scene_00a.png)", got[0])

    def test_exact_limit_passes(self):
        self.assertEqual(self.problems("aabcdefghi"), [])

    def test_too_few_pictures(self):
        self.assertTrue(any("distinct pictures" in p for p in self.problems("abcdeabcde")))


if __name__ == "__main__":
    unittest.main()
