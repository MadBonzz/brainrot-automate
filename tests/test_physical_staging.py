import json
import tempfile
import unittest
from copy import deepcopy
from pathlib import Path
from unittest.mock import patch

from film import continuity, staging, stage_repair, visual_review
from film.shot_rhythm import performance_sample


def performer(name, x, y):
    return dict(id=name, at=[x, y], to=[x, y], start=0, end=1)


def design():
    cast = [performer("sender", -0.66, 0.8), performer("receiver", 0.66, 0.8)]
    props = [
        dict(id=i, kind=k, at=point, place="room", scale=1, text=txt)
        for i, k, point, txt in (
            ("line", "straight_boundary", [0, 0, 0], ""),
            ("item", "parcel", [-1, 0, 0], "M"),
            ("label", "board", [2, 1, 0], "OLD"),
            ("tv", "video_display", [1, 3, 0], ""),
            ("winch", "lantern", [0, 1, 5], ""),
        )
    ]
    props[3]["depicts"] = "receiver"
    shot = dict(
        actors=cast,
        place="room",
        events=[],
        cameras=[dict(start=0, focus=["sender"], size=3)],
        physical=dict(actions=[], boundaries=[]),
    )
    return dict(looks=[dict(id=a["id"], height=1) for a in cast], props=props, shots=[shot])


def cue(kind, subject, target, lo=0.13, hi=0.87):
    return dict(kind=kind, actor="sender", subject=subject, target=target, start=lo, end=hi)


