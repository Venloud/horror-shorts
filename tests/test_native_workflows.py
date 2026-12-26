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
                audit = jobs.pop("audit")
                self.assertEqual(audit["permissions"], {"contents": "read"})
                self.assertEqual(audit["steps"], [
                    {"uses": "actions/checkout@v4", "with": {"persist-credentials": "false"}},
                    {"run": "python tools/check_native_schedule.py"},
                ])
            else:
                self.assertEqual(set(doc["on"]), {"workflow_dispatch"})
            self.assertFalse(jobs)
