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
    pattern_tracks = []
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
                from film.surface_patterns import geometry, pupil_position

                parts = list(original["parts"])
                for pattern in original.get("surface_patterns", []):
                    parts.extend(geometry(original, pattern))
                for j, c in enumerate(parts):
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
                    if c.get("gaze"):
                        fps = timeline.get("fps", 30)
                        last = max(0, round(seconds * fps) - 1)
                        keys = [
                            [frame / fps, pupil_position(c, frame / fps)]
                            for frame in sorted({0, last, *range(0, last + 1, 4)})
                        ]
                        pattern_tracks.append(
                            dict(
                                target=f"{name}-part-{j}",
                                property="pos",
                                step=False,
                                keys=keys,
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
            # Text is designed in the same upright X/Z plane as the sign holding it.
            # Convert its authored tilt to Blender's local XY font plane.
            obj.update(text=item["text"], font_size=1.0, font_bounds=[size[0], size[2]])
            obj["rotation"] = [obj["rotation"][0] + 90, *obj["rotation"][1:]]
        objects.append(obj)
        ids.add(name)
    tracks = list(pattern_tracks)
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
        # A photographer can track an action before that camera goes live. Blender
        # interpolates between off-air keys and holds the first or last pose outside them.
        if not 0 <= cam["at"] < seconds or not 5 <= cam["lens"] <= 300:
            raise ValueError(
                "Camera cuts must occur during the take with a lens between 5 and 300 mm."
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


def reshoot(
    job,
    candidate,
    result,
    assets,
    index=None,
    manifest=None,
    previous_take=None,
    plan_only=False,
    draft_dir=None,
):
    timeline = read(candidate.parent / "timeline.json")
    manifest = manifest or read(candidate.parent / "screening.json")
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
    if previous_take:
        if previous_take["beat"] != index + 1:
            raise ValueError("The prior take must cover the same interval.")
        folder = folder / ("revision-" + previous_take["pickup_sha256"][:12])
        folder.mkdir(exist_ok=True)
    if draft_dir is not None:
        folder = draft_dir
        folder.mkdir(exist_ok=True, parents=True)
    diagnosis = old["reason"]
    shots = sorted(
        (
            candidate.parent
            / "comparison"
            / result["candidate_sha256"][:16]
            / f"line-{index+1:02}"
        ).glob("frames.jpg")
    )
    # The original and failed camera show opposite sides of the same problem.
    target_time = (
        line["start"] / (manifest["frames"] / manifest["fps"]) * source["duration"]
    )
    nearest = min(
        enumerate(source["beats"], 1), key=lambda pair: abs(pair[1]["at"] - target_time)
    )
    mapped = job / "source-event-map.json"
    selected_events = [nearest[0]]
    if mapped.is_file():
        entries = read(mapped)["mapping"]
        if len(entries) == len(lines) and entries[index]["line"] == index + 1:
            selected_events = entries[index]["events"]
    for source_id in selected_events:
        reference_tiles = sorted(
            (job / "source").glob(f"moving-*/event-{source_id:02}.jpg")
        )
        shots.extend(reference_tiles[-1:])
    if previous_take:
        previous_frames = Path(previous_take["clip"]).parent / "frames.jpg"
        if previous_frames.exists():
            shots.append(previous_frames)
    audit = dict(
        line=line["say"],
        visible_target=line["evidence"],
        previous=lines[max(0, index - 1)]["say"],
        following=lines[min(len(lines) - 1, index + 1)]["say"],
        finding=diagnosis,
        prior_pickup_finding=previous_take["reason"] if previous_take else None,
        original_events=[source["beats"][n - 1] for n in selected_events],
        props=[p0 for p0 in timeline["props"] if p0["place"] == place],
        cast=timeline["looks"],
        place=timeline["places"][place],
        source_examples=result["examples"],
    )
    prompt = (
        "Direct this single replacement shot for a finished animated film. The old encode failed the attached visual evidence. Preserve the exact spoken line, location, established characters, clothing and colored props. "
        "If an earlier pickup has been supplied, preserve the visual changes that worked and correct its specific failed evidence. Keep visual obstructions out of the lens-to-subject path. Establish a named prop before showing what happens to it. "
        "Build the promised action in world space so it is unmistakable before, during and after. No added narration, explanatory captions or labels. "
        "The stage faces -Y. Characters' feet are at z=0; adult eyes about z=2.1. Cameras should usually be in front at y=-4..-8. Up is z. "
        "Use a clear wide or shared eyeline, cut to readable action, then land the consequence. Use a continuous trajectory or joint rotations for the action. "
        "Known actors use kind actor and the cast id in model (repeat the same model under other unique object ids for crowds if appropriate). "
        "Text faces the camera at -Y by default. Give the actual available lettering width in size.x and height in size.z and use zero rotation for an upright sign. "
        "Practical objects use kind practical with an exact prop id in model. Shape objects use the actual enclosing dimensions; arbitrary related pieces can be parented under a group. "
        "Keep the named place's environment. Add needed scenery yourself where the designed practicals don't show it. Don't bury the people in solid props. "
        "All ids unique. For roots and actor joints use tracks target <object-id> or <object-id>:head, spine, arm1, arm-1, elbow1, elbow-1, wrist1, wrist-1, leg1, leg-1, knee1, knee-1. "
        "Keys are absolute values, time in SECONDS from shot start, rotations degrees, vectors have exactly 3 numbers. Use at least three poses when physical action is promised. "
        "For handovers supply holds with successive anchors on body joints; use adjacent hold keys for contact and separate both parties. "
        "Cameras explicitly aim at world coordinates with lenses in millimetres; include a reliable pose at the cut or key the camera before it goes live. A close insert should prove the mechanism and readable state. "
        "For stationary architecture give a floor or wall to support it. All colors use six-digit hex without #. "
        "The movie is portrait. The line spans "
        + str(round(duration, 3))
        + " seconds. Use the previous pictures only to diagnose mistakes.\n"
        + json.dumps(audit, ensure_ascii=False)
    )
    plan_path = folder / "take.json"
    clip = folder / "pickup.mp4"
    recipe = {
        k: timeline[k] for k in ("fps", "width", "height", "places", "looks", "assets")
    }
    for attempt in range(3):
        if not plan_path.exists():
            draft = generate(
                prompt,
                SCENE,
                folder,
                images=shots,
                validator=lambda x: compile_take(x, timeline, place, duration),
            )
            p.save(plan_path, compile_take(draft, timeline, place, duration))
        if plan_only:
            return plan_path
        if ensemble_review.correct_clip(
            clip,
            "ffprobe",
            timeline["width"],
            timeline["height"],
            timeline["fps"],
            scene["frames"],
        ):
            break
        shot = read(plan_path)
        req = folder / "render.json"
        p.save(
            req,
            dict(
                plan=recipe,
                shots=[dict(shot, frames=scene["frames"], output=str(clip))],
            ),
        )
        log_path = folder / "blender.log"
        with render_queue.slot(assets), log_path.open("w") as log:
            run = subprocess.run(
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
            )
        if run.returncode == 0:
            if not ensemble_review.correct_clip(
                clip,
                "ffprobe",
                timeline["width"],
                timeline["height"],
                timeline["fps"],
                scene["frames"],
            ):
                raise RuntimeError(
                    "The native take did not encode to its declared duration or dimensions."
                )
            break
        error = log_path.read_text(errors="replace")[-3500:]
        if attempt == 2 or "Traceback" not in error:
            raise RuntimeError(f"Blender could not render this take. {error[-1000:]}")
        plan_path.replace(folder / f"rejected-plan-{attempt+1}.json")
        shutil.copyfile(log_path, folder / f"rejected-render-{attempt+1}.log")
        prompt += (
            "\nThis physical staging was rejected during its native render. Correct it while preserving the intended action.\n"
            + json.dumps(dict(previous=shot, error=error))
        )
    jpg = visual_review.sheet(
        clip, dict(start=0, end=duration), folder, "ffmpeg", captions=False
    )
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


def cut_in(original, result, pickup, assets, output):
    """Replace precisely one interval while preserving the original spoken track."""
    if pickup["status"] != "supported":
        raise ValueError("The replacement must pass its independent visual reading.")
    if (
        screening.movie_hash(original) != result["candidate_sha256"]
        or screening.movie_hash(Path(pickup["clip"])) != pickup["pickup_sha256"]
    ):
        raise ValueError("The reviewed picture changed before the edit.")
    manifest = read(original.parent / "screening.json")
    fps = manifest["fps"]
    length = manifest["frames"]
    first = round(pickup["start"] * fps)
    last = round(pickup["end"] * fps)
    output.mkdir(parents=True, exist_ok=True)
    destination = output / "movie.mp4"
    stamp = output / "edit-receipt.json"
    key = continuity.signature([result["candidate_sha256"], pickup])
    if (
        stamp.exists()
        and destination.is_file()
        and read(stamp).get("key") == key
        and read(stamp).get("sha256") == screening.movie_hash(destination)
    ):
        return destination
    if (original.parent / "lines.ass").is_file():
        shutil.copyfile(original.parent / "lines.ass", output / "lines.ass")
    parts = []
    segments = []
    if first:
        parts.append(f"[0:v]trim=end_frame={first},setpts=PTS-STARTPTS[lead]")
        segments.append("[lead]")
    filters = f"[1:v]trim=end_frame={last-first},setpts=PTS-STARTPTS"
    if (output / "lines.ass").is_file():
        filters += f",setpts=PTS+{first/fps:.9f}/TB,ass=lines.ass,setpts=PTS-STARTPTS"
    parts.append(filters + "[pickup]")
    segments.append("[pickup]")
    if last < length:
        parts.append(f"[0:v]trim=start_frame={last},setpts=PTS-STARTPTS[tail]")
        segments.append("[tail]")
    parts.append("".join(segments) + f"concat=n={len(segments)}:v=1:a=0[out]")
    tmp = output / "edit.partial.mp4"
    subprocess.run(
        [
            "ffmpeg",
            "-v",
            "error",
            "-y",
            "-threads",
            "1",
            "-i",
            str(original.resolve()),
            "-threads",
            "1",
            "-i",
            pickup["clip"],
            "-filter_complex_threads",
            "2",
            "-filter_complex",
            ";".join(parts),
            "-map",
            "[out]",
            "-map",
            "0:a:0",
            "-r",
            str(fps),
            "-c:v",
            "libx264",
            "-threads",
            "2",
            "-preset",
            "veryfast",
            "-crf",
            "16",
            "-pix_fmt",
            "yuv420p",
            "-c:a",
            "copy",
            "-movflags",
            "+faststart",
            str(tmp.resolve()),
        ],
        cwd=output,
        check=True,
    )
    stream, _ = ensemble_review.video_info(original, "ffprobe")
    if not ensemble_review.correct_clip(
        tmp, "ffprobe", stream["width"], stream["height"], fps, length
    ):
        raise ValueError("The recut changed frame timing.")

    def sound_digest(path):
        return subprocess.check_output(
            [
                "ffmpeg",
                "-v",
                "error",
                "-i",
                str(path.resolve()),
                "-map",
                "0:a:0",
                "-c",
                "copy",
                "-f",
                "hash",
                "-hash",
                "sha256",
                "-",
            ]
        )

    if sound_digest(original) != sound_digest(tmp):
        raise ValueError("Audio packets changed during the picture edit.")
    tmp.replace(destination)
    p.save(
        output / "screening.json",
        dict(manifest, sha256=screening.movie_hash(destination)),
    )
    screening.inspect(destination, assets)
    p.save(stamp, dict(key=key, sha256=screening.movie_hash(destination)))
    return destination


def revise(job, original, comparison, assets, reference, clock, rounds=2):
    """Reblock a failed interval and retain the cut only after a full encoded comparison."""
    from tools.compare_screening import compare

    if rounds < 1 or all(row["status"] == "supported" for row in comparison["lines"]):
        return original, comparison
    if (
        not (original.parent / "timeline.json").is_file()
        or not (original.parent / "screening.json").is_file()
    ):
        return original, comparison
    history = []
    kept = original, comparison
    previous = None
    baseline = sum(row["status"] == "supported" for row in comparison["lines"])
    for attempt in range(rounds):
        pickup = reshoot(
            job,
            original,
            comparison,
            assets,
            previous["beat"] - 1 if previous else None,
            previous_take=previous,
        )
        if pickup is None:
            break
        entry = dict(pickup)
        history.append(entry)
        previous = pickup
        if pickup["status"] == "supported":
            out = original.parent / ("recut-" + pickup["pickup_sha256"][:12])
            movie = cut_in(original, comparison, pickup, assets, out)
            reviewed = compare(
                movie, job / "source/source.json", reference, assets=assets, clock=clock
            )
            line = reviewed["lines"][pickup["beat"] - 1]
            entry["recut_sha256"] = reviewed["candidate_sha256"]
            entry["in_context"] = line
            supported = sum(row["status"] == "supported" for row in reviewed["lines"])
            entry["accepted"] = line["status"] == "supported" and supported > baseline
            if entry["accepted"]:
                kept = movie, reviewed
                break
            previous = dict(
                pickup,
                reason=line["reason"]
                + " Check the action against its neighboring shots and actual caption position.",
            )
    p.save(
        original.parent / "pickup-history.json",
        dict(
            original_sha256=comparison["candidate_sha256"],
            selected_sha256=kept[1]["candidate_sha256"],
            attempts=history,
        ),
    )
    return kept


if __name__ == "__main__":
    import argparse

    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("job", type=Path)
    parser.add_argument("movie", type=Path)
    parser.add_argument("comparison", type=Path)
    parser.add_argument("--assets", type=Path, required=True)
    parser.add_argument(
        "--beat",
        type=int,
        help="One-based narration interval. Otherwise the editor selects a failed line.",
    )
    args = parser.parse_args()
    job = args.job.resolve()
    movie = args.movie.resolve()
    result = read(args.comparison)
    if args.beat is not None and not 1 <= args.beat <= len(result["lines"]):
        parser.error("Beat outside the movie")
    answer = reshoot(
        job, movie, result, args.assets.resolve(), args.beat - 1 if args.beat else None
    )
    if answer:
        print(json.dumps(answer, indent=2))
        if answer["status"] == "supported":
            print(
                cut_in(
                    movie, result, answer, args.assets.resolve(), movie.parent / "recut"
                )
            )
