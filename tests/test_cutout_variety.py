import sys, unittest
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "pipeline"))
import cutout


class CutoutVariety(unittest.TestCase):
    def test_too_few_pictures_falls_back(self):
        rows = [[Path(f"/tmp/x/scene_0{i}a.png")] for i in range(5)]
        with self.assertRaises(RuntimeError):
            cutout.check_variety(rows)

    def test_enough_pictures_pass(self):
        rows = [[Path(f"/tmp/x/scene_0{i}a.png"), Path(f"/tmp/x/scene_0{i}b.png")] for i in range(6)]
        cutout.check_variety(rows)


if __name__ == "__main__":
    unittest.main()
