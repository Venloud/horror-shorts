"""Native-only reservations are independent of retries, bank age, cache and delivery history."""
import re

import json
from pathlib import Path

RELEASES = json.loads((Path(__file__).resolve().parents[1] / "data/native_releases.json").read_bytes())
if not RELEASES or any(not re.fullmatch("[a-f0-9]{12}", sid) or not entry["aliases"]
                       or not all(a.strip() for a in entry["aliases"]) for sid, entry in RELEASES.items()):
    raise ValueError("Invalid native release manifest")
RESERVED = {
    sid: re.compile(r"\b(?:" + "|".join(r"[\s-]+".join(map(re.escape, alias.split()))
                                        for alias in entry["aliases"]) + r")\b", re.I)
    for sid, entry in RELEASES.items()
}
VIDEOS = {entry["video_id"] for entry in RELEASES.values()}


HASHES = {entry["sha256"].lower() for entry in RELEASES.values()}


def reserved(record):
    if any(str(record.get(field) or "").lower() in HASHES
           for field in ("sha256", "reviewed_video_sha256")):
        return True
    text = " ".join(str(record.get(field) or "") for field in
                    ("title", "yt_title", "case", "source", "caption_text", "premise", "hook_line"))
    yt = record.get("youtube")
    if record.get("video_id") in VIDEOS or (isinstance(yt, dict) and yt.get("id") in VIDEOS):
        return True
    return record.get("story_id") in RESERVED or any(rule.search(text) for rule in RESERVED.values())


def require_automatic(record):
    if reserved(record):
        raise RuntimeError("Native-only release reserved. Automatic generation and delivery blocked.")
