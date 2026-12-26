import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from PIL import Image

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "pipeline"))
import images
import media
import owner_images


class OwnerImages(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.d = Path(tmp.name)
        self.src = self.d / "gpt" / "abc"
        self.src.mkdir(parents=True)
        self.out = self.d / "img"
        patch = mock.patch.object(owner_images, "FOLDER", self.d / "gpt")
        patch.start()
        self.addCleanup(patch.stop)
        self.story = {"story_id": "abc", "scenes": [{}, {}]}

    def test_good_pictures_are_placed_and_bad_ones_skipped(self):
        Image.new("RGB", (1024, 1536)).save(self.src / "scene_00a.jpg")
        Image.new("RGB", (1536, 1024)).save(self.src / "scene_00b.png")  # landscape
        Image.new("RGB", (1024, 1536)).save(self.src / "scene_07a.png")  # no such scene
        (self.src / "scene_01a.png").write_text("not a picture")
        self.assertEqual(owner_images.place(self.story, self.out), 1)
        self.assertEqual([p.name for p in sorted(self.out.glob("*.png"))], ["scene_00a.png"])
        self.assertTrue(images._is_image(self.out / "scene_00a.png"))  # generate_images keeps an existing image
        self.assertTrue((self.out / "scene_00a.owner").exists())

    def test_complete_order_replay_and_partial_fallback(self):
        names = ["scene_00a", "scene_00b", "scene_01a", "scene_01b"]
        for i, name in enumerate(reversed(names)):
            Image.new("RGB", (540, 960), (50 * i, 30, 0)).save(self.src / (name + ".png"))
        self.out.mkdir()
        (self.out / "scene_00a.mp4").write_bytes(b"obsolete stock clip")
        self.assertEqual(owner_images.place(self.story, self.out), 4)
        self.assertFalse((self.out / "scene_00a.mp4").exists())
        rows = owner_images.complete_rows(self.story, self.out)
        self.assertEqual([p.stem for row in rows for p in row], names)
        originals = [p.read_bytes() for row in rows for p in row]
        owner_images.place(self.story, self.out)
        self.assertEqual([p.read_bytes() for row in rows for p in row], originals)
        (self.src / "scene_01b.png").write_bytes(b"corrupt")
        self.assertEqual(owner_images.place(self.story, self.out), 3)
        self.assertIsNone(owner_images.complete_rows(self.story, self.out))

    def test_invalid_paths_square_and_animated(self):
        self.assertEqual(owner_images.find("../abc"), {})
        Image.new("RGB", (720, 720)).save(self.src / "scene_00a.png")
        Image.new("RGB", (720, 1280)).save(self.src / "scene_00b.png", save_all=True,
                                            append_images=[Image.new("RGB", (720, 1280), "red")])
        self.assertEqual(owner_images.place(self.story, self.out), 0)

    def test_decoded_hold_is_static(self):
        import explainer
        picture = self.src / "scene_00a.png"
        Image.new("RGB", (720, 1280), "blue").save(picture)
        seg = {"start": 0, "end": 4, "motion": "dolly",
               "shot": {"type": "image", "file": str(picture)}}
        renderer = explainer.Renderer({}, {"words": []}, [seg])
        with mock.patch.dict(explainer.CONFIG, restrained_stills=True), \
                mock.patch.object(renderer, "_foreground", side_effect=AssertionError):
            first = renderer.image_frame(seg, 0)
            first.putpixel((0, 0), (255, 0, 0, 255))
            self.assertEqual(renderer.image_frame(seg, 3).getpixel((0, 0)), (0, 0, 255, 255))

    def test_no_folder_changes_nothing(self):
        self.assertEqual(owner_images.place({"story_id": "zzz", "scenes": [{}]}, self.out), 0)
        self.assertFalse(self.out.exists())

    def test_stock_search_never_replaces_an_owner_picture(self):
        Image.new("RGB", (1024, 1536), "red").save(self.src / "scene_01a.png")
        owner_images.place(self.story, self.out)
        before = (self.out / "scene_01a.png").read_bytes()
        story = {"story_id": "abc", "scenes": [{}, {"image_prompt": "fog over a lake", "image_source": "stock_video",
                                                    "image_query": "fog lake", "narration": "Fog."}]}
        search = mock.Mock(return_value=[])
        with mock.patch.object(media, "enabled", return_value=True), \
             mock.patch.object(media, "_cloudflare_out", return_value=False), \
             mock.patch.object(media, "auto_tag", return_value=0), \
             mock.patch.dict(media.PROVIDERS, {"stock_video": (search,)}), \
             mock.patch.dict(media.CONFIG, {"stock_video_max_share": 1.0}):
            media.fill_shots(story, self.out, [])
        search.assert_not_called()
        (self.out / "scene_01a.owner").unlink()  # without the marker the same shot IS searched
        with mock.patch.object(media, "enabled", return_value=True), \
             mock.patch.object(media, "_cloudflare_out", return_value=False), \
             mock.patch.object(media, "auto_tag", return_value=0), \
             mock.patch.dict(media.PROVIDERS, {"stock_video": (search,)}), \
             mock.patch.dict(media.CONFIG, {"stock_video_max_share": 1.0}):
            media.fill_shots(story, self.out, [])
        search.assert_called()
        (self.out / "scene_01a.owner").write_text("x")
        self.assertEqual((self.out / "scene_01a.png").read_bytes(), before)


if __name__ == "__main__":
    unittest.main()
