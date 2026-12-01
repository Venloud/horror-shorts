"""Owner 2026-11-30: AI Horde is a free backup image source after HF ZeroGPU, before local SD."""
import sys
import unittest
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "pipeline"))
import image_provider_broker as broker  # noqa: E402


def namespace():
    def hf(prompt, seed, width=None, height=None, steps=None):
        raise RuntimeError("no GPU")
    return {"_hf_space": hf, "CONFIG": {"horde_image_max": 1}, "log": lambda m: None, "NEGATIVE": "text",
            "modest": lambda p: p + " clothed"}


class Horde(unittest.TestCase):
    def setUp(self):
        for k in ("NVIDIA_API_KEY", "NVIDIA_NIM_API_KEY", "MODELSCOPE_TOKEN", "MODELSCOPE_API_KEY",
                  "POLLINATIONS_API_KEY", "POLLINATIONS_KEY"):
            patch.dict("os.environ", {k: ""}).start()
        self.addCleanup(patch.stopall)

    def test_horde_after_hf_fails_then_capped(self):
        ns = namespace()
        broker.install(ns)
        with patch.object(broker, "_quota_snapshot", return_value=(None, 0, None)), \
                patch("providers.horde.generate_image", return_value=b"png") as gen:
            self.assertEqual(ns["_hf_space"]("a lighthouse", 1), b"png")
            self.assertIn("clothed", gen.call_args[0][0])  # the no-nudity guard runs first
            with self.assertRaises(RuntimeError):
                ns["_hf_space"]("a lighthouse", 2)  # horde_image_max reached
        self.assertTrue(ns["_STATE"]["spaces_out"])

    def test_horde_failure_falls_through(self):
        ns = namespace()
        broker.install(ns)
        with patch.object(broker, "_quota_snapshot", return_value=(False, 3, "soon")), \
                patch("providers.horde.generate_image", side_effect=TimeoutError("slow")):
            with self.assertRaises(RuntimeError):
                ns["_hf_space"]("a lighthouse", 1)
        self.assertTrue(ns["_STATE"]["horde_out"])


if __name__ == "__main__":
    unittest.main()
