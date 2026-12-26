"""Pictures the owner uploads for a story (made with ChatGPT / Codex): gpt-images/<story_id>/scene_00a.png ...
(scene number from 00, letter a = image_prompt, b = image_prompt_2). A shot with a picture here is used as it is
(no AI draw, no stock search, no automatic QA: the owner checks them); every other shot is made as usual."""
import re
from pathlib import Path

from PIL import Image

from common import ROOT, log

FOLDER = ROOT / "gpt-images"
NAME = re.compile(r"scene_(\d{2})([a-d])\.(png|jpe?g|webp)", re.IGNORECASE)


def find(story_id: str) -> dict[str, Path]:
    """{"00a": file} of the pictures uploaded for this story."""
    folder = FOLDER / str(story_id)
    if not re.fullmatch(r"[a-zA-Z0-9_-]+", str(story_id or "")) or not folder.is_dir() or folder.is_symlink():
        return {}
    out = {}
    for f in sorted(folder.iterdir()):
        m = NAME.fullmatch(f.name)
        if m and f.is_file() and not f.is_symlink():
            out[m[1] + m[2].lower()] = f
    return out


def place(story: dict, img_dir: Path) -> int:
    """Copy the story's uploaded pictures into the image folder as scene_XXl.png. Returns how many; a broken or
    too small file is skipped (that shot is then made as usual)."""
    used = 0
    story.pop("_owner_slots", None)
    for tag, src in find(story.get("story_id")).items():
        if int(tag[:2]) >= len(story.get("scenes") or []):
            log(f"Owner image {src.name}: the story has no scene {tag[:2]}, ignored")
            continue
        try:
            if src.stat().st_size > 32_000_000:
                raise ValueError("image exceeds 32 MB")
            with Image.open(src) as im:
                if im.format not in {"PNG", "JPEG", "WEBP"} or getattr(im, "is_animated", False) or im.width * im.height > 20_000_000:
                    raise ValueError("expected one still image up to 20 megapixels")
                if min(im.size) < 512 or im.width >= im.height:
                    log(f"Owner image {src.name}: {im.width}x{im.height} is too small or not vertical, ignored")
                    continue
                img_dir.mkdir(parents=True, exist_ok=True)
                png = img_dir / f"scene_{tag}.png"
                tmp = png.with_suffix(".png.part")
                im.convert("RGB").save(tmp, format="PNG")
                tmp.replace(png)
        except Exception as e:  # noqa: BLE001
            log(f"Owner image {src.name}: unreadable ({str(e)[:80]}), ignored")
            continue
        for old in (".json", ".ai.json", ".reuse.json", ".origin", ".mp4"):  # an earlier try's picture in this slot
            png.with_suffix(old).unlink(missing_ok=True)
        png.with_suffix(".owner").write_text(src.name, encoding="utf-8")
        story.setdefault("_owner_slots", []).append(tag)
        used += 1
    if used:
        log(f"Owner images: {used} picture(s) from gpt-images/{story['story_id']}")
    return used


def complete_rows(story: dict, img_dir: Path) -> list[list[Path]] | None:
    """Require every current slot in authored order. Never accept stale checkpoint markers."""
    from images import _letters
    sources = find(story.get("story_id"))
    rows = []
    for i, _ in enumerate(story.get("scenes") or []):
        row = []
        for letter in _letters():
            tag = f"{i:02d}{letter}"
            png = img_dir / f"scene_{tag}.png"
            if (tag not in story.get("_owner_slots", []) or tag not in sources
                    or not png.is_file() or not png.with_suffix(".owner").is_file()):
                return None
            row.append(png)
        rows.append(row)
    return rows or None
