"""Film a replacement for a failed narration interval and screen it before editing the movie."""

from pathlib import Path
import json
import math
import shutil
import subprocess
import sys

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from film import (
    continuity,
    ensemble_review,
    planning as p,
    screening,
    visual_review,
    render_queue,
)
from tools.compare_screening import model_reading, read
from tools.reference_inputs import generate

S, N, A, O = p.S, p.N, p.arr, p.obj
VECTOR = A(N)
OBJECT = O(
    id=S,
    kind=p.choices("actor practical box sphere cylinder cone ring text group"),
    model=S,
    parent=S,
    at=VECTOR,
    size=VECTOR,
    rotation=VECTOR,
    color=S,
    text=S,
)
TRACK = O(
    target=S,
    property=p.choices("pos rot size"),
    keys=A(O(time=N, value=VECTOR)),
    step={"type": "boolean"},
)
CAMERA = O(at=N, lens=N, keys=A(O(time=N, position=VECTOR, aim=VECTOR)))
HOLD = O(item=S, anchors=A(O(time=N, target=S, offset=VECTOR)))
SCENE = O(
    objects=A(OBJECT),
    tracks=A(TRACK),
    cameras=A(CAMERA),
    holds=A(HOLD),
    sky=S,
    exposure=N,
)


def compile_take(data, timeline, place, seconds):
    objects = []
    ids = set()
    cast = timeline["assets"]
    design = {v["id"]: v for v in timeline["props"]}
    joints = "root spine head arm1 arm-1 elbow1 elbow-1 wrist1 wrist-1 leg1 leg-1 knee1 knee-1 foot1 foot-1".split()

    def v3(value):
        if len(value) != 3 or any(not math.isfinite(x) or abs(x) > 500 for x in value):
            raise ValueError("Supply three finite coordinates for each vector.")
        return value

    def color(v):
        import re

        if not re.fullmatch(r"[0-9A-Fa-f]{6}", v):
            raise ValueError("Use six hexadecimal digits for every color.")
        return v

    def sequence(items):
        ts = [e["time"] for e in items]
        if (
            not ts
            or any(t < 0 or t > seconds + 0.001 for t in ts)
            or any(y <= x for x, y in zip(ts, ts[1:]))
        ):
            raise ValueError("Give increasing key times in seconds within this take.")

    for item in data["objects"]:
        k = item["kind"]
        name = item["id"]
        model = item["model"]
        if not name or name in ids or (item["parent"] and item["parent"] not in ids):
            raise ValueError("Object ids are unique. Create parent objects first.")
        pos = v3(item["at"])
        size = v3(item["size"])
        if min(size) <= 0:
            raise ValueError("Object dimensions must be positive.")
        obj = dict(
            id=name,
            kind=k,
            at=pos,
            size=size,
            rotation=v3(item["rotation"]),
            color=color(item["color"]),
        )
        if item["parent"]:
            obj["parent"] = item["parent"]
        if k == "actor":
            if model not in cast:
                raise ValueError("Bind actors to the supplied cast IDs.")
            obj.update(actor=model)
            ids.update(name + ":" + j for j in joints)
        elif k == "practical":
            if model not in design:
                raise ValueError("Bind practicals to supplied prop IDs.")
            original = design[model]
            if original["kind"] == "custom":
                # Preserve the designed local geometry when filming a pickup.
                obj["kind"] = "group"
                objects.append(obj)
                for j, c in enumerate(original["parts"]):
                    # Keep native material names. Parent scale handles the chosen prop scale.
                    objects.append(
                        dict(
                            id=f"{name}-part-{j}",
                            kind=c["shape"],
                            parent=name,
                            at=c["at"],
                            size=c["size"],
                            rotation=c["rotation"],
                            color=c["color"],
                        )
                    )
                ids.add(name)
                continue
            obj.update(
                model=original["kind"], color=original["color"], text=original["text"]
            )
        elif k == "text":
            if not item["text"].strip() or len(item["text"]) > 36:
                raise ValueError("Use short literal markings.")
            obj.update(text=item["text"], font_size=size[0])
        objects.append(obj)
        ids.add(name)
    tracks = []
    for tr in data["tracks"]:
        if tr["target"] not in ids:
            raise ValueError("Tracks must target staged objects or named actor joints.")
        sequence(tr["keys"])
        tracks.append(
            dict(
                target=tr["target"],
                property=tr["property"],
                step=tr["step"],
                keys=[[a["time"], v3(a["value"])] for a in tr["keys"]],
            )
        )
    cameras = []
    for cam in data["cameras"]:
        sequence(cam["keys"])
        if (
            abs(cam["at"] - cam["keys"][0]["time"]) > 0.002
            or not 12 <= cam["lens"] <= 90
        ):
            raise ValueError(
                "Each camera must have a key at its cut and a physical lens."
            )
        cameras.append(
            dict(
                at=cam["at"],
                lens=cam["lens"],
                keys=[
                    [z["time"], v3(z["position"]), v3(z["aim"])] for z in cam["keys"]
                ],
            )
        )
    if (
        not cameras
        or cameras[0]["at"] != 0
        or any(a["at"] >= b["at"] for a, b in zip(cameras, cameras[1:]))
    ):
        raise ValueError("Start the camera at zero and order all cuts.")
    holds = []
    for h in data["holds"]:
        if h["item"] not in ids:
            raise ValueError("Unknown object in hand or support transfer.")
        sequence(h["anchors"])
        if any(a["target"] and a["target"] not in ids for a in h["anchors"]):
            raise ValueError("Unknown prop or joint attachment.")
        holds.append(
            dict(
                item=h["item"],
                anchors=[
                    [a["time"], a["target"] or None, v3(a["offset"])]
                    for a in h["anchors"]
                ],
            )
        )
    return dict(
        place=place,
        objects=objects,
        tracks=tracks,
        cameras=cameras,
        holds=holds,
        sky=color(data["sky"]),
        exposure=max(-0.25, min(0.9, data["exposure"])),
    )


