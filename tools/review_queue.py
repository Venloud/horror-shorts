"""Build review-only drafts from explicitly approved, content-pinned owner handoffs."""
import argparse
import hashlib
import json
import re
import sys
import tempfile
import wave
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "pipeline"))
import common
import native_release
import repeat_guard
import story_bank
from art_catalog import unique


def read(p):
    return json.loads(p.read_bytes(), object_pairs_hook=unique)


def sha(p):
    if p.is_symlink() or p.resolve() != p:
        raise ValueError("Expected regular input inside checkout")
    return hashlib.sha256(p.read_bytes()).hexdigest()


def inputs(root, sid):
    if not re.fullmatch("[0-9a-f]{12}", sid):
        raise ValueError("Invalid story ID")
    folder = root / "data/review_inputs" / sid
    source = root / "data/story_bank" / (sid + ".json")
    story = read(source)
    if not story.get("banked_length") or not story.get("hook_overlay"):
        raise ValueError("Missing length or cover line")
    if story["story_id"] != sid or not story["scenes"] or not story["title"].strip():
        raise ValueError("Story identity or scenes missing")
    art = root / "gpt-images" / sid
    names = {f"scene_{i:02}{letter}.png" for i in range(len(story["scenes"])) for letter in "ab"}
    if {p.name for p in art.glob("scene_*")} != names:
        raise ValueError("Incomplete or ambiguous owner images")
    files = [source, folder / "narration.wav", folder / "timings.json", *(art / n for n in sorted(names))]
    hashes = {p.relative_to(root).as_posix(): sha(p) for p in files}
    catalog = read(art.parent / "catalog.json")
    for name in names:
        if catalog[f"{sid}/{name}"]["sha256"] != hashes[f"gpt-images/{sid}/{name}"]:
            raise ValueError("Unreviewed image")
    digest = hashlib.sha256(json.dumps(hashes, sort_keys=True).encode()).hexdigest()
    return story, folder, digest


def validate_voice(story, folder):
    timing = read(folder / "timings.json")
    wav = folder / "narration.wav"
    with wave.open(str(wav)) as audio:
        seconds = audio.getnframes() / audio.getframerate()
    if not (15 <= seconds <= 175 and abs(timing["duration"] - seconds) < .25):
        raise ValueError("Narration duration mismatch")
    scenes = story["scenes"]
    if len(timing["scene_times"]) != len(scenes):
        raise ValueError("Scene count mismatch")
    words = timing["words"]
    offset, end, last = 0, 0, -1
    for i, (start, stop) in enumerate(timing["scene_times"]):
        tokens = scenes[i]["narration"].split()
        chunk = words[offset:offset + len(tokens)]
        if not tokens or [w["word"] for w in chunk] != tokens or not (
                abs(start - end) < .1 and 0 <= start < stop <= seconds + .4):
            raise ValueError("Scene timing or transcript mismatch")
        for w in chunk:
            if not (w["scene"] == i and last <= w["start"] and
                    start - .4 <= w["start"] < w["end"] <= stop + .5):
                raise ValueError("Word timing mismatch")
            last = w["start"]
        end = stop
        offset += len(tokens)
    if offset != len(words) or abs(end - seconds) > .4:
        raise ValueError("Incomplete transcript")
    timing["path"] = wav
    return timing


def candidates(root, existing):
    history = read(root / "data/history.json")
    pending = []
    for manifest in sorted((root / "data/review_inputs").glob("*/approval.json")):
        sid = manifest.parent.name
        approval = read(manifest)
        if approval.get("state") != "approved_for_draft":
            continue
        story, folder, digest = inputs(root, sid)
        if approval.get("sha256") != digest or approval.get("rights_checked") is not True:
            raise ValueError(f"Approval mismatch: {sid}")
        story["opening"] = common.opening_line(story)
        reason = (story_bank._why_unusable(story, history + pending)
                  or common.blocked_topic(story["title"], story.get("premise"))
                  or repeat_guard.opening_reused(story["opening"], history, pending=pending)
                  or repeat_guard.repeat_of(story["title"], story.get("case"), story.get("premise"),
                                            history=history, pending=pending))
        if reason or any(h.get("title", "").casefold().strip() == story["title"].casefold().strip()
                         for h in history + pending):
            print(f"HOLD {sid}: {reason or 'duplicate title'}", file=sys.stderr)
            continue
        native_release.require_automatic(story)
        timing = validate_voice(story, folder)
        pending.append(story)
        key = f"review-{sid}-{digest}"
        if not any(name.startswith(f"review-{sid}-") for name in existing):
            yield key, story, timing


def render_draft(story, timing, out):
    import owner_images
    import render
    import captions
    import cover_frame
    import production_gate
    native_release.require_automatic(story)
    common.apply_length(story, variant=story["banked_length"])
    common.CONFIG.update(restrained_stills=True, ai_motion={"enabled": False}, sfx_max_per_video=0)
    with tempfile.TemporaryDirectory() as temp:
        work = Path(temp)
        img = work / "images"
        owner_images.place(story, img)
        rows = owner_images.complete_rows(story, img)
        if not rows or any(len(row) != 2 for row in rows):
            raise ValueError("No provider fallback in review queue")
        story["_complete_owner_set"] = True
        sec = timing["duration"]
        ass = captions.build_ass(timing["words"], story["hook_overlay"], sec + render.tail_for(sec),
                                 work / "captions.ass", end_start=sec + render.END_CARD_DELAY)
        video = render.render(story, rows, timing, ass, work)
        cover = cover_frame.make_cover(story, work, img, video)
        video = cover_frame.insert_cover(video, work, work / cover["cover_image"])
        problems = render.qa_gate(video, ass, timing, story)
        if problems:
            raise ValueError(problems)
        evidence = production_gate.gate_final_video(video, story)
        evidence.update(state="needs_internal_review", story_id=story["story_id"], sha256=sha(video))
        out.mkdir(parents=True, exist_ok=False)
        production_gate.write_gate_report(out, evidence)
        for p in (video, ass, work / "cover_meta.json"):
            (out / p.name).write_bytes(p.read_bytes())


def main():
    parser = argparse.ArgumentParser()
    mode = parser.add_mutually_exclusive_group(required=True)
    mode.add_argument("--fingerprint")
    mode.add_argument("--dry-run", action="store_true")
    mode.add_argument("--render", metavar="KEY")
    parser.add_argument("--existing", type=Path)
    args = parser.parse_args()
    if args.fingerprint:
        print(inputs(ROOT, args.fingerprint)[2])
        return
    existing = set(args.existing.read_text().splitlines()) if args.existing else set()
    queue = list(candidates(ROOT, existing))
    if args.dry_run:
        for key, _, _ in queue:
            print(key)
        print(f"{len(queue)} eligible new draft(s)", file=sys.stderr)
        return
    for key, story, timing in queue:
        if key == args.render:
            render_draft(story, timing, ROOT / "review-output" / key)
            return
    raise SystemExit("Missing, duplicate or stale review input")


if __name__ == "__main__":
    main()
