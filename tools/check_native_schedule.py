"""Offline audit of native receipts. No uploader, producer, tokens or network."""
import hashlib
import json
from datetime import datetime
from pathlib import Path
import sys

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "pipeline"))
from native_release import RELEASES, RESERVED, reserved


def check():
    videos, slots = set(), set()
    history = json.loads((ROOT / "data/history.json").read_bytes())
    if {h["story_id"] for h in history if h.get("delivery") == "native_studio"} != set(RELEASES):
        raise ValueError("Manifest and Studio history disagree")
    for sid in RESERVED:
        entry = RELEASES[sid]
        status = json.loads((ROOT / "data/failed_stories" / sid / "status.json").read_bytes())
        story = json.loads((ROOT / "data/story_bank" / (sid + ".json")).read_bytes())
        receipt = status["native_youtube"]
        video = receipt["video_id"]
        rows = [h for h in history if h.get("story_id") == sid or
                (isinstance(h.get("youtube"), dict) and h["youtube"].get("id") == video)]
        if len(rows) != 1 or rows[0]["story_id"] != sid or rows[0]["youtube"]["id"] != video:
            raise ValueError(f"Missing or duplicate Studio history for {sid}")
        for field in ("channel_id", "scheduled_at", "video_id"):
            if entry[field] != receipt[field]:
                raise ValueError(f"Receipt mismatch for {sid}: {field}")
        if entry["sha256"] != status["reviewed_video_sha256"] or any(
                rows[0]["youtube"][k] != receipt[k] for k in ("channel_id", "scheduled_at", "url", "status")):
            raise ValueError(f"Release drift for {sid}")
        slot = datetime.fromisoformat(receipt["scheduled_at"])
        expected = {f"scene_{i:02}{x}.png" for i in range(len(story["scenes"])) for x in "ab"}
        folder = ROOT / "gpt-images" / sid
        if not (status["story_id"] == story["story_id"] == sid and reserved(story)
                and status["status"] == "native_reserved"
                and receipt["channel_id"] == "UCPHMotYsILGH2WtaTWV1AdA"
                and receipt["url"] == "https://youtube.com/shorts/" + video
                and receipt["status"] in ("scheduled", "published")
                and slot == datetime.fromisoformat(receipt["scheduled_utc"].replace("Z", "+00:00"))
                and video not in videos and slot not in slots
                and len(bytes.fromhex(status["reviewed_video_sha256"])) == 32
                and expected and expected == {p.name for p in folder.glob("*.png")}):
            raise ValueError(f"Inconsistent native release {sid}")
        hashes = status.get("approved_images_sha256")
        if hashes is not None and hashes != {
            name: hashlib.sha256((folder / name).read_bytes()).hexdigest() for name in expected
        }:
            raise ValueError(f"Illustrations changed for {sid}")
        videos.add(video)
        slots.add(slot)
        print(sid, video, slot.isoformat())


if __name__ == "__main__":
    check()