def reshoot(job, candidate, result, assets, index=None):
    timeline = read(candidate.parent / "timeline.json")
    manifest = read(candidate.parent / "screening.json")
    source = read(job / "source/source.json")
    lines = manifest["lines"]
    if len(timeline["shots"]) != len(lines):
        raise ValueError(
            "This pickup requires one native setup per narration interval."
        )
    folder = job / "pickups" / result["candidate_sha256"][:16]
    folder.mkdir(exist_ok=True, parents=True)
    if index is None:
        failed = {
            i + 1
            for i, item in enumerate(result["lines"])
            if item["status"] != "supported"
        }
        if not failed:
            return
        select = O(beat={"type": "integer", "enum": sorted(failed)}, reason=S)
        choice = model_reading(
            folder,
            "select",
            "Choose one highest-impact visible story failure that can actually be corrected with a short native Blender pickup. Favor a discrete event with clear visible states and achievable framing. Use a one-based beat.\n"
            + json.dumps(
                dict(
                    line_findings=result["lines"],
                    spoken=[x["say"] for x in lines],
                    examples=result["examples"],
                    gaps=result["main_gaps"],
                )
            ),
            select,
        )
        index = choice["beat"] - 1
    line = lines[index]
    old = result["lines"][index]
    scene = timeline["shots"][index]
    duration = scene["frames"] / timeline["fps"]
    place = scene["shot"]["place"]
    folder = folder / f"line-{index+1:02}"
    folder.mkdir(exist_ok=True)
    diagnosis = old["reason"]
    shots = sorted(
        (
            candidate.parent
            / "comparison"
            / result["candidate_sha256"][:16]
            / f"line-{index+1:02}"
        ).glob("frames.jpg")
    )
    audit = dict(
        line=line["say"],
        visible_target=line["evidence"],
        previous=lines[max(0, index - 1)]["say"],
        following=lines[min(len(lines) - 1, index + 1)]["say"],
        finding=diagnosis,
        props=[p0 for p0 in timeline["props"] if p0["place"] == place],
        cast=timeline["looks"],
        place=timeline["places"][place],
        source_examples=result["examples"],
    )
    prompt = (
        "Direct this single replacement shot for a finished animated film. The old encode failed the attached visual evidence. Preserve the exact spoken line, location, established characters, clothing and colored props. "
        "Build the promised action in world space so it is unmistakable before, during and after. No added narration, explanatory captions or labels. "
        "The stage faces -Y. Characters' feet are at z=0; adult eyes about z=2.1. Cameras should usually be in front at y=-4..-8. Up is z. "
        "Use a clear wide or shared eyeline, cut to readable action, then land the consequence. Use a continuous trajectory or joint rotations for the action. "
        "Known actors use kind actor and the cast id in model (repeat the same model under other unique object ids for crowds if appropriate). "
        "Practical objects use kind practical with an exact prop id in model. Shape objects use the actual enclosing dimensions; arbitrary related pieces can be parented under a group. "
        "Keep the named place's environment. Add needed scenery yourself where the designed practicals don't show it. Don't bury the people in solid props. "
        "All ids unique. For roots and actor joints use tracks target <object-id> or <object-id>:head, spine, arm1, arm-1, elbow1, elbow-1, wrist1, wrist-1, leg1, leg-1, knee1, knee-1. "
        "Keys are absolute values, time in SECONDS from shot start, rotations degrees, vectors have exactly 3 numbers. Use at least three poses when physical action is promised. "
        "For handovers supply holds with successive anchors on body joints; use adjacent hold keys for contact and separate both parties. "
        "Cameras explicitly aim at world coordinates with lenses in mm; each first camera key must occur at its cut time. A close insert should prove the mechanism and readable state. "
        "For stationary architecture give a floor or wall to support it. All colors use six-digit hex without #. "
        "The movie is portrait. The line spans "
        + str(round(duration, 3))
        + " seconds. Use the previous pictures only to diagnose mistakes.\n"
        + json.dumps(audit, ensure_ascii=False)
    )
    plan_path = folder / "take.json"
    if not plan_path.exists():
        draft = generate(
            prompt,
            SCENE,
            folder,
            images=shots,
            validator=lambda x: compile_take(x, timeline, place, duration),
        )
        p.save(plan_path, compile_take(draft, timeline, place, duration))
    shot = read(plan_path)
    clip = folder / "pickup.mp4"
    if not ensemble_review.correct_clip(
        clip,
        "ffprobe",
        timeline["width"],
        timeline["height"],
        timeline["fps"],
        scene["frames"],
    ):
        req = folder / "render.json"
        recipe = {
            k: timeline[k]
            for k in ("fps", "width", "height", "places", "looks", "assets")
        }
        p.save(
            req,
            dict(
                plan=recipe,
                shots=[dict(shot, frames=scene["frames"], output=str(clip))],
            ),
        )
        with render_queue.slot(assets), (folder / "blender.log").open("w") as log:
            subprocess.run(
                [
                    "blender",
                    "-b",
                    "-t",
                    "2",
                    "--factory-startup",
                    "--python-exit-code",
                    "1",
                    "-P",
                    str(ROOT / "film/stage_take.py"),
                    "--",
                    str(req),
                ],
                stdout=log,
                stderr=log,
                check=True,
            )
    jpg = visual_review.sheet(clip, dict(start=0, end=duration), folder, "ffmpeg")
    blind = model_reading(
        folder, "blind", visual_review.OBSERVE, visual_review.OBSERVATION, [jpg]
    )
    verdict = model_reading(
        folder,
        "verdict",
        "Compare these silent pickup observations against what this passage actually promises. A pass requires the important physical states, an identifiable subject and appropriate timing. Reject an unclear or partial result.\n"
        + json.dumps(
            dict(spoken=line["say"], evidence=line["evidence"], old=old, new=blind)
        ),
        O(status=p.choices("supported unclear conflicting"), reason=S),
    )
    data = dict(
        beat=index + 1,
        start=line["start"],
        end=line["end"],
        original_status=old["status"],
        pickup_sha256=screening.movie_hash(clip),
        clip=str(clip),
        **verdict,
    )
    visual_review.save(folder / "result.json", data)
    return data
