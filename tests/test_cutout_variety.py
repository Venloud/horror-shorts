import shutil
import subprocess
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


class ClassicRender(unittest.TestCase):
    @unittest.skipUnless(shutil.which("ffmpeg"), "ffmpeg is not installed")
    def test_render_reaches_the_final_mix(self):
        """Daily runs 184-189: NameError 'starts' at the twist sting, after every clip was already rendered."""
        with tempfile.TemporaryDirectory() as d:
            d = Path(d)
            rows = []
            for i, colour in enumerate(("red", "green", "blue")):
                p = d / f"scene_{i:02d}a.png"
                subprocess.run(["ffmpeg", "-v", "error", "-f", "lavfi", "-i", f"color={colour}:s=270x480",
                                "-frames:v", "1", str(p)], check=True)
                rows.append([p])
            wav = d / "narration.wav"
            subprocess.run(["ffmpeg", "-v", "error", "-f", "lavfi", "-i", "sine=f=220:d=3", str(wav)], check=True)
            ass = d / "captions.ass"
            ass.write_text("[Script Info]\nScriptType: v4.00+\nPlayResX: 1080\nPlayResY: 1920\n\n"
                           "[V4+ Styles]\nFormat: Name, Fontname, Fontsize\nStyle: Default,Arial,60\n\n"
                           "[Events]\nFormat: Start, End, Style, Text\n"
                           "Dialogue: 0:00:00.00,0:00:01.00,Default,test\n")
            narration = {"path": wav, "duration": 3.0, "words": [], "scene_times": [(0, 1), (1, 2), (2, 3)]}
            story = {"scenes": [{"narration": "a", "sfx": "none"} for _ in rows], "visual_mode": "classic"}
            with mock.patch.object(render, "tail_for", return_value=0.5), \
                 mock.patch.object(render.effects, "depth_map", return_value=None), \
                 mock.patch.object(render, "_pick_file", return_value=wav):
                out = render.render(story, rows, narration, ass, d)
            self.assertGreater(out.stat().st_size, 0)


if __name__ == "__main__":
    unittest.main()
