"""No external providers or live delivery in queue tests."""
import json
import os
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import patch
import wave

from PIL import Image

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT / "pipeline"), str(ROOT / "tools")]
import images
import main
import owner_images
import review_queue as queue
import check_native_schedule
import native_release


class DraftTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name).resolve()
        self.sid = "123456789abc"
        self.folder = self.root / "data/review_inputs" / self.sid
        self.art = self.root / "gpt-images" / self.sid
        self.bank = self.root / "data/story_bank" / (self.sid + ".json")
        for d in (self.folder, self.art, self.bank.parent):
            d.mkdir(parents=True)
        self.story = dict(story_id=self.sid, title="Quartz test fixture", mode="fiction",
                          banked_length="40s", hook_overlay="FICTION | QA FIXTURE",
                          scenes=[dict(narration="Test tone from the calibration signal") for _ in range(8)])
        self.bank.write_text(json.dumps(self.story))
        (self.root / "data/history.json").write_text("[]")
        for i in range(8):
            for letter in "ab":
                Image.new("RGB", (512, 912), (i * 23, ord(letter), 32)).save(self.art / f"scene_{i:02}{letter}.png")
        with wave.open(str(self.folder / "narration.wav"), "wb") as w:
            w.setparams((1, 2, 16000, 0, "NONE", ""))
            w.writeframes(bytes(36 * 32000))
        words = [dict(word=word, start=i*4.5+j*.75, end=i*4.5+j*.75+.7, scene=i)
                 for i, sc in enumerate(self.story["scenes"]) for j, word in enumerate(sc["narration"].split())]
        timing = dict(words=words, duration=36, scene_times=[[i*4.5, (i+1)*4.5] for i in range(8)])
        (self.folder / "timings.json").write_text(json.dumps(timing))
        self.pin()
        ctx = patch.object(owner_images, "FOLDER", self.art.parent)
        ctx.start()
        self.addCleanup(ctx.stop)

    def pin(self):
        catalog = {self.sid + "/" + p.name: {"sha256": queue.sha(p)} for p in self.art.glob("*.png")}
        (self.art.parent / "catalog.json").write_text(json.dumps(catalog))
        digest = queue.inputs(self.root, self.sid)[2]
        (self.folder / "approval.json").write_text(json.dumps(
            dict(state="approved_for_draft", rights_checked=True, sha256=digest)))

    def test_finished_local_draft_is_held(self):
        path = self.folder / "approval.json"
        approval = json.loads(path.read_bytes())
        approval["state"] = "hold"
        path.write_text(json.dumps(approval))
        self.assertEqual(list(queue.candidates(self.root, set())), [])

    def test_ready_retries_and_history(self):
        with patch("socket.socket.connect", side_effect=AssertionError("network")):
            key, _, _ = next(queue.candidates(self.root, set()))
            self.assertFalse(list(queue.candidates(self.root, {key})))
            self.assertFalse(list(queue.candidates(self.root, {"review-" + self.sid + "-older"})))
            (self.root / "data/history.json").write_text(json.dumps([{"opening": "Test tone from the calibration signal"}]))
            self.assertFalse(list(queue.candidates(self.root, set())))
            (self.root / "data/history.json").write_text(json.dumps([self.story]))
            self.assertFalse(list(queue.candidates(self.root, set())))

    def test_review_pin_and_voice(self):
        self.story["scenes"][0]["narration"] = "changed"
        self.bank.write_text(json.dumps(self.story))
        with self.assertRaisesRegex(ValueError, "Approval mismatch"):
            list(queue.candidates(self.root, set()))
        self.pin()
        with self.assertRaisesRegex(ValueError, "transcript"):
            list(queue.candidates(self.root, set()))

    def test_quota_is_per_selected_story(self):
        out = self.root / "work"
        with patch.object(images, "preflight", return_value=None) as probe:
            self.assertTrue(main.prepare_images(self.story, out)[1])
            probe.assert_not_called()
            main.prepare_images(dict(self.story, story_id="abcdefabcdef"), out)
            probe.assert_called_once()
            (self.art / "scene_00a.png").write_bytes(b"invalid")
            self.assertIsNone(main.prepare_images(self.story, out)[1])
            self.assertNotIn("_complete_owner_set", self.story)
            self.assertEqual(probe.call_count, 2)
            with patch.dict(os.environ, RENDER_STYLE="cutout"), patch.object(
                    images, "cloudflare_has_quota", return_value=False):
                with self.assertRaisesRegex(RuntimeError, "Cutout"):
                    main.prepare_images(self.story, out)

    def test_studio(self):
        check_native_schedule.check()
        for row in native_release.RELEASES.values():
            self.assertTrue(native_release.reserved({"youtube": {"id": row["video_id"]}}))
