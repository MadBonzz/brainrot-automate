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

    def test_animal_can_move_from_one_body_to_another_on_camera(self):
        from film import continuity

        shot = dict(
            actors=[{"id": "a"}, {"id": "b"}],
            events=[
                dict(id="animal", anchor="a@head", start=0, end=0.1),
                dict(id="animal", anchor="b@spine", start=0.3, end=0.75),
            ],
            cameras=[dict(focus=["animal", "a", "b"])],
        )
        claims = [
            dict(number=1, claims=[dict(kind="convey", words="it climbed onto her")])
        ]
        continuity.check_coverage(claims, [shot])
        shot["cameras"] = [dict(focus=["a"])]
        with self.assertRaisesRegex(ValueError, "still needs convey"):
            continuity.check_coverage(claims, [shot])

    def test_reachable_handoff_changes_only_the_required_two_marks_and_grip(self):
        from film.stage_repair import reachable_handoff
        from test_physical_staging import design

        d = design()
        shot = d["shots"][0]
        for a, x in zip(shot["actors"], (-1.7, 1.9)):
            a.update(at=[x, 0], to=[x, 0])
        shot["physical"]["actions"] = [
            dict(
                kind="handoff",
                actor="sender",
                subject="item",
                target="receiver",
                start=0.3,
                end=0.8,
            )
        ]
        original = deepcopy(d)
        v = reachable_handoff(d, 0)["shots"][0]
        self.assertEqual(d, original)
        self.assertEqual(v["events"][0]["anchor"], "sender@wrist1")
        gap = v["actors"][1]["at"][0] - v["actors"][0]["at"][0]
        self.assertTrue(0.95 <= gap < 1.45)

    def test_missing_unstaged_camera_does_not_produce_an_accepted_pickup(self):
        from tools.reference_pickup import compile_take

        with self.assertRaisesRegex(ValueError, "camera"):
            compile_take(
                dict(
                    objects=[],
                    tracks=[],
                    cameras=[],
                    holds=[],
                    sky="777777",
                    exposure=0.5,
                ),
                dict(assets={}, props=[]),
                "room",
                4,
            )

    def test_mechanical_door_state_is_distinct_from_its_inscription(self):
        from film.practical_marks import door_words

        self.assertEqual(door_words(dict(text="OPEN")), "")
        self.assertEqual(door_words(dict(text="CLOSED", marking="?")), "?")
        self.assertEqual(door_words(dict(text="41B")), "41B")

    def test_an_already_supported_screening_does_not_render_another_take(self):
        from tools.reference_pickup import revise
        from pathlib import Path

        film = Path("movie.mp4")
        screening = dict(lines=[dict(status="supported")])
        self.assertEqual(
            revise(Path("."), film, screening, None, None, None), (film, screening)
        )

    def test_retelling_can_revisit_an_earlier_source_event_or_add_an_unmapped_detail(
        self,
    ):
        from tools.reference_alignment import check_map, shot_reference

        mapping = dict(
            mapping=[
                dict(line=1, events=[2]),
                dict(line=2, events=[]),
                dict(line=3, events=[1]),
            ]
        )
        check_map(mapping, 3, 2)
        self.assertEqual(
            shot_reference(dict(beats=[{"at": 4}, {"at": 9}]), [2], None),
            [{"at": 9, "motion": None}],
        )
        with self.assertRaisesRegex(ValueError, "existing source"):
            check_map(dict(mapping=[dict(line=1, events=[4])]), 1, 2)

    def test_surface_instances_and_closeup_centre_follow_rotated_support(self):
        from film.surface_patterns import geometry, focal_point

        prop = dict(
            parts=[
                dict(at=[1, 2, 4], rotation=[0, 0, 90], size=[2, 1, 2], shape="sphere")
            ]
        )
        pattern = dict(part=1, count=80, motif="eyes", base="cream", detail="ink")
        pieces = list(geometry(prop, pattern))
        self.assertEqual(len(pieces), 160)
        self.assertEqual(len({tuple(c["at"]) for c in pieces}), 160)
        self.assertAlmostEqual(focal_point(prop, pattern)[0], 1.5)
        self.assertTrue(all(c["at"][0] > 1 for c in pieces))
        self.assertTrue(all(2.99 < q["at"][2] < 5.01 for q in pieces))
        with self.assertRaisesRegex(ValueError, "existing one-based"):
            list(geometry(prop, dict(pattern, part=2)))

    def test_gaze_changes_only_when_authored_and_stays_inside_the_eye(self):
        from film.surface_patterns import geometry, pupil_position

        prop = dict(
            parts=[
                dict(at=[0, 0, 1], rotation=[0, 0, 0], size=[1, 1, 1], shape="sphere")
            ]
        )
        pattern = dict(part=1, count=4, motif="eyes", base="cream", detail="ink")
        self.assertFalse(any(x.get("gaze") for x in geometry(prop, pattern)))
        eye = next(
            x for x in geometry(prop, dict(pattern, gaze="roaming")) if x.get("gaze")
        )
        self.assertNotEqual(pupil_position(eye, 0), pupil_position(eye, 1.5))
        from math import dist

        self.assertLess(
            dist(eye["at"], pupil_position(eye, 1.5)), eye["gaze"]["radius"] * 0.5
        )

    def test_off_air_camera_can_track_subject_before_its_cut(self):
        from tools.reference_pickup import compile_take

        key = dict(time=0, position=[1, -4, 2], aim=[0, 0, 1])
        last = dict(key, time=4)
        take = dict(
            objects=[],
            tracks=[],
            holds=[],
            sky="AABBCC",
            exposure=0.3,
            cameras=[
                dict(at=0, lens=32, keys=[key]),
                dict(at=2, lens=105, keys=[key, last]),
            ],
        )
        result = compile_take(take, dict(assets={}, props=[]), "room", 4)
        self.assertEqual(result["cameras"][1]["at"], 2)
        self.assertEqual(result["cameras"][1]["keys"][0][0], 0)

    def test_a_narration_revision_keeps_the_original_when_the_fresh_reading_worsens(
        self,
    ):
        import tempfile
        from pathlib import Path
        from unittest.mock import patch
        from tools import reference_dialogue as dialogue

        story = dict(beats=[dict(line="I waited because the light was red.")])
        outline = dict(beats=[dict(event="A child waits at a crossing.")])
        failed = dict(
            continuity="minor_gaps",
            findings=[
                dict(
                    line=1,
                    kind="missing_link",
                    explanation="The light has no consequence.",
                )
            ],
        )
        worse = dict(continuity="broken", findings=failed["findings"])
        with tempfile.TemporaryDirectory() as tmp, patch.object(
            dialogue, "inspect", side_effect=[failed, worse]
        ), patch.object(
            dialogue,
            "model_reading",
            return_value=dict(edits=[dict(line=1, narration="I just waited.")]),
        ):
            selected = dialogue.improve_unfilmed(
                Path(tmp), story, outline, lambda candidate: None
            )
        self.assertEqual(selected, story)
        self.assertEqual(
            story["beats"][0]["line"], "I waited because the light was red."
        )
