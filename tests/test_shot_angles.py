"""Owner 2026-11-28: still pictures get different, motivated shot angles."""
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "pipeline"))
import shot_angles  # noqa: E402


def story(n=12):
    lines = ["The village slept under the moon.", "Footprints led into the trees.", "The creature hovered above.",
             "She was alone in the clearing.", "He saw a light ahead.", "The villagers watched the road."]
    return {"scenes": [{"narration": lines[i % len(lines)], "image_prompt": f"low angle shot, scene {i} picture",
                        "image_prompt_2": f"scene {i} second picture", "camera": "eye-level"} for i in range(n)]}


class ShotAngles(unittest.TestCase):
    def test_varied_and_motivated(self):
        s = story()
        a = shot_angles.plan(s)
        self.assertEqual(a[0], "establishing")
        self.assertTrue(all(x != y for x, y in zip(a, a[1:])), a)
        self.assertLessEqual(max(a.count(k) for k in set(a) - {"establishing"}), shot_angles.MAX_EACH + 2)
        self.assertGreaterEqual(len(set(a)), 6)
        self.assertEqual(a[2], "closeup")  # scene 2 (footprints) -> close-up

    def test_old_angle_words_replaced_and_resume_stable(self):
        s = story(2)
        a = shot_angles.plan(s)
        p = s["scenes"][0]["image_prompt"]
        self.assertNotIn("low angle shot, scene", p)
        self.assertNotIn("camera", s["scenes"][0])
        self.assertEqual(shot_angles.plan(s), a)
        self.assertEqual(s["scenes"][0]["image_prompt"], p)  # not prefixed twice


if __name__ == "__main__":
    unittest.main()
