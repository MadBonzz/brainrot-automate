"""Exercise twenty-four independent Blender setups with different cast scales and camera angles.

blender -b -t 4 --python-exit-code 1 --python tools/check_physical_stage.py -- OUTPUT
"""

import json
import math
from pathlib import Path
import sys

import bpy
from mathutils import Vector

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
sys.path.insert(1, str(ROOT / "film"))
from film import staging
import animate
from ensemble_render import shoot


def actor(name, x, y):
    return dict(
        id=name,
        look_at="",
        at=[x, y],
        to=[x, y],
        start=0,
        end=1,
        facing=0,
        end_facing=0,
        mood="calm",
        cues=[],
    )


def prop(name, kind, where, scale=1, color="teal", text="", **other):
    return dict(
        id=name, kind=kind, at=where, scale=scale, color=color, text=text, parts=[], place="harbor", **other
    )


def run(out):
    out.mkdir(parents=True, exist_ok=True)
    looks = {
        key: dict(
            id=key, height=1, coat=coat, hair="brown", skin="amber", hat=hat, uniform="jacket", badge=""
        )
        for key, coat, hat in (("porter", "cobalt", "cap"), ("client", "coral", "bun"))
    }
    assets = {}
    for key, look in looks.items():
        path = out / (key + ".blend")
        animate.save_asset(dict(kind="character", path=str(path), coat=look["coat"], role="lead", look=look))
        assets[key] = dict(path=str(path))
    result = []
    for category in ("handoff", "display", "boundary", "tether", "ride", "convey"):
        for variation in range(4):
            label = f"{category}-{variation + 1}"
            try:
                h = (0.83, 0.91, 1.02, 1.10)[variation]
                looks["porter"]["height"] = h
                cast = [actor("porter", -0.69, 0), actor("client", 0.69, 0)]
                items = []
                events = []
                actions = []
                zones = []
                cam = dict(
                    start=0,
                    focus=["porter", "client"],
                    size=3.7,
                    angle=(-24, 0, 16, 32)[variation],
                    elevation=7,
                    drift=0,
                )
                if category == "handoff":
                    items = [prop("box", "parcel", [-0.6, -0.1, 1], 0.53, "marigold", "POST")]
                    events = [
                        dict(
                            id="box",
                            anchor="porter@wrist1",
                            to=[0, -0.10, -0.04],
                            text="POST",
                            spin=0,
                            start=0,
                            end=0.16,
                        )
                    ]
                    actions = [
                        dict(
                            kind="handoff",
                            actor="porter",
                            subject="box",
                            target="client",
                            start=0.23,
                            end=0.92,
                        )
                    ]
                elif category == "display":
                    items = [
                        prop(
                            "monitor",
                            "video_display",
                            [0, 0.8, 0.70],
                            0.88 + variation * 0.065,
                            depicts="client",
                        )
                    ]
                    actions = [
                        dict(
                            kind="display", actor="porter", subject="monitor", target="client", start=0, end=1
                        )
                    ]
                elif category == "boundary":
                    name = "ring_boundary" if variation % 2 else "straight_boundary"
                    items = [prop("edge", name, [0, -0.95, 0], color="raspberry")]
                    side = "inside" if variation % 2 else "back"
                    zones = [dict(boundary="edge", side=side, exceptions=[])]
                    cam.update(focus=["edge", "porter", "client"], size=6.8, elevation=25)
                    cast[0]["to"] = [-1.25, 0]
                elif category == "tether":
                    cast = cast[:1]
                    cast[0]["at"] = [-1, 0]
                    cast[0]["to"] = [0.45, 0.3]
                    cast[0]["lift"] = [0, 2 + 0.2 * variation]
                    items = [
                        prop("winch", "lantern", [1, 0.5, 4.9]),
                        prop("cloud", "raincloud", [0.9, 1.5, 3.65], 0.60, "cream"),
                    ]
                    actions = [
                        dict(kind="tether", actor="porter", subject="winch", target="cloud", start=0, end=1)
                    ]
                    cam.update(focus=["porter", "winch", "cloud"], size=4)
                elif category == "convey":
                    cast = []
                    items = [
                        prop("dock-a", "stand", [-1.55, 0, 0]),
                        prop("dock-b", "stand", [1.55, 0, 0]),
                        prop("mail", "parcel", [-1.55, 0, 0.915], 0.72, "coral", "FRAGILE"),
                    ]
                    events = [
                        dict(
                            id="dock-b",
                            anchor="",
                            to=[1.8, 0.22, 0.28 + variation * 0.14],
                            spin=variation * 13,
                            text="",
                            start=0,
                            end=1,
                        )
                    ]
                    actions = [
                        dict(
                            kind="convey",
                            actor="dock-a",
                            subject="mail",
                            target="dock-b",
                            start=0.08,
                            end=0.94,
                        )
                    ]
                    cam.update(focus=["dock-a", "mail", "dock-b"], size=5)
                else:
                    cast = cast[:1]
                    cast[0].update(at=[0, 0], to=[0, 0], mount=dict(prop="carrier", socket="basket"))
                    items = [prop("carrier", "balloon", [0, 0, 0], 1.04, "coral")]
                    events = [
                        dict(
                            id="carrier",
                            anchor="",
                            to=[0.7, 0.28, 0.6 + variation * 0.13],
                            spin=variation * 12,
                            text="",
                            start=0,
                            end=1,
                        )
                    ]
                    cam.update(focus=["porter"], size=3)
                shot = dict(
                    actors=cast,
                    events=events,
                    cameras=[cam],
                    place="harbor",
                    physical=dict(actions=actions, boundaries=zones),
                )
                before = {p["id"]: dict(to=p["at"], spin=0, text=p["text"], anchor="") for p in items}
                staged = staging.compile_direction(
                    dict(looks=list(looks.values()), props=items, shots=[shot])
                )["shots"][0]
                plan = dict(
                    width=216,
                    height=384,
                    fps=24,
                    looks=looks,
                    assets=assets,
                    props=items,
                    motions={},
                    places={
                        "harbor": dict(
                            id="harbor", kit="boathouse", trim="teal", wall="seafoam", sign="FERRY"
                        )
                    },
                )
                scene = shoot(dict(shot=staged, before=before, frames=37, clock=0), plan)
                checks = json.loads(scene["verified_actions"])
                if category in ("boundary", "ride"):
                    lead = next(
                        o
                        for o in scene.objects
                        if o.get("shortfilm_joint") == "root" and o.name.startswith("porter")
                    )
                    for f in range(1, 38):
                        scene.frame_set(f)
                        pos = lead.matrix_world.translation
                        if category == "ride":
                            carrier = bpy.data.objects["carrier"]
                            if (pos - carrier.matrix_world @ Vector((0, 0, 0.13))).length > 0.025:
                                raise ValueError(f"Passenger left its supporting floor at frame {f}.")
                        elif side == "inside":
                            if math.hypot(pos.x, pos.y + 0.95) + 0.52 * h > 3:
                                raise ValueError("Footprint crossed the ring")
                        elif pos.y + 0.95 < 0.52 * h:
                            raise ValueError("Footprint crossed the stripe")
                    checks.append([category, "all 37 frames", "on correct side or socket"])
                for k in (1, 19, 37):
                    scene.frame_set(k)
                    scene.render.image_settings.file_format = "PNG"
                    scene.render.filepath = str(out / (label + f"-{k:02}.png"))
                    bpy.ops.render.render(write_still=True)
                result.append(dict(setup=label, status="passed", checks=checks))
            except (ValueError, RuntimeError, StopIteration, KeyError) as error:
                result.append(dict(setup=label, status="failed", reason=str(error)))
            print(label, result[-1]["status"], result[-1].get("reason", ""), flush=True)
            (out / "report.json").write_text(json.dumps(result, indent=2))
    if any(r["status"] != "passed" for r in result):
        raise ValueError(f"Inspect {out / 'report.json'}")


if __name__ == "__main__":
    run(Path(sys.argv[-1]).resolve())
