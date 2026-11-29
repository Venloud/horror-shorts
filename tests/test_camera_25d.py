"""Owner camera brief 2026-11-28: establishing shot, tracking with screen direction, eased moves, holds that breathe,
2.5D near layer over a clean plate, shot_plan.json."""
import sys
import unittest
from pathlib import Path

import numpy as np
from PIL import Image

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "pipeline"))

import edit_rules  # noqa: E402
import explainer  # noqa: E402


def _words(text, k, t0):
    return [{"word": w, "start": t0 + 0.2 * i, "end": t0 + 0.2 * i + 0.15, "scene": k} for i, w in enumerate(text.split())]


class Camera25D(unittest.TestCase):
    def _plan(self, lines):
        segs = [{"start": 2.5 * k, "end": 2.5 * k + 2.5, "scene": 0, "shot": {"type": "image"}} for k in range(len(lines))]
        words = []
        for k, line in enumerate(lines):
            words += _words(line, k, segs[k]["start"])
        return segs, words, explainer.plan_motion(segs, words)

    def test_movement_tracks(self):
        self.assertEqual(edit_rules.camera_move("He carried the lantern across the field."), "track")
        self.assertEqual(edit_rules.camera_move("She walked toward the abandoned house."), "push")  # approach wins

    def test_first_shot_establishes(self):
        _, _, m = self._plan(["The village slept.", "The road went on."])
        self.assertEqual(m[0], "establish")

    def test_screen_direction_kept_then_flipped(self):
        segs, _, m = self._plan(["The village slept.", "He ran into the trees.", "The road went on.",
                                 "He ran past the river.", "The road went on.", "He turned back and ran home."])
        dirs = [s.get("direction") for s in segs if s.get("motion") == "track"]
        self.assertEqual(dirs[:2], ["right", "right"])
        self.assertEqual(dirs[-1], "left")

    def test_eased_both_ends(self):
        self.assertAlmostEqual(explainer._ease_io(0), 0)
        self.assertAlmostEqual(explainer._ease_io(1), 1)
        self.assertLess(explainer._ease_io(0.02), 0.001)  # no abrupt start
        self.assertGreater(explainer._ease_io(0.98), 0.999)  # no abrupt stop

    def test_hold_is_never_frozen(self):
        a, _ = explainer.camera_at("still", 0.0)
        b, near = explainer.camera_at("still", 1.0)
        self.assertNotEqual(a, b)
        self.assertGreater(near, 1)

    def test_track_follows_direction(self):
        (x_r, _, _), _ = explainer.camera_at("track", 1.0, 1.0)
        (x_l, _, _), _ = explainer.camera_at("track", 1.0, -1.0)
        self.assertGreater(x_r, 0)
        self.assertLess(x_l, 0)

    def test_clean_plate_removes_subject(self):
        im = np.full((200, 120, 3), 40, np.uint8)
        im[60:140, 40:80] = 250  # bright subject
        mask = np.zeros((200, 120), np.uint8)
        mask[60:140, 40:80] = 255
        plate = explainer.clean_plate(Image.fromarray(im), Image.fromarray(mask))
        if plate is None:
            self.skipTest("OpenCV not installed")
        centre = np.asarray(plate.convert("RGB"))[95:105, 55:65].mean()
        self.assertLess(centre, 120)  # the subject is painted out, no ghost left behind

    def test_shot_plan_fields(self):
        segs, words, _ = self._plan(["The village slept.", "He ran into the trees."])
        segs[0]["transition"] = "cut"
        plan = explainer.shot_plan({"scenes": [{}]}, segs, words)
        for key in ("framing", "angle", "move", "camera_start", "camera_end", "focal_point", "layers", "narration",
                    "transition_out", "transition_reason"):
            self.assertIn(key, plan[0])
        self.assertEqual(plan[1]["move"], "track")
        self.assertIn("ran", plan[1]["narration"])


if __name__ == "__main__":
    unittest.main()
