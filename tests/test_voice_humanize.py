"""Owner 2026-11-30: humanized delivery - per-sentence pauses, breaths, speed and volume variation."""
import sys
import unittest
from pathlib import Path

import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "pipeline"))
import voice  # noqa: E402


class Humanize(unittest.TestCase):
    def test_sentences(self):
        self.assertEqual(voice._sentences("Ever wonder why? It's called a slip. Done"),
                         ["Ever wonder why?", "It's called a slip.", "Done"])

    def test_pauses_follow_punctuation(self):
        rng = np.random.default_rng(1)
        q = voice._pause_after("Ever wonder why pilots do this?", "Well, here is why.", rng)
        s = voice._pause_after("You line up on the runway and wait.", "You wait.", rng)
        r = voice._pause_after("You line up on the runway and wait.", "It's called a slip.", rng)
        self.assertGreater(q, s)
        self.assertGreater(r, s)

    def test_rhetorical_question_waits_and_thoughts_flow(self):
        self.assertEqual(voice._boundary("You know what's scarier than flying?", "Talking to ATC.")[0], "answer")
        self.assertEqual(voice._boundary("You know exactly what you want to say.",
                                         "You press the button and wait.")[0], "flow")
        self.assertEqual(voice._boundary("Class A starts at 18,000 feet.", "Pilots must fly under IFR there.")[0],
                         "process")
        g = voice._groups(["You key the mic.", "You know exactly what you want to say.",
                           "You press the button and your mind goes blank.", "But then you remember the trick."])
        self.assertEqual(len(g), 2)  # "But then..." runs straight on

    def test_hook_and_punch_lines(self):
        rng = np.random.default_rng(1)
        hook = voice._line_plan("You get one shot at your first radio call.", 0, rng, 1.0)
        punch = voice._line_plan("It's called wake turbulence.", 3, rng, 1.0)
        self.assertEqual(hook["emotion"], "excited")
        self.assertEqual(hook["pitch"], 1.0)  # owner: no pitch shifting
        self.assertGreater(punch["gain_db"], -0.5)
        self.assertEqual(punch["emphasis"].lower(), "wake")

    def test_tags_and_emotions(self):
        line, tags = voice._read_tags("[serious] Never fly *behind* a heavy jet. [pause]")
        self.assertEqual(line, "Never fly behind a heavy jet.")
        self.assertEqual(tags, {"emotion": "serious", "emphasis": "behind", "pause_s": 0.35})
        rng = np.random.default_rng(1)
        self.assertEqual(voice._line_plan("Ever wonder why?", 2, rng, 1.0)["emotion"], "curious")
        self.assertEqual(voice._line_plan("That can be extremely dangerous near the ground.", 2, rng, 1.0)["emotion"],
                         "serious")

    def test_elevenlabs_style_tags(self):
        self.assertEqual(voice.strip_tags("[serious] Things go wrong *really* fast. [long pause]"),
                         "Things go wrong really fast.")
        self.assertEqual(voice._sentences("And the crazy part? [pause] This is only the beginning."),
                         ["And the crazy part? [pause]", "This is only the beginning."])
        self.assertEqual(voice._sentences("Wait for it [pause] there."), ["Wait for it [pause]", "there."])
        line, tags = voice._read_tags("[sigh] [slow] [softer] You forget everything.")
        self.assertEqual(line, "You forget everything.")
        self.assertEqual((tags["sound"], tags["speed"], tags["gain"]), ("sigh", 0.9, -2.5))
        rng = np.random.default_rng(3)
        self.assertGreater(len(voice._breath(rng, sigh=True)), len(voice._breath(rng)))

    def test_tone_keeps_word_times_in_step(self):
        a = np.ones(24000, np.float32)
        out, w = voice._tone(a, [{"word": "x", "start": 1.0, "end": 2.0}], 0.0, 1.04)
        self.assertAlmostEqual(len(out) / 24000, 1 / 1.04, places=2)
        self.assertAlmostEqual(w[0]["end"], 2.0 / 1.04, places=3)

    def test_breath_is_quiet_and_short(self):
        b = voice._breath(np.random.default_rng(2))
        self.assertLess(np.max(np.abs(b)), 0.05)
        self.assertTrue(0.2 * voice.SR <= len(b) <= 0.31 * voice.SR)

    def test_statement_falls_question_does_not(self):
        a = np.ones(voice.SR, np.float32)
        out = voice._shape(a, {"gain_db": 0, "question": False})
        self.assertAlmostEqual(float(out[len(out) // 2]), 1.0, places=3)  # no drag-down over the sentence
        self.assertLess(float(out[-1]), 0.05)  # only a tiny click-free fade at the very end


if __name__ == "__main__":
    unittest.main()
