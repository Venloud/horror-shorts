"""Native Studio reservations must survive old checkpoints and title changes."""
import json
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT / name) for name in ("pipeline", "tools")]
import auto_buffer_backfill as backfill
import buffer_recovery
import checkpoint
import native_release
import common
import story_bank


class NativeOnly(unittest.TestCase):
    def test_bell_witch_review_hold(self):
        for item in ({"story_id": "d711cac708cb"}, {"title": "The Bell Witch of Tennessee"},
                     {"case": "Bell-Witch"}):
            with self.assertRaisesRegex(RuntimeError, "Native-only"):
                native_release.require_automatic(item)
        self.assertFalse(native_release.reserved({"title": "The church bell"}))

    def test_native_fiction_receipt_survives_renaming(self):
        digest = "8f62e8e006fb0d0a87669a3099106efeb3d815a65847cdf0ca0fdb1f3dee843f"
        entry = native_release.RELEASES["f52f7c607389"]
        self.assertEqual(entry["sha256"], digest)
        self.assertEqual(entry["video_id"], "IOvBAtbp9w4")
        self.assertEqual(entry["scheduled_at"], "2026-12-31T18:30:00-05:00")
        for row in ({"story_id": "f52f7c607389"}, {"video_id": "IOvBAtbp9w4"},
                    {"title": "The Last Sound in My House | Original Horror Fiction #shorts"},
                    {"sha256": digest.upper()}, {"reviewed_video_sha256": digest}):
            with self.assertRaisesRegex(RuntimeError, "Native-only"):
                native_release.require_automatic(row)
        self.assertFalse(native_release.reserved({"title": "The Last Sound of Winter"}))

    def setUp(self):
        self.sid = "be20eaefa8f1"
        self.record = {"story_id": self.sid, "title": "A different title"}
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)

    def test_bank_preserves_but_skips_reserved_and_keeps_other_candidates(self):
        source = self.root / (self.sid + ".json")
        source.write_text(json.dumps(self.record))
        with patch.object(story_bank, "BANK", self.root):
            self.assertIsNone(story_bank.take([]))
            self.assertEqual(story_bank.prune([]), 0)
            self.assertTrue(source.exists())
            other = dict(story_id="123456789abc", title="A lighthouse")
            (self.root / "other.json").write_text(json.dumps(other))
            with patch("story._final_problem", return_value=""):
                self.assertEqual(story_bank.take([])["story_id"], other["story_id"])

    def test_no_retry_or_resume_even_with_old_cache(self):
        saved = self.root / "story.json"
        saved.write_text(json.dumps(self.record))
        with patch.object(checkpoint, "CK", self.root):
            self.assertIsNone(checkpoint.resume([]))
            with self.assertRaisesRegex(RuntimeError, "Native-only"):
                checkpoint.retry(self.sid)
            self.assertTrue(saved.exists())

    def test_topic_aliases_and_unrelated_story(self):
        self.assertEqual(common.blocked_topic("The Wendigo Legend"), "native-only release")
        self.assertTrue(native_release.reserved({"yt_title": "Wiindigoo"}))
        self.assertFalse(native_release.reserved({"case": "Bobby Dunbar"}))

    def test_both_destinations_blocked_before_mutation(self):
        asset = {"browser_download_url": "https://github.com/example"}
        with patch.object(backfill, "public_asset"), patch.object(backfill.requests, "get") as get, \
                patch.object(backfill.requests, "post") as post:
            get.return_value.json.return_value = self.record
            for destination in ("youtube", "tiktok"):
                with self.assertRaisesRegex(RuntimeError, "Native-only"):
                    backfill.queue_one("stamp", asset, asset, {"queued": {}, "tiktok_queued": {}},
                                       None, [], destination)
            post.assert_not_called()
        meta = self.root / "old.json"
        meta.write_text(json.dumps({"title": "The Windigo"}))
        with patch.object(buffer_recovery, "gh") as gh:
            with self.assertRaisesRegex(RuntimeError, "Native-only"):
                buffer_recovery.upload_pair("stamp", None, meta)
            gh.assert_not_called()