class StagingTests(unittest.TestCase):
    def test_boundary_persists_across_shots_and_measures_both_feet(self):
        d = design()
        other = deepcopy(d["shots"][0])
        d["shots"].append(other)
        d["shots"][0]["physical"]["boundaries"] = [dict(boundary="line", side="back", exceptions=[])]
        other["actors"][1]["to"] = [0.66, 0.25]
        with self.assertRaisesRegex(ValueError, "whole footprint"):
            staging.compile_direction(d)
        other["physical"]["retire_boundaries"] = ["line"]
        staging.compile_direction(d)

    def test_crossing_paths_with_safe_endpoints(self):
        d = design()
        a, b = d["shots"][0]["actors"]
        a["to"], b["to"] = b["at"], a["at"]
        with self.assertRaisesRegex(ValueError, "overlap"):
            staging.compile_direction(d)

    def test_transfer_checks_initial_owner_and_updates_next_take(self):
        d = design()
        s = d["shots"][0]
        s["physical"]["actions"] = [cue("handoff", "item", "receiver", 0.28, 0.76)]
        with self.assertRaisesRegex(ValueError, "hold"):
            staging.compile_direction(d)
        s["events"] = [
            dict(id="item", anchor="sender@wrist1", to=[0, 0, 0], start=0, end=0.2, text="M", spin=0)
        ]
        t = deepcopy(s)
        t["events"] = []
        t["physical"]["actions"][0].update(actor="receiver", target="sender")
        d["shots"].append(t)
        shots = staging.compile_direction(d)["shots"]
        self.assertEqual(shots[1]["events"][-1]["anchor"], "sender@wrist1")
        self.assertIn("detail", shots[0]["cameras"][1])
        self.assertEqual(d["shots"][0], s)

    def test_two_state_changes_require_two_inserts(self):
        d = design()
        s = d["shots"][0]
        s["physical"]["actions"] = [
            cue("vanish", "item", "", 0, 0.45),
            cue("inscribe", "label", "NEW", 0.46, 1),
        ]
        out = staging.compile_direction(d)["shots"][0]
        self.assertTrue(out["events"][0]["absent"])
        self.assertEqual(out["events"][1]["text"], "NEW")
        self.assertEqual(out["cameras"][-1]["focus"], ["label"])
        repeated = deepcopy(s)
        d["shots"].append(repeated)
        with self.assertRaisesRegex(ValueError, "start visible"):
            staging.compile_direction(d)

    def test_append_preserves_existing_addresses_across_cuts(self):
        d = design()
        label = d["props"][2]
        label.update(kind="elevator", text="6 PINE")
        s = d["shots"][0]
        s["physical"]["actions"] = [cue("append", "label", "9 OAK")]
        t = deepcopy(s)
        t["physical"]["actions"][0]["target"] = "23 BEECH"
        d["shots"].append(t)
        out = staging.compile_direction(d)["shots"]
        self.assertEqual(out[-1]["events"][-1]["text"], "6 PINE\n9 OAK\n23 BEECH")
        d["shots"].append(t)
        with self.assertRaisesRegex(ValueError, "one new entry"):
            staging.compile_direction(d)

    def test_display_requires_the_right_person_and_tow_requires_travel(self):
        d = design()
        s = d["shots"][0]
        s["physical"]["actions"] = [cue("display", "tv", "sender")]
        with self.assertRaisesRegex(ValueError, "likeness"):
            staging.compile_direction(d)
        s["physical"]["actions"] = [cue("tether", "winch", "label")]
        with self.assertRaisesRegex(ValueError, "travel"):
            staging.compile_direction(d)
        s["actors"][0]["lift"] = [0, 2]
        self.assertEqual(len(staging.compile_direction(d)["shots"][0]["links"]), 1)

    def test_a_one_shot_accent_stops_even_for_a_looping_recipe(self):
        self.assertEqual(performance_sample(3, 5, dict(loop=True, frames=24), "accent")[1], 0)
        self.assertGreater(performance_sample(3, 5, dict(loop=True, frames=24), "cycle")[1], 0)

    def test_incoming_call_shows_an_empty_screen_until_the_person_appears(self):
        d = design()
        s = d["shots"][0]
        call = deepcopy(s)
        call["physical"]["actions"] = [cue("display", "tv", "receiver", 0.2, 0.8)]
        d["shots"] = [s, call, deepcopy(s)]
        states = [sh["screen_power"]["tv"] for sh in staging.compile_direction(d)["shots"]]
        self.assertIsNone(states[0])
        self.assertAlmostEqual(states[1]["start"], 0.29)
        self.assertEqual(states[2]["start"], 0)

    def test_cargo_changes_carrier_and_follows_it_on_the_next_cut(self):
        d = design()
        s = d["shots"][0]
        d["props"][1]["at"] = [-2, 0, 0.915]
        for name, x in (("pier", -2), ("ship", 2)):
            d["props"].append(dict(id=name, kind="stand", at=[x, 0, 0], scale=1, place="room", text=""))
        s["physical"]["actions"] = [
            dict(kind="convey", actor="pier", subject="item", target="ship", start=0.1, end=0.96)
        ]
        empty = deepcopy(s)
        empty["physical"]["actions"] = []
        d["shots"].append(empty)
        result = staging.compile_direction(d)["shots"]
        self.assertEqual(result[1]["initial_cargo"], {"item": "ship"})
        d["shots"].append(s)
        with self.assertRaisesRegex(ValueError, "received it"):
            staging.compile_direction(d)

    def test_spoken_anchor_moves_geometry_and_receipt_together(self):
        from film.ensemble_movie import synchronized

        action = cue("tether", "winch", "cloud", 0.5, 0.9)
        shot = dict(
            sounds=[],
            sync=[dict(at=0.5, words="pulls")],
            actors=[],
            events=[],
            cameras=[],
            physical=dict(actions=[action]),
            links=[action],
        )
        timed = synchronized(shot, "It pulls me", [("It", 0), ("pulls", 0.3), ("me", 0.6)], 1, 1)
        self.assertAlmostEqual(timed["links"][0]["start"], 0.3)
        self.assertEqual(timed["physical"]["actions"][0], timed["links"][0])

    def test_an_omitted_second_clause_cannot_pass(self):
        with self.assertRaisesRegex(ValueError, "address"):
            continuity.check_coverage(
                [
                    dict(
                        number=3,
                        claims=[
                            dict(kind="vanish", words="house disappeared"),
                            dict(kind="inscribe", words="address appeared"),
                        ],
                    )
                ],
                [dict(physical=dict(actions=[cue("vanish", "house", "")]))],
            )

    def test_blender_obstruction_retries_only_the_rejected_setup(self):
        with tempfile.TemporaryDirectory() as td:
            job = Path(td)
            out = job / "preview"
            out.mkdir()
            (out / "blender.log").write_text("ValueError: display obscured at frame 55.")
            (out / "movie.mp4").write_bytes(b"old")
            clip = out / "first.mp4"
            clip.touch()
            (out / "timeline.json").write_text(
                json.dumps(dict(shots=[dict(clip=str(clip)), dict(clip=str(out / "missing"))]))
            )
            direction = {"shots": ["a", "b"]}
            with (
                patch.object(
                    stage_repair.ensemble_movie,
                    "render",
                    side_effect=[RuntimeError("Blender stopped."), out / "movie.mp4"],
                ),
                patch.object(stage_repair, "repair", return_value={"shots": ["a", "c"]}) as fix,
            ):
                stage_repair.render(job, {}, direction, "preview", "", "", job, job, {}, generated=True)
            fix.assert_called_once_with(job, {}, direction, 1, "ValueError: display obscured at frame 55.")
            self.assertEqual(len(list(out.glob("previous-*.mp4"))), 1)

    def test_rejected_candidate_is_reviewable_and_never_published(self):
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            movie = root / "movie.mp4"
            movie.write_bytes(b"draft")
            (root / "screening.json").write_text(
                json.dumps(dict(title="Test", lines=[dict(say="The house vanished.")]))
            )
            with (
                patch.object(visual_review.screening, "review_page"),
                patch.object(
                    continuity,
                    "listen",
                    return_value=dict(
                        verdict="revise", problem="Abrupt jump", correction="Explain the address."
                    ),
                ),
            ):
                with self.assertRaisesRegex(ValueError, "Abrupt jump"):
                    visual_review.require_release(movie)
            self.assertFalse(movie.exists())
            self.assertEqual((root / "review-candidate.mp4").read_bytes(), b"draft")
