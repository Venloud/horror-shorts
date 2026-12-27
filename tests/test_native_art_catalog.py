import json
from pathlib import Path
import sys
import tempfile
import unittest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "tools"))
import art_catalog as art


class IllustrationTests(unittest.TestCase):
    def test_inventory(self):
        self.assertGreaterEqual(art.audit(), 32)

    def test_fiction_continuity(self):
        rows = art.load_catalog()
        stories = {path.split("/")[0] for path in rows}
        for sid in stories:
            story = json.loads((ROOT / "data/story_bank" / (sid + ".json")).read_bytes())
            if story["mode"] != "fiction":
                continue
            self.assertIn("FICTION", story["hook_overlay"].upper())
            self.assertFalse(story.get("true_story"))
            for i in range(len(story["scenes"])):
                for letter in "ab":
                    item = rows[f"{sid}/scene_{i:02}{letter}.png"]
                    if item["characters"] != "none":
                        self.assertEqual(item["scope"], "story")

    def test_restrictions(self):
        rows = art.load_catalog()
        target = "f52f7c607389"
        hunter = "be20eaefa8f1/scene_01a.png"
        rows = {k: rows[k] for k in [hunter, "be20eaefa8f1/scene_03a.png"]}
        find = lambda q, **kw: list(dict(art.candidates(rows, target, q, **kw)))
        self.assertEqual(find("snow fog", view="wide"), ["be20eaefa8f1/scene_03a.png"])
        self.assertFalse(find("snow fog", era="modern"))
        self.assertFalse(find("snow kitchen"))
        self.assertFalse(find("hunter"))
        self.assertTrue(list(art.candidates(rows, hunter[:12], "hunter")))
        with self.assertRaises(ValueError):
            find(" ")

    def test_changed_bytes_and_character_leak(self):
        key, item = next(iter(art.load_catalog().items()))
        with tempfile.TemporaryDirectory() as tmp:
            base = Path(tmp).resolve()
            path = base / key
            path.parent.mkdir()
            path.write_bytes((art.BASE / key).read_bytes())
            index = base / "catalog.json"
            index.write_text(json.dumps({key: dict(item, characters="hunter", scope="background")}))
            with self.assertRaises(ValueError):
                art.audit(base)
            index.write_text(json.dumps({key: item}))
            path.write_bytes(b"changed")
            with self.assertRaises(ValueError):
                art.audit(base)
