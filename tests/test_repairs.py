"""Regression tests for review, replacement, and resume behavior."""
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from film import planning, stage_repair, visual_review
from tools import reference_pickup


class Repairs(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.job = Path(folder.name)
        self.movie = self.job / "movie.mp4"
        for name in ("timeline.json", "screening.json"):
            (self.job / name).touch()

    def test_retry_and_resume_use_same_validation(self):
        schema = planning.obj(name=planning.S)
        with patch.object(planning, "generate", side_effect=[{"name": 3}, {"name": "Jo"}]) as model:
            def run():
                return planning.stage(self.job, "cast", schema, "Choose a name.")
            self.assertEqual(run(), {"name": "Jo"})
            self.assertEqual(run(), {"name": "Jo"})
            planning.save(self.job / "cast.json", {"name": 3})
            with self.assertRaisesRegex(ValueError, "Invalid result.name"):
                run()
            self.assertEqual(model.call_count, 2)

    def test_group_failed_clauses_and_pickups_by_setup(self):
        review = {"lines": [
            dict(id="beat-01", status="supported", clauses=[]),
            dict(id="beat-02", status="supported", clauses=[dict(status="unclear")]),
            dict(id="beat-02-pickup", status="conflicting", clauses=[]),
            dict(id="beat-03", status="unclear", clauses=[]),
        ]}
        failed = visual_review.RevisionNeeded("retry", review).failed
        original = {"shots": [{}, {}, {}]}
        with patch.object(stage_repair, "repair", side_effect=["first edit", "second edit"]) as repair:
            result = stage_repair.repair_review(self.job, {}, original, failed)
        self.assertEqual(result, "second edit")
        self.assertEqual([c.args[3] for c in repair.call_args_list], [1, 2])
        self.assertEqual(json.loads(repair.call_args_list[0].args[4]), review["lines"][1:3])
        self.assertEqual(repair.call_args_list[1].args[2], "first edit")

    @staticmethod
    def grade(digest, *statuses):
        lines = [dict(id=str(i), status=s, reason=s) for i, s in enumerate(statuses)]
        return dict(candidate_sha256=digest, lines=lines,
                    verdict="pass" if all(s == "supported" for s in statuses) else "needs_revision")

    @patch("tools.compare_screening.compare")
    @patch.object(reference_pickup, "picture_changed", return_value=True)
    @patch.object(reference_pickup, "cut_in")
    @patch.object(reference_pickup, "reshoot")
    def test_retry_every_failure_preserve_approved_edits(self, shoot, cut, changed, compare):
        original = self.grade("a", "conflicting", "unclear", "unclear")
        shoot.side_effect = [
            dict(beat=1, status="supported"), dict(beat=2, status="unclear"), ValueError("bad path"),
            dict(beat=2, status="supported"), dict(beat=3, status="conflicting"),
        ]
        cut.side_effect = ["first cut", "second cut"]
        compare.side_effect = [self.grade(key, *["supported"] * 3) for key in ("b", "c")]
        movie, verdict = reference_pickup.revise(self.job, self.movie, original, None, None, None)
        self.assertEqual([c.kwargs["index"] for c in shoot.call_args_list], [0, 1, 2, 1, 2])
        self.assertEqual([take["beat"] for take in cut.call_args.args[2]], [1, 2])
        self.assertEqual(movie, "second cut")
        self.assertEqual(verdict["lines"][2], original["lines"][2])
        self.assertEqual(verdict["verdict"], "needs_revision")
        log = planning.read(self.job / "pickup-history.json")
        self.assertEqual(log["accepted"], [1, 2])
        self.assertEqual(log["unresolved"], [3])

    @patch("tools.compare_screening.compare")
    @patch.object(reference_pickup, "picture_changed", side_effect=[False, True])
    @patch.object(reference_pickup, "cut_in")
    @patch.object(reference_pickup, "reshoot", return_value=dict(beat=2, status="supported"))
    def test_reject_unchanged_images_and_regressions(self, shoot, cut, changed, compare):
        original = self.grade("a", "supported", "unclear")
        compare.side_effect = [self.grade("b", "supported", "supported"),
                               self.grade("c", "conflicting", "supported")]
        result = reference_pickup.revise(self.job, self.movie, original, None, None, None)
        self.assertEqual(result, (self.movie, original))
        self.assertEqual(cut.call_count, 2)
        self.assertIn("did not materially change", shoot.call_args.kwargs["previous_take"]["reason"])
