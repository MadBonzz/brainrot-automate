from copy import deepcopy
import json
from pathlib import Path
import tempfile
import unittest
from film import ensemble, supports, wardrobe
from tools.compare_screening import matched_runs, source_windows
from tools.reference_motion import samples_for_events

ROOT = Path(__file__).resolve().parents[1]


class ReferencePerformanceTests(unittest.TestCase):
    def test_compact_display_insert_keeps_valid_close_up(self):
        base = ROOT / "example/floor-ten"
        direction, story = [
            json.loads((base / (key + ".json")).read_text())
            for key in ("direction", "story")
        ]
        shot = direction["shots"][0]
        direction["props"].append(
            dict(
                id="monitor",
                kind="video_display",
                place=shot["place"],
                at=[0, 3, 0],
                scale=0.4,
                color="slate",
                text="",
                parts=[],
                depicts="dad",
            )
        )
        shot["physical"] = dict(
            boundaries=[],
            actions=[
                dict(
                    kind="display",
                    actor="vale",
                    subject="monitor",
                    target="dad",
                    start=0.12,
                    end=0.39,
                )
            ],
        )
        direction["shots"] = [shot]
        ensemble.check_direction(
            direction, dict(story, beats=story["beats"][:1]), partial=True
        )

    def test_under_bed_and_seated_child_have_distinct_support_heights(self):
        actors = [
            dict(
                id=n,
                at=[0, 0],
                to=[0, 0],
                support=dict(prop="bed", from_pose=pose, to_pose=pose),
            )
            for n, pose in [("child", "seated"), ("guest", "under")]
        ]
        shot = dict(place="home", actors=actors, events=[])
        data = dict(
            looks=[dict(id="child", height=1), dict(id="guest", height=1.2)],
            props=[dict(id="bed", kind="bed", at=[1, 2, 0], scale=1, place="home")],
            shots=[shot],
        )
        old = deepcopy(data)
        compiled = supports.apply(data)
        self.assertEqual(old, data)
        self.assertGreater(compiled["props"][0]["platform_rise"], 0)
        sitter, below = compiled["shots"][0]["actors"]
        self.assertGreater(sitter["lift"][0] + 0.89, below["lift"][0] + 0.6)
        self.assertGreater(below["pitch"][0], 80)
        self.assertEqual(sitter["at"], sitter["to"])

    def test_badge_field_cannot_print_a_costume_brief(self):
        self.assertEqual(wardrobe.literal_badge("Bright red coat with gold horns"), "")
        self.assertEqual(wardrobe.literal_badge(" F "), "F")
        self.assertEqual(wardrobe.literal_badge("None"), "")

    def test_partial_footage_never_supplies_the_unmatched_ending(self):
        points = [[t, t, 0.96 if t <= 22 else 0.32] for t in range(0, 101, 2)]
        clock = dict(mode="partial", time_samples=points, file_seconds=100)
        self.assertEqual(len(matched_runs(points)), 1)
        self.assertEqual(len(source_windows(100, clock, [0.13, 0.48, 0.83])), 1)
        events = [dict(at=t) for t in [8, 20, 45, 96]]
        self.assertEqual(
            [i for i, t, p in samples_for_events(events, clock, 100)], [1, 2]
        )
        self.assertEqual(
            matched_runs([[t, t, 0.88 if t % 4 == 0 else 0.2] for t in range(40)]), []
        )

    def test_explicit_disappearance_can_target_a_performer(self):
        from film import staging
        from test_physical_staging import design

        data = design()
        data["shots"][0]["physical"]["actions"] = [
            dict(
                kind="vanish",
                actor="",
                subject="receiver",
                target="",
                start=0.3,
                end=0.8,
            )
        ]
        shot = staging.compile_direction(data)["shots"][0]
        self.assertEqual(shot["hidden_after"], {"receiver": 0.55})
        self.assertIn(["receiver"], [c["focus"] for c in shot["cameras"]])
