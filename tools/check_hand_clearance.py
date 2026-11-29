"""Measure wrist–torso intersections across the complete reusable motion catalog.

blender -b -t 4 --python-exit-code 1 --python tools/check_hand_clearance.py -- report.json
"""

import json
from pathlib import Path
import sys
import tempfile
import bpy
from mathutils import Vector

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "film"))
from ensemble_render import perform
import animate
from rig_contacts import protect_hands
from performances import read_motions


def collisions(scene, rig):
    trunk = next(
        o
        for o in rig["spine"].children
        if o.type == "MESH" and o.scale.x >= 0.69 and o.scale.y >= 0.46 and o.scale.z >= 0.68
    )
    counts = 0
    for frame in range(1, scene.frame_end + 1):
        scene.frame_set(frame)
        for side in (-1, 1):
            hand = next(o for o in rig[f"wrist{side}"].children if o.get("shortfilm_hand") == side)
            m = trunk.matrix_world.inverted() @ hand.matrix_world
            box = [m @ Vector(c) for c in hand.bound_box]
            if all(
                min(p[i] for p in box) < 0.5 - 0.015 / trunk.scale[i]
                and max(p[i] for p in box) > -0.5 + 0.015 / trunk.scale[i]
                for i in range(3)
            ):
                counts += 1
    return counts


def run(path, out):
    look = dict(
        id="kit",
        coat="cobalt",
        skin="amber",
        hair="brown",
        hat="none",
        uniform="jacket",
        badge="",
        height=0.87,
    )
    animate.save_asset(dict(kind="character", path=str(path), coat=look["coat"], role="lead", look=look))
    recipes = read_motions()
    rows = []
    for i, (name, recipe) in enumerate(recipes.items()):
        try:
            bpy.ops.wm.read_factory_settings(use_empty=True)
            animate.mesh_cache.clear()
            scene = bpy.context.scene
            scene.frame_end = 38
            a = dict(
                id="kit",
                at=[0, 0],
                to=[0, 0],
                facing=0,
                end_facing=0,
                start=0,
                end=1,
                mood="calm",
                cues=[dict(start=0.03, end=0.99, action=name)],
            )
            rig = perform(a, look, str(path), recipes, 38, 24, 0, lambda t: None)
            before = collisions(scene, rig)
            protect_hands(scene, {"kit": rig})
            after = collisions(scene, rig)
            rows.append(dict(action=name, before=before, after=after))
        except (RuntimeError, ValueError, KeyError, StopIteration) as e:
            rows.append(dict(action=name, error=str(e)))
        if (i + 1) % 10 == 0:
            print("Rig", i, name, rows[-1], flush=True)
    out.write_text(json.dumps(rows, indent=2))
    print(
        "Motions:",
        len(rows),
        "intersections before:",
        sum(r.get("before", 0) for r in rows),
        "after:",
        sum(r.get("after", 0) for r in rows),
        flush=True,
    )
    if any(r.get("error") or r.get("after") for r in rows):
        raise ValueError(f"Inspect {out}")


if __name__ == "__main__":
    out = Path(sys.argv[-1]).resolve()
    out.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory() as directory:
        run(Path(directory) / "kit.blend", out)
