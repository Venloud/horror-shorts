"""Keep live writers, image providers and publication out of the native review loop."""
import unittest
from pathlib import Path

import yaml


class NativeWorkflows(unittest.TestCase):
    def test_legacy_jobs_are_unreachable(self):
        root = Path(__file__).resolve().parents[1] / ".github/workflows"
        for name, job in (("daily", "daily"), ("story_bank", "bank"),
                          ("buffer_fill", "fill"), ("buffer_backfill_auto", "queue_one")):
            doc = yaml.load((root / (name + ".yml")).read_bytes(), Loader=yaml.BaseLoader)
            jobs = doc["jobs"]
            self.assertEqual(jobs.pop(job)["if"], "${{ false }}")
            if name == "daily":
                draft = jobs.pop("drafts")
                self.assertEqual(draft["needs"], "audit")
                self.assertEqual(draft["permissions"], {"contents": "read", "actions": "read"})
                self.assertEqual(draft["if"], "github.ref == 'refs/heads/main'")
                self.assertNotIn("secrets.", str(draft))
                self.assertIn("review_queue.py --render", str(draft))
                self.assertEqual(draft["steps"][-1]["uses"], "actions/upload-artifact@v4")
                audit = jobs.pop("audit")
                self.assertEqual(audit["permissions"], {"contents": "read"})
                self.assertEqual(audit["steps"], [
                    {"uses": "actions/checkout@v4", "with": {"persist-credentials": "false"}},
                    {"run": "python tools/check_native_schedule.py"},
                ])
            else:
                self.assertEqual(set(doc["on"]), {"workflow_dispatch"})
            self.assertFalse(jobs)
